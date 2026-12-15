"""
Saakshya Verify: the checks behind the demo app.

Every image goes through four independent layers. Each layer answers one
question and returns plain data, so the app (or a script) can show it.

  1. Provenance   Does the image carry Content Credentials (C2PA)?
                  Is the signature valid, and who signed it? Signers are
                  sorted into: our own Saakshya capture devices, known
                  issuers on the public C2PA trust lists (certs_public/),
                  or untrusted.
  2. Metadata     What do EXIF and embedded tags say? Camera, editing
                  software, or an AI generator?
  3. Recapture    Is this a photo of a screen? (FFT moire score)
  4. Tampering    Error Level Analysis (ELA): regions that were pasted
                  or edited often recompress differently.
  5. AI pixels    A pretrained AI-vs-real image classifier looks at the
                  pixels only, so it still works when metadata was
                  stripped. Optional: needs requirements-ml.txt, and can be
                  switched off with SAAKSHYA_LAYER5=off.
  6. Document     Aadhaar Secure QR: is the QR signed by UIDAI? (app/aadhaar_qr.py)
                  OFF unless SAAKSHYA_AADHAAR=on. Returns masked data only.

No single layer is proof. The final verdict combines them.
"""
import functools
import io
import json
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ExifTags, ImageOps

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "analysis"))
sys.path.insert(0, str(ROOT / "signing"))

import c2pa                                                   # noqa: E402
from moire import moire_score, load_gray, spectrum, residual_peaks, BAND  # noqa: E402

CA_CERT = ROOT / "certs" / "ca_cert.pem"
PUBLIC_DIR = ROOT / "certs_public"      # filled by signing/update_trust_list.py
PUBLIC_ANCHORS = ("c2pa_trust_list.pem", "cc_anchors.pem")
PUBLIC_ALLOWED = "cc_allowed.pem"
PUBLIC_EKU_CONFIG = "cc_store.cfg"
SIGNER_SAAKSHYA = "Saakshya device"
SIGNER_KNOWN = "known issuer (trusted list)"
SIGNER_UNTRUSTED = "untrusted"
# Moire v1 threshold (flag if score >= threshold). Chosen on the DEV split only
# (dataset/eval_split.json, 13 real photos, S25 Ultra) with analysis/pick_thresholds.py:
# lowest value, rounded up to 2 decimals, giving at most 1 false alarm on dev real/.
# Dev real top scores 7.92, 3.88, 3.58 -> 3.89. History: 5.3 (simulated data),
# 3.5 (5-photo pilot). Test-split results are in out/benchmark_*_test*.md.
V1_THRESHOLD = 3.89
# Recapture v2 (analysis/recapture_v2.py): multi-tile, multi-scale, chroma and
# row-banding features in a logistic regression trained on the DEV split only;
# coefficients and threshold live in app/recapture_v2_model.json. Its threshold
# (P(screen) >= 0.71) was picked like v1's (at most 1 false alarm on dev real),
# using leave-one-out dev probabilities. Chosen over v1 because it scored higher
# on the TEST split (ROC-AUC 0.750 vs 0.601, 12 real vs 12 screen; paired
# bootstrap 95% CI of the gain -0.09..+0.39, so not yet conclusive).
# v1 stays available: SAAKSHYA_RECAPTURE=v1, or automatically if the JSON is missing.
import recapture_v2  # noqa: E402
RECAPTURE_V2_MODEL = recapture_v2.load_model()


def recapture_method(method=None):
    m = (method or os.environ.get("SAAKSHYA_RECAPTURE", "")).strip().lower()
    if m == "v1" or RECAPTURE_V2_MODEL is None:
        return "v1"
    return "v2"


def recapture_default_threshold(method=None):
    return RECAPTURE_V2_MODEL["threshold"] if recapture_method(method) == "v2" else V1_THRESHOLD


DEFAULT_THRESHOLD = recapture_default_threshold()   # for the active method
ELA_THRESHOLD = 6              # ELA unevenness above this is flagged as a possible local edit
# Layer 5 model: best ROC-AUC (0.823) of 5 candidates in analysis/layer5_eval.py
# (out/layer5_eval_2026-12-15_1604.md), apache-2.0, SwinV2, ~780 MB.
AI_PIXEL_MODEL = "haywoodsloan/ai-image-detector-deploy"
# Layer 5 threshold (flag if P(AI) >= threshold). Chosen on the DEV split only
# with analysis/pick_thresholds.py: lowest value, rounded up to 2 decimals, giving
# at most 1 false alarm on the 13 dev real photos. Dev real top P(AI) 0.0897,
# 0.0631, 0.014 -> 0.07. Was 0.10 (zero false alarms on the 5-photo pilot).
AI_PIXEL_THRESHOLD = 0.07
AI_PIXEL_MAX_SIDE = 1024       # downscale before the model's processor (same as layer5_eval.py)
AI_LABELS = {"ai", "artificial", "fake", "ai-generated", "ai_generated", "generated"}

AI_MARKERS = {
    "trainedAlgorithmicMedia": "C2PA/IPTC tag: trained algorithmic media (AI-generated)",
    "compositeWithTrainedAlgorithmicMedia": "C2PA/IPTC tag: composite with AI-generated content",
    "OpenAI": "OpenAI (ChatGPT / DALL-E)",
    "DALL-E": "DALL-E",
    "Midjourney": "Midjourney",
    "Stable Diffusion": "Stable Diffusion",
    "stable-diffusion": "Stable Diffusion",
    "Adobe Firefly": "Adobe Firefly",
    "Google AI": "Google generative AI",
    "Imagen": "Google Imagen",
    "Gemini": "Google Gemini",
    "Grok": "xAI Grok",
    "Leonardo.Ai": "Leonardo.Ai",
}
EDITOR_MARKERS = ["Photoshop", "GIMP", "Canva", "Lightroom", "Snapseed", "PicsArt",
                  "Pixlr", "Affinity", "paint.net", "Fotor"]


# ---------------------------------------------------------------- 1. provenance
def _mime(data):
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[4:12] in (b"ftypheic", b"ftypmif1", b"ftypheix"):
        return "image/heic"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return "image/jpeg"


def _context(trust):
    return c2pa.Context(settings=c2pa.Settings.from_dict({
        "trust": trust, "verify": {"verify_trust": True}}))


@functools.lru_cache(maxsize=1)
def _trust_contexts():
    """Two separate trust stores, so we know WHICH one vouched for a signer.
    A rogue CA that copies our CA's name is still untrusted, because only
    the real Saakshya CA certificate is in the first store."""
    saakshya = _context({"trust_anchors": CA_CERT.read_text()}) if CA_CERT.exists() else None
    anchors = "".join((PUBLIC_DIR / f).read_text() for f in PUBLIC_ANCHORS
                      if (PUBLIC_DIR / f).exists())
    public = None
    if anchors:
        trust = {"trust_anchors": anchors}
        if (PUBLIC_DIR / PUBLIC_ALLOWED).exists():
            trust["allowed_list"] = (PUBLIC_DIR / PUBLIC_ALLOWED).read_text()
        if (PUBLIC_DIR / PUBLIC_EKU_CONFIG).exists():
            trust["trust_config"] = (PUBLIC_DIR / PUBLIC_EKU_CONFIG).read_text()
        public = _context(trust)
    return saakshya, public


def _read(data, ctx):
    """Returns (manifest_json_text, validation_state, failure_codes)."""
    reader = c2pa.Reader(_mime(data), io.BytesIO(data), context=ctx) if ctx \
        else c2pa.Reader(_mime(data), io.BytesIO(data))
    raw = reader.json()
    codes = [s["code"] for s in json.loads(raw).get("validation_status") or []]
    return raw, reader.get_validation_state(), codes


def check_provenance(data):
    """Reads C2PA Content Credentials, if any, and checks the signer against
    our Saakshya CA first, then the public C2PA trust lists."""
    out = {"has_manifest": False, "trusted": False, "valid": False, "failures": [],
           "signer": None, "signer_category": None, "generator": None,
           "ai_declared": False, "saakshya_capture": None, "error": None}
    saakshya_ctx, public_ctx = _trust_contexts()
    try:
        raw, state, codes = _read(data, saakshya_ctx)
    except Exception as e:                       # no manifest, or unreadable
        msg = str(e)
        if "ManifestNotFound" not in type(e).__name__ and "not found" not in msg.lower() \
                and "JumbfNotFound" not in msg:
            out["error"] = msg[:200]
        return out

    out["has_manifest"] = True
    if saakshya_ctx and state == "Trusted" and not codes:
        out["signer_category"] = SIGNER_SAAKSHYA
    elif public_ctx:
        raw, state, codes = _read(data, public_ctx)
        out["signer_category"] = SIGNER_KNOWN if state == "Trusted" and not codes \
            else SIGNER_UNTRUSTED
    else:
        out["signer_category"] = SIGNER_UNTRUSTED
    d = json.loads(raw)
    out["failures"] = codes
    out["trusted"] = out["signer_category"] in (SIGNER_SAAKSHYA, SIGNER_KNOWN)
    out["valid"] = all(c == "signingCredential.untrusted" for c in codes)

    active = d["manifests"][d["active_manifest"]]
    sig = active.get("signature_info") or {}
    out["signer"] = sig.get("issuer") or sig.get("common_name")
    gi = active.get("claim_generator_info") or []
    out["generator"] = (gi[0].get("name") if gi else None) or active.get("claim_generator")
    out["ai_declared"] = "trainedAlgorithmicMedia" in raw
    for a in active.get("assertions", []):
        if a.get("label") == "saakshya.capture":
            out["saakshya_capture"] = a.get("data")
    return out


# ------------------------------------------------------------------ 2. metadata
def check_metadata(data, img):
    out = {"camera": None, "software": None, "datetime": None,
           "ai_hints": [], "editor_hints": [], "format": img.format,
           "size": f"{img.width} x {img.height}"}
    try:
        exif = img.getexif()
        tags = {ExifTags.TAGS.get(k, k): v for k, v in exif.items()}
        make, model = str(tags.get("Make", "")).strip("\x00 "), str(tags.get("Model", "")).strip("\x00 ")
        out["camera"] = (make + " " + model).strip() or None
        out["software"] = str(tags.get("Software", "")).strip("\x00 ") or None
        out["datetime"] = str(tags.get("DateTime", "")).strip("\x00 ") or None
    except Exception:
        pass
    # PNG text chunks (Stable Diffusion writes its prompt in "parameters")
    info_text = " ".join(f"{k}={v}" for k, v in (img.info or {}).items()
                         if isinstance(v, str))
    if "parameters" in (img.info or {}):
        out["ai_hints"].append("PNG 'parameters' chunk (Stable Diffusion style prompt)")
    blob = data[:2_000_000].decode("latin-1") + info_text
    for key, label in AI_MARKERS.items():
        if key in blob and label not in out["ai_hints"]:
            out["ai_hints"].append(label)
    for key in EDITOR_MARKERS:
        if key.lower() in blob.lower():
            out["editor_hints"].append(key)
    return out


# ----------------------------------------------------------------- 3. recapture
def check_recapture(img, threshold=None, method=None):
    """Screen-recapture score. v2 (default when its model JSON exists) returns
    P(screen); v1 returns the centre-crop moire score. Both are always computed
    cheaply enough to report v1 alongside v2."""
    method = recapture_method(method)
    v1, _ = moire_score(img)
    gray = load_gray(img)
    resid, band, _ = residual_peaks(spectrum(gray))
    peaks = np.where(band, np.clip(resid, 0, 4), 0) / 4.0
    import matplotlib.cm as cm
    peaks_rgb = (cm.magma(peaks)[:, :, :3] * 255).astype(np.uint8)
    out = {"method": method, "v1_score": round(float(v1), 2), "v2_prob": None, "features": None,
           "peaks_image": peaks_rgb}
    if method == "v2":
        feats = recapture_v2.features(img)
        prob = recapture_v2.predict(RECAPTURE_V2_MODEL, feats)
        out.update(v2_prob=round(prob, 3), features={k: round(v, 2) for k, v in feats.items()},
                   score=round(prob, 3))
    else:
        out["score"] = round(float(v1), 2)
    out["threshold"] = recapture_default_threshold(method) if threshold is None else threshold
    out["screen_like"] = out["score"] >= out["threshold"]
    return out


# ----------------------------------------------------------------- 4. tampering
def check_ela(img, quality=90, scale=20):
    rgb = img.convert("RGB")
    buf = io.BytesIO()
    rgb.save(buf, "JPEG", quality=quality)
    re = Image.open(io.BytesIO(buf.getvalue())).convert("RGB")
    diff = np.abs(np.asarray(rgb, np.int16) - np.asarray(re, np.int16)).max(axis=2)
    heat = np.clip(diff * scale, 0, 255).astype(np.uint8)
    # how uneven is the error? edited regions stand out against the rest
    h, w = diff.shape
    bs = max(16, min(h, w) // 16)
    blocks = [diff[y:y + bs, x:x + bs].mean() for y in range(0, h - bs + 1, bs)
              for x in range(0, w - bs + 1, bs)]
    blocks = np.array(blocks) if blocks else np.array([diff.mean()])
    unevenness = float(blocks.max() / (np.median(blocks) + 1e-6))
    import matplotlib.cm as cm
    heat_rgb = (cm.inferno(heat / 255.0)[:, :, :3] * 255).astype(np.uint8)
    return {"mean_error": round(float(diff.mean()), 2),
            "unevenness": round(unevenness, 2), "heatmap": heat_rgb}


# ---------------------------------------------------------------- 5. AI pixels
@functools.lru_cache(maxsize=1)
def _ai_pixel_model():
    """Loads the classifier once. Returns (processor, model, ai_index, torch)
    or a string saying why it is not available."""
    try:
        import torch
        from transformers import AutoImageProcessor, AutoModelForImageClassification
    except ImportError:
        return "torch/transformers not installed (see requirements-ml.txt)"
    try:
        proc = AutoImageProcessor.from_pretrained(AI_PIXEL_MODEL)
        model = AutoModelForImageClassification.from_pretrained(
            AI_PIXEL_MODEL, use_safetensors=True).eval()
        idx = next(int(i) for i, lab in model.config.id2label.items()
                   if str(lab).lower() in AI_LABELS)
    except Exception as e:
        return f"model failed to load: {type(e).__name__}: {str(e)[:120]}"
    return proc, model, idx, torch


def check_ai_pixels(img, threshold=None):
    threshold = AI_PIXEL_THRESHOLD if threshold is None else threshold
    out = {"available": False, "model": AI_PIXEL_MODEL, "prob_ai": None,
           "threshold": threshold, "ai_like": False, "reason": None}
    if os.environ.get("SAAKSHYA_LAYER5", "").strip().lower() in ("off", "0", "false", "no"):
        out["reason"] = "switched off (SAAKSHYA_LAYER5=off)"
        return out
    loaded = _ai_pixel_model()
    if isinstance(loaded, str):
        out["reason"] = loaded
        return out
    proc, model, idx, torch = loaded
    rgb = ImageOps.exif_transpose(img).convert("RGB")
    rgb.thumbnail((AI_PIXEL_MAX_SIDE, AI_PIXEL_MAX_SIDE), Image.LANCZOS)
    with torch.no_grad():
        logits = model(**proc(images=rgb, return_tensors="pt")).logits
    prob = float(torch.softmax(logits, -1)[0, idx])
    out.update(available=True, prob_ai=round(prob, 4), ai_like=prob >= threshold)
    return out


# ----------------------------------------------------------------- 6. document
DOC_GENUINE = "Aadhaar QR signed by UIDAI: genuine data"
DOC_FORGED = "Aadhaar QR signature does not verify against UIDAI's public key"
DOC_UNVERIFIABLE = "No signed Secure QR found; cannot verify"


def check_document_layer(img):
    """Aadhaar Secure QR check. Off unless SAAKSHYA_AADHAAR=on, so the public
    deployment never processes identity documents by default."""
    if os.environ.get("SAAKSHYA_AADHAAR", "").strip().lower() != "on":
        return {"enabled": False, "status": None, "reason": "off (set SAAKSHYA_AADHAAR=on)"}
    try:
        import aadhaar_qr
    except ImportError as e:
        return {"enabled": False, "status": None, "reason": f"not available: {e}"}
    out = aadhaar_qr.check_document(img)
    out["enabled"] = True
    return out


def _with_document(result, doc):
    """Adds the document layer to a finished verdict. A forged UIDAI signature
    overrides everything; a valid one is added as the first reason."""
    level, title, reasons = result
    if not doc or not doc.get("enabled") or not doc.get("qr_found"):
        return result
    if doc["status"] == "SIGNATURE_INVALID":
        extra = [DOC_FORGED]
        if doc.get("generated_at") and doc.get("date_covered_by_certs") is False:
            extra.append(f"Note: QR timestamp {doc['generated_at']} is outside the validity "
                         "of every UIDAI certificate we hold")
        return "fake", "FORGED DOCUMENT", extra + reasons
    if doc["status"] == "SIGNATURE_VALID":
        return level, title, [DOC_GENUINE] + reasons
    if doc["status"] == "QR_NOT_AADHAAR" and doc.get("looks_like_aadhaar"):
        return level, title, reasons + [DOC_UNVERIFIABLE]
    return result


# ------------------------------------------------------------------- verdict
def verdict(prov, meta, recap, ela, aipix=None):
    """Combines the layers into one result: (level, title, reasons)."""
    reasons = []
    if prov["ai_declared"] or meta["ai_hints"]:
        src = meta["ai_hints"] or ["C2PA manifest"]
        reasons.append("Image declares it was made by AI: " + ", ".join(src))
        if prov["has_manifest"]:
            if prov["signer_category"] == SIGNER_KNOWN:
                reasons.append(f"Signature trusted: {prov['signer'] or 'unknown signer'} "
                               "is a known issuer on the C2PA trust list")
            elif prov["signer"]:
                reasons.append(f"Signed by: {prov['signer']} (signature not trusted)")
        return "fake", "AI-GENERATED", reasons

    if prov["has_manifest"] and not prov["valid"]:
        reasons.append("Content Credentials present but broken: " + ", ".join(prov["failures"][:3]))
        return "fake", "TAMPERED AFTER SIGNING", reasons

    # Only our own capture devices can produce VERIFIED CAPTURE.
    if prov["signer_category"] == SIGNER_SAAKSHYA and prov.get("saakshya_capture"):
        rc = prov["saakshya_capture"].get("recapture_check", {})
        reasons.append("Valid signature from a trusted Saakshya capture device")
        if rc.get("status") == "passed":
            reasons.append(f"Scene check passed at capture time (moire score {rc.get('moire_score')})")
        reasons.append("Image unchanged since capture")
        return "verified", "VERIFIED CAPTURE", reasons

    flags = []
    if aipix and aipix["available"] and aipix["ai_like"]:
        flags.append(f"Pixel analysis: {aipix['prob_ai'] * 100:.0f}% AI probability "
                     f"({aipix['model']})")
    if recap["screen_like"]:
        what = (f"screen-recapture model P(screen) {recap['score']} >= {recap['threshold']}"
                if recap.get("method") == "v2" else f"score {recap['score']} >= {recap['threshold']}")
        flags.append(f"Grid-like frequency peaks ({what}): typical of a photo of a screen "
                     "or of AI image upscaling")
    if meta["editor_hints"]:
        flags.append("Edited with: " + ", ".join(meta["editor_hints"]))
    if ela["unevenness"] > ELA_THRESHOLD:
        flags.append(f"Uneven compression error (ELA {ela['unevenness']}), possible local edit")
    if prov["has_manifest"] and prov["valid"] and prov["signer_category"] == SIGNER_UNTRUSTED:
        flags.append(f"Signed, but by an untrusted certificate (signer: {prov['signer'] or 'unknown'})")
    if flags:
        if aipix and aipix["available"] and aipix["ai_like"]:
            title = "LIKELY AI-GENERATED"     # nothing declared, but the pixels look AI-made
        elif recap["screen_like"]:
            title = "UNNATURAL FREQUENCY PATTERN"
        else:
            title = "SUSPICIOUS"
        return "suspicious", title, flags

    if prov["has_manifest"] and prov["signer_category"] == SIGNER_KNOWN:
        reasons.append(f"Content Credentials with a trusted signature from a known issuer "
                       f"({prov['signer'] or 'unknown'}), but not from a Saakshya capture device")
    else:
        reasons.append("Cannot confirm this is a real camera photo: no Content Credentials")
    if not meta["camera"]:
        reasons.append("No camera information in metadata (common in AI-generated or exported images)")
    return "unverified", "UNVERIFIED", reasons


def analyse(data, threshold=None, ai_threshold=None, recapture=None):
    """threshold: recapture threshold for the active method (None = its default).
    recapture: "v1" or "v2" (None = SAAKSHYA_RECAPTURE or v2 when available)."""
    img = Image.open(io.BytesIO(data))
    img.load()
    prov = check_provenance(data)
    meta = check_metadata(data, img)
    recap = check_recapture(img, threshold, recapture)
    ela = check_ela(img)
    aipix = check_ai_pixels(img, ai_threshold)
    doc = check_document_layer(img)
    level, title, reasons = _with_document(verdict(prov, meta, recap, ela, aipix), doc)
    return {"level": level, "title": title, "reasons": reasons,
            "provenance": prov, "metadata": meta, "recapture": recap, "ela": ela,
            "ai_pixels": aipix, "document": doc}
