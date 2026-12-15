"""
Layer 6 integration in app/checks.py, with synthetic QR images only.
Run:  python -m unittest discover -s tests -v
"""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("SAAKSHYA_LAYER5", "off")        # keep these tests fast and model-free

import aadhaar_qr as aq          # noqa: E402
import checks                    # noqa: E402
from cryptography.hazmat.primitives import serialization   # noqa: E402
from test_aadhaar_qr import build_payload, make_key_and_cert, to_qr_text   # noqa: E402


def card_png(text):
    import zxingcpp
    bc = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
    qr = Image.fromarray(np.asarray(zxingcpp.write_barcode_to_image(bc, scale=3))).convert("RGB")
    card = Image.new("RGB", (qr.width * 2 + 80, qr.height + 80), (240, 236, 228))
    card.paste(qr, (qr.width + 40, 40))
    buf = io.BytesIO()
    card.save(buf, "PNG")
    return buf.getvalue()


class DocumentLayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key, cls.cert = make_key_and_cert()
        cls.signed_png = card_png(to_qr_text(build_payload(cls.key)))

    def setUp(self):
        self._env = os.environ.get("SAAKSHYA_AADHAAR")

    def tearDown(self):
        if self._env is None:
            os.environ.pop("SAAKSHYA_AADHAAR", None)
        else:
            os.environ["SAAKSHYA_AADHAAR"] = self._env

    def test_off_by_default(self):
        os.environ.pop("SAAKSHYA_AADHAAR", None)
        r = checks.analyse(self.signed_png)
        self.assertFalse(r["document"]["enabled"])
        self.assertNotEqual(r["title"], "FORGED DOCUMENT")

    def test_self_signed_qr_is_forged(self):
        os.environ["SAAKSHYA_AADHAAR"] = "on"
        r = checks.analyse(self.signed_png)        # real UIDAI keys reject our test signature
        self.assertEqual(r["document"]["status"], aq.SIGNATURE_INVALID)
        self.assertEqual(r["title"], "FORGED DOCUMENT")
        self.assertEqual(r["reasons"][0], checks.DOC_FORGED)

    def test_valid_signature_adds_reason(self):
        os.environ["SAAKSHYA_AADHAAR"] = "on"
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "test.cer").write_bytes(self.cert.public_bytes(serialization.Encoding.PEM))
            original = aq.check_document
            aq.check_document = lambda img, cert_dir=td: original(img, cert_dir=td)
            try:
                r = checks.analyse(self.signed_png)
            finally:
                aq.check_document = original
        self.assertEqual(r["document"]["status"], aq.SIGNATURE_VALID)
        self.assertEqual(r["reasons"][0], checks.DOC_GENUINE)
        self.assertNotEqual(r["title"], "FORGED DOCUMENT")
        self.assertEqual(r["document"]["masked_name"], "T***")

    def test_old_xml_qr_note(self):
        os.environ["SAAKSHYA_AADHAAR"] = "on"
        r = checks.analyse(card_png('<PrintLetterBarcodeData uid="0000" name="X"/>'))
        self.assertEqual(r["document"]["status"], aq.QR_NOT_AADHAAR)
        self.assertIn(checks.DOC_UNVERIFIABLE, r["reasons"])

    def test_other_qr_no_note(self):
        os.environ["SAAKSHYA_AADHAAR"] = "on"
        r = checks.analyse(card_png("https://example.com/menu"))
        self.assertEqual(r["document"]["status"], aq.QR_NOT_AADHAAR)
        self.assertNotIn(checks.DOC_UNVERIFIABLE, r["reasons"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
