"""Geography helpers for SITREP: haversine distance, nearest-node lookup.

Pure stdlib + math. No GIS dependency: the OSM graph is loaded from the
downloaded JSON snapshot (see data/osm_downtown.json, Overpass, 2026-12-01).
"""
import math

EARTH_RADIUS_M = 6_371_000.0


def haversine_m(lat1, lon1, lat2, lon2):
    """Great-circle distance in metres between two WGS84 points."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def midpoint(lat1, lon1, lat2, lon2):
    return ((lat1 + lat2) / 2.0, (lon1 + lon2) / 2.0)


class NodeIndex:
    """Coarse grid index over OSM nodes for fast nearest-node lookup.

    Cells are ~0.01 degrees (~1.1 km). Lookup scans the home cell, then
    expanding rings, until a node is found. Deterministic: ties broken by
    node id.
    """

    CELL = 0.01

    def __init__(self, nodes):
        # nodes: {node_id: (lat, lon)}
        self.nodes = nodes
        self.grid = {}
        for nid, (lat, lon) in nodes.items():
            key = (int(lat / self.CELL), int(lon / self.CELL))
            self.grid.setdefault(key, []).append(nid)

    def nearest(self, lat, lon):
        cx, cy = int(lat / self.CELL), int(lon / self.CELL)
        best_id, best_d = None, float("inf")
        ring = 0
        while best_id is None or ring <= 1:
            found = False
            for dx in range(-ring, ring + 1):
                for dy in range(-ring, ring + 1):
                    if max(abs(dx), abs(dy)) != ring:
                        continue
                    for nid in self.grid.get((cx + dx, cy + dy), ()):  # noqa: B905
                        nlat, nlon = self.nodes[nid]
                        d = haversine_m(lat, lon, nlat, nlon)
                        if d < best_d or (d == best_d and (best_id is None or nid < best_id)):
                            best_id, best_d = nid, d
                            found = True
            if found and ring >= 1:
                break
            ring += 1
            if ring > 20:  # pragma: no cover - safety valve, bbox is small
                break
        return best_id, best_d
