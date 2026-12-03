"""SITREP sim engine: world state, units, incidents, tick loop, event bus.

One tick = TICK_S sim-seconds (5). A run is a sequence of ticks; every
decision and movement is recorded in the run log so a run is replayable and
auditable. Deterministic given a seed: same seed -> same run (tested).

Units move along their routed polyline at road speed; travel time comes from
the router, so response time is computed from real road geometry.
"""
import math
import random

from .geo import haversine_m

TICK_S = 5  # sim-seconds per tick

# Drone recon (Dec 2). Assumptions, stated openly in the README:
# small quadcopter-class UAS. Cruise 15 m/s (~34 mph), 25-min battery,
# 60-s survey hover per incident, 5-min battery-swap turnaround at base.
# Drones fly straight lines (aerial), never on roads. A drone's arrival is
# NOT a response: response time is first GROUND unit arrival. What a drone
# contributes is eyes on scene early, which the coordinator acts on.
DRONE_SPEED_MPS = 15.0
DRONE_BATTERY_S = 1500.0       # 25 min of flight per charge
DRONE_SURVEY_HOVER_S = 60      # seconds on station to complete a survey
DRONE_TURNAROUND_S = 300       # battery swap + checks after landing
DRONE_RTB_MARGIN_S = 120       # safety margin kept above the return leg
DRONE_DISPATCH_MARGIN_S = 180  # extra margin required at dispatch

# EOC activation phases (Army EOC doctrine, see plan v2).
PHASE_MONITORING = "monitoring"
PHASE_RESPONSE = "response"
PHASE_RECOVERY = "recovery"
PHASE_DEACTIVATION = "deactivation"

UNIT_IDLE = "idle"
UNIT_ENROUTE = "enroute"
UNIT_ON_SCENE = "on_scene"
UNIT_RETURNING = "returning"

INCIDENT_OPEN = "open"
INCIDENT_RESPONDING = "responding"
INCIDENT_CLEARED = "cleared"
INCIDENT_UNCOVERED = "uncovered"  # run ended with no unit ever on scene


class Unit:
    def __init__(self, unit_id, kind, home_lat, home_lon, home_name):
        self.id = unit_id
        self.kind = kind  # "engine" | "medic" | "drone"
        self.home = (home_lat, home_lon)
        self.home_name = home_name
        self.lat, self.lon = home_lat, home_lon
        self.status = UNIT_IDLE
        self.incident_id = None
        self.route = None          # router result dict
        self.route_pos_m = 0.0     # metres travelled along route
        self.on_scene_until = None
        self.assigned_at = None
        # Drones only.
        self.battery_s = DRONE_BATTERY_S if kind == "drone" else None
        self.turnaround_until = None  # sim seconds; None when not swapping

    def to_dict(self):
        d = {"id": self.id, "kind": self.kind, "lat": self.lat, "lon": self.lon,
             "status": self.status, "incident_id": self.incident_id,
             "home": self.home_name}
        if self.kind == "drone":
            d["battery_s"] = round(self.battery_s, 1) if self.battery_s is not None else None
        return d


class Incident:
    def __init__(self, incident_id, category, lat, lon, created_tick,
                 sapd_problem, hour, units_needed, on_scene_s, severity):
        self.id = incident_id
        self.category = category
        self.lat, self.lon = lat, lon
        self.created_tick = created_tick
        self.created_s = created_tick * TICK_S
        self.sapd_problem = sapd_problem
        self.hour = hour
        self.units_needed = list(units_needed)
        self.on_scene_s = on_scene_s
        self.severity = severity
        self.status = INCIDENT_OPEN
        self.assigned_units = []   # unit ids
        self.first_arrival_s = None
        self.cleared_s = None
        self.response_s = None     # first GROUND arrival - created
        self.surveyed = False      # a drone completed its survey hover
        self.survey_s = None       # created -> survey complete
        self.surveyed_by = None    # drone id

    def to_dict(self):
        return {"id": self.id, "category": self.category, "lat": self.lat,
                "lon": self.lon, "created_s": self.created_s,
                "sapd_problem": self.sapd_problem, "hour": self.hour,
                "status": self.status, "response_s": self.response_s,
                "surveyed": self.surveyed, "survey_s": self.survey_s,
                "units": self.assigned_units}


class Event:
    """Something injected into a running sim: a new incident, a road closure,
    a weather change. Delivered through the event bus, in tick order."""

    def __init__(self, tick, kind, payload):
        self.tick = tick
        self.kind = kind  # "incident" | "road_closure" | "weather" | "casualties"
        self.payload = payload


class World:
    def __init__(self, router, units, seed=0, speed_factor=1.0):
        self.router = router
        self.units = {u.id: u for u in units}
        self.incidents = {}
        self.tick = 0
        self.rng = random.Random(seed)
        self.seed = seed
        self.speed_factor = speed_factor  # weather: <1 slows all travel
        self.phase = PHASE_MONITORING
        self.log = []          # (tick, event, detail) audit trail
        self._next_incident = 0
        self._pending_events = []  # Event objects, sorted by tick
        # Bumped whenever dispatch-relevant state changes (incident created,
        # unit freed). The harness only re-runs policy.decide() on a bump,
        # so a tick loop of hundreds of ticks costs no routing work.
        self.version = 0
        # Drone counters (reported in metrics, never invented).
        self.drone_dispatches = 0
        self.drone_rtb = 0
        self.surveys_completed = 0

    # -- event bus ------------------------------------------------------
    def inject(self, event):
        """Queue an event for delivery at its tick (or now if tick <= now)."""
        self._pending_events.append(event)
        self._pending_events.sort(key=lambda e: e.tick)
        self.log.append((self.tick, "event_queued", event.kind))

    def _deliver_due_events(self):
        due = [e for e in self._pending_events if e.tick <= self.tick]
        self._pending_events = [e for e in self._pending_events if e.tick > self.tick]
        for e in due:
            self._apply_event(e)

    def _apply_event(self, event):
        self.log.append((self.tick, "event", event.kind))
        if event.kind == "incident":
            self.add_incident(**event.payload)
        elif event.kind == "road_closure":
            for (u, v) in event.payload["edges"]:
                self.router.close_edge(u, v)
            self.log.append((self.tick, "roads_closed", len(event.payload["edges"])))
            # Routing changed: ETAs are stale, so the policy must re-decide
            # on the next tick (new dispatches route around the closure).
            self.version += 1
        elif event.kind == "weather":
            self.speed_factor = float(event.payload["speed_factor"])
            self.log.append((self.tick, "weather", self.speed_factor))
            # Travel times changed: the policy must re-decide on the next tick.
            self.version += 1
        elif event.kind == "casualties":
            inc = self.incidents.get(event.payload["incident_id"])
            if inc is not None:
                inc.units_needed = list(event.payload["units_needed"])
                inc.on_scene_s = int(event.payload.get("on_scene_s", inc.on_scene_s))
                self.log.append((self.tick, "casualties_updated", inc.id))
                # Needs grew: the medic must re-triage on the next tick.
                self.version += 1

    # -- incidents / dispatch ------------------------------------------
    def add_incident(self, category, lat, lon, sapd_problem, hour,
                     units_needed, on_scene_s, severity, tick=None):
        if tick is None:
            tick = self.tick
        inc_id = f"INC-{self._next_incident:04d}"
        self._next_incident += 1
        inc = Incident(inc_id, category, lat, lon, tick, sapd_problem, hour,
                       units_needed, on_scene_s, severity)
        self.incidents[inc_id] = inc
        if self.phase == PHASE_MONITORING:
            self.phase = PHASE_RESPONSE
        self.version += 1
        self.log.append((tick, "incident_created", inc_id, category))
        return inc

    def available_units(self, kind=None):
        now_s = self.tick * TICK_S
        out = []
        for u in self.units.values():
            if u.status != UNIT_IDLE:
                continue
            if u.kind == "drone" and u.turnaround_until is not None \
                    and now_s < u.turnaround_until:
                continue  # battery swap in progress
            if kind is None or u.kind == kind:
                out.append(u)
        return out

    def redirectable_units(self, kind=None):
        """Idle units plus units driving back to base: the EOC may redirect
        a returning unit straight to its next incident instead of waiting
        for it to reach base first. On-scene and enroute units are not
        redirectable."""
        now_s = self.tick * TICK_S
        out = []
        for u in self.units.values():
            if u.status == UNIT_IDLE:
                if u.kind == "drone" and u.turnaround_until is not None \
                        and now_s < u.turnaround_until:
                    continue
            elif u.status != UNIT_RETURNING or u.kind == "drone":
                continue
            if kind is None or u.kind == kind:
                out.append(u)
        return out

    def dispatch(self, unit, incident):
        """Assign a unit to an incident and route it.
        Ground units route on real roads; drones fly straight lines.
        Returns False (and leaves the unit idle) when no route exists, or
        for a drone when the battery cannot cover outbound + survey +
        return + margin -- the failure is logged, never faked."""
        if unit.kind == "drone":
            return self._dispatch_drone(unit, incident)
        try:
            route = self.router.route(unit.lat, unit.lon, incident.lat, incident.lon)
        except Exception as exc:  # NetworkXNoPath and friends
            self.log.append((self.tick, "no_route", unit.id, incident.id, str(exc)))
            return False
        unit.route = route
        unit.route_pos_m = 0.0
        unit.status = UNIT_ENROUTE
        unit.incident_id = incident.id
        unit.assigned_at = self.tick * TICK_S
        incident.assigned_units.append(unit.id)
        if incident.status == INCIDENT_OPEN:
            incident.status = INCIDENT_RESPONDING
        self.log.append((self.tick, "dispatch", unit.id, incident.id,
                         round(route["seconds"], 1)))
        return True

    def _aerial_route(self, from_lat, from_lon, to_lat, to_lon):
        """Straight-line flight leg: no roads, no router, no closures."""
        dist = haversine_m(from_lat, from_lon, to_lat, to_lon)
        return {"nodes": [], "polyline": [(from_lat, from_lon), (to_lat, to_lon)],
                "metres": dist, "seconds": dist / DRONE_SPEED_MPS}

    def _dispatch_drone(self, unit, incident):
        now_s = self.tick * TICK_S
        if unit.turnaround_until is not None and now_s < unit.turnaround_until:
            self.log.append((self.tick, "drone_dispatch_refused_turnaround",
                             unit.id, incident.id))
            return False
        out = self._aerial_route(unit.lat, unit.lon, incident.lat, incident.lon)
        back = self._aerial_route(incident.lat, incident.lon,
                                  unit.home[0], unit.home[1])
        need = (out["seconds"] + DRONE_SURVEY_HOVER_S + back["seconds"]
                + DRONE_DISPATCH_MARGIN_S)
        if unit.battery_s is None or unit.battery_s < need:
            self.log.append((self.tick, "drone_dispatch_refused_battery",
                             unit.id, incident.id,
                             round(unit.battery_s or 0, 1), round(need, 1)))
            return False
        unit.route = out
        unit.route_pos_m = 0.0
        unit.status = UNIT_ENROUTE
        unit.incident_id = incident.id
        unit.assigned_at = now_s
        incident.assigned_units.append(unit.id)
        # Deliberately NOT flipping OPEN -> RESPONDING: a drone on the
        # way is not a response (response is first GROUND arrival), and
        # the incident must stay OPEN so the coordinator's open-incident
        # scan still serves it with ground units.
        self.drone_dispatches += 1
        self.log.append((self.tick, "dispatch", unit.id, incident.id,
                         round(out["seconds"], 1)))
        return True

    def recall(self, unit):
        """Pull a unit off its incident and send it home. The incident
        keeps its other assigned units; the recalled unit is removed from
        assigned_units. If the incident loses its last assigned unit it
        goes back to open so the coordinator can re-serve it. Returns False
        when the unit is not committed to an incident."""
        if unit.status not in (UNIT_ENROUTE, UNIT_ON_SCENE) \
                or unit.incident_id is None:
            return False
        inc = self.incidents.get(unit.incident_id)
        if inc is not None and unit.id in inc.assigned_units:
            inc.assigned_units.remove(unit.id)
        # Reopen if no ground unit remains assigned (a drone alone is
        # not a response).
        ground_left = inc is not None and any(
            self.units[uid].kind != "drone"
            for uid in inc.assigned_units)
        if inc is not None and not ground_left \
                and inc.status == INCIDENT_RESPONDING:
            inc.status = INCIDENT_OPEN
        if unit.kind == "drone":
            unit.route = self._aerial_route(unit.lat, unit.lon,
                                            unit.home[0], unit.home[1])
        else:
            try:
                unit.route = self.router.route(unit.lat, unit.lon,
                                               unit.home[0], unit.home[1])
            except Exception:
                unit.lat, unit.lon = unit.home
                unit.status = UNIT_IDLE
                unit.route = None
                unit.incident_id = None
                self.version += 1
                return True
        unit.route_pos_m = 0.0
        unit.status = UNIT_RETURNING
        unit.incident_id = None
        unit.on_scene_until = None
        self.version += 1
        self.log.append((self.tick, "recall", unit.id,
                         inc.id if inc is not None else None))
        return True

    # -- tick ------------------------------------------------------------
    def step(self):
        # Advance the clock first, then deliver events due at the new tick:
        # an event scheduled at tick T exists in the world during tick T.
        self.tick += 1
        self._deliver_due_events()
        now_s = self.tick * TICK_S
        for unit in self.units.values():
            if unit.status == UNIT_ENROUTE and unit.route is not None:
                self._move_unit(unit, now_s)
            elif unit.status == UNIT_ON_SCENE:
                if unit.on_scene_until is not None and now_s >= unit.on_scene_until:
                    self._release_unit(unit, now_s)
            elif unit.status == UNIT_RETURNING and unit.route is not None:
                self._move_unit(unit, now_s, returning=True)
        self._drain_drone_batteries(now_s)
        if self.phase == PHASE_RESPONSE and not self._active_incidents():
            self.phase = PHASE_RECOVERY

    def _drain_drone_batteries(self, now_s):
        """Drones burn battery whenever airborne. A drone whose remaining
        battery no longer covers its return leg plus margin is ordered home
        at once -- it never strands itself. A survey in progress is
        abandoned without credit when the RTB fires."""
        for unit in self.units.values():
            if unit.kind != "drone" or unit.battery_s is None:
                continue
            if unit.status in (UNIT_ENROUTE, UNIT_ON_SCENE, UNIT_RETURNING):
                unit.battery_s = max(0.0, unit.battery_s - TICK_S)
            if unit.status in (UNIT_ENROUTE, UNIT_ON_SCENE):
                back = self._aerial_route(unit.lat, unit.lon,
                                          unit.home[0], unit.home[1])
                if unit.battery_s <= back["seconds"] + DRONE_RTB_MARGIN_S:
                    self.drone_rtb += 1
                    self.log.append((self.tick, "drone_rtb_low_battery",
                                     unit.id, unit.incident_id,
                                     round(unit.battery_s, 1)))
                    self.recall(unit)
            if unit.status == UNIT_IDLE and unit.turnaround_until is not None \
                    and now_s >= unit.turnaround_until:
                unit.battery_s = DRONE_BATTERY_S
                unit.turnaround_until = None
                self.log.append((self.tick, "drone_ready", unit.id))

    def _active_incidents(self):
        return [i for i in self.incidents.values()
                if i.status in (INCIDENT_OPEN, INCIDENT_RESPONDING)]

    def _move_unit(self, unit, now_s, returning=False):
        # Distance covered this tick along the route polyline.
        route = unit.route
        total = route["metres"]
        if total <= 0:
            self._arrive(unit, now_s, returning)
            return
        speed_mps = total / max(route["seconds"], 1e-6) * self.speed_factor
        unit.route_pos_m += speed_mps * TICK_S
        if unit.route_pos_m >= total:
            self._arrive(unit, now_s, returning)
            return
        unit.lat, unit.lon = self._position_along(route, unit.route_pos_m)

    def _position_along(self, route, metres):
        """Interpolate lat/lon along the route polyline at `metres`."""
        pts = route["polyline"]
        walked = 0.0
        for (la1, lo1), (la2, lo2) in zip(pts, pts[1:]):
            seg = haversine_m(la1, lo1, la2, lo2)
            if walked + seg >= metres:
                frac = 0.0 if seg == 0 else (metres - walked) / seg
                return (la1 + (la2 - la1) * frac, lo1 + (lo2 - lo1) * frac)
            walked += seg
        return pts[-1]

    def _arrive(self, unit, now_s, returning):
        if returning:
            unit.lat, unit.lon = unit.home
            unit.status = UNIT_IDLE
            unit.route = None
            unit.incident_id = None
            if unit.kind == "drone":
                unit.turnaround_until = now_s + DRONE_TURNAROUND_S
                self.log.append((self.tick, "drone_landed_turnaround", unit.id))
            self.version += 1
            self.log.append((self.tick, "returned_home", unit.id))
            return
        inc = self.incidents.get(unit.incident_id)
        unit.lat, unit.lon = (inc.lat, inc.lon) if inc else unit.route["polyline"][-1]
        unit.status = UNIT_ON_SCENE
        unit.route = None
        if unit.kind == "drone":
            # Eyes on scene, not a response: a drone never sets
            # first_arrival_s / response_s. It hovers to survey.
            unit.on_scene_until = now_s + DRONE_SURVEY_HOVER_S
            self.log.append((self.tick, "drone_on_scene", unit.id,
                             unit.incident_id))
            return
        unit.on_scene_until = now_s + (inc.on_scene_s if inc else 0)
        if inc is not None and inc.first_arrival_s is None:
            inc.first_arrival_s = now_s
            inc.response_s = now_s - inc.created_s
            self.log.append((self.tick, "first_arrival", inc.id,
                             round(inc.response_s, 1)))
        self.log.append((self.tick, "arrived", unit.id,
                         unit.incident_id))

    def _release_unit(self, unit, now_s):
        if unit.kind == "drone":
            # Hover done: the survey is complete, the incident is marked
            # surveyed, and the drone heads home. The scout acts on the
            # survey on its next decide() -- the sim only records it.
            inc = self.incidents.get(unit.incident_id)
            if inc is not None and not inc.surveyed:
                inc.surveyed = True
                inc.survey_s = now_s - inc.created_s
                inc.surveyed_by = unit.id
                self.surveys_completed += 1
                self.version += 1
                self.log.append((self.tick, "survey_complete", inc.id,
                                 unit.id, round(inc.survey_s, 1)))
            if inc is not None and unit.id in inc.assigned_units:
                inc.assigned_units.remove(unit.id)
            unit.route = self._aerial_route(unit.lat, unit.lon,
                                            unit.home[0], unit.home[1])
            unit.route_pos_m = 0.0
            unit.status = UNIT_RETURNING
            unit.incident_id = None
            unit.on_scene_until = None
            return
        inc = self.incidents.get(unit.incident_id)
        if inc is not None:
            still_there = [u for u in self.units.values()
                           if u.incident_id == inc.id and u.status == UNIT_ON_SCENE
                           and u.id != unit.id]
            if not still_there:
                inc.status = INCIDENT_CLEARED
                inc.cleared_s = now_s
                self.log.append((self.tick, "incident_cleared", inc.id))
        try:
            route = self.router.route(unit.lat, unit.lon, unit.home[0], unit.home[1])
        except Exception:
            unit.lat, unit.lon = unit.home
            unit.status = UNIT_IDLE
            unit.route = None
            unit.incident_id = None
            self.version += 1
            return
        unit.route = route
        unit.route_pos_m = 0.0
        unit.status = UNIT_RETURNING
        unit.on_scene_until = None

    # -- metrics ---------------------------------------------------------
    def metrics(self):
        responded = [i for i in self.incidents.values() if i.response_s is not None]
        times = sorted(i.response_s for i in responded)
        uncovered = [i for i in self.incidents.values()
                     if i.response_s is None and i.status != INCIDENT_CLEARED]
        surveyed = [i for i in self.incidents.values() if i.surveyed]
        survey_times = sorted(i.survey_s for i in surveyed
                              if i.survey_s is not None)
        n = len(self.incidents)
        return {
            "incidents": n,
            "responded": len(responded),
            "uncovered": len(uncovered),
            "mean_response_s": _mean(times),
            "median_response_s": _median(times),
            "p95_response_s": _percentile(times, 0.95),
            "max_response_s": times[-1] if times else None,
            "coverage_300s": _coverage(times, 300, n),
            "coverage_480s": _coverage(times, 480, n),
            "surveyed": len(surveyed),
            "mean_survey_s": _mean(survey_times),
            "drone_dispatches": self.drone_dispatches,
            "drone_rtb_low_battery": self.drone_rtb,
            "surveys_completed": self.surveys_completed,
            "ticks": self.tick,
            "sim_seconds": self.tick * TICK_S,
            "phase": self.phase,
        }


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _median(xs):
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def _percentile(xs, q):
    if not xs:
        return None
    idx = math.ceil(q * len(xs)) - 1
    return xs[max(0, min(idx, len(xs) - 1))]


def _coverage(times, target_s, n):
    if n == 0:
        return None
    return sum(1 for t in times if t <= target_s) / n
