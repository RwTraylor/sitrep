"""SITREP eval runner.

Usage:
    python run_eval.py --n 50 --seed-start 0 --out evals/day2-50.json
    python run_eval.py --n 5 --seed-start 0   (quick smoke run)
    python run_eval.py --n 50 --no-drones --out evals/baseline-nodrone-50.json
    python run_eval.py --n 50 --baseline-only
    python run_eval.py --n 50 --flock --out evals/flock-50.json
        (flock mode: both drones dispatched as one tasked group)

Runs the greedy baseline AND the coordinated agent team over the SAME
scenarios/seeds and prints the measured comparison -- the thesis number.
Exit code 0 only when the harness completed and wrote its output.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.agents import AgentTeam
from src.drills import DRILLS, run_drill
from src.harness import compare, per_seed_comparison, run_eval
from src.policies import GreedyBaseline


def _fmt(v, nd=1):
    return f"{v:.{nd}f}" if v is not None else "n/a"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--seed-start", type=int, default=0)
    ap.add_argument("--incidents", type=int, default=6)
    ap.add_argument("--duration-min", type=int, default=30)
    ap.add_argument("--out", default=None)
    ap.add_argument("--no-drones", action="store_true",
                    help="run the fleet without drones (Day 1 parity check)")
    ap.add_argument("--flock", action="store_true",
                    help="flock mode: Scout/baseline dispatch both drones "
                         "as one tasked group (default off -- base thesis "
                         "untouched)")
    ap.add_argument("--hitl", action="store_true",
                    help="dispatcher-approval mode: replans wait 2 ticks "
                         "(10 sim-seconds) for approval (default off for "
                         "evals -- base and flock evals reproduce exactly)")
    ap.add_argument("--baseline-only", action="store_true")
    ap.add_argument("--agents-only", action="store_true")
    ap.add_argument("--drill", choices=sorted(DRILLS), default=None,
                    help="Day 4 failure drill: degraded-condition eval "
                         "(station-closed | no-drones | bridge-out)")
    args = ap.parse_args()

    if args.drill:
        results = run_drill(args.drill, n=args.n,
                            seed_start=args.seed_start, out_path=args.out)
        print(f"drill: {args.drill} -- "
              f"{DRILLS[args.drill]['description']}")
    else:
        policies = []
        if not args.agents_only:
            policies.append(GreedyBaseline())
        if not args.baseline_only:
            policies.append(AgentTeam())

        results = run_eval(n=args.n, seed_start=args.seed_start,
                           policies=policies,
                           n_incidents=args.incidents,
                           duration_min=args.duration_min, out_path=args.out,
                           with_drones=not args.no_drones, flock=args.flock,
                           hitl=args.hitl)
    print(f"flock mode: {'ON' if args.flock else 'off'}")
    print(f"hitl mode: {'ON' if args.hitl else 'off'}")
    for name, data in results["policies"].items():
        a = data["aggregate"]
        print(f"policy: {name}")
        print(f"  scenarios: {a['runs']}  incidents: {a['incidents']}  "
              f"responded: {a['responded']}  uncovered: {a['uncovered']}")
        print(f"  mean response: {_fmt(a['mean_response_s'])}s  "
              f"median run mean: {_fmt(a['median_run_mean_s'])}s  "
              f"p95 of run p95: {_fmt(a['p95_of_run_p95_s'])}s  "
              f"worst run mean: {_fmt(a['worst_run_mean_s'])}s")
        print(f"  coverage <=300s: {a['coverage_300s']*100:.1f}%  "
              f"<=480s: {a['coverage_480s']*100:.1f}%")
        if args.hitl:
            q = sum(r.get("hitl_queued", 0) for r in data["runs"])
            ap_ = sum(r.get("hitl_approved", 0) for r in data["runs"])
            dr = sum(r.get("hitl_dropped", 0) for r in data["runs"])
            print(f"  hitl replans: queued {q}  approved {ap_}  "
                  f"dropped {dr}")
    if len(results["policies"]) == 2:
        runs_b = results["policies"][GreedyBaseline.name]["runs"]
        runs_a = results["policies"][AgentTeam.name]["runs"]
        c = compare(runs_b, runs_a)
        print("comparison (agents vs baseline):")
        print(f"  response time improvement: {_fmt(c['response_time_improvement_pct'])}%")
        print(f"  coverage <=300s improvement: {_fmt(c['coverage_300s_improvement_pp'])} pp")
        print(f"  coverage <=480s improvement: {_fmt(c['coverage_480s_improvement_pp'])} pp")
        psc = per_seed_comparison(runs_b, runs_a)
        print(f"  per-seed: agents better {psc['better']}, "
              f"tied {psc['tied']}, worse {psc['worse']}")
    if args.out:
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
