"""Tests: scenario generation + fleet construction (Day 4).

Covers the paths the earlier suite only touched through the harness:
station/drone-base grounding, fleet composition under exclusion, scenario
shape invariants, and the weighted-choice helper.
"""
import random

import pytest

from src.scenarios import (
    DRONE_BASES, STATIONS, _weighted_choice, build_fleet,
    generate_scenario, generate_scenarios, load_seeds,
)


def test_stations_are_seven_real_locations():
    assert len(STATIONS) == 7
    names = [s[0] for s in STATIONS]
    assert len(set(names)) == 7
    assert names == [
        "SAFD Station 1", "SAFD Station 3", "SAFD Station 4",
        "SAFD Station 5", "SAFD Station 6", "SAFD Station 7",
        "SAFD Station 11",
    ]
    for _, lat, lon in STATIONS:
        assert 29.40 <= lat <= 29.46
        assert -98.53 <= lon <= -98.45


def test_station_3_coordinates_are_the_verified_address():
    # 1425 E Commerce St, cross-checked on sanantonio.gov (Day 1).
    station_3 = [s for s in STATIONS if s[0] == "SAFD Station 3"][0]
    assert station_3[1] == 29.420782
    assert station_3[2] == -98.473761


def test_drone_bases_match_stations_1_and_6():
    assert len(DRONE_BASES) == 2
    assert DRONE_BASES[0][0] == "DRONE-01"
    assert DRONE_BASES[1][0] == "DRONE-02"
    by_name = {name: (lat, lon) for name, lat, lon in STATIONS}
    assert DRONE_BASES[0][2:] == by_name["SAFD Station 1"]
    assert DRONE_BASES[1][2:] == by_name["SAFD Station 6"]


def test_fleet_unit_ids_and_homes():
    fleet = build_fleet()
    by_id = {u.id: u for u in fleet}
    assert by_id["ENG-01"].home_name == "SAFD Station 1"
    assert by_id["MED-07"].home_name == "SAFD Station 11"
    assert by_id["DRONE-01"].home_name == "SAFD Station 1"
    assert by_id["DRONE-02"].home_name == "SAFD Station 6"
    assert sorted(by_id) == sorted(
        [f"ENG-{i:02d}" for i in range(1, 8)]
        + [f"MED-{i:02d}" for i in range(1, 8)]
        + ["DRONE-01", "DRONE-02"])


def test_fleet_ground_units_start_at_home_idle():
    for u in build_fleet():
        assert u.status == "idle"
        assert (u.lat, u.lon) == u.home
        assert u.incident_id is None
        assert u.route is None


def test_fleet_exclusion_keeps_ids_stable():
    fleet = build_fleet(exclude_stations=("SAFD Station 1",))
    ids = {u.id for u in fleet}
    assert "ENG-01" not in ids and "MED-01" not in ids
    assert "ENG-02" in ids  # Station 3 keeps its ENG-02/MED-02 IDs
    assert len(fleet) == 14


def test_scenario_duration_and_tick_spread():
    sc = generate_scenario(5, n_incidents=6, duration_min=30)
    assert sc.duration_ticks == 360
    assert sc.seed == 5
    ticks = [i["tick"] for i in sc.incidents]
    assert ticks == sorted(ticks)
    assert max(ticks) <= 30 * 60 * 2 // 3 // 5  # first 2/3 of the run


def test_scenario_incident_shape():
    sc = generate_scenario(5, n_incidents=10)
    for inc in sc.incidents:
        assert inc["severity"] in (1, 2, 3)
        assert inc["units_needed"]
        assert all(k in ("engine", "medic") for k in inc["units_needed"])
        assert inc["on_scene_s"] > 0
        assert 0 <= inc["hour"] <= 23
        assert inc["sapd_problem"]


def test_generate_scenarios_seeds_are_consecutive():
    scenarios = generate_scenarios(4, seed_start=10)
    assert [s.seed for s in scenarios] == [10, 11, 12, 13]
    assert len({tuple(map(str, s.incidents)) for s in scenarios}) == 4


def test_load_seeds_shape():
    seeds = load_seeds()
    assert set(seeds["bbox"]) == {"south", "north", "west", "east"}
    assert len(seeds["hourly_central_emergency_2025"]) == 24
    assert set(seeds["category_map"]) == {"medical", "crash", "fire", "hazmat"}
    for params in seeds["category_params"].values():
        assert params["units"]
        assert params["severity"] in (1, 2, 3)


def test_weighted_choice_is_deterministic_and_biased():
    items = [("a", 9), ("b", 1)]
    first = [_weighted_choice(random.Random(42), items) for _ in range(20)]
    second = [_weighted_choice(random.Random(42), items) for _ in range(20)]
    assert first == second
    assert first.count("a") > first.count("b")
    # A zero-weight item is never picked.
    only = [_weighted_choice(random.Random(i), [("x", 0), ("y", 1)])
            for i in range(10)]
    assert set(only) == {"y"}
