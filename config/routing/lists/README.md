# Routing list inputs

The source handoff contains two different revisions of the Client Whitelist
inputs. The archive's `whitelist.py` is the older baseline (33 DLC tags,
35 manual domains and 9 Telegram CIDRs). The supplied `vpn-rebuild-guide.md`
is the newer target (34 / 41 / 18): it adds the `google` DLC tag, six manual
domains and nine YouTube/Google CIDRs. Both source hashes and count sets are
recorded in `sources/client-whitelist.yaml`; current generation follows the
guide, not the older archive arrays.

The following inputs are migrated:

- `custom/client-extra-domains.txt` — 41 explicit domain suffixes
- `custom/client-extra-cidrs.txt` — 18 IPv4 networks
- `custom/ru-hosts-outside-ru.txt` — all 16 RU allow exceptions from
  `server_bh.py`
- `geo/ru-domain-suffix.txt` — the 8 domain suffixes from the server guard;
  `geosite:category-ru` remains a separate Xray geodata rule
- `router/curated.txt` — original manually curated router list, preserved
  byte-for-byte with its source SHA-256

The handoff does **not** contain the external IPdeny `ru.zone` snapshot. The
18 proxy CIDRs must not be generated into a trusted Client Whitelist until a
separate, validated `ru.zone` file is provided. The expander requires at least
1,000 unique valid IPv4 CIDRs and rejects any overlap between a client proxy
range and the RU blocklist. A missing, malformed, incomplete or overlapping
source causes a hard failure before API preview/apply.

The DLC-derived `services/client-whitelist.txt` is generated locally by
`lib/routing/whitelist/dlc.py` from the exact pinned
`v2fly/domain-list-community` commit plus the guide's manual domains/CIDRs.
It belongs under runtime state (for example
`/var/lib/server-deployment/routing/lists/services/client-whitelist.txt`),
not in Git. Its adjacent `.manifest.json` records output SHA-256, source
archive/guide hashes, DLC commit and `ru.zone` validation evidence. Consumers
must call `load_generated_expansion()` (or perform the same checksum and
provenance checks) rather than trusting a bare text file.

The Guard still lacks its full RU IPv4/IPv6 source database. The handoff only
documents the IPdeny IPv4 `ru.zone` path; no IPv6 dataset is included. This
must remain an explicit gap until a separate source-managed IP database stage
validates and atomically promotes the chosen IPv4/IPv6 policy.

A profile cannot pass strict validation until all referenced files exist,
contain valid entries and are non-empty. This fail-closed behavior is deliberate.
