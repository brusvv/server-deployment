# Delivery Control — server-deployment

Last updated: 2026-12-23 (UTC)

## Canonical refs

- Canonical Integration: `feature/mtproxyl-haproxy-nginx-inspector`
- Canonical HEAD after PR #73: `8c9319acabff7b618c28b774bd93c25a170fbcd8`
- Default branch: `main`
- `main` HEAD: `1d32629310802c770547aa352c16e7908cff7378` (unchanged; no release promotion)
- PR #72 merged: `0312aae153d6c3bbb30fdb9f7ab47f906de98602`
- PR #71 merged: `987dc29439e41411058c08d8d5a0132093e9c85d`

## Open integration work

| PR / branch | State | Current disposition |
|---|---|---|
| #70 `reconcile/ownership-whitelist-lifecycle-2026-12-22` | OPEN / Draft; 589 commits, 64 paths; `mergeable=false` | Do not merge wholesale. Existing drift-recovery/CAS and rollback findings remain P1; base advanced with #73, so refresh exact base/mergeability before any integration. Keep restore disabled. |
| #71 AUD-06 | MERGED | Managed eGamesAPI OCI digest admission and post-install image provenance are in canonical. Scoped path only. |
| #72 product readiness docs | MERGED | Product Readiness Audit and Operational Guide are in canonical. |
| #73 deferred SNI proxy-stack | MERGED | Merge commit `8c9319acabff7b618c28b774bd93c25a170fbcd8`; all four pre-merge CI jobs and both post-merge CI jobs passed. |

## Integrated MUP delivery change

- Branch: `fix/proxy-stack-deferred-sni-resume-2026-12-23`
- Source base: canonical HEAD `987dc29439e41411058c08d8d5a0132093e9c85d`
- PR #73 source HEAD: `19a62d26e9fe79cf6566962d0e476f44dfb93e6e`; merge commit: `8c9319acabff7b618c28b774bd93c25a170fbcd8`.
- Final PR diff: 13 files; PR #73 is CLOSED / MERGED. The `main` branch was not changed.
- Exact-head Push run `51336844075` and PR run `51336856984`: Fast/static PASS and Integration/filesystem PASS on the same source HEAD `19a62d2`.
- Root cause of Fast/static churn: (1) `tests/installer-profiles.sh` retained a stale source-contract assertion that demanded early `exit 12`/stop behavior in `modules/15-proxy-stack.sh`; current intended contract defers that manual Xray hand-off while continuing independent MTProxyL bootstrap. Updated the assertion to verify the deferred continuation message and `result == 12` branch. (2) A temporary diagnostic ERR trap in `tests/management-cli.sh` intercepted the expected exit code 2 in the non-TTY fixture and terminated the test before it could assert that code. Removed the temporary traps; retained only `ci-fast.sh` wrapper that logs the CLI test tail on actual failure. No expected error handling was removed from production CLI. Do not merge.
- Intended change: treat Network Adapter exit 12 as a deferred SNI hand-off, not a prerequisite for installing the optional MTProxyL/HAProxy components. The pinned upstream may start the separate MTProto bootstrap engine on temporary TCP/24443 with WEB disabled. Keep the Remnawave SNI/HAProxy ingress OFF until the dedicated Xray loopback listener exists; the stage returns MANUAL_REQUIRED and later resumes through the lifecycle manager only after typed READY, live listener preflight, guarded flags, HAProxy apply and post-apply ACTIVE read-back. If manager reports ACTIVE after a reboot, the module now revalidates the live loopback listener/process before calling MTProxyL start. Absent proxy footprint maps to SKIPPED only when both persisted PROXY guard flags are OFF; orphan flags are NOT_READY.
- Profile acceptance candidate: absent optional proxy footprint = SKIPPED; partial footprint or inactive/ambiguous state = NOT_READY; PASS requires manager ACTIVE, valid managed block, HAProxy service/listener ownership, both PROXY flags and live `127.0.0.1:XRAY_LOOPBACK_PORT` listener owned by the configured Xray process.
- Tests added/changed: proxy-stack orchestration covers adapter MANUAL_REQUIRED continuation, MTProto bootstrap marker versus deferred SNI manager call, stale ACTIVE state without loopback, and process-name prefix rejection. Profile acceptance covers optional SKIPPED, orphan guard flags, partial footprint, inactive manager, missing/wrong Xray process, active loopback and public-bind rejection. These are fixtures/CI, not runtime acceptance.
- No Panel mutation, Node restart, firewall apply, service mutation on a real host, Docker deployment, or production/VM runtime test was performed by this delivery slice.

## MUP acceptance checklist

| Requirement | Status | Evidence / remaining gate |
|---|---|---|
| Canonical Integration and exact CI | PASS | Canonical merge commit `8c9319a...`; post-merge Fast/static and Integration/filesystem both SUCCESS. |
| Clean Ubuntu 24.04 install | NOT_RUN | No disposable Ubuntu Server 24.04 VM in this session. |
| Standard Panel + local Node install | NOT_RUN | Source path and profile exist; combined Panel+Node upstream topology is not recommended for production. |
| Extended proxy first-install continuation | CI PASS / RUNTIME NOT_RUN | PR #73 integrated; exact-head Push and PR CI passed; post-merge CI passed. Disposable Ubuntu 24.04 runtime acceptance remains required.
| SNI activation safety | SOURCE_GUARDED / NOT_RUN | PR #73 rechecks exact live Xray process both before OFF→READY enable and before ACTIVE resume; typed READY, guarded PROXY flags and post-apply ACTIVE remain required; end-to-end traffic not tested. |
| Extended / Extended+ / Cascade Exit profile acceptance | CI PASS / RUNTIME NOT_RUN | Source/fixture coverage passed; VM/traffic NOT_RUN. |
| Cascade Entry host preparation | SOURCE_ONLY | Profile path exists; no VM acceptance. |
| CLI/TUI management | SOURCE_ONLY | Code paths exist; no live management/restart/upgrade acceptance. |
| Health checks and runtime diagnostics | PARTIAL | Local checkers exist; actual service/remote reachability acceptance NOT_RUN. |
| Safe update / rollback | PARTIAL | AUD-06 source/dependency pins scoped to managed eGamesAPI path; broader installer/update rollback acceptance NOT_RUN. |
| Backup/Restore | DEFERRED / DISABLED | Repository Backup/Restore Apply must remain disabled until its own transaction/recovery and disposable-VM gates pass. |
| Routing Protection and nftables | SOURCE/CI ONLY | No live ruleset or client-traffic acceptance; production firewall is untouched. |

## P0 / P1 delivery blockers

1. **P1 — Disposable runtime acceptance**: on a clean disposable Ubuntu Server 24.04 VM, test fresh install, Network Adapter MANUAL_REQUIRED hand-off, separate MTProto bootstrap on :24443, SNI remains OFF, resume after live Xray loopback inbound, HAProxy preflight/apply/read-back, actual client path, reboot and safe rerun.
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

### SAFE_TO_DELETE (not deleted; connector has no delete-ref action)

- `work/aud06-final-security-hardening-20261223` — `ead408407f9d3b48d9d4e262fbb7768a2f1f55b7`; 0 ahead / 25 behind canonical, no unique commits, not referenced by an open PR.
- `work/aud06-readback-hardening20261223` — `513ba1683778e721be4ede2428b49af647ff9d2c`; 0 ahead / 52 behind canonical, no unique commits, not referenced by an open PR.

### NEEDS_AUDIT (do not delete)

- `docs/product-readiness-audit-2026-12-23` and `feature/aud06-egamesapi-digest-admission-2026-12-23` were absent from the live branch listing; no deletion action was attempted. Verify from GitHub UI if their historical refs should be pruned.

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

Run the full Extended proxy-stack runtime acceptance on a clean disposable Ubuntu Server 24.04 VM; preserve SNI OFF and report NOT_RUN until the actual VM evidence exists.
