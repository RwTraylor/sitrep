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
                   battery_s, turnaround_until,
                   flock_id}]   # flock_id only on a drone unit while it
                                # is flying as part of a flock (both
                                # members share one flock_id per tasked
                                # group); absent otherwise, so replays
                                # recorded with flock off are unchanged.
  queue       -- [{id, unit_id, incident_id, action, approve_at_tick}]
                                # pending dispatcher-approval replans;
                                # present only when the run was recorded
                                # with HITL on, so HITL-off replays are
                                # byte-identical to base replays.
Replay doc top level also carries "flock": true/false (whether the run
was recorded with flock mode on) and, only when HITL is on, "hitl":
true (HITL-off docs carry no "hitl" key at all).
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

# Injection tick for the Day 3 event-injection UI (T+5:00 into the run).
# At tick 60 of seed 0 two incidents are active with units enroute, so
# every event type has something to act on.
INJECT_TICK = 60

# Log kinds worth showing in the frontend event feed. Noisy movement
# entries (arrived, returned_home, drone_on_scene, event_queued) are left
# out; the feed is the EOC's decision trail, not a movement log.
EVENT_FEED_KINDS = {
    "incident_created", "event", "roads_closed", "weather",
    "casualties_updated", "dispatch", "recall", "survey_downgrade",
    "first_arrival", "incident_cleared", "survey_complete", "no_route",
    "drone_rtb_low_battery", "drone_dispatch_refused_battery",
    "drone_dispatch_refused_turnaround", "replan_approved",
}


def format_log_entry(tick, entry):
    """One world-log entry -> {"t", "tick", "kind", "text"} for the
    frontend event feed. Returns None for kinds the feed skips."""
    kind = entry[1]
    if kind not in EVENT_FEED_KINDS:
        return None
    t = tick * TICK_S
    if kind == "incident_created":
        text = f"New incident {entry[2]} ({entry[3]})"
    elif kind == "event":
        text = f"EVENT injected: {entry[2]}"
    elif kind == "roads_closed":
        text = f"Road closure: {entry[2]} directed edges closed"
    elif kind == "weather":
        text = f"Weather: all travel speed x{entry[2]}"
    elif kind == "casualties_updated":
        text = f"Casualties updated at {entry[2]} — needs grew"
    elif kind == "dispatch":
        text = f"{entry[2]} dispatched -> {entry[3]} (ETA {entry[4]}s)"
    elif kind == "recall":
        text = f"{entry[2]} recalled from {entry[3]}"
    elif kind == "survey_downgrade":
        text = f"Survey downgrade: {entry[3]} released from {entry[2]}"
    elif kind == "first_arrival":
        text = f"First ground arrival {entry[2]} ({entry[3]}s)"
    elif kind == "incident_cleared":
        text = f"{entry[2]} cleared"
    elif kind == "survey_complete":
        text = f"Survey complete {entry[2]} by {entry[3]} ({entry[4]}s)"
    elif kind == "no_route":
        text = f"NO ROUTE {entry[2]} -> {entry[3]} (graph disconnected)"
    elif kind == "drone_rtb_low_battery":
        text = f"{entry[2]} RTB low battery ({entry[4]}s left)"
    elif kind == "drone_dispatch_refused_battery":
        text = f"Drone dispatch refused: battery ({entry[2]} -> {entry[3]})"
    elif kind == "drone_dispatch_refused_turnaround":
        text = f"Drone dispatch refused: turnaround ({entry[2]} -> {entry[3]})"
    elif kind == "replan_approved":
        # entry: (tick, "replan_approved", replan_id, unit_id,
        #         incident_id, action)
        if entry[5] == "recall":
            text = (f"Dispatcher approved replan {entry[2]}: {entry[3]} "
                    f"recalled from {entry[4]}")
        else:  # redirect
            text = (f"Dispatcher approved replan {entry[2]}: {entry[3]} "
                    f"redirected -> {entry[4]}")
    else:
        return None
    return {"t": t, "tick": tick, "kind": kind, "text": text}


def event_feed(world):
    """The world's audit log, flattened into feed entries in tick order."""
    feed = []
    for tick, *entry in world.log:
        item = format_log_entry(tick, (tick, *entry))
        if item is not None:
            feed.append(item)
    return feed


def bridge_edges(osm_path=DEFAULT_ROUTER,
                 street="North New Braunfels Avenue"):
    """Directed edges of every bridge-tagged segment of the named street,
    both directions, plus the polyline for the frontend map marker.
    Deterministic from the OSM snapshot.

    Street choice (verified, not assumed): the N New Braunfels Ave bridge
    is the crossing a post-injection seed-0 dispatch actually uses -- the
    unit sent to INC-0005 at tick 235 crosses it, so closing it delays
    that incident's first arrival 300s -> 340s and drops coverage <=300s
    100% -> 83% (agents). The East Commerce St crossing was tried first
    and rejected: no seed-0 dispatch route after the injection tick uses
    it, so closing it changes nothing measurable -- a button that does
    nothing is worse than a bridge with a smaller name."""
    with open(osm_path, encoding="utf-8") as fh:
        osm = json.load(fh)
    nodes = osm["nodes"]
    edges, polyline = [], []
    for way in osm["ways"]:
        tags = way.get("tags", {})
        if tags.get("name") != street or not tags.get("bridge"):
            continue
        ids = way["nodes"]
        for a, b in zip(ids, ids[1:]):
            edges.append((a, b))
            edges.append((b, a))
        for nid in ids:
            if str(nid) in nodes:
                polyline.append(list(nodes[str(nid)]))
    return edges, polyline


def branch_events(seed, kind, tick=INJECT_TICK, osm_path=DEFAULT_ROUTER):
    """Build the Event object(s) for one Day 3 injection, plus the
    `injected` metadata the frontend shows. Deterministic from the seed:
    the same seed + kind always yields the same event.

    - bridge: close every bridge-tagged segment of N New Braunfels Ave
      (the crossing a seed-0 post-injection dispatch uses; see
      bridge_edges).
    - casualties: the highest-severity incident active at `tick` gains one
      medic in units_needed and +300 s on scene.
    - weather: heavy rain, all travel 40% slower from `tick` on.
    """
    if kind == "bridge":
        edges, polyline = bridge_edges(osm_path)
        if not edges:
            raise ValueError("no bridge edges found for N New Braunfels Ave")
        return ([Event(tick, "road_closure", {"edges": edges})],
                [{"kind": "bridge", "tick": tick, "t": tick * TICK_S,
                  "label": "Bridge out — N New Braunfels Ave",
                  "detail": f"{len(edges)} directed edges closed on the "
                            "New Braunfels Ave river crossing",
                  "bridge_polyline": polyline}])
    if kind == "casualties":
        scenario = generate_scenario(seed)
        created = [(i, s) for i, s in enumerate(scenario.incidents)
                   if s["tick"] <= tick]
        if not created:
            raise ValueError(f"no incident active at tick {tick}")
        idx, spec = min(created,
                        key=lambda p: (p[1]["severity"], p[1]["tick"], p[0]))
        inc_id = f"INC-{idx:04d}"
        units = list(spec["units_needed"]) + ["medic"]
        return ([Event(tick, "casualties",
                       {"incident_id": inc_id, "units_needed": units,
                        "on_scene_s": spec["on_scene_s"] + 300})],
                [{"kind": "casualties", "tick": tick, "t": tick * TICK_S,
                  "label": f"New casualties — {inc_id} ({spec['category']})",
                  "detail": f"needs grew to {units}; "
                            f"on scene +300s (was {spec['on_scene_s']}s)",
                  "incident_id": inc_id}])
    if kind == "weather":
        return ([Event(tick, "weather", {"speed_factor": 0.6})],
                [{"kind": "weather", "tick": tick, "t": tick * TICK_S,
                  "label": "Weather change — heavy rain",
                  "detail": "all travel 40% slower (speed x0.6) from here on"}])
    raise ValueError(f"unknown branch event kind: {kind}")


BRANCH_EVENTS = ("bridge", "casualties", "weather")


def snapshot(world):
    snap = {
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
                **({"flock_id": u.flock_id}
                   if u.kind == "drone" and u.flock_id is not None else {}),
            }
            for u in world.units.values()
        ],
    }
    if world.hitl:
        # The approval queue is observable in the data, not just internal
        # state. HITL-off runs omit the key entirely (byte-identical).
        snap["queue"] = world.pending_replans()
    return snap


def record(policy, scenario, router, max_ticks=None, events=None,
           injected=None, flock=False, hitl=False):
    """Run one scenario under a policy; return the replay document.

    `events` -- extra Event objects injected through the world event bus
    (e.g. a Day 3 branch event). `injected` -- metadata describing them
    for the frontend. The doc's `events` array is the world's audit log
    as a frontend event feed; `injected` marks the branch. `flock` --
    record with flock mode on (default off); the doc carries
    `"flock": true/false` and flocked drone snapshots carry `flock_id`.
    `hitl` -- record with dispatcher-approval mode on (default off, so
    base replays stay byte-identical); the doc carries `"hitl": true`
    only when on, and snapshots carry the pending-approval `queue`.
    """
    world = World(router, build_fleet(), seed=scenario.seed,
                  flock_mode=flock, hitl=hitl)
    last_version = -1
    for spec in scenario.incidents:
        spec = dict(spec)
        tick = spec.pop("tick")
        world.inject(Event(tick, "incident", spec))
    for event in events or []:
        world.inject(event)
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
    doc = {
        "seed": scenario.seed,
        "policy": type(policy).__name__,
        "flock": flock,
        "n_incidents": len(scenario.incidents),
        "ticks": snaps,
        "metrics": world.metrics(),
        "events": event_feed(world),
        "injected": injected or [],
    }
    if hitl:
        # HITL-off docs carry no "hitl" key at all (byte-identical).
        doc["hitl"] = True
    return doc


def main():
    ap = argparse.ArgumentParser(description="Record a SITREP replay.")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--policy", choices=sorted(POLICIES), default="agents")
    ap.add_argument("--router", default=DEFAULT_ROUTER)
    ap.add_argument("--event", choices=BRANCH_EVENTS, default=None,
                    help="Day 3 branch: inject this event at --inject-tick")
    ap.add_argument("--inject-tick", type=int, default=INJECT_TICK)
    ap.add_argument("--flock", action="store_true",
                    help="record with flock mode on (both drones as one "
                         "tasked group)")
    ap.add_argument("--hitl", action="store_true",
                    help="record with dispatcher-approval mode on "
                         "(replans wait 2 ticks for approval; default "
                         "off, so base replays stay byte-identical)")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    router = Router(args.router)
    scenario = generate_scenario(args.seed)
    events, injected = ([], [])
    if args.event:
        events, injected = branch_events(args.seed, args.event,
                                         args.inject_tick, args.router)
    doc = record(POLICIES[args.policy](), scenario, router,
                 events=events, injected=injected, flock=args.flock,
                 hitl=args.hitl)
    with open(args.out, "w") as fh:
        json.dump(doc, fh)
    m = doc["metrics"]
    print(f"wrote {args.out}: seed {args.seed} policy {args.policy} "
          f"flock {args.flock} hitl {args.hitl} event {args.event or '-'} "
          f"{len(doc['ticks'])} ticks, mean {m['mean_response_s']:.1f}s, "
          f"coverage<=300s {m['coverage_300s']:.1%}")


if __name__ == "__main__":
    main()
