"""Dispatch policies: the decision-maker plugged into the sim.

Dec 1 ships the fair no-coordination baseline. Dec 2 adds the agent
orchestrator behind the same interface, so the eval harness can run both
policies over identical scenarios and seeds -- the comparison is the thesis.

Policy interface: decide(world) is called every tick. It may dispatch idle
units to open incidents. It must never invent units, teleport, or fake a
route: all movement goes through World.dispatch, which routes on real roads.
"""
import networkx as nx

from .sim import UNIT_IDLE, INCIDENT_OPEN


class Policy:
    name = "base"

    def decide(self, world):
        raise NotImplementedError


class GreedyBaseline(Policy):
    """No-coordination baseline: for each open incident (worst severity
    first), send the nearest idle unit of each required kind. No
    pre-positioning, no re-planning, no queueing across incidents, no
    consideration of what the next incident might need. This is what
    'no coordination' looks like -- and it is the bar the agents must beat
    on the SAME scenarios with the SAME seeds."""

    name = "baseline-greedy"

    def decide(self, world):
        open_incs = [i for i in world.incidents.values()
                     if i.status == INCIDENT_OPEN]
        open_incs.sort(key=lambda i: (i.severity, i.created_s))
        # One single-source Dijkstra per idle unit, reused across all open
        # incidents -- never one Dijkstra per (unit, incident) pair.
        idle_by_kind = {}
        for kind in ("engine", "medic"):
            idle_by_kind[kind] = world.available_units(kind)
        dists = {}
        for kind, units in idle_by_kind.items():
            for u in units:
                try:
                    dists[u.id] = world.router.distances_from(u.lat, u.lon)
                except Exception:
                    dists[u.id] = None
        for inc in open_incs:
            for kind in inc.units_needed:
                best, best_t = None, float("inf")
                for u in idle_by_kind.get(kind, []):
                    if u.status != UNIT_IDLE or u.id not in dists or dists[u.id] is None:
                        continue
                    _, lengths = dists[u.id]
                    t = world.router.travel_seconds_cached(lengths, None, inc.lat, inc.lon)
                    if t is not None and t < best_t:
                        best, best_t = u, t
                if best is not None:
                    if world.dispatch(best, inc):
                        idle_by_kind[kind] = [u for u in idle_by_kind[kind]
                                              if u.id != best.id]
