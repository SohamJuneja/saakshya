# Aadhaar Secure QR: format and verification

Reference for `app/aadhaar_qr.py` (Layer 6, Document check).

## Sources

| What | URL | Status (checked 2026-12-15) |
| --- | --- | --- |
| **Secure QR Code Specification, March 2019, "Version 0"** (UIDAI, 8 pages) | https://uidai.gov.in/images/resource/User_manulal_QR_Code_15032019.pdf | 404 on uidai.gov.in now. Read from the Internet Archive copy of that exact UIDAI URL: http://web.archive.org/web/20260710134716/https://uidai.gov.in/images/resource/User_manulal_QR_Code_15032019.pdf. The old UIDAI reader page linked it as "Click here for Secure QR code specification" (archived 2022-07-23). Despite the file name, the cover says "SECURE QR CODE SPECIFICATION". |
| UIDAI certificates "for Validating the digital signature of Aadhaar Paperless Offline e-KYC and Secure QR Code" | https://uidai.gov.in/en/data-and-download | Live. 7 certificates saved in `certs_public/uidai/` (see its `SOURCES.md`). |
| UIDAI Secure QR reader page (fields, "2048 bit digital signature") | https://uidai.gov.in/en/qr-code-reader | Live. No longer links the specification. |
| UIDAI Windows QR reader v4.2 (used only to cross-check certificates) | https://uidai.gov.in/images/authDoc/QrCodeReaderV4.2.msi | Live. Its bundled production certificates match the downloaded ones. |
| OVSE Playbook (where Secure QR appears: letter, PVC card, e-Aadhaar, mAadhaar, Aadhaar App) | https://uidai.gov.in/images/OVSE_Playbook.pdf | Live. No format details. |

Network note: uidai.gov.in only negotiates TLS 1.2 with older cipher suites;
see `signing/update_uidai_certs.py`.

No newer specification (for example of a "V2" QR) was found on uidai.gov.in.
Everything marked **unclear** below is not settled by an official source.

## Decoding (spec section 3.2, confirmed on the spec's own sample)

1. The QR holds a **decimal number** as text (about 3,100 digits in the sample).
2. Convert it to a big integer, then to a **big-endian byte array**.
   *Unclear in spec*: byte order and sign handling are not stated (the spec
   says "Convert the Big Integer into byte array"). Big-endian, unsigned,
   minimal length works on the sample.
3. **Decompress**. *Unclear in spec*: the algorithm is not named. The sample
   is **gzip** (header `1f 8b 08`).
4. The decompressed bytes are laid out as:

```
[text field 1] FF [text field 2] FF ... [text field 16] FF [photo][hash(es)][signature]
```

## Field layout (spec 2.2 / 3.1)

Text fields are separated by the byte **255 (0xFF)** and decoded as
**ISO-8859-1** (spec 3.2). In order:

| # | Field | Notes |
| --- | --- | --- |
| 1 | Email_mobile_present_bit_indicator | `0`..`3`, see hashes below |
| 2 | referenceId | last 4 digits of the Aadhaar number + a 17-digit timestamp. **Spec says `DDMMYYYYHHMMSSsss`; the spec's own sample is `YYYYMMDDHHMMSSsss`.** Parse defensively. |
| 3 | name | |
| 4 | date of birth | sample format `DD-MM-YYYY`. *Unclear*: format not specified; year-of-birth-only values may exist. |
| 5 | gender | single letter in the sample. *Unclear*: allowed values not listed. |
| 6-16 | care of, district, landmark, house, location, pin code, post office, state, street, sub district, VTC | address parts; may be empty |

After the VTC delimiter:

- **Photo**: "highly compressed including face only in JP2000 format", with
  **no delimiter** (spec 2.2). In the sample it is a raw JPEG 2000
  **codestream** (starts `FF 4F FF 51`, ends `FF D9`), 60x60 px, 883 bytes.
  Because the photo starts with `FF`, splitting the whole array on `FF` is
  wrong: only the first 16 delimiters separate text.
- **Email hash, mobile hash**: 32 bytes each, present depending on the indicator.
- **Signature**: the last **256 bytes**.

### Hashes and the indicator: the spec contradicts itself

- Sections 2.2 and 3.1: `1` = only email, `2` = only mobile, `3` = both.
- Section 3.2: "if 1 then only mobile is present ... if 2 then only email".
- Both agree on the count: `0` = no hash, `1`/`2` = one 32-byte hash,
  `3` = two (mobile is the 32 bytes right before the signature, email the
  32 bytes before that). The sample has indicator `2` and exactly one
  32-byte block between photo and signature.
- Hashing (spec 3.2): SHA-256 of the mobile/email, repeated N times where N
  is the last digit of the Aadhaar number (0 or 1 = once). *Unclear*: exact
  input string (any salt or share code) is not given. Saakshya does not
  use the hashes.

## Signature (spec 3.2)

- **Signed bytes**: the decompressed byte array **with the last 256 bytes
  removed**, i.e. every text field, delimiter, photo byte and hash.
- **Algorithm**: `SHA256withRSA` (RSA PKCS#1 v1.5 with SHA-256). Keys are
  RSA-2048, matching "2048 bit digital signature" on the reader page.
- **Key**: UIDAI's public certificates in `certs_public/uidai/`. The QR does
  not name its key, so the verifier tries all seven and reports which one
  matched. Each key covers a period; a card printed in 2019 keeps a QR
  signed with the 2019 key.

| key (subject CN) | valid |
| --- | --- |
| DS UIDAI 03 | 2017-04-27 to 2019-04-09 |
| DS UIDAI 4 (listed under "Secure QR Code") | 2017-06-08 to 2020-06-07 |
| DS UIDAI 7 (listed under "Secure QR Code") | 2018-06-08 to 2021-06-07 |
| DS UIDAI 04 | 2019-03-15 to 2021-02-28 |
| DS UIDAI 05 | 2021-02-26 to 2024-02-27 |
| DS UIDAI 05 (renewed) | 2024-02-21 to 2026-02-16 |
| DS UIDAI 06 | 2026-02-03 to 2029-02-03 |

**The spec's sample signature does not verify against any published UIDAI
key** (tried all 7, plus all 12 certificates in the official reader app;
raw RSA recovery gives no PKCS#1 block). It was most likely signed with an
unpublished test key. So signature verification against UIDAI keys is
implemented exactly as specified but **has not yet been confirmed on a real
Aadhaar QR**. The first real test is the one in "Testing on your own
Aadhaar" below.

## Versions

- The only official specification found is "Version 0" (March 2019). Its
  first field is the indicator digit.
- QRs whose first field is a version marker (`V2`, possibly later) are
  described by secondary sources, not by any UIDAI document found. *Unclear*:
  their extra fields. Saakshya detects a leading `V<n>` field, records the
  version, and maps the 16 known fields after it. It locates the photo by the
  JPEG 2000 start marker instead of by field count, so any extra text fields
  are kept as "extra" without interpretation. The signature rule (last 256
  bytes over everything before) is independent of the field layout.
- The pre-2019 "old" QR held unsigned XML (`<PrintLetterBarcodeData .../>`).
  It is reported as `QR_NOT_AADHAAR` (cannot be verified).

## What a valid signature does and does not prove

A valid signature proves the QR content was issued by UIDAI and has not
changed. It does **not** prove that the printed name, number or photo on the
card match the QR: a genuine QR can be pasted onto a forged card. The app
therefore shows the QR's photo and masked details next to the uploaded image
for a human to compare.

## Testing on your own Aadhaar

Only on your own laptop. Files go in `dataset/private/` (git-ignored).

1. **e-Aadhaar PDF**: download it from https://myaadhaar.uidai.gov.in
   ("Download Aadhaar"). Save it as `dataset/private/eaadhaar.pdf`.
2. **Card photo**: photograph the printed card or letter with your phone:
   flat, in good light, QR in focus and filling at least about a third of the
   frame (the QR should be 400 px or more wide). Save it as
   `dataset/private/card_photo.jpg`.
3. Run (from the repo root, with the venv):

   ```
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   .venv\Scripts\python.exe analysis\check_aadhaar.py dataset\private\eaadhaar.pdf
   .venv\Scripts\python.exe analysis\check_aadhaar.py dataset\private\card_photo.jpg --save-photo
   ```

   For the PDF you are prompted for the password (first 4 letters of the
   name in CAPITALS + year of birth). Optional `pip install pypdfium2` lets
   it also render whole pages if the embedded image is not found.
4. In the app: `set SAAKSHYA_AADHAAR=on` (PowerShell: `$env:SAAKSHYA_AADHAAR="on"`),
   then `streamlit run app/saakshya_app.py` and upload the card photo (for the
   PDF, upload a screenshot of the page or the `--save-photo`-style render).

**Expected for a genuine Aadhaar**: `status: SIGNATURE_VALID`, your name's
initial with `***`, your year of birth, the last 4 digits of your Aadhaar as
"ref ID ends", the date the QR was generated, the matching key (a recent
e-Aadhaar should match `uidai_offline_publickey_2026.cer`, DS ... 06; an
older card the key valid when it was printed), and `QR photo decoded: True`.
In the app: the normal verdict plus the first reason "Aadhaar QR signed by
UIDAI: genuine data" and the QR photo next to your image.

**If it says `SIGNATURE_INVALID` on your genuine Aadhaar**, that is a bug in
our reading of the format, not a forgery: note the version and "QR
generated" date it prints (both masked-safe) and the QR attempt, and do not
treat FORGED DOCUMENT as reliable until this is resolved. This first real
test is what confirms the signature step against UIDAI's keys.

`NO_QR` means the QR could not be read: retake the photo closer and sharper.

## Privacy rules in this repo

- Real Aadhaar files and anything decoded from them live only in
  `dataset/private/` (git-ignored). Never commit them.
- Console output and the app mask the name (first letter + `***`), show only
  the year of birth and the last 4 digits of the reference ID.
- The document check is off unless `SAAKSHYA_AADHAAR=on`.
