"""Tests: geo helpers + routing on the real OSM downtown graph."""
import math
import os

import networkx as nx
import pytest

from src.geo import NodeIndex, haversine_m
from src.routing import Router, build_graph, load_osm

DATA = os.path.join(os.path.dirname(__file__), "..", "data", "osm_downtown.json")

# Alamo (29.4257,-98.4861) to Tower of the Americas (29.4188,-98.4805):
# ~0.95 km straight line.
ALAMO = (29.4257, -98.4861)
TOWER = (29.4188, -98.4805)


def test_haversine_alamo_to_tower():
    d = haversine_m(*ALAMO, *TOWER)
    assert 800 < d < 1100  # metres, sanity band for ~0.95 km


def test_haversine_zero():
    assert haversine_m(29.4, -98.5, 29.4, -98.5) == 0.0


def test_haversine_symmetric():
    assert haversine_m(*ALAMO, *TOWER) == pytest.approx(haversine_m(*TOWER, *ALAMO))


def test_node_index_finds_close_node():
    nodes = {1: (29.42, -98.48), 2: (29.43, -98.49), 3: (29.45, -98.50)}
    idx = NodeIndex(nodes)
    nid, dist = idx.nearest(29.4201, -98.4801)
    assert nid == 1
    assert dist < 50


@pytest.fixture(scope="module")
def router():
    return Router(DATA)


def test_graph_loads(router):
    s = router.stats()
    assert s["nodes"] > 10000
    assert s["edges"] > 20000


def test_route_alamo_to_tower_is_longer_than_straight_line(router):
    r = router.route(*ALAMO, *TOWER)
    straight = haversine_m(*ALAMO, *TOWER)
    assert r["metres"] >= straight  # roads never beat the straight line
    assert r["metres"] < straight * 3  # but downtown grid keeps it sane
    assert r["seconds"] > 0
    assert len(r["nodes"]) >= 2


def test_route_seconds_match_distance_and_speed(router):
    r = router.route(*ALAMO, *TOWER)
    # avg speed implied must be within urban planning speeds (5-60 mph)
    mph = (r["metres"] / r["seconds"]) / 0.44704
    assert 5 < mph < 60


def test_route_is_deterministic(router):
    a = router.route(*ALAMO, *TOWER)
    b = router.route(*ALAMO, *TOWER)
    assert a["nodes"] == b["nodes"]
    assert a["seconds"] == b["seconds"]


def test_route_polyline_starts_and_ends_at_endpoints(router):
    r = router.route(*ALAMO, *TOWER)
    assert r["polyline"][0] == ALAMO
    assert r["polyline"][-1] == TOWER


def test_route_station_to_station(router):
    # SAFD Station 1 -> Station 3, both real stations.
    r = router.route(29.426888, -98.476648, 29.420782, -98.473761)
    assert 500 < r["metres"] < 5000
    assert 30 < r["seconds"] < 900


def test_nearest_node_is_close(router):
    nid, d = router.nearest_node(*ALAMO)
    assert d < 200  # downtown is dense; nearest node within 200 m


def test_closure_forces_detour_or_nopath(router):
    r0 = router.route(*ALAMO, *TOWER)
    assert len(r0["nodes"]) >= 3
    # Close every edge of the original shortest path.
    for u, v in zip(r0["nodes"], r0["nodes"][1:]):
        router.close_edge(u, v)
        router.close_edge(v, u)
    try:
        r1 = router.route(*ALAMO, *TOWER)
        # A detour must exist in a grid; it must be longer than the original.
        assert r1["seconds"] > r0["seconds"]
        assert r1["nodes"] != r0["nodes"]
    except nx.NetworkXNoPath:
        pass  # also acceptable: closure disconnects -- sim must handle it
    finally:
        router.reopen_all()


def test_reopen_restores_route(router):
    r0 = router.route(*ALAMO, *TOWER)
    for u, v in zip(r0["nodes"], r0["nodes"][1:]):
        router.close_edge(u, v)
    router.reopen_all()
    r1 = router.route(*ALAMO, *TOWER)
    assert r1["nodes"] == r0["nodes"]


def test_distances_memoized_and_invalidated_on_closure(router):
    _, d1 = router.distances_from(*ALAMO)
    _, d2 = router.distances_from(*ALAMO)
    assert d1 is d2  # same cached dict
    nid, _ = router.nearest_node(*ALAMO)
    router.close_node(nid)
    _, d3 = router.distances_from(*ALAMO)
    assert d3 is not d1  # closure version bump invalidates
    router.reopen_all()


def test_build_graph_respects_oneway():
    osm = {"nodes": {"1": (29.42, -98.48), "2": (29.42, -98.47)},
           "ways": [{"id": 1, "nodes": [1, 2],
                     "tags": {"highway": "residential", "oneway": "yes"}}]}
    g, _ = build_graph(osm)
    assert g.has_edge(1, 2)
    assert not g.has_edge(2, 1)


def test_build_graph_skips_non_drivable():
    osm = {"nodes": {"1": (29.42, -98.48), "2": (29.42, -98.47)},
           "ways": [{"id": 1, "nodes": [1, 2], "tags": {"highway": "footway"}},
                    {"id": 2, "nodes": [1, 2], "tags": {"highway": "residential"}}]}
    g, _ = build_graph(osm)
    assert g.number_of_edges() == 2  # only the residential way, both directions


# --- Day 4 additions: stats, closures, cache, speed table, graph build ---

from src.routing import _speed_mps


def test_stats_match_osm_file_counts(router):
    osm = load_osm(DATA)
    s = router.stats()
    assert s["nodes"] == len(osm["nodes"])
    assert s["edges"] > 20000
    assert s["closed_edges"] == 0
    assert s["closed_nodes"] == 0


def test_close_unknown_edge_is_harmless():
    fresh = Router(DATA)
    fresh.close_edge(1, 2)  # nodes exist; the pair need not be an edge
    assert fresh.stats()["closed_edges"] == 1
    fresh.reopen_all()
    assert fresh.stats()["closed_edges"] == 0


def test_reopen_all_clears_closures():
    fresh = Router(DATA)
    fresh.close_edge(1, 2)
    fresh.close_edge(3, 4)
    fresh.close_node(5)
    assert fresh.stats()["closed_edges"] == 2
    assert fresh.stats()["closed_nodes"] == 1
    fresh.reopen_all()
    assert fresh.stats()["closed_edges"] == 0
    assert fresh.stats()["closed_nodes"] == 0


def test_route_same_point_returns_zero_seconds(router):
    r = router.route(*ALAMO, *ALAMO)
    assert r["seconds"] == 0.0
    assert r["metres"] == 0.0
    assert len(r["nodes"]) == 1


def test_travel_seconds_equals_route_seconds(router):
    r = router.route(*ALAMO, *TOWER)
    assert router.travel_seconds(*ALAMO, *TOWER) == r["seconds"]


def test_travel_seconds_cached_missing_destination_is_none(router):
    assert router.travel_seconds_cached({}, None, *TOWER) is None


def test_index_nearest_exact_node_is_zero(router):
    nid, (lat, lon) = next(iter(router.nodes.items()))
    found, dist = router.index.nearest(lat, lon)
    assert found == nid
    assert dist == 0.0


def test_load_osm_missing_file_raises():
    with pytest.raises(FileNotFoundError):
        load_osm("/nonexistent/osm.json")
    with pytest.raises(FileNotFoundError):
        Router("/nonexistent/osm.json")


def test_distances_from_memoized():
    fresh = Router(DATA)
    src1, lengths1 = fresh.distances_from(*ALAMO)
    src2, lengths2 = fresh.distances_from(*ALAMO)
    assert src1 == src2
    assert lengths1 is lengths2  # same cached dict object
    assert lengths1  # non-empty: downtown is connected


def test_closure_invalidates_distance_cache():
    fresh = Router(DATA)
    _, lengths1 = fresh.distances_from(*ALAMO)
    fresh.close_edge(1, 2)
    _, lengths2 = fresh.distances_from(*ALAMO)
    assert lengths1 is not lengths2


def test_speed_table_defaults():
    assert _speed_mps("motorway") == pytest.approx(55 * 0.44704)
    assert _speed_mps("residential") == pytest.approx(25 * 0.44704)
    assert _speed_mps("not-a-highway") == pytest.approx(25 * 0.44704)


def test_build_graph_skips_private_access():
    osm = {"nodes": {"1": (29.42, -98.48), "2": (29.43, -98.49)},
           "ways": [{"id": 1, "nodes": [1, 2],
                     "tags": {"highway": "residential",
                              "access": "private"}}]}
    g, _ = build_graph(osm)
    assert g.number_of_edges() == 0
    osm["ways"][0]["tags"] = {"highway": "residential"}
    g, _ = build_graph(osm)
    assert g.number_of_edges() == 2  # both directions, not one-way
