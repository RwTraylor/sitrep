"""Scenario generation, seeded from real SAPD Calls for Service data.

Sources (all in data/):
- seeds.json -- SAPD aggregates measured 2026-12-01 from the City of San
  Antonio Open Data CKAN datastore (CC BY 4.0). Problem-type mix, hour-of-day
  distribution, P1 response-time stats (median 244s).
- safd_stations_osm.json -- real SAFD station coordinates from OpenStreetMap
  (plus Station 3, 1425 E Commerce St, verified on sanantonio.gov).
  Unit home bases are real station locations.

Honest limits, stated here and in the README: the SAPD dataset carries ZIP +
service area, NOT coordinates, so scenario locations are sampled uniformly
inside the downtown/central bbox. Problem types, hours and the mix are real.
"""
import json
import os
import random

DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")

# Central stations used as unit home bases (verified OSM coordinates).
# Station 3 cross-checked against sanantonio.gov (1425 E Commerce St).
STATIONS = [
    ("SAFD Station 1", 29.426888, -98.476648),
    ("SAFD Station 3", 29.420782, -98.473761),
    ("SAFD Station 4", 29.437582, -98.484414),
    ("SAFD Station 5", 29.440579, -98.461684),
    ("SAFD Station 6", 29.451296, -98.498408),
    ("SAFD Station 7", 29.408120, -98.486706),
    ("SAFD Station 11", 29.420428, -98.504099),
]


def load_seeds(path=None):
    path = path or os.path.join(DATA_DIR, "seeds.json")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# Drone recon bases (Dec 2): two quadcopter-class UAS, spread across the
# bbox so either half of downtown is a short flight. Stated assumption.
DRONE_BASES = [
    ("DRONE-01", "SAFD Station 1", 29.426888, -98.476648),
    ("DRONE-02", "SAFD Station 6", 29.451296, -98.498408),
]


def build_fleet(seeds=None, with_drones=True, exclude_stations=()):
    """One engine + one medic per central station: 14 units. Plus 2 drones
    when with_drones (default): 16 units total. Both policies run with the
    same fleet -- the drones are a shared capability, not an agents-only
    advantage.

    `exclude_stations` (Day 4 failure drill): station names whose ground
    units are unavailable for the whole run (e.g. a station closed).
    Unit IDs are positional in STATIONS order (Station 3's units are
    ENG-02/MED-02), so excluding a station leaves a gap in numbering,
    never a renumbering. Drones are
    unaffected: they are based at Stations 1 and 6, and a closed station
    elsewhere does not ground them."""
    from .sim import Unit
    units = []
    for i, (name, lat, lon) in enumerate(STATIONS):
        if name in exclude_stations:
            continue
        units.append(Unit(f"ENG-{i+1:02d}", "engine", lat, lon, name))
        units.append(Unit(f"MED-{i+1:02d}", "medic", lat, lon, name))
    if with_drones:
        for drone_id, name, lat, lon in DRONE_BASES:
            units.append(Unit(drone_id, "drone", lat, lon, name))
    return units


def _weighted_choice(rng, items):
    total = sum(w for _, w in items)
    x = rng.random() * total
    for value, w in items:
        x -= w
        if x <= 0:
            return value
    return items[-1][0]


class Scenario:
    """A seeded list of incident specs + a run length. Deterministic: the
    same seed always builds the same scenario."""

    def __init__(self, seed, incidents, duration_ticks):
        self.seed = seed
        self.incidents = incidents  # list of dicts (kwargs for add_incident)
        self.duration_ticks = duration_ticks


def generate_scenario(seed, n_incidents=6, duration_min=30, seeds=None):
    seeds = seeds or load_seeds()
    rng = random.Random(seed)
    bbox = seeds["bbox"]
    cat_map = seeds["category_map"]
    params = seeds["category_params"]
    categories = [(c, v["share"]) for c, v in cat_map.items()]
    hourly = seeds["hourly_central_emergency_2025"]
    hour_weights = [(h, n) for h, n in enumerate(hourly)]
    incidents = []
    for _ in range(n_incidents):
        category = _weighted_choice(rng, categories)
        problems = cat_map[category].get("sapd_problems") or ["(assumed)"]
        problem = rng.choice(problems)
        hour = _weighted_choice(rng, hour_weights)
        lat = rng.uniform(bbox["south"], bbox["north"])
        lon = rng.uniform(bbox["west"], bbox["east"])
        # Incidents arrive spread over the first 2/3 of the run.
        tick = int(rng.uniform(0, duration_min * 60 * 2 / 3) // 5)
        p = params[category]
        incidents.append({
            "category": category,
            "lat": round(lat, 6), "lon": round(lon, 6),
            "sapd_problem": problem, "hour": hour,
            "units_needed": list(p["units"]),
            "on_scene_s": p["on_scene_s"], "severity": p["severity"],
            "tick": tick,
        })
    incidents.sort(key=lambda i: i["tick"])
    return Scenario(seed, incidents, duration_min * 60 // 5)


def generate_scenarios(n, seed_start=0, **kwargs):
    return [generate_scenario(seed_start + i, **kwargs) for i in range(n)]
