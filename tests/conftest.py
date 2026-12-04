"""Shared fast fixtures for Day 2 tests.

StubRouter: deterministic straight-line router (no OSM graph) so drone and
agent tests run in seconds. Travel time is haversine distance at 25 mph.
It implements the same methods the sim/agents use (route, distances_from,
travel_seconds_cached, close/reopen, stats), so policy code runs unchanged.
"""
import pytest

from src.geo import haversine_m
from src.scenarios import build_fleet
from src.sim import World

SPEED_MPS = 25 * 0.44704  # 25 mph urban planning speed


class StubRouter:
    def __init__(self):
        self.nodes = {}
        nid = 0
        lat = 29.40
        while lat <= 29.46 + 1e-9:
            lon = -98.53
            while lon <= -98.45 + 1e-9:
                self.nodes[nid] = (round(lat, 4), round(lon, 4))
                nid += 1
                lon += 0.01
            lat += 0.01
        self.closed_edges = set()
        self.closed_nodes = set()

    def nearest_node(self, lat, lon):
        best, best_d = None, float("inf")
        for nid, (la, lo) in self.nodes.items():
            d = haversine_m(lat, lon, la, lo)
            if d < best_d:
                best, best_d = nid, d
        return best, best_d

    def route(self, from_lat, from_lon, to_lat, to_lon):
        d = haversine_m(from_lat, from_lon, to_lat, to_lon)
        return {"nodes": [self.nearest_node(from_lat, from_lon)[0],
                          self.nearest_node(to_lat, to_lon)[0]],
                "polyline": [(from_lat, from_lon), (to_lat, to_lon)],
                "metres": d, "seconds": d / SPEED_MPS}

    def distances_from(self, lat, lon):
        src, _ = self.nearest_node(lat, lon)
        sla, slo = self.nodes[src]
        lengths = {nid: haversine_m(sla, slo, la, lo) / SPEED_MPS
                   for nid, (la, lo) in self.nodes.items()}
        return src, lengths

    def travel_seconds_cached(self, lengths, src_node, to_lat, to_lon):
        dst, _ = self.nearest_node(to_lat, to_lon)
        return lengths.get(dst)

    def travel_seconds(self, from_lat, from_lon, to_lat, to_lon):
        return self.route(from_lat, from_lon, to_lat, to_lon)["seconds"]

    def close_edge(self, u, v):
        self.closed_edges.add((u, v))

    def close_node(self, nid):
        self.closed_nodes.add(nid)

    def reopen_all(self):
        self.closed_edges.clear()
        self.closed_nodes.clear()

    def stats(self):
        return {"nodes": len(self.nodes), "edges": 0,
                "closed_edges": len(self.closed_edges),
                "closed_nodes": len(self.closed_nodes)}


@pytest.fixture
def stub_router():
    return StubRouter()


@pytest.fixture
def world(stub_router):
    # HITL off: these behaviour tests pin pre-HITL mechanics (immediate
    # redirects/recalls). HITL-on behaviour is pinned in test_hitl.py;
    # the World default is ON (see src/sim.py).
    return World(stub_router, build_fleet(), seed=0, hitl=False)


def add_inc(world, lat=29.4257, lon=-98.4861, category="medical",
            units_needed=None, on_scene_s=600, severity=1, tick=None):
    if units_needed is None:
        units_needed = ["medic", "engine"]
    return world.add_incident(category, lat, lon, "Shooting In Progress", 21,
                              units_needed, on_scene_s, severity, tick=tick)


def step_until(world, condition, max_ticks=3000):
    for _ in range(max_ticks):
        world.step()
        if condition():
            return True
    return False
