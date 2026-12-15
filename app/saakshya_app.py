"""
Saakshya: demo app.

Run from the repo root:
    streamlit run app/saakshya_app.py

Tab 1  Verify any image  : layered authenticity report
Tab 2  Capture and sign  : check the scene, then sign only if it passes
"""
import io
import subprocess
import sys
import tempfile
from pathlib import Path

import streamlit as st
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "signing"))

if not (ROOT / "certs" / "device_key.pem").exists():      # first run on a new laptop
    subprocess.run([sys.executable, str(ROOT / "signing" / "make_test_certs.py")], check=True)

from checks import analyse, check_recapture, DEFAULT_THRESHOLD, recapture_method  # noqa: E402

RECAPTURE = recapture_method()      # "v2" unless SAAKSHYA_RECAPTURE=v1 or its model is missing
from sign import sign_photo                                     # noqa: E402

st.set_page_config(page_title="Saakshya", page_icon="🛡️", layout="wide")

COLORS = {"verified": "#1f8a4c", "fake": "#c0392b", "suspicious": "#d68910",
          "unverified": "#5d6d7e"}

st.markdown("""
<style>
.verdict {padding: 18px 22px; border-radius: 10px; color: white; margin-bottom: 8px;}
.verdict h2 {margin: 0; color: white; font-size: 1.6rem;}
.verdict p {margin: 6px 0 0 0; font-size: 1rem;}
.layer {font-size: 0.85rem; color: #888; text-transform: uppercase; letter-spacing: .05em;}
</style>""", unsafe_allow_html=True)

with st.sidebar:
    st.header("Saakshya")
    st.write("Proving which photos are real, and catching the ones that are not.")
    if RECAPTURE == "v2":
        threshold = st.slider("Screen detection threshold (v2 P(screen))", 0.0, 1.0,
                              float(DEFAULT_THRESHOLD), 0.01,
                              help="Recapture v2 model, threshold picked on the dev split "
                                   "(at most 1 false alarm on dev real photos).")
    else:
        threshold = st.slider("Screen detection threshold (v1 moire score)", 3.0, 9.0,
                              float(DEFAULT_THRESHOLD), 0.1,
                              help="Picked on the dev split (at most 1 false alarm on dev real photos). "
                                   "Was 5.3 on simulated data, 3.5 on the 5-photo pilot.")
    st.caption("Layers: provenance (C2PA) · metadata · recapture (moire v2: tiles, scales, colour, banding) · tampering (ELA) "
               "· AI pixel analysis · document check (Aadhaar Secure QR, off by default)")


def show_verdict(r):
    color = COLORS[r["level"]]
    items = "".join(f"<p>• {x}</p>" for x in r["reasons"])
    st.markdown(f"<div class='verdict' style='background:{color}'><h2>{r['title']}</h2>{items}</div>",
                unsafe_allow_html=True)


def show_layers(r, img):
    p, m, rc, e = r["provenance"], r["metadata"], r["recapture"], r["ela"]
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("<div class='layer'>Layer 1 · Provenance (C2PA)</div>", unsafe_allow_html=True)
        if not p["has_manifest"]:
            st.write("No Content Credentials found.")
        else:
            st.write(f"**Signature:** {'trusted' if p['trusted'] else ('valid, untrusted signer' if p['valid'] else 'BROKEN')}")
            st.write(f"**Signer category:** {p['signer_category']}")
            st.write(f"**Signed by:** {p['signer'] or 'unknown'}")
            st.write(f"**Made with:** {p['generator'] or 'unknown'}")
            if p["failures"]:
                st.write("**Issues:** " + ", ".join(p["failures"]))
        st.markdown("<div class='layer'>Layer 2 · Metadata</div>", unsafe_allow_html=True)
        st.write(f"**Camera:** {m['camera'] or 'none recorded'}")
        st.write(f"**Software:** {m['software'] or 'none recorded'}")
        st.write(f"**Format / size:** {m['format']} · {m['size']}")
        if m["ai_hints"]:
            st.write("**AI markers:** " + ", ".join(m["ai_hints"]))
        if m["editor_hints"]:
            st.write("**Editor markers:** " + ", ".join(m["editor_hints"]))
        a = r["ai_pixels"]
        st.markdown("<div class='layer'>Layer 5 · AI pixel analysis</div>", unsafe_allow_html=True)
        if a["available"]:
            st.progress(a["prob_ai"], text=f"{a['prob_ai'] * 100:.0f}% AI probability "
                                            f"(flags at {a['threshold'] * 100:.0f}%)")
            st.caption(f"Model: {a['model']}")
        else:
            st.write("Not available on this deployment.")
            st.caption(a["reason"] or "")
    with c2:
        st.markdown("<div class='layer'>Layer 3 · Recapture (photo of a screen?)</div>",
                    unsafe_allow_html=True)
        st.metric("Screen score (v2 P(screen))" if rc["method"] == "v2" else "Moire score (v1)", rc["score"],
                  delta="screen-like" if rc["screen_like"] else "normal",
                  delta_color="inverse" if rc["screen_like"] else "off")
        if rc["method"] == "v2":
            st.caption(f"v1 centre-crop moire score: {rc['v1_score']} · features: "
                       + ", ".join(f"{k} {v}" for k, v in rc["features"].items()))
        st.image(rc["peaks_image"], caption="Frequency peaks, centre crop (bright spots = screen grid)", width=260)
        st.markdown("<div class='layer'>Layer 4 · Tampering (Error Level Analysis)</div>",
                    unsafe_allow_html=True)
        st.write(f"Mean error {e['mean_error']} · unevenness {e['unevenness']}")
        st.image(e["heatmap"], caption="ELA heatmap: edited regions often glow differently",
                 width=420)
    show_document(r["document"], img)


DOC_STATUS_TEXT = {
    "SIGNATURE_VALID": "✅ Secure QR signed by UIDAI",
    "SIGNATURE_INVALID": "❌ Secure QR signature does NOT verify",
    "QR_NOT_AADHAAR": "⚠️ QR found, but it is not a signed Aadhaar Secure QR",
}


def show_document(d, img):
    st.markdown("<div class='layer'>Layer 6 · Document check (Aadhaar Secure QR)</div>",
                unsafe_allow_html=True)
    if not d.get("enabled"):
        st.caption("Document check is off on this deployment.")
        return
    if not d.get("qr_found"):
        st.write("No QR code found in this image.")
        return
    st.write(f"**{DOC_STATUS_TEXT.get(d['status'], d['status'])}**")
    if d["status"] == "QR_NOT_AADHAAR":
        st.caption(d.get("detail") or "")
        return
    left, right, info = st.columns([2, 1, 2])
    with left:
        st.image(img, caption="Uploaded image", width="stretch")
    with right:
        if d.get("photo") is not None:
            st.image(d["photo"], caption="Photo inside the QR", width=160)
        else:
            st.caption("No photo could be decoded from the QR.")
    with info:
        st.write(f"**Name:** {d.get('masked_name') or '-'}")
        st.write(f"**Year of birth:** {d.get('year_of_birth') or '-'}")
        st.write(f"**Reference ID ends:** {d.get('ref_last4') or '-'}")
        st.write(f"**QR generated:** {d.get('generated_at') or 'unknown'}")
        if d.get("signer"):
            st.write(f"**Signed with:** {d['signer']}")
    st.caption("Valid signature proves the QR data is genuine, not that the printed details "
               "match it. Compare the QR photo and details with the card.")


tab1, tab2 = st.tabs(["🔍 Verify any image", "📷 Capture and sign"])

with tab1:
    st.subheader("Is this image real?")
    st.write("Upload any photo or document image. Saakshya checks it in four layers.")
    up = st.file_uploader("Image", type=["jpg", "jpeg", "png", "webp"], key="verify")
    if up:
        data = up.getvalue()
        img = Image.open(io.BytesIO(data))
        left, right = st.columns([1, 2])
        with left:
            st.image(img, use_container_width=True)
        with right:
            with st.spinner("Checking..."):
                r = analyse(data, threshold)
            show_verdict(r)
        st.divider()
        show_layers(r, img)

with tab2:
    st.subheader("Capture, check, then sign")
    st.write("The camera signs a photo only if the scene passes the screen check. "
             "A photo of a screen is refused, so a fake shown on a monitor never gets a valid signature.")
    src = st.radio("Source", ["Upload a phone photo", "Laptop camera"], horizontal=True)
    shot = st.camera_input("Take a photo") if src == "Laptop camera" else \
        st.file_uploader("Photo", type=["jpg", "jpeg", "png"], key="capture")
    if shot:
        img = Image.open(io.BytesIO(shot.getvalue())).convert("RGB")
        rc = check_recapture(img, threshold)
        a, b = st.columns([1, 2])
        with a:
            st.image(img, use_container_width=True)
        with b:
            if rc["screen_like"]:
                st.markdown(f"<div class='verdict' style='background:{COLORS['fake']}'>"
                            f"<h2>REFUSED: looks like a screen</h2>"
                            f"<p>Screen score {rc['score']} ({rc['method']}) is at or above the threshold {threshold}. "
                            f"This photo will not be signed.</p></div>", unsafe_allow_html=True)
            else:
                with tempfile.TemporaryDirectory() as td:
                    src_p, dst_p = Path(td) / "in.jpg", Path(td) / "signed.jpg"
                    img.save(src_p, "JPEG", quality=95)
                    sign_photo(str(src_p), str(dst_p), capture_check={
                        "status": "passed", "method": f"recapture_{rc['method']}",
                        "moire_score": rc["score"], "threshold": threshold})
                    signed = dst_p.read_bytes()
                st.markdown(f"<div class='verdict' style='background:{COLORS['verified']}'>"
                            f"<h2>SIGNED</h2><p>Scene check passed (screen score {rc['score']}, {rc['method']}). "
                            f"Photo signed with Content Credentials by Saakshya Capture Device 001.</p></div>",
                            unsafe_allow_html=True)
                st.download_button("Download signed photo", signed, "saakshya_signed.jpg",
                                   "image/jpeg")
                st.caption("Upload the downloaded file in the Verify tab: it shows VERIFIED CAPTURE. "
                           "Edit it in any app and upload again: it no longer verifies.")
            st.image(rc["peaks_image"], caption="Frequency peaks", width=240)
