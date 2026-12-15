"""
Picks detection thresholds from a benchmark run on the DEV split.

Rule (for each score where "flag if score >= threshold"):
    the lowest threshold, rounded UP to 2 decimals, that gives at most
    MAX_FALSE_ALARMS flags on dev real/ photos
    = smallest 2-decimal value strictly above the (MAX_FALSE_ALARMS+1)-th
      highest dev real score.

Usage:
    python analysis/benchmark.py --split dev --label scores
    python analysis/pick_thresholds.py out/benchmark_<...>_dev_scores.json [--key moire --key prob_ai]
"""
import argparse
import json
import math
import sys

MAX_FALSE_ALARMS = 1


def pick(real_scores, max_fa=MAX_FALSE_ALARMS):
    s = sorted((x for x in real_scores if x is not None), reverse=True)
    if len(s) <= max_fa:
        return None
    above = s[max_fa]                                  # (max_fa+1)-th highest must NOT be flagged
    t = math.ceil(above * 100) / 100
    if t <= above:
        t = round(t + 0.01, 2)
    return t


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("run_json")
    ap.add_argument("--key", action="append", default=None,
                    help="per-image score key in the benchmark JSON (default: moire, prob_ai)")
    args = ap.parse_args()
    d = json.load(open(args.run_json))
    if d["meta"].get("split") != "dev":
        sys.exit(f"refusing: this run is split '{d['meta'].get('split')}', thresholds must come from dev")
    real = [r for r in d["images"] if r["folder"] == "real"]
    for key in args.key or ["moire", "prob_ai"]:
        vals = [r.get(key) for r in real]
        t = pick(vals)
        fa = sum(v is not None and v >= t for v in vals) if t is not None else None
        top = sorted((v for v in vals if v is not None), reverse=True)[:3]
        print(f"{key:10} dev real n={len(vals)}  top scores {top}  -> threshold {t}  "
              f"(flags {fa} dev real photo(s))")


if __name__ == "__main__":
    main()
