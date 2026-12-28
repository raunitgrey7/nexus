"""The open pilot case format, version 1.0: what the reader accepts, refuses and writes back."""

import copy
import json
import math
from pathlib import Path

import pytest

from nexus.pilot import PilotCase, Sourced, StopRule, load_case, run_case, station
from nexus.pilot.openformat import (
    METRICS,
    SEED_RANGE,
    OpenCaseError,
    compare_with_measured,
    draw_seed,
    exposure,
    forecast_blocks,
    load_open_case,
    load_raw_case,
    public_file_problems,
    public_file_verdict,
    read_open_case,
    render_comparison,
    render_exposure,
    with_measured_inputs,
)
from nexus.pilot.opentext import told
from nexus.pilot.station import (
    aggregate,
    as_written,
    differences,
    render_spread,
    run_seeds,
    simulate,
    spread,
)

_DIR = Path(station.__file__).parent
RAW = json.loads((_DIR / "example_open_case.json").read_text())
#: A first seed as a public run would draw it: anything but the default.
DRAWN = 7_301_554_208_611


def _raw(**station_changes):
    raw = copy.deepcopy(RAW)
    raw["station"].update(station_changes)
    return raw


def _flat(per_hour=100.0):
    return {
        "unit": "objects/h",
        "group": "needs_sheet",
        "slots": [{"from_h": 0, "to_h": 8, "per_hour": per_hour}],
    }


def test_the_example_runs_and_keeps_the_four_groups_apart():
    case = load_open_case(_DIR / "example_open_case.json")
    assert case.inputs["battery_autonomy_min"].source == "verified"
    assert case.inputs["robot_payload_kg"].source == "manufacturer_claim"
    assert "measured while handling" in case.inputs["battery_autonomy_min"].note
    report = station.render_report(case, run_case(case))
    verified = report.index("Verified (independent")
    claim = report.index("Manufacturer claim")
    assumed = report.index("Assumed (not from any source")
    assert verified < claim < assumed
    assert "robot_payload_kg" in report[claim:assumed] and "robot_payload_kg" not in report[verified:claim]


def test_a_flat_profile_gives_the_same_run_as_the_fixed_interval_file():
    flat = simulate(read_open_case(_raw(arrival_profile=_flat()), autonomy_activity="handling"))
    legacy = load_case(_DIR / "example_case.json")
    old = simulate(legacy)

    def without_margin(shifts):
        return [{k: v for k, v in m.items() if k != "payload_margin_kg"} for m in shifts]

    assert without_margin(flat.shifts) == without_margin(old.shifts)


def test_a_peak_at_the_same_mean_flow_costs_throughput():
    flat = simulate(read_open_case(_raw(arrival_profile=_flat())))
    peak = simulate(read_open_case(_raw()))
    assert flat.mean("objects_arrived") == peak.mean("objects_arrived") == 800
    assert peak.mean("robot_per_hour") < flat.mean("robot_per_hour") - 3
    assert peak.mean("human_objects") > flat.mean("human_objects")


def test_the_payload_margin_is_taken_on_the_heaviest_object():
    case = read_open_case(_raw())
    assert case.mass_max_kg == 3.2
    assert simulate(case).shifts[0]["payload_margin_kg"] == pytest.approx(5 - 3.2)


def test_a_value_nobody_published_runs_on_its_assumption_and_is_listed_for_the_seller():
    case = read_open_case(_raw())
    assert case.inputs["recharge_min"] == Sourced(
        60.0,
        "assumed",
        "not published by the maker. estimated from battery and charger ratings (assumed by Nexus, range 45 to 120)",
    )
    assert case.origin["not published, to ask the seller"] == "recharge_min, mtbf_hours, repair_min"


def test_the_reader_refuses_and_names_every_problem_at_once():
    raw = _raw()
    raw["robot"]["battery_autonomy_min"] = {
        "unit": "min",
        "group": "verified",
        "value_status": "by_reference",
        "ref": dict(RAW["robot"]["battery_autonomy_min"]["ref"]),
    }
    raw["station"]["shift_hours"]["unit"] = "min"
    raw["robot"]["pick_success_rate"]["low"] = 0.95
    raw["station"]["arrival_profile"]["slots"][2]["to_h"] = 7
    with pytest.raises(OpenCaseError) as err:
        read_open_case(raw)
    text = "\n".join(err.value.problems)
    assert "battery_autonomy_min: unresolved reference (ref robot-r1/base/autonomy_measured" in text
    assert "shift_hours: unit 'min', the registry gives 'h'" in text
    assert "pick_success_rate: value 0.9 outside its own range 0.95 to 0.97" in text
    assert "arrival_profile: ends at 7 h, the shift lasts 8 h" in text
    assert "robot_payload_kg: prints a value that a public file gives by reference" in text
    assert len(err.value.problems) == 5

    # what is written wrong comes first: the rules that need the values are judged after it
    del raw["robot"]["recharge_min"]["assumption"]
    raw["stop_rules"][0]["window"] = "week"
    raw["remarks"] = "none"
    with pytest.raises(OpenCaseError) as err:
        read_open_case(raw)
    assert err.value.problems == [
        "robot.recharge_min: missing assumption",
        "stop_rules[0].window: 'week', expected one of ('shift', 'day', 'pilot')",
        "remarks: the format has no such key here",
    ]


def test_sensitivity_adds_a_low_and_a_high_run_per_assumption():
    case = read_open_case(_raw(), sensitivity=True)
    names = [name for name, _ in case.variants]
    assert names[0] == "battery swap in 5 min"
    assert "pick_success_rate low" in names and "repair_min high" in names
    assert len(names) == 1 + 2 * 8


def test_stop_rules_are_judged_over_a_shift_a_day_or_the_pilot():
    case = read_open_case(_raw())
    res = simulate(case)
    assert res.windows == {
        "robot_share < 0.8 over a day": 5,
        "interventions > 12": 10,
        "payload_margin_kg < 1 over the pilot": 1,
    }
    whole = aggregate(case, res.shifts)
    assert whole["robot_share"] == pytest.approx(
        sum(m["robot_objects"] for m in res.shifts) / sum(m["objects_arrived"] for m in res.shifts)
    )
    assert whole["interventions"] == sum(m["interventions"] for m in res.shifts)
    with pytest.raises(ValueError, match="window"):
        StopRule("robot_share", "<", 0.8, window="week")


def test_a_breakdown_is_one_call_for_help():
    inputs = dict(read_open_case(_raw()).inputs)
    inputs["pick_success_rate"] = Sourced(1.0, "assumed")
    inputs["mtbf_hours"] = Sourced(0.5, "assumed")
    res = simulate(PilotCase("breakdowns only", inputs, seed=3))
    assert res.mean("breakdowns") > 3
    assert all(m["interventions"] == m["breakdowns"] for m in res.shifts)


def test_the_forecast_is_written_back_in_the_results_shape():
    case = read_open_case(_raw(), seed=7)
    blocks = forecast_blocks(run_case(case), revision=RAW["revision"], version="0.1.0")
    assert [b["run"] for b in blocks] == ["base case", "battery swap in 5 min"]
    first = blocks[0]
    assert first["kind"] == "forecast" and first["case_revision"] == 1
    assert first["producer"] == {"name": "Nexus", "version": "0.1.0", "seed": 7}
    assert [s["shift"] for s in first["per_shift"]] == list(range(1, 11))
    assert set(first["per_shift"][0]["metrics"]) == set(station.SUMMED) | {
        "robot_share",
        "robot_per_hour",
        "target_per_hour",
        "payload_margin_kg",
    }
    json.dumps(blocks)
    for shift in first["per_shift"]:
        for name, value in shift["metrics"].items():
            decimals = METRICS[name][2]
            assert isinstance(value, int) if decimals == 0 else value == round(value, decimals)


def test_the_registry_names_the_metrics_of_the_model_and_how_they_add_up():
    assert set(METRICS) == set(simulate(read_open_case(_raw())).shifts[0])
    assert {k for k, (_, how, _) in METRICS.items() if how == "sum"} == set(station.SUMMED)
    assert {k for k, (_, how, _) in METRICS.items() if how == "constant"} == {"payload_margin_kg"}


def test_a_claim_needs_a_source_and_a_measured_autonomy_needs_its_activity():
    raw = _raw()
    del raw["robot"]["robot_payload_kg"]["ref"]["source_id"]
    del raw["robot"]["battery_autonomy_min"]["ref"]["activity"]
    del raw["robot"]["battery_autonomy_min"]["ref"]["evidence_id"]
    with pytest.raises(OpenCaseError) as err:
        read_open_case(raw)
    text = "\n".join(err.value.problems)
    assert "robot_payload_kg: manufacturer_claim without ref.source_id" in text
    assert "battery_autonomy_min: verified without ref.evidence_id" in text
    assert "battery_autonomy_min: ref.activity None" in text
    assert len(err.value.problems) == 3
    raw["stop_rules"][0]["group"] = "verified"
    raw["stop_rules"][1]["metric"] = "robot_speed"
    with pytest.raises(OpenCaseError) as err:
        read_open_case(raw)
    assert [x.partition(",")[0] for x in err.value.problems] == [
        "stop_rules[0].group: 'verified'",
        "stop_rules[1].metric: 'robot_speed'",
    ]


def test_autonomy_by_activity_drains_at_two_rates_or_at_the_one_it_is_told():
    two = read_open_case(_raw())
    assert (two.v("battery_autonomy_min"), two.idle_autonomy_min) == (150, 240)
    assert two.origin["battery drain"] == "two rates, 150 min while handling and 240 min while waiting"
    handling = read_open_case(_raw(), autonomy_activity="handling")
    idle = read_open_case(_raw(), autonomy_activity="idle")
    assert (handling.v("battery_autonomy_min"), handling.idle_autonomy_min) == (150, None)
    assert (idle.v("battery_autonomy_min"), idle.idle_autonomy_min) == (240, None)
    assert idle.origin["battery drain"] == "one rate, from the autonomy measured while idle"
    low, mid, high = (simulate(c).mean("robot_objects") for c in (handling, two, idle))
    assert low < mid < high

    raw = _raw()
    raw["robot"]["battery_autonomy_min"]["by_activity"][0]["value"] = 140
    with pytest.raises(OpenCaseError, match="value 150 differs from its by_activity entry for handling"):
        read_open_case(raw)
    with pytest.raises(OpenCaseError, match="told to use 'walking'"):
        read_open_case(_raw(), autonomy_activity="walking")


def test_the_report_says_where_each_stop_rule_comes_from():
    case = read_open_case(_raw())
    report = station.render_report(case, run_case(case))
    assert "- stop if robot_share < 0.8 over a day (set by the buyer)" in report
    assert "- stop if interventions > 12 in a shift (assumed until the buyer sets it)" in report


def test_a_forecast_is_set_against_the_pilot_and_rerun_on_the_measured_inputs():
    raw = _raw()
    rerun = with_measured_inputs(raw, raw["results"][0])
    assert rerun.v("pick_success_rate") == 0.82 and rerun.inputs["pick_success_rate"].source == "measured"
    assert rerun.inputs["cycle_time_mean_s"].note == "measured on site during the pilot."
    assert "### Measured on site during the pilot" in station.render_report(rerun, run_case(rerun))

    (found,) = compare_with_measured(raw)
    assert found["run"] == "base case" and found["shifts"] == 4
    assert found["inputs"]["pick_success_rate"] == (0.82, 0.9)
    assert found["inputs"]["battery_autonomy_min while handling"] == (135, 150)
    rows = {r["metric"]: r for r in found["rows"]}
    assert set(rows) == {"objects_arrived", "robot_objects", "robot_share", "robot_per_hour", "interventions"}
    per_hour = rows["robot_per_hour"]
    assert per_hour["measured"] == pytest.approx((59.0 + 61.1 + 55.1 + 60.0) / 4)
    assert per_hour["forecast"] == pytest.approx(simulate(read_open_case(raw)).mean("robot_per_hour"))
    assert per_hour["forecast_on_measured_inputs"] == pytest.approx(simulate(rerun).mean("robot_per_hour"))
    assert per_hour["measured"] < per_hour["forecast_on_measured_inputs"] < per_hour["forecast"]
    text = render_comparison([found])
    assert "## Forecast against the pilot: base case" in text
    assert "- pick_success_rate: measured 0.82, the forecast ran on 0.9" in text
    assert "beyond chance" not in text


def test_a_measured_autonomy_replaces_its_own_rate_and_leaves_the_other_as_forecast():
    raw = _raw()
    rerun = with_measured_inputs(raw, raw["results"][0])
    assert (rerun.v("battery_autonomy_min"), rerun.idle_autonomy_min) == (135, 240)
    assert rerun.inputs["battery_autonomy_min"].source == "measured"
    assert rerun.origin["battery drain"] == (
        "two rates, 135 min (measured on site) while handling"
        " and 240 min (the forecast's value, not measured) while waiting"
    )

    measured = raw["results"][0]["measured_inputs"]
    measured["battery_autonomy_min"] = {"value": 200, "unit": "min", "group": "measured", "activity": "idle"}
    idle = with_measured_inputs(raw, raw["results"][0])
    assert (idle.v("battery_autonomy_min"), idle.idle_autonomy_min) == (150, 200)
    assert idle.inputs["battery_autonomy_min"].source == "verified"
    (found,) = compare_with_measured(raw)
    assert found["inputs"]["battery_autonomy_min while idle"] == (200, 240)

    del measured["battery_autonomy_min"]["activity"]
    with pytest.raises(OpenCaseError, match="measured input battery_autonomy_min: activity None"):
        with_measured_inputs(raw, raw["results"][0])
    measured["battery_autonomy_min"]["activity"] = "walking"
    with pytest.raises(OpenCaseError, match="measured while walking, the forecast drains on the autonomy"):
        with_measured_inputs(raw, raw["results"][0])


def test_each_autonomy_by_activity_carries_its_own_evidence():
    raw = _raw()
    del raw["robot"]["battery_autonomy_min"]["by_activity"][1]["evidence_id"]
    with pytest.raises(OpenCaseError, match="by_activity entry for idle carries no evidence_id of its own"):
        read_open_case(raw)


def test_the_measured_group_is_allowed_only_in_measured_inputs():
    raw = _raw()
    raw["station"]["cart_swap_s"] = {"value": 50, "unit": "s", "group": "measured"}
    with pytest.raises(OpenCaseError, match="'measured' is not allowed here, only in measured_inputs"):
        read_open_case(raw)


def test_measurements_taken_on_another_revision_are_refused():
    raw = _raw()
    raw["revision"] = 2
    raw["results"][0]["measured_inputs"]["recharge_min"] = {"value": 70, "unit": "min", "group": "assumed"}
    with pytest.raises(OpenCaseError, match="taken on revision 1, the case is at 2"):
        compare_with_measured(raw)
    raw["revision"] = 1
    with pytest.raises(OpenCaseError, match="recharge_min: must be an entry of group 'measured'"):
        compare_with_measured(raw)


def test_stop_rules_are_judged_on_the_values_as_written():
    case = read_open_case(_raw())
    rule = StopRule("robot_share", "<", 0.8)
    assert rule.fires({"robot_share": 0.7996})
    assert not rule.fires(as_written(case, {"robot_share": 0.7996}))

    # whoever checks a rule from the written results alone finds what the run found
    res = simulate(case)
    (block,) = forecast_blocks([("base case", res)], revision=1, version="test")
    written = [s["metrics"] for s in block["per_shift"]]
    days = [written[i : i + 2] for i in range(0, len(written), 2)]
    shares = [
        round(sum(m["robot_objects"] for m in d) / sum(m["objects_arrived"] for m in d), 3) for d in days
    ]
    assert res.fired["robot_share < 0.8 over a day"] == sum(1 for x in shares if x < 0.8)
    assert res.fired["interventions > 12"] == sum(1 for m in written if m["interventions"] > 12)


def test_the_battery_drains_while_the_robot_stands_through_a_swap_or_an_intervention():
    case = read_open_case(_raw())
    runs = run_seeds(case.with_overrides({"cart_swap_s": 45}), 6)
    slow = run_seeds(case.with_overrides({"cart_swap_s": 300}), 6)
    base, slower = (sum(one[0][1].mean("robot_objects") for one in r) / 6 for r in (runs, slow))
    assert slower < base  # a slower swap is no free rest for the battery
    long_help = simulate(case.with_overrides({"intervention_min": 20, "pick_success_rate": 0.7}))
    short_help = simulate(case.with_overrides({"intervention_min": 1, "pick_success_rate": 0.7}))
    assert long_help.mean("robot_objects") < short_help.mean("robot_objects")
    report = station.render_report(case, run_case(case))
    assert "### Assumed by the model" in report
    assert "During a repair the battery does not drain" in report


def test_several_seeds_show_how_far_chance_alone_moves_a_run():
    case = read_open_case(_raw())
    runs = run_seeds(case, 5)
    assert [one[0][1].case.seed for one in runs] == [42, 43, 44, 45, 46]
    assert runs[0][0][1].shifts == simulate(case).shifts
    mean, low, high = spread(runs, "robot_per_hour")["base case"]
    assert low < mean < high
    text = render_spread(runs)
    assert "## Spread over 5 seeds" in text and "| battery swap in 5 min |" in text

    (found,) = compare_with_measured(_raw(), seeds=5)
    row = next(r for r in found["rows"] if r["metric"] == "robot_per_hour")
    assert row["rerun_low"] < row["forecast_on_measured_inputs"] < row["rerun_high"]
    assert "beyond chance" in render_comparison([found])


def test_a_public_report_prints_no_value_that_came_by_reference():
    case = read_open_case(_raw(), public=True, seed=DRAWN)
    assert case.withheld == {"robot_payload_kg", "battery_autonomy_min"}
    runs = run_seeds(case, 20)
    report = station.render_report(case, runs[0], runs)
    assert "| robot_payload_kg | by reference |" in report
    assert "| battery_autonomy_min | by reference |" in report
    assert "two rates, one while handling and one while waiting (both by reference)" in report
    assert "150 min" not in report and "240 min" not in report
    assert "| by reference | robot_share < 0.8 over a day (in 20 of 20 seeds) |" in report
    assert simulate(case).shifts == simulate(read_open_case(_raw(), seed=DRAWN)).shifts

    (found,) = compare_with_measured(_raw(), public=True, seed=DRAWN, seeds=20)
    assert found["inputs"]["battery_autonomy_min while handling"] == (135, None)
    text = render_comparison([found])
    assert "150" not in text and "- battery_autonomy_min while handling: measured on site" in text


def test_a_withheld_margin_stays_out_of_the_comparison_with_the_pilot():
    raw = _raw()
    for shift in raw["results"][0]["per_shift"]:
        shift["metrics"]["payload_margin_kg"] = 1.5  # the pilot weighed its own margin
    # with a key the forecast margin stands next to the measured one
    (mine,) = compare_with_measured(raw, seeds=2)
    row = next(r for r in mine["rows"] if r["metric"] == "payload_margin_kg")
    assert round(row["forecast"], 2) == 1.8 and mine["withheld"] == []
    # in a public run it would give the payload back: 1.8 kg of margin plus the 3.2 kg carton
    (found,) = compare_with_measured(raw, public=True, seed=DRAWN, seeds=20)
    assert found["withheld"] == ["payload_margin_kg"]
    assert all(r["metric"] != "payload_margin_kg" for r in found["rows"])
    text = render_comparison([found])
    assert "- payload_margin_kg: not compared here" in text
    assert "1.80" not in text and "| payload_margin_kg |" not in text


def test_a_public_run_cannot_start_at_a_seed_anyone_would_try():
    with pytest.raises(OpenCaseError, match="cannot start at the default seed 42"):
        read_open_case(_raw(), public=True)
    case = read_open_case(_raw(), public=True, seed=DRAWN)
    few = run_seeds(case, 19)
    with pytest.raises(OpenCaseError, match="at least 20 seeds, this one has 19"):
        forecast_blocks(few[0], revision=1, version="test", runs=few, public=True)
    with pytest.raises(OpenCaseError, match="at least 20 seeds, this one has 1"):
        forecast_blocks(few[0], revision=1, version="test", public=True)
    with pytest.raises(ValueError, match="at least 20 seeds"):
        station.render_report(case, few[0], few)
    with pytest.raises(ValueError, match="at least 20 seeds"):
        render_spread(few)
    with pytest.raises(OpenCaseError, match="at least 20 seeds"):
        compare_with_measured(_raw(), public=True, seed=DRAWN, seeds=19)
    # a case marked public by hand does not get round it
    forced = run_seeds(station.replace(read_open_case(_raw()), public=True), 20)
    with pytest.raises(OpenCaseError, match="default seed 42"):
        forecast_blocks(forced[0], revision=1, version="test", runs=forced, public=True)
    with pytest.raises(ValueError, match="default seed 42"):
        station.render_report(forced[0][0][1].case, forced[0], forced)

    seeds = {draw_seed(20) for _ in range(50)}
    assert len(seeds) == 50 and 42 not in seeds
    assert all(x >= 0 and x + 19 < SEED_RANGE for x in seeds)  # exact in any JSON reader


def _refused(raw):
    with pytest.raises(OpenCaseError) as err:
        read_open_case(raw, public=True, seed=DRAWN)
    return err.value.problems


def test_a_note_that_repeats_a_referenced_value_stops_a_public_run():
    raw = _raw()
    raw["robot"]["battery_autonomy_min"]["note"] = "about 240 min when it only waits"
    assert read_open_case(raw)  # with a key the note is the reader's own business
    assert _refused(raw) == [
        "robot.battery_autonomy_min.note: repeats a value of battery_autonomy_min that came by reference; "
        "reword it"
    ]
    raw["robot"]["battery_autonomy_min"]["note"] = "measured over 2400 cycles in 1.50 h"
    assert read_open_case(raw, public=True, seed=DRAWN)  # other figures are not the value


@pytest.mark.parametrize(
    "note",
    [
        "the arm is rated for 5.",  # the end of a sentence
        "5.0 kg",
        "5,0 kg per arm",
        "5000 g",
        "it waits for 4 h on one charge",
        "2 h 30 min while handling",
        "2h30",
        "2 hours and 30 minutes",
        "2:30 on the floor",
        "9000 s",
        "about 2.5 h",
    ],
)
def test_the_note_check_finds_a_value_however_its_figure_is_written(note):
    # by reference in the example: payload 5 kg, autonomy 150 min while handling and 240 min waiting
    raw = _raw()
    raw["station"]["cart_swap_s"]["note"] = note  # the note of another entry gives it away as well
    (problem,) = _refused(raw)
    assert problem.startswith("station.cart_swap_s.note: repeats a value of ")


@pytest.mark.parametrize(
    "note",
    [
        "battery swap in 5 min",  # a time is not the payload
        "150 s per swap",  # seconds are not the 150 min
        "about 2 h",  # too round to be the value
        "firmware 1.04 on an EDU-5, see obs-150",  # the number of an identifier
        "dataset of 2026-05-24",  # a date
        "five kilograms",  # letters get through: the writer stays responsible
    ],
)
def test_the_note_check_leaves_other_figures_alone(note):
    raw = _raw()
    raw["station"]["cart_swap_s"]["note"] = note
    assert read_open_case(raw, public=True, seed=DRAWN)


def test_the_note_check_reads_every_note_and_every_name_of_the_file():
    raw = _raw()
    raw["name"] = "Fictional station, robot rated 5 kg"
    raw["stop_rules"][0]["note"] = "the buyer's rule; the robot holds 2 h 30 min"
    raw["robot"]["recharge_min"]["assumption"]["note"] = "from a 5.0 kg class battery"
    raw["variants"].append({"name": "as if it waited the full 240", "overrides": {"cart_swap_s": 60}})
    measured = next(b for b in raw["results"] if b["kind"] == "measured")
    measured["producer"]["site"] = "hall where it ran 4 h on one charge"
    assert read_open_case(raw)
    index = raw["results"].index(measured)
    assert _refused(raw) == [
        "name: repeats a value of robot_payload_kg that came by reference; reword it",
        "robot.recharge_min.assumption.note: repeats a value of robot_payload_kg that came by reference; "
        "reword it",
        "stop_rules[0].note: repeats a value of battery_autonomy_min that came by reference; reword it",
        f"variants[{len(raw['variants']) - 1}].name: repeats a value of battery_autonomy_min that came by "
        "reference; reword it",
        f"results[{index}].producer.site: repeats a value of battery_autonomy_min that came by reference; reword it",
    ]


def test_a_share_by_reference_is_found_as_a_percentage_or_a_count():
    raw = _raw()
    rate = raw["robot"]["pick_success_rate"]
    rate.update(value=0.85, group="verified")
    rate["ref"] = {**raw["robot"]["battery_autonomy_min"]["ref"], "field": "pick_success_rate"}
    rate["ref"].pop("activity", None)
    for key in ("low", "high", "assumed_by"):
        rate.pop(key, None)
    for note in ("85 % of the picks", "17 out of 20", "17/20 in the trial", "a rate of 0.85"):
        raw["station"]["cart_swap_s"]["note"] = note
        assert _refused(raw) == [
            "station.cart_swap_s.note: repeats a value of pick_success_rate that came by reference; reword it"
        ]
    raw["station"]["cart_swap_s"]["note"] = "0.85 s on average, 85 objects"
    assert read_open_case(raw, public=True, seed=DRAWN)  # a time, and a count that is not the share


def test_a_what_if_cannot_set_a_hidden_input_to_its_referenced_value():
    raw = _raw()
    # a what-if that sets a hidden input to another referenced value would print that value
    raw["variants"].append({"name": "standing still", "overrides": {"battery_autonomy_min": 240}})
    assert read_open_case(raw)
    with pytest.raises(OpenCaseError, match="variant 'standing still': sets battery_autonomy_min to a value"):
        read_open_case(raw, public=True, seed=DRAWN)
    raw["variants"][-1]["overrides"]["battery_autonomy_min"] = 200
    assert read_open_case(raw, public=True, seed=DRAWN)


def test_several_seeds_are_written_as_a_summary_next_to_the_first_seed():
    case = read_open_case(_raw())
    runs = run_seeds(case, 4)
    base, swap = forecast_blocks(runs[0], revision=1, version="test", runs=runs)
    assert base["producer"] == {"name": "Nexus", "version": "test", "seed": 42}
    assert len(base["per_shift"]) == 10 and swap["run"] == "battery swap in 5 min"
    summary = base["summary"]
    assert (summary["seeds"], summary["shifts_per_seed"]) == (4, 10)
    assert set(summary["metrics"]) == set(METRICS)
    mean, low, high = spread(runs, "robot_per_hour")["base case"]
    assert summary["metrics"]["robot_per_hour"] == {
        "mean": round(mean, 1),
        "low": round(low, 1),
        "high": round(high, 1),
    }
    # the mean of a count is written with one decimal, a share as in the registry
    calls = summary["metrics"]["interventions"]
    assert calls["mean"] == round(spread(runs, "interventions")["base case"][0], 1)
    assert calls["low"] <= calls["mean"] <= calls["high"]
    assert summary["metrics"]["robot_share"]["mean"] == round(spread(runs, "robot_share")["base case"][0], 3)

    # one seed and nothing to hide: the shifts alone, as before
    (alone,) = forecast_blocks(runs[0][:1], revision=1, version="test")
    assert "summary" not in alone and alone["producer"]["seed"] == 42


def test_a_public_result_is_a_summary_without_a_single_shift_or_a_seed():
    case = read_open_case(_raw(), public=True, seed=DRAWN)
    assert case.public
    runs = run_seeds(case, 20)
    blocks = forecast_blocks(runs[0], revision=1, version="test", runs=runs, public=True)
    for block in blocks:
        assert "per_shift" not in block and "seed" not in block["producer"]
        summary = block["summary"]
        assert summary["seeds"] == 20
        assert "seed_values" not in summary and "against" not in summary
        assert "payload_margin_kg" not in summary["metrics"]
        assert "recharges" in summary["metrics"]
        assert [r["metric"] for r in summary["stop_rules"]] == [
            "robot_share",
            "interventions",
            "payload_margin_kg",
        ]
    assert str(DRAWN) not in json.dumps(blocks)

    report = station.render_report(case, runs[0], runs) + render_spread(runs)
    assert "## Results, mean per shift over 10 shifts and 20 seeds" in report
    assert "no single shift and no seed" in report
    assert "(in 20 of 20 seeds)" in report
    assert "Each run repeated with 20 seeds." in report
    assert str(DRAWN) not in report
    assert "seed by seed" not in report  # that table is sharper: kept with a key
    mean = sum(one[0][1].mean("robot_per_hour") for one in runs) / 20
    assert f"| base case | {mean:.1f} |" in report

    # with a key in hand the report names its seeds, shows the first one and compares seed by seed
    private = read_open_case(_raw())
    mine = run_seeds(private, 3)
    text = station.render_report(private, mine[0], mine) + render_spread(mine)
    assert "## Results, mean per shift over 10 shifts\n" in text
    assert "seeds 42 to 44" in text and "seed by seed" in text


def test_a_summary_says_in_how_many_seeds_each_stop_rule_fired():
    case = read_open_case(_raw())
    runs = run_seeds(case, 6)
    base, swap = forecast_blocks(runs[0], revision=1, version="test", runs=runs)
    rules = base["summary"]["stop_rules"]
    assert rules[0] == {
        "metric": "robot_share",
        "op": "<",
        "threshold": 0.8,
        "window": "day",
        "seeds_fired": sum(1 for one in runs if one[0][1].fired["robot_share < 0.8 over a day"]),
    }
    assert rules[1]["threshold"] == 12 and isinstance(rules[1]["threshold"], int)
    # a rule that never fired is listed with 0, in the order of the case
    assert rules[2] == {
        "metric": "payload_margin_kg",
        "op": "<",
        "threshold": 1,
        "window": "pilot",
        "seeds_fired": 0,
    }
    assert swap["summary"]["stop_rules"][1]["seeds_fired"] == sum(
        1 for one in runs if one[1][1].fired["interventions > 12"]
    )


def test_with_a_key_a_summary_names_its_seeds_and_sets_a_run_against_the_base_case():
    case = read_open_case(
        {**_raw(), "variants": [{"name": "swap in 90 s", "overrides": {"cart_swap_s": 90}}]}
    )
    runs = run_seeds(case, 5)
    base, slow = forecast_blocks(runs[0], revision=1, version="test", runs=runs)
    assert base["summary"]["seed_values"] == [42, 43, 44, 45, 46]
    assert base["producer"]["seed"] in base["summary"]["seed_values"]  # per_shift is one of them
    assert "against" not in base["summary"]
    against = slow["summary"]["against"]
    assert against["run"] == "base case" and set(against["metrics"]) == set(METRICS)
    gaps = differences(runs, "robot_per_hour")["swap in 90 s"]
    assert against["metrics"]["robot_per_hour"] == {
        "mean": round(sum(gaps) / 5, 1),
        "low": round(min(gaps), 1),
        "high": round(max(gaps), 1),
        "lower": sum(1 for x in gaps if x < 0),
        "higher": sum(1 for x in gaps if x > 0),
    }
    # counted before rounding: a seed that differs by less than the last decimal still counts
    calls = differences(runs, "interventions")["swap in 90 s"]
    assert against["metrics"]["interventions"]["lower"] == sum(1 for x in calls if x < 0)


def test_the_command_line_refuses_single_shifts_in_a_public_run(monkeypatch, tmp_path, capsys):
    from nexus.pilot import __main__ as cli

    out = tmp_path / "shifts.json"
    case = str(_DIR / "example_open_case.json")
    for extra, message in (
        (["--seeds", "20", "--json", str(out)], "use --results"),
        (["--seeds", "19"], "at least 20 seeds"),
        (["--seeds", "20", "--seed", "42"], "leave --seed out"),
    ):
        monkeypatch.setattr("sys.argv", ["nexus.pilot", case, "--public", *extra])
        with pytest.raises(SystemExit):
            cli.main()
        assert message in capsys.readouterr().err
    assert not out.exists()
    monkeypatch.setattr("sys.argv", ["nexus.pilot", case, "--exposure", str(out)])
    with pytest.raises(SystemExit):
        cli.main()
    assert "add --public" in capsys.readouterr().err

    results = tmp_path / "results.json"
    monkeypatch.setattr(
        "sys.argv", ["nexus.pilot", case, "--public", "--seeds", "20", "--results", str(results)]
    )
    cli.main()
    printed = capsys.readouterr()
    written = results.read_text()
    # the seed is drawn at random and shown to the producer only
    seed = printed.err.split("for you only: ")[1].split(" ")[0]
    assert int(seed) != 42 and seed not in printed.out and seed not in written
    assert "per_shift" not in written and '"seed"' not in written
    # the margin is withheld as a figure; the outcome of the rule on it may still be shown
    assert all("payload_margin_kg" not in b["summary"]["metrics"] for b in json.loads(written))
    assert "seed_values" not in written and "against" not in written and "seeds_fired" in written
    assert "150 min" not in printed.out and "240 min" not in printed.out

    # the producer can run the same seeds again from the one they kept
    again = tmp_path / "again.json"
    monkeypatch.setattr(
        "sys.argv",
        ["nexus.pilot", case, "--public", "--seeds", "20", "--seed", seed, "--results", str(again)],
    )
    cli.main()
    assert again.read_text() == written


def test_the_producer_can_test_what_a_public_summary_gives_away():
    raw = {**_raw(), "variants": []}
    runs = run_seeds(read_open_case(raw, public=True, seed=DRAWN), 20)
    found = {f["input"]: f for f in exposure(runs, steps=2)}
    assert set(found) == {
        "battery_autonomy_min",
        "battery_autonomy_min while waiting",
        "robot_payload_kg",
    }
    for f in found.values():
        low, high, count = f["fits"]
        assert low <= f["value"] <= high  # the true value is never ruled out
        assert f["tried"] == (f["value"] * 0.5, f["value"] * 1.5, 5) and count >= 1
    # half the handling autonomy means more recharges: the summary rules it out
    assert found["battery_autonomy_min"]["fits"][0] > 75
    # the payload moves no result, but the margin rule never fired: a bound from below only
    assert found["robot_payload_kg"]["fits"][:2] == (5.0, 7.5)
    text = render_exposure(list(found.values()))
    assert "For the producer only" in text and "no upper bound in the range tried" in text


def test_two_runs_on_the_same_seeds_are_compared_seed_by_seed():
    case = read_open_case(
        {**_raw(), "variants": [{"name": "swap in 90 s", "overrides": {"cart_swap_s": 90}}]}
    )
    runs = run_seeds(case, 8)
    gaps = differences(runs, "robot_per_hour")["swap in 90 s"]
    assert len(gaps) == 8
    assert gaps[0] == runs[0][1][1].mean("robot_per_hour") - runs[0][0][1].mean("robot_per_hour")
    assert sum(gaps) / 8 < 0  # a slower swap costs throughput on average
    text = render_spread(runs)
    assert "### Each run against the base case, seed by seed" in text
    lower = sum(1 for x in gaps if x < 0)
    assert f"{lower} lower, {8 - lower} higher" in text.split("seed by seed")[1]
    assert "cannot be told apart" not in text
    # nothing to set against the base case when the case has no other run
    assert "seed by seed" not in render_spread(run_seeds(read_open_case({**_raw(), "variants": []}), 2))


def test_the_robot_names_its_hardware_revision_and_the_makers_model():
    case = read_open_case(_raw())
    assert case.origin["hardware revision"] == "rev-B"
    assert "carried through; this simulator does not read it" in case.origin["maker's model of the robot"]
    report = station.render_report(case, run_case(case))
    assert "- hardware revision: rev-B" in report

    raw = _raw()
    del raw["robot"]["hardware_revision"], raw["robot"]["model_reference"]
    assert "hardware revision" not in read_open_case(raw).origin  # both are optional
    assert compare_with_measured(raw)  # the pilot names one, the case none: nothing to contradict

    raw = _raw()
    raw["robot"]["hardware_revision"] = ""
    raw["robot"]["model_reference"] = {"url": "https://example.org/model"}
    with pytest.raises(OpenCaseError) as err:
        read_open_case(raw)
    assert "robot.hardware_revision: '' is not a name" in err.value.problems
    assert "robot.model_reference: missing commit" in err.value.problems


def test_a_pilot_on_another_hardware_revision_is_not_compared():
    raw = _raw()
    raw["results"][0]["hardware_revision"] = "rev-C"
    with pytest.raises(OpenCaseError, match="taken on hardware revision 'rev-C', the case describes 'rev-B'"):
        compare_with_measured(raw)
    del raw["results"][0]["hardware_revision"]
    assert compare_with_measured(raw)  # the block may leave it out


def test_an_older_draft_is_refused_by_its_version():
    raw = _raw()
    raw["format_version"] = "0.4"
    with pytest.raises(OpenCaseError, match=r"format_version '0\.4', this reader knows '1\.0'"):
        read_open_case(raw)


def test_a_what_if_on_the_object_mass_moves_the_heaviest_object_with_it():
    case = read_open_case(_raw())  # cartons from 1.2 to 3.2 kg, most of them 2.5 kg, payload 5 kg
    assert simulate(case).shifts[0]["payload_margin_kg"] == pytest.approx(1.8)
    heavier = simulate(case.with_overrides({"object_mass_kg": 3.5}))
    assert heavier.case.mass_max_kg == pytest.approx(4.2)
    assert heavier.shifts[0]["payload_margin_kg"] == pytest.approx(0.8)
    assert heavier.fired["payload_margin_kg < 1 over the pilot"] == 1


def test_sensitivity_skips_an_end_of_the_range_that_is_the_value_itself():
    raw = _raw()
    raw["station"]["cart_swap_s"].update(low=45, high=90)  # the value is 45 s
    names = [name for name, _ in read_open_case(raw, sensitivity=True).variants]
    assert "cart_swap_s high" in names and "cart_swap_s low" not in names


def test_a_sensitivity_run_on_the_object_mass_moves_the_heaviest_object_too():
    raw = _raw()
    mass = raw["station"]["object_mass_kg"]  # 1.2 to 3.2 kg, most of them 2.5 kg
    mass.update(group="assumed", low=2.0, high=3.0, assumed_by="Nexus")
    case = read_open_case(raw, sensitivity=True)
    moved = {name: case.with_overrides(overrides).mass_max_kg for name, overrides in case.variants}
    assert moved["object_mass_kg low"] == pytest.approx(2.7)
    assert moved["object_mass_kg high"] == pytest.approx(3.7)


_EXAMPLES = _DIR / "open_format_examples"
_INDEX = json.loads((_EXAMPLES / "index.json").read_text())["files"]


def _example(item):
    return json.loads((_EXAMPLES / item["file"]).read_text())


def test_the_example_files_are_all_listed_and_the_reference_case_is_the_example():
    on_disk = {str(p.relative_to(_EXAMPLES)) for p in _EXAMPLES.rglob("*.json")} - {"index.json"}
    assert on_disk == {item["file"] for item in _INDEX}
    assert {item["expect"] for item in _INDEX} == {
        "run",
        "refuse",
        "refuse_to_compare",
        "refuse_to_publish",
        "accept_as_public",
        "refuse_as_public",
    }
    assert _example(_INDEX[0]) == RAW and _INDEX[0]["expect"] == "run"


@pytest.mark.parametrize("item", _INDEX, ids=lambda item: item["file"])
def test_each_example_file_is_run_or_refused_as_its_index_says(item):
    expect = item["expect"]
    if expect.endswith("_as_public"):
        # a file in its public shape is judged without a key, and no reader runs it as it is
        assert len(public_file_problems(_example(item))) == (0 if expect == "accept_as_public" else 1)
        assert public_file_verdict(_example(item)) == public_file_problems(_example(item))
        with pytest.raises(OpenCaseError, match="unresolved reference"):
            read_open_case(_example(item))
        return
    assert public_file_problems(_example(item)) == []
    if expect == "refuse":
        with pytest.raises(OpenCaseError) as err:
            read_open_case(_example(item))
        # one change to the reference case, one reason; an unresolved file names each reference
        assert len(err.value.problems) == (2 if "unresolved" in item["file"] else 1)
        return
    assert run_case(read_open_case(_example(item)))
    if expect == "refuse_to_compare":
        with pytest.raises(OpenCaseError):
            compare_with_measured(_example(item))
    else:
        assert compare_with_measured(_example(item))
    if expect == "refuse_to_publish":
        with pytest.raises(OpenCaseError) as err:
            read_open_case(_example(item), public=True, seed=DRAWN)
        assert len(err.value.problems) == 1
    else:
        assert read_open_case(_example(item), public=True, seed=DRAWN)


def test_what_the_reader_writes_for_a_public_file_is_a_sound_public_file():
    case = read_open_case(_raw(), public=True, seed=DRAWN)
    runs = run_seeds(case, 20)
    public = _example(next(i for i in _INDEX if i["expect"] == "accept_as_public"))
    public["results"] = forecast_blocks(runs[0], revision=1, version="test", runs=runs, public=True)
    assert public_file_problems(public) == []
    # with a key the same runs keep their shifts, their seed and the margin: not a public file
    keyed = run_seeds(read_open_case(_raw(), seed=DRAWN), 20)
    public["results"] = forecast_blocks(keyed[0], revision=1, version="test", runs=keyed)
    found = " ".join(public_file_problems(public))
    for part in (
        "holds per_shift",
        "names no seed",
        "seed_values is kept",
        "against is kept",
        "shows payload_margin_kg",
    ):
        assert part in found
    assert public_file_problems(_raw()) == []  # a file with its values is not a public file


def test_a_pilot_block_of_a_public_file_keeps_its_shifts_but_not_the_payload_margin():
    public = _example(next(i for i in _INDEX if i["expect"] == "accept_as_public"))
    pilot = next(b for b in public["results"] if b["kind"] == "measured")
    assert pilot["per_shift"] and public_file_problems(public) == []
    pilot["per_shift"][0]["metrics"]["payload_margin_kg"] = 1.8
    (problem,) = public_file_problems(public)
    assert problem.endswith("shows payload_margin_kg while robot_payload_kg is by reference")
    # with the payload printed there is nothing to give back
    with_key = _raw()
    next(b for b in with_key["results"] if b["kind"] == "measured")["per_shift"][0]["metrics"][
        "payload_margin_kg"
    ] = 1.8
    assert public_file_problems(with_key) == []


@pytest.mark.parametrize(
    ("where", "text"),
    [
        (("robot", "robot_payload_kg", "ref", "source_id"), "data sheet, 5 kg"),
        (("robot", "battery_autonomy_min", "ref", "evidence_id"), "bench run of 2 h 30 min"),
        (("robot", "hardware_revision"), "rev-B, the 5.0 kg arm"),
        (("robot", "model_reference", "url"), "https://example.org/r1?payload=5"),
        (("robot", "model_reference", "commit"), "the 240 min build"),
        (("results", 0, "producer", "site"), "line 3, rated 5 kg per arm"),
    ],
)
def test_the_texts_that_identify_a_source_or_the_machine_are_read_too(where, text):
    raw = _raw()
    node = raw
    for key in where[:-1]:
        node = node[key]
    node[where[-1]] = text
    measured = next(b for b in raw["results"] if b["kind"] == "measured")
    measured["hardware_revision"] = raw["robot"]["hardware_revision"]
    assert read_open_case(raw)
    problems = _refused(raw)
    path = "".join(f"[{k}]" if isinstance(k, int) else f".{k}" for k in where).lstrip(".")
    assert problems and problems[0].startswith(f"{path}: repeats a value of ")


def test_a_commit_given_as_a_hash_is_not_read_as_a_figure():
    raw = _raw()
    raw["robot"]["model_reference"]["commit"] = "5ad3a9c909aca5108ec68d67f881247c26648ae0"
    assert read_open_case(raw, public=True, seed=DRAWN)


def _places(node, path=()):
    children = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
    for key, item in children:
        yield (*path, key)
        yield from _places(item, (*path, key))


@pytest.mark.parametrize("wrong", [None, "", "zzz", True, -1, [], {}], ids=repr)
@pytest.mark.parametrize("expect", ["run", "accept_as_public"])
def test_a_malformed_file_is_refused_with_a_reason_and_never_breaks_the_reader(expect, wrong):
    source = _example(next(i for i in _INDEX if i["expect"] == expect))
    for *way, last in _places(source):
        raw = copy.deepcopy(source)
        node = raw
        for key in way:
            node = node[key]
        node[last] = wrong
        for read in (read_open_case, compare_with_measured):
            try:  # some of these changes leave a sound file; any other must end in a refusal
                read(copy.deepcopy(raw))
            except OpenCaseError as err:
                assert err.problems
        assert isinstance(public_file_verdict(raw), list)


@pytest.mark.parametrize(
    "change, said",
    [
        (lambda r: r["robot"].pop("robot_id"), "robot: missing robot_id"),
        (lambda r: r["pilot"]["days"].update(value=0), "days: 0, a run needs one at least"),
        (lambda r: r["results"][0].pop("producer"), "results[0]: missing producer"),
        (lambda r: r["station"]["arrival_profile"]["slots"][0].pop("to_h"), "slots[0]: missing to_h"),
        (lambda r: r["robot"]["battery_autonomy_min"]["by_activity"].pop(0), "holds no measurement while"),
    ],
)
def test_a_missing_part_is_named(change, said):
    raw = _raw()
    change(raw)
    with pytest.raises(OpenCaseError) as err:
        read_open_case(raw)
    assert any(said in x for x in err.value.problems)


def test_a_file_with_its_values_is_not_judged_as_a_public_file():
    assert public_file_verdict(_raw()) == [
        "no value is given by reference: this file is not in its public shape"
    ]


@pytest.mark.parametrize(
    "text, value, unit, there",
    [
        ("1.8-2 h", 109, "min", True),
        ("4 to 5 kg", 5, "kg", True),
        ("5:00", 5, "kg", False),
        ("2026-10", 10, "kg", False),
        ("17/20/2026", 0.85, "ratio", False),
    ],
)
def test_ranges_clocks_and_dates_in_a_text(text, value, unit, there):
    assert told(text, value, unit) is there


def test_a_public_run_reads_a_text_under_a_key_the_format_does_not_know():
    raw = _raw()
    raw["results"][0]["remarks"] = ["rated 5 kg"]
    with pytest.raises(OpenCaseError, match="remarks"):
        read_open_case(raw, public=True, seed=7301554208611)


def test_a_note_must_be_a_text():
    raw = _raw()
    raw["station"]["cart_swap_s"]["note"] = ["5 kg"]
    with pytest.raises(OpenCaseError, match="is not a text"):
        read_open_case(raw)


def test_a_variant_needs_one_shift_at_least():
    raw = _raw()
    raw["variants"][0]["overrides"] = {"days": 0}
    with pytest.raises(OpenCaseError, match="a run needs one at least"):
        read_open_case(raw)


def test_a_pilot_run_at_one_end_of_an_assumption_is_compared_with_that_run():
    raw = _raw()
    raw["results"][0]["run"] = "cart_swap_s high"
    assert compare_with_measured(raw)[0]["run"] == "cart_swap_s high"


@pytest.mark.parametrize("given", [None, "", " ", 5])
def test_a_hardware_revision_that_is_given_is_a_name(given):
    raw = _raw()
    raw["results"][0]["hardware_revision"] = given
    with pytest.raises(OpenCaseError, match="is not a name"):
        compare_with_measured(raw)


@pytest.mark.parametrize(
    "text, value, unit, there",
    [
        ("arm_5kg.pdf", 5, "kg", True),
        ("arm%205%20kg", 5, "kg", True),
        ("11.02 lb", 5, "kg", True),
        ("5,000 g", 5, "kg", True),
        ("12 500 g", 12.5, "kg", True),
        ("49 min and 1 h", 109, "min", True),
        ("2.5-hour battery", 150, "min", True),
        ("tested 3 Oct, 5000 g", 5, "kg", True),
        ("3 Oct, 2000 g", 2, "kg", True),
        ("85 per cent", 0.85, "ratio", True),
        ("17 successes out of 20", 0.85, "ratio", True),
        ("5 min", 5, "kg", False),
        ("EDU-5", 5, "kg", False),
        ("5 October 2026", 5, "kg", False),
        ("4.9 kg", 5, "kg", False),
        ("8.5/100", 0.85, "ratio", False),
    ],
)
def test_a_figure_is_found_in_the_usual_ways_of_writing_it(text, value, unit, there):
    assert told(text, value, unit) is there


def test_a_name_only_gives_a_value_away_with_its_unit():
    assert told("robot 5", 5, "kg") and not told("robot 5", 5, "kg", bare=False)
    assert told("robot 5 kg", 5, "kg", bare=False)


@pytest.mark.parametrize(
    "text, said",
    [('{"a": 1, "a": 2}', "'a' is written twice"), ('{"a": NaN}', "NaN is not a JSON number")],
)
def test_a_file_is_read_as_it_is_written(tmp_path, text, said):
    path = tmp_path / "case.json"
    path.write_text(text)
    with pytest.raises(OpenCaseError, match=said):
        load_raw_case(path)


def _place(raw, name):
    return next(raw[where] for where in ("station", "robot", "pilot") if name in raw[where])


def _set(raw, name, value):
    """The field as the buyer's own figure, whatever its group was."""
    unit = _place(raw, name)[name]["unit"]
    _place(raw, name)[name] = {"value": value, "unit": unit, "group": "needs_sheet"}


@pytest.mark.parametrize(
    "name, lowest, refused",
    [
        ("cart_swap_s", 0, -1),
        ("human_s_per_object", 0, -1),
        ("buffer_capacity", 0, 1.5),
        ("cart_capacity", 1, 0),
        ("cycle_time_mean_s", 0.5, 0),
        ("cycle_time_sd_s", 0, -1),
        ("pick_success_rate", 0, 1.1),
        ("recharge_min", 0, -1),
        ("retries_before_help", 0, 0.5),
        ("mtbf_hours", 0.1, 0),
        ("days", 1, 0),
        ("shifts_per_day", 1, 1.5),
    ],
)
def test_the_simulator_runs_at_each_bound_and_the_reader_refuses_past_it(name, lowest, refused):
    raw = _raw()
    del raw["results"]
    raw["variants"] = [{"name": "at the bound", "overrides": {name: lowest}}]
    for metrics in run_case(read_open_case(raw))[1][1].shifts:
        assert all(math.isfinite(x) for x in metrics.values())
    raw["variants"][0]["overrides"][name] = refused
    with pytest.raises(OpenCaseError, match=f"variant 'at the bound': {name}"):
        read_open_case(raw)
    raw["variants"] = []
    _set(raw, name, lowest)
    assert run_case(read_open_case(raw))
    _set(raw, name, refused)
    with pytest.raises(OpenCaseError, match=name):
        read_open_case(raw)


def _two_variants_of_one_name(raw):
    raw["variants"] = [{"name": "a", "overrides": {"recharge_min": x}} for x in (5, 6)]


@pytest.mark.parametrize(
    "change, said",
    [
        (_two_variants_of_one_name, "variant 'a': another run has this name"),
        (lambda r: r["variants"][0].update(name="cart_swap_s low"), "another run has this name"),
        (lambda r: r["variants"][0].update(overrides={"shift_hours": 10}), "shift_hours: the format has no"),
        (lambda r: r["results"][0].update(run="zzz"), "'zzz' is not a run of the case"),
        (
            lambda r: _place(r, "days").update(
                days={
                    "value": 5,
                    "unit": "days",
                    "group": "verified",
                    "ref": dict.fromkeys(
                        ("robot_id", "variant", "field", "dataset_version", "evidence_id"), "x"
                    ),
                }
            ),
            "days: group 'verified' is for the robot",
        ),
        (
            lambda r: r["station"].update(
                shift_hours={
                    "value": 8,
                    "low": 7,
                    "high": 10,
                    "assumed_by": "x",
                    "unit": "h",
                    "group": "assumed",
                }
            ),
            "shift_hours: the slots are written for it",
        ),
    ],
)
def test_the_rules_that_link_several_parts_of_a_file(change, said):
    raw = _raw()
    raw["results"] = [b for b in raw["results"] if b["kind"] == "forecast"]
    if not raw["results"]:
        raw["results"] = [
            {
                "kind": "forecast",
                "case_revision": raw["revision"],
                "run": "base case",
                "producer": {"name": "x"},
                "per_shift": [{"shift": 1, "metrics": {"robot_share": 0.5}}],
            }
        ]
    assert read_open_case(raw)
    change(raw)
    with pytest.raises(OpenCaseError) as err:
        read_open_case(raw)
    assert any(said in x for x in err.value.problems), err.value.problems


def test_what_is_wrong_in_a_measured_input_stops_the_comparison_not_the_run():
    for change in ({"unit": "h"}, {"group": "verified"}, {"value": 0}):
        raw = _raw()
        measured = next(b for b in raw["results"] if b["kind"] == "measured")
        measured["measured_inputs"]["cycle_time_mean_s"].update(change)
        assert read_open_case(raw)
        with pytest.raises(OpenCaseError, match="cycle_time_mean_s"):
            compare_with_measured(raw)


def test_a_public_file_hides_every_value_of_the_registry_or_none():
    public = _example(next(i for i in _INDEX if i["expect"] == "accept_as_public"))
    public["robot"]["robot_payload_kg"].pop("value_status")
    public["robot"]["robot_payload_kg"]["value"] = 5
    assert public_file_problems(public) == [
        "robot_payload_kg: prints a value that a public file gives by reference"
    ]


def test_a_block_is_written_as_the_format_says_before_it_is_compared():
    raw = _raw()
    measured = next(b for b in raw["results"] if b["kind"] == "measured")
    measured["measured_inputs"] = [5]
    with pytest.raises(OpenCaseError, match="measured_inputs: must be an object"):
        read_open_case(raw)
    public = _example(next(i for i in _INDEX if i["expect"] == "accept_as_public"))
    for kind, wrong, said in (("forecast", "", "is not a name"), ("measured", [5], "is not a text")):
        changed = copy.deepcopy(public)
        next(b for b in changed["results"] if b["kind"] == kind)["hardware_revision"] = wrong
        (problem,) = public_file_problems(changed)
        assert said in problem
