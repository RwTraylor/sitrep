"""Real OSM road-network routing for SITREP.

Builds a directed graph from the downloaded Overpass snapshot
(data/osm_downtown.json: downtown/central San Antonio drivable ways).
Edge weight = travel time in seconds at the road's speed. One-way tags are
respected. Units move on real road geometry -- never straight lines.

Speeds (mph) are planning speeds for urban emergency response, stated openly
in SPEEDS_MPH and in the README. They are assumptions, not measured speeds.
"""
import json
import math
import os

import networkx as nx

from .geo import NodeIndex, haversine_m

# Planning speeds (mph) by OSM highway class. Assumption, stated openly.
SPEEDS_MPH = {
    "motorway": 55, "motorway_link": 45,
    "trunk": 45, "trunk_link": 35,
    "primary": 35, "primary_link": 30,
    "secondary": 30, "secondary_link": 25,
    "tertiary": 25, "tertiary_link": 25,
    "unclassified": 25, "residential": 25,
    "living_street": 10, "service": 15,
}
DEFAULT_SPEED_MPH = 25
MPH_TO_MPS = 0.44704

# Tags that mark a way as not drivable for our units.
NON_DRIVABLE = {"construction", "proposed", "abandoned", "razed", "dismantled"}


def _speed_mps(highway):
    return SPEEDS_MPH.get(highway, DEFAULT_SPEED_MPH) * MPH_TO_MPS


def load_osm(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def build_graph(osm):
    """Build a directed NetworkX graph. Nodes carry lat/lon; edges carry
    metres, seconds (travel time), highway class, way id, and geometry."""
    nodes = {int(k): tuple(v) for k, v in osm["nodes"].items()}
    g = nx.DiGraph()
    for nid, (lat, lon) in nodes.items():
        g.add_node(nid, lat=lat, lon=lon)
    for way in osm["ways"]:
        tags = way.get("tags", {})
        highway = tags.get("highway")
        if highway not in SPEEDS_MPH or tags.get("highway") in NON_DRIVABLE:
            continue
        if tags.get("access") in ("no", "private"):
            continue
        speed = _speed_mps(highway)
        oneway = tags.get("oneway") in ("yes", "true", "1", "-1")
        reverse_oneway = tags.get("oneway") == "-1"
        ids = way["nodes"]
        for a, b in zip(ids, ids[1:]):
            if a not in nodes or b not in nodes:
                continue
            lat1, lon1 = nodes[a]
            lat2, lon2 = nodes[b]
            dist = haversine_m(lat1, lon1, lat2, lon2)
            if dist <= 0:
                continue
            secs = dist / speed
            if not oneway:
                g.add_edge(a, b, metres=dist, seconds=secs, highway=highway,
                           way_id=way["id"])
                g.add_edge(b, a, metres=dist, seconds=secs, highway=highway,
                           way_id=way["id"])
            elif reverse_oneway:
                g.add_edge(b, a, metres=dist, seconds=secs, highway=highway,
                           way_id=way["id"])
            else:
                g.add_edge(a, b, metres=dist, seconds=secs, highway=highway,
                           way_id=way["id"])
    return g, nodes


class Router:
    """Shortest-time routing on the OSM graph, with road closures.

    Closures model injected events (e.g. 'bridge out'): closed edges are
    excluded from routing until reopened. A closure that disconnects the
    graph raises NoRoute -- the sim must degrade visibly, never fake a route.
    """

    def __init__(self, osm_path):
        osm = load_osm(osm_path)
        self.graph, self.nodes = build_graph(osm)
        self.index = NodeIndex(self.nodes)
        # Snapping: prefer nodes on surface streets. Alleys, parking aisles,
        # ramps (service / living_street) can be one-way stubs whose only
        # connection is a highway ramp, and a point beside a freeway can
        # snap ONTO the freeway (found 2026-12-01: the Tower of the Americas
        # snapped to I-37, forcing a 5.5 km motorway loop for a 940 m trip).
        # Snap only to surface streets; motorways stay in the graph for
        # cross-town routing. Fall back to the full index only when no
        # surface node is nearby.
        surface = {"primary", "primary_link", "secondary", "secondary_link",
                   "tertiary", "tertiary_link", "unclassified", "residential",
                   "service", "living_street"}
        street_nodes = {}
        for nid in self.nodes:
            for _, _, e in self.graph.out_edges(nid, data=True):
                if e["highway"] in surface:
                    street_nodes[nid] = self.nodes[nid]
                    break
            else:
                for _, _, e in self.graph.in_edges(nid, data=True):
                    if e["highway"] in surface:
                        street_nodes[nid] = self.nodes[nid]
                        break
        self.street_index = NodeIndex(street_nodes) if street_nodes else self.index
        self.closed_edges = set()  # (u, v) directed pairs
        self.closed_nodes = set()
        # Single-source Dijkstra memo: idle units are always at their home
        # station, so the same 7 sources are queried every decide() call.
        # Keyed by (source node, closure version); closures invalidate.
        self._dist_cache = {}
        self._closure_version = 0

    def nearest_node(self, lat, lon):
        nid, d = self.street_index.nearest(lat, lon)
        if nid is None:
            return self.index.nearest(lat, lon)
        return nid, d

    def _active(self, u, v):
        return (u, v) not in self.closed_edges and u not in self.closed_nodes \
            and v not in self.closed_nodes

    def route(self, from_lat, from_lon, to_lat, to_lon):
        """Return dict with node path, polyline [(lat, lon)], metres, seconds.
        Raises networkx.NetworkXNoPath when no route exists (e.g. closures)."""
        src, _ = self.nearest_node(from_lat, from_lon)
        dst, _ = self.nearest_node(to_lat, to_lon)
        if src == dst:
            return {"nodes": [src], "polyline": [(from_lat, from_lon), (to_lat, to_lon)],
                    "metres": haversine_m(from_lat, from_lon, to_lat, to_lon),
                    "seconds": 0.0}
        # Dijkstra over active edges only.
        view = nx.subgraph_view(
            self.graph,
            filter_edge=lambda u, v: self._active(u, v),
        )
        path = nx.shortest_path(view, src, dst, weight="seconds")
        # Snap gaps (point -> nearest street node) are real driving too:
        # count them at the default urban speed instead of giving them free.
        gap_in_m = haversine_m(from_lat, from_lon, *self.nodes[src])
        gap_out_m = haversine_m(*self.nodes[dst], to_lat, to_lon)
        gap_s = (gap_in_m + gap_out_m) / (DEFAULT_SPEED_MPH * MPH_TO_MPS)
        metres, seconds = gap_in_m + gap_out_m, gap_s
        polyline = [(from_lat, from_lon)]
        for a, b in zip(path, path[1:]):
            e = self.graph[a][b]
            metres += e["metres"]
            seconds += e["seconds"]
            polyline.append(self.nodes[b])
        polyline.append((to_lat, to_lon))
        return {"nodes": path, "polyline": polyline,
                "metres": metres, "seconds": seconds}

    def travel_seconds(self, from_lat, from_lon, to_lat, to_lon):
        return self.route(from_lat, from_lon, to_lat, to_lon)["seconds"]

    def distances_from(self, lat, lon):
        """Single-source Dijkstra: {node_id: travel seconds} from the
        nearest node to (lat, lon), over active edges only. One call serves
        all destinations -- the baseline uses this instead of one Dijkstra
        per (unit, incident) pair. Memoized per source node: idle units sit
        at their home stations, so repeat queries are free."""
        src, _ = self.nearest_node(lat, lon)
        key = (src, self._closure_version)
        cached = self._dist_cache.get(key)
        if cached is not None:
            return src, cached
        view = nx.subgraph_view(
            self.graph,
            filter_edge=lambda u, v: self._active(u, v),
        )
        lengths, _ = nx.single_source_dijkstra(view, src, weight="seconds")
        self._dist_cache[key] = lengths
        return src, lengths

    def travel_seconds_cached(self, lengths, src_node, to_lat, to_lon):
        """Travel seconds to (to_lat, to_lon) from a precomputed lengths
        dict. Returns None when unreachable (closures)."""
        dst, _ = self.nearest_node(to_lat, to_lon)
        return lengths.get(dst)

    def close_edge(self, u, v):
        self.closed_edges.add((u, v))
        self._closure_version += 1

    def close_node(self, nid):
        self.closed_nodes.add(nid)
        self._closure_version += 1

    def reopen_all(self):
        self.closed_edges.clear()
        self.closed_nodes.clear()
        self._closure_version += 1

    def stats(self):
        return {"nodes": self.graph.number_of_nodes(),
                "edges": self.graph.number_of_edges(),
                "closed_edges": len(self.closed_edges),
                "closed_nodes": len(self.closed_nodes)}
