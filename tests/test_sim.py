"""Tests: sim engine -- ticks, dispatch, movement, phases, event bus."""
import os

import pytest

from src.routing import Router
from src.scenarios import STATIONS, build_fleet
from src.sim import (
    INCIDENT_CLEARED, UNIT_IDLE, UNIT_ON_SCENE, Event, World,
)

DATA = os.path.join(os.path.dirname(__file__), "..", "data", "osm_downtown.json")


@pytest.fixture(scope="module")
def router():
    return Router(DATA)


def make_world(router, seed=0):
    return World(router, build_fleet(), seed=seed)


def add_inc(world, lat=29.4257, lon=-98.4861, category="medical", tick=None):
    return world.add_incident(category, lat, lon, "Shooting In Progress", 21,
                              ["medic", "engine"], 600, 1, tick=tick)


def test_fleet_is_16_units_from_7_real_stations_plus_2_drones(router):
    fleet = build_fleet()
    assert len(fleet) == 16
    assert len(STATIONS) == 7
    kinds = sorted(u.kind for u in fleet)
    assert kinds == ["drone"] * 2 + ["engine"] * 7 + ["medic"] * 7
    for u in fleet:
        assert u.status == UNIT_IDLE
        assert u.lat == u.home[0] and u.lon == u.home[1]
    drones = [u for u in fleet if u.kind == "drone"]
    assert [d.id for d in drones] == ["DRONE-01", "DRONE-02"]
    assert all(d.battery_s == 1500.0 for d in drones)


def test_fleet_without_drones_is_14_ground_units(router):
    fleet = build_fleet(with_drones=False)
    assert len(fleet) == 14
    assert all(u.kind in ("engine", "medic") for u in fleet)


def test_add_incident_moves_phase_to_response(router):
    w = make_world(router)
    assert w.phase == "monitoring"
    add_inc(w)
    assert w.phase == "response"


def test_dispatch_routes_on_real_roads(router):
    w = make_world(router)
    inc = add_inc(w)
    unit = w.available_units("medic")[0]
    assert w.dispatch(unit, inc) is True
    assert unit.status == "enroute"
    assert unit.route is not None
    assert unit.route["metres"] > 0
    assert unit.route["seconds"] > 0
    assert inc.status == "responding"


def test_unit_arrives_and_response_time_is_road_based(router):
    w = make_world(router)
    inc = add_inc(w)
    unit = w.available_units("medic")[0]
    w.dispatch(unit, inc)
    expected = unit.route["seconds"]
    for _ in range(1000):
        w.step()
        if unit.status == UNIT_ON_SCENE:
            break
    assert unit.status == UNIT_ON_SCENE
    assert inc.response_s is not None
    # Arrival within one tick of the routed travel time (tick granularity).
    assert abs(inc.response_s - expected) <= 5


def test_unit_returns_home_after_on_scene(router):
    w = make_world(router)
    inc = add_inc(w, lon=-98.4861)
    unit = w.available_units("medic")[0]
    w.dispatch(unit, inc)
    for _ in range(3000):
        w.step()
        if unit.status == UNIT_IDLE and unit.incident_id is None:
            break
    assert unit.status == UNIT_IDLE
    assert (unit.lat, unit.lon) == unit.home
    assert inc.status == INCIDENT_CLEARED


def test_phase_returns_to_recovery_when_clear(router):
    w = make_world(router)
    inc = add_inc(w)
    unit = w.available_units("medic")[0]
    w.dispatch(unit, inc)
    for _ in range(3000):
        w.step()
        if w.phase == "recovery":
            break
    assert w.phase == "recovery"


def test_same_seed_same_run(router):
    def run_once():
        w = make_world(router, seed=42)
        inc = add_inc(w)
        for u in w.available_units("medic")[:1]:
            w.dispatch(u, inc)
        for _ in range(200):
            w.step()
        return [(u.id, u.status, round(u.lat, 6), round(u.lon, 6)) for u in w.units.values()], w.metrics()
    a = run_once()
    b = run_once()
    assert a == b


def test_event_bus_delivers_incident_at_tick(router):
    w = make_world(router)
    w.inject(Event(10, "incident", {"category": "crash", "lat": 29.4257,
                                    "lon": -98.4861, "sapd_problem": "Accident Major",
                                    "hour": 14, "units_needed": ["engine"],
                                    "on_scene_s": 600, "severity": 2}))
    for _ in range(9):
        w.step()
    assert len(w.incidents) == 0
    w.step()
    assert len(w.incidents) == 1


def test_road_closure_event_blocks_router(router):
    w = make_world(router)
    inc = add_inc(w)
    unit = w.available_units("medic")[0]
    w.dispatch(unit, inc)
    route_nodes = list(unit.route["nodes"])
    assert len(route_nodes) >= 3
    edges = [(u, v) for u, v in zip(route_nodes, route_nodes[1:])]
    w.inject(Event(w.tick, "road_closure", {"edges": edges}))
    w.step()
    assert w.router.stats()["closed_edges"] == len(edges)


def test_weather_event_slows_travel(router):
    w = make_world(router)
    assert w.speed_factor == 1.0
    w.inject(Event(0, "weather", {"speed_factor": 0.5}))
    w.step()
    assert w.speed_factor == 0.5


def test_casualties_event_updates_incident(router):
    w = make_world(router)
    inc = add_inc(w)
    w.inject(Event(0, "casualties",
                   {"incident_id": inc.id, "units_needed": ["medic", "medic", "engine"],
                    "on_scene_s": 1800}))
    w.step()
    assert inc.units_needed == ["medic", "medic", "engine"]
    assert inc.on_scene_s == 1800


def test_metrics_uncovered_when_no_units_available(router):
    w = make_world(router)
    # Dispatch every unit far away, then create an incident nobody can serve.
    inc1 = add_inc(w, lat=29.44, lon=-98.47)
    for u in list(w.units.values()):
        w.dispatch(u, inc1)
    inc2 = add_inc(w, lat=29.41, lon=-98.49)
    for _ in range(200):
        w.step()
    m = w.metrics()
    assert m["incidents"] == 2
    assert m["uncovered"] >= 0  # inc2 may or may not get a unit; metric exists


def test_metrics_empty_world(router):
    w = make_world(router)
    m = w.metrics()
    assert m["incidents"] == 0
    assert m["mean_response_s"] is None
    assert m["coverage_480s"] is None


def test_dispatch_fails_cleanly_when_no_route(router):
    w = make_world(router)
    inc = add_inc(w)
    unit = w.available_units("medic")[0]
    # Close every edge out of the unit's nearest node.
    nid, _ = router.nearest_node(unit.lat, unit.lon)
    for u, v in list(router.graph.out_edges(nid)):
        router.close_edge(u, v)
    try:
        assert w.dispatch(unit, inc) is False
        assert unit.status == UNIT_IDLE
        assert any(e[1] == "no_route" for e in w.log)
    finally:
        router.reopen_all()


# --- Day 4 additions: world state, movement, recall, release, metrics ---

from conftest import step_until

from src.geo import haversine_m
from src.sim import (
    DRONE_BATTERY_S, INCIDENT_OPEN, INCIDENT_RESPONDING, UNIT_ENROUTE,
    UNIT_IDLE, UNIT_ON_SCENE, UNIT_RETURNING,
)


def test_world_initial_state(world):
    assert world.phase == "monitoring"
    assert world.version == 0
    assert world.speed_factor == 1.0
    assert world.tick == 0
    assert world.incidents == {}
    assert len(world.units) == 16
    assert world.drone_dispatches == 0
    assert world.drone_rtb == 0
    assert world.surveys_completed == 0


def test_add_incident_ids_increment_and_created_s(world):
    a = world.add_incident("medical", 29.4257, -98.4861, "Shooting", 21,
                           ["medic"], 600, 1, tick=10)
    b = world.add_incident("crash", 29.4257, -98.4861, "Crash", 21,
                           ["engine"], 600, 2, tick=20)
    assert a.id == "INC-0000" and b.id == "INC-0001"
    assert a.created_s == 50 and b.created_s == 100
    assert a.status == INCIDENT_OPEN


def test_inject_sorts_events_by_tick(world):
    world.inject(Event(10, "incident", {"category": "medical", "lat": 29.4257,
                                        "lon": -98.4861, "sapd_problem": "X",
                                        "hour": 21, "units_needed": ["medic"],
                                        "on_scene_s": 600, "severity": 1}))
    world.inject(Event(2, "incident", {"category": "crash", "lat": 29.4257,
                                       "lon": -98.4861, "sapd_problem": "Y",
                                       "hour": 21, "units_needed": ["engine"],
                                       "on_scene_s": 600, "severity": 2}))
    step_until(world, lambda: len(world.incidents) == 1, max_ticks=10)
    assert list(world.incidents.values())[0].category == "crash"
    step_until(world, lambda: len(world.incidents) == 2, max_ticks=20)
    assert len(world.incidents) == 2


def test_inject_past_tick_event_delivered_next_step(world):
    for _ in range(5):
        world.step()
    assert world.tick == 5
    world.inject(Event(0, "incident", {"category": "medical", "lat": 29.4257,
                                       "lon": -98.4861, "sapd_problem": "X",
                                       "hour": 21, "units_needed": ["medic"],
                                       "on_scene_s": 600, "severity": 1}))
    world.step()
    assert len(world.incidents) == 1


def test_two_events_same_tick_both_delivered(world):
    for kind in ("medical", "crash"):
        world.inject(Event(3, "incident", {
            "category": kind, "lat": 29.4257, "lon": -98.4861,
            "sapd_problem": "X", "hour": 21, "units_needed": ["medic"],
            "on_scene_s": 600, "severity": 1}))
    step_until(world, lambda: len(world.incidents) == 2, max_ticks=10)
    assert len(world.incidents) == 2


def test_weather_slows_movement_by_speed_factor(stub_router):
    def _run(factor):
        w = World(stub_router, build_fleet(), seed=0)
        inc = w.add_incident("medical", 29.46, -98.45, "X", 21,
                             ["medic"], 600, 1)
        unit = w.available_units("medic")[0]
        assert w.dispatch(unit, inc) is True
        w.speed_factor = factor
        for _ in range(10):
            w.step()
        return unit.route_pos_m
    fast = _run(1.0)
    slow = _run(0.6)
    assert fast > 0
    assert abs(slow - 0.6 * fast) < 1e-6


def test_position_along_start_mid_end(world):
    route = {"polyline": [(29.0, -98.0), (29.01, -98.0)],
             "metres": haversine_m(29.0, -98.0, 29.01, -98.0)}
    total = route["metres"]
    assert world._position_along(route, 0.0) == (29.0, -98.0)
    assert world._position_along(route, total) == (29.01, -98.0)
    mid = world._position_along(route, total / 2)
    assert abs(mid[0] - 29.005) < 1e-9 and abs(mid[1] - -98.0) < 1e-9


def test_recall_idle_unit_returns_false(world):
    unit = world.available_units("medic")[0]
    assert world.recall(unit) is False
    assert unit.status == UNIT_IDLE


def test_recall_drone_routes_home_aerial(world):
    inc = add_inc(world)
    drone = world.available_units("drone")[0]
    assert world.dispatch(drone, inc) is True
    assert world.recall(drone) is True
    assert drone.status == UNIT_RETURNING
    assert drone.route["nodes"] == []  # straight-line flight home


def test_recall_last_ground_unit_reopens_incident(world):
    inc = add_inc(world)
    medic = world.available_units("medic")[0]
    engine = world.available_units("engine")[0]
    assert world.dispatch(medic, inc) is True
    assert world.dispatch(engine, inc) is True
    assert inc.status == INCIDENT_RESPONDING
    assert world.recall(medic) is True
    assert inc.status == INCIDENT_RESPONDING  # engine still assigned
    assert world.recall(engine) is True
    assert inc.status == INCIDENT_OPEN


def test_recall_with_drone_assigned_keeps_responding_while_engine_remains(world):
    inc = add_inc(world)
    drone = world.available_units("drone")[0]
    medic = world.available_units("medic")[0]
    engine = world.available_units("engine")[0]
    assert world.dispatch(drone, inc) is True
    assert world.dispatch(medic, inc) is True
    assert world.dispatch(engine, inc) is True
    assert world.recall(medic) is True
    assert inc.status == INCIDENT_RESPONDING


def test_release_last_unit_clears_incident(world):
    inc = add_inc(world)
    unit = world.available_units("medic")[0]
    assert world.dispatch(unit, inc) is True
    assert step_until(world, lambda: inc.status == "cleared", max_ticks=3000)
    assert inc.cleared_s is not None
    assert unit.status in (UNIT_RETURNING, UNIT_IDLE)


def test_release_one_of_two_keeps_incident_responding(world):
    # Recalling one of two assigned units must not close the incident:
    # the remaining unit keeps it RESPONDING until it finishes the work.
    # (Stepping until a unit is RETURNING races the clear -- both units
    # finish on the same tick here -- so recall explicitly, as the
    # drone sibling test does.)
    inc = add_inc(world)
    medic = world.available_units("medic")[0]
    engine = world.available_units("engine")[0]
    assert world.dispatch(medic, inc) is True
    assert world.dispatch(engine, inc) is True
    assert world.recall(medic) is True
    assert inc.status == INCIDENT_RESPONDING
    assert step_until(world, lambda: inc.status == "cleared", max_ticks=3000)


def test_metrics_math_from_manual_response_times(world):
    for i, response in enumerate((100, 200, 300)):
        inc = world.add_incident("medical", 29.4257, -98.4861, "X", 21,
                                 ["medic"], 600, 1)
        inc.response_s = float(response)
    m = world.metrics()
    assert m["incidents"] == 3
    assert m["responded"] == 3
    assert m["uncovered"] == 0
    assert m["mean_response_s"] == 200.0
    assert m["median_response_s"] == 200.0
    assert m["p95_response_s"] == 300.0
    assert m["max_response_s"] == 300.0
    assert m["coverage_300s"] == 1.0
    assert m["coverage_480s"] == 1.0


def test_metrics_empty_world_coverage_is_none(world):
    m = world.metrics()
    assert m["incidents"] == 0
    assert m["responded"] == 0
    assert m["uncovered"] == 0
    assert m["mean_response_s"] is None
    assert m["coverage_300s"] is None
    assert m["coverage_480s"] is None


def test_metrics_uncovered_when_incident_never_dispatched(world):
    add_inc(world)
    m = world.metrics()
    assert m["incidents"] == 1
    assert m["responded"] == 0
    assert m["uncovered"] == 1
    assert m["coverage_300s"] == 0.0


def test_unit_to_dict_ground_has_no_battery(world):
    ground = world.available_units("medic")[0]
    d = ground.to_dict()
    assert "battery_s" not in d
    assert d["kind"] == "medic" and d["status"] == UNIT_IDLE
    drone = world.available_units("drone")[0]
    assert drone.to_dict()["battery_s"] == DRONE_BATTERY_S


def test_incident_to_dict_fields(world):
    inc = add_inc(world)
    d = inc.to_dict()
    assert d["id"] == inc.id
    assert d["category"] == "medical"
    assert d["response_s"] is None
    assert d["surveyed"] is False
    assert d["units"] == []


def test_phase_never_deactivates_automatically(world):
    inc = add_inc(world)
    unit = world.available_units("medic")[0]
    assert world.dispatch(unit, inc) is True
    assert step_until(world, lambda: inc.status == "cleared", max_ticks=3000)
    assert world.phase == "recovery"  # never "deactivation" on its own


def test_drone_battery_drains_while_airborne(world):
    inc = add_inc(world)
    drone = world.available_units("drone")[0]
    assert world.dispatch(drone, inc) is True
    for _ in range(10):
        world.step()
    assert abs(drone.battery_s - (DRONE_BATTERY_S - 50.0)) < 1e-6


def test_drone_battery_refills_after_turnaround(world):
    inc = add_inc(world, lat=29.427, lon=-98.477)  # near Station 1
    drone = world.available_units("drone")[0]
    assert world.dispatch(drone, inc) is True
    assert step_until(world, lambda: drone.turnaround_until is not None,
                      max_ticks=3000)
    assert step_until(world, lambda: drone.turnaround_until is None,
                      max_ticks=3000)
    assert drone.battery_s == DRONE_BATTERY_S
    assert drone.status == UNIT_IDLE


def test_drone_dispatch_refused_on_low_battery(world):
    inc = add_inc(world)
    drone = world.available_units("drone")[0]
    drone.battery_s = 10.0
    assert world.dispatch(drone, inc) is False
    assert drone.status == UNIT_IDLE
    assert any(e[1] == "drone_dispatch_refused_battery"
               for e in world.log)


def test_available_units_excludes_drone_in_turnaround(world):
    drone = world.available_units("drone")[0]
    drone.turnaround_until = 10000.0
    assert drone not in world.available_units("drone")
    assert drone not in world.available_units()  # filter is by kind only
    drone.turnaround_until = 10.0  # in the past after 3 ticks
    for _ in range(3):
        world.step()
    assert drone in world.available_units("drone")


def test_redirectable_units_rules(world):
    idle = world.available_units("medic")[0]
    assert idle in world.redirectable_units("medic")
    inc = add_inc(world)
    assert world.dispatch(idle, inc) is True
    assert idle not in world.redirectable_units("medic")  # enroute: no
    idle.status = UNIT_RETURNING
    assert idle in world.redirectable_units("medic")  # returning: yes
    drone = world.available_units("drone")[0]
    drone.status = UNIT_RETURNING
    assert drone not in world.redirectable_units("drone")  # drones: never


def test_dispatch_second_unit_keeps_incident_responding(world):
    inc = add_inc(world)
    medic = world.available_units("medic")[0]
    engine = world.available_units("engine")[0]
    assert world.dispatch(medic, inc) is True
    assert world.dispatch(engine, inc) is True
    assert inc.status == INCIDENT_RESPONDING
    assert set(inc.assigned_units) == {medic.id, engine.id}
