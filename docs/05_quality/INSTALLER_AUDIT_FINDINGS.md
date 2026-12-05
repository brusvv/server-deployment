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
| AUD-06 | P1 | Dependency versions | The eGamesAPI source checkout is pinned, but upstream runtime dependencies and image references may still be mutable/dynamically fetched. The installed stack is therefore not fully reproducible. | Add selectable Latest/Pinned/Custom policy, resolve and record concrete versions/digests before execution. Details below. |
| AUD-07 | P2 / review | Backup archive extraction | Archive validation checks paths, entry types and link safety before extraction. A possible check/use race between validation and extraction remains a review question; this audit has not demonstrated an exploitable race. | Inspect extraction implementation and filesystem assumptions; add adversarial race/fault tests if the threat model requires it. Do not label as confirmed vulnerability without reproduction. |
| AUD-08 | P2 | HAProxy config editor | The editor assumes a constrained structure (one managed bind/server entry in expected sections). Non-standard or ambiguous configs may be rejected rather than edited. | Test against actual supported MTProxyL templates, IPv4/IPv6, comments, multiple bind lines and repeated runs. Document supported grammar. |
| AUD-09 | P2 | MTProxyL | The stage is a hand-off to an operator-supplied local installer, not a versioned downloader/installer managed by this repository. | Make provenance/version explicit; consider optional verified download flow with checksum/signature policy. |
| AUD-10 | P1 / review | Nginx hardening | The helper prepends `server_tokens off;` to the managed config file and relies on in-container `nginx -t`. Validity depends on where this file is included in the effective Nginx context. Rollback is attempted on validation/reload failure. | Inspect the exact generated Nginx include graph for the pinned eGamesAPI version and test against a real container config. |
| AUD-11 | P1 / acceptance | WARP Panel API token | The manager logs in as an administrator, checks JWT role, creates a full-scope token and stores it mode 0600. Unit tests mock this API sequence; live compatibility of endpoint, request schema, scopes and expiry has not been established. | Validate against disposable Panel versions; minimize scopes if API supports it; verify token lifecycle and revocation. |
| AUD-12 | P1 | WARP profile transaction | If PATCH succeeds but the subsequent GET/read-back fails due to a transient API error, the current path can exit before attempting rollback. | Treat the update as a transaction with a pre-recorded recovery state; attempt bounded read-back/reconciliation and rollback on ambiguous outcome. |
| AUD-13 | P1 | WARP local state | Panel mutation occurs before the local managed-profile record is saved. A local write failure can leave a Panel change that the manager cannot recognize as managed on the next run. | Persist a pending operation/journal before PATCH; commit local state only after read-back; add recovery for interrupted operations. |
| AUD-14 | P1 / acceptance | WARP rollout | A successful Config Profile read-back confirms the Panel profile, not successful rollout/application on the attached Node. | Add explicit post-update Node rollout/status verification; otherwise report PANEL_UPDATED / NODE_ROLLOUT_UNVERIFIED, not complete. |

Priority labels indicate audit urgency, not proof of exploitability. “Review” and “acceptance” labels are deliberate where source review alone cannot establish runtime failure.


| AUD-15 | P1 | HAProxy redirect disable | When `HTTP_REDIRECT_DOMAINS` becomes empty, `patch_http_frontend()` returns immediately. Previously generated redirect/ACME rules are therefore left in the active candidate instead of being removed. Clearing the setting does not disable redirects that were enabled earlier. | Make empty configuration actively remove only the adapter-managed redirect/ACME rules and remove the now-unused managed ACME backend when safe. Add enable → disable → re-enable idempotence tests. |
| AUD-16 | P2 | HAProxy parser error handling | When Remnawave SNI domains are non-empty but the expected `default_backend mtproxyl_mtproto` line is absent, `patch()` can index `default[0]` without validating that exactly one match exists. This can raise an uncaught `IndexError` rather than a controlled validation error. | Validate exactly one expected default route before indexing; add malformed-fixture regression. |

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
