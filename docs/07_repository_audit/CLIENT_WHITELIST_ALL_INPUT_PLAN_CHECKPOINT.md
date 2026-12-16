# Client Whitelist all-input plan — implementation checkpoint

> Scope: WL-01 only — create a digest-bound preview plan from the exact inputs used to generate Client Whitelist. This checkpoint does not authorize local artifact publication, Panel PATCH, lifecycle changes, registry migration, or CLI/menu changes.

## Baseline

- Repository: `brusvv/server-deployment`
- Working branch: `feature/client-whitelist-all-input-plan`
- Branch base: GeoIP lifecycle PR #31, exact parent HEAD `55ae05c459cf087d5adf38e984bf8c54db54c46d`
- Parent chain: PR #31 → PR #30 → PR #18.
- PR #18, #30 and #31 remain open Drafts; none is modified or merged by this workstream.
- Production/VPS/Panel/firewall state is not accessed.

## Why this is next

The execution guide's ordered task table puts WL-01 immediately after accepted GeoIP descriptor-relative lifecycle:
1. WL-01 — all-input Client Whitelist preview plan;
2. WL-02 — ordered lock lease and local artifact/provenance transaction;
3. WL-03 — independent Panel sync outcome, PARTIAL/recovery/retry;
4. WL-04 — menu/action-dispatcher migration.

Do not combine these four tasks into one change. In particular, do not move the direct menu route or registry entries before WL-01..03 acceptance.

## Confirmed current call path

- Menu: `installer/management/menus/routing-domain-sources.sh`, `manage_routing_update_whitelist`.
- Manager: `lib/routing/protection_manager.py`.
  - `_load_generation_manifest()`
  - `source_preview()`
  - `build_whitelist_artifact()`
  - `update_whitelist_and_templates()`
- Expansion: `lib/routing/whitelist/dlc.py`.
  - `load_source_manifest()`
  - `_load_tracked_rule_file()`
  - `expand_dlc_tags()`
  - `validate_ru_zone_overlap()`
  - `expand_client_whitelist()`
  - `write_expansion()`
- Source selection/provider: `lib/routing/generation_source.py`, `lib/routing/source_provider.py`, `lib/routing/source_provider_transaction.py`, `lib/routing/domain_sources.py`.
- Panel preview/apply: `lib/routing/client_protection.py`, `lib/routing/client_whitelist_lifecycle.py`, `lib/routing/whitelist/api.py`.

## Implementation progress — current branch

Latest implementation is on branch `feature/client-whitelist-all-input-plan`; read the exact branch HEAD before acceptance.

Implemented in `lib/routing/whitelist/dlc.py`:

- Added a bounded regular-file snapshot reader using `O_NOFOLLOW`, `O_NONBLOCK`, `fstat`, before/after metadata comparison and a final no-follow path identity check.
- The reader rejects non-regular files and hard links, enforces per-input size limits, and returns device, inode, mode, size and SHA-256 for the exact bytes read.
- Tracked manual domain/CIDR files now use the snapshot reader; their metadata includes identity, digest and parsed count.
- Recursive DLC expansion can optionally return an observation for each actually consumed tag file, including recursively included files. Existing two-value return behavior is preserved.
- Manifest, provider config and domain overrides can optionally append snapshot observations through `load_source_manifest(input_observations=...)`. Existing raw-content call contracts remain supported.
- RU-zone overlap validation now parses the bytes returned by the bounded snapshot reader and returns that file identity alongside record/overlap counts.
- Added `render_expansion(expanded, generated_at=...)`, a pure renderer returning exact artifact and sidecar bytes without publication. `write_expansion()` now uses it.
- `whitelist_api.preview_client_whitelist()` now accepts the exact in-memory `ExpandedClientList` candidate as an alternative to the legacy published path. It rejects missing or ambiguous candidate sources; the API does not reload the generated artifact when in-memory data is supplied.
- Added a regression proving that the in-memory Panel preview passes the same object to the template planner and never calls `load_generated_expansion()`.
- `_load_generation_manifest()` forwards the observation collector; `source_preview()` returns manifest/provider/override, tracked manual, recursively included DLC and RU-zone observations.

Implemented in `lib/routing/protection_manager.py`:

- Added `preview_whitelist_plan()`: it resolves and validates the pinned DLC checkout, expands one `ExpandedClientList`, renders the exact candidate artifact/sidecar byte pair once, and builds `ClientWhitelistPreviewPlan` without publishing either file.
- Converts manifest/provider/override, tracked manual, recursive DLC and RU-zone observations to typed `InputFileIdentity` values with normalized absolute paths and stable unique IDs.
- Captures existing generated artifact and provenance sidecar, lifecycle state, Client Whitelist API state, generation-source selector, template selectors, host-inspector state, sing-box ownership sidecar and Subscription Settings API state as present/absent file observations. Only metadata and digests enter the plan; file contents and credentials are not serialized.
- Captures the pinned DLC checkout as a typed `ResourceObservation`; captures the generation-source GitHub snapshot or local checkout when its Git identity is available. The source mode, label, repository, branch, commit and DLC origin/ref/commit/clean state are also bound into plan preconditions.
- OFF lifecycle creates a plan without Panel template targets. ACTIVE lifecycle calls `preview_active_client_protection(expanded_data=...)` and binds its delivery fingerprint, template plan digest and per-template before/after fingerprints from the same in-memory candidate.
- The existing generation-source resolver may synchronize its isolated GitHub snapshot before the plan is built. The plan builder itself does not publish generated artifacts or mutate Panel state.

Tests:

- `tests/client-whitelist-plan.py` now covers recursive include observations, bounded reads, deterministic rendering, direct in-memory Panel preview, and manager-level OFF/ACTIVE plan composition.
- The previous exact-head shell checks at `f16ea16a` passed (Push and PR workflows). Later manager-plan commits supersede that HEAD; checks for the current HEAD must be treated as pending until completed.
- The CI workflow is registered through the existing test manifest; no production/VPS checks were run.

Important limitation: the snapshot helper is a bounded no-follow file-descriptor reader with identity checks; it is not yet a directory-FD-relative transaction layer. Do not describe this WL-01 helper as providing the descriptor-pinning guarantees implemented separately in GeoIP.

## Confirmed gaps — current manager plan increment

1. The builder currently collects input bytes/identities and a single candidate render, but there is not yet a full apply-time revalidation contract. That belongs to WL-02 and must compare every observation under the ordered lock lease.
2. Generation-source config and checkout identity are captured. For local generation source, a typed checkout resource is included only when a valid Git origin/HEAD can be observed; non-Git local source directories still rely on exact consumed-file observations and source preconditions.
3. Source observations are converted to unique IDs by hashing the normalized absolute path into each config ID. Repository-relative provenance remains in the expansion sidecar; the plan identity uses the normalized absolute path.
4. `validate_ru_zone_overlap()` records the RU-zone identity plus IPv4 parse/overlap counts. The current Client Whitelist source schema and parser accept IPv4 CIDRs only; no IPv6 RU-zone input is consumed by this generator.
5. ACTIVE Panel preview binds delivery fingerprint and template before/after hashes. The local selector, host-inspector, sing-box sidecar, API state and Subscription Settings API state are observed separately. No Panel PATCH is performed.
6. `update_whitelist_and_templates()` still publishes the artifact before active Panel synchronization. This legacy apply path is intentionally unchanged; WL-02/WL-03 must replace it with plan revalidation, transaction and normalized per-resource outcomes.
7. The plan builder is not yet exposed through CLI/menu/dispatcher. That remains WL-04, after WL-01..03 acceptance.

## WL-01 plan requirements

The preview plan must bind, without storing secrets:

- Generation source selector/config, source mode, selected repository/snapshot, branch/ref and commit where available.
- Exact generation manifest path and SHA-256.
- Pinned DLC repository/origin, requested release/ref, resolved commit, clean/dirty state and every recursively consumed tag file's path, size and SHA-256.
- Provider config and provider manifest identity/digest.
- Domain source overrides exact path, existence, mode, size and SHA-256.
- Every tracked manual source file's path, regular-file identity, mode, size, digest and parsed count.
- RU-zone IPv4 input path, regular-file identity, bounded size, SHA-256, raw/unique/collapsed record counts and overlap result. Current IPv6 input is not applicable because the existing Client Whitelist parser does not consume one.
- Renderer/schema version, selected renderer formats and Xray proxy/direct tags.
- Existing artifact and provenance-sidecar state/digests.
- If lifecycle is OFF: record that Panel sync is skipped and no template targets are planned.
- If lifecycle is ACTIVE: bind current lifecycle state, Subscription Settings/Response Rules delivery fingerprint, template target identities, before/after fingerprints, Sing-box sidecar/selector/host-inspector state and template plan digest.
- Candidate artifact digest, candidate sidecar digest and expansion counts.

Use `ActionPlanV3` where its typed checkout and config observations fit. The outer preview digest must cover candidate output and Panel preview fields as well as the typed ActionPlanV3. No API token, password, credential, or raw secret may appear in plan text or serialized output.

Preview and apply must use the same bytes or verify the same content digest. WL-02 will add ordered local lock acquisition and apply-time revalidation; do not claim a lock lease exists in WL-01.

## Implementation sequence

1. Add exact per-file observations for recursively consumed DLC tags and tracked manual source files; preserve existing expansion semantics.
2. Add a pure artifact/sidecar renderer that accepts a fixed `generated_at`, so preview can calculate exact candidate digests without publishing files.
3. Allow the Panel preview path to accept an in-memory `ExpandedClientList`; retain existing path-based behavior for current callers.
4. Add an immutable Client Whitelist preview-plan builder using `ActionPlanV3` plus a domain-specific outer digest for candidate and Panel observations.
5. Add focused regressions for every input changing after preview, missing/unsafe files, tag include recursion, same-bytes parsing/generation, candidate digest stability and active/OFF/recovery lifecycle branches.
6. Register the new test in `tests/test-manifest.json` and the appropriate CI runner.
7. Run targeted tests, Fast/static and Integration/filesystem on the exact HEAD; update this checkpoint with SHA and run links.

## Explicit non-goals

- No local artifact publication from the new plan builder.
- No Panel PATCH or template mutation.
- No enable/disable/reconcile lifecycle change.
- No action registry, shared dispatcher, CLI or menu changes.
- No source auto-update promotion changes.
- No GeoIP code changes.
- No production/VPS operations.

## Acceptance

WL-01 is complete only when the plan digest changes for every material input/output/Panel-plan change, preview does not publish managed files or PATCH Panel, exact candidate bytes are reproducible from the bound input snapshot, all relevant regressions are in CI, and exact-HEAD Fast/static plus Integration/filesystem pass.
