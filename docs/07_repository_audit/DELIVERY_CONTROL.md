# Delivery Control — server-deployment

Last updated: 2026-12-23 (UTC)

## Canonical refs

- Canonical Integration: `feature/mtproxyl-haproxy-nginx-inspector`
- Canonical HEAD at start of this delivery slice: `987dc29439e41411058c08d8d5a0132093e9c85d`
- Default branch: `main`
- `main` HEAD: `1d32629310802c770547aa352c16e7908cff7378` (unchanged; no release promotion)
- PR #72 merged: `0312aae153d6c3bbb30fdb9f7ab47f906de98602`
- PR #71 merged: `987dc29439e41411058c08d8d5a0132093e9c85d`

## Open integration work

| PR / branch | State | Current disposition |
|---|---|---|
| #70 `reconcile/ownership-whitelist-lifecycle-2026-12-22` | OPEN / Draft; 589 commits, 64 paths; diverged 589 ahead / 99 behind; not mergeable | Do not merge wholesale. P2 drift-recovery findings in source-provider journal and Client Whitelist artifact-pair rollback can overwrite third-state operator changes; add fingerprint/CAS guard and fault-injection tests. VM harness source pin is stale relative to PR HEAD; VM acceptance remains NOT_RUN. Split and integrate only safe units after these defects are addressed. |
| #71 AUD-06 | MERGED | Managed eGamesAPI OCI digest admission and post-install image provenance are in canonical. This is a scoped installer path, not global dependency reproducibility. |
| #72 product readiness docs | MERGED | Product Readiness Audit and Operational Guide are in canonical. |

## Current MUP delivery candidate

- Branch: `fix/proxy-stack-deferred-sni-resume-2026-12-23`
- Source base: canonical HEAD `987dc29439e41411058c08d8d5a0132093e9c85d`
- Candidate HEAD at the time of this update is recorded by the live PR #73 ref; the PR's current exact HEAD is authoritative.
- PR #73: OPEN / Draft, base canonical Integration, mergeable=true, 27 commits ahead / 0 behind, 10 changed paths.
- Exact-head Push run `51332818908` and PR run `51332833789` completed with Integration/filesystem SUCCESS and Fast/static FAILURE on `a94ad9d`. The job log reaches the end of `tests/installer-profiles.sh` but the returned log omits the failing command from the following management CLI invocation. A traced diagnostic invocation is committed in this candidate but its trace is likewise absent from the returned log. Treat Fast/static as FAIL; do not merge and do not infer a cause from truncated output.
- Intended change: treat Network Adapter exit 12 as a deferred SNI hand-off, not a prerequisite for installing the optional MTProxyL/HAProxy components. The pinned upstream may start the separate MTProto bootstrap engine on temporary TCP/24443 with WEB disabled. Keep the Remnawave SNI/HAProxy ingress OFF until the dedicated Xray loopback listener exists; the stage returns MANUAL_REQUIRED and later resumes through the lifecycle manager only after typed READY, live listener preflight, guarded flags, HAProxy apply and post-apply ACTIVE read-back. If manager reports ACTIVE after a reboot, the module now revalidates the live loopback listener/process before calling MTProxyL start. Absent proxy footprint maps to SKIPPED only when both persisted PROXY guard flags are OFF; orphan flags are NOT_READY.
- Profile acceptance candidate: absent optional proxy footprint = SKIPPED; partial footprint or inactive/ambiguous state = NOT_READY; PASS requires manager ACTIVE, valid managed block, HAProxy service/listener ownership, both PROXY flags and live `127.0.0.1:XRAY_LOOPBACK_PORT` listener owned by the configured Xray process.
- Tests added/changed: proxy-stack orchestration covers adapter MANUAL_REQUIRED continuation, MTProto bootstrap marker versus deferred SNI manager call, stale ACTIVE state without loopback, and process-name prefix rejection. Profile acceptance covers optional SKIPPED, orphan guard flags, partial footprint, inactive manager, missing/wrong Xray process, active loopback and public-bind rejection. These are fixtures/CI, not runtime acceptance.
- No Panel mutation, Node restart, firewall apply, service mutation on a real host, Docker deployment, or production/VM runtime test was performed by this delivery slice.

## MUP acceptance checklist

| Requirement | Status | Evidence / remaining gate |
|---|---|---|
| Canonical Integration and exact CI | PASS | Canonical `987dc294...` Push and PR Fast/static + Integration/filesystem all SUCCESS. |
| Clean Ubuntu 24.04 install | NOT_RUN | No disposable Ubuntu Server 24.04 VM in this session. |
| Standard Panel + local Node install | NOT_RUN | Source path and profile exist; combined Panel+Node upstream topology is not recommended for production. |
| Extended proxy first-install continuation | IN_PROGRESS | PR #73 candidate defers only SNI ingress; separate MTProto bootstrap may run on :24443; exact-head CI pending; disposable VM required after merge. |
| SNI activation safety | SOURCE_GUARDED / NOT_RUN | PR #73 rechecks exact live Xray process both before OFF→READY enable and before ACTIVE resume; typed READY, guarded PROXY flags and post-apply ACTIVE remain required; end-to-end traffic not tested. |
| Extended / Extended+ / Cascade Exit profile acceptance | IN_PROGRESS | Candidate checker consumes persisted lifecycle evidence and live loopback listener; exact-head CI pending, VM/traffic NOT_RUN. |
| Cascade Entry host preparation | SOURCE_ONLY | Profile path exists; no VM acceptance. |
| CLI/TUI management | SOURCE_ONLY | Code paths exist; no live management/restart/upgrade acceptance. |
| Health checks and runtime diagnostics | PARTIAL | Local checkers exist; actual service/remote reachability acceptance NOT_RUN. |
| Safe update / rollback | PARTIAL | AUD-06 source/dependency pins scoped to managed eGamesAPI path; broader installer/update rollback acceptance NOT_RUN. |
| Backup/Restore | DEFERRED / DISABLED | Repository Backup/Restore Apply must remain disabled until its own transaction/recovery and disposable-VM gates pass. |
| Routing Protection and nftables | SOURCE/CI ONLY | No live ruleset or client-traffic acceptance; production firewall is untouched. |

## P0 / P1 delivery blockers

1. **P1 — Clean proxy-stack sequence**: PR #73 must pass exact-head Push and PR Fast/static + Integration/filesystem. Then validate on disposable Ubuntu 24.04: fresh install, adapter MANUAL_REQUIRED, separate MTProto bootstrap on :24443, SNI ingress OFF, resume after Xray inbound, manager ACTIVE, real client SNI/PROXY path, reboot with Xray missing, restart persistence and rollback.
2. **P1 — No production-supported profile yet**: current Standard/Extended/Extended+/Cascade Exit service profiles use eGamesAPI combined Panel + local Node; upstream warns against combined production topology. Define/test supported separated topology before calling this production MUP.
3. **P1 — #70 lifecycle safety**: fix drift-preserving recovery in `lib/routing/source_provider_transaction.py` and `lib/routing/whitelist/dlc.py`; refresh VM source pin and exact source tree/parents; rerun CI; only then integrate safe ownership/whitelist units. VM-01…VM-08 and 9 joint scenarios NOT_RUN.
4. **P1 — Runtime proof**: all profiles, systemd/Docker state, actual network listeners, client traffic, restart and update/rollback are NOT_RUN on disposable Ubuntu 24.04.
5. **P1 — Backup/Restore Apply**: remains DISABLED; no waiver.

## Confirmed runtime boundaries

- No production VPS operations.
- No disposable VM acceptance executed.
- No live Remnawave Panel/Node changes.
- No live Docker deployment or image read-back from a real daemon.
- No live systemd lifecycle, firewall/nftables apply, public :443 cutover, or real client traffic test.
- CI/fixtures must not be represented as runtime PASS.

## Branch cleanup

### Can delete after verifying no open PR references

- `docs/product-readiness-audit-2026-12-23` — `6d620a5393132722eab2018c7a6f90a529895816`; 0 ahead / 75 behind canonical, no unique commits.
- `feature/aud06-egamesapi-digest-admission-2026-12-23` — `236823f0b7a43b210eae8fcf1adfd7c082a2b342`; 0 ahead / 1 behind canonical, fully integrated in #71.
- `work/aud06-final-security-hardening-20261223` — `ead408407f9d3b48d9d4e262fbb7768a2f1f55b7`; 0 ahead / 25 behind canonical, no unique commits.
- `work/aud06-readback-hardening-20261223` — `513ba1683778e721be4ede2428b49af647ff9d2c`; 0 ahead / 52 behind canonical, no unique commits.

### Must keep

- Canonical Integration `987dc294...` and `main` `1d326293...`.
- #70 head branch `reconcile/ownership-whitelist-lifecycle-2026-12-22` — open PR / unique work.
- `feature/ownership-provenance-lifecycle` — 278 ahead / 352 behind, unique ownership implementation; source of #70 work.
- `feature/client-whitelist-transaction-lifecycle` — 243 ahead / 352 behind, unique Client Whitelist implementation; source of #70 work.
- Current fix branch `fix/proxy-stack-deferred-sni-resume-2026-12-23` — active MUP fix.

### Requires separate audit; do not delete

- `feature/remnawave-user-migration` — 88 ahead / 2811 behind; 8 unique migration files.
- `fix/warp-local-panel-api` — 22 ahead / 4068 behind; 15 unique paths. Determine whether this old work is still wanted before closing/deleting.
- Any future PR head/base branch or branch referenced by another workstream.

## Next concrete operation

Get exact-head Push and PR Fast/static + Integration/filesystem PASS for the proxy-stack deferred-SNI fix. Fix any concrete failures, then merge normally and verify canonical; after that schedule disposable Ubuntu 24.04 acceptance for the full Extended path.
