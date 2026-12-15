"""
Downloads the public C2PA trust anchors into certs_public/.

Two public sources, both used by app/checks.py:

  1. Official C2PA Trust List (C2PA Conformance Program)
     https://github.com/c2pa-org/conformance-public/tree/main/trust-list
     Root certificates of certification authorities admitted to the C2PA
     conformance program. This is the long-term official list.

  2. Content Credentials trust store used by https://contentcredentials.org/verify
     https://contentcredentials.org/trust/
       anchors.pem  interim trust list (root CAs)
       allowed.pem  individually allowed end-entity signing certificates
       store.cfg    allowed certificate purposes (Extended Key Usage OIDs)

These are public certificates, so certs_public/ is committed. Re-run this
script to refresh them; it rewrites certs_public/SOURCES.md with the URLs,
download date, SHA-256 and certificate counts.

Usage:
    python signing/update_trust_list.py
"""
import hashlib
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "certs_public"

SOURCES = [
    ("c2pa_trust_list.pem",
     "https://raw.githubusercontent.com/c2pa-org/conformance-public/main/trust-list/C2PA-TRUST-LIST.pem",
     "Official C2PA Trust List: root CAs of the C2PA Conformance Program"),
    ("cc_anchors.pem",
     "https://contentcredentials.org/trust/anchors.pem",
     "contentcredentials.org/verify interim trust list: root CAs"),
    ("cc_allowed.pem",
     "https://contentcredentials.org/trust/allowed.pem",
     "contentcredentials.org/verify allowed end-entity signing certificates"),
    ("cc_store.cfg",
     "https://contentcredentials.org/trust/store.cfg",
     "contentcredentials.org/verify allowed Extended Key Usage OIDs"),
]
USER_AGENT = "saakshya-trust-list-updater/1.0"


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def count_certs(data):
    return data.count(b"-----BEGIN CERTIFICATE-----")


def main():
    DEST.mkdir(exist_ok=True)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    lines = ["# Public C2PA trust anchors", "",
             f"Downloaded {today} (UTC) by `signing/update_trust_list.py`. "
             "Re-run that script to refresh.", "",
             "| file | what it is | certificates | source | sha256 |",
             "| --- | --- | ---: | --- | --- |"]
    for name, url, what in SOURCES:
        data = fetch(url)
        if name.endswith(".pem") and count_certs(data) == 0:
            raise SystemExit(f"{url} returned no certificates, not overwriting {name}")
        (DEST / name).write_bytes(data)
        n = count_certs(data) if name.endswith(".pem") else "-"
        sha = hashlib.sha256(data).hexdigest()
        lines.append(f"| `{name}` | {what} | {n} | {url} | `{sha[:16]}...` |")
        print(f"{name:22} {n!s:>4} certs  {len(data):7d} bytes  {url}")
    (DEST / "SOURCES.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {DEST / 'SOURCES.md'}")


if __name__ == "__main__":
    main()
