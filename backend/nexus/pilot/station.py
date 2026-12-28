"""One robot, one fixed station: a seeded simulation of a first pilot, judged by stop rules.

Objects arrive at a fixed interval (a conveyor). The robot takes them one at a time: each attempt
costs a cycle time and succeeds with a given probability; after the allowed retries a person steps
in. The robot pauses while a full cart is swapped, stops to recharge when its battery runs out, and
breaks down at a given mean time between failures. While the robot is not taking objects, the
conveyor buffer fills; whatever does not fit is handled by a person and the line counts a stop.

The battery drains during a cycle, while the robot waits for an object, and while it stands
through a cart swap or an intervention. It does not drain during a repair.

Inputs are :class:`Sourced` values, so the report can list what came from the buyer's needs sheet,
what came from a robot data provider and what was assumed, in three separate groups.
"""

from __future__ import annotations

import json
import math
import operator
from bisect import bisect_right
from dataclasses import dataclass, field, replace
from pathlib import Path

from nexus.core.rng import SeededRNG

SOURCE_GROUPS = ("needs_sheet", "provider", "assumed")
#: Groups of the open pilot case format, where "provider" is split in two: an
#: independent measurement or sourced fact, and what the maker announces.
OPEN_GROUPS = ("needs_sheet", "verified", "manufacturer_claim", "assumed")
#: "measured" is what a pilot measured on site; it only stands in a re-run on measured inputs.
_ALL_GROUPS = (*SOURCE_GROUPS, "verified", "manufacturer_claim", "measured")
WINDOWS = ("shift", "day", "pilot")
#: The seed a run starts at when none is given. A public run never uses it: it can be guessed.
DEFAULT_SEED = 42
#: The fewest seeds a public result covers. Fewer, and the means stay close to single runs.
PUBLIC_MIN_SEEDS = 20
#: What the model takes for granted about the battery while the robot takes no object.
MODEL_ASSUMPTIONS = (
    "During a cart swap or an intervention the robot stays switched on and holds itself up:"
    " the battery drains at the waiting rate (the single rate when the autonomy has only one).",
    "During a repair the battery does not drain: the robot may be switched off.",
)


@dataclass(frozen=True)
class Sourced:
    value: float
    source: str  # "needs_sheet" | "provider" | "assumed", or "verified" | "manufacturer_claim"
    note: str = ""

    def __post_init__(self) -> None:
        if self.source not in _ALL_GROUPS:
            raise ValueError(f"unknown source {self.source!r}, expected one of {_ALL_GROUPS}")


@dataclass(frozen=True)
class StopRule:
    """Stop the pilot when ``metric op threshold`` holds over one window: a shift, a day or the pilot."""

    metric: str
    op: str
    threshold: float
    source: str = "assumed"
    note: str = ""
    window: str = "shift"

    _OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}

    def __post_init__(self) -> None:
        if self.window not in WINDOWS:
            raise ValueError(f"unknown window {self.window!r}, expected one of {WINDOWS}")

    def fires(self, metrics: dict[str, float]) -> bool:
        return self._OPS[self.op](metrics[self.metric], self.threshold)

    def text(self) -> str:
        base = f"{self.metric} {self.op} {self.threshold:g}"
        return (
            base
            if self.window == "shift"
            else f"{base} over {'the pilot' if self.window == 'pilot' else 'a day'}"
        )


#: The inputs a case must define. Each maps to a Sourced value in the case file.
FIELDS = (
    "arrival_interval_s",
    "shifts_per_day",
    "shift_hours",
    "days",
    "object_mass_kg",
    "robot_payload_kg",
    "battery_autonomy_min",
    "recharge_min",
    "cycle_time_mean_s",
    "cycle_time_sd_s",
    "pick_success_rate",
    "retries_before_help",
    "intervention_min",
    "buffer_capacity",
    "cart_capacity",
    "cart_swap_s",
    "human_s_per_object",
    "mtbf_hours",
    "repair_min",
)


@dataclass(frozen=True)
class PilotCase:
    name: str
    inputs: dict[str, Sourced]
    stop_rules: tuple[StopRule, ...] = ()
    variants: tuple[tuple[str, dict[str, float]], ...] = ()
    seed: int = DEFAULT_SEED
    origin: dict[str, str] = field(default_factory=dict)
    #: Arrivals as (from_h, to_h, objects_per_hour) slots over one shift. Empty: one fixed interval.
    arrival_profile: tuple[tuple[float, float, float], ...] = ()
    #: Heaviest object, when the mass is a range. The payload margin is then taken on it.
    mass_max_kg: float | None = None
    #: The groups the report lists, in order.
    groups: tuple[str, ...] = SOURCE_GROUPS
    #: Autonomy while the robot waits for an object, when it was measured apart from the autonomy
    #: while handling (``battery_autonomy_min``). None: one rate for both.
    idle_autonomy_min: float | None = None
    #: Decimals each metric is written with. When given, stop rules are judged on the values as
    #: written: a shift's metrics rounded, a day or the pilot recomputed from the written counts.
    decimals: dict[str, int] = field(default_factory=dict)
    #: What the model takes for granted, listed in the report after the inputs.
    model_assumptions: tuple[str, ...] = MODEL_ASSUMPTIONS
    #: Inputs whose value came by reference and is not printed (a report meant to be public).
    withheld: frozenset[str] = frozenset()
    #: A report meant to be public: results as means over the seeds only, no single seed, no seed
    #: number. A result of one seed lets a reader try values until it matches exactly.
    public: bool = False

    def v(self, key: str) -> float:
        return self.inputs[key].value

    def with_overrides(self, overrides: dict[str, float]) -> PilotCase:
        inputs = dict(self.inputs)
        heaviest = self.mass_max_kg
        for k, val in overrides.items():
            base = "by reference" if k in self.withheld else f"{self.inputs[k].value:g}"
            if k == "object_mass_kg" and heaviest is not None:
                # the mass is a range around the most common object: the range moves with it
                heaviest += val - self.inputs[k].value
            inputs[k] = Sourced(val, "assumed", f"what-if (base {base})")
        return replace(self, inputs=inputs, mass_max_kg=heaviest)


def load_case(path: str | Path) -> PilotCase:
    raw = json.loads(Path(path).read_text())
    inputs = {k: Sourced(float(v["value"]), v["source"], v.get("note", "")) for k, v in raw["inputs"].items()}
    missing = [k for k in FIELDS if k not in inputs]
    if missing:
        raise ValueError(f"case is missing inputs: {missing}")
    rules = tuple(StopRule(**r) for r in raw.get("stop_rules", []))
    variants = tuple(
        (v["name"], {k: float(x) for k, x in v["overrides"].items()}) for v in raw.get("variants", [])
    )
    return PilotCase(raw["name"], inputs, rules, variants, int(raw.get("seed", 42)), raw.get("origin", {}))


# --------------------------------------------------------------------------------------------------
# Simulation
# --------------------------------------------------------------------------------------------------


@dataclass
class _Shift:
    arrived: int = 0
    robot: int = 0
    human: int = 0
    interventions: int = 0
    breakdowns: int = 0
    recharges: int = 0
    cart_swaps: int = 0
    conveyor_stops: int = 0
    human_s: float = 0.0
    robot_busy_s: float = 0.0


def _arrival_times(profile: tuple[tuple[float, float, float], ...], length: float) -> list[float]:
    """Arrival instants for one shift: evenly spaced inside each slot, at that slot's rate."""
    times: list[float] = []
    for from_h, to_h, per_hour in profile:
        if per_hour <= 0:
            continue
        step = 3600.0 / per_hour
        start, end = from_h * 3600.0, min(to_h * 3600.0, length)
        k = 1
        while start + k * step <= end + 1e-9:
            times.append(start + k * step)
            k += 1
    return times


def _simulate_shift(case: PilotCase, rng: SeededRNG) -> _Shift:
    v = case.v
    length = v("shift_hours") * 3600.0
    interval = v("arrival_interval_s")
    buffer = int(v("buffer_capacity"))
    autonomy = v("battery_autonomy_min") * 60.0
    # the battery is counted in seconds of handling; a second of waiting costs this many of them
    idle_cost = autonomy / (case.idle_autonomy_min * 60.0) if case.idle_autonomy_min else 1.0

    if case.arrival_profile:
        times = _arrival_times(case.arrival_profile, length)
        s = _Shift(arrived=len(times))

        def arrived_by(at: float) -> int:
            return bisect_right(times, at)

        def next_arrival(at: float) -> float:
            i = bisect_right(times, at)
            return times[i] if i < len(times) else length

    else:
        s = _Shift(arrived=int(length // interval))

        def arrived_by(at: float) -> int:
            return min(int(at // interval), s.arrived)

        def next_arrival(at: float) -> float:
            return (math.floor(at / interval) + 1) * interval

    t = 0.0
    battery = autonomy  # starts each shift charged
    since_cart = 0
    blocked = False  # conveyor currently stopped (buffer full)

    def waiting(at: float) -> int:
        return arrived_by(at) - s.robot - s.human

    def unavailable(duration: float, *, standing: bool = False) -> None:
        """The robot takes nothing for ``duration``: overflow above the buffer goes to a person.

        ``standing``: the robot is switched on and holds itself up, so it draws at the waiting rate.
        """
        nonlocal t, blocked, battery
        if standing:
            battery -= (min(t + duration, length) - t) * idle_cost
        t = min(t + duration, length)
        over = waiting(t) - buffer
        if over > 0:
            s.human += over
            s.human_s += over * v("human_s_per_object")
            if not blocked:
                s.conveyor_stops += 1
            blocked = True

    while t < length:
        if battery <= 0:
            s.recharges += 1
            unavailable(v("recharge_min") * 60.0)
            battery = autonomy
            continue
        if waiting(t) <= 0:
            nxt = next_arrival(t)
            if nxt >= length:
                break
            battery -= (nxt - t) * idle_cost
            t = nxt
            blocked = False
            continue

        # one object: up to 1 + retries attempts
        done = False
        broke = False
        for _ in range(int(v("retries_before_help")) + 1):
            cycle = max(1.0, rng.gauss(v("cycle_time_mean_s"), v("cycle_time_sd_s")))
            t = min(t + cycle, length)
            battery -= cycle
            s.robot_busy_s += cycle
            if rng.chance(cycle / (v("mtbf_hours") * 3600.0)):
                s.breakdowns += 1
                s.interventions += 1
                s.human_s += v("repair_min") * 60.0
                unavailable(v("repair_min") * 60.0)
                broke = True
                break
            if rng.chance(v("pick_success_rate")):
                done = True
                break
        if t >= length:
            break
        if done:
            s.robot += 1
            since_cart += 1
            if waiting(t) <= buffer:
                blocked = False
            if since_cart >= v("cart_capacity"):
                since_cart = 0
                s.cart_swaps += 1
                s.human_s += v("cart_swap_s")
                unavailable(v("cart_swap_s"), standing=True)
        else:
            # the person takes the object and clears the station; after a breakdown the same
            # person is already there, so it is one call for help, not two
            if not broke:
                s.interventions += 1
            s.human += 1
            s.human_s += v("intervention_min") * 60.0
            unavailable(v("intervention_min") * 60.0, standing=True)

    # objects still waiting at shift end are handed over, not lost
    s.human += max(0, s.arrived - s.robot - s.human)
    return s


#: Metrics that add up over several shifts. The others are recomputed from the sums or constant.
SUMMED = (
    "objects_arrived",
    "robot_objects",
    "human_objects",
    "interventions",
    "breakdowns",
    "recharges",
    "cart_swaps",
    "conveyor_stops",
    "human_minutes",
)


def aggregate(
    case: PilotCase, shifts: tuple[dict[str, float], ...] | list[dict[str, float]]
) -> dict[str, float]:
    """The same metrics over several shifts: counts are summed, shares and rates recomputed."""
    out = {k: sum(m[k] for m in shifts) for k in SUMMED}
    hours = case.v("shift_hours") * len(shifts)
    out["robot_share"] = out["robot_objects"] / out["objects_arrived"] if out["objects_arrived"] else 0.0
    out["robot_per_hour"] = out["robot_objects"] / hours
    out["target_per_hour"] = sum(m["target_per_hour"] for m in shifts) / len(shifts)
    out["payload_margin_kg"] = shifts[0]["payload_margin_kg"]
    return out


def _metrics(case: PilotCase, s: _Shift) -> dict[str, float]:
    hours = case.v("shift_hours")
    heaviest = case.mass_max_kg if case.mass_max_kg is not None else case.v("object_mass_kg")
    return {
        "objects_arrived": s.arrived,
        "robot_objects": s.robot,
        "human_objects": s.human,
        "robot_share": s.robot / s.arrived if s.arrived else 0.0,
        "robot_per_hour": s.robot / hours,
        "target_per_hour": s.arrived / hours
        if case.arrival_profile
        else 3600.0 / case.v("arrival_interval_s"),
        "interventions": s.interventions,
        "breakdowns": s.breakdowns,
        "recharges": s.recharges,
        "cart_swaps": s.cart_swaps,
        "conveyor_stops": s.conveyor_stops,
        "human_minutes": s.human_s / 60.0,
        "payload_margin_kg": case.v("robot_payload_kg") - heaviest,
    }


@dataclass(frozen=True)
class CaseResult:
    case: PilotCase
    shifts: tuple[dict[str, float], ...]
    fired: dict[str, int]  # rule text -> number of windows it fired in
    windows: dict[str, int] = field(default_factory=dict)  # rule text -> number of windows judged

    def mean(self, key: str) -> float:
        return sum(m[key] for m in self.shifts) / len(self.shifts)

    @property
    def stop(self) -> bool:
        return any(self.fired.values())


def as_written(case: PilotCase, metrics: dict[str, float]) -> dict[str, float]:
    """Metrics rounded the way the case writes them; unchanged when the case names no decimals."""
    return {k: round(x, case.decimals[k]) if k in case.decimals else x for k, x in metrics.items()}


def simulate(case: PilotCase) -> CaseResult:
    rng = SeededRNG(case.seed)
    n = int(case.v("days") * case.v("shifts_per_day"))
    shifts = tuple(_metrics(case, _simulate_shift(case, rng.derive(i))) for i in range(n))
    per_day = int(case.v("shifts_per_day"))
    written = tuple(as_written(case, m) for m in shifts)
    judged = {
        "shift": written,
        "day": tuple(
            as_written(case, aggregate(case, written[i : i + per_day])) for i in range(0, n, per_day)
        ),
        "pilot": (as_written(case, aggregate(case, written)),),
    }
    fired = {r.text(): sum(1 for m in judged[r.window] if r.fires(m)) for r in case.stop_rules}
    windows = {r.text(): len(judged[r.window]) for r in case.stop_rules}
    return CaseResult(case, shifts, fired, windows)


def run_case(case: PilotCase) -> list[tuple[str, CaseResult]]:
    out = [("base case", simulate(case))]
    for name, overrides in case.variants:
        out.append((name, simulate(case.with_overrides(overrides))))
    return out


def run_seeds(case: PilotCase, seeds: int) -> list[list[tuple[str, CaseResult]]]:
    """The case and its variants once per seed, starting at the case's own seed."""
    return [run_case(replace(case, seed=case.seed + i)) for i in range(seeds)]


#: The metrics the spread over several seeds is shown for.
SPREAD_KEYS = ("robot_per_hour", "robot_share", "interventions", "recharges")


def spread(runs: list[list[tuple[str, CaseResult]]], key: str) -> dict[str, tuple[float, float, float]]:
    """Per run name: the mean over the seeds of the mean per shift, then the lowest and highest seed."""
    out: dict[str, tuple[float, float, float]] = {}
    for i, (name, _) in enumerate(runs[0]):
        values = [one[i][1].mean(key) for one in runs]
        out[name] = (sum(values) / len(values), min(values), max(values))
    return out


def check_public(case: PilotCase, seeds: int) -> None:
    """Refuse a public result that could be traced back to its seeds or that covers too few."""
    if not case.public:
        return
    if seeds < PUBLIC_MIN_SEEDS:
        raise ValueError(f"a public result covers at least {PUBLIC_MIN_SEEDS} seeds, this one has {seeds}")
    if case.seed == DEFAULT_SEED:
        raise ValueError(
            f"a public result cannot start at the default seed {DEFAULT_SEED}: anyone would try it first"
        )


def differences(runs: list[list[tuple[str, CaseResult]]], key: str) -> dict[str, list[float]]:
    """Per run other than the base case: the run minus the base case, one figure per seed.

    Every run of one seed draws from the same seed as its base case, so the difference of a seed
    carries less chance than the gap between two means taken apart.
    """
    return {
        name: [one[i][1].mean(key) - one[0][1].mean(key) for one in runs]
        for i, (name, _) in enumerate(runs[0])
        if i > 0
    }


# --------------------------------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------------------------------

_HEADINGS = {
    "needs_sheet": "From the buyer's needs sheet",
    "verified": "Verified (independent measurement or sourced fact)",
    "manufacturer_claim": "Manufacturer claim (announced by the maker, not verified)",
    "provider": "From the robot data provider",
    "measured": "Measured on site during the pilot",
    "assumed": "Assumed (not from any source; to replace with measured or provider values)",
}


_RULE_ORIGIN = {
    "needs_sheet": "set by the buyer",
    "assumed": "assumed until the buyer sets it",
    "provider": "from the robot data provider",
}


def _cell(key: str, x: float) -> str:
    return f"{x:.1%}" if key == "robot_share" else f"{x:.2f}" if key == "payload_margin_kg" else f"{x:.1f}"


def _signed(key: str, x: float) -> str:
    """A difference with its sign; a share in percentage points. Zero carries no sign."""
    text = f"{x * 100:+.1f}" if key == "robot_share" else f"{x:+.1f}"
    text = "0.0" if text in ("+0.0", "-0.0") else text
    return f"{text} pt" if key == "robot_share" else text


def render_spread(runs: list[list[tuple[str, CaseResult]]]) -> str:
    """One row per run: mean over the seeds, then lowest to highest, for a few metrics.

    A second table sets every other run against the base case seed by seed.
    """
    case = runs[0][0][1].case
    first, n = case.seed, len(runs)
    check_public(case, n)
    which = f"{n} seeds" if case.public else f"seeds {first} to {first + n - 1}"
    lines = [
        f"## Spread over {n} seeds",
        "",
        f"Each run repeated with {which}. A cell gives the mean over the seeds, then the lowest"
        " and the highest seed.",
        "",
        "| run | " + " | ".join(SPREAD_KEYS) + " |",
        "|---" * (len(SPREAD_KEYS) + 1) + "|",
    ]
    table = {k: spread(runs, k) for k in SPREAD_KEYS}
    for name, _ in runs[0]:
        cells = [
            f"{_cell(k, table[k][name][0])} ({_cell(k, table[k][name][1])} to {_cell(k, table[k][name][2])})"
            for k in SPREAD_KEYS
        ]
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    lines.append("")
    if len(runs[0]) > 1 and not case.public:  # seed by seed is sharper: kept for whoever holds a key
        lines += [
            "### Each run against the base case, seed by seed",
            "",
            "A run and the base case use the same seeds, so every seed gives one difference: the run"
            " minus the base case. A cell gives the mean difference, the lowest and the highest, then"
            " in how many seeds the run came out lower and higher. A difference that keeps its sign"
            " in every seed is not chance, even where the two ranges above overlap.",
            "",
            "| run | " + " | ".join(SPREAD_KEYS) + " |",
            "|---" * (len(SPREAD_KEYS) + 1) + "|",
        ]
        gaps = {k: differences(runs, k) for k in SPREAD_KEYS}
        for name, _ in runs[0][1:]:
            cells = []
            for k in SPREAD_KEYS:
                d = gaps[k][name]
                lower, higher = sum(1 for x in d if x < 0), sum(1 for x in d if x > 0)
                cells.append(
                    f"{_signed(k, sum(d) / n)} ({_signed(k, min(d))} to {_signed(k, max(d))});"
                    f" {lower} lower, {higher} higher"
                )
            lines.append(f"| {name} | " + " | ".join(cells) + " |")
        lines.append("")
    return "\n".join(lines)


def render_report(
    case: PilotCase,
    results: list[tuple[str, CaseResult]],
    runs: list[list[tuple[str, CaseResult]]] | None = None,
) -> str:
    """The report of one run. ``runs`` holds the same runs once per seed.

    A public report gives its results as means over those seeds and never the result of one seed.
    """
    lines = [f"# Pilot case: {case.name}", ""]
    for k, val in case.origin.items():
        lines.append(f"- {k}: {val}")
    lines += ["", "## Inputs, by source", ""]
    for group in case.groups:
        rows = [(k, s) for k, s in case.inputs.items() if s.source == group]
        lines += [f"### {_HEADINGS[group]}", ""]
        if not rows:
            lines += ["(none)", ""]
            continue
        lines += ["| input | value | note |", "|---|---|---|"]
        lines += [
            f"| {k} | {'by reference' if k in case.withheld else format(s.value, 'g')} | {s.note} |"
            for k, s in rows
        ]
        lines.append("")
    if case.model_assumptions:
        lines += ["### Assumed by the model", ""]
        lines += [f"- {text}" for text in case.model_assumptions]
        lines.append("")
    lines += ["## Stop rules", ""]
    lines += [
        f"- stop if {r.text()}{' in a shift' if r.window == 'shift' else ''}"
        f" ({_RULE_ORIGIN.get(r.source, r.source)}){(' - ' + r.note) if r.note else ''}"
        for r in case.stop_rules
    ]
    n = len(results[0][1].shifts)
    over = runs if case.public and runs else [results]
    check_public(case, len(over))
    seeds = len(over)
    lines += [
        "",
        f"## Results, mean per shift over {n} shifts" + (f" and {seeds} seeds" if seeds > 1 else ""),
    ]
    lines.append("")
    if case.public:
        lines += ["A public report gives means only: no single shift and no seed.", ""]
    keys = [
        "robot_per_hour",
        "robot_share",
        "human_objects",
        "interventions",
        "breakdowns",
        "recharges",
        "conveyor_stops",
        "human_minutes",
        "payload_margin_kg",
    ]
    lines += ["| run | " + " | ".join(keys) + " | stop rules fired |", "|---" * (len(keys) + 2) + "|"]
    for i, (name, res) in enumerate(results):
        vals = [
            "by reference"
            if k == "payload_margin_kg" and "robot_payload_kg" in case.withheld
            else _cell(k, sum(one[i][1].mean(k) for one in over) / seeds)
            for k in keys
        ]
        if seeds > 1:
            hits = {t: sum(1 for one in over if one[i][1].fired[t]) for t in res.fired}
            fired = ", ".join(f"{t} (in {c} of {seeds} seeds)" for t, c in hits.items() if c) or "none"
        else:
            fired = (
                ", ".join(f"{t} ({c}/{res.windows.get(t, n)})" for t, c in res.fired.items() if c) or "none"
            )
        lines.append(f"| {name} | " + " | ".join(vals) + f" | {fired} |")
    lines += [
        "",
        f"Target: {results[0][1].mean('target_per_hour'):.0f} objects per hour. "
        "Payload margin (robot payload minus object mass) is given per run in the table.",
        "",
    ]
    return "\n".join(lines)
