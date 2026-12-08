# Review: whitelist, DLC, nftables and installation flow

**Target branch:** `feature/remnawave-api-auth-and-fresh-install`  
**Status:** investigation notes and proposed work; no production implementation implied  
**Source material:** `vpn-rebuild-guide.md` and `vpn-handoff.tar.gz` supplied for review  
**Review date:** 2026-12-06

> Scope correction: this review is about integrating the supplied whitelist / server-filtering toolkit with the existing Server Deployment branch. It is not a proposal to redesign the already-working eGamesAPI `remnawave-reverse` installation flow. Preserve that installer unless a concrete incompatibility is demonstrated.

## 1. Decisions and clarified scope

1. **Keep HTTP-01 as the current certificate method.** Do not migrate the deployment to DNS-01 / wildcard as part of this work. Review certificate renewal, renewal hooks, service availability during renewal, and failure reporting. DNS-01 may remain a future optional method, not a prerequisite.
2. **Do not automate creation of an ordinary VPN user.** The operator may create the user in Panel after installation. The setup automation may read an existing user only if a later task explicitly requires it; it must not create one by default.
3. **Do not change the working eGamesAPI installation without evidence.** The earlier duplicate-object concern was about blindly creating infrastructure objects (profile, node, Host, Squad, inbound) after an installer may already have created them. It was not a claim that the ordinary VPN user is duplicated. For the current scope, inventory what eGamesAPI already creates and leave it alone.
4. **Investigate automatic XHTTP inbound provisioning.** This is worth considering separately, but first inspect the exact pinned eGamesAPI API module / Panel API behaviour and decide whether the existing installer or a post-install integration owns it. Avoid two sources of truth.
5. **Move DLC and RU-zone validation earlier.** Make input acquisition and validation a preflight/data-preparation stage before any API template mutation or firewall application.
6. **Adopt automatic UUID/template/profile discovery.** This is a strong candidate: obtain UUIDs from the authenticated Panel API, match by stable type/name, validate cardinality, and fail closed on ambiguity. Do not hardcode deployment-specific UUIDs into Python source.
7. **Investigate, do not assume, router-list differences.** Compare generated router files with the actual client rules and determine whether any difference is intentional (e.g. curated subset for Keenetic) or accidental. Keep the manually curated list concept distinct from a full generated list.
8. **Clarify update semantics.** The DLC list and IPdeny RU zone are external source data and may change; the Python generators do not necessarily refresh them. Separate “update upstream source data” from “regenerate configs from already pinned local data”. Avoid unreviewed updates on every install.
9. **Deeply investigate all five subscription generators.** In particular: YAML rule ordering and fallback placement, sing-box schema/version compatibility, ownership of generated rules, preservation of user rules, API partial-apply behaviour, and validation against actual target client versions.
10. **Treat versions.lock / immutable image pinning as future work.** Useful for reproducibility, but not a first-priority blocker for the whitelist/nftables work. Do not expand this task into a general installer refactor.
11. **Study transactional apply and rollback.** Before changing Panel templates or Config Profiles, snapshot originals, prepare all output locally, validate it, apply carefully, read back and compare; define compensating rollback for partial API failure. This is investigation/design first.
12. **Check Xray `domain:` semantics rather than mechanically replacing it.** The supplied guide explicitly cautions against relying on broad domain matching and carefully distinguishes `domain:` suffix rules from `full:` exact rules in DLC expansion. Do not change prefixes until behaviour is proven against the actual Xray version and target domains. The earlier observation about bare entries in `server_bh.py` needs a focused test, not an unconditional conclusion.

## 2. Current supplied toolkit: responsibility map

The handoff contains the following components:

| File / input | Intended role | Important boundary |
|---|---|---|
| `whitelist.py` | Expands DLC + extras and patches five Remnawave subscription templates | Client-side route generation only |
| `server_bh.py` | Patches RU/domain/IP rules in one Xray Config Profile | Server-side Xray routing only |
| `gen_ru_guard.py` | Generates nftables IPv4 filtering from IPdeny `ru.zone` | Kernel firewall layer; independent from Xray |
| `router_list.py` | Generates router-consumable lists | Router policy export; not the same thing as a client subscription |
| `router-curated.txt` | Manually curated subset for convenient router rules | Static/manual list; should not silently be treated as generated full coverage |
| `dlc/data/` | Local checkout of `v2fly/domain-list-community` | External source data; pin its commit |
| `ru.zone` | IPdeny IPv4 country-zone data | External source data; validate and preserve last-known-good copy |

Do not merge these responsibilities into one opaque script. Prefer a small orchestrator that calls narrow, testable stages.

## 3. Current behaviour and findings to verify

### 3.1 DLC expansion and source-data consistency

The guide describes recursive `include:` expansion, discarding unsupported `regexp:` / `keyword:` entries and preserving the distinction between `domain:` suffixes and `full:` exact matches.

The guide's stated target values are:
- 34 DLC tags;
- 41 extra domains;
- 18 extra CIDRs;
- 2,921 suffixes from DLC;
- 2,953 suffixes after extras;
- 282 exact domains;
- 3,235 total domain entries.

A prior static comparison of the supplied archive reported different code-level counts: 33 DLC tags, 35 extra domains and 9 CIDRs. Treat this as a reproducible discrepancy to confirm with automated tests, not as a reason to edit the lists blindly. First determine whether the guide and archive represent different revisions or whether values were accidentally omitted.

**Required improvements to investigate:**
- strict failure if the DLC checkout is absent, incomplete, malformed or missing any required tag;
- pin and record the DLC commit;
- deterministic expansion and sorting;
- explicit count / diff report against the previous manifest;
- no Panel API writes when source validation fails;
- stage new source data in a temporary directory, validate, then promote atomically;
- preserve the last-known-good data on download or validation failure.

A missing DLC directory must never degrade silently into a tiny partial whitelist.

### 3.2 Does the data update automatically?

Distinguish these operations:

- **Fetch/update DLC:** update the Git checkout to a selected commit/ref.
- **Fetch/update RU zone:** download a new IPdeny snapshot.
- **Regenerate:** run generators against the already stored local inputs.
- **Apply:** mutate Panel templates, Config Profile or nftables.

These are not interchangeable. The generators should be deterministic and offline-capable when given fixed local data. Routine installation should use a reviewed/pinned input snapshot; source refresh should be explicit (or a separately scheduled maintenance task), produce a diff, validate, and only then be applied.

Add manifest fields such as source URL, commit or fetch timestamp, SHA-256, line count, parsed record count, and generator version. Do not use line counts alone as proof of validity.

### 3.3 Client whitelist versus router lists

The guide says `router-domains.txt` is the full flat domain set, `router-sites.txt` is grouped by tags, and `router-curated.txt` is a compact manually selected list. The archive has a separate static `router-curated.txt`, while the generator may produce only two outputs.

Do a record-level comparison:
- normalized domain suffixes;
- exact domains;
- IPv4 CIDRs;
- service/tag provenance;
- duplicates and intentional omissions.

Decide whether router output should include IP CIDRs in a companion file, since a plain domain list cannot represent Telegram MTProto / YouTube IP-only cases. Do not assume the curated router file must equal the full subscription rules; it may intentionally be smaller because router platforms have different matching semantics and operational constraints.

### 3.4 Five subscription template generators

Investigate each target independently; do not rely on one generic YAML/JSON assumption.

**Xray JSON**
- confirm generated whitelist rules precede the direct catch-all;
- preserve unrelated user rules;
- confirm `IPOnDemand` and the domain/IP rule order using the pinned Xray core;
- validate with the actual generated subscription payload, not only a local fragment.

**Clash / Mihomo / Stash**
- ensure `MATCH,DIRECT` is the final effective rule, never before preserved rules;
- preserve existing user rules and rule providers;
- verify the real proxy-group name generated by the subscription renderer (the guide names `→ Remnawave`);
- test with each target application's supported schema/version.

**sing-box**
- pin or explicitly support a version range;
- validate the current route rule schema and actions;
- do not delete arbitrary user rules simply because they contain an `outbound` field;
- do not depend on private marker keys being accepted by sing-box;
- preserve rule order and unrelated route settings.

**Ownership model**
- define exactly which generated block / rule IDs the toolkit owns;
- update only owned content;
- reject ambiguous or malformed existing templates rather than broad-deleting rules by type;
- make repeated generation idempotent.

**Apply model**
- read and back up all five original templates first;
- render all five locally;
- validate all five before the first API write;
- apply one at a time with recorded old/new values;
- read back and verify;
- if a later write fails, perform a compensating restore of templates already changed and report rollback status.

Remnawave does not provide a single cross-template transaction; describe this as orchestrated rollback, not a true atomic transaction.

### 3.5 Xray server profile rules and `domain:` versus `full:`

The guide intentionally distinguishes:
- `domain:` — suffix-style matching;
- `full:` — exact host matching.

It warns not to turn exact `full:` entries into suffixes. That warning is valid and must remain.

The separate `server_bh.py` allow-list uses bare entries while its comments describe suffix matching. The earlier review flagged this as suspicious. However, do not blindly prefix every item with `domain:`: inspect the exact Xray version's matching semantics and reproduce cases for:
- exact host;
- subdomain;
- a larger unrelated hostname containing the same substring;
- Unicode/punycode domains;
- trailing-dot / normalized case handling.

Create explicit tests for the intended allow-list semantics and encode the chosen match form accordingly. Keep rule priority (allow exceptions before broad RU-domain block) and verify that nftables still blocks destinations whose resolved IPs are in the RU zone.

Also verify that `geoip:private` and `bittorrent` are already present in the base profile before assuming `server_bh.py` provides them.

### 3.6 nftables generator and persistence

The supplied design uses an independent `inet rw-guard` table and a `ru4` interval set, filtering new connections in `output` and `forward`.

Investigate:
- syntax validation with `nft -c`;
- repeat application on an already-existing table;
- atomic set refresh without deleting unrelated firewall rules;
- coexistence with UFW and any other nftables tables/chains;
- persistent boot loading;
- behaviour when IPdeny download fails or yields a tiny/empty file;
- counter visibility and test traffic;
- IPv6 policy (the supplied generator is IPv4-only).

The current suggested `flush table` sequence needs an explicit repeat-apply test. Prefer a narrowly owned table and atomic update of only the owned set/rules. Never use a global `flush ruleset` in this integration.

For persistence, use the system's actual network/firewall service arrangement. nftables rules are host firewall state and generally belong in the nftables service/configuration lifecycle, not in an interface-up hook. If FQ/qdisc needs interface events, handle that separately according to the active network manager. Do not conflate firewall persistence with qdisc restoration.

Do not claim full RU egress protection while IPv6 remains outside policy. Either implement a verified IPv6 dataset/rule path or explicitly require and test IPv6-disabled operation. Also inspect containers, Docker forwarding/NAT chains and host-network services: test from the actual traffic namespaces and paths the deployment uses, rather than assuming output/forward hooks cover every relevant path identically.

### 3.7 HTTP-01 certificates and renewal

Current deployment keeps HTTP-01. The handoff guide describes standalone Certbot with pre/post hooks to stop/start Nginx because port 80 is otherwise occupied.

Do not switch to DNS-01 in this work. Instead inspect the currently pinned eGamesAPI certificate module and the actual generated renewal configuration:
- whether the renewal authenticator is standalone;
- whether pre/post hooks are installed for renewals, not only initial issuance;
- whether the hooks stop and reliably restart the correct reverse-proxy container even after failure;
- how UFW port 80 is opened/closed for renewal;
- whether a renewal failure is visible and alerted;
- whether certificates are renewed before expiry and Nginx is reloaded only after a successful renewal;
- how three hostnames map to certificate lineages and whether a shared or separate certificate is actually configured.

The optimization target is reliable unattended renewal with clear observability, not changing the validation method.

### 3.8 API discovery and configuration

Replace per-install hardcoded UUID editing with a read-only discovery phase:
- fetch templates and map by `templateType`;
- identify the exact target Config Profile by name plus expected characteristics;
- verify exactly one match;
- fetch node / host / inbound state to understand what the pinned eGamesAPI installer already created;
- store discovered UUIDs in protected local state;
- do not print or commit API tokens;
- validate token scopes and never reuse the Subscription Page token as a general administrative token.

Discovery should be read-only. Creation or modification of Panel objects should be a separate explicit operation with preconditions and backup.

Do not create a VPN user automatically. The operator creates it manually when ready.

### 3.9 Optional XHTTP provisioning

Investigate whether adding the XHTTP inbound and Host can be done safely through the supported Panel API on the exact pinned Remnawave version.

Before implementation:
1. inspect the current installed profile and inbound schema;
2. confirm whether eGamesAPI already supports the desired second inbound through its own flow/module;
3. determine how the Host and Squad should be associated;
4. verify the API's active-inbound update semantics;
5. test create/update/re-run/rollback on a disposable Panel;
6. restart RemnaNode only after the complete desired inbound set is applied;
7. validate both listening sockets and actual subscription rendering.

Avoid patching eGamesAPI internals until the supported API route has been demonstrated insufficient.

## 4. Recommended installation sequence for this scope

This sequence leaves the existing working eGamesAPI installation flow intact.

1. **Preflight:** verify OS, DNS, HTTP-01 reachability, current ports, firewall provider policy, Python/runtime dependencies and API access prerequisites.
2. **Prepare source data:** fetch or restore pinned DLC and RU-zone snapshots into temporary locations; validate hashes, records, required tags and CIDR syntax.
3. **Run existing eGamesAPI installation:** use the currently approved HTTP-01 method; do not duplicate Panel/Node/Host/Squad creation.
4. **Read-only Panel inventory:** authenticate with the dedicated Server Deployment API token; discover template UUIDs and the target Config Profile; record existing inbound/Host/Squad associations.
5. **Optional XHTTP design/provisioning:** only after API behaviour is verified; do not create the ordinary VPN user.
6. **Render client outputs:** expand DLC + extras deterministically; render all five formats and router exports locally.
7. **Validate all outputs:** check counts, route order, outbound names, schema compatibility and preserve unrelated rules.
8. **Back up and apply client templates:** apply only after all formats pass validation; read back and verify.
9. **Prepare server Xray rules:** dry-run, validate domain allow/block semantics and verify rule order; back up profile; apply and restart RemnaNode only if changed.
10. **Prepare nftables:** syntax-check and test repeat-apply on a disposable host; apply only the dedicated table/set; enable persistent boot load.
11. **Validate egress:** test expected allowed / blocked destinations through the real path, test counters, verify IPv4 and IPv6 policy, and verify unrelated traffic still works.
12. **Export and compare router lists:** generate full and curated outputs; document intentional differences and platform-specific deployment instructions.
13. **Record installation manifest:** exact DLC revision/hash, ru.zone hash/fetch time, script revision, template UUID mapping (no secrets), Xray/Remnawave/client schema versions, counts and test results.

## 5. Priority backlog

### P0 — focus first
- [ ] Reconcile guide counts with actual `whitelist.py` arrays and tests.
- [ ] Make DLC absence / incomplete source a hard failure before API writes.
- [ ] Pin DLC input and generate a manifest.
- [ ] Pinpoint why router output and client rules differ; compare record-by-record.
- [ ] Fix and test five template generators, especially catch-all order and sing-box schema compatibility.
- [ ] Define ownership of generated rules; preserve user-authored rules.
- [ ] Make nftables repeat-apply safe and test coexistence with UFW.
- [ ] Define IPv6 policy and test it.
- [ ] Test HTTP-01 renewal hooks and unattended renewal end-to-end.
- [ ] Verify `domain:` / `full:` / bare-domain semantics against the exact deployed Xray version.

### P1 — after P0
- [ ] Automatic discovery of template/profile/inbound UUIDs via API.
- [ ] Read-only Panel inventory of objects already created by eGamesAPI.
- [ ] Backup/readback/compensating rollback for template and profile updates.
- [ ] Decide whether XHTTP inbound + Host provisioning belongs in this project or upstream eGamesAPI.
- [ ] Separate explicit source refresh from routine regeneration/apply.

### P2 — later, not a current blocker
- [ ] Immutable container image digests and complete versions lock.
- [ ] General orchestration refactor / declarative installer.
- [ ] Optional DNS-01 certificate method (only if later requested).
- [ ] Fully automated user lifecycle (not currently desired).

## 6. Acceptance criteria

The toolkit is not ready to be integrated into the normal installation path until all applicable checks pass:

- Missing/incomplete DLC or failed RU-zone download causes a safe stop before any API/firewall mutation.
- Fixed inputs produce byte-stable generated outputs.
- Manifest identifies exact upstream versions and checksums.
- All five client formats pass validation against declared supported versions.
- Existing custom rules survive generator reruns.
- The direct/catch-all route is the final effective rule.
- The guide's expected counts are either reproduced or explicitly revised with a documented reason.
- Router full/curated list differences are explained and tested.
- Xray `domain:` and `full:` semantics are covered by explicit tests.
- nftables can be applied twice, survives reboot, coexists with UFW and does not erase unrelated rules.
- IPv6 is protected or explicitly disabled and verified.
- HTTP-01 renewal completes unattended, restarts/reloads the correct services and exposes failures.
- API discovery is read-only and unambiguous; ordinary VPN user creation remains manual.
- Partial API apply failure is detected and rollback outcome is reported.
- Real traffic tests verify both permitted and blocked cases.

## 7. Source and evidence notes

Primary supplied sources:
- `vpn-rebuild-guide.md` — installation order, architecture, expected list counts and operational test cases.
- `vpn-handoff.tar.gz` — `whitelist.py`, `server_bh.py`, `gen_ru_guard.py`, `router_list.py`, `router-curated.txt`.

Repository context:
- The existing Server Deployment branch already wraps a pinned eGamesAPI checkout and validates containers / health, and performs Nginx hardening. Do not recreate these responsibilities in this workstream.
- The eGamesAPI combined Panel + Node flow creates its initial profile, primary inbound, node, Host and default Squad association. Confirm current pinned source before adding any corresponding object.
- The repository already has a separate shared Remnawave API credential module. Its token is distinct from the Subscription Page token.

This document records findings and work hypotheses. It is not evidence that every flagged issue has been reproduced on a live VPS. Mark a finding **confirmed** only after a focused unit/integration test or a reproducible API/configuration observation.
