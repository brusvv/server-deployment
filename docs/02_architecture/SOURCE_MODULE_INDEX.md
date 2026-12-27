# Карта исходников и модулей

## Entry points

| Файл | Назначение |
|---|---|
| `install.sh` | Bootstrap и CLI |
| `manage.sh` | Stable management entrypoint: no args opens TUI; explicit args dispatch to read-only CLI |
| `installer/management-cli.sh` | Non-interactive management command adapter; delegates to shared action IDs |
| `installer/management-actions.sh` | Allow-listed action dispatcher shared by management TUI and CLI |
| `config/management-actions.json` | Machine-readable stable action IDs, safety metadata, entrypoint mappings and result contracts for migrated actions |
| `config/management-menu-actions.json` | Full inventory of current management TUI action callsites, safety classes and migration status |
| `installer/manage.sh` | Interactive management TUI facade and current menu/action wiring |
| `installer/menu.sh` | Shared installer/menu presentation primitives and profile selection |
| `installer/main.sh` | Interactive install/manage selector and profile stage orchestration |

## Profiles

| Файл | Роль |
|---|---|
| `profiles/remnawave-standard/profile.sh` | Standard Panel + local Node |
| `profiles/remnawave-extended/profile.sh` | Extended single-host |\n| `profiles/remnawave-extended-plus/profile.sh` | Extended+ with routing/protection stages |
| `profiles/remnawave-cascade/entry.sh` | VPS A / Entry |
| `profiles/remnawave-cascade/exit-panel.sh` | VPS B / Panel + Exit |

## Modules

| Файл | Назначение |
|---|---|
| `modules/00-preflight.sh` | Проверки перед установкой |
| `modules/01-system.sh` | Базовые системные пакеты и каталоги |
| `modules/02-remnawave.sh` | Запуск eGamesAPI и post-install audit/hardening |
| `modules/03-network-adapter.sh` | Guided network adapter |
| `modules/04-mtproxyl.sh` | Локальный MTProxyL installer hand-off |
| `modules/05-haproxy.sh` | HAProxy adapter |
| `modules/06-validation.sh` | Итоговые проверки |
| `modules/07-backup.sh` | Project archive create/list/validate/restore |
| `modules/08-warp-masque.sh` | WARP/MASQUE integration |
| `modules/09-remnawave-user-migration.sh` | Interactive Remnawave user migration entry point |\n| `modules/09-uninstall-components.sh` | Fail-closed component removal entry point; ownership proof remains incomplete |\n| `modules/10-uninstall-self.sh` | Remove the Server Deployment checkout/state |\n| `modules/11-remnawave-api.sh` | Shared Remnawave API credential and connection workflow |\n| `modules/12-routing-protection.sh` | Routing protection orchestration |\n| `modules/13-haproxy-bootstrap.sh` | Managed HAProxy SNI bootstrap apply |\n| `modules/14-haproxy-bootstrap-disable.sh` | Managed HAProxy SNI bootstrap disable |\n| `modules/15-proxy-stack.sh` | Proxy stack orchestration |

## Libraries

| Файл | Назначение |
|---|---|
| `lib/common.sh` | Logging, confirmation, backup helper |
| `lib/system_overview.py` | Read-only overview provider; bounded Docker/Compose, Remnawave container health, HAProxy bootstrap, Routing & Protection readiness and ownership-ledger validation adapters; conservative UNKNOWN aggregation |
| `lib/config.sh` | Legacy env loading and validation; target is the canonical JSON adapter |\n| `lib/configuration/` | Strict settings schema, secure loader, atomic writer and safe Bash export CLI |
| `lib/ownership/` | Strict ownership ledger schema, root-owned atomic store and explicit initializer; resource inspection, operation journal and adoption remain pending |\n| `lib/configuration.sh` | Non-evaluating Bash adapter for canonical JSON settings |
| `lib/backup_archive.py` | Проверка безопасности tar archive перед privileged restore |
| `lib/haproxy_config.py` | Обработка HAProxy конфигурации |
| `lib/warp_masque.py` | WARP/MASQUE logic |\n| `lib/haproxy_bootstrap_config.py`, `lib/haproxy_bootstrap_manager.py` | HAProxy SNI bootstrap config and lifecycle manager |\n| `lib/routing/protection_manager.py`, `lib/routing/source_auto_update.py`, `lib/routing/source_provider.py` | Routing protection orchestration and source lifecycle |
| `lib/remnawave-users.sh` | Source PostgreSQL account export, target Panel API preflight, add-only Apply, reconciliation and private JSONL journal |
| `lib/routing/common/models.py` | Типизированная модель domain suffix/exact и IPv4/IPv6 CIDR, нормализация и парсер списков |
| `lib/routing/profiles/__init__.py` | Безопасная загрузка YAML Routing Profiles, проверка схемы/ролей и ссылок на списки |
| `lib/routing/whitelist/dlc.py` | Проверка закреплённого DLC checkout, recursive include expansion, suffix/exact normalization и атомарная генерация runtime whitelist |
| `lib/routing/whitelist/dlc_cli.py` | CLI for `dlc.py`; `--apply` delegates to the lock-aware builder in `protection_manager` |
| `lib/routing/whitelist/renderers.py` | Чистые renderers для Xray, sing-box, Mihomo, Stash и Clash с idempotent ownership |
| `lib/routing/whitelist/api.py` | Discovery по templateType, optional exact-name selectors, read-only preview, protected backup, PATCH/read-back и reverse rollback через отдельный least-privilege token |
| `lib/durable_fs.py` | Stdlib-only durable file publication (stage, fsync, rename/link, directory fsync); see `DEPENDENCY_AND_PERSISTENCE_RULES.md` |
| `lib/routing/subscription_settings.py` | eGamesAPI-aligned Response Rules presets, HWID limit, JSON-at-base, extra-path access, private backup/restore and a read-only map from active response types to the five Subscription Template formats using its own least-privilege token |
| `lib/routing/client_protection.py` | Combines active Response Rules with five Panel Subscription Templates, resolves a conservative target-format set, previews existing Client Whitelist renderers and applies only after a final delivery-fingerprint check; separate from server Config Profile Guard |
| `lib/routing/server_guard.py` | Server Xray RU Guard: точные source-managed allow/block rules, DNS/RU-zone preflight, Config Profile preview/PATCH/read-back/rollback |
| `lib/routing/nft_guard.py` | Transactional IPv4 nftables Guard: owned inet rw-guard table, checked batch replacement, backup, persistence hook, mode enforcement and rollback |

## Management menu

`installer/manage.sh` currently renders eight operational groups plus **Overview** (currently appended as option 9 pending navigation reordering) in operator order: **Backups** (create/list; restore is currently disabled), **Diagnostics & Audit** (server/cascade audit and configuration preflight), **Routing & Protection**, **Network Services** (WARP/MASQUE, Shadowsocks Bridge, MTProxyL and HAProxy), **Data Transfer & Migration**, **shared Remnawave API credentials**, **External management panels**, and **Uninstall** last. Root `manage.sh` preserves this TUI with no arguments; explicit arguments route to the read-only `installer/management-cli.sh` commands (`status --json`, `routing status --json`, `ingress haproxy-bootstrap status [--json]`, `ingress mtproxyl inspect`). These three operations use the same stable IDs and allow-listed dispatcher in both TUI and CLI. Route Inspector API credentials are nested under Routing & Protection. The Client Subscriptions menu exposes an eGamesAPI-aligned Response Rules manager (Clients & Browsers, Strict, Allow All), HWID limit, JSON-at-base, extra-path access, private backup/list/restore, read-only delivery map, Xray template inspector, all-five Client Whitelist preview, Response Rules-aware selected-format protection preview and a separately confirmed selected-format apply. The latter uses a dedicated `subscription-settings` token to derive formats and the Client Whitelist token to render/update only those templates. If extra paths are accessible, scope widens conservatively to all five formats. Unresolved Response Rule template overrides, template-resolution modifiers and unknown response types also widen the preview to all five, but block automatic apply until manually mapped. Server Xray RU Guard remains a separate Config Profile protection layer. Host-level Xray JSON selection, per-user External Squad overrides and real-client compatibility still require live acceptance.

## Routing configuration

| Путь | Назначение |
|---|---|
| `config/routing/profiles/*.yaml` | Шаблоны foreign-single, ru-entry, foreign-exit и custom; это routing policy, а не install profile |
| `config/routing/lists/` | Исходные client/RU lists и точный curated router list; runtime DLC output создаётся отдельно |
| `config/routing/sources/*.yaml` | SHA-256 provenance и literal inventory оригинального VPN handoff |
| `config/routing/template-selectors.json.example` | Необязательные точные имена шаблонов, если Panel содержит несколько шаблонов одного типа |

## Checks

| Файл | Назначение |
|---|---|
| `checks/cascade-audit.sh` | Read-only inventory A/B |
| `checks/remnawave-container-audit.sh` | Проверка контейнеров и health |
| `checks/remnawave-nginx-hardening.sh` | Nginx version hardening |
| `checks/domains.sh`, `checks/ports.sh`, `checks/services.sh` | Domain, port and service preflight helpers |
| `checks/egamesapi-local-exit-compat.py` | Same-box Exit compatibility patch |
| `checks/egamesapi-bridge-adapters.sh` | Bridge config/port/direct-mode adapter |
| `checks/egamesapi-bridge-integration.py` | eGamesAPI bridge integration helper |

## Test entry points

| Файл | Проверяемая область |
|---|---|
| `tests/shellcheck.sh` | Local aggregator for all CI suites |
| `tests/ci-fast.sh`, `tests/ci-integration.sh` | Separate static/fast and integration/local CI suites |
| `tests/test-manifest.json`, `tests/validate-test-manifest.py` | Machine-readable test inventory and CI membership validator |
| `tests/ownership-schema.py` | Pure ownership ledger schema contract tests |
| `tests/installer-profiles.sh` | Stage declarations четырёх профилей |
| `tests/backup-dry-run.sh` | Dry-run backup |
| `tests/backup-restore-safety.sh` | Backup create safety and fail-closed restore gate (restore is unavailable) |
| `tests/backup-archive-validation.py` | Archive traversal/link/type safety |
| `tests/remnawave-container-audit.sh` | Container audit |
| `tests/remnawave-nginx-hardening.sh` | Nginx hardening |
| `tests/egamesapi-local-exit-compat.sh` | Compatibility patcher |
| `tests/egamesapi-bridge-adapters.sh` | Bridge adapters |
| `tests/installer-orchestration.py` | Compatibility entrypoint for the menu/dispatcher PTY matrix |
| `tests/installer-contracts.py` | Remaining static source contracts for installer hand-off and safety behavior |
| `tests/installer-system-guard.py` | PTY regression: declining mandatory system preparation must not invoke apt-get/install |
| `tests/warp-masque.py` | WARP/MASQUE behavior |
| `tests/routing-core.py` | Domain/CIDR parser, Routing Profile schema, role compatibility and list-path safety |
| `tests/routing-source-data.py` | Exact source hashes/counts, curated list parity and DLC expansion regressions |
| `tests/whitelist-renderers.py` | Fixtures for five subscription renderers, ownership, preservation and idempotence |
| `tests/whitelist-api.py` | Mocked API discovery, selectors, preview, apply, backup, concurrency, timeout fault-injection and rollback |
| `tests/subscription-settings.py` | Response Rules preset parity, delivery mapping, HWID/JSON/path mutations, private backups, restore, concurrency and rollback |
| `tests/client-protection.py` | Active Response Rules format selection, conservative widening, preview-to-apply fingerprint checks and template subset boundaries |
| `tests/server-guard.py` | Source-backed Server Xray RU Guard, DNS/RU-zone preflight, Config Profile API and rollback fixtures |
| `tests/nft-guard.py` | Fake-nft transaction, owned-table protection, syntax-check, persistence, backup and rollback fixtures |
| `tests/orchestration/profiles.py` | Standard/Extended/Cascade profile PTY flows and stage failures |
| `tests/orchestration/language_selector.py` | Language selection persistence and permissions |
| `tests/orchestration/management_menu.py` | English/Russian management menu smoke tests |
| `tests/management-cli.sh` | Disposable-fixture tests for root CLI dispatch, read-only command routing, help, invalid commands and non-TTY refusal |
| `tests/management-actions-contract.py` | Action registry, safety metadata, dispatcher parity and RU/EN message-key contract |
| `tests/management-menu-catalog.py` | Ensures all management TUI action callsites have catalog and safety metadata |
| `tests/orchestration/bridge_wizard.py` | Bridge wizard configuration and dry-run |
| `tests/port-discovery.sh`, `tests/ports-validation.sh`, `tests/domain-validation.sh` | Port discovery and domain/port validation |
| `tests/egamesapi-bridge-integration.sh` | eGamesAPI bridge integration |
| `tests/common-logging.sh`, `tests/stage-logging.sh` | Shared and stage logging |
| `tests/mtproxyl-installer-guard.sh` | MTProxyL installer safety guard |
| `tests/bootstrap-refresh.sh` | Bootstrap refresh and branch safety |
| `tests/cascade-config.sh` | Cascade configuration validation |
| `checks/backup-archive-tests.py` | Compatibility shim to canonical `tests/backup-archive-validation.py` suite |
| `tests/architecture-rules.py` | Dependency-direction, network-adapter and publisher durability rules for `lib/` |
| `tests/durable-publication.py` | fsync/publish ordering for recovery state and backups |

> Migration module `modules/09-remnawave-user-migration.sh` and `lib/remnawave-users.sh` exist in another feature branch, but are not present in this baseline.

## Index maintenance

This index is a manually maintained overview, not yet generated from the repository tree. The audit found that the previous version omitted current modules 10–15, the Extended+ profile and the configuration package. Those omissions are corrected above. The next quality improvement is a manifest/CI check that verifies every production entrypoint and high-risk library has an index entry, rather than relying on manual completeness.
