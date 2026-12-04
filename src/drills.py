"""Failure drills (Day 4): degraded-condition evals.

Each drill runs BOTH policies over the same 50 seeded scenarios under one
degraded condition and measures graceful degradation -- same metrics as the
base eval, so a drill result is directly comparable to the thesis numbers.
No new features: drills only configure the existing sim/harness
(fleet composition, drone availability, one injected event).

Drills:
- station-closed: SAFD Station 3 closed for the whole run (ENG-03 +
  MED-03 unavailable). Drones unaffected -- they are based at Stations 1
  and 6, and a closed station elsewhere does not ground them.
- no-drones: both drone recon units grounded (with_drones=False). The
  fleet is ground-only; parity holds because neither policy gets drones.
- bridge-out: the N New Braunfels Ave river crossing (same 10 directed
  edges as the Day 3 seed-0 branch) closes at T+5:00 in EVERY scenario.
  The edges are seed-independent -- they come from the OSM snapshot, not
  from any one scenario -- so the same event list is injected into all 50
  runs. This is the Day 3 bridge branch generalized from seed 0 to the
  full eval.

Run one:  python run_eval.py --drill station-closed --out evals/drill-station-closed-50.json
Run all:  python -m src.drills
"""
import json
import os
import time

from .agents import AgentTeam
from .harness import run_eval
from .policies import GreedyBaseline
from .replay import branch_events

# Station closed for the station-closed drill: central (1425 E Commerce
# St), and -- deliberately -- neither drone base (Stations 1 and 6), so
# the drill isolates the loss of two ground units.
CLOSED_STATION = "SAFD Station 3"

# Tick at which the bridge closes in the bridge-out drill (T+5:00, the
# same injection tick as the Day 3 UI branch).
BRIDGE_TICK = 60

DRILLS = {
    "station-closed": {
        "description": f"{CLOSED_STATION} closed for the whole run "
                       "(ENG-03 + MED-03 unavailable); drones unaffected.",
        "fleet_kwargs": {"exclude_stations": (CLOSED_STATION,)},
        "with_drones": True,
        "extra_events_kind": None,
    },
    "no-drones": {
        "description": "Both drone recon units grounded; ground-only fleet.",
        "fleet_kwargs": {},
        "with_drones": False,
        "extra_events_kind": None,
    },
    "bridge-out": {
        "description": "N New Braunfels Ave river crossing closed at "
                       "T+5:00 in every scenario (same 10 directed edges "
                       "as the Day 3 seed-0 branch).",
        "fleet_kwargs": {},
        "with_drones": True,
        "extra_events_kind": "bridge",
    },
}


def drill_extra_events(kind, router_path):
    """Build the drill's injected events. Only the bridge-out drill
    injects anything; the other two degrade the fleet, not the world."""
    if kind is None:
        return []
    if kind == "bridge":
        events, _ = branch_events(0, "bridge", tick=BRIDGE_TICK,
                                  osm_path=router_path)
        return events
    raise ValueError(f"unknown drill event kind: {kind}")


def run_drill(name, n=50, seed_start=0, policies=None, router_path=None,
              out_path=None):
    """Run one drill over n seeded scenarios under both policies.
    Returns the same results shape as run_eval, plus drill metadata."""
    if name not in DRILLS:
        raise ValueError(f"unknown drill: {name} "
                         f"(known: {', '.join(sorted(DRILLS))})")
    definition = DRILLS[name]
    router_path = router_path or os.path.join(
        os.path.dirname(__file__), "..", "data", "osm_downtown.json")
    events = drill_extra_events(definition["extra_events_kind"], router_path)
    results = run_eval(
        n=n, seed_start=seed_start,
        policies=policies or [GreedyBaseline(), AgentTeam()],
        router_path=router_path, with_drones=definition["with_drones"],
        fleet_kwargs=definition["fleet_kwargs"], extra_events=events,
        out_path=None)
    results["drill"] = name
    results["drill_description"] = definition["description"]
    results["generated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                            time.gmtime())
    if out_path:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(results, fh, indent=2)
    return results


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Run all SITREP failure drills.")
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--seed-start", type=int, default=0)
    ap.add_argument("--out-dir", default="evals")
    args = ap.parse_args()
    for name in sorted(DRILLS):
        out = os.path.join(args.out_dir, f"drill-{name}-{args.n}.json")
        res = run_drill(name, n=args.n, seed_start=args.seed_start,
                        out_path=out)
        from .harness import compare
        c = compare(res["policies"][GreedyBaseline.name]["runs"],
                    res["policies"][AgentTeam.name]["runs"])
        print(f"drill: {name}")
        print(f"  baseline mean: {c['baseline']['mean_response_s']:.1f}s  "
              f"agents mean: {c['agents']['mean_response_s']:.1f}s  "
              f"improvement: {c['response_time_improvement_pct']:.1f}%")
        print(f"  coverage <=300s: baseline "
              f"{c['baseline']['coverage_300s']*100:.1f}%  agents "
              f"{c['agents']['coverage_300s']*100:.1f}%  "
              f"({c['coverage_300s_improvement_pp']:+.1f} pp)")
        print(f"  wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
