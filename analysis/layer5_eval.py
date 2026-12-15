"""
Layer 5 candidates: which pretrained "AI-generated vs real" image classifier
works best on OUR images?

Positives: dataset/eval/ai_stripped/  AI images with all metadata removed,
           so only the pixels can give them away.
Negatives: dataset/eval/real/ + screen/ + edited/  (all camera-origin)

For each model it reports
  - ROC-AUC (ai_stripped vs all negatives)
  - TPR at zero false alarms on real/ (threshold = highest score on real/)
  - TPR at 10% false positive rate over all negatives
  - false alarms on screen/ and edited/ at the zero-false-alarm threshold
  - per-generator recall at the zero-false-alarm threshold (filename prefix)
  - seconds per image on CPU, parameter count and size

CAVEAT: the set is small and the zero-false-alarm threshold is picked on the
same images it is scored on, so the best model's numbers are optimistic.

Needs requirements-ml.txt (torch CPU + transformers). Model weights are
downloaded to the Hugging Face cache, never into the repo.

Usage:
    python analysis/layer5_eval.py [--models id1 id2 ...] [--max-side 1024] [--split dev|test|all]
"""
import argparse
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))
from eval_split import in_split  # noqa: E402
EVAL = ROOT / "dataset" / "eval"
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}
NEG_FOLDERS = ("real", "screen", "edited")

# (Hugging Face id, licence, what the model card says it was trained on)
CANDIDATES = [
    ("Ateeqq/ai-vs-human-image-detector", "apache-2.0",
     "SigLIP fine-tune, 60k AI + 60k human images (2025)"),
    ("haywoodsloan/ai-image-detector-deploy", "apache-2.0",
     "SwinV2 AutoTrain, artificial vs real (2024-11)"),
    ("Organika/sdxl-detector", "cc-by-nc-3.0",
     "Swin, Wikimedia vs SDXL image pairs (2023-12)"),
    ("Smogy/SMOGY-Ai-images-detector", "cc-by-nc-4.0",
     "Swin from sdxl-detector, + reddit/kaggle AI images incl. DALL-E, Imagen, SDXL (2024-12)"),
    ("prithivMLmods/AIorNot-SigLIP2", "apache-2.0",
     "SigLIP2-base fine-tune, AI vs real (2025-05)"),
]
AI_LABELS = {"ai", "artificial", "fake", "ai-generated", "ai_generated", "generated"}


def generator_of(name):
    stem = Path(name).stem.lower().replace("_stripped", "")
    if stem == "ai_generated_sd" or stem.startswith("sd"):
        return "sd"
    m = re.match(r"[a-z]+", stem)
    return m.group(0) if m else "other"


def load_images(max_side, split="all"):
    """Every eval image once, EXIF-rotated, RGB, longest side <= max_side.
    Models resize to 224-384 px anyway; this keeps 9 MB PNGs fast."""
    items = []
    for folder in ("ai_stripped",) + NEG_FOLDERS:
        for p in sorted(x for x in (EVAL / folder).iterdir()
                        if x.is_file() and x.suffix.lower() in IMAGE_EXT):
            if not in_split(f"{folder}/{p.name}", split):
                continue
            with Image.open(p) as im:
                img = ImageOps.exif_transpose(im).convert("RGB")
            img.thumbnail((max_side, max_side), Image.LANCZOS)
            items.append({"file": f"{folder}/{p.name}", "folder": folder,
                          "positive": folder == "ai_stripped",
                          "generator": generator_of(p.name), "img": img})
    return items


def ai_index(model):
    for i, lab in model.config.id2label.items():
        if str(lab).lower() in AI_LABELS:
            return int(i)
    raise ValueError(f"no AI label in {model.config.id2label}")


def score_model(model_id, items):
    import torch
    from transformers import AutoImageProcessor, AutoModelForImageClassification
    proc = AutoImageProcessor.from_pretrained(model_id)
    model = AutoModelForImageClassification.from_pretrained(model_id, use_safetensors=True).eval()
    idx = ai_index(model)
    n_params = sum(p.numel() for p in model.parameters())
    size_mb = sum(p.numel() * p.element_size() for p in model.parameters()) / 1e6
    with torch.no_grad():                                   # warm-up, not timed
        model(**proc(images=items[0]["img"], return_tensors="pt"))
        probs, t0 = [], time.perf_counter()
        for it in items:
            logits = model(**proc(images=it["img"], return_tensors="pt")).logits
            probs.append(float(torch.softmax(logits, -1)[0, idx]))
        sec = (time.perf_counter() - t0) / len(items)
    return {"model": model_id, "ai_label": model.config.id2label[idx],
            "params_m": round(n_params / 1e6, 1), "size_mb": round(size_mb),
            "sec_per_image": round(sec, 3), "probs": probs}


def roc_auc(pos, neg):
    wins = sum((p > n) + 0.5 * (p == n) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def metrics(res, items):
    pr = np.array(res["probs"])
    pos_m = np.array([it["positive"] for it in items])
    fold = np.array([it["folder"] for it in items])
    pos, neg = pr[pos_m], pr[~pos_m]
    t0 = pr[fold == "real"].max()                     # zero false alarms on real/
    k = int(np.floor(0.10 * len(neg)))                # 10% FPR over all negatives
    t10 = np.sort(neg)[::-1][k]
    gens = sorted({it["generator"] for it in items if it["positive"]})
    per_gen = {}
    for g in gens:
        sel = np.array([it["positive"] and it["generator"] == g for it in items])
        per_gen[g] = f"{int((pr[sel] > t0).sum())}/{int(sel.sum())}"
    return {"auc": roc_auc(pos.tolist(), neg.tolist()),
            "thr_zero_fa_real": float(t0), "tpr_zero_fa_real": float((pos > t0).mean()),
            "fa_screen_at_t0": f"{int((pr[fold == 'screen'] > t0).sum())}/{int((fold == 'screen').sum())}",
            "fa_edited_at_t0": f"{int((pr[fold == 'edited'] > t0).sum())}/{int((fold == 'edited').sum())}",
            "thr_10fpr": float(t10), "tpr_10fpr": float((pos > t10).mean()),
            "fpr_at_t10": float((neg > t10).mean()), "per_generator": per_gen}


def main():
    ap = argparse.ArgumentParser(description="Compare AI-image classifiers on dataset/eval")
    ap.add_argument("--models", nargs="*", default=[c[0] for c in CANDIDATES])
    ap.add_argument("--max-side", type=int, default=1024)
    ap.add_argument("--split", choices=["dev", "test", "all"], default="all")
    args = ap.parse_args()
    meta = {c[0]: c for c in CANDIDATES}

    items = load_images(args.max_side, args.split)
    n_pos = sum(it["positive"] for it in items)
    counts = {f: sum(it["folder"] == f for it in items) for f in ("ai_stripped",) + NEG_FOLDERS}
    print(f"loaded {len(items)} images: {counts}")
    results = []
    for mid in args.models:
        print(f"scoring {mid} ...", flush=True)
        try:
            res = score_model(mid, items)
        except Exception as e:
            print(f"   FAILED to load/run: {type(e).__name__}: {str(e)[:200]}")
            results.append({"model": mid, "error": f"{type(e).__name__}: {str(e)[:200]}"})
            continue
        res.update(metrics(res, items))
        print(f"   AUC {res['auc']:.3f}  TPR@0FA(real) {res['tpr_zero_fa_real']:.2f}  "
              f"TPR@10%FPR {res['tpr_10fpr']:.2f}  {res['sec_per_image']}s/img")
        results.append(res)

    ok = sorted((r for r in results if "error" not in r),
                key=lambda r: (r["auc"], r["tpr_zero_fa_real"]), reverse=True)
    gens = sorted({it["generator"] for it in items if it["positive"]})
    now = datetime.now()
    L = [f"# Layer 5 candidates: AI-image classifiers ({now:%Y-%m-%d %H:%M}, split: {args.split})", "",
         f"Positives: ai_stripped/ ({n_pos}, metadata removed). Negatives: "
         + ", ".join(f"{f}/ ({counts[f]})" for f in NEG_FOLDERS) + ". "
         f"Images downscaled to max {args.max_side}px before each model's own processor.", "",
         "> **Caveat:** small set (" + str(len(items)) + " images, one phone, five generators). "
         "The zero-false-alarm threshold is chosen on the same images it is scored on, "
         "so the winner's numbers are optimistic. Treat this as a ranking, not a final accuracy.", "",
         "| model | licence | ROC-AUC | TPR @ 0 FA on real/ (thr) | FA screen / edited at that thr "
         "| TPR @ 10% FPR | " + " | ".join(gens) + " | s/img (CPU) | params / size |",
         "| --- | --- | ---: | ---: | ---: | ---: | " + " ---: |" * len(gens) + " ---: | ---: |"]
    for r in ok:
        L.append(f"| `{r['model']}` | {meta.get(r['model'], ('', '?'))[1]} | {r['auc']:.3f} | "
                 f"{r['tpr_zero_fa_real'] * 100:.0f}% ({r['thr_zero_fa_real']:.3f}) | "
                 f"{r['fa_screen_at_t0']} / {r['fa_edited_at_t0']} | "
                 f"{r['tpr_10fpr'] * 100:.0f}% | "
                 + " | ".join(r["per_generator"].get(g, "-") for g in gens)
                 + f" | {r['sec_per_image']} | {r['params_m']}M / {r['size_mb']} MB |")
    for r in results:
        if "error" in r:
            L.append(f"| `{r['model']}` | failed: {r['error']} |")
    L += ["", "Per-generator columns: AI images caught at the zero-false-alarm threshold.", "",
          "Training data per model card:", ""]
    L += [f"- `{c[0]}`: {c[2]}" for c in CANDIDATES if c[0] in args.models]
    md = "\n".join(L) + "\n"

    out = ROOT / "out"
    out.mkdir(exist_ok=True)
    stem = out / f"layer5_eval_{now:%Y-%m-%d_%H%M}_{args.split}"
    stem.with_suffix(".md").write_text(md, encoding="utf-8")
    per_image = [{"file": it["file"], "folder": it["folder"], "generator": it["generator"],
                  **{r["model"]: round(r["probs"][i], 4) for r in ok}}
                 for i, it in enumerate(items)]
    stem.with_suffix(".json").write_text(json.dumps(
        {"results": [{k: v for k, v in r.items() if k != "probs"} for r in results],
         "images": per_image}, indent=2), encoding="utf-8")
    print("\n" + md)
    print(f"saved {stem}.md and {stem}.json")


if __name__ == "__main__":
    sys.exit(main())
