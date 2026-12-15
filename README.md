# Saakshya

A camera system that signs photos at capture time and refuses to sign
photos of screens. Final-year major project, NIT Hamirpur.

## Folder layout

| Folder | What's in it |
| --- | --- |
| `signing/` | Test certificates, photo signing (C2PA), verifier, tamper test |
| `analysis/` | Recapture detection experiments (FFT moire score) |
| `dataset/` | Our real-vs-screen photo dataset (collection starts week 2) |
| `samples/` | Sample photos for quick tests |
| `docs/` | Weekly reports and notes |
| `out/` | Generated results (safe to delete) |

## Setup

```bash
pip install -r requirements.txt
python signing/make_test_certs.py      # once, creates certs/
```

## Try it

```bash
# sign and verify a photo
python signing/sign.py samples/real_scene.jpg out/signed.jpg
python signing/verify.py out/signed.jpg

# Experiment 1: does the verifier catch edits?
python signing/tamper_test.py samples/real_scene.jpg

# Moire score on any photo, with a spectrum plot
python analysis/moire.py samples/real_scene.jpg --plot out/spectrum.png

# Experiment 2: moire score on real vs simulated screen photos
python analysis/run_experiment.py
```

## Notes

- `certs/device_key.pem` is a private key. It is in `.gitignore`; never commit it.
  Each member can generate their own test certs locally.
- The certificates are test certificates from our own "Saakshya Test CA".
  Real deployment needs keys inside the secure element (Phase 3).
- `certs_public/` holds the public C2PA trust anchors (official C2PA trust list and the
  contentcredentials.org/verify store). They are public and committed. Refresh with
  `python signing/update_trust_list.py`; sources and dates are in `certs_public/SOURCES.md`.
  Signers are reported as "Saakshya device", "known issuer (trusted list)" or "untrusted";
  only a Saakshya device signature can give VERIFIED CAPTURE.
- `analysis/simulate_recapture.py` fakes a screen photo for testing code only.
  All reported detection results must come from real photos in `dataset/`.

## Demo app (Saakshya Verify)

```bash
pip install -r requirements.txt
streamlit run app/saakshya_app.py
```

- **Verify any image:** layered report (C2PA provenance, metadata and AI markers,
  screen recapture via FFT moire, tampering via Error Level Analysis) and one verdict:
  VERIFIED CAPTURE, AI-GENERATED, TAMPERED AFTER SIGNING, LIKELY A PHOTO OF A SCREEN,
  SUSPICIOUS or UNVERIFIED.
- **Capture and sign:** checks the scene first and signs only if it is not a screen.
- Demo files are in `samples/demo/`.

## Experiment 3: real phone photos

```bash
python dataset/ingest.py dataset/raw
python analysis/score_dataset.py
```
