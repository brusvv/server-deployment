# Installer audit — findings and version policy

**Target branch:** `feature/warp-masque-api-token-ui`  
**Audit basis:** source review of the branch; no live VPS mutation was performed for this record.  
**Evidence boundary:** findings below are code-review observations unless explicitly marked as runtime/CI evidence. A source review is not proof of live deployment behavior.

## Purpose and scope

This record consolidates the installer audit findings AUD-01–AUD-19 and the requested version-selection policy. It is an active audit record for the target branch, not a claim that the defects have been fixed.

The installation paths under review are:

1. Standard — Remnawave Panel + local Node.
2. Extended — Panel + Node, network adapter, optional MTProxyL/HAProxy/WARP-MASQUE.
3. Cascade A — Entry host preparation.
4. Cascade B — Panel + Exit.

## Findings register

| ID | Priority | Area | Finding / risk | Required follow-up |
|---|---|---|---|---|
| AUD-01 | P1 | Network adapter | The adapter helper is a manual hand-off, not automatic Remnawave inbound/profile configuration. The direct stage now reports `NOT_CONFIGURED` and exits 10; standard profiles do not include it as a required stage. | Keep UI/status truthful; operator must perform network configuration separately. Runtime evidence remains pending. |
| AUD-02 | P1 | Final validation | Default validation is diagnostic. A separate strict mode requires an explicit `SD_REQUIRED_SERVICES` list and fails closed for missing/inactive targets. | Keep required services explicit for each acceptance run. Stub regressions pass; real systemd/Docker service acceptance remains pending. |
| AUD-03 | P1 | Backup/restore | Project archive is a configuration/file archive, not a full VPS backup. It excludes Docker volumes/database data, Let's Encrypt state and firewall state. Restore extracts files and does not restore application data or prove service recovery; extraction failure may leave a partial restore. | Name and document the scope accurately. Add fault-injection tests and recovery/rollback strategy; never imply DB/volume restoration. |
| AUD-04 | P2 | Cascade A | Cascade A currently performs host preparation only; it does not install/register an Entry Node or create A→B bridge routing. | Keep menu and documentation explicit that this is preparation, not a completed Entry deployment. |
| AUD-05 | P2 | HAProxy | Optional prerequisite/check paths can skip without representing the distinction between SKIPPED and PASS clearly enough. | Make result classification explicit in stage summary and tests. |
| AUD-06 | P1 | Dependency versions | Container audit now correctly states that image refs/IDs/available RepoDigests are printed only, not durably recorded. Mutable tags and unsnapshotted apt packages remain; cross-component Latest/Pinned/Custom, digest pinning and persistent install manifest are OPEN. |
| AUD-07 | P2 / review | Backup archive extraction | Archive validation checks paths, entry types and link safety before extraction. A possible check/use race between validation and extraction remains a review question; this audit has not demonstrated an exploitable race. | Inspect extraction implementation and filesystem assumptions; add adversarial race/fault tests if the threat model requires it. Do not label as confirmed vulnerability without reproduction. |
| AUD-08 | P2 | HAProxy config editor | The editor assumes a constrained structure (one managed bind/server entry in expected sections). Non-standard or ambiguous configs may be rejected rather than edited. | Test against actual supported MTProxyL templates, IPv4/IPv6, comments, multiple bind lines and repeated runs. Document supported grammar. |
| AUD-09 | P2 | MTProxyL | The stage is a hand-off to an operator-supplied local installer, not a versioned downloader/installer managed by this repository. | Make provenance/version explicit; consider optional verified download flow with checksum/signature policy. |
| AUD-10 | P1 / review | Nginx hardening | The helper prepends `server_tokens off;` to the managed config file and relies on in-container `nginx -t`. Validity depends on where this file is included in the effective Nginx context. Rollback is attempted on validation/reload failure. | Inspect the exact generated Nginx include graph for the pinned eGamesAPI version and test against a real container config. |
| AUD-11 | P1 / acceptance | WARP Panel API token | The manager logs in as an administrator, checks JWT role, creates a full-scope token and stores it mode 0600. Unit tests mock this API sequence; live compatibility of endpoint, request schema, scopes and expiry has not been established. | Validate against disposable Panel versions; minimize scopes if API supports it; verify token lifecycle and revocation. |
| AUD-12 | P1 | WARP profile transaction | A durable per-profile journal is written before PATCH; bounded read-back reconciles exact before/after snapshots. Ambiguous remote state retains the journal and sends no blind compensating PATCH. | Mocked failure/recovery regressions pass. Live Panel API behavior, token/role compatibility and crash recovery remain pending. |
| AUD-13 | P1 | WARP local state | Local managed state is committed only after read-back; per-profile and shared-state locks serialize writes. Persistence failures retain the journal for recovery. | Mocked local write-failure/recovery regressions pass. Live Panel and host-filesystem crash acceptance remain pending. |
| AUD-14 | P1 / acceptance | WARP rollout | A successful Config Profile read-back confirms the Panel profile, not successful rollout/application on the attached Node. | Add explicit post-update Node rollout/status verification; otherwise report PANEL_UPDATED / NODE_ROLLOUT_UNVERIFIED, not complete. |

Priority labels indicate audit urgency, not proof of exploitability. “Review” and “acceptance” labels are deliberate where source review alone cannot establish runtime failure.


| AUD-15 | P1 | HAProxy redirect disable | Empty `HTTP_REDIRECT_DOMAINS` removes helper-owned redirect/ACME dispatch rules. Backend edits/removal require an explicit ownership marker and exact managed server shape; foreign/unmarked sections are preserved. | Source regressions and exact-head CI pass. Real HAProxy parse/reload and foreign-config runtime acceptance remain pending. |
| AUD-16 | P2 | HAProxy parser error handling | Missing MTProto default route now returns a controlled failure without traceback/IndexError or candidate publication. | Malformed-config regression is registered in Fast/static CI and passes on the current Integration head. |

## AUD-06 — dependency version policy

### User requirement

During installation, the operator should be able to choose the latest available version rather than being forced to use only the repository's pinned revision.

### Proposed user-facing choices

- **Latest** — resolve the newest version available from the component's authoritative source at install time.
- **Pinned / Stable** — use a reviewed version, commit SHA or immutable image digest.
- **Custom** — allow an explicit version/ref where the upstream source supports it.

The default policy should be **Pinned / Stable** for repeatable production installs. Latest must be an explicit operator choice and must not silently replace pinned values.

### Resolution must be component-specific

| Component | Latest resolution | Pinned representation | Notes |
|---|---|---|---|
| eGamesAPI | Latest upstream release/tag or reviewed default branch HEAD, according to upstream release model | Exact Git commit SHA | Verify expected installer version and source layout after checkout. |
| Remnawave Panel / Node images | Resolve the upstream-supported image tag, then record immutable image digest actually pulled | Image digest, optionally paired with release tag | Do not assume a Git commit controls Docker image versions. |
| MTProxyL | Latest upstream release or verified installer artifact | Release/tag plus checksum or commit | Current integration is local-installer hand-off; source/version ownership must be made explicit. |
| Xray-core | Latest upstream release compatible with selected feature set | Exact version and preferably artifact checksum | WARP/MASQUE must enforce its minimum supported version after resolution. |
| HAProxy | Latest supported package from configured OS repository, or explicitly selected upstream release | Package version/repository snapshot | OS package manager owns dependency resolution; record actual installed package version. |
| Docker / Compose / OS packages | Supported vendor repository channel | Exact package version where practical, otherwise repository snapshot/channel | Avoid a misleading single global “latest” switch for the host OS. |

### Required installer behavior

1. Show the selected policy before any mutating installation step.
2. Resolve all selected components first; fail closed if a requested Latest artifact cannot be resolved or verified.
3. Display a pre-install summary containing component, selected channel, resolved release/version, Git SHA, image tag and digest, package version, and source URL as applicable.
4. Ask for confirmation after resolution and before installation.
5. Install the resolved artifacts, not a floating reference that can change between resolution and pull/checkout.
6. Persist a machine-readable version manifest in the protected project state and include a redacted copy in the installation report.
7. On failure, report the exact component and resolved version; do not silently fall back from Latest to an older pinned version.
8. Keep security-sensitive minimums and compatibility constraints enforced regardless of channel. Latest does not mean bypassing compatibility checks.
9. Re-running an installation with the same manifest should reproduce the same component versions unless the operator explicitly chooses to resolve Latest again.

### Version manifest (proposed)

Record at least:

- install timestamp and installer repository commit;
- component name and source URL;
- requested channel (`latest`, `pinned`, `custom`);
- resolved semantic version/tag and Git commit SHA, if applicable;
- container image reference and immutable digest, if applicable;
- OS package name, repository and installed version, if applicable;
- checksum/signature verification result;
- compatibility constraints and resolver result.

Never store credentials, API tokens, private keys or secret environment values in this manifest.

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
- It does not claim that AUD-01–AUD-19 are fixed.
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

The source-level register now separates six P1 items still open for implementation/acceptance (AUD-03, AUD-06, AUD-10, AUD-11, AUD-14, AUD-18) from six P1 items with source fixes implemented but runtime evidence pending (AUD-01, AUD-02, AUD-12, AUD-13, AUD-15, AUD-19). P2 items still open/review: AUD-04, AUD-05, AUD-07, AUD-08, AUD-09 and AUD-17. AUD-16 has a source fix and regression.

AUD-07 remains a threat-model/review question, not a confirmed vulnerability. AUD-10/11/14 require explicit runtime evidence. AUD-17 still needs failure-injection tests; AUD-18 remains an unresolved recovery/resume gap.

### AUD-18 — eGamesAPI partial-install recovery is unsafe/incomplete

| Field | Value |
|---|---|
| Priority | P1 |
| Status | SOURCE MITIGATION IMPLEMENTED — unsafe re-entry is blocked; full safe resume/recovery remains OPEN |
| Area | eGamesAPI install/re-run |
| Upstream | `eGamesAPI/remnawave-reverse-proxy` commit `93e6631aae5f7bff28eadfc45faab43150cc22c6`, version `3.8.4` |
| Local evidence | `lib/egamesapi-install-state.sh`, `install.sh`, `modules/02-remnawave.sh` at exact #18 HEAD `8ecb9f35fc74547826b6741372d6f82e48b83868` |
| Acceptance gap | Automatic resume/state machine and disposable-VM interruption matrix are not implemented; only fail-closed re-entry protection is source-tested |

The project invokes the upstream initial installation path. The pinned upstream script's ordinary guard checks only running containers, so stopped containers are invisible; its separate reinstall flow invokes `docker compose down -v --rmi all --remove-orphans` and removes the Compose directories. Before this mitigation, re-running the full profile could repeat earlier stages and then hit upstream “already running” guards; choosing upstream reinstall could destroy database volumes and installed directories. The orchestrator now blocks re-entry before the full profile's backup/system/Remnawave stages and again inside the direct eGamesAPI module. It checks the three pinned Compose roots, `docker ps -a` and Docker volume inventory. Any evidence or inability to query the inventory yields `RECOVERY_REQUIRED` (exit 20) before upstream Git checkout/installer execution. This is a conservative safety gate, not a resumable state machine.

**Implemented mitigation:** the read-only fresh-install guard fails closed on existing/partial Compose roots, symlinked roots, stopped/running containers, known data volumes, and unknown Docker container/volume inventory. It performs no cleanup, restart, compose, volume or Panel mutation. Fast/static and PTY fixtures cover clean state, partial directory preservation, symlinked Compose root, stopped container, retained DB volume, daemon unavailable and failed container/volume inventories; blocked paths prove that upstream Git retrieval and post-install checks do not run.

**Still required to close AUD-18:** implement an explicit, phase-aware resume/recovery state machine or a separately approved/manual recovery flow. Before any destructive recovery, inventory and back up exact data, show operator impact and require separate confirmation. Add VM fault injection after directory creation, Compose startup, DB initialization, Panel registration, Node creation and post-install hardening. Verify no duplicate Panel objects, volume loss, or signal-handling corruption. Automatic resume remains unimplemented.

### eGamesAPI pin and prefill review

The following properties were verified in source:

1. `modules/02-remnawave.sh` fetches the exact commit `93e6631aae5f7bff28eadfc45faab43150cc22c6`, checks the resulting `git rev-parse HEAD`, checks installer version `3.8.4`, and requires both the installer and bundled `src/` directory.
2. The installer is patched only inside a temporary checkout. The project does not patch an already installed copy through this stage.
3. `lib/egamesapi-prefill.py` requires the expected installer version, both Nginx and Caddy Panel+Node module files, and the expected domain variable names. It requires exactly one match for each of the two installer patch anchors; a changed/missing/duplicated anchor fails closed.
4. The wrapper maps project-facing `SUBSCRIPTION_DOMAIN` to upstream `SUB_DOMAIN`, exports the three domain variables and selected language, runs `bash -n` after patching, and only then launches the external installer.
5. The child installer runs with its output directed to `/dev/tty`, not the run log. A non-zero child status is propagated and post-install checks are skipped.
6. The post-install sequence runs the container audit and then Nginx hardening only after the external installer returns success.

**Test coverage already present:** `tests/egamesapi-install-state.sh` covers clean inventory, partial Compose path with sentinel preservation, stopped containers, a remaining database volume, Docker daemon unavailable and container inventory failure. `tests/egamesapi-tty-handoff.py` additionally proves the real stage gate blocks before fake upstream Git retrieval and post-install checks. Existing prefill/TTY tests continue covering version/anchor validation, prefilled domains, operator decline, headless refusal and installer exit propagation. All are fixtures; no real Docker or Panel is touched.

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
| Local evidence | `lib/egamesapi-install-state.sh`, `install.sh`, `modules/02-remnawave.sh` and adversarial tests at exact #18 HEAD `0df8be42d49573a9a295e3f3f5a8545bc5fd11e7` |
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

## Source-level disposition update — 2026-12-21

PR #18 exact-head CI evidence:
- Push run `50699255284`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request run `50699260526`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures `50699260611`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

Source-level disposition:
- **AUD-01:** the direct adapter helper reports `NOT_CONFIGURED` and exits with status 10; it is not presented as completed network configuration. Standard install profiles do not include this manual adapter stage. Operator configuration and runtime evidence remain pending.
- **AUD-02:** ordinary validation is explicitly diagnostic. An opt-in strict service gate requires an explicit `SD_REQUIRED_SERVICES` list and fails closed for empty, malformed, missing or inactive systemd/Docker targets. Stub regressions pass; actual service acceptance remains environment-specific and pending.
- **AUD-12/AUD-13:** WARP profile mutation journals before Panel PATCH, performs bounded read-back/reconciliation, serializes per-profile and shared managed-state writes, and preserves ambiguous transactions without blind compensating PATCH. Mocked regressions pass; disposable live Panel acceptance remains pending.
- **AUD-15:** clearing redirect domains removes only helper-owned HAProxy redirect/ACME rules. Backend deletion/edit requires the explicit ownership marker and exact managed server shape; legacy/unmarked or foreign backend sections are preserved. IPv6 and enable/disable/re-enable regressions pass; real HAProxy parse/reload/runtime acceptance remains pending.
- **AUD-16:** a missing MTProto default route produces a controlled failure without traceback/IndexError or candidate publication; regression passes Fast/static CI.
- **AUD-19:** the pinned eGamesAPI menu rejects Caddy in this managed workflow before initial install and before either destructive reinstall path. Nginx remains the only supported managed backend. Patcher/unit/TTY source fixtures pass; no real eGamesAPI install/reinstall was executed.
- **Still OPEN/PENDING P1:** AUD-03 (application-level restore proof), AUD-06 (fully reproducible Latest/Pinned/Custom dependency selection), AUD-10 (effective Nginx include/hardening acceptance), AUD-11 (disposable live Panel API token acceptance), AUD-14 (Node rollout proof), AUD-18 (partial eGamesAPI install resume/recovery).
- **Still open/review P2:** AUD-04, AUD-05, AUD-07, AUD-08, AUD-09 and AUD-17. AUD-07 is a threat-model/review question, not a confirmed vulnerability; AUD-17 still needs failure-injection tests.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload, or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription, or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only. It is not proof of systemd, live Panel, Node rollout, real HAProxy traffic, or production runtime correctness.

## Follow-up — AUD-18 source mitigation and exact #18 verification — 2026-12-21

PR #18 exact-head CI evidence:
- Push run `50701475747`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request run `50701481478`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures run `50701481489`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

**AUD-18 — mitigation implemented; finding remains OPEN for safe recovery.** The new read-only `egamesapi_install_state_check` gate runs before full-profile replay and before the direct eGamesAPI stage. It inspects the three pinned Compose roots (`/opt/remnawave`, `/opt/remnanode`, `/opt/subscription`), all Docker containers including stopped ones (`docker ps -a`), and matching persistent volume names. Any found state, or an unavailable/incomplete Docker inventory, returns `RECOVERY_REQUIRED` (exit 20) before upstream Git retrieval/installer execution. It does not stop containers, remove directories/volumes, change Compose files, or mutate Panel objects.
  
Fast/static and PTY regressions cover clean state, partial Compose directory with sentinel preservation, stopped containers, retained DB volume, Docker daemon unavailable and container inventory failure; PTY checks prove no upstream fetch or post-install action occurs when blocked. Exact-head CI is green above.
  
**Not implemented:** automatic resume, phase journal for the upstream eGamesAPI installer, idempotent Panel object reconciliation, or destructive recovery. Those remain OPEN and require fault injection after Compose startup, database initialization, Panel registration, Node creation and post-install hardening, plus disposable Ubuntu 24.04 VM evidence. Do not select upstream Reinstall as an automatic recovery path.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only. It is not proof of systemd, live Panel, Node rollout, real HAProxy traffic or production runtime correctness.

## Follow-up — AUD-18 symlink and volume-inventory rejection; exact #18 verification — 2026-12-21

PR #18 exact-head CI evidence:
- Push shell run `50702553137`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50702557970`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures run `50702558047`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

**AUD-18 — mitigation implemented; finding remains OPEN for safe recovery.** The read-only `egamesapi_install_state_check` gate runs before full-profile replay and before the direct eGamesAPI stage. It inspects the three pinned Compose roots (`/opt/remnawave`, `/opt/remnanode`, `/opt/subscription`), all Docker containers including stopped ones (`docker ps -a`), and matching persistent volume names. Existing state, a symlinked root, or an unavailable/incomplete Docker container or volume inventory returns `RECOVERY_REQUIRED` (exit 20) before upstream Git retrieval/installer execution. It performs no cleanup, restart, compose, volume deletion, or Panel mutation.

Fast/static and PTY regressions cover clean state, partial Compose directory with sentinel preservation, symlinked Compose root, stopped containers, retained DB volume, Docker daemon unavailable, failed container inventory and failed volume inventory. PTY checks prove no upstream fetch or post-install action occurs when blocked. Exact-head push/PR CI and migration fixtures pass.

**Not implemented:** automatic resume, a phase journal for the upstream eGamesAPI installer, idempotent Panel object reconciliation, or destructive recovery. Those remain OPEN and require fault injection after Compose startup, database initialization, Panel registration, Node creation and post-install hardening, plus disposable Ubuntu 24.04 VM evidence. Do not select upstream Reinstall as an automatic recovery path.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only, not production runtime correctness.

## Follow-up — AUD-03 Backup journal staging-recovery hardening — 2026-12-21

PR #32 exact-head CI evidence:
- Push shell run `50705848894`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50705853440`: Fast/static PASS; Integration/filesystem PASS.
- Review threads: 0 unresolved.
- PR #32 remains Draft and unmerged, based on `feature/mtproxyl-haproxy-nginx-inspector`.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

**AUD-03 disposition remains OPEN.** PR #32 adds source-level recovery hardening for the Backup operation journal: published staging artifacts are opened via a pinned directory/file descriptor with `O_NOFOLLOW|O_NONBLOCK`; the file must be regular, owned and have an expected link count; a post-publication two-link crash window is accepted only when staging and final archive are the same device/inode. SHA-256 is streamed in 1 MiB chunks with a 1 GiB cap and before/after `fstat` signature comparison. Staging is removed using directory-relative operations only after the open FD and named entry still match the recorded signature. Unsafe, oversized, symlink, FIFO or digest-mismatched staging remains untouched and the operation is recorded as `ambiguous`, not `verified`.

Regression fixtures cover the legitimate hard-link publication crash, sparse oversized staging, symlink replacement with outside sentinel preservation, FIFO without blocking, digest mismatch, and Restore-vs-Backup operation ID separation. Exact-head push/PR CI passes above.

**What this does not prove:** the archive remains a configured application/config-file backup. Docker volumes, database data, Let's Encrypt state, firewall and full VPS recovery are excluded. There is still no accepted end-to-end application restore or live Restore Apply. `Restore Apply` remains DISABLED.

Safety/runtime boundary:
- Restore Apply remains DISABLED; no destination restore, Panel mutation, VPS operation, VM acceptance, service restart or public listener change was performed.
- No Docker volume/database restoration is implied by these archive/journal tests.
- `XRAY_SEND_PROXY=0` remains required. Public `:443`, existing Remnawave Hosts/Profiles, firewall/nftables and client subscriptions remain unchanged.
- CI proves source/static/mock/filesystem regressions only, not production runtime correctness.

## Follow-up — AUD-06 truthful image evidence and Backup recovery boundary — 2026-12-21

PR #18 exact-head CI evidence:
- Push shell run `50706649326`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50706653341`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures run `50706653365`: PASS.
- Review threads: 0 unresolved.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

PR #32 exact-head CI evidence:
- Push shell run `50705848894`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50705853440`: Fast/static PASS; Integration/filesystem PASS.
- Review threads: 0 unresolved.
- PR #32 remains Draft and unmerged; Restore Apply remains DISABLED.

**AUD-06 — source reporting corrected; dependency reproducibility remains OPEN.** The pinned eGamesAPI audit now accurately says that image references, local image IDs and available RepoDigests are displayed in console output only; no durable dependency lock/manifest is written yet. EN/RU regression tests cover that wording. The current pinned upstream Compose still contains mutable refs including `remnawave/backend:3`, `remnawave/subscription-page:latest` and `remnawave/node:latest`; the install flow also relies on a mutable upstream branch fallback in one path and apt package repositories without a version snapshot. The upstream script Git commit pin is not a lock for container image digests or OS package versions. MTProxyL is stronger: its release resolver maps a release to immutable commit plus SHA-256 archive, but that does not create one cross-component Latest/Pinned/Custom policy or persistent install manifest.

No image tags, apt package versions, production Compose files or live running containers were changed. Full AUD-06 closure still requires an explicit policy for Latest/Pinned/Custom per component, trusted version resolution, digest pinning, a durable pre-install dependency manifest and verification that the installed container image digests match that manifest.

**AUD-03 remains OPEN.** PR #32 adds a descriptor-bound, bounded staging journal recovery hash: `O_NOFOLLOW|O_NONBLOCK`, regular-file/owner/link checks, 1 MiB streaming SHA-256 chunks, 1 GiB cap, before/after `fstat` comparison, hard-link identity verification after publication, and directory-relative unlink of the verified operation-owned staging name. Symlink/FIFO/oversized/mismatched staging is preserved and recorded `ambiguous`, not `verified`. Tests cover those paths and the legitimate hard-link crash window. This does not restore databases, Docker volumes, Let's Encrypt state, firewall or full VPS/application state. Restore Apply stays DISABLED.

## Stacked branch topology correction — 2026-12-21

| PR | Branch | HEAD | Base / dependency |
|---|---|---|---|
| #15 | `feature/installer-menu-routing-protection` | `a8160a6cad32c0be38f8a25b2965937a29a8c05b` | `feature/domain-route-inspector-mvp` |
| #16 | `feature/mtproxyl-runtime-inspector` | `b014783a6cf30150281cc76b1a72763a675d6d95` | `feature/domain-route-inspector-mvp` |
| #17 | `feature/sni-cutover-manager-design` | `b61e1bb9a67c2b5613df1110e8aaa9437b0dbc8d` | `feature/mtproxyl-runtime-inspector` |
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `d9cd137351f4fb629947441eaedacd55ac1b2005` | `feature/sni-cutover-manager-design` (intentional stack) |
| #32 | `feature/backup-restore-transaction-lifecycle` | `f78bc6f49686c584c66ddb65289bc0ecb738ce62` | #18 branch |
| #34 | `docs/parallel-agent-handoff-2026-12-17` | `5b660eac42ff623437da9f4b08906f872b2a2c74` | #18 branch |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | #18 branch |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | #18 branch |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | #18 branch |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | #18 branch |

Exact #18 HEAD CI evidence (`d9cd137351f4fb629947441eaedacd55ac1b2005`):
- Push shell run `50707113069`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50707119030`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave migration API fixtures `50707119091`: PASS.
- PR #18 is OPEN / Draft / unmerged; review threads: 0 unresolved.

Git ancestry confirms the feature stack is linear and up to date at each dependency edge: #16 is based on the domain-route-inspector branch; #17 is based on #16's branch; #18 is based on #17's branch and contains its full ancestry. This is intentional stacked-PR structure, not a base mismatch. The separate `integration/workstreams-candidate` line is an alternate candidate branch based on the earlier shared base; preserve it while PRs #38 and #39 remain open.

### Backup/Restore source hardening follow-up — 2026-12-21

**Branch / PR:** `feature/backup-restore-transaction-lifecycle` / #32  
**Exact implementation HEAD before this documentation commit:** `f78bc6f49686c584c66ddb65289bc0ecb738ce62`

The backup operation journal's published-staging reconciliation previously read the entire staging archive with `Path.read_bytes()`, then unlinked by pathname after a separate path check. The recovery path now:

- opens the backup directory through a no-follow directory descriptor and requires effective-user ownership with private `0700` access;
- opens the staging entry relative to that directory FD with `O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC`;
- accepts only regular owned files with one link, except the expected hard-link publication window where the second link is proven to be the verified final archive inode;
- checks the regular archive size against 1 GiB before hashing and calculates SHA-256 in 1 MiB chunks through the pinned FD;
- compares device, inode, mode, owner/group, link count, size and timestamps before/after streaming and before unlink;
- writes a terminal `verified` event only after the staging artifact has been reconciled; symlink, FIFO, oversized, mismatched or otherwise ambiguous staging is preserved and recorded as `ambiguous`.

The journal regression suite covers interrupted staging cleanup, valid hard-link publication recovery, sparse oversized staging, symlink/FIFO replacements, digest mismatch, and a group/world-accessible backup directory. It verifies the unsafe artifact remains untouched until the directory is restored to `0700`.

**Exact-head CI:** push run `50707412971` and pull-request run `50707418230` both PASS for Fast/static and Integration/filesystem.

**Scope not changed:** Backup is still an application/configuration file archive; Docker volumes, database data, Let's Encrypt state and firewall state are not included. Restore Apply remains disabled. There is still no transactional extraction/rollback, DB/volume restore, application quiescence or post-restore health gate. **AUD-03 remains P1 / OPEN.** No VPS or live filesystem restore was performed.

## PR #32 base-sync note — 2026-12-21

This branch is synchronized with the current parent feature branch `feature/mtproxyl-haproxy-nginx-inspector` at `febe8b5bfdd262e0e9f9e8b66cc320a81ebb2977`. The only overlapping changed files were `docs/05_quality/DEFECT_BACKLOG.md` and `docs/05_quality/INSTALLER_AUDIT_FINDINGS.md`; the parent audit/topology updates are retained, and the PR #32 Backup/Restore hardening evidence remains present. All non-documentation Backup/Restore implementation and test files are unchanged by this base sync. Restore Apply remains DISABLED / NOT ACCEPTED.
