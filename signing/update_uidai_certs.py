"""
Downloads UIDAI's public certificates for verifying the Aadhaar Secure QR
signature into certs_public/uidai/ and rewrites certs_public/uidai/SOURCES.md.

Source page (official): https://uidai.gov.in/en/data-and-download
  "Offline e-KYC public key certificates: Please find the Public key
   certificate details for Validating the digital signature of Aadhaar
   Paperless Offline e-KYC and Secure QR Code."
That page lists the five "Paperless Offline e-KYC" keys and two keys under
"Secure QR Code". Together they cover 2017-04 to 2029-02 without gaps.
All seven are kept, because a printed card keeps the QR it was printed with.

Network note: uidai.gov.in / backend.uidai.gov.in only complete a TLS 1.2
handshake with older cipher suites that OpenSSL 3 blocks by default, so the
context lowers the cipher security level. Certificate and hostname
verification stay ON.

Usage:
    python signing/update_uidai_certs.py
"""
import hashlib
import ssl
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "certs_public" / "uidai"
PAGE = "https://uidai.gov.in/en/data-and-download"
BASE = "https://backend.uidai.gov.in/get/files/media/document/2026-07/"
CERTS = [  # (file name, section on the official page, expiry as listed there)
    ("uidai_offline_publickey_2026.cer", "Paperless Offline e-KYC", "03 Feb 2029"),
    ("uidai_offline_publickey_17022026.cer", "Paperless Offline e-KYC", "17 Feb 2026"),
    ("uidai_offline_publickey_26022021.cer", "Paperless Offline e-KYC", "27 Feb 2024"),
    ("uidai_offline_publickey_29032019.cer", "Paperless Offline e-KYC", "28 Feb 2021"),
    ("uidai_offline_publickey_26022019.cer", "Paperless Offline e-KYC", "09 April 2019"),
    ("uidai_12_06_18_cer.cer", "Secure QR Code", "07 June 2021"),
    ("uidai_prod_cdup.cer", "Secure QR Code", "07 June 2020"),
]


def tls_context():
    ctx = ssl.create_default_context()           # verification stays on
    ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def fetch(url, ctx):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60, context=ctx) as r:
        return r.read()


def load_cert(data):
    return x509.load_pem_x509_certificate(data) if b"BEGIN CERT" in data \
        else x509.load_der_x509_certificate(data)


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    ctx = tls_context()
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    rows = []
    for name, section, listed_expiry in CERTS:
        url = BASE + name
        data = fetch(url, ctx)
        cert = load_cert(data)                         # refuse anything that is not a certificate
        (DEST / name).write_bytes(data)
        cn = cert.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)[0].value
        rows.append(f"| `{name}` | {section} | {cn} | {cert.not_valid_before_utc:%Y-%m-%d} | "
                    f"{cert.not_valid_after_utc:%Y-%m-%d} (page: {listed_expiry}) | "
                    f"RSA-{cert.public_key().key_size} | {url} | "
                    f"`{hashlib.sha256(data).hexdigest()}` |")
        print(f"{name:40} {cn:50} {cert.not_valid_before_utc:%Y-%m-%d} -> "
              f"{cert.not_valid_after_utc:%Y-%m-%d}  fp {cert.fingerprint(hashes.SHA256()).hex()[:16]}")
    md = [
        "# UIDAI public certificates (Aadhaar Secure QR signature)", "",
        f"Downloaded {today} (UTC) by `signing/update_uidai_certs.py` from the official page",
        f"{PAGE}, which lists them for \"Validating the digital signature of Aadhaar",
        "Paperless Offline e-KYC and Secure QR Code\".", "",
        "Cross-check: the production \"DS Unique Identification Authority of India\" certificates",
        "bundled in UIDAI's own Windows reader (https://uidai.gov.in/images/authDoc/QrCodeReaderV4.2.msi)",
        "have the same fingerprints as the 2017-2024 entries below.", "",
        "| file | section on page | subject CN | valid from | valid to | key | source URL | sha256 (file) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |", *rows, "",
        "Not included: `okyc-publickey.cer` linked from https://uidai.gov.in/en/aadhaar-paperless-offline-e-kyc.",
        "It is a self-signed `CN=hcl-aua` test certificate that expired 2019-01-03, not a UIDAI signing key.",
    ]
    (DEST / "SOURCES.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"wrote {DEST / 'SOURCES.md'}")


if __name__ == "__main__":
    main()
