"""Run a pilot case: ``python -m nexus.pilot case.json [--out report.md] [--json results.json]``.

A file in the open pilot case format (it carries ``format_version``) is read through
:mod:`nexus.pilot.openformat`; ``--sensitivity`` then adds one run at the low and one at the high
end of every assumption, ``--results`` writes the runs as forecast blocks of that format, and
``--autonomy-activity`` picks one measured autonomy when the file holds several. When the file
carries pilot measurements, the report ends with the forecast set against them. ``--seeds N``
repeats every run with N seeds, adds the spread to the report and sets every run against the base
case seed by seed, so a small gap between two runs can be told from chance; ``--results`` then
carries a summary over the seeds. ``--public`` prints no value that came by reference and gives
results as means over the seeds only: no single shift and no seed, in the report and in
``--results``. A public run covers at least 20 seeds and starts at a seed drawn at random, shown
on the error stream for the producer to keep; ``--seed 42``, the default, is refused there.
``--json`` writes single shifts, so it is refused together with ``--public``. ``--exposure FILE``
tries values of every hidden input against the public summary and writes, for the producer only,
which values the summary cannot rule out: the test to run before a file is published.
"""

from __future__ import annotations

import argparse
import json
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from nexus.pilot.openformat import (
    ACTIVITIES,
    OpenCaseError,
    compare_with_measured,
    draw_seed,
    exposure,
    forecast_blocks,
    is_open_case,
    load_open_case,
    load_raw_case,
    render_comparison,
    render_exposure,
)
from nexus.pilot.station import (
    DEFAULT_SEED,
    PUBLIC_MIN_SEEDS,
    load_case,
    render_report,
    render_spread,
    run_seeds,
)


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m nexus.pilot")
    ap.add_argument("case", type=Path)
    ap.add_argument("--out", type=Path, help="write the markdown report here")
    ap.add_argument("--json", type=Path, help="write per-shift metrics here")
    ap.add_argument(
        "--sensitivity", action="store_true", help="open format: run each assumption low and high"
    )
    ap.add_argument("--results", type=Path, help="open format: write the forecast results blocks here")
    ap.add_argument(
        "--seed",
        type=int,
        help=f"open format: first seed of the random draws (default {DEFAULT_SEED}; drawn at random with --public)",
    )
    ap.add_argument(
        "--autonomy-activity",
        choices=ACTIVITIES,
        help="open format: drain at one rate, on the autonomy measured during this activity",
    )
    ap.add_argument("--seeds", type=int, default=1, help="repeat every run with this many seeds")
    ap.add_argument(
        "--public",
        action="store_true",
        help="open format: print no value that came by reference, and means over the seeds only",
    )
    ap.add_argument(
        "--exposure",
        type=Path,
        help="open format, with --public: write here which hidden values the public summary cannot rule out",
    )
    a = ap.parse_args()
    if a.seeds < 1:
        ap.error("--seeds must be at least 1")
    if a.public and a.json:
        ap.error("--json writes every shift of one seed; with --public use --results, which gives a summary")
    if a.exposure and not a.public:
        ap.error("--exposure tests a public run: add --public")
    if a.public:
        if a.seeds < PUBLIC_MIN_SEEDS:
            ap.error(
                f"a public run covers at least {PUBLIC_MIN_SEEDS} seeds: --seeds {PUBLIC_MIN_SEEDS} or more"
            )
        if a.seed == DEFAULT_SEED:
            ap.error(f"--seed {DEFAULT_SEED} is the default and anyone would try it first: leave --seed out")
        if a.seed is None:
            a.seed = draw_seed(a.seeds)
            sys.stderr.write(
                f"First seed of this public run, for you only: {a.seed}"
                f" (seeds {a.seed} to {a.seed + a.seeds - 1}). Keep it and do not publish it.\n"
            )
    elif a.seed is None:
        a.seed = DEFAULT_SEED
    open_case = is_open_case(a.case)
    comparison = ""
    if open_case:
        options = {"seed": a.seed, "autonomy_activity": a.autonomy_activity, "public": a.public}
        try:
            case = load_open_case(a.case, sensitivity=a.sensitivity, **options)
            comparison = render_comparison(
                compare_with_measured(load_raw_case(a.case), seeds=a.seeds, **options)
            )
        except OpenCaseError as err:
            sys.exit("This case cannot run yet:\n" + "\n".join(f"- {p}" for p in err.problems))
    else:
        case = load_case(a.case)
    runs = run_seeds(case, a.seeds)
    results = runs[0]  # the case's own seed
    report = render_report(case, results, runs)
    if a.seeds > 1:
        report += "\n" + render_spread(runs)
    report += "\n" + comparison if comparison else ""
    sys.stdout.write(report + "\n")
    if a.out:
        a.out.write_text(report)
    if a.json:
        a.json.write_text(
            json.dumps({name: {"fired": r.fired, "shifts": list(r.shifts)} for name, r in results}, indent=1)
        )
    if a.exposure and open_case:
        a.exposure.write_text(render_exposure(exposure(runs)))
        sys.stderr.write(f"The exposure test is in {a.exposure}. It names the hidden values: keep it.\n")
    if a.results and open_case:
        try:
            release = version("nexus")
        except PackageNotFoundError:
            release = "unreleased"
        revision = load_raw_case(a.case)["revision"]
        a.results.write_text(
            json.dumps(
                forecast_blocks(results, revision=revision, version=release, runs=runs, public=a.public),
                indent=1,
            )
        )


if __name__ == "__main__":
    main()
