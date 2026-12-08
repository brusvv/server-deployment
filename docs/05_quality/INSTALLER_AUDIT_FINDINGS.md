# Installer audit — findings and version policy

**Target branch:** `feature/warp-masque-api-token-ui`  
**Audit basis:** source review of the branch; no live VPS mutation was performed for this record.  
**Evidence boundary:** findings below are code-review observations unless explicitly marked as runtime/CI evidence. A source review is not proof of live deployment behavior.

## Purpose and scope

This record consolidates the installer audit findings AUD-01–AUD-14 and the requested version-selection policy. It is an active audit record for the target branch, not a claim that the defects have been fixed.

The installation paths under review are:

1. Standard — Remnawave Panel + local Node.
2. Extended — Panel + Node, network adapter, optional MTProxyL/HAProxy/WARP-MASQUE.
3. Cascade A — Entry host preparation.
4. Cascade B — Panel + Exit.

## Findings register

| ID | Priority | Area | Finding / risk | Required follow-up |
|---|---|---|---|---|
| AUD-01 | P1 | Network adapter | The adapter stage is guidance/manual hand-off, not automatic Remnawave inbound/profile configuration, yet it is declared mandatory and can exit successfully. This can be mistaken for completed configuration. | Rename/classify as guided hand-off; require explicit acknowledgement or report NOT_CONFIGURED. Add behavioral test. |
| AUD-02 | P1 | Final validation | Missing/inactive Xray and HAProxy services are warnings in the current validation path; a successful stage exit does not prove required services are operational. | Separate diagnostic validation from strict acceptance. Define required services per selected profile and fail strict acceptance when unavailable. |
| AUD-03 | P1 | Backup/restore | Project archive is a configuration/file archive, not a full VPS backup. It excludes Docker volumes/database data, Let's Encrypt state and firewall state. Restore extracts files and does not restore application data or prove service recovery; extraction failure may leave a partial restore. | Name and document the scope accurately. Add fault-injection tests and recovery/rollback strategy; never imply DB/volume restoration. |
| AUD-04 | P2 | Cascade A | Cascade A currently performs host preparation only; it does not install/register an Entry Node or create A→B bridge routing. | Keep menu and documentation explicit that this is preparation, not a completed Entry deployment. |
| AUD-05 | P2 | HAProxy | Optional prerequisite/check paths can skip without representing the distinction between SKIPPED and PASS clearly enough. | Make result classification explicit in stage summary and tests. |
| AUD-06 | P1 / provenance | Dependency versions | Normal install now resolves current eGamesAPI and MTProxyL upstream versions instead of pinning releases. Runtime image tags/dependencies remain upstream-controlled and are not made immutable by this project. | Keep the resolved version/commit/script hashes and actual Docker image IDs/digests in protected component state; validate live version reporting on a disposable host. Details below. |
| AUD-07 | P2 / review | Backup archive extraction | Archive validation checks paths, entry types and link safety before extraction. A possible check/use race between validation and extraction remains a review question; this audit has not demonstrated an exploitable race. | Inspect extraction implementation and filesystem assumptions; add adversarial race/fault tests if the threat model requires it. Do not label as confirmed vulnerability without reproduction. |
| AUD-08 | P2 | HAProxy config editor | The editor assumes a constrained structure (one managed bind/server entry in expected sections). Non-standard or ambiguous configs may be rejected rather than edited. | Test against actual supported MTProxyL templates, IPv4/IPv6, comments, multiple bind lines and repeated runs. Document supported grammar. |
| AUD-09 | P2 / integration | MTProxyL | The stage now resolves the latest official MTProxyL installer and leaves the upstream latest-stable release selection enabled; actual version/source are recorded after installation. | Validate the current upstream installer contract on a disposable host and keep the public-port/TTY gates. |
| AUD-10 | P1 / review | Nginx hardening | The helper prepends `server_tokens off;` to the managed config file and relies on in-container `nginx -t`. Validity depends on where this file is included in the effective Nginx context. Rollback is attempted on validation/reload failure. | Inspect the exact generated Nginx include graph for the resolved eGamesAPI version and test against a real container config. |
| AUD-11 | P1 / acceptance | WARP Panel API token | The manager logs in as an administrator, checks JWT role, creates a full-scope token and stores it mode 0600. Unit tests mock this API sequence; live compatibility of endpoint, request schema, scopes and expiry has not been established. | Validate against disposable Panel versions; minimize scopes if API supports it; verify token lifecycle and revocation. |
| AUD-12 | P1 | WARP profile transaction | If PATCH succeeds but the subsequent GET/read-back fails due to a transient API error, the current path can exit before attempting rollback. | Treat the update as a transaction with a pre-recorded recovery state; attempt bounded read-back/reconciliation and rollback on ambiguous outcome. |
| AUD-13 | P1 | WARP local state | Panel mutation occurs before the local managed-profile record is saved. A local write failure can leave a Panel change that the manager cannot recognize as managed on the next run. | Persist a pending operation/journal before PATCH; commit local state only after read-back; add recovery for interrupted operations. |
| AUD-14 | P1 / acceptance | WARP rollout | A successful Config Profile read-back confirms the Panel profile, not successful rollout/application on the attached Node. | Add explicit post-update Node rollout/status verification; otherwise report PANEL_UPDATED / NODE_ROLLOUT_UNVERIFIED, not complete. |

Priority labels indicate audit urgency, not proof of exploitability. “Review” and “acceptance” labels are deliberate where source review alone cannot establish runtime failure.


| AUD-15 | P1 | HAProxy redirect disable | When `HTTP_REDIRECT_DOMAINS` becomes empty, `patch_http_frontend()` returns immediately. Previously generated redirect/ACME rules are therefore left in the active candidate instead of being removed. Clearing the setting does not disable redirects that were enabled earlier. | Make empty configuration actively remove only the adapter-managed redirect/ACME rules and remove the now-unused managed ACME backend when safe. Add enable → disable → re-enable idempotence tests. |
| AUD-16 | P2 | HAProxy parser error handling | When Remnawave SNI domains are non-empty but the expected `default_backend mtproxyl_mtproto` line is absent, `patch()` can index `default[0]` without validating that exactly one match exists. This can raise an uncaught `IndexError` rather than a controlled validation error. | Validate exactly one expected default route before indexing; add malformed-fixture regression. |

## AUD-06 — dependency version policy

### Updated user requirement (2026-12-08)

The normal installation path must **not pin component releases or commits**. Installers should resolve the current upstream version/latest stable release when the operator chooses Install or Update. A resolved commit SHA is recorded as provenance for that one execution; it is not a configured version constraint and does not prevent the next explicit update from resolving a newer upstream version.

### Component-specific latest resolution

| Component | Latest resolution | Provenance to record |
|---|---|---|
| eGamesAPI | Fetch current upstream `main` HEAD; parse `SCRIPT_VERSION` from that checkout and run the verified installer | Upstream commit, installer version, upstream/patched script SHA-256, actual Docker image references, image IDs and available repo digests |
| Remnawave Panel / Node images | Let the upstream eGamesAPI installer resolve its supported image references | Actual image references, immutable image IDs and repo digests observed after installation |
| MTProxyL | Fetch the current official `Liafanx/MTProxyL` `main` installer; leave its version override empty so it selects the latest stable release and verifies the published archive checksum (or its latest branch snapshot fallback) | Installer commit and SHA-256, installed `/opt/mtproxyl/version` value |
| Telemt engine | Let MTProxyL resolve its latest compatible engine release according to its own installer/defaults | Actual engine version/backend where the upstream CLI exposes it |
| Xray-core | Let the selected Remnawave/eGamesAPI installation resolve its supported version | Actual installed Xray version; verify WARP/MASQUE minimums after resolution |
| HAProxy / Docker / OS packages | Use the selected upstream installer or configured OS repository defaults | Actual installed package versions and repository/channel |

### Required installer behavior

1. Resolve latest upstream code/release only when the operator selects Install or Update. Status and check-only operations must not download or execute installers.
2. Display the resolved upstream source, commit and semantic version before the final confirmation.
3. Fetch the resolved source into a temporary location and validate shell syntax and expected upstream identity before execution.
4. Execute the upstream installer's latest defaults; do not set a release/commit override in the normal path.
5. Record the actual resolved/installed version and source provenance in protected state. Provenance is an audit record, not a pin for future installations.
6. Do not silently upgrade an already installed component when the user opens its menu or runs a status/check operation. Expose an explicit Update action; MTProxyL also exposes its upstream rollback action.
7. Keep security and compatibility checks enforced regardless of version. Latest does not mean bypassing checks.
8. If an upstream contract changes and a required safe patch can no longer be applied, fail closed before running the installer and explain which expected structure changed.
9. On failure, report the exact resolved source/version; do not silently fall back to an older release.

### Version/provenance manifest

The protected component state records at least:

- install/update timestamp and component name;
- source URL and resolved upstream branch/commit;
- upstream installer semantic version where available;
- upstream and locally patched installer SHA-256 values;
- actual container image references, image IDs and available repository digests;
- actual installed component version and stage result.

Never store credentials, API tokens, private keys or secret environment values in this manifest.

Historical references below to the earlier eGamesAPI 3.8.4 / pinned-commit audit describe the source snapshot reviewed at that time; they are not active installation constraints.
## Required next audit work

1. Finish the backup archive extraction review and distinguish confirmed defects from threat-model questions.
2. Review HAProxy parser behavior against the exact MTProxyL templates supported by this branch.
3. Trace eGamesAPI prefill/patch adapters from source pin through installer execution and post-install checks.
4. Inspect the effective Nginx include graph produced by the pinned eGamesAPI checkout.
5. Complete WARP/MASQUE lifecycle review: registration, token refresh, profile patch transaction, local journal, Node rollout and disable/restore.
6. Verify MTProxyL TTY hand-off, installer provenance and failure propagation.
7. Convert each confirmed finding into a regression test before implementing the grouped fix batch.
8. Run exact-SHA CI after documentation and code changes; keep disposable-VM, live Panel and two-node acceptance evidence separate.

## Evidence and status

- This document records static source-review findings and planned acceptance work.
- It does not claim that AUD-01–AUD-14 are fixed.
- It does not claim that a live Panel API, Cloudflare registration, real MTProxyL install, HAProxy reload, Nginx container or VPS installation was exercised during this documentation update.
- CI PASS must be attached to the exact commit and workflow run; it is not live acceptance.


## AUD-17 — Cloudflare registration can be orphaned after partial failure

| Field | Value |
|---|---|
| Priority | P2 |
| Status | OPEN — confirmed by source sequence; failure-injection regression missing |
| Components | `lib/warp_masque.py::register`, `register_or_replace` |
| Evidence SHA | `11ad70593380c9a3aab4e0a89284fad88479a51c` |
| Test gap | `tests/warp-masque.py` does not inject failures between device creation, MASQUE enrollment, credential backup and local credential save |

### Observation

`register()` first creates a remote Cloudflare device with `POST`, obtains its device ID and token, and then performs a separate `PATCH` to enroll it as MASQUE. Local credentials are returned only after the PATCH response has been parsed and validated. The caller `register_or_replace()` persists the returned credentials only afterward.

If the PATCH fails, or its response is missing required MASQUE fields, the remote device already exists but its ID/token are not persisted locally. Retrying can create another remote registration. During replacement, the new remote registration is also created before the existing local credentials are backed up; a failure while writing that backup can leave the new registration unrecorded.

### Required correction

- Persist a protected pending-registration record as soon as the POST response provides the device ID and token.
- Advance the record through explicit states (created, MASQUE-enrolled, locally committed); make retries resume or report the pending registration instead of silently creating another device.
- Back up current credentials before creating a replacement registration.
- Provide a deliberate recovery/revocation path only after verifying the Cloudflare API operation and its semantics; do not blindly revoke on every error.
- Add failure-injection tests for PATCH failure, malformed enrollment response, backup-write failure, and final credential-write failure. Assert that pending remote identifiers remain recoverable and no second POST is issued on resume.

This is an operational lifecycle defect, not evidence of credential disclosure or unauthorized access. No live Cloudflare registration was performed during this audit.


## Audit continuation — 2026-12-05

**Reviewed branch:** `feature/warp-masque-api-token-ui`  
**Reviewed HEAD before this documentation commit:** `608c0b2d4f5f9b3cbbfad7ee7118afb2915b8ded`  
**Scope of this continuation:** eGamesAPI source pin/prefill/TTY hand-off, Server Routing adapters, uninstall behavior, and consolidation of previously recorded findings.  
**Change boundary:** documentation only. No installer source, tests, configuration defaults, or VPS state were changed by this audit.

### Consolidated status

The findings register contains **18 open items: 11 P1 and 7 P2**. Priority is audit/engineering urgency, not a claim that every item is exploitable or has been reproduced at runtime.

- **P1:** AUD-01, AUD-02, AUD-03, AUD-06, AUD-10, AUD-11, AUD-12, AUD-13, AUD-14, AUD-15, AUD-18.
- **P2:** AUD-04, AUD-05, AUD-07, AUD-08, AUD-09, AUD-16, AUD-17.

AUD-07 remains a threat-model/review question, not a confirmed vulnerability. AUD-10, AUD-11 and AUD-14 include explicit runtime acceptance gaps. AUD-17 is confirmed from source operation ordering but still needs failure-injection tests. AUD-18 is a confirmed recovery/resume gap in the installer workflow.

### AUD-18 — eGamesAPI partial-install recovery is unsafe/incomplete

| Field | Value |
|---|---|
| Priority | P1 |
| Status | OPEN — confirmed by source review |
| Area | eGamesAPI install/re-run |
| Upstream | `eGamesAPI/remnawave-reverse-proxy` commit `93e6631aae5f7bff28eadfc45faab43150cc22c6`, version `3.8.4` |
| Local evidence | `modules/02-remnawave.sh` at reviewed HEAD `608c0b2d4f5f9b3cbbfad7ee7118afb2915b8ded` |
| Acceptance gap | No disposable-VM test covering interruption at each install phase and safe resume |

The project invokes the upstream initial installation path. The upstream script has a separate reinstall flow that removes existing Compose resources/volumes and installation directories before reinstalling. The project orchestrator does not provide a resumable state machine for a partially completed eGamesAPI deployment. Re-running the full profile can repeat earlier stages and then hit upstream “already running” guards; choosing upstream reinstall is destructive because its cleanup includes Compose volumes and installed directories.

**Required correction:** implement explicit install-state detection and a documented resume/recovery decision. Never silently choose upstream destructive reinstall. Before any destructive recovery, inventory and back up the exact data that will be removed, show the operator the impact, and require a separate confirmation. Add fault-injection tests for interruption after directory creation, Compose startup, database initialization, Panel registration, Node creation and post-install hardening. Verify that resume does not create duplicate Panel objects or destroy database volumes.

### eGamesAPI pin and prefill review

The following properties were verified in source:

1. `modules/02-remnawave.sh` fetches the exact commit `93e6631aae5f7bff28eadfc45faab43150cc22c6`, checks the resulting `git rev-parse HEAD`, checks installer version `3.8.4`, and requires both the installer and bundled `src/` directory.
2. The installer is patched only inside a temporary checkout. The project does not patch an already installed copy through this stage.
3. `lib/egamesapi-prefill.py` requires the expected installer version, both Nginx and Caddy Panel+Node module files, and the expected domain variable names. It requires exactly one match for each of the two installer patch anchors; a changed/missing/duplicated anchor fails closed.
4. The wrapper maps project-facing `SUBSCRIPTION_DOMAIN` to upstream `SUB_DOMAIN`, exports the three domain variables and selected language, runs `bash -n` after patching, and only then launches the external installer.
5. The child installer runs with its output directed to `/dev/tty`, not the run log. A non-zero child status is propagated and post-install checks are skipped.
6. The post-install sequence runs the container audit and then Nginx hardening only after the external installer returns success.

**Test coverage already present:** `tests/egamesapi-prefill.py` covers the expected patch, variable mapping, and refusal when a patch anchor has changed. `tests/egamesapi-tty-handoff.py` uses fake Git, Docker, checks and installer in a PTY; it covers success, child exit-code propagation, operator decline before Git retrieval, and headless refusal.

**Remaining test gaps, not confirmed production defects:** prefill tests do not currently exercise a write failure between the two text replacements, filesystem attribute preservation, malformed encodings, or a wider matrix of missing/ambiguous checkout files. The TTY test uses a fake upstream installer and does not execute the pinned upstream installer or real Docker stack. The exact upstream commit is pinned, but generated Compose still contains mutable image tags (including `remnawave/backend:3`, `remnawave/subscription-page:latest`, and `remnawave/node:latest`); dynamic installer/dependency behavior is not covered by the Git pin. This is part of AUD-06, not a duplicate finding.

### eGamesAPI Server Routing adapters

Reviewed files:

- `checks/egamesapi-local-exit-compat.py`
- `checks/egamesapi-bridge-integration.py`
- `checks/egamesapi-bridge-adapters.sh`
- `tests/egamesapi-local-exit-compat.sh`
- `tests/egamesapi-bridge-integration.sh`
- `tests/egamesapi-bridge-adapters.sh`

The adapters use exact source-context checks and refuse to stack over partial/different managed patches. They create backups, write a temporary file, run `bash -n`, and replace the target atomically. The combined runner snapshots the original module and restores it if the second patch fails. The bridge adapter reads only `SS_BRIDGE_ENABLED` and `SS_BRIDGE_PORT`; it does not source/execute the project config. When disabled, it blocks setup and profile attachment while leaving teardown available. When enabled, it fixes the selected route mode to `direct` and enforces the configured port on setup and attach.

The pinned upstream file `src/modules/server_routing.sh` at commit `93e6631aae5f7bff28eadfc45faab43150cc22c6` was inspected. The expected anchors exist once in that source: `SR_DEFAULT_PORT=9999`, `sr_setup()`, `sr_attach_profile()`, the route-mode selection call, the selected-port assignment and the attach-state block. The adapter's narrow context is therefore aligned with the reviewed upstream revision.

**Important functional boundary:** these adapters do not create an Entry Node, provision an actual A→B bridge automatically, mutate a Remnawave Config Profile through the Panel API, or prove that traffic traverses two VPS hosts. The current cascade Entry profile is host preparation; the Exit profile installs Panel + local Exit stack. The bridge toggle is local configuration plus an adaptation of the eGamesAPI Server Routing menu. Real two-node routing remains P0 acceptance work. No new confirmed defect was added from this adapter review.

**Remaining acceptance gaps:** run the adapters against a disposable install of the pinned upstream module, exercise all menu operations (setup, attach, detach, teardown), verify firewall and Panel side effects, and send real test traffic across Entry A → Exit B. Current tests use synthetic shell fixtures and do not establish end-to-end network behavior.

### Uninstall review

Reviewed `modules/09-uninstall-components.sh`, `modules/10-uninstall-self.sh`, and `tests/uninstall-contracts.py`.

No confirmed unauthorized broad deletion was found in the reviewed paths:

- Component removal enumerates the detected resources and requires a two-step confirmation, including the typed word `REMOVE`.
- Docker Compose removal explicitly warns that volumes/database data are destroyed.
- Systemd units and project-managed paths are selected through explicit patterns/allowlisted paths.
- The script explicitly leaves shared Docker installation, arbitrary packages, firewall state and unrelated certificates untouched; remote cascade routes and WARP profile routing require separate cleanup.
- Self-removal only auto-deletes the default `/opt/server-deployment` path, requires a recognized project checkout and typed confirmation, and preserves backups.

The current uninstall tests are static source-contract checks, not isolated runtime deletion tests. Add disposable filesystem tests with sentinel files outside and inside every allowed path, symlink/path-boundary cases, cancellation, and simulated Docker/systemd commands before treating uninstall as runtime-accepted.

### Audit areas still requiring external/disposable acceptance

| Area | Required acceptance evidence | Current status |
|---|---|---|
| Standard install | Clean disposable Ubuntu install; Panel, DB, Redis, Nginx/Caddy, subscription page, Node and public endpoints | NOT RUN in this audit |
| Extended install | Full optional-stage matrix, actual adapter, MTProxyL and HAProxy runtime | NOT RUN in this audit |
| Cascade A→B | Two disposable VPS, real Node registration, bridge setup/teardown, firewall and test traffic | NOT RUN |
| Backup/Restore | Fault injection during extraction/replacement; prove rollback or document partial recovery | NOT RUN |
| Nginx hardening | Run `nginx -t` inside the actual pinned eGamesAPI container and inspect public headers | NOT RUN |
| HAProxy | Actual supported MTProxyL config, `haproxy -c`, reload/rollback and ACME HTTP-01 | NOT RUN |
| WARP/MASQUE | Disposable Panel API, Cloudflare registration lifecycle, real MASQUE handshake and routed egress | NOT RUN |
| Uninstall | Isolated runtime tests with sentinel data and fake service/Compose commands | NOT RUN |
| Re-run/recovery | Interrupt/resume matrix for each install profile and upstream partial states | NOT RUN |

### Test and CI evidence boundary

The branch HEAD inspected before this documentation update was `608c0b2d4f5f9b3cbbfad7ee7118afb2915b8ded`. No successful workflow run for that exact SHA was established in this audit; therefore current branch CI status is **NOT VERIFIED**. Historical PASS entries in `TEST_CATALOG.md` and `tests/test-manifest.json` apply only to their recorded exact SHAs and must not be carried forward to this HEAD.

No live VPS, Remnawave Panel API, Cloudflare API, MTProxyL upstream installer, production HAProxy/Nginx service, or two-node network was exercised. The source review and fixture tests must not be described as production acceptance.

### Proposed grouped correction order

1. **P0 safety/recovery:** AUD-18 safe resume/recovery; AUD-03 restore fault strategy and precise backup scope.
2. **P1 truthful acceptance:** AUD-01 adapter status; AUD-02 strict validation; AUD-05 explicit optional SKIPPED; Node rollout result for AUD-14.
3. **P1 transactional behavior:** AUD-12/AUD-13 WARP profile journal/reconciliation; AUD-17 pending Cloudflare registration and failure-injection.
4. **P1 HAProxy:** AUD-15 removal of managed redirect/ACME rules when disabled; add runtime rollback verification.
5. **P1 dependency reproducibility:** AUD-06 channel selection and immutable resolution/manifest.
6. **P2 hardening and parser safety:** AUD-16 controlled parser error; AUD-08 real template coverage; AUD-09 installer provenance; AUD-07 race threat-model review.
7. **Acceptance:** Standard, Extended, Cascade A→B, Nginx, HAProxy, WARP/MASQUE and uninstall disposable environments.

Implement each confirmed correction with a focused regression test first, then run fast CI, mocked integration CI, and separate disposable-VM/two-node acceptance. No source changes are authorized by this audit record.


### Backup/Restore continuation — deeper source and regression review

**Reviewed at HEAD:** `60f5d96bdf08612260030ee9f1af28dcbd2a06a6`  
**Files:** `modules/07-backup.sh`, `lib/backup_archive.py`, `tests/backup-restore-safety.sh`, `tests/backup-archive-validation.py`, `tests/backup-dry-run.sh`.

#### Confirmed safeguards

- Backup directory paths must be absolute, non-root and non-symlink; configured source paths are checked for traversal.
- Backup creation deduplicates nested source paths and publishes the completed archive under a unique name using a temporary file followed by a hard-link to the final name. A failed tar creation removes the temporary archive rather than publishing a partial final archive.
- Archive validation rejects absolute/traversal/empty/duplicate names, hardlinks, unsupported entry types, special permission bits, symlinks escaping configured roots, archive members written through archive symlinks, and existing destination symlinks/parent symlinks observed during validation.
- Restore copies the user-selected archive to a root-owned temporary file in the protected backup directory, validates that copy, asks for confirmation, creates a pre-restore archive, then extracts with `--numeric-owner --no-same-owner --no-same-permissions --no-overwrite-dir`.
- The restore command explicitly states that it does not restore Docker volumes/database data, restart services, or validate application health. On extraction failure it reports that the live filesystem may be partially restored and retains the pre-restore archive for manual recovery.

#### Confirmed limitations (already within AUD-03; no duplicate finding added)

1. **Not transactional:** extraction writes directly into live paths. A failure after some members have been extracted leaves a mixed filesystem.
2. **Pre-restore archive is not a rollback journal:** it contains files that existed at backup time, but does not encode the absence of paths that did not exist before restore. Re-extracting it cannot by itself remove newly created files from a failed restore. Manual reconciliation may therefore require comparing both trees, not simply extracting the pre-restore archive.
3. **Application consistency is not established:** the archive may be taken while containers/services are changing files. The script does not quiesce applications or create database-consistent snapshots. It also excludes Docker volumes, PostgreSQL data, certificates and firewall state.
4. **No restore health gate:** successful tar exit is treated as restore completion; there is no service restart, application/API smoke test, or automated rollback based on health.
5. **No fault-injection regression:** current `backup-restore-safety.sh` exercises successful create/list/restore, pre-restore archive creation, permissions and path-configuration refusals. It does not force tar to fail after extracting a chosen member, simulate disk-full/permission failure mid-restore, or verify a recovery procedure. Archive validator tests are strong on malicious metadata/path cases but do not test the actual GNU tar extraction transaction.

#### No additional confirmed archive traversal defect

The reviewed validator performs lexical path/root checks and checks destination symlinks before extraction. A filesystem race between validation and extraction remains a hardening concern (AUD-07), but this source review did not reproduce a race or establish a concrete escape. It remains a review/acceptance item, not a confirmed vulnerability.

#### Required acceptance additions

- Inject extraction failure after the first and after a later member; record exactly which live paths changed.
- Verify recovery from the pre-restore archive, including removal/reconciliation of paths absent before restore.
- Test archive and destination behavior with existing symlink components, concurrent path replacement, unusual ownership/modes, sparse/large files, and disk-full conditions in an isolated VM.
- Define whether restore must be made transactional (staging + atomic per-root swap) or explicitly remain a manual-recovery operation with a machine-readable changed-path journal.
- Test application quiescence/consistency and a post-restore health gate separately from archive integrity.

**Disposition:** AUD-03 remains P1 and open. No new AUD ID was created. No live filesystem was restored and no source/test code was changed in this review.


### AUD-19 — Caddy selection is incompatible with the mandatory post-install audit

| Field | Value |
|---|---|
| Priority | P1 |
| Status | OPEN — confirmed by source comparison |
| Area | eGamesAPI Panel + Node post-install |
| Local evidence | `modules/02-remnawave.sh`, `checks/remnawave-container-audit.sh`, `checks/remnawave-nginx-hardening.sh` |
| Upstream evidence | eGamesAPI commit `93e6631aae5f7bff28eadfc45faab43150cc22c6`: `install_remnawave.sh`, `src/nginx/install_panel_node.sh`, `src/caddy/install_panel_node.sh` |

**Reproduction path established from source:**

1. The pinned upstream `show_webserver_select()` explicitly offers `1. Nginx` and `2. Caddy`.
2. Choosing Caddy loads `src/caddy/install_panel_node.sh`; that Compose topology creates `remnawave-caddy` and writes `/opt/remnawave/Caddyfile`. It does not create `remnawave-nginx` or `nginx.conf`.
3. After the external installer exits successfully, local `modules/02-remnawave.sh` unconditionally runs `checks/remnawave-container-audit.sh`.
4. That audit unconditionally requires `remnawave-nginx` among its six required containers and fails if it is absent.
5. If that check were bypassed, the next unconditional command runs `checks/remnawave-nginx-hardening.sh --apply`, which requires `/opt/remnawave/nginx.conf`, checks for a running `remnawave-nginx` container and executes `nginx -t` / `nginx -s reload` inside it.

**Impact:** a supported Caddy deployment can be successfully created by upstream and then be marked failed by this project's mandatory post-install checks. The installer profile stops before its later stages, leaving a partially completed profile even though the Panel + Node stack may be running. This also interacts with AUD-18: rerunning the whole profile is not a safe recovery strategy.

**Required correction:** detect and record the selected web-server backend from the actual deployment result (not by guessing from a container name). Make the container audit accept the expected Nginx or Caddy topology and run backend-specific validation. For Caddy, validate the actual Caddyfile with `caddy validate` inside the correct container and apply only Caddy-appropriate hardening; do not run the Nginx helper. If Caddy hardening is not implemented, fail before upstream installation or explicitly constrain the supported path with an honest pre-install choice—never fail only after deployment.

**Regression tests required:** PTY test both upstream menu choices against representative Compose/config outputs; assert Nginx selection runs only Nginx audit/hardening, Caddy selection runs only Caddy audit/hardening, and a missing/mismatched backend fails with an actionable diagnostic. Add disposable-VM acceptance for both backends.

**Classification:** confirmed source-level incompatibility; no live Caddy installation was executed. This is a new finding, separate from AUD-10 (real Nginx validation not proven) and AUD-18 (recovery after partial installation).

### Updated open-findings count after AUD-19

- **P1: 12** — AUD-01, AUD-02, AUD-03, AUD-06, AUD-10, AUD-11, AUD-12, AUD-13, AUD-14, AUD-15, AUD-18, AUD-19.
- **P2: 7** — AUD-04, AUD-05, AUD-07, AUD-08, AUD-09, AUD-16, AUD-17.
- **Total: 19 open findings.**


### eGamesAPI failure-path continuation — 2026-12-05

**Reviewed upstream:** `eGamesAPI/remnawave-reverse-proxy` commit `93e6631aae5f7bff28eadfc45faab43150cc22c6`, version `3.8.4`.  
**Local wrapper:** `modules/02-remnawave.sh`.  
**Scope:** initial Nginx Panel + Node install path, residual state on failure, interruption behavior and retry safety.  
**Change boundary:** source review only; no source or test files changed and no live VPS installation was run.

#### Source-confirmed failure sequence

1. The Nginx module creates `/opt/remnawave` and writes `.env` and `docker-compose.yml` before certificate handling and before Compose startup. A failure during certificate issuance or certificate-domain resolution returns an error but does not remove these files.
2. The initial Compose start is launched in the background. The installer waits, then probes `http://127.0.0.1:3000/api/auth/status`. If the panel does not become ready, the error path exits without stopping/removing the partially started stack.
3. After the Panel is reachable, the installer registers the superadmin, retrieves the public key, generates Xray keys, deletes the default Config Profile, creates the `StealConfig` profile, creates the Node and Host, updates the default squad, persists its API token, and creates the subscription-page API token.
4. Failures after account creation use `abort_with_credentials()`, which prints the generated admin credentials and exits. It does not roll back earlier Panel API mutations or stop the Compose stack. Thus, depending on the failure point, the server can retain running containers, a created admin account, and a partial set of Config Profile / Node / Host / token objects.
5. The initial path checks for already-running `remnawave|remnawave-db` and `remnanode` containers before starting a new install. A subsequent initial-install attempt can therefore be refused when the previous attempt left containers running.
6. The separate upstream reinstall path calls `reinstall_remnawave()`, which runs `docker compose down -v --rmi all --remove-orphans` in managed directories and removes `/opt/remnawave`, `/opt/remnanode` and `/opt/subscription`. This is destructive and must not be presented as a safe resume operation.
7. The local wrapper's `trap cleanup EXIT` removes only its temporary pinned source checkout. It does not clean Docker resources, Panel objects, certificates, firewall changes or `/opt/remnawave`.
8. The Nginx initial path starts its first `docker compose up -d` in the background and later relies on API readiness checks. The final Compose restart is checked for a non-zero exit. In the Caddy path, the corresponding Compose operations are backgrounded and the final one is not checked in the same way. This is recorded as a difference in observability, not a separate finding without a reproduced false-success case.
9. The upstream `spinner()` waits for a PID to disappear but does not inspect its exit status. It is not a service readiness or command-success check.
10. No general upstream EXIT/INT/TERM trap was found that transactionally removes partial installation state.

#### Failure matrix

| Failure point | Source-confirmed possible residue | Retry implication |
|---|---|---|
| Before Compose | `/opt/remnawave` and generated config files; certificate/package side effects may also exist | Initial install may overwrite or reuse files; not a clean rollback |
| Compose startup / panel readiness | Compose project, some containers/volumes and generated config | Running-container guards may block retry |
| Admin registration / key / Xray key generation | Running stack and potentially created admin account | No automatic cleanup; credentials are printed on guarded aborts after creation |
| Config Profile / Node / Host creation | Running stack and any earlier successful Panel API objects | No reconciliation journal; retry may encounter existing objects |
| Final Compose restart | Panel objects and existing volumes; restart may fail | Stage exits non-zero, but stack can be left down or partially started |
| Ctrl-C / terminal interruption | Whatever had already been created | No general rollback trap |

The exact residue depends on the failure point and the behavior of the individual API/Compose command. The table describes possible state supported by the source sequence, not a claim that every resource always remains.

#### AUD-18 refinement

These observations **refine AUD-18 and do not create a new finding ID**. The confirmed defect remains the absence of a safe resume/recovery state machine after partial eGamesAPI installation. Required acceptance work:

- inject failures after directory/config creation, initial Compose startup, database initialization, admin registration, Config Profile creation, Node creation, Host creation and final Compose restart;
- capture containers, volumes, files, firewall rules and Panel objects after each injected failure;
- verify that retry either resumes idempotently or stops with a clear recovery instruction;
- prove that no retry silently creates duplicate Panel objects;
- ensure destructive upstream reinstall is never invoked as automatic recovery;
- explicitly test Ctrl-C and termination signals at each mutating phase.

No separate finding was added for spinner exit-status handling or the Caddy background Compose behavior because this review has not demonstrated an independent false-success outcome. Keep those as targeted acceptance cases.

