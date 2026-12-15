# UIDAI public certificates (Aadhaar Secure QR signature)

Downloaded 2026-12-15 (UTC) by `signing/update_uidai_certs.py` from the official page
https://uidai.gov.in/en/data-and-download, which lists them for "Validating the digital signature of Aadhaar
Paperless Offline e-KYC and Secure QR Code".

Cross-check: the production "DS Unique Identification Authority of India" certificates
bundled in UIDAI's own Windows reader (https://uidai.gov.in/images/authDoc/QrCodeReaderV4.2.msi)
have the same fingerprints as the 2017-2024 entries below.

| file | section on page | subject CN | valid from | valid to | key | source URL | sha256 (file) |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `uidai_offline_publickey_2026.cer` | Paperless Offline e-KYC | DS Unique Identification Authority of India 06 | 2026-02-03 | 2029-02-03 (page: 03 Feb 2029) | RSA-2048 | https://backend.uidai.gov.in/get/files/media/document/2026-07/uidai_offline_publickey_2026.cer | `1ea1c3468af581964056203264d470c14b890f928aea72eff611637d88f36a26` |
| `uidai_offline_publickey_17022026.cer` | Paperless Offline e-KYC | DS Unique Identification Authority of India 05 | 2024-02-21 | 2026-02-16 (page: 17 Feb 2026) | RSA-2048 | https://backend.uidai.gov.in/get/files/media/document/2026-07/uidai_offline_publickey_17022026.cer | `68607e079d81ecbf7368b07b1ab5317f1f006934016feef9393cbbb7b9dd49f7` |
| `uidai_offline_publickey_26022021.cer` | Paperless Offline e-KYC | DS UNIQUE IDENTIFICATION AUTHORITY OF INDIA 05 | 2021-02-26 | 2024-02-27 (page: 27 Feb 2024) | RSA-2048 | https://backend.uidai.gov.in/get/files/media/document/2026-07/uidai_offline_publickey_26022021.cer | `288475ef50ac1e73550f487062ef6a8a9580310dd1e312d069faaa1331e4847f` |
| `uidai_offline_publickey_29032019.cer` | Paperless Offline e-KYC | DS UNIQUE IDENTIFICATION AUTHORITY OF INDIA 04 | 2019-03-15 | 2021-02-28 (page: 28 Feb 2021) | RSA-2048 | https://backend.uidai.gov.in/get/files/media/document/2026-07/uidai_offline_publickey_29032019.cer | `89208e69e3da86679e0d7e0cc6e31cfc2f0d6b6d6ac996694ef631044bcd180d` |
| `uidai_offline_publickey_26022019.cer` | Paperless Offline e-KYC | DS UNIQUE IDENTIFICATION AUTHORITY OF INDIA 03 | 2017-04-27 | 2019-04-09 (page: 09 April 2019) | RSA-2048 | https://backend.uidai.gov.in/get/files/media/document/2026-07/uidai_offline_publickey_26022019.cer | `b6696efb937378db01a1f3306cc9aa6e309d6e9337921d5ba207274f798bb857` |
| `uidai_12_06_18_cer.cer` | Secure QR Code | DS UNIQUE IDENTIFICATION AUTHORITY OF INDIA 7 | 2018-06-08 | 2021-06-07 (page: 07 June 2021) | RSA-2048 | https://backend.uidai.gov.in/get/files/media/document/2026-07/uidai_12_06_18_cer.cer | `3e6a1503f302a7c33b182dd20e0a6853eef77bbb24acc98c91cf16f678d8a977` |
| `uidai_prod_cdup.cer` | Secure QR Code | DS UNIQUE IDENTIFICATION AUTHORITY OF INDIA 4 | 2017-06-08 | 2020-06-07 (page: 07 June 2020) | RSA-2048 | https://backend.uidai.gov.in/get/files/media/document/2026-07/uidai_prod_cdup.cer | `d69bc1630b3dd70c262ad293eea5ecfbff99f3d757c98daa2a53b81925a695fe` |

Not included: `okyc-publickey.cer` linked from https://uidai.gov.in/en/aadhaar-paperless-offline-e-kyc.
It is a self-signed `CN=hcl-aua` test certificate that expired 2019-01-03, not a UIDAI signing key.
