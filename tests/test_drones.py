"""Tests: drone recon units -- flight, battery, survey, return-to-base.

Rules under test (see README + sim.py constants):
- Drones fly straight lines at 15 m/s; battery 1500 s (25 min); survey
  hover 60 s; 300 s battery-swap turnaround after landing.
- A drone's arrival is NOT a response: response_s is first GROUND arrival.
- Dispatch is refused (logged, unit stays idle) when the battery cannot
  cover outbound + hover + return + margin.
- Low battery mid-flight forces return-to-base (RTB) before stranding.
"""
from conftest import add_inc, step_until

from src.sim import (
    DRONE_BATTERY_S, DRONE_SPEED_MPS, DRONE_SURVEY_HOVER_S,
    UNIT_ENROUTE, UNIT_IDLE, UNIT_ON_SCENE, UNIT_RETURNING,
)


def _drone(world, drone_id="DRONE-01"):
    return world.units[drone_id]


def test_drone_dispatch_flies_straight_line(world):
    inc = add_inc(world, lat=29.43, lon=-98.48)
    drone = _drone(world)
    assert world.dispatch(drone, inc) is True
    assert drone.status == UNIT_ENROUTE
    # Straight line: route seconds == haversine distance / 15 m/s.
    from src.geo import haversine_m
    expected = haversine_m(drone.home[0], drone.home[1], inc.lat, inc.lon) / DRONE_SPEED_MPS
    assert abs(drone.route["seconds"] - expected) < 1e-6
    assert drone.route["polyline"] == [drone.home, (inc.lat, inc.lon)]


def test_drone_arrival_is_not_a_response(world):
    inc = add_inc(world)
    drone = _drone(world)
    world.dispatch(drone, inc)
    assert step_until(world, lambda: drone.status == UNIT_ON_SCENE)
    # Drone on scene, but no ground unit has arrived: no response
    # recorded, and the incident is still open (a drone is not a
    # response -- ground units must still be assigned).
    assert inc.response_s is None
    assert inc.first_arrival_s is None
    assert inc.status == "open"


def test_drone_survey_completes_after_hover_and_returns_home(world):
    inc = add_inc(world)
    drone = _drone(world)
    world.dispatch(drone, inc)
    assert step_until(world, lambda: inc.surveyed, max_ticks=3000)
    assert inc.survey_s is not None
    assert inc.surveyed_by == "DRONE-01"
    assert inc.survey_s > 0
    # Survey complete -> drone heads home straight, then turnaround.
    assert step_until(world, lambda: drone.status == UNIT_IDLE)
    assert drone.turnaround_until is not None
    assert (drone.lat, drone.lon) == drone.home


def test_drone_battery_refills_after_turnaround(world):
    inc = add_inc(world)
    drone = _drone(world)
    world.dispatch(drone, inc)
    assert step_until(world, lambda: inc.surveyed)
    assert step_until(world, lambda: drone.status == UNIT_IDLE)
    assert drone.battery_s < DRONE_BATTERY_S  # flight burned battery
    assert step_until(world, lambda: drone.turnaround_until is None,
                      max_ticks=3000)
    assert drone.battery_s == DRONE_BATTERY_S


def test_drone_dispatch_refused_on_low_battery(world):
    inc = add_inc(world)
    drone = _drone(world)
    drone.battery_s = 10.0  # far below outbound + hover + return + margin
    assert world.dispatch(drone, inc) is False
    assert drone.status == UNIT_IDLE
    assert any(e[1] == "drone_dispatch_refused_battery" for e in world.log)


def test_drone_dispatch_refused_during_turnaround(world):
    inc = add_inc(world)
    drone = _drone(world)
    world.dispatch(drone, inc)
    assert step_until(world, lambda: inc.surveyed)
    assert step_until(world, lambda: drone.status == UNIT_IDLE)
    assert drone.turnaround_until is not None
    inc2 = add_inc(world, lat=29.44, lon=-98.47)
    assert world.dispatch(drone, inc2) is False
    assert any(e[1] == "drone_dispatch_refused_turnaround" for e in world.log)


def test_drone_rtb_on_low_battery_mid_flight(world):
    inc = add_inc(world, lat=29.45, lon=-98.50)  # far corner
    drone = _drone(world)
    assert world.dispatch(drone, inc) is True
    # Burn the battery down mid-flight: the RTB rule must fire before the
    # drone strands itself.
    drone.battery_s = 130.0
    assert step_until(world, lambda: drone.status == UNIT_RETURNING)
    assert any(e[1] == "drone_rtb_low_battery" for e in world.log)
    assert drone.incident_id is None
    # And it still makes it home (return leg was covered by the margin).
    assert step_until(world, lambda: drone.status == UNIT_IDLE)
    assert (drone.lat, drone.lon) == drone.home


def test_drone_only_incident_stays_uncovered(world):
    # No ground units: a drone alone can survey but never "respond".
    inc = add_inc(world)
    drone = _drone(world)
    world.dispatch(drone, inc)
    assert step_until(world, lambda: inc.surveyed)
    for _ in range(600):
        world.step()
    m = world.metrics()
    assert m["responded"] == 0
    assert m["uncovered"] == 1
    assert m["surveyed"] == 1


def test_drone_dispatch_leaves_incident_open(world):
    # Regression: a drone on the way used to flip the incident to
    # RESPONDING, hiding it from the coordinator's open-incident scan.
    inc = add_inc(world)
    drone = _drone(world)
    assert world.dispatch(drone, inc) is True
    assert inc.status == "open"
    assert drone.id in inc.assigned_units


def test_recall_reopens_when_only_drone_remains(world):
    inc = add_inc(world)
    drone = _drone(world)
    world.dispatch(drone, inc)
    unit = world.available_units("medic")[0]
    world.dispatch(unit, inc)
    assert inc.status == "responding"
    assert world.recall(unit) is True
    assert inc.status == "open"  # drone alone is not a response


def test_recall_pulls_ground_unit_and_reopens_incident(world):
    inc = add_inc(world)
    unit = world.available_units("medic")[0]
    world.dispatch(unit, inc)
    assert inc.status == "responding"
    assert world.recall(unit) is True
    assert unit.status == UNIT_RETURNING
    assert unit.incident_id is None
    assert inc.status == "open"  # lost its only unit
    assert unit.id not in inc.assigned_units


def test_recall_refused_for_idle_unit(world):
    unit = world.available_units("medic")[0]
    assert world.recall(unit) is False


def test_redirectable_units_are_idle_plus_returning(world):
    inc = add_inc(world)
    unit = world.available_units("medic")[0]
    world.dispatch(unit, inc)
    assert step_until(world, lambda: unit.status == UNIT_ON_SCENE)
    ids = {u.id for u in world.redirectable_units("medic")}
    assert unit.id not in ids  # on scene: not redirectable
    for _ in range(3000):
        world.step()
        if unit.status == UNIT_RETURNING:
            break
    assert unit.id in {u.id for u in world.redirectable_units("medic")}
    # Returning is redirectable but NOT idle/available.
    assert unit.id not in {u.id for u in world.available_units("medic")}


def test_metrics_carry_drone_fields(world):
    inc = add_inc(world)
    drone = _drone(world)
    world.dispatch(drone, inc)
    assert step_until(world, lambda: inc.surveyed)
    m = world.metrics()
    assert m["drone_dispatches"] == 1
    assert m["surveys_completed"] == 1
    assert m["surveyed"] == 1
    assert m["mean_survey_s"] is not None
    assert m["drone_rtb_low_battery"] == 0


def test_available_units_excludes_turnaround_drones(world):
    inc = add_inc(world)
    drone = _drone(world)
    world.dispatch(drone, inc)
    assert step_until(world, lambda: inc.surveyed)
    assert step_until(world, lambda: drone.status == UNIT_IDLE)
    assert "DRONE-01" not in {u.id for u in world.available_units("drone")}
    assert "DRONE-02" in {u.id for u in world.available_units("drone")}
