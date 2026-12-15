"""
Benchmark: how well does Saakshya Verify sort images into the right class?

Runs app/checks.analyse on every image in dataset/eval/<class>/ and compares
the app's verdict with the true class (the folder name).

    folder        true class
    real/         real
    screen/       screen
    ai/           ai
    ai_stripped/  ai        (AI images with all metadata removed)
    edited/       edited

    verdict                                  predicted class
    VERIFIED CAPTURE, UNVERIFIED             real
    AI-GENERATED, LIKELY AI-GENERATED        ai
    UNNATURAL FREQUENCY PATTERN              screen
    TAMPERED AFTER SIGNING, SUSPICIOUS       edited

Reports
  - confusion matrix, per-class precision / recall, overall accuracy
  - raw signal quality per layer, independent of thresholds:
      recapture score ROC-AUC    screen vs real (active method, and v1)
      ELA unevenness ROC-AUC     edited vs real
      AI-marker hit rate         ai vs ai_stripped
      Layer 5 P(AI) ROC-AUC      ai_stripped vs real
  - the worst errors per true class (top 3 each) with their scores

Writes out/benchmark_<YYYY-MM-DD_HHMM>.md and .json so runs can be compared.

Usage:
    python analysis/benchmark.py [--split dev|test|all] [--recapture v1|v2] [--threshold T] [--ai-threshold T] [--label name]
"""
import argparse
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
from checks import analyse, ELA_THRESHOLD, AI_PIXEL_THRESHOLD, recapture_method  # noqa: E402
sys.path.insert(0, str(ROOT / "analysis"))
from eval_split import in_split, split_of  # noqa: E402

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
WORST_PER_CLASS = 3
CLASSES = ["real", "screen", "ai", "edited"]
FOLDER_TRUTH = {"real": "real", "screen": "screen", "ai": "ai",
                "ai_stripped": "ai", "edited": "edited"}
VERDICT_CLASS = {
    "VERIFIED CAPTURE": "real", "UNVERIFIED": "real",
    "AI-GENERATED": "ai", "LIKELY AI-GENERATED": "ai",
    "UNNATURAL FREQUENCY PATTERN": "screen",
    "TAMPERED AFTER SIGNING": "edited", "SUSPICIOUS": "edited",
    "FORGED DOCUMENT": "edited",       # only with SAAKSHYA_AADHAAR=on
}


def roc_auc(pos, neg):
    """Probability that a random positive scores higher than a random negative
    (Mann-Whitney U; ties count half). None if either side is empty."""
    if not pos or not neg:
        return None
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def git_commit():
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout.strip()
    except Exception:
        return "unknown"


def run(eval_dir, threshold, ai_threshold=None, split="all", recapture=None):
    rows = []
    for folder, truth in FOLDER_TRUTH.items():
        d = eval_dir / folder
        if not d.is_dir():
            continue
        for p in sorted(x for x in d.iterdir()
                        if x.is_file() and x.suffix.lower() in IMAGE_EXT):
            if not in_split(f"{folder}/{p.name}", split):
                continue
            r = analyse(p.read_bytes(), threshold, ai_threshold, recapture)
            prov, meta = r["provenance"], r["metadata"]
            rows.append({
                "file": f"{folder}/{p.name}", "folder": folder, "true": truth,
                "split": split_of(f"{folder}/{p.name}"),
                "pred": VERDICT_CLASS[r["title"]], "verdict": r["title"],
                "moire": r["recapture"]["score"], "v1": r["recapture"]["v1_score"],
                "rthr": r["recapture"]["threshold"], "rmethod": r["recapture"]["method"],
                "ela": r["ela"]["unevenness"],
                "ai_marker": bool(meta["ai_hints"] or prov["ai_declared"]),
                "editor_marker": bool(meta["editor_hints"]),
                "has_manifest": prov["has_manifest"],
                "signer_category": prov.get("signer_category"),
                "prob_ai": (r.get("ai_pixels") or {}).get("prob_ai"),
            })
    return rows


def error_severity(r):
    """How badly wrong an error is, roughly in 'fraction of the threshold' units.
    Bigger = the signal pointed further the wrong way."""
    t, p = r["true"], r["pred"]
    if t == "screen":
        return (r["rthr"] - r["moire"]) / r["rthr"]
    if t == "edited":
        return (ELA_THRESHOLD - r["ela"]) / ELA_THRESHOLD
    if t == "real" and p == "screen":
        return (r["moire"] - r["rthr"]) / r["rthr"]
    if t == "real" and p == "edited":
        return (r["ela"] - ELA_THRESHOLD) / ELA_THRESHOLD
    if t == "ai":
        return 1.0      # nothing pointed to AI at all
    return 0.0


def summarise(rows):
    cm = {t: {p: 0 for p in CLASSES} for t in CLASSES}
    for r in rows:
        cm[r["true"]][r["pred"]] += 1
    per_class = {}
    for c in CLASSES:
        tp = cm[c][c]
        n_true = sum(cm[c].values())
        n_pred = sum(cm[t][c] for t in CLASSES)
        per_class[c] = {"n": n_true,
                        "precision": tp / n_pred if n_pred else None,
                        "recall": tp / n_true if n_true else None}
    correct = sum(cm[c][c] for c in CLASSES)

    by = lambda folder, key: [r[key] for r in rows if r["folder"] == folder]  # noqa: E731
    ai_hits, st_hits = by("ai", "ai_marker"), by("ai_stripped", "ai_marker")
    layers = {
        "moire_auc_screen_vs_real": roc_auc(by("screen", "moire"), by("real", "moire")),
        "v1_auc_screen_vs_real": roc_auc(by("screen", "v1"), by("real", "v1")),
        "ela_auc_edited_vs_real": roc_auc(
            [r["ela"] for r in rows if r["true"] == "edited"], by("real", "ela")),
        "ai_marker_hit_rate_ai": sum(ai_hits) / len(ai_hits) if ai_hits else None,
        "ai_marker_hit_rate_ai_stripped": sum(st_hits) / len(st_hits) if st_hits else None,
        "layer5_auc_ai_stripped_vs_real": roc_auc(
            [x for x in by("ai_stripped", "prob_ai") if x is not None],
            [x for x in by("real", "prob_ai") if x is not None]),
    }
    errors = [dict(r, severity=round(error_severity(r), 3))
              for r in rows if r["true"] != r["pred"]]
    errors.sort(key=lambda r: r["severity"], reverse=True)
    # top N per true class, so one class with many errors can't hide the others
    worst = {c: [e for e in errors if e["true"] == c][:WORST_PER_CLASS] for c in CLASSES}
    return {"confusion": cm, "per_class": per_class,
            "accuracy": correct / len(rows) if rows else None,
            "n": len(rows), "layers": layers, "worst_errors": worst,
            "errors_per_class": {c: sum(e["true"] == c for e in errors) for c in CLASSES}}


def fmt(x, pct=False):
    if x is None:
        return "n/a"
    return f"{x * 100:.1f}%" if pct else f"{x:.3f}"


def to_markdown(meta, s):
    L = [f"# Saakshya benchmark {meta['run']}", "",
         f"commit `{meta['commit']}` · split **{meta['split']}** · recapture {meta['recapture']} threshold {meta['threshold']} · "
         f"AI pixel threshold {meta['ai_threshold']} · ELA threshold {meta['ela_threshold']} · {s['n']} images", "",
         "Images per folder: " + ", ".join(f"{k} {v}" for k, v in meta["folders"].items()), "",
         f"**Overall accuracy: {fmt(s['accuracy'], True)}**", "",
         "## Confusion matrix (rows = true, columns = predicted)", "",
         "| true \\ pred | " + " | ".join(CLASSES) + " |",
         "| --- |" + " ---: |" * len(CLASSES)]
    for t in CLASSES:
        L.append(f"| {t} | " + " | ".join(str(s["confusion"][t][p]) for p in CLASSES) + " |")
    L += ["", "## Per class", "", "| class | n | precision | recall |", "| --- | ---: | ---: | ---: |"]
    for c in CLASSES:
        pc = s["per_class"][c]
        L.append(f"| {c} | {pc['n']} | {fmt(pc['precision'], True)} | {fmt(pc['recall'], True)} |")
    ly = s["layers"]
    L += ["", "## Layer signal quality (threshold-free)", "",
          "| layer | measure | value |", "| --- | --- | ---: |",
          f"| recapture ({meta['recapture']}, active) | score ROC-AUC, screen vs real | {fmt(ly['moire_auc_screen_vs_real'])} |",
          f"| recapture v1 (centre crop) | moire ROC-AUC, screen vs real | {fmt(ly.get('v1_auc_screen_vs_real'))} |",
          f"| tampering | ELA unevenness ROC-AUC, edited vs real | {fmt(ly['ela_auc_edited_vs_real'])} |",
          f"| AI markers | hit rate on ai/ | {fmt(ly['ai_marker_hit_rate_ai'], True)} |",
          f"| AI markers | hit rate on ai_stripped/ | {fmt(ly['ai_marker_hit_rate_ai_stripped'], True)} |",
          f"| AI pixels (layer 5) | P(AI) ROC-AUC, ai_stripped vs real | {fmt(ly.get('layer5_auc_ai_stripped_vs_real'))} |",
          "", "ROC-AUC 0.5 = no better than chance, 1.0 = perfect separation.", "",
          f"## Worst errors per true class (top {WORST_PER_CLASS} each)", ""]
    for c in CLASSES:
        errs = s["worst_errors"][c]
        L.append(f"**{c}** ({s['errors_per_class'][c]} errors)")
        L.append("")
        if not errs:
            L += ["None.", ""]
            continue
        L += ["| file | verdict | moire | ELA | AI marker | severity |",
              "| --- | --- | ---: | ---: | :---: | ---: |"]
        for e in errs:
            L.append(f"| {e['file']} | {e['verdict']} | {e['moire']} | "
                     f"{e['ela']} | {'yes' if e['ai_marker'] else 'no'} | {e['severity']} |")
        L.append("")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Benchmark Saakshya Verify on dataset/eval")
    ap.add_argument("--eval", default=str(ROOT / "dataset" / "eval"))
    ap.add_argument("--recapture", choices=["v1", "v2"], default=None,
                    help="recapture method (default: v2 if its model exists, or SAAKSHYA_RECAPTURE)")
    ap.add_argument("--threshold", type=float, default=None,
                    help="recapture threshold for that method (default: the one in checks.py)")
    ap.add_argument("--ai-threshold", type=float, default=AI_PIXEL_THRESHOLD,
                    help="Layer 5 threshold (default: the one in checks.py)")
    ap.add_argument("--split", choices=["dev", "test", "all"], default="all",
                    help="dataset/eval_split.json side to evaluate (default all)")
    ap.add_argument("--label", default="", help="added to the output file name")
    args = ap.parse_args()

    rows = run(Path(args.eval), args.threshold, args.ai_threshold, args.split, args.recapture)
    if not rows:
        sys.exit(f"no images found under {args.eval}")
    s = summarise(rows)
    now = datetime.now()
    meta = {"run": now.strftime("%Y-%m-%d %H:%M"), "commit": git_commit(),
            "recapture": recapture_method(args.recapture), "threshold": rows[0]["rthr"],
            "ai_threshold": args.ai_threshold, "split": args.split,
            "ela_threshold": ELA_THRESHOLD,
            "folders": {f: sum(r["folder"] == f for r in rows) for f in FOLDER_TRUTH}}
    md = to_markdown(meta, s)

    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    stem = out / (f"benchmark_{now.strftime('%Y-%m-%d_%H%M')}_{args.split}"
                  + (f"_{args.label}" if args.label else ""))
    stem.with_suffix(".md").write_text(md, encoding="utf-8")
    stem.with_suffix(".json").write_text(
        json.dumps({"meta": meta, "summary": s, "images": rows}, indent=2), encoding="utf-8")
    print(md)
    print(f"saved {stem}.md and {stem}.json")


if __name__ == "__main__":
    main()
