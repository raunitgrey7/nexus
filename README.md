# NEXUS

**A digital twin of a warehouse that rehearses every decision in simulation before it is allowed to act.**

[**Open the live control room**](https://nexus-twin-psi.vercel.app) and press **Run the 3-minute guided demo**.
[API and OpenAPI docs](https://nexus-api-3nnv.onrender.com/docs)

[![CI](https://github.com/raunitgrey7/nexus/actions/workflows/ci.yml/badge.svg)](https://github.com/raunitgrey7/nexus/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![Next.js 15](https://img.shields.io/badge/Next.js-15-000000?logo=nextdotjs&logoColor=white)
![OR-Tools CP-SAT](https://img.shields.io/badge/OR--Tools-CP--SAT-4285F4)
![LLM: local (Ollama) · zero API keys](https://img.shields.io/badge/LLM-local%20(Ollama)%20%C2%B7%20zero%20API%20keys-22c55e)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

![The NEXUS control room during the guided demo: robot R07 has failed, six plans were rehearsed, and the recommended one cuts projected late orders from 41.0% to 0.8%](docs/assets/guided-demo.png)

---

## What it is, in plain words

A warehouse has robots, shelves, orders and loading docks. NEXUS keeps a live software copy of all of it, called a
digital twin, that changes whenever the real operation changes.

When something goes wrong, an ordinary system raises an alert: `Robot R07 offline.` NEXUS answers the questions that
come next: what will this cost, and what should we do about it?

It answers them in three steps.

| Step | What NEXUS does | Why it matters |
|---|---|---|
| **1. Mirror** | Tracks every robot, order and shelf as a stream of typed events. | The copy always matches the operation, and any moment can be replayed exactly. |
| **2. Rehearse** | Forks the copy and plays each candidate fix forward in simulation. | Every plan is judged on a measured outcome, not on a guess. |
| **3. Decide** | Scores the outcomes, runs the risk checks and recommends one plan. | Nothing executes unless it won in simulation and passed the safety gate. |

The language model, when one is connected, only proposes candidate plans. Whether a plan is good is decided by
simulation, optimization and risk rules. The public demo runs with no language model at all and still completes the
whole loop.

The first domain is a warehouse. The engine underneath is domain agnostic
([`docs/DOMAIN_EXTENSION.md`](docs/DOMAIN_EXTENSION.md)).

---

## See it in three minutes

1. Open the [live control room](https://nexus-twin-psi.vercel.app). A welcome card explains the idea.
2. Press **Run the 3-minute guided demo**. It drives the real engine, step by step:
   * **Set the scene.** The twin resets to an ordinary warehouse: first come, first served, nearest free robot.
   * **Break it.** Robot R07 fails while demand rises by 40%.
   * **Ask NEXUS to decide.** The agents propose plans, rehearse each one in a forked copy of the twin and check the risk.
   * **Read the decision.** Late orders with no action against late orders with the plan, with every candidate listed.
   * **Execute.** The plan is applied to the live twin and the health numbers recover while you watch.
3. Then explore on your own: the What-If Lab, the plain-English Console, Forecast, Timeline and Benchmarks.

The public demo runs on a free server with a tenth of a CPU core. The guided demo therefore rehearses fewer candidate
plans than the default, and its decision takes a little over a minute there. On a laptop the same decision takes about two
seconds.

---

## A real decision, reproduced

This is the unedited explanation NEXUS produced for the guided-demo incident (small warehouse, seed 42, baseline
dispatcher, R07 failure plus 40% more demand injected at tick 300, decision taken at tick 360, 90 minute horizon):

> R07 failure (motor fault) will increase average order fulfillment time from 2.0 to 9.0 min (+358%) over the next 90
> minutes (projected SLA breach 36.6% without intervention). I evaluated 6 candidate plans and 12 task allocations in
> 3.2s (planning 0 ms, simulation 2592 ms). Recommended plan #1, Switch to the optimized scheduler: switch to the
> optimized scheduler. Estimated impact: SLA breach 36.6% → 0.7%, average fulfillment 9.0 → 2.5 min, throughput
> 357 → 457 orders/h. Risk LOW (Transient peak zone load 1.7× capacity.); auto-approved: Risk LOW and projected SLA
> breach improves by 35.9% (≥ 2%).

That text is not written by a language model. It is rendered from a decision record (`nexus/agents/explain.py`) in
which every number comes from simulating that plan in a forked copy of the twin. Because the engine is deterministic,
the same seed and the same events give the same record every time: running this scenario twice produced identical
figures. The candidates it weighed:

| Rank | Candidate plan | Projected SLA breach | Avg fulfillment | Throughput/h | Risk |
|---:|---|---:|---:|---:|---|
| 1 | Switch to the optimized scheduler | **0.7%** | 2.5 min | 457 | LOW |
| 2 | Do nothing (reference) | 36.6% | 9.0 min | 357 | LOW |
| 3 | Reassign released work to R01 and R03 | 36.6% | 9.0 min | 357 | LOW |
| 4 | Spread released work over 4 robots and batch | 36.6% | 9.0 min | 357 | not assessed |
| 5 | Reassign to R01 and R03, prioritise HIGH, route via C2 | 36.7% | 9.0 min | 357 | not assessed |

The lesson in the table: under this load, moving work between robots does nothing, because the dispatcher itself is
the bottleneck. NEXUS finds that out by rehearsing the options, in about three seconds, before touching the operation.

**SLA breach** is the share of orders that miss their delivery deadline. It is the main number NEXUS works to keep low.

---

## Measured results

Four strategies run on identical worlds (same seed, same orders, same incident schedule: a robot failure at +30 min, a
demand surge at +60 min, a blocked aisle at +90 min), at three scales, over several seeds, with shared KPI definitions.

1. `baseline`: first come, first served orders, nearest idle robot, plain A*.
2. `optimized`: CP-SAT assignment, batching, deadline sequencing, congestion-aware routing.
3. `ai_planner`: `optimized` plus Planner-agent playbooks, executed without simulation.
4. `nexus_full`: `optimized` plus Planner plus simulate-before-execute plus the risk gate.

The short version: the full loop cuts SLA breach from **41.7% to 1.8%** on the small warehouse (12 robots) and from
**37.6% to 1.5%** on the large one (100 robots, 1,800 orders an hour), while throughput on the small warehouse rises
from 316 to 408 orders an hour.

<!-- BENCH:START -->

Generated 2026-08-30 19:12 UTC · 120 simulated minutes per run · 3 seed(s) per cell · incident schedule: robot failure at +30 min, demand surge ×1.5 at +60 min (30 min), aisle blocked at +90 min (15 min). Every strategy sees identical worlds. Full tables, definitions and charts: [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

| Scale | Strategy | SLA breach | Δ vs baseline | Avg fulfillment | p95 | Throughput/h | Utilization | Congestion | Sim speed |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| small | `baseline` | **41.69%** | +0.00 pp | 9.43 min | 26.70 min | 316 | 81.4% | 0.049 | 2,996 t/s |
| small | `optimized` | **2.84%** | -38.85 pp | 3.60 min | 10.55 min | 390 | 80.0% | 0.055 | 2,402 t/s |
| small | `ai_planner` | **3.07%** | -38.61 pp | 3.19 min | 8.05 min | 395 | 79.7% | 0.035 | 2,313 t/s |
| small | `nexus_full` | **1.80%** | -39.88 pp | 2.81 min | 5.67 min | 408 | 77.9% | 0.049 | 490 t/s |
| medium | `baseline` | **39.98%** | +0.00 pp | 9.04 min | 24.46 min | 826 | 79.6% | 0.873 | 833 t/s |
| medium | `optimized` | **1.47%** | -38.51 pp | 2.94 min | 5.69 min | 1010 | 76.3% | 0.650 | 636 t/s |
| medium | `ai_planner` | **1.80%** | -38.19 pp | 2.94 min | 5.69 min | 1009 | 75.9% | 0.541 | 621 t/s |
| medium | `nexus_full` | **1.47%** | -38.51 pp | 3.03 min | 6.72 min | 1006 | 75.7% | 0.632 | 112 t/s |
| large | `baseline` | **37.57%** | +0.00 pp | 8.64 min | 22.16 min | 1512 | 72.7% | 1.575 | 261 t/s |
| large | `optimized` | **1.72%** | -35.85 pp | 2.90 min | 5.14 min | 1804 | 64.5% | 1.251 | 209 t/s |
| large | `ai_planner` | **1.63%** | -35.94 pp | 2.90 min | 5.09 min | 1804 | 64.6% | 1.243 | 210 t/s |
| large | `nexus_full` | **1.54%** | -36.03 pp | 2.89 min | 5.12 min | 1804 | 64.5% | 1.243 | 47 t/s |

<p align="center">
  <img src="pitch/charts/bench_sla_breach_pct.png" width="49%" alt="bench_sla_breach_pct.png">
  <img src="pitch/charts/bench_avg_fulfillment_min.png" width="49%" alt="bench_avg_fulfillment_min.png">
</p>

<!-- BENCH:END -->

Reproduce: `make bench` (small, medium and large, 3 seeds each, about 10 to 15 minutes on 4 cores) or `make bench-quick`.
Results land in `backend/benchmarks/results/latest.json`, `docs/BENCHMARKS.md` and `pitch/charts/`.

---

## How it works

```
                          ┌─────────────────────┐
                          │      NEXUS UI       │  Next.js 15 · Three.js · live 3D twin,
                          │  3D / 2D Twin View  │  decisions, what-if lab, forecast, console
                          └──────────┬──────────┘
                                     │ REST + WebSocket
                          ┌──────────▼──────────┐
                          │      API Layer      │  FastAPI · pydantic contract · /metrics
                          └──────────┬──────────┘
              ┌──────────────────────┼──────────────────────┐
              ▼                      ▼                      ▼
        Twin Engine            Agent Runtime          Event Engine
        WorldState          ┌──────────────┐          append-only store
        GridMap             │ Ops Manager  │          pure reducer
        SpatialGraph        │ Forecaster   │          bus · replay
              │             │ Planner      │                │
              │             │ Optimizer    │                │
              │             │ Simulator    │                │
              │             │ Risk         │                │
              │             │ Executor     │                │
              │             └──────┬───────┘                │
              └──────────────┬─────┘─────────────────────────┘
                             ▼
                      Simulation Engine      deterministic ticks · forks · process pool
                             │
                             ▼
                      Optimization Engine    CP-SAT · Hungarian · GA · batching · EDF · routing
                             │
                             ▼
                        World State
```

The agent pipeline is deliberately more than "language model moves robot":

```
Goal → planner (LLM and playbooks) → structured plan → constraint validator → optimization engine
     → simulation in forked worlds → safety and risk validation → human or policy approval → execution
```

Details: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) · [`docs/AGENTS.md`](docs/AGENTS.md) · [`docs/SAFETY.md`](docs/SAFETY.md).

---

## What is inside

| Part | What it does | Read more |
|---|---|---|
| **Digital twin** | Every entity has state: zones, shelves with inventory, robots (position, battery, status, task, path), workers, orders with deadlines, docks, chargers. `WorldState` is the single source of truth. It forks in milliseconds, snapshots to bytes and hashes to a deterministic digest. A semantic spatial graph (`R07 is_inside C`, `C adjacent_to C4`) lets agents reason about space, not only coordinates. | [`DIGITAL_TWIN.md`](docs/DIGITAL_TWIN.md) |
| **Event-sourced world** | Everything happens as one of 46 typed events (`ORDER_CREATED`, `ROBOT_FAILURE`, `AISLE_BLOCKED`, `PLAN_EXECUTED`, ...) applied by a pure reducer. Append-only store, idempotency keys for external commands, periodic snapshots, and replay: a snapshot plus the external events reproduces the exact world digest. | [`SIMULATION.md`](docs/SIMULATION.md) |
| **Deterministic simulation** | Discrete-time engine (1 tick = 1 s) with kinematics, cell capacities, congestion slow-downs, battery drain and charging, picking and unloading with workers, A* pathfinding with congestion costs, Poisson order arrivals over a daily demand profile, replenishment and fault injection. Same seed, bit-identical run. | [`SIMULATION.md`](docs/SIMULATION.md) |
| **Optimization** | One multi-objective cost (lateness, delivery time, tail, congestion, distance, energy, backlog) scores every plan, what-if and benchmark. Robot to batch assignment is a CP-SAT model (OR-Tools) with Hungarian and greedy fallbacks and a memetic genetic allocator, plus order batching, priority-weighted deadline sequencing and routing policies. | [`OPTIMIZATION.md`](docs/OPTIMIZATION.md) |
| **Forecasting** | Holt-Winters demand forecast blended with the twin's demand profile, per-robot battery exhaustion and charger ETA, peak zone congestion, and ranked bottlenecks with concrete recommendations. | [`FORECASTING.md`](docs/FORECASTING.md) |
| **Multi-agent runtime** | Operations Manager, Forecaster, Planner (local LLM, deterministic playbooks, SOP retrieval), Constraint Validator, Optimizer, Simulator (forked worlds in a process pool), Risk Agent (with stability re-runs), Approval Policy, Executor, Explanation. Every decision is a durable record with timings. | [`AGENTS.md`](docs/AGENTS.md) |
| **What-If engine** | "What if demand rises 40%?", "What if we remove two robots?", "What if Zone B is closed?" A scenario language with 13 mutation types and 12 presets, evaluated under several strategies in parallel against a reference run. | [`WHAT_IF.md`](docs/WHAT_IF.md) |
| **Natural-language console** | Deterministic intent routing, parameter extraction into scenarios, and transparent delay attribution ("Zone C congestion accounts for about 61% of predicted delay"). A language model may reword an answer but can never change a number in it. | [`NLQ.md`](docs/NLQ.md) |
| **Safety** | Closed action vocabulary, validation rules (never close the last storage zone, never remove more than a third of the fleet), simulate-before-execute, risk thresholds, stability seeds, approval policy, attributable and idempotent events. | [`SAFETY.md`](docs/SAFETY.md) |
| **Control room UI** | Live Twin (3D and 2D), Decisions, What-If Lab, Forecast, Console, Timeline, Benchmarks, plus the guided demo. A mock mode renders every page offline (`NEXT_PUBLIC_MOCK=1`). | [`frontend/`](frontend) |
| **Pilot case** | One robot at one fixed station, for a first humanoid pilot: objects arrive at a set interval, each attempt has a cycle time and a success rate, a person steps in after the allowed retries, the robot pauses for cart swaps, recharges and breakdowns, and buffer overflow goes to a person as a line stop. Judged shift by shift against stop rules (`robot_share < 0.8`, `interventions > 8`, ...). Every input carries its source (needs sheet, robot data provider, assumed) and the report keeps the three groups apart. `uv run python -m nexus.pilot case.json`. The case file format is described in [`case.schema.json`](backend/nexus/pilot/case.schema.json), with a fully fictional [`example_case.json`](backend/nexus/pilot/example_case.json) to start from. It also reads and writes the [Open pilot case format 1.0](https://github.com/Roboselect360/open-pilot-case-format), created together by RoboSelect360 and Nexus: one file for the station, the robot's figures and their sources, the stop rules, the forecast and the pilot's own measurements. Start from [`fictional_case.json`](backend/nexus/pilot/open_format_examples/valid/fictional_case.json). | [`nexus/pilot`](backend/nexus/pilot) |
| **Observability and persistence** | Prometheus metrics, a provisioned Grafana dashboard, optional OpenTelemetry tracing, structured logs. PostgreSQL or SQLite for events, snapshots, decisions and what-if results, Redis fan-out for the live stream. All optional: the twin runs fully in memory. | [`deploy/`](deploy) |

---

## Run it yourself

### A. Docker Compose (everything)

```bash
git clone https://github.com/raunitgrey7/nexus.git && cd nexus
docker compose up --build
```

| Service | URL |
|---|---|
| Twin UI | http://localhost:3000 |
| API and OpenAPI | http://localhost:8000/docs |
| Grafana (admin / nexus) | http://localhost:3001 |
| Prometheus | http://localhost:9090 |

### B. Local development

```bash
make setup          # uv sync (backend) + npm install (frontend)
make api            # FastAPI + live twin on :8000
make ui             # Next.js on :3000 (second terminal)
make test           # backend test-suite
```

Requirements: Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node 22+, and optionally Docker.

### C. Local LLM (optional)

```bash
ollama pull qwen2.5:7b     # NEXUS_LLM_MODEL; NEXUS_OLLAMA_URL defaults to http://localhost:11434
```

Everything works without it. The planner falls back to deterministic playbooks, explanations and console answers come
from templates with the same numbers, and every run stays reproducible. No API keys, anywhere.

### D. From the command line

```bash
cd backend
uv run nexus demo                                   # twin, R07 fails, candidates simulated, best plan executed
uv run nexus decide --scale small --warmup-min 60 --horizon-min 90 --candidates 8
uv run nexus whatif --preset demand-plus-40
uv run nexus run --scale small --minutes 120 --strategy optimized --fail-robot R07
```

The full timed walkthrough is in [`docs/DEMO.md`](docs/DEMO.md).

---

## Repository map

```
nexus/
├── backend/
│   ├── nexus/
│   │   ├── core/           config (NEXUS_* env), structlog, SimClock, SeededRNG, IdGen
│   │   ├── twin/           entities, WorldState (fork/snapshot/digest), GridMap + SpatialGraph, layouts, DomainModel
│   │   ├── events/         EventType, EventStore (idempotent, append-only), EventBus, reducer, replay
│   │   ├── simulation/     SimulationEngine, Pathfinder (A*/BFS), tasks, OrderGenerator, FaultInjector, KPIs, baseline
│   │   ├── optimization/   objective, constraints, batching, weighted EDF, CP-SAT/Hungarian/greedy/GA, RoutingPolicy, optimized strategy
│   │   ├── forecasting/    HistoryRecorder, Holt-Winters, demand, battery, congestion, bottlenecks, Forecaster
│   │   ├── agents/         situation, planner, validator, executor, simulator (process pool), risk, policy, explain, OperationsManager, ai_planner/nexus_full
│   │   ├── whatif/         scenario DSL, presets, WhatIfEngine
│   │   ├── nlq/            intent router, delay attribution, NLQService
│   │   ├── llm/            Ollama client (structured output), prompts, SOP retrieval
│   │   ├── runtime/        LiveRuntime (loop thread, snapshots, fault presets)
│   │   ├── api/            FastAPI app, routes, WebSocket, pydantic schemas
│   │   ├── persistence/    PostgreSQL/SQLite store, Redis publisher
│   │   └── observability/  Prometheus metrics, OpenTelemetry
│   ├── tests/              96 tests (determinism, replay, reducer, optimization, forecasting, agents, what-if, NLQ, API, WS)
│   ├── benchmarks/         run_benchmark.py → results/latest.json, docs/BENCHMARKS.md, pitch/charts
│   └── scripts/            smoke_twin.py, smoke_sim.py (determinism gate), calibrate.py
├── frontend/               Next.js 15 · TypeScript · Tailwind v4 · react-three-fiber · recharts · zustand
├── deploy/                 Prometheus config, Grafana provisioning + "NEXUS · Live Twin" dashboard, Postgres init
├── docs/                   ARCHITECTURE · DIGITAL_TWIN · SIMULATION · OPTIMIZATION · FORECASTING · AGENTS · SAFETY · WHAT_IF · NLQ · API · DOMAIN_EXTENSION · DEMO · BENCHMARKS · adr/
├── pitch/                  investor deck builder + generated charts
├── docker-compose.yml      postgres · redis · backend · frontend · prometheus · grafana · (ollama profile)
└── Makefile · ROADMAP.md · CONTRIBUTING.md · SECURITY.md · CHANGELOG.md
```

---

## Engineering quality

| Gate | What it checks |
|---|---|
| **96 tests** (`uv run pytest`) | layout invariants, determinism (same seed, same digest), fork continuation, snapshot plus external-event replay, reducer semantics, A*/BFS, CP-SAT against Hungarian against greedy, GA feasibility, batching and deadline sequencing, routing policies, forecasting accuracy, planner, validator and executor idempotency, simulator and risk, approval policy, the full decision cycle, agentic strategies, what-if comparison, NLQ intents and attribution, REST and WebSocket API |
| Determinism gate | `scripts/smoke_sim.py` runs in CI: two runs equal, fork identical, replay verified |
| Lint and types | `ruff check`, `ruff format --check`, `mypy nexus`; `eslint`, `tsc --noEmit` |
| CI (`.github/workflows/ci.yml`) | backend (lint, types, tests with coverage, determinism gate, micro-benchmark), frontend (lint, typecheck, build), Docker image builds |
| Docker | multi-stage images, non-root, health checks; Compose with Postgres, Redis, Prometheus, Grafana |
| Contracts | one pydantic contract (`nexus/api/schemas.py`) mirrored in TypeScript; KPIs defined once (`nexus/simulation/metrics.py`) |

---

## Roadmap

Milestones M0 to M13 (foundation, twin, events, simulation, optimization, forecasting, agents, what-if, API, UI,
benchmarks, docs, ship, deck) are tracked in [`ROADMAP.md`](ROADMAP.md). Next:

* **Physics bridge.** Webots, Gazebo, PyBullet and Isaac Sim adapters so the same twin drives simulated robots with
  real kinematics, then a fleet-manager or WMS adapter for real execution with human approval enforced.
* **Learned policies.** Reinforcement-learning dispatch and routing trained inside the deterministic engine and
  benchmarked against CP-SAT.
* **More domains.** Factory (workcells, AGVs, takt), hospital (wards, porters, clinical priorities), airport, data
  centre, smart building, fleets and supply chains: the same engine with a different `DomainModel`
  ([`docs/DOMAIN_EXTENSION.md`](docs/DOMAIN_EXTENSION.md)).
* **Distributed twins.** Multi-site worlds, shared event streams, federated what-ifs.

---

## Portfolio context

NEXUS is the fourth system in a deliberate progression: **Sherry** (personal AI operating system: execute tasks),
**Sentinel** (AI for software infrastructure: diagnose failures), **Aegis** (AI for security: detect threats) and
**NEXUS** (AI for physical operations: predict, simulate, optimize reality). Each adds a new engineering discipline.
NEXUS adds digital twins, deterministic simulation, operations research and safety-gated multi-agent planning.

---

## License and author

Apache-2.0, see [`LICENSE`](LICENSE). Built by **Raunit Thakur** ([raunitgrey7](https://github.com/raunitgrey7)).
