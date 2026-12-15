# Public C2PA trust anchors

Downloaded 2026-12-15 (UTC) by `signing/update_trust_list.py`. Re-run that script to refresh.

| file | what it is | certificates | source | sha256 |
| --- | --- | ---: | --- | --- |
| `c2pa_trust_list.pem` | Official C2PA Trust List: root CAs of the C2PA Conformance Program | 34 | https://raw.githubusercontent.com/c2pa-org/conformance-public/main/trust-list/C2PA-TRUST-LIST.pem | `62673a9e68e30f95...` |
| `cc_anchors.pem` | contentcredentials.org/verify interim trust list: root CAs | 27 | https://contentcredentials.org/trust/anchors.pem | `db57e50b9bd4e4c7...` |
| `cc_allowed.pem` | contentcredentials.org/verify allowed end-entity signing certificates | 115 | https://contentcredentials.org/trust/allowed.pem | `dfe328032e56f98b...` |
| `cc_store.cfg` | contentcredentials.org/verify allowed Extended Key Usage OIDs | - | https://contentcredentials.org/trust/store.cfg | `1044c30a906b0c9c...` |
