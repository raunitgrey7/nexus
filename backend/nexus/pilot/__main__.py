"""Run a pilot case: ``python -m nexus.pilot case.json [--out report.md] [--json results.json]``."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from nexus.pilot.station import load_case, render_report, run_case


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m nexus.pilot")
    ap.add_argument("case", type=Path)
    ap.add_argument("--out", type=Path, help="write the markdown report here")
    ap.add_argument("--json", type=Path, help="write per-shift metrics here")
    a = ap.parse_args()
    case = load_case(a.case)
    results = run_case(case)
    report = render_report(case, results)
    sys.stdout.write(report + "\n")
    if a.out:
        a.out.write_text(report)
    if a.json:
        a.json.write_text(
            json.dumps({name: {"fired": r.fired, "shifts": list(r.shifts)} for name, r in results}, indent=1)
        )


if __name__ == "__main__":
    main()
