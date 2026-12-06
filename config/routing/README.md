# Routing & Protection configuration

`profiles/` contains versioned routing-policy templates. They are separate from
installation profiles and are loaded by `lib/routing/profiles/`.

`sources/` stores the exact provenance manifest extracted from the reviewed
`vpn-handoff.tar.gz`. The manifest preserves the original file hashes, the
actual source-code list values and the pinned DLC source. It is not a set of
runtime secrets and contains no panel token or template UUID.

`lists/` is the source-of-truth area for domain and CIDR inputs. The following
source files have been migrated byte-for-byte or value-for-value with their
originals checked against SHA-256:

- `custom/client-extra-domains.txt` — the 35 literal `EXTRA_DOMAINS` entries
  from the original `whitelist.py`, represented explicitly as suffix rules.
- `custom/client-extra-cidrs.txt` — the 9 literal Telegram IPv4 CIDRs from
  `whitelist.py`.
- `custom/ru-hosts-outside-ru.txt` — all 16 original `ALLOW_DOMAINS` entries,
  represented explicitly as suffix rules; the raw bare-name values remain
  recorded in `sources/server-guard.yaml`.
- `geo/ru-domain-suffix.txt` — the 8 domain-suffix entries from the server
  guard; `geosite:category-ru` remains a separate Xray geodata rule.
- `router/curated.txt` — the original manually curated router list, preserved
  byte-for-byte with its source SHA-256.

The pinned source `v2fly/domain-list-community` release is expanded by
`lib/routing/whitelist/dlc.py`. It reads only a local Git checkout at the exact
pinned commit, rejects dirty or substituted checkouts, recursively expands
`include:`, preserves `domain:` suffix and `full:` exact semantics, ignores
`regexp:`/`keyword:`, and fails closed on a missing tag. The generated list
is written atomically to the root-only runtime state directory; it is not
committed into this tracked source tree.

A profile that references a list is not ready to apply until every referenced
file exists, is a regular file inside the selected runtime lists root, contains
valid entries of the expected family, and is non-empty. Incomplete RU IP data,
DLC and API credentials are not silently replaced with partial policy.

Client Whitelist expansion is now implemented offline. The five Subscription
Template renderers, Panel GET/PATCH, preview/apply/read-back, Xray Config
Profile Guard, nftables generation/application and Router Export management
remain separate implementation increments. The shipped templates are design
inputs and do not assert that live routing rules have been installed.
