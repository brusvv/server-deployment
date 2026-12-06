# Routing list inputs

The reviewed source handoff has been imported with its exact provenance:

- client extra domains and CIDRs from `whitelist.py`;
- all 16 original RU allow exceptions and the exact RU domain rules from
  `server_bh.py`;
- the curated router list, preserved byte-for-byte and checked against its
  original SHA-256.

The DLC-derived `services/client-whitelist.txt` is generated locally by
`lib/routing/whitelist/dlc.py` from the exact pinned
`v2fly/domain-list-community` commit plus the handoff's manual domains/CIDRs.
It belongs under runtime state (for example
`/var/lib/server-deployment/routing/lists/services/client-whitelist.txt`),
not in Git. Its source checkout and generated output must be verified before
strict Routing Profile validation.

The handoff does not include a RU IPv4/IPv6 source database or the local
`ru.zone` snapshot. Those datasets are not fabricated from CIDR counts or
the router's curated list. The Guard cannot be applied until a later
source-managed IP database stage downloads, validates, timestamps and
atomically promotes both families according to an explicit IPv6 policy.

A profile cannot pass strict validation until all referenced files exist,
contain valid entries and are non-empty. This fail-closed behavior is deliberate.
