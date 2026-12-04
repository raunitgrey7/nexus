"""One robot, one fixed station: a seeded simulation of a first pilot, judged by stop rules.

Objects arrive at a fixed interval (a conveyor). The robot takes them one at a time: each attempt
costs a cycle time and succeeds with a given probability; after the allowed retries a person steps
in. The robot pauses while a full cart is swapped, stops to recharge when its battery runs out, and
breaks down at a given mean time between failures. While the robot is not taking objects, the
conveyor buffer fills; whatever does not fit is handled by a person and the line counts a stop.

Inputs are :class:`Sourced` values, so the report can list what came from the buyer's needs sheet,
what came from a robot data provider and what was assumed, in three separate groups.
"""

from __future__ import annotations

import json
import math
import operator
from dataclasses import dataclass, field, replace
from pathlib import Path

from nexus.core.rng import SeededRNG

SOURCE_GROUPS = ("needs_sheet", "provider", "assumed")


@dataclass(frozen=True)
class Sourced:
    value: float
    source: str  # "needs_sheet" | "provider" | "assumed"
    note: str = ""

    def __post_init__(self) -> None:
        if self.source not in SOURCE_GROUPS:
            raise ValueError(f"unknown source {self.source!r}, expected one of {SOURCE_GROUPS}")


@dataclass(frozen=True)
class StopRule:
    """Stop the pilot when ``metric op threshold`` holds for a shift."""

    metric: str
    op: str
    threshold: float
    source: str = "assumed"
    note: str = ""

    _OPS = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge}

    def fires(self, metrics: dict[str, float]) -> bool:
        return self._OPS[self.op](metrics[self.metric], self.threshold)

    def text(self) -> str:
        return f"{self.metric} {self.op} {self.threshold:g}"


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
    seed: int = 42
    origin: dict[str, str] = field(default_factory=dict)

    def v(self, key: str) -> float:
        return self.inputs[key].value

    def with_overrides(self, overrides: dict[str, float]) -> PilotCase:
        inputs = dict(self.inputs)
        for k, val in overrides.items():
            inputs[k] = Sourced(val, "assumed", f"what-if (base {self.inputs[k].value:g})")
        return replace(self, inputs=inputs)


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


def _simulate_shift(case: PilotCase, rng: SeededRNG) -> _Shift:
    v = case.v
    length = v("shift_hours") * 3600.0
    interval = v("arrival_interval_s")
    buffer = int(v("buffer_capacity"))
    autonomy = v("battery_autonomy_min") * 60.0
    s = _Shift(arrived=int(length // interval))

    t = 0.0
    battery = autonomy  # starts each shift charged
    since_cart = 0
    blocked = False  # conveyor currently stopped (buffer full)

    def waiting(at: float) -> int:
        return min(int(at // interval), s.arrived) - s.robot - s.human

    def unavailable(duration: float) -> None:
        """The robot takes nothing for ``duration``: overflow above the buffer goes to a person."""
        nonlocal t, blocked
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
            nxt = (math.floor(t / interval) + 1) * interval
            if nxt >= length:
                break
            battery -= nxt - t
            t = nxt
            blocked = False
            continue

        # one object: up to 1 + retries attempts
        done = False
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
                unavailable(v("cart_swap_s"))
        else:
            # the person takes the object and clears the station
            s.interventions += 1
            s.human += 1
            s.human_s += v("intervention_min") * 60.0
            unavailable(v("intervention_min") * 60.0)

    # objects still waiting at shift end are handed over, not lost
    s.human += max(0, s.arrived - s.robot - s.human)
    return s


def _metrics(case: PilotCase, s: _Shift) -> dict[str, float]:
    hours = case.v("shift_hours")
    return {
        "objects_arrived": s.arrived,
        "robot_objects": s.robot,
        "human_objects": s.human,
        "robot_share": s.robot / s.arrived if s.arrived else 0.0,
        "robot_per_hour": s.robot / hours,
        "target_per_hour": 3600.0 / case.v("arrival_interval_s"),
        "interventions": s.interventions,
        "breakdowns": s.breakdowns,
        "recharges": s.recharges,
        "cart_swaps": s.cart_swaps,
        "conveyor_stops": s.conveyor_stops,
        "human_minutes": s.human_s / 60.0,
        "payload_margin_kg": case.v("robot_payload_kg") - case.v("object_mass_kg"),
    }


@dataclass(frozen=True)
class CaseResult:
    case: PilotCase
    shifts: tuple[dict[str, float], ...]
    fired: dict[str, int]  # rule text -> number of shifts it fired in

    def mean(self, key: str) -> float:
        return sum(m[key] for m in self.shifts) / len(self.shifts)

    @property
    def stop(self) -> bool:
        return any(self.fired.values())


def simulate(case: PilotCase) -> CaseResult:
    rng = SeededRNG(case.seed)
    n = int(case.v("days") * case.v("shifts_per_day"))
    shifts = tuple(_metrics(case, _simulate_shift(case, rng.derive(i))) for i in range(n))
    fired = {r.text(): sum(1 for m in shifts if r.fires(m)) for r in case.stop_rules}
    return CaseResult(case, shifts, fired)


def run_case(case: PilotCase) -> list[tuple[str, CaseResult]]:
    out = [("base case", simulate(case))]
    for name, overrides in case.variants:
        out.append((name, simulate(case.with_overrides(overrides))))
    return out


# --------------------------------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------------------------------

_HEADINGS = {
    "needs_sheet": "From the buyer's needs sheet",
    "provider": "From the robot data provider",
    "assumed": "Assumed (not from any source; to replace with measured or provider values)",
}


def render_report(case: PilotCase, results: list[tuple[str, CaseResult]]) -> str:
    lines = [f"# Pilot case: {case.name}", ""]
    for k, val in case.origin.items():
        lines.append(f"- {k}: {val}")
    lines += ["", "## Inputs, by source", ""]
    for group in SOURCE_GROUPS:
        rows = [(k, s) for k, s in case.inputs.items() if s.source == group]
        lines += [f"### {_HEADINGS[group]}", ""]
        if not rows:
            lines += ["(none)", ""]
            continue
        lines += ["| input | value | note |", "|---|---|---|"]
        lines += [f"| {k} | {s.value:g} | {s.note} |" for k, s in rows]
        lines.append("")
    lines += ["## Stop rules (assumed until the buyer sets them)", ""]
    lines += [f"- stop if {r.text()} in a shift{(' - ' + r.note) if r.note else ''}" for r in case.stop_rules]
    n = len(results[0][1].shifts)
    lines += ["", f"## Results, mean per shift over {n} shifts", ""]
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
    for name, res in results:
        vals = []
        for k in keys:
            x = res.mean(k)
            vals.append(
                f"{x:.1%}" if k == "robot_share" else f"{x:.2f}" if k == "payload_margin_kg" else f"{x:.1f}"
            )
        fired = ", ".join(f"{t} ({c}/{n})" for t, c in res.fired.items() if c) or "none"
        lines.append(f"| {name} | " + " | ".join(vals) + f" | {fired} |")
    lines += [
        "",
        f"Target: {results[0][1].mean('target_per_hour'):.0f} objects per hour. "
        "Payload margin (robot payload minus object mass) is given per run in the table.",
        "",
    ]
    return "\n".join(lines)
