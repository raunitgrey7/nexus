# Changelog

All notable changes to NEXUS are documented here. The format follows Keep a Changelog; versions follow SemVer.

## [Unreleased]: 2026-11-30

Clarity release: the same engine, far easier to understand on a first visit.

### Added
- Guided demo in the control room: a welcome card that explains the idea in three steps, then a five-step walk
  through the real engine (ordinary warehouse, R07 failure plus 40% demand, decision, evidence, execution). Every
  number it shows comes from the decision record the backend actually computes.
- A Guide button in the top bar, a one-line plain-language description of every page, and tooltips that define each
  KPI.
- A one-sentence plain summary at the top of every decision, and link-preview metadata with a preview image.
- An honest loading state that says the free-tier server is waking up instead of showing an empty screen.

### Changed
- 3D twin readability: brighter shelves and floor, legible zone letters, larger robots and labels, and a camera
  framing that keeps the loading docks clear of the overlays.
- Clearer control labels ("Break something", "Ask NEXUS to decide") and empty states that offer the next action.
- README rewritten around what NEXUS is, how to see it in three minutes, and one real, reproducible decision.
- Wording pass across the UI, backend messages and docs.

### Fixed
- Planner: when the dispatcher is the naive baseline, the "switch to the optimized scheduler" candidate is now proposed
  first. The candidate list is cut at the cap, and under a busy floor that candidate used to be the one dropped,
  which left the decision choosing between local tweaks that could not fix the real bottleneck.

## [0.1.0]: 2026-08-30

First public release.

### Added
- Digital twin core: entities, `WorldState` with fork / snapshot / deterministic digest, occupancy grid, semantic
  spatial graph, parametric warehouse layouts at four scales.
- Event engine: typed events, idempotent append-only store, pure reducer, bus with asyncio bridge, snapshot+external-event replay.
- Deterministic discrete-time simulation engine: kinematics, battery and charging, A* with congestion costs, order
  generation with Zipf demand, fault injection, KPI computation.
- Optimization engine: multi-objective scoring, CP-SAT assignment (OR-Tools) with Hungarian and greedy fallbacks,
  genetic allocator, order batching, weighted-EDF sequencing, routing policies.
- Forecasting: Holt-Winters demand forecast blended with the demand-profile prior, battery exhaustion, zone
  congestion, bottleneck detection.
- Agent runtime: situation analysis, planner (LLM + playbooks), constraint validator, optimizer, simulator
  (process-parallel forked worlds), risk agent with stability re-runs, approval policy, executor, Operations Manager.
- What-If engine with scenario DSL and presets; natural-language console with delay attribution.
- Resilient local-LLM client: structured JSON output with `$ref`-free schemas, automatic fallback model on memory errors,
  per-call timeouts and a failure cooldown so the platform degrades to deterministic planners instantly.
- FastAPI REST + WebSocket API, live runtime, PostgreSQL / SQLite persistence, Redis fan-out, Prometheus metrics,
  OpenTelemetry tracing, Grafana dashboard, Docker Compose stack.
- Next.js + Three.js twin UI: live 3D twin, decisions, what-if lab, forecast, console, timeline, benchmarks.
- Benchmark suite with incident schedule and four strategies; documentation set; pitch deck.
