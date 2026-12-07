# Routing & Protection configuration

`profiles/` contains versioned routing-policy templates. They are separate from
installation profiles and are loaded by `lib/routing/profiles/`.

`sources/` stores the exact provenance manifest extracted from the reviewed
`vpn-handoff.tar.gz`. The manifest preserves the original file hashes, the
actual source-code list values and the pinned DLC source. It is not a set of
runtime secrets and contains no panel token or template UUID.

`lists/` is the source-of-truth area for domain and CIDR inputs. The following
source files have been migrated value-for-value against the supplied
`vpn-rebuild-guide.md`, whose SHA-256 is recorded in the source manifest:

- `custom/client-extra-domains.txt` — all 41 guide `EXTRA_DOMAINS`, represented
  explicitly as suffix rules.
- `custom/client-extra-cidrs.txt` — all 18 guide IPv4 CIDRs (Telegram and
  YouTube/Google).
- `custom/ru-hosts-outside-ru.txt` — all 16 original `ALLOW_DOMAINS` entries,
  represented explicitly as suffix rules; the raw bare-name values remain
  recorded in `sources/server-guard.yaml`.
- `geo/ru-domain-suffix.txt` — the 8 domain-suffix entries from the server
  guard; `geosite:category-ru` remains a separate Xray geodata rule.
- `router/curated.txt` — the original manually curated router list, preserved
  byte-for-byte with its source SHA-256.

The original archive's `whitelist.py` is an older baseline (33 DLC tags,
35 extra domains, 9 CIDRs). The guide is the current target (34 / 41 / 18):
it adds the `google` DLC tag, six explicit domains and nine YouTube/Google
CIDRs. Both source hashes and both count sets are preserved in
`sources/client-whitelist.yaml`; the newer guide values are used for generation.

The pinned source `v2fly/domain-list-community` release is expanded by
`lib/routing/whitelist/dlc.py`. It reads only a local Git checkout at the exact
pinned commit, rejects dirty or substituted checkouts, recursively expands
`include:`, preserves `domain:` suffix and `full:` exact semantics, ignores
`regexp:`/`keyword:`, and fails closed on a missing tag. Before accepting any of the 18 proxy CIDRs,
it also requires a complete IPv4 `ru.zone` snapshot (at least 1,000 unique
records) and proves that none overlap the RU blocklist. The generated list and
its private SHA-256/provenance sidecar are written into runtime state; neither
is committed into this tracked source tree.

A profile that references a list is not ready to apply until every referenced
file exists, is a regular file inside the selected runtime lists root, contains
valid entries of the expected family, and is non-empty. Incomplete RU IP data,
DLC and API credentials are not silently replaced with partial policy.

Client Whitelist now has five format renderers and a separate Remnawave API
manager at `lib/routing/whitelist/api.py`. It discovers `XRAY_JSON`,
`SINGBOX`, `MIHOMO`, `STASH` and `CLASH` templates from the Panel list API;
when more than one exists for a type, an exact name selector is required.
Preview is read-only. Apply backs up all five original fields, re-checks each
template immediately before PATCH, reads each update back, and attempts
reverse-order compensating rollback on any failure.

### Selectable domain-list providers

The default provider remains the manifest-pinned
`v2fly/domain-list-community`. The Manage server menu also offers
`RoscomVPN Geosite` and a custom public GitHub repository.

The selected provider is stored outside the tracked repository at
`/var/lib/server-deployment/routing/sources/domain-provider.yaml` (0700
directory / 0600 file). Selection resolves the chosen branch/ref to one full
40-character commit SHA. Every provider uses its own checkout path; an existing
checkout is never reset or repurposed for another upstream.

RoscomVPN Client Whitelist exposes only proxy-oriented categories that are
currently domain/full compatible: `youtube`, `google-play`, `telegram`,
`twitch` and `twitch-ads`. Direct-only categories such as `category-ru`
and `whitelist` are intentionally not offered as proxy sources. Categories
containing `keyword:` or `regexp:` (including some current lists such as
GitHub and `category-geoblock-ru`) are rejected for alternative providers
rather than silently losing rules: Client Whitelist renderers currently share
the suffix/exact/CIDR data model.

A custom repository must be a public GitHub HTTPS repository with a
`data/` directory. Each selected tag is a file at `data/<tag>`; supported
entries are `domain:<suffix>`, `full:<hostname>` and `include:<other-tag>`.
Unsupported `keyword:` and `regexp:` directives fail closed. For the custom
repository you created, add these tag files to
`https://github.com/brusvv/routing-sources` before selecting it for list
generation. Switching provider invalidates the previously generated artifact;
run **Prepare source → Preview → Build** again before any template preview/apply.

### Runtime source editing

The Manage server menu includes **Routing & Protection → View active Whitelist
sources** and **Edit Whitelist domain sources**. The editor manages three
source inputs without modifying the tracked repository:
- the DLC tag selection (the repository and full commit remain pinned);
- custom suffix/exact domains for Client Whitelist;
- additional IPv4 CIDRs for Client Whitelist.

The active override is stored at
`/var/lib/server-deployment/routing/sources/client-whitelist-overrides.yaml`
with directory mode `0700` and file mode `0600`. The editor validates domain
syntax, IPv4 CIDRs, duplicate/covered entries and every DLC tag against the
already-prepared pinned checkout. It shows a diff and requires the operator to
type `SAVE`. Replacing an existing override first creates a private backup
under `/var/lib/server-deployment/routing/backups/domain-sources/`.

The override SHA-256 is included in generated-list provenance. Changing any
source makes an earlier generated list stale; Client Whitelist preview/apply
rejects it until a new list is generated and passes the current RU-zone overlap
check. The editor does not update the Panel, subscription templates, Xray
Config Profiles or nftables. Server RU Guard's domain rules and its
outside-RU ALLOW list remain a separate source file.

The management menu separates domain-source lifecycle, client subscription delivery, server protections, and source auto-update. The Client Subscriptions submenu uses the existing Xray template inspector and Client Whitelist preview; Response Rules, HWID limits, and extra-path controls are reserved menu entries only until their API scopes and mock-Panel contracts are implemented. Do not reuse the Client Whitelist template token for subscription settings: the latter requires a separate least-privilege consumer.\n\nThe API manager consumes only a generated whitelist accepted by
`load_generated_expansion()`. It uses a dedicated Server Deployment token
stored at `/var/lib/server-deployment/remnawave/client-whitelist-api.json`,
scoped only to the exact Subscription Template list/detail/update endpoints.
The Config Profile token remains in `remnawave/api.json`; neither token reuses
eGamesAPI's Subscription Page token. The Manage server menu now exposes
read-only status, pinned DLC preparation, local list generation and
Subscription Template preview. Live Apply remains a separate explicit
operation and is not part of this first Manage integration increment. Tests
use a mock Panel and do not prove compatibility with the currently deployed
Panel version.

Server Xray RU Guard now has a standalone preview/apply CLI with source-owned
rule generation, DNS/RU-zone validation and compensating Config Profile
rollback. Transactional IPv4 nftables RU Guard now has a standalone preview/apply
CLI, private backup, nft -c preflight, owned-table replacement, persistence hook,
mode enforcement (`0644` rules / `0755` hook) and rollback. Neither is yet a management-menu or installer stage. Live kernel
acceptance, full IPv6 dataset, Router Export management and Extended+ installer
integration remain separate implementation increments. The shipped policy files do not assert that live routing rules
have been installed.
