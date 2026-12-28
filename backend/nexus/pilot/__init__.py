"""Pilot-case model: one robot at one fixed station, for a first humanoid pilot.

The warehouse twin models fleets moving through a grid. A first pilot is usually smaller: one robot,
one station, one repetitive task, two shifts, and a person who steps in when something goes wrong.
This package simulates that case and judges it against stop criteria written as rules.

Every input carries its source (the buyer's needs sheet, a robot data provider, or an assumption),
and the report keeps those groups apart so an assumed value is never read as provider data.
"""

from nexus.pilot.station import (
    PilotCase,
    Sourced,
    StopRule,
    load_case,
    render_report,
    render_spread,
    run_case,
    run_seeds,
)

__all__ = [
    "PilotCase",
    "Sourced",
    "StopRule",
    "load_case",
    "render_report",
    "render_spread",
    "run_case",
    "run_seeds",
]
