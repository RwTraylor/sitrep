"""Role agents + orchestrator (Dec 2).

The four EOC agents behind one Policy interface (AgentTeam), so the eval
harness runs them over the same scenarios/seeds as the greedy baseline.
All four are deterministic, rule-based agents: no LLM calls in the eval
loop (the eval must be reproducible and fast). The live demo may narrate
their decisions through an LLM; the decisions themselves are these rules.

Agent responsibilities (Army EOC doctrine mapping, plan v2):
- Coordinator (Plans & Mission Integration): triage order + global
  min-cost assignment of ground units across all open incidents.
- Scout (Situational Awareness & Reporting): drone dispatch + survey
  downgrades -- the drone's eyes change what the EOC holds on scene.
- Medic (Interagency / casualty care): completes half-served responses
  (re-triage when a casualty event grows an incident's needs).
- Logistics (Resource & Logistics Support): fleet picture -- drone
  battery/turnaround, idle/returning counts, what is available to task.

Two coordination levers the baseline does not have, both honest and
measured by the harness:
1. Global min-cost matching within a severity tier (the baseline assigns
   per-incident greedy in severity order; the coordinator matches the
   whole tier at once, so two incidents never fight over one unit).
2. Redirecting returning units: a unit driving back to base can be sent
   straight to its next incident instead of waiting to reach base first.
   (Only units that finished their on-scene work are redirectable.)
3. Survey downgrade (scout): at a crash incident, once a drone completes
   its survey hover, the EOC confirms the scene and releases the second
   unit (the medic) back to the pool. Severity-1 incidents (medical,
   fire) are never downgraded; hazmat needs one unit. This is a stated
   planning assumption, documented in the README.

Drones are a shared capability: the baseline dispatches them too
(policies.py). The baseline never acts on a survey, so any measured
delta is coordination, not having drones.
"""
from .policies import Policy, dispatch_flock, dispatch_nearest_drone
from .sim import (
    INCIDENT_OPEN, INCIDENT_RESPONDING, UNIT_ENROUTE, UNIT_ON_SCENE,
)

GROUND_KINDS = ("engine", "medic")

# Scout downgrade rule: only crash scenes are downgraded after survey.
DOWNGRADE_CATEGORIES = {"crash"}


def unmet_kinds(world, incident):
    """Kinds in units_needed with no unit currently enroute or on scene
    for this incident."""
    have = []
    for uid in incident.assigned_units:
        u = world.units.get(uid)
        if u is not None and u.status in (UNIT_ENROUTE, UNIT_ON_SCENE):
            have.append(u.kind)
    need = list(incident.units_needed)
    for kind in have:
        if kind in need:
            need.remove(kind)
    return need


def assign_ground(world, incidents):
    """Global min-cost matching for ground units over the given incidents.
    Severity tiers are assigned in order (1, then 2, then 3); inside a
    tier, (incident, kind, unit) triples are matched cheapest-first, so
    two incidents never fight over one unit. Units considered: idle plus
    returning (redirectable). Returns the list of dispatched unit ids."""
    dispatched = []
    # Candidate units, grouped by kind.
    by_kind = {}
    for kind in GROUND_KINDS:
        by_kind[kind] = [u for u in world.redirectable_units(kind)]
    # Travel times per unit, computed once per decide() call.
    times = {}
    for kind, units in by_kind.items():
        for u in units:
            try:
                _, lengths = world.router.distances_from(u.lat, u.lon)
            except Exception:
                continue
            times[u.id] = lengths
    open_incs = [i for i in incidents
                 if i.status in (INCIDENT_OPEN, INCIDENT_RESPONDING)]
    # Free units persist across tiers: a unit dispatched in tier 1 must
    # never be offered again in tier 2 of the same decide() call.
    free = {u.id for units in by_kind.values() for u in units}
    for tier in (1, 2, 3):
        tier_incs = [i for i in open_incs if i.severity == tier]
        if not tier_incs:
            continue
        triples = []
        for inc in tier_incs:
            for kind in unmet_kinds(world, inc):
                for u in by_kind.get(kind, []):
                    lengths = times.get(u.id)
                    if lengths is None:
                        continue
                    t = world.router.travel_seconds_cached(
                        lengths, None, inc.lat, inc.lon)
                    if t is not None:
                        triples.append((t, inc.id, kind, u.id))
        triples.sort()
        # Slots per (incident, kind): an incident can need two units of
        # the same kind (fire needs two engines) -- count them, don't
        # treat (incident, kind) as a single slot.
        slots = {}
        for inc in tier_incs:
            for kind in unmet_kinds(world, inc):
                slots[(inc.id, kind)] = slots.get((inc.id, kind), 0) + 1
        filled = {}
        for _, inc_id, kind, unit_id in triples:
            if filled.get((inc_id, kind), 0) >= slots.get((inc_id, kind), 0) \
                    or unit_id not in free:
                continue
            inc = world.incidents[inc_id]
            unit = world.units[unit_id]
            # Belt and braces: only idle or returning units are dispatchable.
            if unit.status not in ("idle", "returning"):
                free.discard(unit_id)
                continue
            if world.dispatch(unit, inc):
                dispatched.append(unit_id)
                free.discard(unit_id)
                filled[(inc_id, kind)] = filled.get((inc_id, kind), 0) + 1
    return dispatched


class CoordinatorAgent:
    """Triage order + global assignment (ground units)."""

    def assign_open(self, world):
        open_incs = [i for i in world.incidents.values()
                     if i.status == INCIDENT_OPEN]
        return assign_ground(world, open_incs)


class ScoutAgent:
    """Drone recon: dispatch drones to unsurveyed incidents, then act on
    completed surveys by downgrading crash scenes."""

    def dispatch_drones(self, world):
        targets = [i for i in world.incidents.values()
                   if i.status in (INCIDENT_OPEN, INCIDENT_RESPONDING)
                   and not i.surveyed]
        targets.sort(key=lambda i: (i.severity, i.created_s))
        sent = []
        for inc in targets:
            # Flock first (both drones, one group); single drone when no
            # flock can form (one unit busy, in turnaround, or low
            # battery) so the incident still gets eyes.
            flock = dispatch_flock(world, inc)
            if flock is not None:
                sent.extend(d.id for d in flock)
                continue
            drone = dispatch_nearest_drone(world, inc)
            if drone is not None:
                sent.append(drone.id)
        return sent

    def apply_downgrades(self, world):
        """Surveyed crash incident with 2+ assigned ground units: release
        the second-listed kind (the medic for crash) back to the pool.
        Updates units_needed so nothing re-dispatches a replacement."""
        released = []
        for inc in list(world.incidents.values()):
            if inc.category not in DOWNGRADE_CATEGORIES or not inc.surveyed:
                continue
            if len(inc.units_needed) <= 1:
                continue  # already downgraded (or never had two)
            support_kind = inc.units_needed[1]
            candidates = []
            for uid in inc.assigned_units:
                u = world.units.get(uid)
                if u is not None and u.kind == support_kind \
                        and u.status in (UNIT_ENROUTE, UNIT_ON_SCENE):
                    candidates.append(u)
            if not candidates:
                continue
            # Prefer to release a unit still enroute (turns around before
            # arriving); otherwise the most recently assigned on-scene unit.
            candidates.sort(key=lambda u: (
                0 if u.status == UNIT_ENROUTE else 1,
                -(u.assigned_at or 0)))
            victim = candidates[0]
            if world.recall(victim):
                inc.units_needed.remove(support_kind)
                released.append((inc.id, victim.id))
                world.log.append((world.tick, "survey_downgrade", inc.id,
                                  victim.id, support_kind))
        return released


class MedicAgent:
    """Completes half-served responses: when an incident is RESPONDING
    with unmet kinds and at least one assigned unit still enroute (the
    response is still arriving, not finished), top it up. Once every
    assigned unit is on scene, the EOC lets the crew work."""

    def retriage(self, world):
        targets = []
        for inc in world.incidents.values():
            if inc.status != INCIDENT_RESPONDING:
                continue
            if not unmet_kinds(world, inc):
                continue
            assigned = [world.units[u] for u in inc.assigned_units
                        if u in world.units]
            if any(u.status == UNIT_ENROUTE for u in assigned):
                targets.append(inc)
        if not targets:
            return []
        return assign_ground(world, targets)


class LogisticsAgent:
    """Fleet picture for the board: what is available to task, drone
    battery/turnaround, what is committed. Read-only."""

    def fleet_status(self, world):
        now_s = world.tick * 5
        status = {"ground": {}, "drones": {}, "incidents": {}}
        for kind in GROUND_KINDS:
            units = [u for u in world.units.values() if u.kind == kind]
            status["ground"][kind] = {
                s: sum(1 for u in units if u.status == s)
                for s in ("idle", "enroute", "on_scene", "returning")}
        drones = [u for u in world.units.values() if u.kind == "drone"]
        for d in drones:
            status["drones"][d.id] = {
                "status": d.status,
                "battery_s": round(d.battery_s, 1) if d.battery_s is not None else None,
                "turnaround_s": (max(0, d.turnaround_until - now_s)
                                 if d.turnaround_until is not None and now_s < d.turnaround_until
                                 else 0),
                "incident_id": d.incident_id,
            }
        for state in ("open", "responding", "cleared", "uncovered"):
            status["incidents"][state] = sum(
                1 for i in world.incidents.values() if i.status == state)
        status["incidents"]["surveyed"] = sum(
            1 for i in world.incidents.values() if i.surveyed)
        return status


class AgentTeam(Policy):
    """The coordinated EOC: four role agents behind one Policy.

    decide() order matters: drones launch first (surveys take time),
    then downgrades free units, then ground assignment uses the freed
    units (including redirecting returning units), then medic re-triage
    completes half-served responses."""

    name = "agents-coordinated"

    def __init__(self):
        self.coordinator = CoordinatorAgent()
        self.scout = ScoutAgent()
        self.medic = MedicAgent()
        self.logistics = LogisticsAgent()

    def decide(self, world):
        self.scout.dispatch_drones(world)
        self.scout.apply_downgrades(world)
        self.coordinator.assign_open(world)
        self.medic.retriage(world)
