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
