import json
from pathlib import Path

import pytest

from nexus.pilot import PilotCase, Sourced, StopRule, load_case, render_report, run_case, station
from nexus.pilot.station import FIELDS, simulate

BASE = {
    "arrival_interval_s": 30,
    "shifts_per_day": 2,
    "shift_hours": 8,
    "days": 2,
    "object_mass_kg": 1.0,
    "robot_payload_kg": 3.0,
    "battery_autonomy_min": 120,
    "recharge_min": 60,
    "cycle_time_mean_s": 20,
    "cycle_time_sd_s": 3,
    "pick_success_rate": 0.95,
    "retries_before_help": 1,
    "intervention_min": 3,
    "buffer_capacity": 6,
    "cart_capacity": 20,
    "cart_swap_s": 60,
    "human_s_per_object": 8,
    "mtbf_hours": 40,
    "repair_min": 30,
}


def _case(seed=7, rules=(), variants=(), **over):
    vals = {**BASE, **over}
    inputs = {
        k: Sourced(float(v), "needs_sheet" if k == "arrival_interval_s" else "assumed")
        for k, v in vals.items()
    }
    return PilotCase("test", inputs, tuple(rules), tuple(variants), seed)


def test_every_object_is_accounted_for():
    res = simulate(_case())
    for m in res.shifts:
        assert m["robot_objects"] + m["human_objects"] == m["objects_arrived"] == 960


def test_same_seed_same_result_and_seed_matters():
    assert simulate(_case()).shifts == simulate(_case()).shifts
    assert simulate(_case()).shifts != simulate(_case(seed=8)).shifts


def test_perfect_robot_with_endless_battery_takes_everything():
    res = simulate(
        _case(pick_success_rate=1.0, battery_autonomy_min=10_000, mtbf_hours=1e9, cart_capacity=10_000)
    )
    assert all(m["robot_share"] > 0.99 and m["conveyor_stops"] == 0 for m in res.shifts)


def test_long_recharge_overflows_the_buffer_to_a_person():
    fast = simulate(_case(recharge_min=5))
    slow = simulate(_case(recharge_min=120))
    assert slow.mean("robot_share") < fast.mean("robot_share")
    assert slow.mean("human_objects") > fast.mean("human_objects")
    assert slow.mean("conveyor_stops") >= 1


def test_robot_slower_than_arrivals_cannot_keep_up():
    res = simulate(
        _case(cycle_time_mean_s=60, cycle_time_sd_s=0, battery_autonomy_min=10_000, mtbf_hours=1e9)
    )
    assert res.mean("robot_per_hour") <= 61


def test_stop_rules_fire_per_shift():
    rules = [StopRule("payload_margin_kg", "<", 0.5), StopRule("robot_share", "<", 0.01)]
    res = simulate(_case(robot_payload_kg=1.2, rules=rules))
    assert res.fired == {"payload_margin_kg < 0.5": 4, "robot_share < 0.01": 0}
    assert res.stop


def test_variants_are_marked_assumed_and_reported_apart():
    case = _case(variants=[("short recharge", {"recharge_min": 10})])
    results = run_case(case)
    assert [n for n, _ in results] == ["base case", "short recharge"]
    assert results[1][1].case.inputs["recharge_min"].source == "assumed"
    report = render_report(case, results)
    sheet = report.index("From the buyer's needs sheet")
    provider = report.index("From the robot data provider")
    assumed = report.index("Assumed (not from any source")
    assert sheet < provider < assumed
    assert "arrival_interval_s" in report[sheet:provider]
    assert "arrival_interval_s" not in report[assumed : report.index("## Stop rules")]


def test_load_case_validates(tmp_path):
    good = {"name": "x", "inputs": {k: {"value": v, "source": "assumed"} for k, v in BASE.items()}}
    p = tmp_path / "c.json"
    p.write_text(json.dumps(good))
    assert set(load_case(p).inputs) == set(FIELDS)
    bad = dict(good, inputs={k: v for k, v in good["inputs"].items() if k != "mtbf_hours"})
    p.write_text(json.dumps(bad))
    with pytest.raises(ValueError, match="mtbf_hours"):
        load_case(p)
    with pytest.raises(ValueError):
        Sourced(1.0, "guessed")


# --------------------------------------------------------------------------------------------------
# The published case format: schema and example stay in step with the model
# --------------------------------------------------------------------------------------------------

_PILOT_DIR = Path(station.__file__).parent


def test_schema_lists_exactly_the_inputs_and_metrics_the_model_uses():
    schema = json.loads((_PILOT_DIR / "case.schema.json").read_text())
    inputs = schema["properties"]["inputs"]
    assert tuple(inputs["required"]) == FIELDS
    assert set(inputs["properties"]) == set(FIELDS)
    assert set(schema["$defs"]["sourced"]["properties"]["source"]["enum"]) == set(station.SOURCE_GROUPS)
    rule = schema["properties"]["stop_rules"]["items"]["properties"]
    metrics = simulate(_case()).shifts[0]
    assert set(rule["metric"]["enum"]) == set(metrics)
    assert set(rule["op"]["enum"]) == set(StopRule._OPS)
    overrides = schema["properties"]["variants"]["items"]["properties"]["overrides"]["properties"]
    assert set(overrides) == set(FIELDS)


def test_example_case_fits_the_schema_and_runs():
    schema = json.loads((_PILOT_DIR / "case.schema.json").read_text())
    raw = json.loads((_PILOT_DIR / "example_case.json").read_text())
    assert set(raw) <= set(schema["properties"])
    entry = schema["$defs"]["sourced"]["properties"]
    for value in raw["inputs"].values():
        assert set(value) <= set(entry) and value["source"] in entry["source"]["enum"]
    for rule in raw["stop_rules"]:
        assert rule["metric"] in schema["properties"]["stop_rules"]["items"]["properties"]["metric"]["enum"]

    case = load_case(_PILOT_DIR / "example_case.json")
    results = run_case(case)
    assert [name for name, _ in results] == ["base case", "battery swap in 5 min", "pick success 75%"]
    report = render_report(case, results)
    assert "From the buyer's needs sheet" in report and "Assumed" in report
    # nothing in the example may be read as real provider data
    assert "fictional" in case.origin["provider data"].lower()
