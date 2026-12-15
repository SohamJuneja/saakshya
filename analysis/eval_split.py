"""
Fixed dev/test split of dataset/eval/ (seed 42), stored in dataset/eval_split.json.

Rules, so nothing leaks between dev and test:
  - real/ and screen/ photos of the same scene form one PAIR GROUP and go to
    the same side (s25ultrasj_*_oldNN_* <-> pair "oldNN"; r20_NN <-> s20_NN).
    Groups are shuffled and split 50/50, so each class is split ~50/50.
  - edited/gen_<stem>_<kind>.jpg follows real/<stem>.jpg (its source photo).
    Hand-made edits (no gen_ prefix) are their own groups, split 50/50.
  - ai/ originals are split 50/50 within each generator (filename prefix),
    so every generator with 2+ images appears on both sides.
  - ai_stripped/<stem>_stripped.png follows ai/<stem>.*.

The JSON holds filenames only (no image data), so it is safe to commit.

Usage:
    python analysis/eval_split.py            # (re)write dataset/eval_split.json
    python analysis/eval_split.py --show     # print counts per split and class
"""
import argparse
import json
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "dataset" / "eval"
SPLIT_FILE = ROOT / "dataset" / "eval_split.json"
SEED = 42
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp"}


def _images(folder):
    d = EVAL / folder
    return sorted(p.name for p in d.iterdir()
                  if p.is_file() and p.suffix.lower() in IMAGE_EXT) if d.is_dir() else []


def pair_key(name):
    m = re.search(r"_(old\d+)_", name)
    if m:
        return "pair:" + m.group(1)
    m = re.match(r"[rs](20_\d+)\.", name)
    if m:
        return "pair:" + m.group(1)
    return "single:" + name


def generator_of(name):
    stem = Path(name).stem.lower().replace("_stripped", "")
    if stem == "ai_generated_sd" or stem.startswith("sd"):
        return "sd"
    m = re.match(r"[a-z]+", stem)
    return m.group(0) if m else "other"


def halves(items, rng):
    """Shuffle, then alternate dev/test so odd counts differ by at most one."""
    items = list(items)
    rng.shuffle(items)
    return {it: ("dev" if i % 2 == 0 else "test") for i, it in enumerate(items)}


def make_split():
    rng = random.Random(SEED)
    files = {}
    groups = defaultdict(list)
    for folder in ("real", "screen"):
        for n in _images(folder):
            groups[pair_key(n)].append(f"{folder}/{n}")
    for g, side in halves(sorted(groups), rng).items():
        for f in groups[g]:
            files[f] = side
    hand_edits = [n for n in _images("edited") if not n.startswith("gen_")]
    for n, side in halves(hand_edits, rng).items():
        files[f"edited/{n}"] = side
    by_gen = defaultdict(list)
    for n in _images("ai"):
        by_gen[generator_of(n)].append(n)
    ordered = []                                    # each generator shuffled, kept together
    for gen in sorted(by_gen):
        g = sorted(by_gen[gen])
        rng.shuffle(g)
        ordered += g
    for i, n in enumerate(ordered):                 # alternate ACROSS generators: 50/50 overall
        files[f"ai/{n}"] = "dev" if i % 2 == 0 else "test"
    return {"seed": SEED,
            "rules": {"edited/gen_<stem>_<kind>.jpg": "same side as real/<stem>.jpg",
                      "ai_stripped/<stem>_stripped.png": "same side as ai/<stem>.*",
                      "real/ + screen/": "pairs of the same scene stay together"},
            "files": dict(sorted(files.items()))}


_cache = {}


def load_split():
    if "split" not in _cache:
        _cache["split"] = json.loads(SPLIT_FILE.read_text()) if SPLIT_FILE.exists() else None
    return _cache["split"]


def split_of(relpath):
    """'dev', 'test' or None (not in the split) for a path like 'edited/gen_x_blur.jpg'."""
    sp = load_split()
    if sp is None:
        return None
    files = sp["files"]
    folder, name = relpath.split("/", 1)
    if folder == "edited" and name.startswith("gen_"):
        m = re.match(r"gen_(.+)_(splice|copymove|blur|bright)\.jpg$", name)
        return files.get(f"real/{m.group(1)}.jpg") if m else None
    if folder == "ai_stripped":
        stem = name[:-len("_stripped.png")] if name.endswith("_stripped.png") else Path(name).stem
        return next((v for k, v in files.items() if k.startswith("ai/") and Path(k).stem == stem), None)
    return files.get(relpath)


def in_split(relpath, split):
    return split in (None, "all") or split_of(relpath) == split


def main():
    ap = argparse.ArgumentParser(description="Write or show the dev/test split")
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args()
    if not args.show:
        SPLIT_FILE.write_text(json.dumps(make_split(), indent=2) + "\n")
        _cache.clear()
        print(f"wrote {SPLIT_FILE.relative_to(ROOT)}")
    counts = Counter()
    missing = []
    for folder in ("real", "screen", "ai", "ai_stripped", "edited"):
        for n in _images(folder):
            s = split_of(f"{folder}/{n}")
            counts[(folder, s)] += 1
            if s is None:
                missing.append(f"{folder}/{n}")
    for folder in ("real", "screen", "ai", "ai_stripped", "edited"):
        print(f"  {folder:12} dev {counts[(folder, 'dev')]:3}  test {counts[(folder, 'test')]:3}")
    if missing:
        print(f"  NOT IN SPLIT ({len(missing)}): {missing[:5]}{' ...' if len(missing) > 5 else ''}")


if __name__ == "__main__":
    main()
