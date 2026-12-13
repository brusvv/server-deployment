# Audit plan

Target branch: `feature/mtproxyl-haproxy-nginx-inspector`

This document tracks the full audit and refactoring plan. Preliminary findings must be validated against the current branch before implementation.

## P0 — Safety and correctness
- [ ] Audit every destructive operation and owned resource: paths, systemd units, Docker containers/projects/volumes/images, firewall rules, users, and credentials.
- [ ] Split uninstall into isolated operations for Server Deployment, MTProxyL/Telemt, HAProxy integration, WARP, and Remnawave.
- [ ] Canonicalize and allowlist deletion paths; reject root/system/parent/overlapping paths, unsafe symlinks, and unexpected mount points.
- [ ] Abort deletion if a managed service cannot be stopped.
- [ ] Detect shared Docker resources before deleting images, volumes, or containers.
- [ ] Verify PROXY Protocol across HAProxy sender, Xray receiver, and observed source-IP preservation; operator flags alone are not proof.
- [ ] Add regression tests for all above failure modes and preservation of unrelated Remnawave resources.

## P1 — Architecture
- [ ] Map every module, dependency, subprocess, config read/write, and privileged side effect.
- [ ] Define shared inspector result contracts and desired/observed/verified state.
- [ ] Keep inspectors read-only and renderers side-effect-free.
- [ ] Implement transactional config apply: backup, render, validate, permission/ownership checks, atomic replace, reload, health verification, rollback.
- [ ] Separate MTProxyL release discovery, verification, and installation.
- [ ] Consolidate duplicated system/port/service probes without creating a god object.
- [ ] Complete ingress cutover orchestration with preconditions, confirmation, health checks, and rollback.

## P2 — Maintainability and optimization
- [ ] Identify duplicated Bash/Python logic; move complex parsing, validation, path handling, and transaction logic into tested Python where appropriate.
- [ ] Keep Bash as thin system orchestration and CLI entrypoints.
- [ ] Model supported scenarios and prerequisites explicitly instead of accumulating independent flags.
- [ ] Reuse a runtime snapshot during each diagnostic operation.
- [ ] Cache release metadata with bounded freshness while retaining install-time integrity checks.
- [ ] Measure installer/inspector timings and profile before optimizing CPU, memory, or I/O.

## P3 — Real-world acceptance
- [ ] Test on a disposable VPS matching supported OS/runtime.
- [ ] Verify TLS, SNI, VLESS/REALITY, XHTTP where applicable, MTProto, WEB/Selfmask, and ACME.
- [ ] Verify PROXY Protocol source-IP preservation end-to-end.
- [ ] Test port conflicts and interactions with existing Nginx, Xray, Docker, and systemd services.
- [ ] Inject failures at every cutover stage and prove rollback.
- [ ] Test fresh install, rerun/idempotency, upgrade, partial recovery, enable/disable, and uninstall.
- [ ] Publish a compatibility matrix for MTProxyL releases and topology variants.

## Target responsibility boundaries
- **Core:** config, state, structured results, logging, errors, transactions.
- **Providers:** Remnawave, MTProxyL, Telemt, eGamesAPI.
- **Inspectors:** read-only systemd, Docker, ports, HAProxy, Xray, network, filesystem observations.
- **Renderers:** deterministic candidate configs; no activation.
- **Lifecycle:** install/enable/disable/uninstall/upgrade/rollback for owned resources.
- **Orchestration:** ordered workflows, bootstrap, ingress cutover.

Invariant: inspectors do not mutate; renderers do not activate; lifecycle only changes resources it owns; orchestrators coordinate and verify.

## Required deliverables
- [ ] Repository inventory and dependency graph.
- [ ] Side-effect/resource-ownership matrix.
- [ ] Config/state source-of-truth map.
- [ ] Findings register with severity, file/function/test evidence, impact, and remediation.
- [ ] Duplication/complexity review and measured performance hotspots.
- [ ] Test coverage map: unit, static, PTY, filesystem, mocked acceptance, real VPS.
- [ ] File/function-level refactoring backlog with acceptance criteria.
- [ ] Final scorecard for architecture, security, reliability, maintainability, performance, testability, and production readiness.

## Definition of done
High/critical findings have documented dispositions; destructive operations are ownership-scoped; failures do not leave unsafe partial state; rollback is verified; inspector output distinguishes facts from assertions; supported topologies pass automated and real-VPS acceptance; performance claims are measured.

## Execution rules
1. Audit before broad refactoring.
2. Use small reviewable commits on this branch.
3. Preserve behavior unless a finding justifies a deliberate change.
4. Add regression tests with correctness/security fixes.
5. Never run destructive tests against production or a live user VPS.
6. CI is necessary but not sufficient for production readiness.
7. Record assumptions and unresolved questions explicitly.


---

# Re-audit snapshot — 2026-12-13

Audited branch HEAD: `e2cc3005a356894f583e0e01a5ba84b7ba258fa0`.

The branch is 14 commits ahead of the original audit-plan commit `e4dfb25d2806bf0bbf87dd0e4fefc1debe9de8d5`. The current review covers the MTProxyL bootstrap/release path, SNI lifecycle manager, HAProxy candidate generation, WEB preflight/offline renderer, proxy-stack orchestration, uninstall, and the current CI result. This is a focused deep audit of the feature's critical paths, not yet a line-by-line audit of all 307 repository paths.

## Current evidence and status

- PR #18 remains Draft/open; head is `e2cc3005...`.
- Latest checked PR workflow run: [49101694608](https://github.com/brusvv/server-deployment/actions/runs/49101694608).
- Integration/filesystem job passed.
- Fast/static job failed in `test_resolve_version_retries_atom_fallback_when_rest_metadata_is_incomplete`.
- Failure is a real runtime defect, not a flaky ShellCheck or environment failure: `scripts/mtproxyl_release_discovery.py::main()` calls `_discover_from_feed(fetch)`, but `fetch` is not defined in that scope. The failing line is in the current HEAD. The latest commit's test-import adjustment did not resolve this.
- The integration suite passing does not cover this release-resolver path; CI currently has a split result and must not be summarized as green.

## Confirmed findings

### P0 — Release resolver can fail during fallback

**Evidence:** `scripts/mtproxyl_release_discovery.py::main`, `--resolve-version` branch; `tests/test_mtproxyl_release_discovery.py::test_resolve_version_retries_atom_fallback_when_rest_metadata_is_incomplete`.

When REST metadata is incomplete, the install-time resolver enters the Atom fallback and raises `NameError: name 'fetch' is not defined`. This breaks the path between selecting a release and resolving its immutable commit/archive digest whenever REST returns an incomplete/blocked record but Atom fallback could verify it.

**Fix:** make the fetch dependency explicit and injectable. For example, have `main(argv=None, fetch=None)` choose `fetcher = fetch or _default_fetch`, call `discover(fetcher)`, and call `_discover_from_feed(fetcher)`. Keep one fetcher for both attempts. Add a CLI-level regression proving fallback success and fallback failure behavior. Do not mask unexpected programming exceptions as an empty release list.

### P0 — Uninstall continues after service stop/disable failure

**Evidence:** `modules/09-uninstall-components.sh`.

The service loop uses `systemctl disable --now "$unit" || warn ...`, then proceeds to remove the unit file and later delete configured component/state directories. A failed stop is therefore downgraded to a warning even though the process may still be using files that are about to be removed.

**Fix:** make stop/disable a hard precondition for removing that service's unit or owned files. If a service cannot be stopped, record it as retained, skip its unit and dependent paths, and return a non-zero/partial status. Never delete a running service's executable/config/data. Add tests for stop failure, disable failure, unit-file removal failure, and mixed success across multiple services.

### P0 — Uninstall resource scope is broader than component ownership

**Evidence:** `modules/09-uninstall-components.sh`.

The one-shot component-removal action can remove Remnawave Compose data, MTProxyL/HAProxy directories, WARP state and the complete configured `STATE_DIR`. It runs Compose down with `--rmi all --volumes --remove-orphans`; this intentionally destroys project volumes and may remove image tags shared by other Compose projects. The prompt documents the destructive behavior, but the operation still couples unrelated products and their state into one confirmation.

**Fix:** split removal into independent actions and resource manifests: Server Deployment state, MTProxyL/Telemt, HAProxy integration, WARP, and Remnawave. Require a per-component preview and confirmation. Before deleting Docker images/volumes, inspect project labels and references from other containers/projects; remove only resources proven to be owned and unused. Preserve shared state and unrelated Remnawave data by default.

### P1 — SNI status can overstate runtime correctness

**Evidence:** `lib/haproxy_bootstrap_manager.py::get_status()`.

The manager reports ACTIVE when the managed markers are present, the configured port has a listener whose `ss` output contains the word `haproxy`, the service is active, and both PROXY flags are `1`. This does not independently prove that the listener belongs to the configured systemd unit, that the unit uses the configured HAProxy binary/config, that the running process loaded the candidate config, or that the Xray receiver still accepts PROXY protocol. The READY prompt is explicitly an operator attestation and is not checked through the Panel API.

**Fix:** expose separate facts in status: config-marker state, unit identity, process/cgroup ownership, listener ownership, candidate syntax, runtime route/backend checks, Xray receiver attestation age/source, and end-to-end PROXY source-IP verification. Use ACTIVE only when all required machine-verifiable checks pass; otherwise use READY_WITH_ATTESTATION or DEGRADED. Do not represent a human confirmation flag as a runtime observation.

### P1 — Release compatibility policy has multiple sources of truth

**Evidence:** `config/mtproxyl-compatibility.json`, `scripts/mtproxyl_compatibility.py`, `checks/mtproxyl-web-preflight.py`, and `checks/mtproxyl-offline-render.py`.

The compatibility registry lists verified releases 1.8.21–1.8.24 and is consumed by the WEB preflight. The offline renderer separately hardcodes version 1.8.21, its commit and source blob hashes. Release discovery can select newer verified releases, but the offline renderer's compatibility assumptions remain fixed to the baseline. This creates a policy mismatch that can make a release appear installable/preflight-compatible while the later offline render rejects its source snapshot.

**Fix:** choose one explicit policy. Preferred: pass the installed version/commit into a shared compatibility loader and obtain all source pins/topology constraints from the registry; have both WEB preflight and offline renderer consume the same verified entry. If the renderer is intentionally baseline-only, enforce that restriction before install/cutover and say so in the compatibility matrix. Add one integration test per verified release proving the same decision across discovery, preflight and render.

### P1 — Lifecycle state and config mutation are not one transaction boundary

**Evidence:** `lib/haproxy_bootstrap_manager.py`, `modules/13-haproxy-bootstrap.sh`, `modules/14-haproxy-bootstrap-disable.sh`.

The manager owns the two PROXY guard flags while the shell stages own HAProxy candidate replacement/reload. This separation is reasonable, but correctness depends on a multi-step protocol spanning two processes and two files. The manager backs up and writes flags before applying the HAProxy stage, then restores flags on failure. The disable path removes the listener first and resets flags afterward. A crash, power loss, concurrent invocation, or manual edit between these operations can leave flags, config markers and runtime listener in different states. No explicit cross-process lifecycle lock is evident in the manager.

**Fix:** introduce a single lifecycle transaction coordinator with an exclusive lock and durable operation journal. Model states such as PREPARING, APPLYING, VERIFYING, ACTIVE, ROLLING_BACK, DEGRADED. Record original config hash, candidate hash, backup paths, flag snapshot, operation ID and last completed step. On startup, detect incomplete transactions and offer deterministic recovery; never infer success from flags alone.

### P1 — The HAProxy feature has several parallel parsers/renderers

**Evidence:** `lib/haproxy_config.py`, `lib/haproxy_bootstrap_config.py`, `checks/mtproxyl-offline-render.py`, `checks/mtproxyl-readiness.py`, `checks/mtproxyl-runtime-inspect.py`.

These tools each parse subsets of MTProxyL settings and HAProxy sections with their own regex/line scanners and topology assumptions. They serve different workflows, but duplicated parsing rules can drift: a config accepted by one checker may be interpreted differently by another. The offline renderer is particularly large (about 58 KB) and combines source verification, settings parsing, runtime inspection, candidate rendering, topology checks and reporting.

**Fix:** do not merge them into one giant inspector. Extract small shared primitives: strict settings parser with duplicate-key detection; HAProxy section/endpoint model; domain/port validators; systemd unit identity; listener ownership; candidate validation. Keep scenario-specific policies separate. Renderers should return candidate bytes + structured diagnostics and never write active files. Inspectors should consume the same normalized snapshot and remain read-only.

### P2 — Runtime probes and state are not yet a shared snapshot

**Evidence:** `modules/05-haproxy.sh`, `modules/13-haproxy-bootstrap.sh`, `modules/14-haproxy-bootstrap-disable.sh`, `lib/haproxy_bootstrap_manager.py`, and the MTProxyL runtime inspector.

Port ownership, service status, process hints, settings and unit identity are checked repeatedly in separate stages. Rechecking before mutation is correct, but repeated ad-hoc probes increase code and create subtly different definitions of "the same" fact.

**Fix:** create a per-operation immutable inspection snapshot with timestamp, command exit status, raw evidence and normalized facts. Revalidate only facts that can change between preflight and apply (especially listener ownership and service identity). Never reuse stale observations across separate invocations.

### P2 — CI currently proves mock behavior, not deployed topology

**Evidence:** `tests/ci-fast.sh`, `tests/ci-integration.sh`, the feature acceptance plan and PR #18 validation notes.

The suites provide useful static, PTY, mocked filesystem and config-render coverage. They do not prove the actual MTProxyL release's behavior on a disposable VPS, the live systemd unit/process ownership, PROXY source-IP preservation, public :443 handover, ACME transitions or rollback after a real HAProxy reload failure. The PR itself correctly states that no live VPS/client acceptance is claimed.

**Fix:** retain CI as the fast safety net and add a disposable-VM acceptance lane with explicit topology fixtures and fault injection. Separate "mocked contract passed" from "upstream source reviewed" and "runtime acceptance passed" in the status report.

## Refined target architecture

Use a **Ports-and-Adapters + explicit state machine** design, not a broad rewrite and not a generic "server manager" abstraction.

1. **Domain model / policy**
   - Supported topologies: `bootstrap_mtproto_only`, `shared_web_native_haproxy`, and (only if supported) `external_haproxy_nginx`.
   - Each topology declares listeners, backends, SNI routing precedence, PROXY sender/receiver contracts, required certificates, ports, service owner and allowed transitions.
   - A release compatibility record maps release version + immutable commit to supported topologies and exact source pins.

2. **Read-only inspection adapters**
   - `SystemdInspector`, `SocketInspector`, `ProcessOwnerInspector`, `DockerInspector`, `FilesystemInspector`, `XrayConfigInspector`, `HAProxyRuntimeInspector`.
   - Return a common result envelope: `status`, `observed_at`, `source`, `value`, `evidence`, `warnings`, `errors`.
   - No adapter writes config, restarts services or changes firewall.

3. **Pure policy + render layer**
   - Validate desired topology against one normalized snapshot.
   - Render deterministic candidate config (bytes + SHA-256 + diff + ownership metadata).
   - Run exact installed HAProxy binary in config-test mode.
   - No active-file mutation and no lifecycle commands from this layer.

4. **Lifecycle transaction service**
   - Exclusive lock, durable journal, private backup, candidate staging, ownership/mode preservation, atomic replace, reload, runtime verification, rollback.
   - One operation ID links logs, backup, journal, config hash and post-check evidence.
   - Resource ownership manifest prevents touching upstream/user-managed resources.

5. **Workflow orchestrators**
   - `InstallBootstrapWorkflow`: clean install only; release verification; installer hand-off; verify CLI/settings/binary/config/service/Telemt; report installed-but-not-routed distinctly.
   - `EnableSniWorkflow`: Xray inbound attestation; PROXY receiver confirmation; candidate route; apply; end-to-end source-IP check.
   - `DisableSniWorkflow`: remove only managed block; verify Xray/Telemt/public listeners remain; reset flags after verified apply.
   - `EnableSharedWebWorkflow`: quiesce bootstrap, verify version/topology/cert/DNS/port handoff, perform the upstream mutating WEB operation under a separate explicit confirmation, render/validate, apply and rollback.
   - `UninstallComponentWorkflow`: isolated ownership-scoped cleanup.

## Recommended refactoring sequence

### Phase 0 — Stabilize and establish evidence (do first)
1. Fix the undefined `fetch` in release resolver and add the CLI-level fallback regression.
2. Get both Fast/static and Integration/filesystem jobs green on the exact same HEAD.
3. Reconcile compatibility registry vs offline-renderer version policy.
4. Add a regression for stop failure proving uninstall retains service files and data.
5. Freeze destructive changes until the ownership matrix and disposable fixtures exist.

### Phase 1 — Define contracts without behavior changes
1. Add topology schema and transition matrix.
2. Add common `InspectionResult` and normalized port/service/process models.
3. Add a resource ownership manifest (path, service, config, Docker resource, state, owner, cleanup policy).
4. Document source-of-truth precedence for `ports.env`, `services.env`, `domains.env`, MTProxyL `settings.conf`, HAProxy config and observed runtime state.
5. Add architecture/dependency graph and call graph for modules 04/05/13/14/15.

### Phase 2 — Consolidate read-only inspection
1. Extract settings parser, domain/port validation and HAProxy section parsing.
2. Make runtime inspector and bootstrap manager use common unit/process/listener evidence.
3. Keep all probes read-only; return UNKNOWN on missing permission/tool/ambiguous ownership.
4. Reuse a single snapshot within each invocation; revalidate before apply.

### Phase 3 — Make lifecycle transactional
1. Add lock + journal and recovery semantics.
2. Unify candidate apply/rollback helpers for enable and disable.
3. Treat flags as desired/operator-attested configuration only; derive observed state from actual files, processes and listeners.
4. Add crash injection after every journal transition and before/after atomic replace/reload.

### Phase 4 — Normalize release compatibility
1. Make registry the sole release/topology compatibility policy.
2. Pass immutable release identity into every preflight/renderer.
3. Keep bootstrap installer blob pin and archive SHA verification; do not weaken either.
4. Cache only discovery metadata with TTL; always revalidate selected tag/commit/digest immediately before install.
5. Test malformed API/Atom payloads, rate-limit fallback, tag mismatch, duplicate semantic versions/assets and checksum mismatch.

### Phase 5 — Isolate uninstall ownership
1. Separate each component's preview, confirmation, stop, cleanup and post-check.
2. Refuse cleanup on failed stop or ambiguous ownership.
3. Canonicalize paths and reject symlinked ancestors/mount boundaries.
4. Delete Docker resources only after proving exclusive ownership and no external references.
5. Add preservation tests for unrelated containers, images, volumes, services, certificates and state.

### Phase 6 — Disposable-VM acceptance and performance
1. Run fresh install, rerun, partial recovery, upgrade, enable/disable, WEB transition and uninstall on disposable VMs.
2. Verify public :443 owner and no interruption during staged bootstrap.
3. Verify SNI precedence, MTProto fallback, WEB/Selfmask/ACME, Xray/Telemt health and PROXY source-IP preservation.
4. Inject HAProxy syntax, reload, health, filesystem, systemd and process-owner failures.
5. Measure wall-clock timings and command counts for installer, status and preflight; optimize only demonstrated hot paths.

## Updated prioritization

| Priority | Work item | Reason |
|---|---|---|
| P0 | Release resolver undefined variable | Current install-time fallback can crash; current Fast CI fails |
| P0 | Uninstall stop-failure behavior | Can remove files while service may still be running |
| P0 | Uninstall resource isolation | Couples unrelated state and destructive Docker resources |
| P1 | Compatibility registry / offline renderer policy | Newer selectable releases may not match fixed renderer pins |
| P1 | Runtime status evidence | ACTIVE can be inferred from weak process/flag checks |
| P1 | Lifecycle lock + journal | Multi-file, multi-process transition can be left inconsistent |
| P1 | Shared parser/inspection contracts | Prevents checker drift and duplicate logic |
| P2 | Disposable VM acceptance | Required before production-readiness claim |
| P2 | Profiling and probe optimization | No measured performance bottleneck yet |

## Audit limitations

- No live VPS, Remnawave Panel, Xray Config Profile, firewall, or production service was accessed or changed.
- No performance benchmark was run; performance ratings remain unmeasured.
- The full repository inventory contains 307 paths. This snapshot deeply reviews the critical MTProxyL/HAProxy paths and CI evidence, but does not claim a line-by-line audit of every unrelated module.
- All findings above are source/CI observations; real network behavior still requires disposable-VM acceptance.


---

## Дополнение: безопасное обновление установленной Remnawave Panel

Исследован образец из [brusvv/server-manager-1, ветка fix/beta-1-install-update-safety](https://github.com/brusvv/server-manager-1/tree/fix/beta-1-install-update-safety), HEAD `f4d04fe7aaf150e2fe61b3ac8387b264d795cb5f`.

### Что именно реализовано в источнике

В `lib/panel/management.sh` функция `panel_update_installed()` проверяет наличие исполняемого management script, предупреждает о pre-v2.8.1 миграции, вызывает его штатный `backup`, затем выполняет локальную миграцию `/opt/remnawave/.env` и только после неё вызывает штатный `update`.

`panel_migrate_env_for_remnawave_v2()` атомарно преобразует legacy env keys: переносит `JWT_AUTH_SECRET` в `APP_SECRET` только если новый ключ ещё отсутствует, удаляет дубликат legacy key при наличии APP_SECRET, а также удаляет перечисленные устаревшие ключи. Для пустого/no-op результата возвращает успех. Для ошибки миграции update не запускается.

Источник содержит отдельную regression test `test_panel_update_installed_env_migration.sh`, которая проверяет реальную загрузку функции, порядок backup → migrate → update, no-op миграцию и запрет update при отсутствии .env. `test_install_update_safety.sh` относится к обновлению самого server-manager Git checkout (branch/origin/dirty-tree/fast-forward), а не к Remnawave Panel update.

### Как это адаптировать в Server Deployment

Не копировать legacy v2 .env миграции буквально: сначала определить фактические версии/схемы Remnawave, поддерживаемые eGamesAPI deployment и текущей веткой. Не предполагать, что их env keys совпадают с источником.

Добавить отдельный Remnawave lifecycle action/menu entry, например `remnawave-update`, который:
1. Проверяет, что целевой Compose project и management/update entrypoint действительно принадлежат ожидаемой установке.
2. Получает фактический текущий state: Compose project path, services, image references/digests, running/stopped state, Panel health, Node state, eGamesAPI installer/management version, topology (co-located/remote), WEB owner (Nginx/Caddy/MTProxyL HAProxy) и наличие локальных изменений конфигурации.
3. Делает preflight/preview без изменений: целевая версия, компоненты, schema/env migrations, ожидаемые рестарты, доступные диски, health endpoints, свободное место для backup, риск несовместимости API/Node.
4. Создаёт и проверяет backup перед update. Backup должен включать поддерживаемые конфиги и секреты с корректными правами, а также согласованный PostgreSQL backup (не только копию env/compose). Отдельно фиксирует Docker image IDs/digests для rollback.
5. Формирует manifest с checksum, timestamp, текущей/целевой версией, путями, DB backup, config/env snapshot, service/image inventory и migration plan.
6. Применяет только совместимые и явно утверждённые миграции env/config; каждая миграция имеет versioned precondition, transform и postcondition. Миграции атомарны и повторяемы.
7. Выполняет update через поддерживаемый upstream/eGamesAPI интерфейс, не полагаясь на внутреннюю команду без верификации версии и контракта.
8. Проверяет результат: Panel health/API, DB schema readiness, subscription page, local/remote Node connectivity, Xray, Nginx/Caddy/HAProxy и API token validity. Не перезаписывает Config Profiles/Hosts и не меняет SNI/PROXY settings не относящиеся к обновлению.
9. При ошибке останавливает workflow, сохраняет diagnostics и предлагает/выполняет только безопасный rollback согласно типу миграции. DB downgrade не считать безопасным автоматическим rollback: предпочтительнее восстановление согласованного snapshot в отдельный/изолированный target или явно подтверждённая restore transaction.

### Критические отличия нашего проекта

- Remnawave устанавливается через eGamesAPI, а не через собственный standalone management script из второго репозитория.
- В Server Deployment существуют общая scoped API credential и provisioning eGamesAPI Admin JWT hand-off; update не должен переиздавать/отзывать общий token.
- MTProxyL и embedded HAProxy могут быть активным ingress владельцем. Обновление Panel/Node не должно запускать installer, менять публичный :443, пересоздавать HAProxy конфиг или перезаписывать его managed SNI block.
- Локальная Node может использовать отдельный inbound `127.0.0.1:1443` с PROXY receiver. После обновления нужно проверить реальный Node/Xray state, но не включать PROXY автоматически.
- Nginx контейнер Remnawave, внешний/встроенный HAProxy и Selfmask/WEB имеют разные ownership boundaries. Update должен обнаружить и сохранить выбранную топологию.
- Нельзя выполнять `docker compose down -v`, `docker system prune`, переустановку Panel или удаление volumes как часть обычного update.

### Предлагаемый интерфейс и архитектура

Menu: `Remnawave → Update`:
- `Inspect current installation` (read-only)
- `Preview update` (read-only)
- `Backup and verify`
- `Apply update` (typed confirmation + operation lock)
- `Verify deployment`
- `Restore from backup` (отдельная опасная процедура, требует preview/confirmation)

Implementation boundaries:
- `lib/remnawave/update_inspector.py`: read-only inventory/state.
- `lib/remnawave/update_plan.py`: version compatibility + migration plan, pure.
- `lib/remnawave/backup.py`: consistent DB/config/secret/image manifest.
- `lib/remnawave/update_transaction.py`: lock, journal, apply, post-check, failure state.
- thin Bash menu/orchestration wrapper only.
- provider adapter for eGamesAPI/upstream updater, explicit supported contract/version; no ad-hoc docker pull/up scattered in menu code.

Operation states: `INSPECTED → PLANNED → BACKED_UP → BACKUP_VERIFIED → APPLYING → VERIFYING → SUCCEEDED`; failure states `BLOCKED`, `FAILED_SAFE`, `ROLLBACK_REQUIRED`, `RESTORING`, `RESTORED`, `DEGRADED`.

### Tests / acceptance criteria

- Existing/absent Panel, missing Compose, wrong project path, changed configs, uncommitted config and unknown image tags.
- Backup failure or checksum/restore test failure blocks update.
- Disk-space, DB dump, permissions and secrets redaction.
- Version-specific env migration: old→new, already migrated, duplicate old/new key, malformed env, atomic-write failure.
- Update command failure, partial image pulls, one container unhealthy, DB migration failure, subscription page failure, Node disconnected, Xray listener lost.
- Preserve compose topology, custom nginx.conf/Caddyfile, HAProxy custom config and managed SNI block byte-for-byte unless a separately reviewed migration explicitly owns them.
- No changes to firewall, public listeners, Remnawave Config Profiles/Hosts or shared API token by default.
- End-to-end disposable VPS test for backup→update→health checks and tested restore.
- A Panel update is not production-ready until both app and DB recovery strategy are demonstrated.

### Priority update

This capability becomes **P1 after the current P0 CI/uninstall blockers**, but before broad inspector consolidation: a supported, repeatable Panel update path is an operational lifecycle requirement. It must be designed as a separate workflow and share the transaction/backup primitives with HAProxy lifecycle only where ownership/contracts are genuinely common.


---

# Follow-up — Remnawave update provider and management-menu design (2026-12-13)

## Fresh branch state

- Branch: `feature/mtproxyl-haproxy-nginx-inspector`
- Current HEAD checked during this follow-up: `afff185c4801103fe40fd2b11759998155142ecc`.
- The previously recorded release-resolver `NameError` finding was addressed by commit `afff185c` ("Use default fetcher for MTProxyL resolver fallback").
- Workflow run [49102246352](https://github.com/brusvv/server-deployment/actions/runs/49102246352) completed successfully.
- PR #18 remains open, Draft, and mergeable at the time checked.
- The earlier re-audit snapshot at `e2cc3005` is historical evidence; do not treat its CI failure as the current branch result. Re-run both CI jobs after every subsequent change.

## Source implementation study: Remnawave update

Source repository: [server-manager-1, fix/beta-1-install-update-safety](https://github.com/brusvv/server-manager-1/tree/fix/beta-1-install-update-safety).

Two operations in that repository must not be conflated:
1. Updating the server-manager Git checkout itself: canonical origin/branch checks, clean worktree check, fetch, fast-forward-only merge, no destructive reset.
2. Updating the installed Remnawave Panel: `panel_update_installed()` calls the installed management script's `backup`, applies the version-specific Remnawave v2 .env migration, then invokes its `update` command.

The actual standalone Panel management script implements:
- PostgreSQL `pg_dump` with a non-empty-file and PostgreSQL completion-marker check.
- A separate archive of `.env`, Compose file, and Nginx/Caddy config, followed by archive readability validation.
- SHA-256 files for successful DB/config artifacts and restrictive backup directory permissions.
- A version-specific .env migration for legacy Remnawave versions (notably the `JWT_AUTH_SECRET` to `APP_SECRET` transition and removal of obsolete keys).
- Compose image pull, down, and up, followed by image pruning.

### Source gaps that Server Deployment must improve, not copy

The source is useful as a reference for operation order and migration tests, but it is not a sufficient safety contract:
- The wrapper treats backup failure as a warning and continues to migration/update.
- The standalone update path gates only on the DB backup flag; it does not require the config archive to have succeeded and been verified.
- Compose pull/down/up are backgrounded for spinner display; the sequence does not robustly propagate each child exit status.
- The function prints "updated" after the commands without a strict post-update health gate for every required service.
- It does not create a complete transaction manifest containing old/new image digests, database/config checksums, migration IDs, and verification results.
- The v2 .env transformation is specific to a known legacy schema. It must not be applied to arbitrary Panel versions or copied into Server Deployment without explicit version detection and pre/postconditions.
- The cleanup command `docker image prune -f` is less destructive than volume pruning, but still must be outside the critical update transaction and must never be required for update success.

### Required Server Deployment update transaction

The Remnawave update feature must be implemented as an independent provider-backed workflow, not as a raw menu call to a shell command:
1. **Inspect:** discover install owner/path, Compose project and services, Panel/Node/subscription-page versions, image IDs/digests, DB health, ingress topology, current config hashes, disk space, API/eGamesAPI updater capabilities, and whether local files diverge from managed baselines.
2. **Resolve target:** show current and target versions, source/provider, release channel, compatibility constraints, and exact image changes. Never silently switch release channels.
3. **Plan migrations:** identify the exact migration set from current schema/version to target. Each migration declares supported from/to versions, preconditions, backup requirements, transformation, postconditions, and idempotency behavior. Unknown migration paths block the update.
4. **Backup:** create a consistent database backup plus all required configuration/secrets and a manifest. Record checksums, ownership/modes, Compose files, service inventory, image IDs/digests, timestamps, current/target versions, migration plan, and topology. Verify every required artifact by reading it back and checking hashes; verify DB dump completeness and preferably perform a disposable restore test.
5. **Apply:** use the supported eGamesAPI/upstream update contract through a versioned provider adapter. Pull images and update only the owned Compose project/services. Do not use `docker compose down -v`, `docker system prune`, reinstall, or remove volumes in a normal update.
6. **Verify:** wait for container health with bounded timeouts; verify DB/schema readiness, Panel API, subscription page, local/remote Node connectivity, Xray, and the active ingress/web stack. Compare protected configuration hashes and confirm public ports, SNI, PROXY Protocol, Selfmask, WEB/ACME, and MTProxyL/HAProxy topology remain unchanged unless the operator explicitly approved a separate change.
7. **Commit or recover:** write a durable transaction result. On failure, stop forward progress and offer a verified recovery path. Restore the consistent DB/config snapshot where necessary; do not assume a DB downgrade or old image alone is a safe rollback.

State machine:
`INSPECTED → PLANNED → BACKED_UP → BACKUP_VERIFIED → APPLYING → VERIFYING → SUCCEEDED`.
Failure states: `BLOCKED`, `FAILED_SAFE`, `ROLLBACK_REQUIRED`, `RESTORING`, `RESTORED`, `DEGRADED`.

The update must not, by default, alter Config Profiles, Hosts, SNI, Xray inbound settings, PROXY Protocol flags, firewall rules, shared API tokens, certificates, or public :443 ownership. A shared API token must not be re-minted or revoked as a side effect of a Panel update.

Suggested responsibility split:
- `lib/remnawave/update_inspector.py`: read-only inventory and compatibility evidence.
- `lib/remnawave/update_plan.py`: deterministic target/migration plan and preview.
- `lib/remnawave/backup.py`: DB/config backup, manifest, checksum and restore verification.
- `lib/remnawave/update_transaction.py`: lock, journal, apply, health gate and recovery.
- `lib/remnawave/providers/egamesapi.py`: explicit supported eGamesAPI updater contract and version adapter.
- Thin Bash menu/orchestration only; no migration logic duplicated in menu code.

## Management-menu audit

Current entrypoint structure:
- `installer/menu.sh` provides language selection, install/manage entrypoint, profile selection, and profile confirmation.
- `installer/manage.sh` owns the interactive management menus and dispatches operations.
- `installer/lang/{ru,en}.sh` owns labels.
- `tests/orchestration/management_menu.py` exercises visible menu paths in both languages.

The current menu already has useful foundations: separate install/manage entrypoints, localized labels, read-only status categories, preview/apply distinctions for several protection operations, explicit restore confirmation, and a dedicated external-menu boundary. However, the management root currently mixes backups, diagnostics, routing, network services, migration, API-token setup, external panels, and uninstall. Remnawave lifecycle/update is not a first-class management area. The nesting and number of options have grown organically; adding update, ingress cutover, and lifecycle recovery as more unrelated top-level options would make discoverability worse.

### Proposed information architecture

Keep the existing first screen with **Установка** and **Управление сервером**. Reorganize the management area around user goals and owned domains, not implementation modules:

1. **Обзор и состояние** — compact health summary; verified/unknown/degraded states; last operation and recovery-required notices; read-only first.
2. **Remnawave** — Panel/Node/subscription-page status; version and update; backup/restore; API integration; supported Panel maintenance operations.
3. **Входящий трафик и сетевые компоненты** — MTProxyL/Telemt, HAProxy, WEB/Selfmask, SNI ingress, port ownership, PROXY Protocol contract, certificates/ACME. Keep temporary bootstrap ingress distinct from public :443 cutover.
4. **Маршрутизация и защита** — Client Whitelist, Xray Server Guard, nftables Guard, routing sources, response rules and subscription templates.
5. **Резервное копирование и восстановление** — project backups, Remnawave DB/config backups, component-scoped recovery, backup verification.
6. **Обновления** — Server Deployment self-update (if supported), Remnawave update, MTProxyL release update, routing/DLC source update. Each provider remains isolated and exposes its own compatibility and transaction details.
7. **Диагностика и журналы** — system audit, component diagnostics, route inspector, logs, health checks; strictly read-only unless an explicit repair action is selected.
8. **Перенос и миграция** — user migration and supported data transfer workflows.
9. **Внешние инструменты и интеграции** — open eGamesAPI/Remnawave and MTProxyL native menus; label them as external tools and state when control leaves Server Deployment.
10. **Удаление компонентов** — component-scoped uninstall, with detected ownership/resources previewed before confirmation.

Avoid duplicating the same operation in multiple menus. A context-specific shortcut may link to the canonical action, but must dispatch to the same workflow and display the same state.

### Contextual menu behavior

Menus should be state-driven, with stable internal action IDs and localized presentation labels. Do not use translated display text as the operation identifier.

For each component, show:
- observed state: `ACTIVE`, `INACTIVE`, `UNKNOWN`, `DEGRADED`, `CONFLICT`, `RECOVERY_REQUIRED`, `UNTRACKED_ACTIVE`;
- evidence summary and last inspection time;
- installed and target versions where relevant;
- available actions, filtered by verified prerequisites.

State/action policy:
- `UNKNOWN`: inspection, logs, and diagnostics only; no automatic apply/disable/uninstall.
- `CONFLICT` or `UNTRACKED_ACTIVE`: show evidence and manual recovery guidance; block destructive automation.
- `DEGRADED`: offer inspect, repair preview, and recovery; no blind enable/disable toggle.
- `ACTIVE`: status, preview change, update, and explicit disable; do not show Enable.
- `INACTIVE`: status, preflight, preview, and enable; do not show Disable.
- `RECOVERY_REQUIRED`: show transaction/journal/backup and a dedicated recovery workflow; block unrelated writes to the affected resource.

### Interaction contract

Every mutating workflow follows a predictable pattern:
1. Inspect current state (read-only).
2. Show prerequisites and blockers.
3. Build a preview: exact resources, files, ports, services, versions, migrations, and expected downtime.
4. Show backup/recovery availability.
5. Ask for explicit confirmation scoped to this operation.
6. Apply through the lifecycle transaction.
7. Verify runtime behavior and show the final observed state.
8. If verification fails, report whether rollback succeeded and whether the system is degraded.

Do not ask users to toggle low-level environment variables or remember shell commands. Translate intent into validated operations. Keep advanced overrides under a separate **Дополнительные параметры** section and require validation; never silently accept arbitrary values.

Menu quality requirements:
- Keep the main management menu to roughly 8–10 goal-oriented entries; deeper menus should usually have no more than 5–7 choices.
- Use one consistent navigation contract: `0 — Назад`, a distinct exit action at the root, and no ambiguous reuse of numbers within one screen.
- Show a short description for high-impact actions and explicit read-only labels.
- Use the same state vocabulary and color semantics everywhere; color must never be the only state indicator.
- Show progress by named transaction stages, not an unbounded spinner that hides exit status.
- Preserve RU/EN parity and test both languages, invalid input, EOF/non-TTY, cancellation, and nested back navigation.
- Keep menu rendering separate from workflow logic; menu functions collect intent and invoke stable action IDs.
- The menu must never imply success merely because a subprocess was launched; only the workflow's verified result is success.

### Menu implementation/test backlog

1. Add a machine-readable action registry (stable action ID, label key, category, read-only/mutating classification, required state, prerequisites, confirmation class, handler).
2. Add a single status snapshot provider so menus do not each implement ad-hoc detection or infer state from config markers alone.
3. Add first-class Remnawave menu and update submenu with inspect/plan/backup verification/apply/health/recovery.
4. Add component-scoped network ingress menu with explicit distinction between bootstrap SNI and public HTTPS cutover.
5. Split uninstall into ownership-scoped component workflows before exposing more uninstall options.
6. Add menu snapshot tests for RU/EN, per-state action visibility, confirmation and cancellation, and external-menu return/failure.
7. Add PTY integration tests proving EOF and non-TTY never start a mutating action and that every nested menu returns to its parent correctly.

Acceptance tests for Remnawave update must include: no backup artifact / invalid checksum / incomplete DB dump; insufficient disk space; malformed or unknown .env schema; migration precondition/postcondition failure; pull failure; partial container recreation; API/DB/Node health timeout; unexpected image digest; concurrent update lock; process crash/restart recovery; and proof that protected ingress/SNI/PROXY/API-token configuration did not change.


---

## Follow-up verification — 2026-12-13

### SNI bootstrap lifecycle status: systemd identity gate tightened

The SNI bootstrap manager previously treated an active unit plus any HAProxy-named process listening on the bootstrap port as sufficient runtime evidence. It now also queries the selected unit's `ActiveState`, `MainPID`, and `ExecStart`, and requires a valid MainPID plus an ExecStart referencing the exact configured HAProxy config before returning `ACTIVE`.

Regression coverage now includes a foreign HAProxy unit/config on the same bootstrap port. That state must remain `DEGRADED`, even when the listener process name is `haproxy`.

**Residual limitation:** the bootstrap manager now also verifies every listener PID exposed by `ss` against the selected unit's `ControlGroup` via `/proc/<pid>/cgroup`. Missing PID/cgroup evidence or a foreign cgroup keeps the state `DEGRADED`. This proves the observed bootstrap listener process belongs to the selected unit, but it still does not establish end-to-end ingress ownership, backend protocol acceptance, or real client traffic acceptance. Do not use this status alone to authorize public :443 cutover or provider adoption.


### Listener PID ownership — systemd cgroup verification

The MTProxyL runtime inspector and temporary SNI bootstrap manager now request the selected HAProxy unit's `ControlGroup` and capture listener PIDs from `ss`. Every PID reported for an HAProxy-owned listener must have a readable `/proc/<pid>/cgroup` membership equal to, or nested beneath, that unit cgroup. A missing PID, missing/unscoped ControlGroup, unreadable proc entry, or foreign cgroup is a BLOCK; a process name of `haproxy` is not sufficient ownership evidence.

Mocked regression coverage in both inspectors includes a matching cgroup, a foreign HAProxy cgroup, and an `ss` record without a PID. This remains read-only and does not prove application-level traffic acceptance, PROXY negotiation, or ownership of unrelated public listeners. On systems where procfs visibility is restricted, the result intentionally fails closed rather than inferring ownership.


## Provider-neutral discovery — 2026-12-13

Added `checks/ingress-provider-discover.py` and the read-only CLI command:

```bash
./manage.sh ingress providers inspect --json
```

The first discovery contract reports:

- `selected_provider`: explicit `INGRESS_PROVIDER` from `config/services.env`, or `UNKNOWN`; discovery never infers operator intent.
- `provider_candidates`: systemd HAProxy units with unit state, MainPID, ExecStart, ControlGroup and evidence-backed candidate classification (`MTPROXYL_MANAGED_CANDIDATE`, `EXTERNAL_HAPROXY_CANDIDATE`, or `UNKNOWN`).
- `listeners`: TCP listeners, process names, PIDs, procfs cgroup memberships, matching systemd units and ownership evidence.
- `conflicts`: public/non-loopback port collisions and listeners with unverified ownership.
- `safety`: explicit read-only/no-adoption/no-selection-inference assertions.

A custom-named service is discoverable when an observed HAProxy listener PID maps through procfs to its service cgroup; it is not required to be named `haproxy.service`. The external classification is only a candidate label, not proof that Server Deployment owns or may modify that service. The command does not install packages, adopt configuration, alter listeners, or set a provider. The existing `services.env` remains unchanged and provider selection remains UNKNOWN until a later explicit configuration workflow is designed.

Regression coverage uses fake `systemctl`/`ss` outputs and temporary procfs data, including a custom-named external unit. The command is registered in the non-interactive CLI and fast CI. No TUI selection, provider lifecycle, config rendering, cutover, or automatic adoption is implemented in this stage.


The discovery output also extracts the configured HAProxy binary and `-f` config paths from each systemd `ExecStart`. Port conflicts are evaluated across all addresses on a port (including wildcard/public binds overlapping loopback binds); conflict states are explicit and produce exit code 1. This is a discovery failure signal, not a cutover or repair action.


### Explicit provider selection evaluation

When `INGRESS_PROVIDER` is present, discovery compares that explicit value with candidate records and emits `selection_evaluation`: `CANDIDATE_PRESENT_NOT_ADOPTED`, `INACTIVE_CANDIDATE`, `NO_MATCHING_CANDIDATE`, or `AMBIGUOUS_CANDIDATES`. With no valid explicit setting it emits `UNCONFIGURED`. This is a consistency hint only: it never adopts a service, grants config ownership, or authorizes lifecycle actions. Regression tests cover each evaluation class.


## Runtime evidence freshness and configuration binding — 2026-12-13

The operator-supplied MTProxyL runtime report is now schema v2. In addition to its UTC `generated_at` timestamp, it carries `config_binding.path` and `config_binding.sha256` for the exact HAProxy config inspected. The inspector hashes the file before its checks and confirms the bytes remain unchanged before emitting a usable binding.

When `--runtime-report` is supplied, provider discovery remains read-only and does not execute the runtime inspector. It derives the current binding only when exactly one MTProxyL-managed candidate and exactly one regular, non-symlink config path are discoverable from that unit's `ExecStart`. The report is applied only when both the resolved path and SHA-256 match.

- `FRESH + MATCH`: evidence may be applied to `MTPROXYL_MANAGED`.
- `STALE`: report is structurally valid but not applied.
- `CONFIG_MISMATCH`: config path or content differs; not applied.
- `UNVERIFIED`: current config cannot be established unambiguously; not applied.
- Unsupported schema, malformed timestamp, or malformed fingerprint: fail closed.

Schema v1 reports are intentionally rejected by the v2 adapter. Re-run the read-only inspector to create a current v2 report. This evidence still does not establish PROXY Protocol negotiation or end-to-end client traffic acceptance; both capabilities remain `UNKNOWN`.


## HAProxy PROXY wire-level regression — 2026-12-14

Added `tests/haproxy-proxy-protocol-wire.py` to the integration suite. CI
installs the current Ubuntu repository HAProxy package without pinning its
version, then starts an isolated temporary HAProxy instance. The test verifies
actual `send-proxy` (v1) and `send-proxy-v2` output against strict loopback
fixture receivers, including source/destination address and port recovery.
A third backend without PROXY verifies that ordinary application bytes remain
unchanged.

This closes the gap between merely grepping HAProxy configuration and proving
that HAProxy emits valid wire headers. It does not validate Xray/MTProxyL as
the receiving process and does not establish client traffic acceptance.
`proxy_protocol_compatibility` and `traffic_acceptance` remain UNKNOWN until
the actual selected receiver and P8 client test are exercised. See
[PROXY_PROTOCOL_END_TO_END_ACCEPTANCE.md](PROXY_PROTOCOL_END_TO_END_ACCEPTANCE.md),
section 9.
