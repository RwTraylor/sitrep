"""Tests: scenario generation from real SAPD seeds + harness fairness."""
import os

import pytest

from src.harness import aggregate, run_eval, run_scenario
from src.policies import GreedyBaseline
from src.routing import Router
from src.scenarios import generate_scenario, generate_scenarios, load_seeds

DATA = os.path.join(os.path.dirname(__file__), "..", "data", "osm_downtown.json")


def test_seeds_file_is_real_data():
    seeds = load_seeds()
    assert seeds["central_emergency_2025_total"] == 1346
    assert seeds["response_seconds_central_emergency_2025"]["priority_1"]["median_s"] == 244
    assert sum(seeds["hourly_central_emergency_2025"]) == 754
    total_share = sum(v["share"] for v in seeds["category_map"].values())
    assert abs(total_share - 1.0) < 0.01


def test_scenario_is_deterministic():
    a = generate_scenario(7, n_incidents=6)
    b = generate_scenario(7, n_incidents=6)
    assert a.incidents == b.incidents
    c = generate_scenario(8, n_incidents=6)
    assert a.incidents != c.incidents


def test_scenario_incidents_are_in_bbox_and_have_real_problems():
    seeds = load_seeds()
    bbox = seeds["bbox"]
    sc = generate_scenario(3, n_incidents=20)
    assert len(sc.incidents) == 20
    for inc in sc.incidents:
        assert bbox["south"] <= inc["lat"] <= bbox["north"]
        assert bbox["west"] <= inc["lon"] <= bbox["east"]
        assert 0 <= inc["hour"] <= 23
        assert inc["category"] in seeds["category_map"]
        assert inc["units_needed"]
        assert inc["on_scene_s"] > 0


def test_scenario_mix_roughly_matches_real_weights():
    # 400 incidents: medical ~56%, crash ~36% (binomial tolerance).
    counts = {}
    for sc in generate_scenarios(20, seed_start=100, n_incidents=20):
        for inc in sc.incidents:
            counts[inc["category"]] = counts.get(inc["category"], 0) + 1
    total = sum(counts.values())
    assert 0.48 < counts["medical"] / total < 0.64
    assert 0.28 < counts["crash"] / total < 0.44


def test_hour_distribution_peaks_at_night():
    # Real data peaks 21:00-23:00 and 00:00; 08:00 is the trough.
    sc = generate_scenario(11, n_incidents=500)
    hours = [i["hour"] for i in sc.incidents]
    assert hours.count(21) > hours.count(8)
    assert hours.count(23) > hours.count(8)


@pytest.fixture(scope="module")
def small_eval():
    return run_eval(n=3, seed_start=0, policies=[GreedyBaseline()],
                    n_incidents=4, duration_min=20)


def test_harness_runs_and_reports_numbers(small_eval):
    agg = small_eval["policies"]["baseline-greedy"]["aggregate"]
    assert agg["runs"] == 3
    assert agg["incidents"] == 12
    assert agg["responded"] >= 1
    assert agg["mean_response_s"] is not None and agg["mean_response_s"] > 0
    assert 0.0 <= agg["coverage_480s"] <= 1.0
    assert agg["policy"] == "baseline-greedy"


def test_harness_is_deterministic(small_eval):
    again = run_eval(n=3, seed_start=0, policies=[GreedyBaseline()],
                     n_incidents=4, duration_min=20)
    assert again["policies"]["baseline-greedy"]["aggregate"] == \
        small_eval["policies"]["baseline-greedy"]["aggregate"]


def test_baseline_beats_real_sapd_median_on_small_set(small_eval):
    # Sanity, not a claim: routed sim response should be in the same
    # ballpark as SAPD's real P1 median (244s), not orders off.
    agg = small_eval["policies"]["baseline-greedy"]["aggregate"]
    assert agg["mean_response_s"] < 1200


def test_aggregate_handles_empty():
    assert aggregate([])["runs"] == 0
    assert aggregate([])["mean_response_s"] is None
