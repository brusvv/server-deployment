# PR #15 source audit and disposition

**Repository:** `brusvv/server-deployment`<br>
**Source PR:** [#15 — installer menu / routing / protection](https://github.com/brusvv/server-deployment/pull/15)<br>
**Source branch:** `feature/installer-menu-routing-protection`<br>
**Source HEAD at audit:** `1858d84cc7b6d745976bcaeebbe22d6b3721f15b`<br>
**Source base:** `feature/domain-route-inspector-mvp` at `40c4adbdc385816fef59ff7c3ddedc6e02bd01a6`<br>
**Observed source PR state:** open, Draft, `mergeable=false`, 300 commits, 53 changed paths.<br>
**Integration candidate at initial review:** PR #69 branch `reconcile/profile-readiness-inspector-2026-12-22`, HEAD `e6837dfd235e6e7892f3c894e93dfd126ca79783`.

## 1. Decision

Do **not** merge PR #15 as a whole. Its history is divergent, and its earlier versions of the journal, nftables Guard, management menu and installer orchestration are superseded by newer architecture.

The 15 previously identified added files have now been individually classified below. Their unique useful behavior is either already in the #67 → #69 stack, replaced with a stronger implementation, or deliberately not carried forward because the old implementation has no unique lifecycle guarantee.

This is not yet authorization to close PR #15. The PR contains 53 changed paths, not only the 15 additions. The file-level additions audit is complete; the remaining non-additive diff still needs a final review of all 38 other paths before PR #15 is closed or its source branch is deleted.

## 2. Audit of the 15 added files

| # | Source file | Disposition | Evidence / rationale |
|---:|---|---|---|
| 1 | `lib/remnawave_config_inspector.py` | Integrated in #69 | Current inspector validates one loopback inbound, expected port, PROXY protocol, and now also validates that the expected host is itself a loopback IP and the port is an integer TCP port. It emits only a secret-safe summary. |
| 2 | `checks/profile_acceptance.py` | Integrated in #69 | Current profile-aware read-only acceptance covers Standard, Extended, Extended+, Cascade Entry and Cascade Exit Panel. Adapter-dependent profiles remain `NOT_READY` while the live Node hand-off is unverified. |
| 3 | `lib/routing/extended_plus_journal.py` | Integrated in #67 | Current stacked implementation has durable run/component lifecycle and recovery-required semantics. Do not transplant the older implementation. |
| 4 | `tests/extended-plus-journal.py` | Replaced by current #67 tests | The active regression suite exercises current journal transitions and failure/recovery behavior. |
| 5 | `tests/profile-acceptance.py` | Integrated in #69 | Current profile policy tests explicitly prevent `MANUAL_REQUIRED` from becoming PASS. |
| 6 | `checks/mtproxyl-status.py` | Not ported; superseded | The old adapter only called the upstream `mode --json`, mapped `running` to RUNNING/STOPPED/UNKNOWN and printed engine/log metadata. It always exited 0, including UNKNOWN, and supplied no ownership or backend readiness gate. Current `checks/mtproxyl-runtime-inspect.py` validates the managed HAProxy service, process/unit ownership, listener inventory, configuration routing and loopback backends. The native MTProxyL CLI remains reachable through the integrations menu. |
| 7 | `checks/profile-acceptance.sh` | Integrated in #69 | Current shell entrypoint is present and dispatches to `checks/profile_acceptance.py`. |
| 8 | `docs/05_quality/INSTALLER_AUDIT_2026-12-09.md` | Historical source; not copied verbatim | The dated report is a historical snapshot with old branch/CI claims. The current `INSTALLER_AUDIT_FINDINGS.md` is the active register and the quality README points to that register and current acceptance runbooks. The old INST-AUD-20/21/22 findings are summarized in section 4 below with their present-day interpretation. |
| 9 | `docs/05_quality/PROFILE_ACCEPTANCE.md` | Integrated and updated in #69 | Documentation now explains the strict read-only profile contract and manual runtime boundary. |
| 10 | `docs/05_quality/REMNAWAVE_CONFIG_PROFILE_INSPECTION.md` | Integrated and updated in #69 | Documents the GET-only UUID detail lookup and the fact that stored profile PASS does not prove Node rollout or listener readiness. |
| 11 | `tests/install-check-only.py` | Adapted and integrated in #69 | The old test assumed an 11-stage check traversal. The current documented direct `--check` path is a read-only preflight, so the adapted test asserts that only preflight runs, failures propagate, and no deployment state or backup directory is created. Registered in Integration CI and `tests/test-manifest.json`. |
| 12 | `tests/install-run-policy.py` | Adapted and integrated in #69 | The old test treated direct `--run` as the Extended+ profile. The current direct CLI is a legacy single-host route; the menu-driven Extended+ profile is a separate orchestrated route. The adapted test checks the actual current stage order, optional skip/failure behavior, required-stage stop, and truthful `MANUAL_REQUIRED` reporting. Registered in Integration CI and the manifest. |
| 13 | `tests/mtproxyl-status.py` | Not ported; replaced by stronger runtime tests | `tests/mtproxyl-runtime-inspect.py` covers systemd state/ownership, PID/cgroup identity, listener ownership, routing and backend evidence, including adversarial cases. The legacy status wrapper does not add an independent safety invariant. |
| 14 | `tests/network-adapter-manual.sh` | Integrated and expanded in #69 | Current PTY/headless fixture verifies the controlling-TTY gate, no API access in check/dry-run, token absence, numbered selection, and that stored-profile PASS still ends with status 12. |
| 15 | `tests/remnawave-config-inspector.py` | Replaced by #69 `tests/config-profile-inspector.py` | The replacement covers inspector outcomes, Server Guard integration, GET-only API access, UUID-bound detail lookup, malformed DTOs, secret exclusion, EOF/Ctrl+C, invalid selection and identity-safe picker behavior. |

## 3. Other material feature clusters in the 53-path diff

The source PR also modifies older versions of shared files. The following clusters have a newer owner in the active stack or the canonical menu architecture:

- **Extended+ execution journal:** owned by PR #67. The source branch's older journal/test changes must not be copied over the newer durable journal.
- **nftables Guard Disable/Restore:** owned by PR #68. Its ownership checks, table-handle revalidation, recovery backup semantics and restore publication rules must remain the newer implementation.
- **Config Profile inspection and profile acceptance:** owned by PR #69. The old branch's inspector/test files are not separate feature slices.
- **Server Guard numbered profile identity selection:** the separate PR #66 implementation is now ported into #69. The numbered GET-only profile list/selector is registered as `protection.xrayserverguard.profiles.select` in the shared management-action registry; the TUI calls it through the dispatcher, requires stdin/stderr TTY, emits JSON on stdout and keeps prompts on stderr. Cancellation/EOF/empty result is the explicit exit-10 skip path. Subsequent Server Guard operations use the selected UUID, including backup listing and rollback filtering. PR #66 should be considered superseded only after #69's exact-head CI and a complete changed-file comparison confirm no unique source path remains; preserve the PR/branch until then.
- **Management UI:** the old monolithic menu additions are not to be transplanted directly. Current TUI screens are split under `installer/management/menus/` and read-only actions go through `installer/management-actions.sh`. MTProxyL runtime inspection uses the stable `mtproxyl.runtime.inspect` action; the native MTProxyL management CLI remains accessible through the External Panels menu.
- **Backup dry-run / clean-host skip:** `tests/backup-dry-run.sh` remains the current suite and now covers both no-mutation dry-run/check-only and a host with no application/config paths. That case returns optional status 10 without creating backup state. Direct `install.sh --run` now calls the backup stage through the optional-stage dispatcher, and Extended+ declares backup optional, so a clean-host pre-install skip cannot abort system/eGamesAPI setup. The stronger Backup operation journal/archive tests remain the source of truth; Restore Apply stays disabled.
- **System preparation check-only:** PR #15 added a non-mutating inventory branch to modules/01-system.sh. This was not present in the current branch: direct install.sh --check --stage system could reach apt-get and directory creation. The read-only guard is now ported before the confirmation/apt path. It checks package presence with dpkg-query, reports missing directories without creating them, and exits before apt-get/install/mkdir. tests/installer-system-guard.py now covers both check and dry-run with fake commands, while tests/installer-contracts.py guards the branch ordering.
- **Localization and installer contracts:** the old menu strings and tests belong to a prior TUI layout. Current menu/action catalog and RU/EN test coverage are the source of truth.
- **Full-path `install.sh --check` runner (deliberately deferred):** PR #15 changes the default check path from preflight-only to running every stage script in `SD_MODE=check`. The current canonical CLI contract intentionally remains read-only preflight-only, as asserted by `tests/install-check-only.py`; individual stage checks remain available through `--stage`. The old aggregate runner also counts expected optional outcomes as failures: a clean-host backup may return 10 (SKIPPED), and the proxy-stack check may return 10 when no reviewed installer wrapper is supplied. Expanding the default check path is a separate UX/contract change requiring an explicit outcome model for optional skips, warnings and manual hand-off. Do not copy the old `run_check_stage` loop wholesale into the current direct single-host route.

## 4. Reconciliation of historical INST-AUD-20/21/22

### INST-AUD-20 — MTProxyL and occupied ports

The old finding assumed MTProxyL would take public TCP/443 immediately and therefore treated the expected Xray owner on :443 as a blocker. The current architecture stages MTProxyL on a separate temporary bootstrap port; the existing Xray public :443 owner is explicitly allowed to remain running during bootstrap.

Current `modules/04-mtproxyl.sh` checks the HTTP-01 port and the temporary bootstrap port before invoking the reviewed wrapper. It does not stop or replace existing listeners. A busy port fails the optional proxy component before the third-party installer runs. `modules/15-proxy-stack.sh` maps the child failure to the optional-stage failure contract, and the profile dispatcher records an incomplete optional component instead of falsely claiming success or aborting unrelated required stages. The current `tests/mtproxyl-installer-guard.sh` verifies that occupied :80 and occupied temporary bootstrap port prevent installer execution, while an existing Xray :443 listener is allowed during bootstrap.

**Disposition:** the old public-:443 assumption is obsolete under the staged bootstrap topology. Preserve the current port ownership guard; do not restore the old rule that treats Xray's :443 listener as a conflict.

### INST-AUD-21 — eGamesAPI Caddy incompatibility

The current managed workflow pins the eGamesAPI source and applies a strict compatibility prefill before executing its installer. Nginx is the supported backend for the managed post-install audit/hardening path. Selecting Caddy is rejected before install or destructive reinstall, and the operator is told this constraint before the installer starts.

Regression coverage is in `tests/egamesapi-prefill.py` and the eGamesAPI TTY hand-off tests. The current source explicitly documents and checks the Nginx-only managed workflow.

**Disposition:** resolved at source/preflight level. Caddy support is not implemented; do not reintroduce a Caddy path without backend-aware runtime audit and hardening.

### INST-AUD-22 — direct `install.sh --run` profile context

The historical finding described an earlier direct-run route that was intended to execute Extended+ but omitted `SD_INSTALL_PROFILE=remnawave-extended-plus`. The current direct CLI route is not the Extended+ profile route: it is the legacy single-host path with its own optional integration policy. The menu/profile orchestrator owns the explicit Extended+ sequence and its mandatory Routing & Protection stage.

The adapted `tests/install-run-policy.py` now tests the current direct CLI contract rather than preserving the old stage order. It also checks that status 12 is not collapsed into success: direct run continues safe optional stages but prints an incomplete/MANUAL_REQUIRED summary.

The 38-path review also found one separate behavior from the old branch that had not yet been carried forward: the direct `install.sh --run` path still opened the Shadowsocks Bridge settings wizard whenever a TTY was present. That prompt is unrelated to the single-host direct route and can confuse or alter local cascade settings during a normal installation. The implicit call has now been removed; `--configure-bridge` remains the explicit opt-in entrypoint. A PTY regression feeds input to a controlling terminal and asserts the direct run does not display or consume the bridge prompt. The source branch's explicit-only behavior is therefore preserved.

**Disposition:** the old Extended+ direct-run assumptions are superseded, but the explicit-only bridge wizard behavior has now been ported. Do not add Routing & Protection to the direct legacy route simply to satisfy the old test. Keep the menu-driven Extended+ profile as the explicit protected installation path.

## 5. Final source/target comparison and disposition

The source PR head `1858d84cc7b6d745976bcaeebbe22d6b3721f15b` was compared against the #69 candidate tree at `7572f6860bf8061092fff985a82a37c9d84b9ae6`. Both recursive Git trees were complete (not truncated). The comparison covered all 53 paths reported by PR #15:

- 3 paths are byte-for-byte identical: `checks/profile-acceptance.sh`, `checks/profile_acceptance.py`, and `tests/profile-acceptance.py`.
- 46 paths exist in both trees but have different blob hashes because the current implementation was hardened, refactored or superseded; their behavior-level dispositions are recorded in sections 2–4 and the feature-cluster review above.
- 4 source paths are intentionally absent from the candidate: `checks/mtproxyl-status.py` and `tests/mtproxyl-status.py` are superseded by the stronger MTProxyL runtime inspector/test suite; `docs/05_quality/INSTALLER_AUDIT_2026-12-09.md` is a historical snapshot, not an active runbook; and `tests/remnawave-config-inspector.py` is superseded by `tests/config-profile-inspector.py`.

This is a full changed-path comparison, not a claim that the source and target files are byte-identical. The current integration deliberately preserves the newer contracts rather than importing older file versions. The unique current-stack behavior from the modified paths is accounted for: read-only system check/dry-run, clean-host backup skip, explicit-only Bridge configuration, Nginx-only eGamesAPI compatibility gate, safe MTProxyL bootstrap/port handling, truthful MANUAL_REQUIRED propagation, and UUID-bound Server Guard selection through the shared action dispatcher.

One potentially useful enhancement remains deliberately deferred: PR #15's aggregate all-stage `--check` mode. It is not required for the current direct single-host CLI contract, which remains preflight-only. It should be designed and tested as a separate user-visible check mode if requested; the old runner is not copied because it does not distinguish the current optional-stage SKIPPED outcomes from failures.

**Disposition:** PR #15 has no remaining feature that must be transplanted into the current integration stack. Do not merge it. It can be closed as superseded/deferred after recording this audit; its historical source diff remains accessible from the closed PR. The source branch can then be removed to reduce branch clutter.


## 6. Verification boundary

The exact #67 and #68 stack heads have separate successful Push and Pull Request CI evidence. The #69 candidate at `7572f6860bf8061092fff985a82a37c9d84b9ae6` passed both exact-head workflows: Push run `50971100240` and Pull Request run `50971107083`; each run's Fast/static and Integration/filesystem jobs concluded `success`. Any subsequent code or documentation commit creates a new SHA and must be validated independently; these results are not inherited.

No live Remnawave Panel, Node, VPS, systemd, firewall, nftables, public listener or disposable VM was changed or tested as part of this source audit. Disposable-VM and real runtime acceptance remain separate gates.
