"""
Layer 6: Aadhaar Secure QR document check.

Every Aadhaar letter, PVC card, e-Aadhaar and mAadhaar since 2019 carries a
"Secure QR" whose content is signed by UIDAI (SHA256withRSA, 2048-bit). A
forged or AI-made card cannot carry a valid UIDAI signature over its own
details. Format notes and sources: docs/aadhaar_secure_qr.md.

Public API
    find_and_decode_qr(img)          -> {"text", "attempt", "n_qr"}
    parse_secure_qr(qr_text)         -> fields dict + photo bytes + signed bytes
    verify_signature(signed, sig)    -> True / False against UIDAI certificates
    check_document(img)              -> status + MASKED details only

Status values
    NO_QR              no QR code found in the image
    QR_NOT_AADHAAR     a QR was found, but it is not a signed Secure QR
                       (any other QR, or the pre-2019 unsigned XML QR)
    SIGNATURE_VALID    the QR verifies against a UIDAI public key
    SIGNATURE_INVALID  it decodes as a Secure QR but the signature does not verify

Privacy: nothing in this module prints or logs decoded data. check_document()
returns only masked values (name initial, year of birth, last 4 of the
reference ID) and the QR photo for side-by-side comparison.
"""
import gzip
import re
import zlib
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
UIDAI_CERT_DIR = ROOT / "certs_public" / "uidai"

NO_QR = "NO_QR"
QR_NOT_AADHAAR = "QR_NOT_AADHAAR"
SIGNATURE_VALID = "SIGNATURE_VALID"
SIGNATURE_INVALID = "SIGNATURE_INVALID"

DELIM = 0xFF
SIG_LEN = 256
HASH_LEN = 32
J2K_START = b"\xff\x4f\xff\x51"          # JPEG 2000 codestream: SOC + SIZ markers
J2K_END = b"\xff\xd9"                    # EOC marker
FIELD_NAMES = ["email_mobile_indicator", "reference_id", "name", "dob", "gender",
               "care_of", "district", "landmark", "house", "location", "pincode",
               "post_office", "state", "street", "sub_district", "vtc"]
MIN_DIGITS = 200                         # a Secure QR holds thousands of digits


class NotSecureQR(ValueError):
    """The QR content is not a UIDAI Secure QR payload."""


# ------------------------------------------------------------------ finding
def _read_qr(gray, binarizer=None):
    import zxingcpp
    kw = {"formats": zxingcpp.BarcodeFormat.QRCode}
    if binarizer is not None:
        kw["binarizer"] = binarizer
    return [r.text for r in zxingcpp.read_barcodes(np.asarray(gray), **kw) if r.valid]


def _attempts(img):
    """Image variants to try, cheapest first: as-is, resized, contrast, crops."""
    gray = ImageOps.exif_transpose(img).convert("L")
    w, h = gray.size
    yield "original", gray
    if max(w, h) > 2400:                                  # huge phone photo
        s = 2400 / max(w, h)
        yield "downscaled", gray.resize((int(w * s), int(h * s)), Image.LANCZOS)
    for f in (1.5, 2.0, 3.0):                             # small or dense QR
        if max(w, h) * f <= 6000:
            yield f"upscaled x{f}", gray.resize((int(w * f), int(h * f)), Image.LANCZOS)
    yield "autocontrast", ImageOps.autocontrast(gray, cutoff=1)
    # overlapping crops: the QR is usually in one corner or one half of a card/letter
    boxes = {"right half": (w // 2, 0, w, h), "left half": (0, 0, w // 2, h),
             "bottom half": (0, h // 2, w, h), "top half": (0, 0, w, h // 2),
             "right 60%": (int(w * 0.4), 0, w, h), "bottom-right": (w // 2, h // 2, w, h),
             "top-right": (w // 2, 0, w, h // 2), "bottom-left": (0, h // 2, w // 2, h)}
    for name, box in boxes.items():
        crop = gray.crop(box)
        cw, ch = crop.size
        yield name, crop
        if max(cw, ch) * 2 <= 6000:
            yield name + " x2", crop.resize((cw * 2, ch * 2), Image.LANCZOS)


def find_and_decode_qr(img):
    """Finds QR codes and returns the most Secure-QR-like text.
    Returns {"text": str|None, "attempt": str|None, "n_qr": int}."""
    import zxingcpp
    first_other = None
    for name, variant in _attempts(img):
        texts = []
        for binarizer in (None, zxingcpp.Binarizer.GlobalHistogram):
            texts = _read_qr(variant, binarizer)
            if texts:
                break
        for t in texts:
            if t.isdigit() and len(t) >= MIN_DIGITS:      # looks like a Secure QR: stop
                return {"text": t, "attempt": name, "n_qr": len(texts)}
        if texts and first_other is None:
            first_other = {"text": texts[0], "attempt": name, "n_qr": len(texts)}
    return first_other or {"text": None, "attempt": None, "n_qr": 0}


# ------------------------------------------------------------------ parsing
def decode_payload(qr_text):
    """Decimal string -> big integer -> big-endian bytes -> gzip-decompressed bytes."""
    t = (qr_text or "").strip()
    if not t.isdigit() or len(t) < MIN_DIGITS:
        raise NotSecureQR("not a long decimal number")
    n = int(t)
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
    for decompress in (gzip.decompress, zlib.decompress):
        try:
            return decompress(raw)
        except Exception:
            continue
    raise NotSecureQR("number does not decompress (gzip/zlib)")


def _parse_timestamp(digits):
    """The 17-digit timestamp in the reference ID. The spec says DDMMYYYY...,
    the spec's own sample is YYYYMMDD..., so try both."""
    for fmt in ("%Y%m%d%H%M%S", "%d%m%Y%H%M%S"):
        try:
            dt = datetime.strptime(digits[:14], fmt)
            if 2010 <= dt.year <= 2100:
                return dt
        except ValueError:
            continue
    return None


def parse_secure_qr(qr_text):
    """Returns a dict with the 16 text fields, version, extra fields, photo
    bytes, hash blocks, signature and signed bytes. Raises NotSecureQR."""
    data = decode_payload(qr_text)
    if len(data) < SIG_LEN + 32:
        raise NotSecureQR("payload too short")

    pos, version = 0, None
    m = re.match(rb"(V\d{1,2})\xff", data[:4])            # newer QRs: leading version field
    if m:
        version, pos = m.group(1).decode(), m.end()

    # the 16 text fields: only the first 16 delimiters separate text
    fields, p = [], pos
    for _ in FIELD_NAMES:
        q = data.find(bytes([DELIM]), p)
        if q < 0 or q >= len(data) - SIG_LEN:
            raise NotSecureQR("fewer than 16 text fields")
        fields.append(data[p:q])
        p = q + 1

    # photo: JPEG 2000 codestream after the text; extra text fields (newer
    # versions) may sit between VTC and the photo
    extra, photo, photo_end = [], None, p
    k = data.find(J2K_START, p, len(data) - SIG_LEN)
    if k >= 0:
        between = data[p:k]
        extra = [f for f in between.split(bytes([DELIM])) if f] if between else []
        e = data.rfind(J2K_END, k, len(data) - SIG_LEN)
        photo_end = e + 2 if e >= 0 else len(data) - SIG_LEN
        photo = data[k:photo_end]
    tail = data[photo_end:len(data) - SIG_LEN]
    hashes = [tail[i:i + HASH_LEN] for i in range(0, len(tail) - HASH_LEN + 1, HASH_LEN)]

    text = {name: f.decode("iso-8859-1") for name, f in zip(FIELD_NAMES, fields)}
    if not re.fullmatch(r"[0-3]", text["email_mobile_indicator"]):
        raise NotSecureQR("first field is not the email/mobile indicator")
    ref = text["reference_id"]
    return {"version": version or "V0 (spec 2019)", "fields": text,
            "extra_fields": [f.decode("iso-8859-1") for f in extra],
            "photo": photo, "hash_blocks": len(hashes),
            "generated_at": _parse_timestamp(ref[4:]) if ref[:4].isdigit() else None,
            "signature": data[-SIG_LEN:], "signed_data": data[:-SIG_LEN]}


# -------------------------------------------------------------- signature
def load_uidai_certs(cert_dir=UIDAI_CERT_DIR):
    from cryptography import x509
    certs = []
    for p in sorted(Path(cert_dir).glob("*.cer")) + sorted(Path(cert_dir).glob("*.pem")):
        d = p.read_bytes()
        try:
            c = x509.load_pem_x509_certificate(d) if b"BEGIN CERT" in d else x509.load_der_x509_certificate(d)
        except ValueError:
            continue
        certs.append((p.name, c))
    return certs


def find_signer(signed_data, signature, certs):
    """Name of the certificate whose key verifies SHA256withRSA, or None."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    for name, cert in certs:
        try:
            cert.public_key().verify(signature, signed_data, padding.PKCS1v15(), hashes.SHA256())
            return name, cert
        except (InvalidSignature, ValueError, TypeError):
            continue
    return None


def verify_signature(signed_data, signature, certs=None):
    """True if any UIDAI certificate (or the given certs) verifies the signature."""
    return find_signer(signed_data, signature,
                       load_uidai_certs() if certs is None else certs) is not None


# ------------------------------------------------------------------- masking
def mask_name(name):
    name = (name or "").strip()
    return (name[0] + "***") if name else "***"


def year_of_birth(dob):
    m = re.search(r"(\d{4})", dob or "")
    return m.group(1) if m else None


def _photo_image(photo_bytes):
    if not photo_bytes:
        return None
    try:
        import io
        im = Image.open(io.BytesIO(photo_bytes))
        im.load()
        return im.convert("RGB")
    except Exception:
        return None


# ---------------------------------------------------------------- document
def check_document(img, cert_dir=UIDAI_CERT_DIR):
    """Full check on one image. Returns only masked data."""
    out = {"status": NO_QR, "qr_found": False, "attempt": None, "looks_like_aadhaar": False,
           "version": None, "signer": None, "masked_name": None, "year_of_birth": None,
           "ref_last4": None, "generated_at": None, "date_covered_by_certs": None,
           "photo": None, "detail": None}
    qr = find_and_decode_qr(img)
    if qr["text"] is None:
        return out
    out.update(qr_found=True, attempt=qr["attempt"])
    text = qr["text"]
    try:
        parsed = parse_secure_qr(text)
    except NotSecureQR as e:
        out["status"] = QR_NOT_AADHAAR
        old_xml = "PrintLetterBarcodeData" in text
        out["looks_like_aadhaar"] = old_xml or (text.strip().isdigit() and len(text.strip()) >= MIN_DIGITS)
        out["detail"] = ("old unsigned Aadhaar XML QR (before 2019)" if old_xml else str(e))
        return out

    f = parsed["fields"]
    certs = load_uidai_certs(cert_dir)
    hit = find_signer(parsed["signed_data"], parsed["signature"], certs)
    gen = parsed["generated_at"]
    out.update(looks_like_aadhaar=True, version=parsed["version"],
               masked_name=mask_name(f["name"]), year_of_birth=year_of_birth(f["dob"]),
               ref_last4=f["reference_id"][:4] if f["reference_id"][:4].isdigit() else None,
               generated_at=gen.date().isoformat() if gen else None,
               photo=_photo_image(parsed["photo"]))
    if gen:
        out["date_covered_by_certs"] = any(
            c.not_valid_before_utc.replace(tzinfo=None) <= gen <= c.not_valid_after_utc.replace(tzinfo=None)
            for _, c in certs)
    if hit:
        from cryptography import x509
        name, cert = hit
        cn = cert.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
        out.update(status=SIGNATURE_VALID, signer=f"{cn[0].value if cn else name} ({name})")
    else:
        out["status"] = SIGNATURE_INVALID
    return out
