"""
Local Aadhaar Secure QR check for files in dataset/private/ (git-ignored).

    python analysis/check_aadhaar.py dataset/private/<file> [--password XXXX] [--save-photo]

Accepts an image (phone photo, scan, screenshot) or an e-Aadhaar PDF.
For a PDF it first tries the QR images embedded in the PDF (full resolution),
then, if pypdfium2 is installed, renders each page at 300 dpi.
The e-Aadhaar PDF password is the first 4 letters of the name in CAPITALS
followed by the year of birth (UIDAI's rule); it is only used in memory.

Prints MASKED results only (name initial, year of birth, last 4 digits of
the reference ID). --save-photo writes the QR's embedded photo next to the
input file, which must be inside dataset/private/.
"""
import argparse
import io
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
PRIVATE = (ROOT / "dataset" / "private").resolve()
sys.path.insert(0, str(ROOT / "app"))
import aadhaar_qr as aq  # noqa: E402


def pdf_images(path, password):
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    if reader.is_encrypted and not password:
        import getpass                      # prompt, so it never lands in shell history
        password = getpass.getpass("e-Aadhaar PDF password (first 4 letters of name in CAPS + year of birth): ")
    if reader.is_encrypted and not reader.decrypt(password or ""):
        sys.exit("wrong PDF password")
    for i, page in enumerate(reader.pages):
        for j, im in enumerate(page.images):
            try:
                yield f"page {i + 1} embedded image {j + 1}", Image.open(io.BytesIO(im.data))
            except Exception:
                continue
    try:
        import pypdfium2 as pdfium
    except ImportError:
        print("(pypdfium2 not installed: skipping page rendering; pip install pypdfium2)")
        return
    doc = pdfium.PdfDocument(str(path), password=password or None)
    for i in range(len(doc)):
        yield f"page {i + 1} rendered 300 dpi", doc[i].render(scale=300 / 72).to_pil()


def report(label, r):
    print(f"[{label}] status: {r['status']}"
          + (f"  (QR found via: {r['attempt']})" if r.get("attempt") else ""))
    if r["status"] in (aq.SIGNATURE_VALID, aq.SIGNATURE_INVALID):
        print(f"    version {r['version']} | name {r['masked_name']} | year of birth "
              f"{r['year_of_birth']} | ref ID ends {r['ref_last4']} | QR generated {r['generated_at']}"
              f" (inside a UIDAI certificate's validity: {r['date_covered_by_certs']})")
        print(f"    signed with: {r['signer'] or '-'} | QR photo decoded: {r['photo'] is not None}")
    elif r["status"] == aq.QR_NOT_AADHAAR:
        print(f"    {r['detail']} | looks like Aadhaar: {r['looks_like_aadhaar']}")


def main():
    ap = argparse.ArgumentParser(description="Check the Aadhaar Secure QR in a local file (masked output)")
    ap.add_argument("file")
    ap.add_argument("--password", help="e-Aadhaar PDF password (omit to be prompted; avoids shell history)")
    ap.add_argument("--save-photo", action="store_true",
                    help="save the QR's embedded photo next to the input (dataset/private/ only)")
    args = ap.parse_args()
    path = Path(args.file).resolve()
    if PRIVATE not in path.parents:
        print(f"warning: {path.name} is outside dataset/private/; keep Aadhaar files there (git-ignored)")
    sources = pdf_images(path, args.password) if path.suffix.lower() == ".pdf" \
        else [("image", Image.open(path))]
    best = None
    for label, img in sources:
        r = aq.check_document(img)
        report(label, r)
        if r["status"] in (aq.SIGNATURE_VALID, aq.SIGNATURE_INVALID):
            best = r
            break
    if best and args.save_photo and best["photo"] is not None:
        if PRIVATE in path.parents:
            out = path.with_name(path.stem + "_qr_photo.png")
            best["photo"].resize((240, 240), Image.LANCZOS).save(out)
            print(f"saved QR photo to {out.relative_to(ROOT)} (git-ignored)")
        else:
            print("not saving the photo: input is outside dataset/private/")


if __name__ == "__main__":
    main()
