"""SITREP eval runner.

Usage:
    python run_eval.py --n 50 --seed-start 0 --out evals/baseline-50.json
    python run_eval.py --n 5 --seed-start 0   (quick smoke run)

Prints the measured outcome table to stdout. Exit code 0 only when the
harness completed and wrote its output.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.harness import run_eval
from src.policies import GreedyBaseline


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--seed-start", type=int, default=0)
    ap.add_argument("--incidents", type=int, default=6)
    ap.add_argument("--duration-min", type=int, default=30)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    results = run_eval(n=args.n, seed_start=args.seed_start,
                       policies=[GreedyBaseline()],
                       n_incidents=args.incidents,
                       duration_min=args.duration_min, out_path=args.out)
    for name, data in results["policies"].items():
        a = data["aggregate"]
        print(f"policy: {name}")
        print(f"  scenarios: {a['runs']}  incidents: {a['incidents']}  "
              f"responded: {a['responded']}  uncovered: {a['uncovered']}")
        print(f"  mean response: {a['mean_response_s']:.1f}s  "
              f"median run mean: {a['median_run_mean_s']:.1f}s  "
              f"p95 of run p95: {a['p95_of_run_p95_s']:.1f}s  "
              f"worst run mean: {a['worst_run_mean_s']:.1f}s")
        print(f"  coverage <=300s: {a['coverage_300s']*100:.1f}%  "
              f"<=480s: {a['coverage_480s']*100:.1f}%")
    if args.out:
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
