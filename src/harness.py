"""Eval harness: run N seeded scenarios under a policy, report measured
outcomes. This is what turns the thesis into a number.

Fairness rules (enforced here, not by convention):
- Agents and baseline run the SAME scenarios (same seeds, same incidents).
- A fresh World + fresh Router per scenario run (no state leaks between runs).
- Metrics are distributions (mean / median / p95), never a single run.
"""
import json
import math
import os
import time

from .routing import Router
from .scenarios import build_fleet, generate_scenarios
from .sim import World


def run_scenario(router_path, scenario, policy, seed=None, with_drones=True,
                 fleet_kwargs=None, extra_events=None, flock=False,
                 hitl=False):
    """Run one scenario under a policy; return the measured metrics.

    `fleet_kwargs` -- passed to build_fleet (Day 4 drills: e.g.
    exclude_stations). `extra_events` -- Event objects injected through
    the world event bus alongside the scenario's incidents (Day 4 drills:
    e.g. a bridge closure at a fixed tick in every scenario). `flock` --
    flock mode on (both drones dispatched as one tasked group; default
    off, so existing callers reproduce the base thesis exactly). `hitl` --
    dispatcher-approval mode on (replans wait 2 ticks for approval;
    default off, so existing callers reproduce the base thesis exactly).
    Both default to the plain fleet / no extra events, so existing callers
    are unaffected."""
    router = Router(router_path)
    world = World(router, build_fleet(with_drones=with_drones,
                                      **(fleet_kwargs or {})),
                  seed=scenario.seed, flock_mode=flock, hitl=hitl)
    last_version = -1  # force a decide() pass on the first tick
    # Schedule the scenario's incidents as events at their ticks.
    from .sim import Event
    for spec in scenario.incidents:
        spec = dict(spec)
        tick = spec.pop("tick")
        world.inject(Event(tick, "incident", spec))
    for event in extra_events or []:
        world.inject(event)
    for _ in range(scenario.duration_ticks):
        if world.version != last_version:
            policy.decide(world)
            last_version = world.version
        world.step()
    # Let outstanding units finish: run until no active incidents or cap.
    extra = 0
    while world._active_incidents() and extra < 720:  # up to 60 extra sim-min
        if world.version != last_version:
            policy.decide(world)
            last_version = world.version
        world.step()
        extra += 1
    m = world.metrics()
    m["seed"] = scenario.seed
    m["policy"] = policy.name
    m["flock"] = flock
    m["hitl"] = hitl
    if hitl:
        # HITL counters live here, not in World.metrics(), so HITL-off
        # runs (and base replays) keep the exact metrics shape they had.
        m["hitl_queued"] = world.hitl_queued
        m["hitl_approved"] = world.hitl_approved
        m["hitl_dropped"] = world.hitl_dropped
    return m


def aggregate(runs):
    times = sorted(r for run in runs for r in [run["mean_response_s"]]
                   if r is not None)
    # Per-response pooling is impossible from per-run means; instead report
    # the distribution of run means plus overall coverage across runs.
    n_inc = sum(r["incidents"] for r in runs)
    responded = sum(r["responded"] for r in runs)
    covered_300 = sum(round(r["coverage_300s"] * r["incidents"]) if r["coverage_300s"] is not None else 0
                      for r in runs)
    covered_480 = sum(round(r["coverage_480s"] * r["incidents"]) if r["coverage_480s"] is not None else 0
                      for r in runs)
    means = sorted(r["mean_response_s"] for r in runs if r["mean_response_s"] is not None)
    p95s = sorted(r["p95_response_s"] for r in runs if r["p95_response_s"] is not None)
    return {
        "runs": len(runs),
        "incidents": n_inc,
        "responded": responded,
        "uncovered": sum(r["uncovered"] for r in runs),
        "mean_response_s": _mean(means),
        "median_run_mean_s": _median(means),
        "p95_of_run_p95_s": _percentile(p95s, 0.95) if p95s else None,
        "worst_run_mean_s": means[-1] if means else None,
        "coverage_300s": covered_300 / n_inc if n_inc else None,
        "coverage_480s": covered_480 / n_inc if n_inc else None,
        "policy": runs[0]["policy"] if runs else None,
    }


def compare(baseline_runs, agent_runs):
    b, a = aggregate(baseline_runs), aggregate(agent_runs)
    def pct(a_v, b_v):
        if a_v is None or b_v in (None, 0):
            return None
        return (b_v - a_v) / b_v * 100.0
    return {
        "baseline": b,
        "agents": a,
        "response_time_improvement_pct": pct(a["mean_response_s"], b["mean_response_s"]),
        "coverage_300s_improvement_pp": (
            (a["coverage_300s"] - b["coverage_300s"]) * 100
            if a["coverage_300s"] is not None and b["coverage_300s"] is not None else None),
        "coverage_480s_improvement_pp": (
            (a["coverage_480s"] - b["coverage_480s"]) * 100
            if a["coverage_480s"] is not None and b["coverage_480s"] is not None else None),
    }


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _median(xs):
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def _percentile(xs, q):
    if not xs:
        return None
    idx = math.ceil(q * len(xs)) - 1
    return xs[max(0, min(idx, len(xs) - 1))]


def per_seed_comparison(baseline_runs, agent_runs):
    """Per-seed win/tie/loss on run-mean response time. Runs are paired by
    seed; a seed counts as a tie when both run means are equal (including
    both None, i.e. nothing responded under either policy). Returns counts
    plus the per-seed deltas (baseline mean - agents mean) in seed order."""
    b = {r["seed"]: r["mean_response_s"] for r in baseline_runs}
    a = {r["seed"]: r["mean_response_s"] for r in agent_runs}
    better = tied = worse = 0
    deltas = []
    for seed in sorted(b):
        bv, av = b[seed], a.get(seed)
        if bv is None and av is None:
            tied += 1
            deltas.append({"seed": seed, "delta_s": 0.0, "outcome": "tied"})
        elif bv is None:
            # Baseline responded to nothing; agents responded: agents better.
            better += 1
            deltas.append({"seed": seed, "delta_s": None, "outcome": "better"})
        elif av is None:
            # Agents responded to nothing; baseline responded: agents worse.
            worse += 1
            deltas.append({"seed": seed, "delta_s": None, "outcome": "worse"})
        elif av < bv:
            better += 1
            deltas.append({"seed": seed, "delta_s": round(bv - av, 1),
                           "outcome": "better"})
        elif av > bv:
            worse += 1
            deltas.append({"seed": seed, "delta_s": round(bv - av, 1),
                           "outcome": "worse"})
        else:
            tied += 1
            deltas.append({"seed": seed, "delta_s": 0.0, "outcome": "tied"})
    return {"better": better, "tied": tied, "worse": worse, "deltas": deltas}


def run_eval(n=50, seed_start=0, policies=None, router_path=None,
             n_incidents=6, duration_min=30, out_path=None, with_drones=True,
             fleet_kwargs=None, extra_events=None, flock=False, hitl=False):
    router_path = router_path or os.path.join(
        os.path.dirname(__file__), "..", "data", "osm_downtown.json")
    scenarios = generate_scenarios(n, seed_start=seed_start,
                                   n_incidents=n_incidents,
                                   duration_min=duration_min)
    results = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
               "n_scenarios": n, "seed_start": seed_start,
               "n_incidents_per_scenario": n_incidents,
               "duration_min": duration_min,
               "with_drones": with_drones,
               "flock": flock,
               "hitl": hitl,
               "fleet_kwargs": fleet_kwargs or {},
               "extra_events": [{"kind": e.kind, "tick": e.tick}
                                for e in (extra_events or [])],
               "policies": {}}
    for policy in policies or []:
        runs = [run_scenario(router_path, sc, policy, with_drones=with_drones,
                             fleet_kwargs=fleet_kwargs,
                             extra_events=extra_events, flock=flock,
                             hitl=hitl)
                for sc in scenarios]
        results["policies"][policy.name] = {
            "aggregate": aggregate(runs),
            "runs": runs,
        }
    if out_path:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(results, fh, indent=2)
    return results
