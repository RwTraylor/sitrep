"""Per-tick replay snapshots.

Runs one scenario with a policy and dumps the world state each tick to
JSON, for the frontend playback and for video rendering. Deterministic:
same seed + policy -> identical snapshots (the sim has no wall-clock or
unseeded randomness in it).

Snapshot shape (one entry per tick):
  t           -- seconds since scenario start
  incidents   -- [{id, lat, lon, category, severity, status,
                   response_s, surveyed, surveyed_by, assigned_units}]
  units       -- [{id, kind, lat, lon, status, incident_id,
                   battery_s, turnaround_until}]
"""
import argparse
import json
import os

from .agents import AgentTeam
from .policies import GreedyBaseline
from .scenarios import build_fleet, generate_scenario
from .sim import TICK_S, Event, World
from .routing import Router

POLICIES = {"baseline": GreedyBaseline, "agents": AgentTeam}

DEFAULT_ROUTER = os.path.join(
    os.path.dirname(__file__), "..", "data", "osm_downtown.json")


def snapshot(world):
    return {
        "t": world.tick * TICK_S,
        "incidents": [
            {
                "id": i.id, "lat": i.lat, "lon": i.lon,
                "category": i.category, "severity": i.severity,
                "status": i.status, "response_s": i.response_s,
                "surveyed": i.surveyed, "surveyed_by": i.surveyed_by,
                "assigned_units": list(i.assigned_units),
            }
            for i in world.incidents.values()
        ],
        "units": [
            {
                "id": u.id, "kind": u.kind, "lat": u.lat, "lon": u.lon,
                "status": u.status, "incident_id": u.incident_id,
                "battery_s": u.battery_s,
                "turnaround_until": u.turnaround_until,
            }
            for u in world.units.values()
        ],
    }


def record(policy, scenario, router, max_ticks=None):
    """Run one scenario under a policy; return the replay document."""
    world = World(router, build_fleet(), seed=scenario.seed)
    last_version = -1
    for spec in scenario.incidents:
        spec = dict(spec)
        tick = spec.pop("tick")
        world.inject(Event(tick, "incident", spec))
    total = max_ticks if max_ticks is not None else scenario.duration_ticks
    snaps = []
    for _ in range(total):
        if world.version != last_version:
            policy.decide(world)
            last_version = world.version
        world.step()
        snaps.append(snapshot(world))
    extra = 0
    while world._active_incidents() and extra < 720:
        if world.version != last_version:
            policy.decide(world)
            last_version = world.version
        world.step()
        snaps.append(snapshot(world))
        extra += 1
    return {
        "seed": scenario.seed,
        "policy": type(policy).__name__,
        "n_incidents": len(scenario.incidents),
        "ticks": snaps,
        "metrics": world.metrics(),
    }


def main():
    ap = argparse.ArgumentParser(description="Record a SITREP replay.")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--policy", choices=sorted(POLICIES), default="agents")
    ap.add_argument("--router", default=DEFAULT_ROUTER)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    router = Router(args.router)
    scenario = generate_scenario(args.seed)
    doc = record(POLICIES[args.policy](), scenario, router)
    with open(args.out, "w") as fh:
        json.dump(doc, fh)
    m = doc["metrics"]
    print(f"wrote {args.out}: seed {args.seed} policy {args.policy} "
          f"{len(doc['ticks'])} ticks, mean {m['mean_response_s']:.1f}s, "
          f"coverage<=300s {m['coverage_300s']:.1%}")


if __name__ == "__main__":
    main()
