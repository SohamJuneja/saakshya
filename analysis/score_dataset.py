"""
Experiment 3: moire score on REAL phone photos.

Reads dataset/manifest.csv (written by dataset/ingest.py), scores every
accepted photo, and reports how well the score separates real scenes from
photos of screens.

Usage:
    python dataset/ingest.py dataset/raw
    python analysis/score_dataset.py [dataset/raw]

Writes out/real_scores.csv and out/real_histogram.png
"""
import csv
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from moire import moire_score  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "out"
OUT.mkdir(exist_ok=True)
folder = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dataset" / "raw"
manifest = ROOT / "dataset" / "manifest.csv"

rows = [r for r in csv.DictReader(open(manifest, newline="")) if r["status"] == "ok"]
if not rows:
    sys.exit("No accepted photos in dataset/manifest.csv. Run dataset/ingest.py first.")

for r in rows:
    r["score"] = round(moire_score(str(folder / r["file"]))[0], 3)
with open(OUT / "real_scores.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)

real = np.array([r["score"] for r in rows if r["label"] == "real"])
scr = np.array([r["score"] for r in rows if r["label"] == "screen"])
for name, arr in (("real", real), ("screen", scr)):
    if len(arr):
        print(f"{name:<7} n={len(arr):3d}  min {arr.min():.2f}  mean {arr.mean():.2f}  max {arr.max():.2f}")

by = defaultdict(list)
for r in rows:
    by[("phone", r["phone"])].append(r["score"])
    by[("screen", r["screen"])].append(r["score"])
print("\nmean score by phone / screen type:")
for (kind, key), v in sorted(by.items()):
    print(f"  {kind:<7}{key:<14}{np.mean(v):.2f}  (n={len(v)})")

if len(real) and len(scr):
    cands = np.unique(np.concatenate([real, scr]))
    best = max(cands, key=lambda t: ((real < t).sum() + (scr >= t).sum()))
    acc = ((real < best).sum() + (scr >= best).sum()) / (len(real) + len(scr))
    print(f"\nbest threshold {best:.2f}: accuracy {acc*100:.1f}%  "
          f"(false alarms: {(real >= best).sum()}, missed screens: {(scr < best).sum()})")
    print(f"at the simulated threshold 5.30: accuracy "
          f"{((real < 5.3).sum() + (scr >= 5.3).sum()) / (len(real) + len(scr)) * 100:.1f}%")

    pairs = defaultdict(dict)
    for r in rows:
        pairs[(r["phone"], r["scene"], r["idx"])].setdefault(r["label"], []).append(r["score"])
    done = [(p["real"][0], s) for p in pairs.values() if "real" in p and "screen" in p
            for s in p["screen"]]
    if done:
        higher = sum(s > rl for rl, s in done)
        print(f"paired check: screen photo scored higher than its real photo in {higher} of {len(done)} pairs")

print("\nhighest-scoring real photos (possible false alarms):")
for r in sorted([r for r in rows if r["label"] == "real"], key=lambda r: -r["score"])[:5]:
    print(f"   {r['score']:.2f}  {r['file']}")
print("lowest-scoring screen photos (possible misses):")
for r in sorted([r for r in rows if r["label"] == "screen"], key=lambda r: r["score"])[:5]:
    print(f"   {r['score']:.2f}  {r['file']}")

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
fig, ax = plt.subplots(figsize=(7.5, 3.6))
allv = np.concatenate([real, scr]) if len(real) and len(scr) else (real if len(real) else scr)
bins = np.linspace(0, allv.max() + 0.5, 25)
if len(real):
    ax.hist(real, bins, alpha=0.75, color="#3B7DD8", label=f"Real photos (n={len(real)})")
if len(scr):
    ax.hist(scr, bins, alpha=0.75, color="#D9662B", label=f"Photos of screens (n={len(scr)})")
ax.set_xlabel("Moire score")
ax.set_ylabel("Number of photos")
ax.spines[["top", "right"]].set_visible(False)
ax.legend(frameon=False, fontsize=9, loc="upper left")
fig.tight_layout()
fig.savefig(OUT / "real_histogram.png", dpi=130)
print(f"\nsaved {OUT / 'real_scores.csv'} and {OUT / 'real_histogram.png'}")
