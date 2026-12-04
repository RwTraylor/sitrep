"""Dispatch policies: the decision-maker plugged into the sim.

Dec 1 ships the fair no-coordination baseline. Dec 2 adds the agent
orchestrator behind the same interface, so the eval harness can run both
policies over identical scenarios and seeds -- the comparison is the thesis.

Policy interface: decide(world) is called every tick. It may dispatch idle
units to open incidents. It must never invent units, teleport, or fake a
route: all movement goes through World.dispatch, which routes on real roads
(ground) or straight-line flight (drones).

Parity rule (Dec 2): BOTH policies run with the same 2-drone fleet. The
baseline dispatches drones to incidents too -- it just never acts on what
the drone sees. A drone without coordination is a camera, not a decision.
Any measured delta is therefore coordination, not having drones.
"""
import networkx as nx

from .geo import haversine_m
from .sim import (
    DRONE_SPEED_MPS, INCIDENT_OPEN, INCIDENT_RESPONDING,
    UNIT_ENROUTE, UNIT_IDLE, UNIT_ON_SCENE,
)


def drone_eta_s(unit, incident):
    """Straight-line flight seconds from a drone to an incident."""
    return haversine_m(unit.lat, unit.lon, incident.lat, incident.lon) / DRONE_SPEED_MPS


def incident_has_drone(world, incident):
    """True when a drone is already tasked to this incident (enroute or
    surveying on scene)."""
    for u in world.units.values():
        if u.kind == "drone" and u.incident_id == incident.id \
                and u.status in (UNIT_ENROUTE, UNIT_ON_SCENE):
            return True
    return False


def dispatch_nearest_drone(world, incident):
    """Send the nearest available drone to an incident. Tries drones in
    ETA order; World.dispatch refuses on battery, so the first success
    wins. Returns the drone or None."""
    if incident.surveyed or incident_has_drone(world, incident):
        return None
    drones = sorted(world.available_units("drone"),
                    key=lambda u: (drone_eta_s(u, incident), u.id))
    for drone in drones:
        if world.dispatch(drone, incident):
            return drone
    return None


def dispatch_flock(world, incident):
    """Send BOTH drones as one tasked group to an incident (flock mode).
    Returns the list of drones, or None when no flock can form: flock
    mode off, incident already surveyed or already tasked, or fewer than
    two drones free. Callers fall back to dispatch_nearest_drone, so an
    incident never goes unsurveilled for want of a second drone -- and
    the greedy baseline gets the same flock dispatch as the coordinated
    team (parity: it flies the flock, it just never acts on surveys)."""
    if not getattr(world, "flock_mode", False):
        return None
    if incident.surveyed or incident_has_drone(world, incident):
        return None
    return world.dispatch_flock(incident)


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
        # Drones first (parity): every open or responding-but-unsurveyed
        # incident gets eyes, same as the coordinated team. The baseline
        # never acts on the survey.
        survey_targets = [i for i in world.incidents.values()
                          if i.status in (INCIDENT_OPEN, INCIDENT_RESPONDING)
                          and not i.surveyed]
        survey_targets.sort(key=lambda i: (i.severity, i.created_s))
        for inc in survey_targets:
            # Flock first (both drones, one group); single drone when no
            # flock can form. The baseline never acts on the survey.
            if dispatch_flock(world, inc) is None:
                dispatch_nearest_drone(world, inc)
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
