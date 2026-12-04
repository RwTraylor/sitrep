"""Tests: scenario generation from real SAPD seeds + harness fairness."""
import json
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


# --- Day 4 additions: aggregate/compare/per-seed math + eval options ---

from src.drills import drill_extra_events
from src.harness import compare, per_seed_comparison


def _run(mean, p95=None, incidents=6, responded=6, uncovered=0,
         cov300=1.0, cov480=1.0, policy="baseline-greedy", seed=0):
    return {"mean_response_s": mean, "p95_response_s": p95 or mean,
            "incidents": incidents, "responded": responded,
            "uncovered": uncovered, "coverage_300s": cov300,
            "coverage_480s": cov480, "policy": policy, "seed": seed}


def test_aggregate_single_run():
    agg = aggregate([_run(100, 150)])
    assert agg["runs"] == 1
    assert agg["mean_response_s"] == 100
    assert agg["median_run_mean_s"] == 100
    assert agg["worst_run_mean_s"] == 100
    assert agg["p95_of_run_p95_s"] == 150
    assert agg["coverage_300s"] == 1.0
    assert agg["policy"] == "baseline-greedy"


def test_aggregate_ignores_none_means_but_counts_coverage():
    runs = [_run(100), _run(None, cov300=0.5, responded=3, uncovered=3)]
    agg = aggregate(runs)
    assert agg["mean_response_s"] == 100  # None run excluded from the mean
    assert agg["responded"] == 9
    assert agg["uncovered"] == 3
    assert abs(agg["coverage_300s"] - (6 + 3) / 12) < 1e-9


def test_aggregate_coverage_rounding():
    # 1/3 of 3 incidents rounds to 1 covered per run, not 0.
    runs = [_run(100, cov300=1 / 3, incidents=3, responded=1, uncovered=2),
            _run(120, cov300=1 / 3, incidents=3, responded=1, uncovered=2)]
    assert abs(aggregate(runs)["coverage_300s"] - 2 / 6) < 1e-9


def test_aggregate_worst_run_mean_is_the_max():
    agg = aggregate([_run(100), _run(300), _run(200)])
    assert agg["worst_run_mean_s"] == 300
    assert agg["median_run_mean_s"] == 200


def test_aggregate_p95_of_run_p95():
    agg = aggregate([_run(100, p95=100), _run(120, p95=200)])
    assert agg["p95_of_run_p95_s"] == 200


def test_compare_identical_runs_is_zero():
    runs = [_run(100, seed=0), _run(120, seed=1)]
    c = compare(runs, runs)
    assert c["response_time_improvement_pct"] == 0.0
    assert c["coverage_300s_improvement_pp"] == 0.0
    assert c["coverage_480s_improvement_pp"] == 0.0


def test_compare_sign_is_agent_minus_baseline_direction():
    baseline = [_run(200, seed=0)]
    agents = [_run(100, seed=0)]
    assert compare(baseline, agents)["response_time_improvement_pct"] == 50.0
    assert compare(agents, baseline)["response_time_improvement_pct"] == -100.0


def test_compare_none_means_give_none_improvement():
    baseline = [_run(None, seed=0)]
    agents = [_run(100, seed=0)]
    c = compare(baseline, agents)
    assert c["response_time_improvement_pct"] is None
    assert c["coverage_300s_improvement_pp"] == 0.0


def test_compare_coverage_pp_uses_percentage_points():
    # incidents=4: 0.5 and 0.75 are realizable counts (2/4, 3/4), so the
    # pooled aggregate reproduces them exactly (aggregate rounds each
    # run's coverage back to an incident count).
    baseline = [_run(100, cov300=0.5, incidents=4, seed=0)]
    agents = [_run(100, cov300=0.75, incidents=4, seed=0)]
    assert compare(baseline, agents)["coverage_300s_improvement_pp"] == 25.0


def test_per_seed_comparison_counts_win_tie_loss():
    baseline = [_run(100, seed=0), _run(100, seed=1), _run(100, seed=2)]
    agents = [_run(90, seed=0), _run(100, seed=1), _run(110, seed=2)]
    psc = per_seed_comparison(baseline, agents)
    assert (psc["better"], psc["tied"], psc["worse"]) == (1, 1, 1)
    assert [d["delta_s"] for d in psc["deltas"]] == [10.0, 0.0, -10.0]
    assert [d["outcome"] for d in psc["deltas"]] == [
        "better", "tied", "worse"]


def test_per_seed_comparison_both_none_is_a_tie():
    baseline = [_run(None, seed=0)]
    agents = [_run(None, seed=0)]
    psc = per_seed_comparison(baseline, agents)
    assert (psc["better"], psc["tied"], psc["worse"]) == (0, 1, 0)


def test_per_seed_comparison_none_means_responded_vs_not():
    # Baseline responded to nothing, agents responded: agents better.
    psc = per_seed_comparison([_run(None, seed=0)], [_run(90, seed=0)])
    assert psc["better"] == 1 and psc["worse"] == 0
    # Agents responded to nothing, baseline responded: agents worse.
    psc = per_seed_comparison([_run(90, seed=0)], [_run(None, seed=0)])
    assert psc["worse"] == 1 and psc["better"] == 0


def test_per_seed_comparison_is_in_seed_order():
    baseline = [_run(100, seed=2), _run(100, seed=0)]
    agents = [_run(90, seed=2), _run(100, seed=0)]
    psc = per_seed_comparison(baseline, agents)
    assert [d["seed"] for d in psc["deltas"]] == [0, 2]


def test_run_eval_writes_json_with_metadata(tmp_path):
    out = tmp_path / "eval.json"
    res = run_eval(n=1, seed_start=0, policies=[GreedyBaseline()],
                   out_path=str(out))
    assert out.exists()
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["n_scenarios"] == 1
    assert saved["with_drones"] is True
    assert saved["fleet_kwargs"] == {}
    assert saved["extra_events"] == []
    assert saved["generated_at"]
    assert res["policies"]["baseline-greedy"]["aggregate"]["runs"] == 1


def test_run_eval_records_no_drones_flag():
    res = run_eval(n=1, seed_start=0, policies=[GreedyBaseline()],
                   with_drones=False)
    assert res["with_drones"] is False


def test_run_eval_records_fleet_kwargs():
    res = run_eval(n=1, seed_start=0, policies=[GreedyBaseline()],
                   fleet_kwargs={"exclude_stations": ("SAFD Station 3",)})
    assert res["fleet_kwargs"] == {"exclude_stations": ("SAFD Station 3",)}


def test_run_eval_records_extra_events():
    events = drill_extra_events("bridge", DATA)
    res = run_eval(n=1, seed_start=0, policies=[GreedyBaseline()],
                   extra_events=events)
    assert res["extra_events"] == [{"kind": "road_closure", "tick": 60}]


def test_run_eval_baseline_only_and_agents_only():
    from src.agents import AgentTeam
    base = run_eval(n=1, seed_start=0, policies=[GreedyBaseline()])
    assert set(base["policies"]) == {"baseline-greedy"}
    agents = run_eval(n=1, seed_start=0, policies=[AgentTeam()])
    assert set(agents["policies"]) == {"agents-coordinated"}


def test_run_scenario_deterministic_with_fleet_kwargs():
    from src.scenarios import generate_scenario
    scenario = generate_scenario(0, n_incidents=2, duration_min=10)
    kwargs = {"fleet_kwargs": {"exclude_stations": ("SAFD Station 3",)}}
    a = run_scenario(DATA, scenario, GreedyBaseline(), **kwargs)
    b = run_scenario(DATA, scenario, GreedyBaseline(), **kwargs)
    assert a == b
