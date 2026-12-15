"""
Tests for app/aadhaar_qr.py using ONLY synthetic data: a throwaway RSA key,
a self-signed test certificate, made-up fields and a generated 24x24 photo.
No real Aadhaar data is used or stored.

Optional: if dataset/private/uidai_spec_sample_qr.txt exists (the sample
from UIDAI's 2019 spec, git-ignored), one extra test checks the parser on it
without printing any decoded value.

Run:  python -m unittest discover -s tests -v
"""
import gzip
import io
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import aadhaar_qr as aq  # noqa: E402

from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import padding, rsa  # noqa: E402

FAKE = ["3", "1234" + "20261215103000123", "Testa Kumari Example", "05-07-1990", "F",
        "C/O: Nobody", "Test District", "Near Nothing", "1-2", "Sector 0", "000000",
        "Test PO", "Test State", "Test Street", "Test Subdistrict", "Test Village"]


def make_key_and_cert(cn="Saakshya throwaway test key"):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, cn)])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=3650)).not_valid_after(now + timedelta(days=3650))
            .sign(key, hashes.SHA256()))
    return key, cert


def tiny_j2k_photo():
    im = Image.new("RGB", (24, 24), (200, 170, 150))
    for x in range(8, 16):
        for y in range(8, 16):
            im.putpixel((x, y), (60, 40, 30))
    buf = io.BytesIO()
    im.save(buf, "JPEG2000", no_jp2=True, quality_mode="rates", quality_layers=[40])
    b = buf.getvalue()
    assert b.startswith(aq.J2K_START), "Pillow did not write a raw J2K codestream"
    return b


def build_payload(key, fields=FAKE, version=None, extra=(), n_hashes=2):
    """Same layout as UIDAI's spec: fields FF-separated, photo, hashes, 256-byte signature."""
    parts = ([version.encode()] if version else []) + [f.encode("iso-8859-1") for f in fields]
    parts += [e.encode() for e in extra]
    body = b"\xff".join(parts) + b"\xff" + tiny_j2k_photo() + bytes(range(32)) * n_hashes
    sig = key.sign(body, padding.PKCS1v15(), hashes.SHA256())
    return body + sig


def to_qr_text(payload):
    z = gzip.compress(payload)
    return str(int.from_bytes(z, "big"))


class ParserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key, cls.cert = make_key_and_cert()
        cls.certs = [("test.cer", cls.cert)]
        cls.payload = build_payload(cls.key)
        cls.text = to_qr_text(cls.payload)

    def test_fields_photo_and_hashes(self):
        p = aq.parse_secure_qr(self.text)
        self.assertEqual(p["fields"]["name"], FAKE[2])
        self.assertEqual(p["fields"]["vtc"], FAKE[15])
        self.assertEqual(p["hash_blocks"], 2)
        self.assertEqual(p["generated_at"], datetime(2026, 12, 15, 10, 30, 0))
        self.assertEqual(Image.open(io.BytesIO(p["photo"])).size, (24, 24))
        self.assertEqual(p["signed_data"] + p["signature"], self.payload)

    def test_signature_valid_with_test_key(self):
        p = aq.parse_secure_qr(self.text)
        self.assertTrue(aq.verify_signature(p["signed_data"], p["signature"], self.certs))

    def test_one_flipped_byte_fails(self):
        p = aq.parse_secure_qr(self.text)
        for where in (10, len(p["signed_data"]) // 2, len(p["signed_data"]) - 1):
            bad = bytearray(p["signed_data"]); bad[where] ^= 0x01
            self.assertFalse(aq.verify_signature(bytes(bad), p["signature"], self.certs))
        bad_sig = bytearray(p["signature"]); bad_sig[0] ^= 0x01
        self.assertFalse(aq.verify_signature(p["signed_data"], bytes(bad_sig), self.certs))

    def test_fails_against_real_uidai_certs(self):
        real = aq.load_uidai_certs()
        self.assertGreaterEqual(len(real), 7)
        p = aq.parse_secure_qr(self.text)
        self.assertFalse(aq.verify_signature(p["signed_data"], p["signature"], real))
        self.assertFalse(aq.verify_signature(p["signed_data"], p["signature"]))   # default = UIDAI

    def test_version_marker_and_extra_field(self):
        text = to_qr_text(build_payload(self.key, version="V2", extra=["9876"], n_hashes=1))
        p = aq.parse_secure_qr(text)
        self.assertEqual(p["version"], "V2")
        self.assertEqual(p["extra_fields"], ["9876"])
        self.assertEqual(p["fields"]["name"], FAKE[2])
        self.assertEqual(p["hash_blocks"], 1)
        self.assertTrue(aq.verify_signature(p["signed_data"], p["signature"], self.certs))

    def test_not_secure_qr(self):
        for t in ["https://example.com",
                  '<?xml version="1.0"?><PrintLetterBarcodeData uid="0000" name="X"/>',
                  "1" * 500,                                   # digits, but not gzip
                  to_qr_text(b"hello" * 100)]:                 # gzip, but not the layout
            with self.assertRaises(aq.NotSecureQR):
                aq.parse_secure_qr(t)

    def test_masking(self):
        self.assertEqual(aq.mask_name("Testa Kumari"), "T***")
        self.assertEqual(aq.year_of_birth("05-07-1990"), "1990")
        self.assertEqual(aq.year_of_birth("1990"), "1990")


class EndToEndTests(unittest.TestCase):
    """Render the payload as a real QR image, then find, decode and verify it."""

    @classmethod
    def setUpClass(cls):
        import zxingcpp
        cls.key, cls.cert = make_key_and_cert()
        cls.tmp = tempfile.TemporaryDirectory()
        (Path(cls.tmp.name) / "test.cer").write_bytes(cls.cert.public_bytes(serialization.Encoding.PEM))
        cls.payload = build_payload(cls.key)

        def qr_image(text, scale=3):
            bc = zxingcpp.create_barcode(text, zxingcpp.BarcodeFormat.QRCode)
            img = Image.fromarray(__import__("numpy").asarray(zxingcpp.write_barcode_to_image(bc, scale=scale)))
            card = Image.new("L", (img.width * 2 + 80, img.height + 80), 255)   # QR on the right of a "card"
            card.paste(img, (img.width + 40, 40))
            return card
        cls.qr_image = staticmethod(qr_image)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_valid(self):
        r = aq.check_document(self.qr_image(to_qr_text(self.payload)), cert_dir=self.tmp.name)
        self.assertEqual(r["status"], aq.SIGNATURE_VALID)
        self.assertEqual(r["masked_name"], "T***")
        self.assertEqual(r["year_of_birth"], "1990")
        self.assertEqual(r["ref_last4"], "1234")
        self.assertIsNotNone(r["photo"])
        self.assertNotIn("Testa", repr({k: v for k, v in r.items() if k != "photo"}))  # nothing unmasked

    def test_tampered_is_invalid(self):
        bad = bytearray(self.payload)
        bad[40] ^= 0x01                                     # change one byte inside the name
        r = aq.check_document(self.qr_image(to_qr_text(bytes(bad))), cert_dir=self.tmp.name)
        self.assertEqual(r["status"], aq.SIGNATURE_INVALID)

    def test_real_uidai_keys_reject_test_signature(self):
        r = aq.check_document(self.qr_image(to_qr_text(self.payload)))
        self.assertEqual(r["status"], aq.SIGNATURE_INVALID)

    def test_other_qr_and_no_qr(self):
        r = aq.check_document(self.qr_image("https://example.com/hello", scale=6))
        self.assertEqual(r["status"], aq.QR_NOT_AADHAAR)
        self.assertFalse(r["looks_like_aadhaar"])
        r = aq.check_document(self.qr_image('<PrintLetterBarcodeData uid="0000"/>', scale=6))
        self.assertEqual(r["status"], aq.QR_NOT_AADHAAR)
        self.assertTrue(r["looks_like_aadhaar"])
        self.assertEqual(aq.check_document(Image.new("RGB", (400, 300), "white"))["status"], aq.NO_QR)


SPEC_SAMPLE = ROOT / "dataset" / "private" / "uidai_spec_sample_qr.txt"


@unittest.skipUnless(SPEC_SAMPLE.exists(), "UIDAI spec sample not in dataset/private/")
class SpecSampleTests(unittest.TestCase):
    """Structure only; asserts never print decoded values."""

    def test_spec_sample_structure(self):
        p = aq.parse_secure_qr(SPEC_SAMPLE.read_text().strip())
        self.assertEqual(len(p["fields"]), 16)
        self.assertEqual(p["hash_blocks"], 1)
        self.assertIsNotNone(p["generated_at"])
        self.assertIsNotNone(aq._photo_image(p["photo"]))
        # UIDAI's own sample is signed with an unpublished (test) key
        self.assertFalse(aq.verify_signature(p["signed_data"], p["signature"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
