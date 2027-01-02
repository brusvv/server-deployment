# VPS-2 — Current Execution and Acceptance Plan

**Checkpoint:** 2027-01-02  
**Repository:** `brusvv/server-deployment`  
**Working branch:** `work/vps2-extendedplus-final-audit-20261229`  
**Current branch HEAD:** `16c59df06a3394dc853cbe731ed01e58f262a33d`.  
**Code/test acceptance HEAD:** `3920c745604be7fa09610c4dad8abc2b046a71e4`.  
**Exact-head CI:** run [#9653](https://github.com/brusvv/server-deployment/actions/runs/53315724138) on the code/test HEAD — Fast/static **PASS**, Integration/filesystem **PASS**, Ubuntu 24.04 worker crash acceptance **PASS**. Documentation-only HEAD `16c59df06a3394dc853cbe731ed01e58f262a33d` passed all three jobs in run [#9654](https://github.com/brusvv/server-deployment/actions/runs/53316332018).

> This is the current execution/status document for the working branch. Older roadmap, acceptance and audit documents remain useful for detailed historical requirements, but their branch names, dates, status tables and release-specific statements must not override this checkpoint.

## 1. Delivery policy

The primary product objective remains **Extended+ MUP on a clean Ubuntu Server 24.04**.

Apply the rule **Finish, Don't Expand**:
1. Close demonstrated P0/P1 defects that affect the Extended+ product path.
2. Prove integration between components, not just individual test success.
3. Complete disposable-VM runtime acceptance and real traffic checks.
4. Keep optional topology/provider development bounded and separate from the core MUP gate.
5. Defer unrelated P2 refactors, Restore Apply and destructive component-uninstall work unless a concrete safety defect blocks P0.

Do not infer runtime readiness from source presence, documentation, unit tests or CI.

## 2. Current checkpoint

| Area | Source / integration | Exact-head CI | Runtime / end-to-end | Current disposition |
|---|---|---|---|---|
| Universal Installer Journal core | Implemented | PASS | Partial L4 PASS; full matrix NOT_RUN | Real Ubuntu 24.04 profile-owner/worker crash fixture passed; clean-VM installation and full recovery matrix remain |
| Direct CLI and profile orchestration | Implemented | PASS | Focused L4 PASS; full install NOT_RUN | Real `installer/main.sh` + `install.sh` fixture verifies owner SIGKILL, live worker detection and guarded reconciliation |
| Extended+ journal linkage | Implemented; Host Binding is included in the routing-protection lifecycle | PASS | NOT_RUN | J-03/J-04 changes are in the current branch; runtime crash/recovery acceptance remains |
| Journal redaction and CLI recovery diagnostics | Implemented | PASS | NOT_RUN | J-05/J-06 source/test changes present; independent review/runtime evidence remain separate |
| Client Whitelist | Implementation and adversarial regression coverage present | PASS | NOT_RUN | F-05 server-side Panel CAS remains a separate unresolved limitation |
| Xray Server Guard / DNS | Implementation and regression coverage present | PASS | NOT_RUN | Live Panel, Node, Xray and real policy traffic not accepted |
| RU-zone / nftables Guard | Implementation and regression coverage present | PASS | NOT_RUN | Kernel apply/coexistence, IPv4/IPv6 traffic and reboot acceptance not run |
| Remnawave / Node | Installer/API integration present | PASS | NOT_RUN | Disposable Panel/Node and real client connection evidence missing |
| MTProxyL-managed HAProxy | Existing managed path and regression coverage present | PASS | NOT_RUN | Real service/ACME/WEB/MTProto/SNI traffic acceptance remains |
| Independent HAProxy / Variant B | Provider selection, ownership discovery/guards, fragment renderer and read-only preflight foundations present | PASS | NOT_RUN | Independent provisioning, lifecycle/recovery and disposable-VM acceptance incomplete |

**Overall MUP verdict: NOT READY.** The current CI is green, but no current disposable Ubuntu 24.04 Extended+ acceptance bundle or end-to-end client traffic evidence is established by this checkpoint.

### Two-track priority — explicit project decision

The plan deliberately separates two goals and their release gates:

1. **Extended+ MUP is the primary delivery objective.** Finish the current integration, perform the bounded independent source review, then prove the complete product path on a clean disposable Ubuntu Server 24.04. Do not call MUP accepted from CI or source review alone.
2. **Variant B is a separate, bounded ingress-development track.** Preserve the provider foundations, release discovery and read-only preflight already implemented. Continue with WP2.1b as a separately scoped package, followed by the independent HAProxy adapter, lifecycle/recovery and its own runtime acceptance. Variant B work must not replace, delay or be counted as completion of the primary Extended+ MUP gate.

**Immediate order:** exact-head CI → limited independent Installer Journal / Extended+ integration review → disposable Ubuntu 24.04 Extended+ acceptance. Variant B WP2.1b may proceed in parallel only as a bounded package with separate ownership and acceptance. No broad architecture expansion while the primary runtime gate remains open.

### Installer Journal findings

The current branch history includes:
- Journal Core and its unit/fault-injection tests.
- Direct CLI tracking and interactive profile orchestration.
- Journal initialization before routing-protection preparation mutations.
- Extended+ linkage for Host Binding and component operations.
- Recovery outcome handling and cancellation mapping.
- Shared free-text secret redaction and CLI recovery diagnostics.

J-01 through J-06 must not be copied forward as all-open work. J-01/J-02 and the later J-03/J-04/J-05/J-06 implementation changes are present in this branch history. Keep a finding open only if a current exact-source regression or independent review reproduces it. CI PASS is not runtime recovery proof.

## 3. MUP work order — primary track

### MUP-01 — Final targeted source and integration review

**Status:** bounded source/integration review PASS; the direct stage-worker recovery boundary is partially mitigated and now has focused real-process acceptance on GitHub-hosted Ubuntu 24.04. Code/test HEAD `3920c745604be7fa09610c4dad8abc2b046a71e4` passed run #9653 (Fast/static, Integration/filesystem and Installer worker crash acceptance); documentation-only HEAD `16c59df06a3394dc853cbe731ed01e58f262a33d` passed run #9654. The fixture runs the real `installer/main.sh` and `install.sh` wrappers with inert modules, kills the outer profile owner while a registered worker is alive, verifies reconciliation is refused, then stops the worker and reconciles without resuming. This is focused process-lifecycle evidence, not clean-install or full Extended+ runtime acceptance. IJ-01 remains PARTIALLY MITIGATED because detached descendants and module-spawned daemons are not comprehensively tracked; explicit operator evidence is still required. See [Installer Journal Integration Review](../07_repository_audit/INSTALLER_JOURNAL_INTEGRATION_REVIEW_20270101.md).

Review only the critical Extended+ execution path:
- installer entrypoint → run admission → journal begin → stage ownership;
- Domain Wizard mutation boundary;
- direct `install.sh --run` and `--run --stage`;
- `routing-protection` stage → Host Binding → Client Whitelist → Server Guard → nftables → auto-update;
- outer/inner journal linkage and specialized journal preservation;
- cancellation, non-zero exit, optional skip/failure and uncertain-effect mapping;
- redaction of detail/evidence/recovery diagnostics.

Acceptance: no journal begins after a relevant mutation; no uncertain effect is marked safe to retry; every child operation is linked or explicitly classified; no specialized transaction journal is replaced; no secrets are persisted. The source review confirmed these properties. IJ-01 follow-up is deliberately narrow: reproduce a live child surviving parent SIGKILL; require explicit `--confirm-workers-stopped` before CLI reconciliation; print instructions to inspect descendants and linked child journals; verify the operator sequence in a disposable Ubuntu 24.04 fixture. The flag is an operator attestation, not automated proof. If runtime evidence justifies it, evaluate PID/start-ticks/boot-id worker hand-off; do not add a generic process-group check without proving it cannot include unrelated processes or miss daemonized workers. Do not start a broad repository refactor.

### MUP-02 — Client Whitelist / Panel concurrency disposition

**Status:** local supported-writer serialization and transaction compensation are implemented; bounded source audit reconfirmed that Panel-side conditional update is NOT_VERIFIED. F-05 remains OPEN.

The current Client Whitelist path sends ordinary `PATCH /api/subscription-templates` and then performs GET/read-back. The shared Remnawave transport accepts method/path/body but has no conditional-header argument. The checked public API reference and Python SDK controller do not document an ETag/If-Match/revision precondition. This is not proof that no private upstream mechanism exists, but there is no supported contract on which to build safe CAS. See [F-05 Panel Conditional Update Capability Audit](../07_repository_audit/F05_PANEL_CONDITIONAL_UPDATE_AUDIT_20270101.md).

Do not add speculative headers/body fields or claim GET/compare/PATCH is atomic. Closure requires a version-specific official contract plus a disposable Panel stale-write test, or an explicit upstream confirmation that no CAS exists and a documented single-writer/maintenance-window operational boundary. Production mutation was not performed.

### MUP-03 — Disposable Ubuntu 24.04 Extended+ acceptance

**Status:** NOT_RUN. The execution contract is split across two runbooks because the existing Extended+ Runtime Acceptance Runbook is explicitly post-install and is not an installation guide.

**Provisioning preflight:** `scripts/provision-runtime-acceptance-do.sh` is present and defaults to plan-only. Its `--execute` path creates billable DigitalOcean resources and requires a dedicated Ed25519 SSH keypair, the operator's public IPv4 `/32`, verified provider-console/snapshot recovery, and two typed confirmations. No disposable VM has been provisioned and no paid resource has been created. Do not execute or create provider resources without explicit owner approval.

1. Run [Extended+ Clean Install Acceptance — Disposable Ubuntu 24.04](../05_quality/EXTENDED_PLUS_CLEAN_INSTALL_ACCEPTANCE_RUNBOOK.md) on a fresh isolated VM. It covers the first install, exact profile/stage ordering and outer Installer Journal lifecycle.
2. After installation, run [Extended+ Runtime Acceptance Runbook](../05_quality/EXTENDED_PLUS_RUNTIME_ACCEPTANCE_RUNBOOK.md) from its read-only baseline phase. It covers already-installed service health, protection component evidence, real traffic and reboot/recovery.

Use a separate disposable VM, not the user's production VPS. Pin exact checkout SHA, OS image, architecture, resources and snapshot. Capture sanitized, checksummed evidence. The two runbooks together form the MUP-03 acceptance contract; neither one alone is a full MUP PASS.

Required coverage:
1. Clean install and profile stage ordering.
2. Remnawave Panel, local Node, Xray and API-token scopes/read-back.
3. Routing source selection, pinned DLC, IPv4/IPv6 RU-zone preparation and reproducible Client Whitelist artifacts.
4. Client Whitelist preview/apply/read-back, fresh subscription and positive/negative client controls.
5. Server Guard preview/apply, Xray config read-back, reload/health and real traffic.
6. nftables preview/apply, SSH/control-plane preservation, Docker coexistence, IPv4 scope and reboot persistence.
7. Installer Journal normal completion, optional skip, required failure, SIGINT/SIGTERM/SIGKILL, stale owner, parent SIGKILL with surviving child worker, concurrent run, corrupt state and evidence-based reconciliation. Recovery must inspect linked child journals and live worker processes before the explicit CLI confirmation.
8. Restart/reboot and post-reboot policy/traffic verification.
9. Recovery from interrupted operations using the component-specific journals and outer Installer Journal.

Each mutation requires a separate explicit owner approval. Do not use production for fault injection. No full MUP PASS while any required runtime assertion is NOT_RUN, BLOCKED, NOT_READY or FAIL.

### MUP-04 — Supporting items

- Keep dependency provenance / immutable image and package evidence as a P1 workstream where it blocks reproducibility.
- Keep Backup/Restore Restore Apply disabled until its own full application/database/volume recovery acceptance.
- Keep component uninstall disabled or ownership-scoped until its separate destructive VM acceptance.
- Do not let unrelated P2 cleanup block Extended+ MUP.

## 4. Variant B — separate bounded workstream

Variant B means **independent Server Deployment HAProxy → MTProxyL Nginx**, with MTProxyL retaining its supported Nginx, Selfmask and ACME responsibilities.

It is not the same as the existing MTProxyL-managed HAProxy mode.

### Version and release policy — mandatory

There is **no global fixed allowlist of MTProxyL version numbers** for release discovery or Variant B. In particular, 1.9.7 and 1.9.9 are not the only permitted versions. Any remaining restriction must be explicitly scoped to a particular legacy topology and must not be presented as a global release limit.

The current release-discovery implementation dynamically discovers official stable SemVer releases. Release provenance/integrity and topology compatibility are separate:
- Resolve the official stable tag to an immutable commit.
- Verify the exact official archive asset and SHA-256 metadata/bytes.
- Keep `VERIFIED`, `UNVERIFIED` and `BLOCKED` as release-integrity/bootstrap states, not as a hard-coded list of allowed version numbers.
- `UNVERIFIED` is not a claim of safety, but it is not automatically equivalent to `INCOMPATIBLE`.
- The compatibility registry is certification metadata for known source/topology evidence. Absence from the registry must not prevent release discovery or read-only inspection.
- A release must not be marked topology-compatible merely because its archive downloaded successfully.
- Do not execute an unreviewed upstream installer as root. Keep the reviewed bootstrap, immutable release metadata and install-time integrity checks.

MTProxyL 1.9.7 and 1.9.9 are historical source-review examples. Their recorded commits/source hashes are evidence for those exact tags only, not a version policy or a ceiling. Newer and older official stable releases must be discovered dynamically and assessed by their actual source capabilities, settings, generated fragment and runtime evidence.

**Residual legacy-path restrictions found during this plan review:** `checks/mtproxyl-web-preflight.py` still calls `verified_version()` and therefore blocks releases absent from the compatibility registry for the legacy MTProxyL-managed WEB transition. `checks/mtproxyl-offline-render.py` still pins its renderer to MTProxyL 1.8.21. These are path-specific restrictions, not the dynamic release selector and not the new Variant B preflight. They must be reviewed in WP2.1b: either replace them with a tested capability/source contract or clearly scope the restriction to that exact legacy renderer workflow. Do not silently remove source-integrity checks or pretend these legacy paths are already version-agnostic.

### Current Variant B milestones

| WP | Scope | Status |
|---|---|---|
| WP1 | Explicit ingress provider selection, ownership discovery, address-aware port conflict policy and fail-closed stage guards | Source implemented; merged PR history includes #89; exact-head CI PASS |
| WP2.0 | External-Nginx fragment parser/validator and Remnawave SNI route renderer | Source and fixture tests present; CI PASS |
| WP2.1a | Read-only capability-based External-Nginx preflight, dynamic SemVer, actual settings/ports and generated fragment validation | Implemented in `7505776`; CI #9593 PASS and current HEAD CI #9594 PASS |
| WP2.1b | Dynamic bootstrap/install contract and residual legacy WEB gates across discovered releases | NEXT; release discovery already dynamic. Audit the vendored bootstrap, `verified_version()` callsites and 1.8.21 offline renderer; remove only unjustified version restrictions while retaining integrity/capability checks |
| WP2.1c | Dedicated independent HAProxy binary/config/systemd adapter with strict ownership | NOT_IMPLEMENTED |
| WP2.1d | Full provider-aware installer orchestration and supported MTProxyL backend transition | PARTIAL / NOT_ACCEPTED |
| WP2.1e | Transaction journal, backup, read-back, rollback and interruption recovery for provider transition | NOT_IMPLEMENTED |
| WP2.1f | Disposable Ubuntu 24.04 runtime: ACME, Selfmask, WEB, MTProto, Remnawave SNI, Xray and real PROXY traffic | NOT_RUN |

Current preflight proves only a read-only source-capability/config-fragment contract. It does not prove service provisioning, certificate issuance/renewal, live listeners, public traffic or rollback. The provider must continue to fail closed while runtime acceptance is outstanding.

Variant B is not a prerequisite for the base Extended+ MUP when the selected deployment uses the already-supported MTProxyL-managed mode. If the owner selects Variant B as the required production topology, its runtime acceptance becomes a release gate for that topology.

## 5. Verification ladder

Use separate evidence levels and never promote a result between levels without the next test:

| Level | Evidence | What it proves |
|---|---|---|
| L0 | Syntax, lint, compile, manifest and architecture checks | Source structure only |
| L1 | Unit and local filesystem tests | Deterministic local behavior |
| L2 | Mocked API, PTY, subprocess, fault-injection and concurrency tests | Simulated integration contracts |
| L3 | GitHub CI on exact HEAD, both primary jobs | Reproducible CI regression result |
| L4 | Disposable Ubuntu 24.04 VM, actual services/systemd/filesystem | Host runtime behavior |
| L5 | Real client sessions, traffic, IPv4/IPv6, external reachability | End-to-end product behavior |
| L6 | Separately approved reboot/recovery and destructive lifecycle acceptance | Operational persistence and recovery |

Current code/test evidence: L3 PASS on `88902477a7cb2bd4a901804aa2cead2bbcbe6aa1`, run #9608; latest documentation-only F-05 audit HEAD `9243df2e0a693f187aadc369fbfbd099e01556f1` passed run #9609. Clean-install companion runbook added in `961bcbb25caeaecd18d659ef680093dcb9e5212a`. L4-L6 remain NOT_RUN for the full Extended+ MUP and Variant B.

## 6. Release gates and stop conditions

Stop and mark BLOCKED / RECOVERY_REQUIRED when:
- public listener or service ownership is ambiguous;
- a candidate config does not pass the exact selected binary's syntax check;
- source/release integrity cannot be established for privileged execution;
- a Panel object, Node or Config Profile identity is ambiguous;
- rollback would overwrite operator changes or depends on a path being modified;
- firewall changes could cut off SSH/control-plane access;
- a stage has an uncertain side effect and no evidence-based reconciliation exists;
- a runtime claim is based only on a process, file, CI job or generated artifact.

No public :443 transition, production Panel mutation, production firewall change or production service restart is implied by this plan.

## 7. Progress reporting

Do not publish a weighted MUP percentage until the component matrix is revalidated against current source, exact-head CI and runtime evidence. The earlier approximately 56% figure is historical and must not be carried forward as a current score.

Report separately:
- functional/source progress;
- test and exact-head CI status;
- runtime acceptance progress;
- release readiness.

Every status must cite the exact SHA, command/workflow, environment and evidence artifact.