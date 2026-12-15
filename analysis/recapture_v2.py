"""
Screen-recapture detector v2.

v1 (analysis/moire.py) scores one 512 px centre crop. v2 looks wider and at
more kinds of evidence:

  lum_s1   moire peak score on a 3x3 grid of 512 px tiles at native resolution,
           score = mean of the 3 strongest tiles
  lum_s2   the same on the image downscaled to 1/2
  lum_s4   the same on the image downscaled to 1/4 (the screen grid frequency
           depends on shooting distance, so a different scale may show it)
  chroma   the same tile scan on the R-B chroma channel: RGB sub-pixel
           stripes leave colour fringes that luminance hides
  rows     row banding: FFT of the row-mean brightness (stored orientation =
           sensor readout), peak strength in noise units; backlight flicker
           under a rolling shutter makes horizontal bands

Features are log1p-transformed, standardised and combined with a logistic
regression trained on the DEV split only (real vs screen). The model is
stored as plain numbers in app/recapture_v2_model.json (no pickle), so the
app needs only numpy at run time.

Usage:
    python analysis/recapture_v2.py train      # dev: fit + LOO threshold -> app/recapture_v2_model.json
    python analysis/recapture_v2.py compare    # test: v1 vs v2 table -> out/recapture_v2_<ts>.md
"""
import argparse
import json
import math
import sys
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))
from moire import BAND, moire_score  # noqa: E402

MODEL_FILE = ROOT / "app" / "recapture_v2_model.json"
FEATURES = ["lum_s1", "lum_s2", "lum_s4", "chroma", "rows"]
TILE = 512
GRID = 3
TOP_K = 3
MAX_FALSE_ALARMS = 1


# ------------------------------------------------------------ tile peak score
@lru_cache(maxsize=8)
def _radial_index(h, w):
    """Sort order and bin boundaries for a fast radial median of an h x w spectrum."""
    yy, xx = np.indices((h, w))
    r = np.hypot(yy - h / 2, xx - w / 2) / (min(h, w) / 2)
    rbin = np.round(r * 200).astype(int).ravel()
    order = np.argsort(rbin, kind="stable")
    bounds = np.flatnonzero(np.diff(rbin[order])) + 1
    band = ((r >= BAND[0]) & (r <= BAND[1])).ravel()
    win = np.outer(np.hanning(h), np.hanning(w))
    return order, bounds, rbin, band, win


def peak_score(a):
    """v1's measure on any 2-D array: strongest residual spectrum peaks in noise units."""
    h, w = a.shape
    order, bounds, rbin, band, win = _radial_index(h, w)
    g = a - a.mean()
    spec = np.log1p(np.abs(np.fft.fftshift(np.fft.fft2(g * win)))).ravel()
    sorted_vals = spec[order]
    seg_medians = np.array([np.median(s) for s in np.split(sorted_vals, bounds)])
    bin_ids = rbin[order][np.r_[0, bounds]]
    med = np.zeros(rbin.max() + 1)
    med[bin_ids] = seg_medians
    vals = (spec - med[rbin])[band]
    noise = np.median(np.abs(vals - np.median(vals))) * 1.4826 + 1e-9
    return float(np.mean(np.sort(vals)[-20:]) / noise)


def tile_scan(a, tile=TILE, grid=GRID, top_k=TOP_K):
    """Mean of the top_k tile scores on a grid x grid set of (possibly overlapping) tiles."""
    h, w = a.shape
    t = min(tile, h, w)
    ys = np.linspace(0, h - t, grid).astype(int)
    xs = np.linspace(0, w - t, grid).astype(int)
    scores = sorted((peak_score(a[y:y + t, x:x + t]) for y in ys for x in xs), reverse=True)
    return float(np.mean(scores[:top_k]))


def row_banding(gray):
    """Peak strength of periodic row-to-row brightness changes, in noise units."""
    rows = gray.mean(axis=1)
    k = 51
    smooth = np.convolve(np.pad(rows, k // 2, mode="edge"), np.ones(k) / k, mode="valid")
    d = (rows - smooth) * np.hanning(len(rows))
    mag = np.abs(np.fft.rfft(d))[5:]                 # drop the slowest trends
    noise = np.median(np.abs(mag - np.median(mag))) * 1.4826 + 1e-9
    return float((np.mean(np.sort(mag)[-3:]) - np.median(mag)) / noise)


def features(img):
    """img: PIL image in STORED orientation (no EXIF rotate). Returns dict of FEATURES."""
    rgb = np.asarray(img.convert("RGB"), dtype=np.float64)
    gray = rgb @ np.array([0.299, 0.587, 0.114])
    h, w = gray.shape
    pil_gray = Image.fromarray(np.clip(gray, 0, 255).astype(np.uint8))
    half = np.asarray(pil_gray.resize((max(1, w // 2), max(1, h // 2)), Image.BOX), dtype=np.float64)
    quarter = np.asarray(pil_gray.resize((max(1, w // 4), max(1, h // 4)), Image.BOX), dtype=np.float64)
    return {"lum_s1": tile_scan(gray), "lum_s2": tile_scan(half), "lum_s4": tile_scan(quarter),
            "chroma": tile_scan(rgb[..., 0] - rgb[..., 2]), "rows": row_banding(gray)}


# ------------------------------------------------------------------ model
def _matrix(feats, names=FEATURES):
    return np.log1p(np.array([[max(f[n], 0.0) for n in names] for f in feats]))


def load_model(path=MODEL_FILE):
    return json.loads(Path(path).read_text()) if Path(path).exists() else None


def predict(model, feat):
    x = _matrix([feat], model["features"])[0]
    z = (x - np.array(model["mean"])) / np.array(model["scale"])
    logit = float(z @ np.array(model["coef"]) + model["intercept"])
    return 1.0 / (1.0 + math.exp(-logit))


def _fit(X, y):
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    sc = StandardScaler().fit(X)
    lr = LogisticRegression(alpha=1.0, class_weight="balanced", max_iter=1000).fit(sc.transform(X), y)
    return sc, lr


# --------------------------------------------------------------- evaluation
def roc_auc(pos, neg):
    return sum((p > n) + 0.5 * (p == n) for p in pos for n in neg) / (len(pos) * len(neg))


def recall_at_fa(pos, neg, max_fa):
    """Screens caught when the threshold allows at most max_fa false alarms on real."""
    s = sorted(neg, reverse=True)
    t = s[max_fa] if len(s) > max_fa else -math.inf
    return sum(p > t for p in pos) / len(pos)


def pick_threshold(real_probs, max_fa=MAX_FALSE_ALARMS):
    s = sorted(real_probs, reverse=True)
    above = s[max_fa]
    t = math.ceil(above * 100) / 100
    return round(t + 0.01, 2) if t <= above else t


def collect(split):
    from eval_split import in_split
    rows = []
    for folder, label in (("real", 0), ("screen", 1)):
        for p in sorted((ROOT / "dataset" / "eval" / folder).glob("*.jpg")):
            rel = f"{folder}/{p.name}"
            if not in_split(rel, split):
                continue
            img = Image.open(p)
            img.load()
            f = features(img)
            f["v1"] = moire_score(img)[0]
            rows.append({"file": rel, "label": label, **f})
            print(f"  {rel:46} " + "  ".join(f"{k} {f[k]:6.2f}" for k in FEATURES + ["v1"]), flush=True)
    return rows


def cmd_train(_args):
    print("computing features on DEV ...")
    rows = collect("dev")
    X, y = _matrix(rows), np.array([r["label"] for r in rows])
    # leave-one-out probabilities on dev, so the threshold is not picked on in-sample fits
    loo = []
    for i in range(len(rows)):
        m = np.arange(len(rows)) != i
        sc, lr = _fit(X[m], y[m])
        loo.append(float(lr.predict_proba(sc.transform(X[i:i + 1]))[0, 1]))
    thr = pick_threshold([p for p, r in zip(loo, rows) if r["label"] == 0])
    sc, lr = _fit(X, y)
    model = {"version": 2, "features": FEATURES, "transform": "log1p",
             "mean": sc.mean_.round(6).tolist(), "scale": sc.scale_.round(6).tolist(),
             "coef": lr.coef_[0].round(6).tolist(), "intercept": round(float(lr.intercept_[0]), 6),
             "threshold": thr,
             "threshold_rule": "lowest value (2 decimals, rounded up) with at most 1 false alarm on dev "
                               "real photos, using leave-one-out dev probabilities",
             "trained_on": f"dev split of dataset/eval_split.json: {int((y == 0).sum())} real, "
                           f"{int((y == 1).sum())} screen (Galaxy S25 Ultra, laptop LCD)",
             "trained": datetime.now().strftime("%Y-%m-%d")}
    MODEL_FILE.write_text(json.dumps(model, indent=2) + "\n")
    print(f"dev LOO AUC {roc_auc([p for p, r in zip(loo, rows) if r['label']], [p for p, r in zip(loo, rows) if not r['label']]):.3f}"
          f" | threshold {thr} | coef " + ", ".join(f"{n} {c:+.2f}" for n, c in zip(FEATURES, model["coef"])))
    print(f"wrote {MODEL_FILE.relative_to(ROOT)}")
    (ROOT / "out").mkdir(exist_ok=True)
    (ROOT / "out" / "recapture_v2_dev_features.json").write_text(json.dumps({"rows": rows, "loo": loo}, indent=2))


def cmd_compare(args):
    model = load_model()
    if model is None:
        sys.exit("no model: run 'train' first")
    print(f"computing features on {args.split.upper()} ...")
    rows = collect(args.split)
    for r in rows:
        r["v2"] = predict(model, r)
    real = [r for r in rows if r["label"] == 0]
    scr = [r for r in rows if r["label"] == 1]
    sys.path.insert(0, str(ROOT / "app"))
    from checks import V1_THRESHOLD
    t1, t2 = V1_THRESHOLD, model["threshold"]

    def line(name, key, thr):
        pos, neg = [r[key] for r in scr], [r[key] for r in real]
        at = (f"{sum(p >= thr for p in pos)}/{len(pos)} caught, {sum(n >= thr for n in neg)}/{len(neg)} false alarms"
              if thr is not None else "-")
        return (f"| {name} | {roc_auc(pos, neg):.3f} | {recall_at_fa(pos, neg, 0) * 100:.0f}% | "
                f"{recall_at_fa(pos, neg, 1) * 100:.0f}% | {at} |")

    now = datetime.now()
    L = [f"# Recapture v1 vs v2 on the {args.split.upper()} split ({now:%Y-%m-%d %H:%M})", "",
         f"{len(real)} real vs {len(scr)} screen photos (Galaxy S25 Ultra, laptop LCD). "
         "v2 was trained and its threshold picked on the dev split only.", "",
         "| detector | ROC-AUC | recall @ 0 FA on real | recall @ 1 FA on real | at the deployed threshold |",
         "| --- | ---: | ---: | ---: | --- |",
         line(f"v1 (centre 512 px crop, thr {t1})", "v1", t1),
         line(f"v2 (logistic regression, thr {t2})", "v2", t2), "",
         "Recall @ k FA: threshold set just above the (k+1)-th highest real score on THIS split (oracle, threshold-free comparison).", "",
         "## Per-feature ROC-AUC (screen vs real)", "",
         f"| feature | {args.split} AUC | dev AUC | coefficient (standardised log1p) |", "| --- | ---: | ---: | ---: |"]
    dev = json.loads((ROOT / "out" / "recapture_v2_dev_features.json").read_text())["rows"] \
        if (ROOT / "out" / "recapture_v2_dev_features.json").exists() else []
    coef = dict(zip(model["features"], model["coef"]))
    for k in ["v1"] + FEATURES:
        ta = roc_auc([r[k] for r in scr], [r[k] for r in real])
        da = roc_auc([r[k] for r in dev if r["label"]], [r[k] for r in dev if not r["label"]]) if dev else float("nan")
        L.append(f"| {k} | {ta:.3f} | {da:.3f} | {coef[k]:+.2f} |" if k in coef else f"| {k} | {ta:.3f} | {da:.3f} | (v1 baseline) |")
    L += ["", "## Per image", "", "| file | label | v1 | v2 P(screen) | " + " | ".join(FEATURES) + " |",
          "| --- | --- | ---: | ---: | " + " ---: |" * len(FEATURES)]
    for r in sorted(rows, key=lambda r: (r["label"], -r["v2"])):
        L.append(f"| {r['file']} | {'screen' if r['label'] else 'real'} | {r['v1']:.2f} | {r['v2']:.3f} | "
                 + " | ".join(f"{r[k]:.2f}" for k in FEATURES) + " |")
    md = "\n".join(L) + "\n"
    out = ROOT / "out" / f"recapture_v2_{now:%Y-%m-%d_%H%M}_{args.split}.md"
    out.write_text(md, encoding="utf-8")
    print("\n" + md)
    print(f"saved {out}")


def main():
    ap = argparse.ArgumentParser(description="Recapture detector v2: train on dev, compare on test")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("train")
    c = sub.add_parser("compare")
    c.add_argument("--split", choices=["dev", "test"], default="test")
    args = ap.parse_args()
    {"train": cmd_train, "compare": cmd_compare}[args.cmd](args)


if __name__ == "__main__":
    main()
