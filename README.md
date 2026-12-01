# SITREP — live multi-agent Emergency Operations Center

Zyrelyx Global AI Hackathon, Dec 1–7, 2026. Solo entry. $15,000 winner-take-all.
Sprint rule: ALL core code, prompts, and agent logic written Dec 1–7, 2026.

## What it is

An Emergency Operations Center (EOC), not incident command. Four agents
(coordinator, scout, medic, logistics) hold the common operating picture for
central San Antonio, coordinate agencies and resources city-wide, and replan
live as the user injects events (bridge out, new casualties, weather change).
A run ends with measured outcomes against a no-coordination baseline:
response time and coverage across 50+ seeded scenarios.

## The thesis is a number

> "A coordinated multi-agent team cut response time by X% and raised coverage
> by Y% across N seeded incident runs, against the same scenarios run with no
> coordination."

X and Y come from `run_eval.py`, never from a mockup. Placeholder numbers are
banned from every submission material.

## Day 1 status (Dec 1, 2026) — DONE

- Sim engine (`src/sim.py`): tick loop (5 sim-s/tick), units, incidents,
  dispatch, on-scene/return lifecycle, EOC phases (monitoring → response →
  recovery), event bus (incident / road_closure / weather / casualties).
- Real routing (`src/routing.py`): OSM road network for downtown/central San
  Antonio (36,924 nodes, 8,727 ways, Overpass 2026-12-01). Dijkstra shortest
  time; one-way tags respected; snap gaps counted at urban speed; road
  closures force detours or an honest no-route failure. Units never move in
  straight lines.
- Scenario seeding (`src/scenarios.py` + `data/seeds.json`): seeded from REAL
  SAPD Calls for Service data (see below). Deterministic: same seed → same run.
- Baseline policy (`src/policies.py`): greedy no-coordination — nearest idle
  unit per required kind, no pre-positioning, no replanning.
- Eval harness (`src/harness.py` + `run_eval.py`): runs N scenarios under a
  policy, reports mean/median/p95 response and coverage @300s/@480s.
  Agents and baseline run the SAME scenarios with the SAME seeds.

Run it:

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python run_eval.py --n 5 --seed-start 0    # smoke run
.venv/bin/python run_eval.py --n 50 --seed-start 0 --out evals/baseline-50.json
.venv/bin/python -m pytest tests/ -q
```

## Grounding: what is real, what is assumed

**Real.**
- Road network: OpenStreetMap, downtown/central San Antonio bbox
  (29.4000–29.4600, -98.5300–-98.4500), downloaded 2026-12-01 via Overpass.
- Scenario problem types, hour-of-day, and mix: SAPD Calls for Service,
  City of San Antonio Open Data (CC BY 4.0),
  https://data.sanantonio.gov/dataset/sapd-calls-for-service
  (CKAN datastore, pulled 2026-12-01). CENTRAL service area, 2025:
  1,346 emergency calls; top problems Shooting In Progress (610), Cutting
  In Progress (259), Robbery of Individual (234), Robbery In Progress (106).
  P1 response: mean 283s, median 244s (n=1,006). Hourly distribution from a
  754-record 2025 sample (night peak 21:00–23:00, trough 08:00).
  Raw aggregates: `data/sapd_aggregates_2025.json`,
  `data/sapd_central_emergency_sample.json` (2,000 records).
- Unit home bases: 7 real SAFD stations from OSM (Stations 1, 3, 4, 5, 6, 7,
  11); Station 3 cross-checked at 1425 E Commerce St on sanantonio.gov.
  One engine + one medic per station = 14 units.

**Assumed, stated openly.**
- The SAPD dataset carries ZIP + service area, NOT coordinates. Scenario
  locations are sampled uniformly inside the downtown/central bbox.
- Category mix: medical 56.1% / crash 35.9% computed from real 2025 CENTRAL
  counts of the mapped SAPD problems (medical 46,708; crash 29,945);
  fire 5% / hazmat 3% are stated assumptions — no SAPD counterpart in the top
  counts (SAFD-side incidents). See `data/seeds.json` for the derivation.
- Planning speeds by road class (motorway 55 … residential 25 mph) are
  planning assumptions, not measured speeds. Emergency vehicles in reality
  run lights-and-sirens; the sim uses posted-ish speeds, which makes its
  response times conservative, not flattering.
- On-scene durations (medical 25 min, crash 20 min, fire 30 min,
  hazmat 40 min) are planning assumptions.
- Coverage targets: 300s / 480s. SAPD's real P1 median is 244s; 480s is the
  looser "covered" bar, 300s the tighter one.

## Layout

- `src/` — sim, routing, scenarios, policies, harness (Dec 2: agents)
- `data/` — OSM snapshot, SAPD aggregates/sample, seeds.json, SAFD stations
- `tests/` — pytest suite (target 200+ by Dec 4)
- `evals/` — harness output JSON (measured numbers only)

## Roadmap (plan v2)

- Dec 2: agent framework + orchestrator + first agents-vs-baseline runs
- Dec 3: role agents + event injection UI + deployment live (rough, public)
- Dec 4: full eval runs (50+ seeded scenarios) + agent-timeout failure drills
- Dec 5: numbers locked + video of a full live run
- Dec 6: submission copy (proof-first) + video final
- Dec 7: his submit tap

## Organizer flag

Zyrelyx has no verifiable track record, judges unnamed, Devpost does not
escrow prizes — payment risk is real, not a disqualifier. The build is
portfolio-grade either way.
