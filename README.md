<p align="center"><img src="frontend/assets/sitrep-patch.png" alt="SITREP mission patch" width="240"></p>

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

## Day 2 status (Dec 2, 2026) — agents + drones DONE, 50-seed eval running

- Four role agents (`src/agents.py`): **Coordinator** (global min-cost
  matching within severity tiers 1→2→3, cheapest-first; idle + returning
  units are redirectable), **Scout** (drone dispatch + survey downgrade),
  **Medic** (re-triage tops up half-served responses while units are still
  arriving), **Logistics** (read-only fleet picture for the board).
  Orchestrator `AgentTeam` runs scout → downgrades → coordinator → medic
  on every world-version bump. `run_eval.py` now runs baseline + agents
  over the same scenarios/seeds (`--no-drones`, `--baseline-only`,
  `--agents-only` flags).
- **Drones** (added Dec 2 at Ricket's direction — see "Drones" below):
  2 recon units (DRONE-01 at SAFD Station 1, DRONE-02 at Station 6),
  15 m/s straight-line flight, 1500 s battery, 60 s survey hover,
  300 s battery-swap turnaround. Dispatchable by BOTH policies (parity).
- Replay snapshots (`src/replay.py`): per-tick JSON of one scenario run
  for the frontend playback; deterministic.
- Frontend (`frontend/index.html`): Leaflet map + playback (policy
  toggle baseline/agents), EOC board, **drone camera panel** (simulated
  top-down aerial view of the active drone's target area, Esri satellite
  tiles, labeled SIMULATED), and a city-cameras demo layer (see "Video
  sources" below). Replay JSONs: `frontend/replay-seed0-agents.json`
  and `frontend/replay-seed0-baseline.json`
  (generate with `python -m src.replay --seed 0 --policy agents
  --out frontend/replay-seed0-agents.json`).
- First measured numbers, 5-seed smoke with drones
  (`evals/day2-5.json`): baseline mean **199.0s**, coverage 83.3% ≤300s /
  100% ≤480s; agents mean **182.8s**, coverage 86.7% / 100% —
  **response improvement 8.1%, coverage ≤300s +3.3 pp**.
  Baseline-with-drones exactly reproduces the Day 1 5-seed smoke
  (parity verified: drones did not change baseline ground metrics).
  50-seed eval DONE (`evals/day2-50.json`, 50 scenarios, 300 incidents,
  both policies with drones): baseline mean **206.9s**, median run mean
  208.8s, p95 of run p95 465.0s, coverage 79.0% ≤300s / 98.0% ≤480s,
  294/300 responded; agents mean **197.2s**, median run mean 201.0s,
  p95 460.0s, coverage 81.7% / 98.0%, 294/300 responded —
  **response improvement 4.7%, coverage ≤300s +2.7 pp, ≤480s +0.0 pp**.
  Baseline-with-drones exactly reproduces the Day 1 baseline-50
  aggregates (parity verified at 50 seeds). Per-seed: agents better on
  19 seeds, tied on 31, worse on **0**. The 5-seed 8.1% was small-sample
  noise; 4.7% is the honest number. Both policies hit the same wall on
  the saturated runs (worst run mean 325.8s, same 6 uncovered) — the
  fleet, not the policy, is the binding constraint there. Drones:
  264 baseline / 266 agents dispatches, 259 / 261 surveys completed,
  mean survey time 706.5s / 713.7s (creation → survey complete),
  **0 low-battery RTB events** in 530 dispatches.
- Tests: **72 passing** (40 Day 1 + 32 Day 2: 15 drones, 13 agents,
  4 replay).
  New `tests/conftest.py` StubRouter so drone/agent tests run in seconds
  without the OSM graph.
- Bugs found and fixed by the Day 2 tests: (1) a drone dispatch used to
  flip an incident OPEN → RESPONDING, hiding it from the coordinator's
  open-incident scan so no ground unit ever came — fixed in
  `sim.py::_dispatch_drone` (a drone on the way is not a response);
  (2) the matching treated (incident, kind) as one slot, so a fire
  needing two engines only got one — slots are now counted;
  (3) `recall` only reopened an incident when its assigned list was
  empty — it now reopens when no *ground* unit remains.

## Day 3 status (Dec 3, 2026) — event injection + deployment live + polish

- **Event injection** (`src/replay.py`: `branch_events()` + CLI
  `--event {bridge,casualties,weather}` / `--inject-tick`): each branch
  is a real sim run with the event injected through `world.inject()` at
  tick 60 (T+5:00) — bridge closes the N New Braunfels Ave river
  crossing (10 directed edges), casualties grows the worst active
  incident's needs by one medic (+300 s on scene), weather sets
  speed_factor 0.6 (heavy rain). Six branch replays generated
  (agents/baseline × 3 events) alongside the two base replays.
- **Version-bump fix** (`src/sim.py::_apply_event`): road_closure,
  weather, and casualties now bump `world.version`, so the orchestrator
  re-runs `policy.decide()` on the next tick. Without it the replan
  after an injection was invisible. (One-tick decide lag by design:
  the retask shows in the snapshot after the injection tick.)
- **Branch results, agents, seed 0** (base mean 158.3s, coverage
  100% ≤300s): bridge mean **165.0s (+6.7)**, coverage **83.3%**,
  INC-0005 first response 300s → 340s (MED-04's route blocked;
  coordinator re-matches to MED-06/ENG-06); casualties mean **156.7s**,
  MED-01 retasked to INC-0001 at tick 60 (ETA 146.3s); weather mean
  **252.5s (+94.2)**, coverage 83.3%. Baseline is unchanged by
  bridge/casualties (it never retriages — honest contrast) and slows
  to 280.0s in weather. Bridge choice verified empirically: the East
  Commerce St crossing was tried first and rejected (no post-injection
  dispatch uses it); the New Braunfels crossing is the one the tick-235
  dispatch actually uses.
- **Frontend** (`frontend/index.html`): Inject Event card (3 buttons +
  reset to base; each button switches playback to the pre-computed
  branch, seeks to the injection tick, and resumes playing), event-feed
  panel from the replay's `events` array, red dashed bridge polyline
  on the map, branch-vs-base delta in the EOC board, policy toggle
  keeps the current branch. **Look + feel pass** (Ricket: "Looks very
  plain"): dark mission-console styling per `STYLE.md` (orbital
  blues/graphite, #57E6FF sparingly), Spacelys v1 mark in the header
  (`frontend/assets/spacelys-icon-v1.webp`, never redrawn), live-ticking
  EOC telemetry with animated number transitions, smoothly
  interpolated unit movement, pulsing incident markers, drone camera
  with LIVE badge. Map tiles are Esri World Dark Gray Canvas (keyless) — CARTO dark_all now
  requires an API key (watermarked "API KEY REQUIRED" without one),
  so the dark tiles are unusable without an account; the map stays
  fully readable inside the dark console frame.
- **Deployment**: public repo https://github.com/RwTraylor/sitrep,
  GitHub Pages on master root, live at
  https://rwtraylor.github.io/sitrep/frontend/ — frontend loads its
  replay JSONs relatively, no build step. `frontend/.nojekyll` set;
  setup steps in `frontend/DEPLOY.md`.
- **Tests: 91 passing** (72 + 19 new in `tests/test_events.py`:
  version bumps, branch determinism, prefix equality, doc contract,
  bridge connectivity, branch metrics, retask visibility, committed
  files match a fresh run). Footgun found by the tests: `record()`
  with a shared Router leaks a bridge closure into later runs — the
  fixture uses a fresh Router per run; the CLI is one run per process
  and unaffected.

## Day 4 status (Dec 4, 2026) — full eval re-run, failure drills, 241 tests

- **Base 50-seed re-run: thesis reproduced exactly.** Day 3's sim
  changes did not move the numbers — baseline **206.9s** mean (median
  208.8, p95 465, coverage 79.0% ≤300s / 98.0% ≤480s, 294/300) vs
  agents **197.2s** (median 201.0, p95 460, coverage 81.7% / 98.0%,
  294/300). **4.7% faster, +2.7 pp ≤300s, +0.0 pp ≤480s**, per-seed
  better 19 / tied 31 / worse 0. Drones: 264 baseline / 266 agents
  dispatches, 259 / 261 surveys, 0 low-battery RTBs. The 5-seed 8.1%
  figure stays retired. (`evals/day4-50.json`)
- **Failure drills** (`src/drills.py`, `run_eval.py --drill`): three
  bounded degraded-condition evals, 50 seeds each, both policies.
  **Station-closed** (SAFD Station 3 shut the whole run — 2 of the 14
  ground units unavailable, 12 remain):
  baseline 225.8s / agents 214.1s — **5.2% faster, +3.7 pp ≤300s**,
  23/27/0; the edge *grows* when the fleet is thinner, and the tail
  blows out (p95 465 → 620 baseline, 595 agents). **No-drones** (both
  drones grounded): **0.0%, 0.0 pp, 0/50/0 — byte-identical outcomes
  on all 50 seeds.** The whole measured edge flows through the drone
  survey loop; without surveys there is nothing for the coordinator to
  act on (and the greedy baseline's own numbers are identical with or
  without drones, since it never acts on surveys). **Bridge-out** (N
  New Braunfels Ave crossing closed at tick 60 in every scenario, same
  10 edges as Day 3): baseline 209.0s / agents 200.1s — **4.3% faster,
  +2.3 pp ≤300s**, 19/31/0; one incident strands under both policies
  (293/300 responded). **Per-seed worse = 0 in all four evals** (200
  paired comparisons); coverage ≤480s is +0.0 pp everywhere — the edge
  lives in the ≤300s band. Drones across all four evals: 1,591
  dispatches, 1,562 surveys, **0 low-battery RTBs**.
- **Polish pass (Dec 4, submission-surface audit fixes):** the live page
  now shows the 50-seed thesis panel (seed-0 board footnote labeled as a
  single-scenario demo replay), links repo/README/evals, reorders the
  demo above the video wall on phones, gives the drone panel a real
  standby state, adds loading skeletons + a Leaflet-CDN failure message,
  and replaces the developer-facing replay failure copy with a retry
  button. The four cited eval JSONs (`evals/day4-50.json` + 3 drills)
  are force-added to the repo (evals/ is otherwise gitignored) so the
  page's eval links resolve. README/DEPLOY.md now cite the v1 icon
  (`spacelys-icon-v1.webp`) and Esri Dark Gray Canvas tiles; `drills.py`
  names Station 3's units ENG-02/MED-02. The "117 live road cameras"
  total was re-verified live on opencam.live Dec 4 (the per-road list is
  the busiest roads, not an exhaustive sum); all six embedded frame IDs
  verified resolving as JPEGs. **Tests: 253 passing** (241 + 12 new in
  `tests/test_frontend.py` pinning the polish fixes).
- **Tests: 241 passing** (91 → 241, +150, 0 skipped, no placeholders):
  new `tests/test_drills.py` (15), `tests/test_frontend.py` (41,
  replay-JSON schema + snapshot contracts), `tests/test_scenarios.py`
  (11), plus harness (+19), sim (+24), routing (+12), replay (+16),
  agents (+10). Four first-run failures were all test/docstring bugs,
  not sim bugs — including a wrong "ENG-03 belongs to Station 3"
  assumption (unit IDs are positional in STATIONS order; Station 3's
  units are ENG-02/MED-02) and a coverage fixture that implied 4.5 of
  6 incidents. `per_seed_comparison`'s None cases were also fixed
  while writing the tests (baseline-None + agents-value is agents
  better, not worse).
- **Process note:** a runtime restart mid-morning killed the first
  attempt at all four evals plus the suite (no outputs survived);
  everything was git-tracked, so the venv was rebuilt and all four
  evals re-run with logs in `evals/*.log`. Full detail in
  `hidden_files/day4-2026-12-04.md` (goal workspace, not in this repo).

## Day 5 status (Dec 4, 2026) — flock mode + dispatcher approval, 300 tests

Ricket's order after reading the submission copy: integrate drones deeper
with a flock option — plus a human-in-the-loop mode. Both landed Dec 4.
Neither touches the demo video or the submission copy numbers, and the
base thesis is untouched: **4.7% faster, +2.7 pp ≤300s** (day4-50.json).

- **Flock mode** (`--flock`, default OFF; `src/sim.py`,
  `src/agents.py`, `src/policies.py`): the Scout dispatches BOTH drones
  as one tasked group to a single incident. Assumptions, stated openly:
  parallel survey halves the 60 s hover to **30 s** (completes on the
  first member's hover; the other is recalled at once); the flock RTB
  rule uses the LOWER of the two drones' batteries (one RTB decision,
  both return together); all-or-nothing dispatch (either drone
  unavailable → single-drone fallback). Baseline gets flock dispatch
  too but never acts on surveys (parity). Replay schema: doc
  `"flock": true/false`, `"flock_id"` on drone snapshots only while
  flocked (flock-off replays byte-identical). Frontend: Flock toggle
  (default Off) + grouped centroid marker with a "FLOCK-1" badge +
  "FLOCK SURVEY — SIMULATED" panel label.
- **Flock eval — 50 seeds, both policies, flock ON**
  (`evals/flock-50.json`): **a measured null — slightly negative.**
  Agents-flock **199.8s** vs baseline-flock 206.9s (**3.4% faster,
  +1.7 pp ≤300s**, 14/36/0); vs agents-single-drone 197.2s it is
  **+2.6s slower, −1.0 pp** (0/42/8 — flock never wins a seed).
  Mechanism: surveys completed fell 261 → 168 — with only 2 drones
  and 6 incidents per scenario, flocking both to one incident halves
  survey throughput and the 30 s hover saving is swamped by queueing.
  Baseline-flock is identical to baseline-single on all 50 seeds.
- **Dispatcher approval — human-in-the-loop** (`--hitl`, World
  default ON; harness/evals pass HITL explicitly OFF for base/flock
  paths): a REPLAN — any `decide()` outcome changing an existing
  assignment (redirect, recall, re-match) — queues for dispatcher
  approval and executes at approve-at = now + **2 ticks (10
  sim-seconds)**, re-validated before executing (dropped, never forced,
  if the slot filled). **Initial dispatch executes immediately.**
  Safety actions (drone low-battery RTB, flock second-member recall)
  are never queued. Snapshots carry a `queue` array; the `events`
  array carries `replan_approved` entries. Frontend: Dispatcher
  approval toggle (default ON) + queue panel ("Dispatcher approval —
  simulated", with the modeled-delay note). HITL replays:
  `replay-seed0-agents-hitl.json` (4 queue entries, 3 approvals),
  `replay-seed0-baseline-hitl.json` (0/0 — the baseline never
  replans, so nothing ever queues).
- **HITL eval — 50 seeds, both policies, HITL ON**
  (`evals/hitl-50.json`): agents-HITL **198.9s** vs baseline-HITL
  206.9s (**3.9% faster, +1.7 pp ≤300s**, 16/34/0); vs agents day-4
  197.2s, HITL costs **+1.7s (+0.9%), −1.0 pp** (1/44/5) — a small,
  real cost, mostly on survey downgrades; the thesis survives.
  Baseline-HITL is identical run-for-run to day-4 baseline. Replans:
  agents queued 73, approved 67, dropped 6; baseline queued 0.
- **Real-world grounding** (`hidden_files/flock-grounding-2026-12-04.md`,
  28 sourced URLs): SAFD flies drones since at least 2017 (SAR,
  hazmat, high-water rescue, arson; 2 Fotokite Sigma tethered systems
  bought Sept 2026, $99,362.25; FAA BVLOS waiver 91.113-2026-00814 —
  Provision 16 defaults to one aircraft per pilot). SAPD RAVEN
  launched late 2018 (8 officers, 12 DJI drones, ~300 calls/month by
  mid-2023). 1-pilot-multi-drone is FAA-approved elsewhere since Sept
  2025 (LVMPD first); **no San Antonio agency on that list**, and no US
  agency was found flying an autonomous coordinated flock at a live
  incident — SITREP's flock mode is a planning model, not current
  agency practice.
- **Tests: 300 passing** (253 + 15 HITL in `tests/test_hitl.py` + 14
  flock in `tests/test_flock.py` + 2 frontend contract tests + 16
  parametrized replay-contract instances from the 4 new replay
  files). Replay-file count test went 8 → 10 → 12; doc/unit key
  contracts allow the optional `"flock"` / `"hitl"` / `"queue"` /
  `"flock_id"` keys.

## Drones

**Stated assumptions (all in `src/sim.py`).** Flight speed 15 m/s
(~34 mph); battery 1500 s (25 min); survey hover 60 s; battery-swap
turnaround 300 s after landing; dispatch requires outbound + hover +
return + 180 s margin; return-to-base fires when the battery can no
longer cover the return leg + 120 s margin. Straight-line flight (no
roads in the air). These are planning assumptions, stated openly — the
same honesty bar as the road speeds and on-scene durations.

**Parity rule (keeps the thesis honest).** Drones are dispatchable by
BOTH the coordinated team and the greedy baseline. The baseline flies
them to unsurveyed incidents but never acts on what they see. The
measured improvement is coordination, not having drones.

**Response definition.** Response time = first GROUND unit arrival.
A drone arriving on scene is eyes only: it never sets `response_s`,
never flips an incident to RESPONDING, and a drone alone never counts
an incident as responded.

**Survey downgrade.** After a drone completes its 60 s survey, a
**crash** scene's second-listed unit (the medic) is released back to
the pool and `units_needed` shrinks so nothing re-dispatches a
replacement. Severity-1 medical/fire scenes are never downgraded;
hazmat needs its one unit. The baseline never downgrades.

**Return-to-base.** A drone returns home after its survey, when its
battery can no longer cover the return leg + margin, or when recalled.
Landing starts the 300 s turnaround (battery swap); the battery refills
to full when the turnaround completes. A drone in turnaround cannot be
dispatched.

## Video sources (surveyed Dec 2, 2026 — what is actually reachable)

Free, no credentials, no login, no key for all of these. **TxDOT
cameras are refreshing still images (every 1–5 min), NOT continuous
video; no HLS/RTSP stream was verified for any source.** Nothing here
is a drone or incident-scene feed — highway cameras only. Usable as a
demo "city cameras" layer only; **never as eval inputs**.

- **opencam.live — San Antonio: 117 live road cameras** (total per
  opencam.live, verified Dec 4, 2026; busiest roads I-35: 33,
  I-10: 29, I-37: 14, US 281: 9, US 90: 8, SH 151: 5, SH 16: 1),
  free, no account — https://opencam.live/traffic-cameras/texas/san-antonio
- All six frame URLs embedded in the frontend's traffic-cam wall were
  verified resolving as real images on Dec 4, 2026 (the US 281 at Olmos
  frame was the one verified on Dec 2):
  https://opencam.live/api/cctv/frame/cp8A1RAUzzO?size=normal
  (US 281 at Olmos)
- TxDOT TransGuide official San Antonio cameras (public, no login;
  camera viewer is a JS app) — https://its.txdot.gov/ITS_V3/sat/sat.htm
- TxDOT live-cameras page ("camera footage is not recorded; for
  real-time monitoring only") —
  https://www.txdot.gov/discover/live-traffic-cameras.html
- DriveTexas (official portal) — https://www.drivetexas.org
- webcam.travel San Antonio traffic —
  https://www.webcam.travel/en/city/San-Antonio_R253556/traffic
- opencctv.org: 6 cams (5 USGS water + 1 TxDOT)

The video layer is built on **simulated drone camera views first**
(the frontend's drone camera panel); real feeds appear only as the
demo layer above.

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
