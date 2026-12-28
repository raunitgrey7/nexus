"""Reader for the open pilot case format, version 1.0.

The format describes one robot at one fixed station in a file any simulator can read: the station
as the buyer measures it, the robot's values with their origin, the pilot length, the stop rules,
the what-if variants and results blocks of one shape for the forecast and the pilot measurements.

This module turns such a file into a :class:`PilotCase`, writes a forecast back in the results
shape, and compares a forecast with the measurements of a pilot. It refuses to run a file that
still holds an unresolved reference, a value nobody published without an assumption next to it,
or a unit other than the one the registry gives. Every refusal lists all the problems found.

Each autonomy measured by activity carries its own evidence or source, and stop rules are judged
on the values as written. What a pilot measured on site belongs to a sixth group, ``measured``,
allowed only in ``measured_inputs``; a measured autonomy names its activity and replaces that rate
only. The robot may name its ``hardware_revision`` and the maker's ``model_reference``, and a pilot
measured on another hardware revision is not compared. A run over several seeds is written as a
``summary``.

"By reference" means "not printed", not "cannot be estimated". A public output therefore prints
no value that came by reference, withholds a metric that is such a value minus a public one (in
the comparison with a pilot too), and gives its forecast as a ``summary`` only, over at least 20
seeds: no single shift, no seed, no ``seed_values``, no ``against``. Its first seed is drawn at
random and stays with the producer, because with known seeds trying values gives the hidden one
exactly. :func:`exposure` runs that trial for the producer, who tests a file before publishing it.
Any text the format does not fix may be printed as written, so a public run first reads every one
of them and stops when one repeats a referenced value, its own or another entry's, in figures
("5.", "5.0 kg", "1 h 49 min"). It cannot read every wording: whoever writes the file stays
responsible.

A summary carries the outcome of each stop rule (``seeds_fired``); with a key it may also carry
``seed_values`` and ``against``, a run set against another seed by seed.

The format was created together by RoboSelect360 and Nexus and is published under the Apache
License 2.0. The files in ``open_format_examples`` belong to it.
"""

from __future__ import annotations

import copy
import json
import math
import re
import secrets
from dataclasses import replace
from pathlib import Path
from typing import Any

from nexus.pilot.opentext import told
from nexus.pilot.station import (
    DEFAULT_SEED,
    OPEN_GROUPS,
    PUBLIC_MIN_SEEDS,
    WINDOWS,
    CaseResult,
    PilotCase,
    Sourced,
    StopRule,
    run_seeds,
)

#: Seeds stay below 2^53, so that every JSON reader keeps them exact.
SEED_RANGE = 2**53

FORMAT_VERSION = "1.0"
TASK_FAMILIES = ("conveyor_unloading",)
OBJECT_TYPES = ("tote", "carton")
UNITS = ("ratio", "count", "objects", "objects/h", "s", "min", "h", "kg")
ACTIVITIES = ("idle", "walking", "handling", "mixed")
RULE_GROUPS = ("needs_sheet", "assumed")
#: The group of a value a pilot measured on site. Allowed only in a block's ``measured_inputs``.
MEASURED = "measured"

#: Registry of inputs: the block each field lives in and the one unit it is read in.
STATION = {
    "object_mass_kg": "kg",
    "shifts_per_day": "count",
    "shift_hours": "h",
    "buffer_capacity": "objects",
    "cart_capacity": "objects",
    "cart_swap_s": "s",
    "human_s_per_object": "s",
    "retries_before_help": "count",
    "intervention_min": "min",
}
ROBOT = {
    "robot_payload_kg": "kg",
    "battery_autonomy_min": "min",
    "recharge_min": "min",
    "cycle_time_mean_s": "s",
    "cycle_time_sd_s": "s",
    "pick_success_rate": "ratio",
    "mtbf_hours": "h",
    "repair_min": "min",
}
PILOT = {"days": "count"}
#: Whole numbers, and the fields that start at 1: below it there is no shift, or no cart, to run.
WHOLE = ("days", "shifts_per_day", "buffer_capacity", "cart_capacity", "retries_before_help")
AT_LEAST_ONE = ("shifts_per_day", "days", "cart_capacity")
ABOVE_ZERO = (
    "object_mass_kg",
    "shift_hours",
    "robot_payload_kg",
    "battery_autonomy_min",
    "cycle_time_mean_s",
    "mtbf_hours",
)
#: These two go together, one is written for the other: neither is varied.
NOT_VARIED = ("arrival_profile", "shift_hours")
PROFILE_UNIT = "objects/h"
FIELD_BLOCK = {
    **dict.fromkeys(STATION, "station"),
    **dict.fromkeys(ROBOT, "robot"),
    **dict.fromkeys(PILOT, "pilot"),
    "arrival_profile": "station",
}

#: Registry of metrics: unit, how the metric is taken over a day or the pilot, decimals written.
METRICS: dict[str, tuple[str, str, int]] = {
    "objects_arrived": ("objects", "sum", 0),
    "robot_objects": ("objects", "sum", 0),
    "human_objects": ("objects", "sum", 0),
    "robot_share": ("ratio", "recomputed", 3),
    "robot_per_hour": ("objects/h", "recomputed", 1),
    "target_per_hour": ("objects/h", "recomputed", 1),
    "interventions": ("count", "sum", 0),
    "breakdowns": ("count", "sum", 0),
    "recharges": ("count", "sum", 0),
    "cart_swaps": ("count", "sum", 0),
    "conveyor_stops": ("count", "sum", 0),
    "human_minutes": ("min", "sum", 1),
    "payload_margin_kg": ("kg", "constant", 2),
}
_REF_KEYS = ("robot_id", "variant", "field", "dataset_version")
#: The maker's official model of the robot. Nexus does not read it: it only carries it through.
MODEL_KEYS = ("url", "commit")
_REF_PROOF = {"verified": "evidence_id", "manufacturer_claim": "source_id"}


class OpenCaseError(ValueError):
    """The file cannot be run as it is. ``problems`` lists every reason."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def draw_seed(seeds: int = PUBLIC_MIN_SEEDS) -> int:
    """A first seed drawn at random, for a run of ``seeds`` seeds in a row. It stays with the producer."""
    while True:
        seed = secrets.randbelow(SEED_RANGE - seeds)
        if seed != DEFAULT_SEED:
            return seed


def _public_problems(seed: int, seeds: int | None = None) -> list[str]:
    problems = []
    if seed == DEFAULT_SEED:
        problems.append(
            f"a public run cannot start at the default seed {DEFAULT_SEED}: anyone would try it first."
            " Draw one at random (draw_seed) and keep it"
        )
    if seeds is not None and seeds < PUBLIC_MIN_SEEDS:
        problems.append(f"a public result covers at least {PUBLIC_MIN_SEEDS} seeds, this one has {seeds}")
    return problems


def _hidden_metrics(case: PilotCase) -> set[str]:
    """Metrics withheld with a value: the payload margin gives the payload back by one addition."""
    return {"payload_margin_kg"} if "robot_payload_kg" in case.withheld else set()


def rounded(metric: str, value: float) -> float | int:
    """A metric as the registry writes it: counts as integers, the others to their decimals."""
    decimals = METRICS[metric][2]
    return round(value) if decimals == 0 else round(value, decimals)


def _unit(name: str) -> str:
    return {**STATION, **ROBOT, **PILOT, "arrival_profile": PROFILE_UNIT}[name]


def _is_number(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and abs(x) < 1e300


def _is_text(x: Any) -> bool:
    return isinstance(x, str) and bool(x.strip())


def _is_whole(x: Any) -> bool:
    return isinstance(x, int) and _is_number(x)


def _bound_problems(name: str, value: Any) -> list[str]:
    """What the registry says against a figure given for a field, wherever the figure stands."""
    if not _is_number(value):
        return []
    problems = []
    if name in ABOVE_ZERO and value <= 0:
        problems.append(f"{name}: {value:g}, it must be above 0")
    elif name in AT_LEAST_ONE and value < 1:
        problems.append(f"{name}: {value:g}, a run needs one at least")
    elif value < 0:
        problems.append(f"{name}: {value:g} is below 0")
    if name == "pick_success_rate" and value > 1:
        problems.append(f"{name}: {value:g} is over 1; 90% is written 0.9")
    if name in WHOLE and value != int(value):
        problems.append(f"{name}: {value:g} is not a whole number")
    return problems


#: What a leaf of a file may be. A tuple of words stands for one of these words.
_LEAVES: dict[str, Any] = {
    "name": (_is_text, "a name"),
    "text": (lambda x: isinstance(x, str), "a text"),
    "number": (_is_number, "a number"),
    "number or null": (lambda x: x is None or _is_number(x), "a number"),
    "integer": (_is_whole, "a whole number"),
    "whole": (lambda x: _is_number(x) and x == int(x), "a whole number"),
    "count": (lambda x: _is_number(x) and x == int(x) and x >= 1, "a whole number, 1 or more"),
    "elsewhere": (lambda x: False, "allowed here, only in measured_inputs"),
    "anything": (lambda x: not (isinstance(x, dict) and x), "a text"),
}
_RULE = {
    "metric!": tuple(METRICS),
    "op!": tuple(StopRule._OPS),
    "threshold!": "number",
    "window!": tuple(WINDOWS),
}
_FIGURES = {"mean!": "number", "low!": "number", "high!": "number"}
_SLOTS = [{"from_h!": "number", "to_h!": "number", "per_hour!": "number"}]
_ASSUMPTION = {
    "value!": "number",
    "low!": "number",
    "high!": "number",
    "assumed_by!": "name",
    "note": "text",
}
_REF = {**dict.fromkeys((*_REF_KEYS, *_REF_PROOF.values()), "name"), "activity": ACTIVITIES}


_ONE_GROUP = ("assumption", "ref", "value_status", "by_activity")


def _entry_shape(name: str, group: Any) -> dict[str, Any]:
    """The keys an entry may hold. Some belong to one group and are unknown in any other."""
    groups = (*OPEN_GROUPS, "not_published")
    shape: dict[str, Any] = {"unit": "anything", "group!": groups, "note": "text"}
    if group == MEASURED:
        shape["group!"] = "elsewhere"
    if group not in groups:
        # the group is the fault to name: without it, which keys belong here is not known
        return shape | dict.fromkeys(
            ("value", "min", "max", "low", "high", "assumed_by", "slots", *_ONE_GROUP), "anything"
        )
    if name == "arrival_profile":
        return shape | {"slots": _SLOTS} | ({"assumed_by!": "name"} if group == "assumed" else {})
    shape["value"] = "number or null"
    if name == "object_mass_kg":
        shape |= {"min!": "number", "max!": "number"}
    if group == "assumed":
        shape |= _ASSUMPTION
    elif group == "not_published":
        shape |= {"assumption!": _ASSUMPTION}
    elif group in _REF_PROOF:
        shape |= {"ref!": _REF, "value_status": ("by_reference",)}
        if name == "battery_autonomy_min":
            proofs = dict.fromkeys(_REF_PROOF.values(), "name")
            shape["by_activity"] = [{"activity!": ACTIVITIES, "value": "number", **proofs}]
    return shape


def _measured_shape(name: str) -> dict[str, Any]:
    """The keys of an input measured on site. What is missing or out of bounds here keeps the pilot
    from being compared, not the case from being run: see :func:`_with_measured`."""
    shape: dict[str, Any] = {"unit": "anything", "group": "anything", "note": "text"}
    if name == "arrival_profile":
        return shape | {"slots": _SLOTS}
    shape["value"] = "number"
    if name == "object_mass_kg":
        shape |= {"min": "number", "max": "number"}
    if name == "battery_autonomy_min":
        shape["activity"] = ACTIVITIES
    return shape


def _case_shape(raw: dict[str, Any]) -> dict[str, Any]:
    def block(where: str, fields: dict[str, str]) -> dict[str, Any]:
        entries = raw[where] if isinstance(raw.get(where), dict) else {}
        groups = {k: v.get("group") for k, v in entries.items() if isinstance(v, dict)}
        known = {k: g if isinstance(g, str) else None for k, g in groups.items()}
        return {f"{name}!": _entry_shape(name, known.get(name)) for name in fields}

    metrics = dict.fromkeys(METRICS, "number")
    return {
        "format_version!": (FORMAT_VERSION,),
        "case_id!": "name",
        "revision!": "integer",
        "name!": "name",
        "station!": {
            "task_family!": TASK_FAMILIES,
            "object_type!": OBJECT_TYPES,
            **block("station", {**STATION, "arrival_profile": PROFILE_UNIT}),
        },
        "robot!": {
            "robot_id!": "name",
            "variant!": "name",
            "hardware_revision": "name",
            "model_reference": {f"{key}!": "name" for key in MODEL_KEYS},
            **block("robot", ROBOT),
        },
        "pilot!": block("pilot", PILOT),
        "stop_rules": [{**_RULE, "group": RULE_GROUPS, "note": "text"}],
        "variants": [
            {
                "name!": "name",
                "overrides!": {k: "number" for k in FIELD_BLOCK if k not in NOT_VARIED},
            }
        ],
        "results": [
            {
                "kind!": ("forecast", MEASURED),
                "case_revision!": "integer",
                "run!": "name",
                "hardware_revision": "anything",
                "producer!": {"name!": "name", "version": "text", "site": "text", "seed": "whole"},
                "measured_inputs": {name: _measured_shape(name) for name in FIELD_BLOCK},
                "per_shift": [{"shift!": "whole", "metrics!": metrics}],
                "summary": {
                    "seeds!": "count",
                    "shifts_per_seed!": "count",
                    "metrics!": dict.fromkeys(METRICS, _FIGURES),
                    "stop_rules": [{**_RULE, "seeds_fired!": "whole"}],
                    "seed_values": ["whole"],
                    "against": {
                        "run!": "name",
                        "metrics!": dict.fromkeys(
                            METRICS, _FIGURES | {"lower": "number", "higher": "number"}
                        ),
                    },
                },
            }
        ],
    }


#: Lists and objects that say nothing when they are empty.
_NOT_EMPTY = ("by_activity", "slots", "overrides", "metrics", "per_shift")


def _walk(node: Any, shape: Any, at: str, problems: list[str]) -> None:
    """Sets a file against its shape: a key the format does not know, a missing one, a wrong kind."""
    if isinstance(shape, dict):
        if not isinstance(node, dict):
            problems.append(f"{at or 'the file'}: must be an object")
            return
        known = {key.rstrip("!"): inner for key, inner in shape.items()}
        for key, item in node.items():
            here = f"{at}.{key}" if at else str(key)
            if key not in known:
                problems.append(f"{here}: the format has no such key here")
            elif item in ({}, []) and key in _NOT_EMPTY:
                problems.append(f"{here}: is empty")
            else:
                _walk(item, known[key], here, problems)
        missing = [key[:-1] for key in shape if key.endswith("!") and key[:-1] not in node]
        if missing:
            problems.append(f"{at or 'the file'}: missing {', '.join(missing)}")
    elif isinstance(shape, list):
        if not isinstance(node, list):
            problems.append(f"{at}: must be a list")
            return
        for n, item in enumerate(node):
            _walk(item, shape[0], f"{at}[{n}]", problems)
    elif isinstance(shape, tuple):
        if not isinstance(node, str) or node not in shape:
            problems.append(f"{at}: {node!r}, expected one of {shape}")
    else:
        fits, what = _LEAVES[shape]
        if not fits(node):
            problems.append(f"{at}: {node!r} is not {what}")


def _run_names(raw: dict[str, Any]) -> list[str]:
    """Every run a block may name: the base case, each end of each assumption, the variants."""
    ends = [
        f"{name} {end}"
        for where in ("station", "robot", "pilot")
        for name, entry in raw[where].items()
        if isinstance(entry, dict) and entry.get("group") in ("assumed", "not_published")
        if name not in NOT_VARIED
        for end in ("low", "high")
    ]
    return ["base case", *ends, *(v["name"] for v in raw.get("variants", []))]


def _shape_problems(raw: Any) -> list[str]:
    """Whether a file is written as the format says, before the rules that need its values.

    A key the format does not define is refused: a value could otherwise sit in a file without
    anyone checking it. A file that fails here is refused at once, with the place of each fault.
    """
    if not isinstance(raw, dict):
        return ["the file is not a JSON object"]
    problems: list[str] = []
    _walk(raw, _case_shape(raw), "", problems)
    if problems:
        return problems
    names = _run_names(raw)
    problems += [
        f"variant {name!r}: another run has this name" for n, name in enumerate(names) if name in names[:n]
    ]
    for n, block in enumerate(raw.get("results", [])):
        problems += _block_problems(raw, block, names, f"results[{n}]")
    return problems


def _block_problems(raw: dict[str, Any], block: dict[str, Any], names: list[str], at: str) -> list[str]:
    """The rules that link a results block to the case it was run on."""
    problems: list[str] = []
    forecast, current = block["kind"] == "forecast", block["case_revision"] == raw["revision"]
    if "per_shift" not in block and "summary" not in block:
        problems.append(f"{at}: needs per_shift or summary")
    if forecast and "hardware_revision" in block and not _is_text(block["hardware_revision"]):
        problems.append(f"{at}.hardware_revision: {block['hardware_revision']!r} is not a name")
    if forecast and "measured_inputs" in block:
        problems.append(f"{at}: a forecast has no measured_inputs")
    if forecast and current and block["run"] not in names:
        problems.append(f"{at}: {block['run']!r} is not a run of the case")
    summary = block.get("summary")
    if summary is None:
        return problems
    against = summary.get("against", {})
    for name, figures in [*summary["metrics"].items(), *against.get("metrics", {}).items()]:
        if not figures["low"] <= figures["mean"] <= figures["high"]:
            problems.append(f"{at}.summary.{name}: its mean is outside low to high")
    if against and against["run"] not in names:
        problems.append(f"{at}.summary.against: {against['run']!r} is not a run of the case")
    if "seed_values" in summary and len(summary["seed_values"]) != summary["seeds"]:
        problems.append(f"{at}.summary: seed_values must hold one seed per run")
    if forecast:
        told = summary.get("stop_rules", [])
        terms = [[rule[key[:-1]] for key in _RULE] for rule in told]
        if current and terms != [[rule[key[:-1]] for key in _RULE] for rule in raw.get("stop_rules", [])]:
            problems.append(f"{at}.summary: stop_rules must repeat those of the case, in the same order")
        if any(not 0 <= rule["seeds_fired"] <= summary["seeds"] for rule in told):
            problems.append(f"{at}.summary: seeds_fired goes from 0 to the number of seeds")
    return problems


def _ref_text(ref: dict[str, Any]) -> str:
    where = "/".join(str(ref.get(k, "?")) for k in ("robot_id", "variant", "field"))
    proof = "".join(
        f", {label} {ref[key]}"
        for key, label in (("evidence_id", "evidence"), ("source_id", "source"))
        if ref.get(key)
    )
    activity = f", measured while {ref['activity']}" if ref.get("activity") else ""
    return f"ref {where}{proof}, dataset {ref.get('dataset_version', '?')}{activity}"


#: A commit given as a hash is not a figure.
_HASH = re.compile(r"[0-9a-f]{7,40}")
#: Names of a robot and of a version: a figure without a unit is not a value in them.
_NAME_KEYS = ("robot_id", "variant", "field", "dataset_version", "version")


def _same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-9)


def _texts(node: Any, path: str = "", key: str = "") -> list[tuple[str, str, str]]:
    """Every text of a file, with the place it sits at and its key."""
    if isinstance(node, dict):
        return [x for k, item in node.items() for x in _texts(item, f"{path}.{k}" if path else str(k), k)]
    if isinstance(node, list):
        return [x for i, item in enumerate(node) for x in _texts(item, f"{path}[{i}]", key)]
    if not isinstance(node, str) or key == "format_version" or (key == "commit" and _HASH.fullmatch(node)):
        return []
    return [(path, key, node)]


def _has_reference(raw: Any) -> bool:
    """Whether a file is in its public shape: one value at least is given by reference only."""
    blocks = [raw.get(where) for where in ("station", "robot", "pilot")] if isinstance(raw, dict) else []
    return any(
        isinstance(entry, dict)
        and entry.get("value_status") == "by_reference"
        and entry.get("group") in tuple(_REF_PROOF)
        for block in blocks
        if isinstance(block, dict)
        for entry in block.values()
    )


def public_file_problems(raw: dict[str, Any]) -> list[str]:
    """What a file in its public shape may not hold. Empty when the file is not public or is sound.

    A file is in its public shape when a value is given by reference only. It then gives every
    verified value and every claim of the maker this way: hiding one and printing another is a
    fault. No block holds a seed, ``seed_values`` or ``against``. A forecast is a summary over at
    least 20 seeds, and no block shows the payload margin when the payload is by reference: adding
    the heaviest object gives the payload back. Pilot measurements keep their ``per_shift``. This
    needs no key.
    """
    if not _has_reference(raw):
        return []
    if problems := _shape_problems(raw):
        return problems
    for name, entry in raw["robot"].items():
        if isinstance(entry, dict) and entry.get("group") in _REF_PROOF:
            values = [entry.get("value"), *(i.get("value") for i in entry.get("by_activity", []))]
            if any(x is not None for x in values):
                problems.append(f"{name}: prints a value that a public file gives by reference")
    payload_hidden = raw["robot"]["robot_payload_kg"].get("value_status") == "by_reference"
    for n, block in enumerate(raw.get("results", [])):
        at = f"results[{n}], run {block['run']!r}"
        summary = block.get("summary", {})
        shown = set(summary.get("metrics", {})) | set(summary.get("against", {}).get("metrics", {}))
        shown |= {k for shift in block.get("per_shift", []) for k in shift["metrics"]}
        if payload_hidden and "payload_margin_kg" in shown:
            problems.append(f"{at}: shows payload_margin_kg while robot_payload_kg is by reference")
        if not isinstance(block.get("hardware_revision", ""), str):
            problems.append(f"{at}: hardware_revision is not a text")
        if "seed" in block["producer"]:
            problems.append(f"{at}: a public file names no seed")
        problems += [
            f"{at}: {key} is kept with a key, not in a public file"
            for key in ("seed_values", "against")
            if key in summary
        ]
        found = block.get("measured_inputs", {})
        problems += [
            f"{at}: {name} is not given as a measurement, a public file cannot print it"
            for name, entry in found.items()
            if entry.get("group") != MEASURED or entry.get("unit") != _unit(name)
        ]
        if block["kind"] == "forecast":
            if "per_shift" in block:
                problems.append(f"{at}: a public forecast is a summary only, it holds per_shift")
            seeds = summary.get("seeds", 0)
            if seeds < PUBLIC_MIN_SEEDS:
                problems.append(
                    f"{at}: a public result covers at least {PUBLIC_MIN_SEEDS} seeds, not {seeds}"
                )
    return problems


def public_file_verdict(raw: dict[str, Any]) -> list[str]:
    """Everything that keeps a file from being a sound public file, judged without a key.

    What :func:`public_file_problems` finds, and every fault of the file itself. The values that
    are given by reference are not a fault here: they only keep the file from being run.
    """
    if not _has_reference(raw):
        return ["no value is given by reference: this file is not in its public shape"]
    try:
        read_open_case(raw)
    except OpenCaseError as err:
        return [x for x in err.problems if "unresolved reference" not in x]
    return []


def _activity_problems(name: str, raw: dict[str, Any]) -> list[str]:
    """What is wrong with the list of measurements of an entry whose values are by reference."""
    listed = raw.get("by_activity")
    if listed is None:
        return []
    activities = [item.get("activity") for item in listed]
    proof = _REF_PROOF.get(str(raw.get("group")))
    named = (raw.get("ref") or {}).get("activity")
    problems = [
        f"{name}: by_activity names {activity!r}, expected each of {ACTIVITIES} once at most"
        for n, activity in enumerate(activities)
        if activity not in ACTIVITIES or activity in activities[:n]
    ]
    problems += [
        f"{name}: by_activity entry for {item.get('activity')} carries no {proof} of its own"
        for item in listed
        if proof and not _is_text(item.get(proof))
    ]
    if named in ACTIVITIES and named not in activities:
        problems.append(f"{name}: by_activity holds no measurement while {named}")
    return problems


def _entry(
    name: str,
    unit: str,
    raw: Any,
    problems: list[str],
    questions: list[str],
    ranges: dict[str, tuple[float, float]],
) -> Sourced | None:
    if not isinstance(raw, dict):
        problems.append(f"{name}: missing")
        return None
    group = raw.get("group")
    if raw.get("unit") != unit:
        problems.append(f"{name}: unit {raw.get('unit')!r}, the registry gives {unit!r}")
    note = str(raw.get("note", ""))
    ref = raw.get("ref")
    if group in _REF_PROOF:
        missing = [k for k in (*_REF_KEYS, _REF_PROOF[group]) if not _is_text((ref or {}).get(k))]
        if missing:
            problems.append(f"{name}: {group} without ref.{', ref.'.join(missing)}")
        if name == "battery_autonomy_min" and (ref or {}).get("activity") not in ACTIVITIES:
            problems.append(
                f"{name}: ref.activity {(ref or {}).get('activity')!r}, expected one of {ACTIVITIES}"
            )
        if ref:
            note = f"{note} ({_ref_text(ref)})".strip()

    if "value_status" in raw and raw["value_status"] != "by_reference":
        problems.append(f"{name}: unknown value_status {raw['value_status']!r}")
    if raw.get("value_status") == "by_reference":
        if group not in _REF_PROOF:
            problems.append(f"{name}: a value of group {group!r} cannot be given by reference")
        problems += _activity_problems(name, raw)
        problems.append(f"{name}: unresolved reference ({_ref_text(ref or {})}); resolve it with a key first")
        return None

    if group == "not_published":
        questions.append(name)
        assumption = raw.get("assumption")
        if raw.get("value", 0) is not None:
            problems.append(f"{name}: not_published must carry a null value")
        if not isinstance(assumption, dict) or assumption.get("value") is None:
            problems.append(f"{name}: not published and no assumption to run on")
            return None
        raw = {**assumption, "group": "assumed", **{k: raw[k] for k in ("min", "max") if k in raw}}
        group = "assumed"
        note = f"not published by the maker. {assumption.get('note', '')}".strip()

    if group == MEASURED:
        problems.append(f"{name}: group 'measured' is allowed only in measured_inputs")
        return None
    if group not in OPEN_GROUPS:
        problems.append(f"{name}: unknown group {group!r}")
        return None
    if group in _REF_PROOF and name not in ROBOT:
        problems.append(
            f"{name}: group {group!r} is for the robot, the station and the pilot are the buyer's"
        )
    problems += [
        p
        for figure in [raw.get(k) for k in ("value", "low", "high", "min")]
        + [item.get("value") for item in raw.get("by_activity", [])]
        for p in _bound_problems(name, figure)
    ]
    value = raw.get("value")
    if not _is_number(value):
        problems.append(f"{name}: value {value!r} is not a number")
        return None
    if group == "assumed":
        low, high, who = raw.get("low"), raw.get("high"), raw.get("assumed_by")
        if low is None or high is None or not _is_text(who):
            problems.append(f"{name}: an assumption needs low, high and assumed_by")
        elif not low <= value <= high:
            problems.append(f"{name}: value {value:g} outside its own range {low:g} to {high:g}")
        else:
            if name in NOT_VARIED and low != high:
                problems.append(f"{name}: the slots are written for it, so its assumption has no range")
            ranges[name] = (float(low), float(high))
            note = f"{note} (assumed by {who}, range {low:g} to {high:g})".strip()
    return Sourced(float(value), group, note)


def _autonomy(
    raw: dict[str, Any],
    entry: Sourced,
    use: str | None,
    measured: dict[str, Any] | None,
    public: bool,
    problems: list[str],
) -> tuple[Sourced, float | None, str]:
    """The autonomy a run drains on: the entry, the waiting autonomy if any, a line for the report.

    ``measured`` is the autonomy a pilot measured on site. It names its activity and replaces
    that rate only: any other rate stays at the forecast's value and is said not to be measured,
    so the re-run drains the battery the same way the forecast did.
    """
    name = "battery_autonomy_min"
    group = raw.get("group")
    measured_while = (raw.get("ref") or {}).get("activity")
    listed = raw.get("by_activity")
    table: dict[str, float] = {}
    for item in listed or []:
        activity, value = item.get("activity"), item.get("value")
        if activity not in ACTIVITIES or not _is_number(value) or activity in table:
            problems.append(f"{name}: by_activity entry {item!r} is not one number per known activity")
            continue
        table[activity] = float(value)
        proof = _REF_PROOF.get(str(group))
        if proof and not _is_text(item.get(proof)):
            problems.append(f"{name}: by_activity entry for {activity} carries no {proof} of its own")
    if listed is not None and measured_while in ACTIVITIES and measured_while not in table:
        problems.append(f"{name}: by_activity holds no measurement while {measured_while}")
    if measured_while in table and table[measured_while] != entry.value:
        problems.append(
            f"{name}: value {entry.value:g} differs from its by_activity entry"
            f" for {measured_while} ({table[measured_while]:g})"
        )
    if listed is None and use and use != measured_while:
        problems.append(f"{name}: told to use {use!r}, the entry was measured while {measured_while!r}")
    if listed is not None and use and use not in table:
        problems.append(f"{name}: told to use {use!r}, by_activity holds {sorted(table)}")
        use = None

    # the rates this run drains on, before any measurement taken on site
    two = listed is not None and not use and "handling" in table and "idle" in table
    if two:
        rates = {"handling": table["handling"], "idle": table["idle"]}
    else:
        rates = {use or measured_while or "an unstated activity": table[use] if use else entry.value}

    on_site: str | None = None
    if measured is not None and _is_number(measured.get("value")):
        on_site = measured.get("activity")
        if on_site not in ACTIVITIES:
            problems.append(f"measured input {name}: activity {on_site!r}, expected one of {ACTIVITIES}")
            on_site = None
        elif on_site in rates or (not two and measured_while is None):
            rates = {(on_site if k == on_site or not two else k): v for k, v in rates.items()}
            rates[on_site] = float(measured["value"])
        else:
            problems.append(
                f"measured input {name}: measured while {on_site}, the forecast drains on the autonomy"
                f" while {' and '.join(rates)}"
            )
            on_site = None

    def said(activity: str) -> str:
        figure = (
            f"{rates[activity]:g} min"
            if activity == on_site or not public or group not in _REF_PROOF
            else "by reference"
        )
        if on_site is None:
            return figure
        origin = "measured on site" if activity == on_site else "the forecast's value, not measured"
        return f"{figure} ({origin})"

    if two:
        line = f"two rates, {said('handling')} while handling and {said('idle')} while waiting"
        if public and group in _REF_PROOF and on_site is None:
            line = "two rates, one while handling and one while waiting (both by reference)"
        note = f"{entry.note} ({line})".strip()
        source = MEASURED if on_site == "handling" else entry.source
        return Sourced(rates["handling"], source, note), rates["idle"], line
    ((activity, value),) = rates.items()
    line = f"one rate, from the autonomy measured while {activity}"
    if on_site:
        return Sourced(value, MEASURED, f"measured on site during the pilot, while {on_site}"), None, line
    note = (
        f"{entry.note} (run on the {use} measurement)".strip() if use and listed is not None else entry.note
    )
    return Sourced(value, entry.source, note), None, line


def read_open_case(
    raw: dict[str, Any],
    *,
    sensitivity: bool = False,
    seed: int = 42,
    autonomy_activity: str | None = None,
    measured_inputs: dict[str, Any] | None = None,
    public: bool = False,
) -> PilotCase:
    """The case a file describes, ready to run.

    ``measured_inputs`` (from a measured results block) replaces the inputs the forecast ran on by
    what the pilot measured on site. ``public`` withholds every value that came by reference.
    """
    if isinstance(raw, dict) and raw.get("format_version") != FORMAT_VERSION:
        # the only thing that can be said of a file of another version
        raise OpenCaseError(
            [f"format_version {raw.get('format_version')!r}, this reader knows {FORMAT_VERSION!r}"]
        )
    if shape := _shape_problems(raw):
        raise OpenCaseError(shape)
    problems = public_file_problems(raw)
    raw = _with_measured(raw, measured_inputs or {})
    problems += raw.pop("_problems", [])
    on_site = measured_inputs or {}
    questions: list[str] = []
    ranges: dict[str, tuple[float, float]] = {}
    problems += [f"{key}: missing" for key in ("case_id", "name") if not _is_text(raw.get(key))]
    if not _is_whole(raw.get("revision")):
        problems.append("revision: must be a whole number")
    station, robot, pilot = raw.get("station") or {}, raw.get("robot") or {}, raw.get("pilot") or {}
    if station.get("task_family") not in TASK_FAMILIES:
        problems.append(
            f"station.task_family {station.get('task_family')!r}, expected one of {TASK_FAMILIES}"
        )
    if station.get("object_type") not in OBJECT_TYPES:
        problems.append(f"station.object_type {station.get('object_type')!r}, expected one of {OBJECT_TYPES}")
    if autonomy_activity and autonomy_activity not in ACTIVITIES:
        problems.append(f"autonomy activity {autonomy_activity!r}, expected one of {ACTIVITIES}")
    if public:
        problems += _public_problems(seed)
    problems += [f"robot.{key}: missing" for key in ("robot_id", "variant") if not _is_text(robot.get(key))]
    hardware, model = robot.get("hardware_revision"), robot.get("model_reference")
    if "hardware_revision" in robot and not _is_text(hardware):
        problems.append(f"robot.hardware_revision {hardware!r} is not a name")
    if "model_reference" in robot and not (
        isinstance(model, dict) and all(_is_text(model.get(k)) for k in MODEL_KEYS)
    ):
        problems.append(f"robot.model_reference needs {' and '.join(MODEL_KEYS)}")

    inputs: dict[str, Sourced] = {}
    for block, fields in ((station, STATION), (robot, ROBOT), (pilot, PILOT)):
        for name, unit in fields.items():
            got = _entry(name, unit, block.get(name), problems, questions, ranges)
            if got is not None:
                inputs[name] = got

    for name in on_site:
        if name in inputs and name != "battery_autonomy_min":
            note = f"measured on site during the pilot. {on_site[name].get('note', '')}".strip()
            inputs[name] = Sourced(inputs[name].value, MEASURED, note)
    by_reference = frozenset(
        name
        for block in (station, robot, pilot)
        for name, entry in block.items()
        if isinstance(entry, dict) and entry.get("ref") and name in inputs and name not in on_site
    )

    idle_autonomy, drain = None, ""
    if "battery_autonomy_min" in inputs:
        inputs["battery_autonomy_min"], idle_autonomy, drain = _autonomy(
            robot["battery_autonomy_min"],
            inputs["battery_autonomy_min"],
            autonomy_activity,
            on_site.get("battery_autonomy_min"),
            public,
            problems,
        )
        if inputs["battery_autonomy_min"].source == MEASURED:
            by_reference -= {"battery_autonomy_min"}

    mass = station.get("object_mass_kg") or {}
    mass_max: float | None = mass.get("max")
    if _is_number(mass.get("min")) and mass_max is not None and _is_number(mass_max):
        usual = inputs["object_mass_kg"].value if "object_mass_kg" in inputs else mass["min"]
        if not mass["min"] <= usual <= mass_max:
            problems.append("object_mass_kg: value outside min to max")
    else:
        problems.append("object_mass_kg: needs min and max")
        mass_max = None

    profile_raw = station.get("arrival_profile") or {}
    slots = profile_raw.get("slots") if isinstance(profile_raw, dict) else None
    profile: tuple[tuple[float, float, float], ...] = ()
    if profile_raw.get("group") not in RULE_GROUPS:
        problems.append(f"arrival_profile: group {profile_raw.get('group')!r}, expected one of {RULE_GROUPS}")
    if not slots:
        problems.append("arrival_profile: needs slots")
    else:
        if profile_raw.get("unit") != PROFILE_UNIT:
            problems.append(
                f"arrival_profile: unit {profile_raw.get('unit')!r}, the registry gives {PROFILE_UNIT!r}"
            )
        profile = tuple((float(x["from_h"]), float(x["to_h"]), float(x["per_hour"])) for x in slots)
        edge = 0.0
        for from_h, to_h, _ in profile:
            if not _same(from_h, edge) or to_h <= from_h:
                problems.append(f"arrival_profile: slot {from_h:g} to {to_h:g} h leaves a gap or overlaps")
            edge = to_h
        if any(per_hour < 0 for *_, per_hour in profile):
            problems.append("arrival_profile: a slot has a negative rate")
        if "shift_hours" in inputs and not _same(edge, inputs["shift_hours"].value):
            problems.append(
                f"arrival_profile: ends at {edge:g} h, the shift lasts {inputs['shift_hours'].value:g} h"
            )

    rules: list[StopRule] = []
    for r in raw.get("stop_rules", []):
        metric, group = r.get("metric"), r.get("group", "assumed")
        wrong = [
            text
            for bad, text in (
                (metric not in METRICS, f"metric {metric!r} is not in the registry"),
                (r.get("op") not in StopRule._OPS, f"op {r.get('op')!r}"),
                (r.get("window") not in WINDOWS, f"window {r.get('window')!r}, expected one of {WINDOWS}"),
                (group not in RULE_GROUPS, f"group {group!r}, expected one of {RULE_GROUPS}"),
                (not _is_number(r.get("threshold")), f"threshold {r.get('threshold')!r} is not a number"),
            )
            if bad
        ]
        if wrong:
            problems += [f"stop rule on {metric}: {text}" for text in wrong]
            continue
        rules.append(StopRule(metric, r["op"], float(r["threshold"]), group, r.get("note", ""), r["window"]))
    variants = [
        (v["name"], {k: float(x) for k, x in v["overrides"].items()}) for v in raw.get("variants", [])
    ]
    for name, overrides in variants:
        unknown = [k for k in overrides if k not in {**STATION, **ROBOT, **PILOT}]
        if unknown:
            problems.append(f"variant {name!r}: overrides unknown fields {unknown}")
        problems += [f"variant {name!r}: {p}" for k, x in overrides.items() for p in _bound_problems(k, x)]
    if public:
        # notes and names are printed as written, and so is a what-if: none may carry a value that
        # came by reference, its own or another entry's
        referenced: dict[str, list[float]] = {}
        for block, fields in ((station, STATION), (robot, ROBOT), (pilot, PILOT)):
            for name, entry in block.items():
                if name in fields and isinstance(entry, dict) and entry.get("ref"):
                    values = [entry.get("value"), *(i.get("value") for i in entry.get("by_activity") or [])]
                    referenced[name] = [float(x) for x in values if _is_number(x)]
        units = {**STATION, **ROBOT, **PILOT}
        problems += [
            f"{where}: repeats a value of {name} that came by reference; reword it"
            for where, key, text in _texts(raw)
            for name, values in sorted(referenced.items())
            if any(told(text, x, units[name], bare=key not in _NAME_KEYS) for x in values)
        ]
        problems += [
            f"variant {label!r}: sets {name} to a value that came by reference"
            for name in sorted(by_reference)
            for label, overrides in variants
            if any(_same(overrides[name], x) for x in referenced[name] if name in overrides)
        ]

    if sensitivity:
        for name, (low, high) in ranges.items():
            # an end of the range that is the value itself would only repeat the base case
            value = inputs[name].value
            variants += [(f"{name} low", {name: low})] if low != value else []
            variants += [(f"{name} high", {name: high})] if high != value else []

    if problems:
        raise OpenCaseError(problems)

    arrivals = sum((to_h - from_h) * per_hour for from_h, to_h, per_hour in profile)
    inputs["arrival_interval_s"] = Sourced(
        inputs["shift_hours"].value * 3600.0 / arrivals,
        MEASURED if "arrival_profile" in on_site else str(profile_raw.get("group", "needs_sheet")),
        "mean interval, derived from the arrival profile: "
        + ", ".join(f"{a:g} to {b:g} h at {r:g}/h" for a, b, r in profile),
    )
    heaviest = f"(range {mass['min']:g} to {mass_max:g} kg; margin taken on the heaviest)"
    inputs["object_mass_kg"] = Sourced(
        inputs["object_mass_kg"].value,
        inputs["object_mass_kg"].source,
        f"{inputs['object_mass_kg'].note} {heaviest}".strip(),
    )
    origin = {
        "format": f"open pilot case format {FORMAT_VERSION}",
        "case": f"{raw['case_id']}, revision {raw['revision']}",
        "station": f"{station['task_family']}, object type {station['object_type']}",
        "battery drain": drain,
    }
    if hardware:
        origin["hardware revision"] = hardware
    if model:
        origin["maker's model of the robot"] = (
            f"{model['url']} at commit {model['commit']} (carried through; this simulator does not read it)"
        )
    if questions:
        origin["not published, to ask the seller"] = ", ".join(questions)
    return PilotCase(
        raw["name"],
        inputs,
        tuple(rules),
        tuple(variants),
        seed,
        origin,
        profile,
        float(mass_max) if mass_max is not None else None,
        (*OPEN_GROUPS, MEASURED) if on_site else OPEN_GROUPS,
        idle_autonomy,
        {k: decimals for k, (_, _, decimals) in METRICS.items()},
        withheld=by_reference if public else frozenset(),
        public=public,
    )


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    twice = sorted({key for key in keys if keys.count(key) > 1})
    if twice:
        raise OpenCaseError([f"the key {key!r} is written twice in one object" for key in twice])
    return dict(pairs)


def _no_constant(name: str) -> Any:
    raise OpenCaseError([f"{name} is not a JSON number"])


def load_raw_case(path: str | Path) -> dict[str, Any]:
    """The file as it is written. A key written twice is refused: one of its values would be lost."""
    text = Path(path).read_text(encoding="utf-8-sig")
    raw: dict[str, Any] = json.loads(text, object_pairs_hook=_once, parse_constant=_no_constant)
    return raw


def load_open_case(path: str | Path, **options: Any) -> PilotCase:
    return read_open_case(load_raw_case(path), **options)


def is_open_case(path: str | Path) -> bool:
    return "format_version" in json.loads(Path(path).read_text(encoding="utf-8-sig"))


def summary_figure(metric: str, value: float) -> float:
    """A figure of a summary: one decimal for a count, the registry's decimals for the others."""
    return round(value, max(METRICS[metric][2], 1))


def forecast_blocks(
    results: list[tuple[str, CaseResult]],
    *,
    revision: int,
    version: str,
    runs: list[list[tuple[str, CaseResult]]] | None = None,
    public: bool = False,
) -> list[dict[str, Any]]:
    """The runs as ``results`` entries of kind ``forecast``, one per run, base case first.

    ``runs`` holds the same runs once per seed, first seed first. With several seeds a block
    carries a ``summary``: each seed gives one figure per metric, its mean per shift, and the
    summary gives the mean, the lowest and the highest of those figures. It also says in how many
    seeds each stop rule fired, since a summary holds no shift to judge a rule on.

    With a key the block keeps more: the shifts of the first seed under the seed ``producer``
    names, the seeds the summary covers (``seed_values``), and for every run but the base case
    ``against``, the run minus the base case seed by seed.

    A public block carries the summary only, over at least 20 seeds that do not start at the
    default one: the result of known seeds can be matched exactly by trying values. When the
    payload came by reference the payload margin is left out too.
    """
    runs = runs or [results]
    case = results[0][1].case
    if public:
        problems = _public_problems(case.seed, len(runs))
        if problems:
            raise OpenCaseError(problems)
    hidden = _hidden_metrics(case)
    shown = [k for k in METRICS if k not in hidden]

    def figures(values: list[float], k: str) -> dict[str, float]:
        return {
            "mean": summary_figure(k, sum(values) / len(values)),
            "low": summary_figure(k, min(values)),
            "high": summary_figure(k, max(values)),
        }

    blocks = []
    for i, (name, res) in enumerate(results):
        producer: dict[str, Any] = {"name": "Nexus", "version": version}
        block: dict[str, Any] = {
            "kind": "forecast",
            "case_revision": revision,
            "run": name,
            "producer": producer,
        }
        if len(runs) > 1 or public:
            summary: dict[str, Any] = {"seeds": len(runs), "shifts_per_seed": len(res.shifts)}
            if not public:
                summary["seed_values"] = [one[i][1].case.seed for one in runs]
            summary["metrics"] = {k: figures([one[i][1].mean(k) for one in runs], k) for k in shown}
            summary["stop_rules"] = [
                {
                    "metric": r.metric,
                    "op": r.op,
                    "threshold": int(r.threshold) if r.threshold.is_integer() else r.threshold,
                    "window": r.window,
                    "seeds_fired": sum(1 for one in runs if one[i][1].fired[r.text()]),
                }
                for r in res.case.stop_rules
            ]
            if not public and i > 0:
                gaps = {k: [one[i][1].mean(k) - one[0][1].mean(k) for one in runs] for k in shown}
                summary["against"] = {
                    "run": results[0][0],
                    "metrics": {
                        k: {
                            **figures(d, k),
                            "lower": sum(1 for x in d if x < 0),
                            "higher": sum(1 for x in d if x > 0),
                        }
                        for k, d in gaps.items()
                    },
                }
            block["summary"] = summary
        if not public:
            producer["seed"] = res.case.seed
            block["per_shift"] = [
                {"shift": n + 1, "metrics": {k: rounded(k, x) for k, x in m.items()}}
                for n, m in enumerate(res.shifts)
            ]
        blocks.append(block)
    return blocks


# --------------------------------------------------------------------------------------------------
# Forecast against the pilot
# --------------------------------------------------------------------------------------------------


def measured_blocks(raw: dict[str, Any]) -> list[dict[str, Any]]:
    return [b for b in raw.get("results", []) if b.get("kind") == "measured"]


def _with_measured(raw: dict[str, Any], measured: dict[str, Any]) -> dict[str, Any]:
    """A copy of the case with the inputs measured on site in place; problems under ``_problems``."""
    if not measured:
        return {k: v for k, v in raw.items() if k != "_problems"}
    out = copy.deepcopy(raw)
    problems: list[str] = []
    for name, entry in measured.items():
        where = FIELD_BLOCK.get(name)
        if where is None:
            problems.append(f"measured input {name!r} is not in the registry")
            continue
        if not isinstance(entry, dict) or entry.get("group") != MEASURED:
            problems.append(f"measured input {name}: must be an entry of group 'measured'")
            continue
        if name == "battery_autonomy_min":
            if not _is_number(entry.get("value")):
                problems.append(f"measured input {name}: value {entry.get('value')!r} is not a number")
            problems += [f"measured input {p}" for p in _bound_problems(name, entry.get("value"))]
            if entry.get("unit") != ROBOT[name]:
                problems.append(
                    f"measured input {name}: unit {entry.get('unit')!r}, expected {ROBOT[name]!r}"
                )
            continue  # replaces one rate of the entry the forecast ran on, see _autonomy
        out[where][name] = {**entry, "group": "needs_sheet"}
    out["_problems"] = problems
    return out


def with_measured_inputs(raw: dict[str, Any], block: dict[str, Any], **options: Any) -> PilotCase:
    """The case with the inputs measured on site in place of the ones the forecast ran on."""
    return read_open_case(raw, measured_inputs=block.get("measured_inputs") or {}, **options)


def _mean(result: CaseResult, key: str, shifts: list[int]) -> float:
    return sum(result.shifts[i][key] for i in shifts) / len(shifts)


def compare_with_measured(raw: dict[str, Any], *, seeds: int = 1, **options: Any) -> list[dict[str, Any]]:
    """For each measured block: the forecast, the forecast re-run on the measured inputs, the pilot.

    The step from the first to the second is what wrong inputs explain. The step from the second
    to the third is what the inputs do not explain: the model, something nobody measured, or
    chance. With several seeds the first two are means over the seeds, and the re-run also gives
    its lowest and highest seed over as many shifts as the pilot measured, so the part that is
    not explained can be set against what chance alone moves.
    """
    out = []
    base = read_open_case(raw, **options)
    if base.public and seeds < PUBLIC_MIN_SEEDS:
        raise OpenCaseError(_public_problems(base.seed, seeds))
    known = {"base case", *(label for label, _ in base.variants)}
    if any(block["run"] not in known for block in measured_blocks(raw)):
        # the pilot was run at one end of an assumption: those runs are only made when asked for
        options["sensitivity"] = True
        base = read_open_case(raw, **options)
    hidden = _hidden_metrics(base)
    forecasts = [dict(one) for one in run_seeds(base, seeds)]
    for block in measured_blocks(raw):
        run = block.get("run", "base case")
        problems = []
        if block.get("case_revision") != raw.get("revision"):
            problems.append(
                f"measured block was taken on revision {block.get('case_revision')},"
                f" the case is at {raw.get('revision')}"
            )
        if run in _run_names(raw) and run not in forecasts[0]:
            run = "base case"  # that end of the assumption is the value itself
        if run not in forecasts[0]:
            problems.append(f"measured block names run {run!r}, the case has {sorted(forecasts[0])}")
        described = (raw.get("robot") or {}).get("hardware_revision")
        on_site = block.get("hardware_revision")
        if "hardware_revision" in block and not _is_text(on_site):
            problems.append(f"measured block: hardware_revision {on_site!r} is not a name")
        elif on_site and described and on_site != described:
            problems.append(
                f"measured block was taken on hardware revision {on_site!r}, the case describes {described!r}"
            )
        found = block.get("measured_inputs", {})
        if not isinstance(found, dict):
            problems.append("measured block: measured_inputs must be an object")
        else:
            problems += [
                f"measured input {k}: must be an entry of group 'measured'"
                for k, v in found.items()
                if not isinstance(v, dict)
            ]
        shifts = [s.get("metrics", {}) for s in block.get("per_shift", [])]
        names = [k for k in METRICS if shifts and all(k in m for m in shifts)]
        withheld = [k for k in names if k in hidden]
        names = [k for k in names if k not in hidden]
        unknown = sorted({k for m in shifts for k in m if k not in METRICS})
        if unknown:
            problems.append(f"measured metrics not in the registry: {unknown}")
        if not names:
            problems.append("measured block has no metric present in every shift")
        if problems:
            raise OpenCaseError(problems)
        measured_case = with_measured_inputs(raw, block, **options)
        reruns = [dict(one) for one in run_seeds(measured_case, seeds)]
        every = list(range(len(forecasts[0][run].shifts)))
        same = every[: len(shifts)] or every  # as many shifts as the pilot measured
        # an assumption measured on site is not one any more: its two ends are the base case now
        rerun = run if run in reruns[0] else "base case"
        rows = []
        for k in names:
            chance = [_mean(one[rerun], k, same) for one in reruns]
            rows.append(
                {
                    "metric": k,
                    "forecast": sum(_mean(one[run], k, every) for one in forecasts) / seeds,
                    "forecast_on_measured_inputs": sum(_mean(one[rerun], k, every) for one in reruns) / seeds,
                    "measured": sum(s[k] for s in shifts) / len(shifts),
                    "rerun_low": min(chance),
                    "rerun_high": max(chance),
                }
            )
        inputs = {}
        for k, v in (block.get("measured_inputs") or {}).items():
            used = base.inputs[k].value if k in base.inputs else None
            if k == "battery_autonomy_min" and v.get("activity") == "idle" and base.idle_autonomy_min:
                used = base.idle_autonomy_min
            activity = f" while {v['activity']}" if v.get("activity") else ""
            inputs[k + activity] = (v.get("value"), None if k in base.withheld else used)
        out.append(
            {
                "run": run,
                "shifts": len(shifts),
                "seeds": seeds,
                "inputs": inputs,
                "battery": measured_case.origin["battery drain"],
                "withheld": withheld,
                "rows": rows,
            }
        )
    return out


def render_comparison(comparisons: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for c in comparisons:
        seeds = c.get("seeds", 1)
        lines += [f"## Forecast against the pilot: {c['run']}", ""]
        lines.append(f"Measured over {c['shifts']} shifts; every figure is a mean per shift.")
        lines.append("")
        for name, (measured, used) in c["inputs"].items():
            if used is not None and _is_number(measured):
                lines.append(f"- {name}: measured {measured:g}, the forecast ran on {used:g}")
            else:
                lines.append(f"- {name}: measured on site")
        lines.append(f"- battery drain of the re-run: {c['battery']}")
        lines += [
            f"- {k}: not compared here, the forecast's figure would give back a value that came by reference"
            for k in c.get("withheld", [])
        ]
        head = (
            "| metric | forecast | forecast on the measured inputs | measured"
            " | explained by the inputs | not explained |"
        )
        if seeds > 1:
            lines += [
                "",
                f"Forecast and re-run are means over {seeds} seeds. The range is the re-run's lowest"
                f" and highest seed over {c['shifts']} shifts, the number the pilot measured: what"
                " chance alone moves. Beyond it is the distance from the measurement to that range.",
            ]
            head += " re-run, lowest to highest seed | beyond chance |"
        lines += ["", head, "|---" * (head.count("|") - 1) + "|"]
        for row in c["rows"]:
            d = max(METRICS[row["metric"]][2], 1)
            f, r, m = row["forecast"], row["forecast_on_measured_inputs"], row["measured"]
            line = (
                f"| {row['metric']} | {f:.{d}f} | {r:.{d}f} | {m:.{d}f} | {r - f:+.{d}f} | {m - r:+.{d}f} |"
            )
            if seeds > 1:
                low, high = row["rerun_low"], row["rerun_high"]
                beyond = m - low if m < low else m - high if m > high else 0.0
                line += f" {low:.{d}f} to {high:.{d}f} | {beyond:+.{d}f} |"
            lines.append(line)
        lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------------------------------
# What a public summary gives away
# --------------------------------------------------------------------------------------------------


def _sd(values: list[float]) -> float:
    mean = sum(values) / len(values)
    return math.sqrt(sum((x - mean) ** 2 for x in values) / (len(values) - 1))


def exposure(
    runs: list[list[tuple[str, CaseResult]]],
    *,
    steps: int = 20,
    span: float = 0.5,
    own_seed: int | None = None,
) -> list[dict[str, Any]]:
    """For each hidden value of a public run: the values a reader could not tell from the true one.

    A reader holds the public summary, the open model and the printed inputs. They try a value
    for the hidden input, run their own seeds and keep the value when every public mean agrees
    with the summary within what chance moves, and no stop rule that fired in every seed (or in
    none) does the opposite. ``runs`` is the public run, once per seed; the trial goes from
    ``1 - span`` to ``1 + span`` times the true value in ``2 * steps + 1`` values.

    A few seeds with a long repair can move a mean further than the usual allowance. So the
    allowance is never tighter than what the true value itself needs on the reader's seeds
    (``stretch`` above 1 says by how much): a value is kept when it fits no worse than the truth.

    The answer names the hidden values: it is for the producer, never for the public file.
    """
    case, n = runs[0][0][1].case, len(runs)
    hidden = _hidden_metrics(case)
    shown = [k for k in METRICS if k not in hidden]
    count = len(runs[0])
    published = [
        {k: summary_figure(k, sum(one[i][1].mean(k) for one in runs) / n) for k in shown}
        for i in range(count)
    ]
    fired = [
        {r.text(): sum(1 for one in runs if one[i][1].fired[r.text()]) for r in case.stop_rules}
        for i in range(count)
    ]
    own = own_seed if own_seed is not None else (case.seed + 2**40) % (SEED_RANGE - n)

    targets: list[tuple[str, float]] = [(name, case.v(name)) for name in sorted(case.withheld)]
    if "battery_autonomy_min" in case.withheld and case.idle_autonomy_min:
        targets.append(("battery_autonomy_min while waiting", case.idle_autonomy_min))

    def misfit(candidate: PilotCase) -> float:
        """How far the candidate sits from the summary, in allowances; above 1 is beyond chance."""
        mine = run_seeds(replace(candidate, seed=own, public=False), n)
        worst = 0.0
        for i in range(count):
            for text, times in fired[i].items():
                theirs = sum(1 for one in mine if one[i][1].fired[text])
                if (times == 0 and theirs == n) or (times == n and theirs == 0):
                    return math.inf
            for k in shown:
                values = [one[i][1].mean(k) for one in mine]
                allowance = 2.6 * math.sqrt(2) * _sd(values) / math.sqrt(n)
                allowance += 0.5 * 10 ** -max(METRICS[k][2], 1)
                worst = max(worst, abs(sum(values) / n - published[i][k]) / allowance)
        return worst

    stretch = max(1.0, misfit(case))
    out = []
    for name, value in targets:
        tried = [value * (1 - span + span * j / steps) for j in range(2 * steps + 1)]
        kept = []
        for x in tried:
            if name.endswith("while waiting"):
                candidate = replace(case, idle_autonomy_min=x)
            else:
                old = case.inputs[name]
                candidate = replace(case, inputs={**case.inputs, name: Sourced(x, old.source, old.note)})
            if x == value or misfit(candidate) <= stretch:
                kept.append(x)
        out.append(
            {
                "input": name,
                "value": value,
                "tried": (tried[0], tried[-1], len(tried)),
                "fits": (min(kept), max(kept), len(kept)),
                "seeds": n,
                "stretch": stretch,
            }
        )
    return out


def render_exposure(found: list[dict[str, Any]]) -> str:
    """The trial as a table. It names the hidden values: for the producer only."""
    lines = [
        "## What this public summary gives away",
        "",
        "For the producer only: this page names the values that came by reference. Do not publish it.",
        "",
        "A reader holds the public summary, the open model and the printed inputs. They try values of"
        " a hidden input on their own seeds and keep those the summary cannot rule out. A narrow"
        " range means the summary nearly gives the value; a range that reaches both ends of what"
        " was tried means the summary does not place it.",
        "",
        "| hidden input | true value | values the summary cannot rule out | tried |",
        "|---|---|---|---|",
    ]
    for f in found:
        low, high, count = f["tried"]
        tried = f"{low:g} to {high:g} ({count} values, {f['seeds']} seeds each)"
        a, b, k = f["fits"]
        kept = f"{a:g} to {b:g} ({k} of {count})"
        if a == low and b == high:
            kept += ", the whole range tried: not placed"
        elif a == low:
            kept += ", no lower bound in the range tried"
        elif b == high:
            kept += ", no upper bound in the range tried"
        lines.append(f"| {f['input']} | {f['value']:g} | {kept} | {tried} |")
    lines.append("")
    stretch = max((f.get("stretch", 1.0) for f in found), default=1.0)
    if stretch > 1:
        lines += [
            f"On the reader's seeds the true values themselves sat {stretch:.1f} times beyond the usual"
            " allowance for chance: these seeds hold an unusual shift, a long repair for example. The"
            " allowance was widened by that much, so every value above fits no worse than the truth.",
            "",
        ]
    return "\n".join(lines)
