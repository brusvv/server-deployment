# Целевая архитектура репозитория

**Статус:** проектное решение, не описание уже завершённой архитектуры.  
**Проверенная ветка:** feature/mtproxyl-haproxy-nginx-inspector  
**Историческое архитектурное основание:** source review на HEAD 588ebb040ca1367a1f6907979353ddd242847c39.  
**Последний focused management/action audit:** implementation HEAD 4d9643bab9279ec14aecfe8054c1a86889c4ec26; current docs branch includes that audit and later source-editor candidate review.  
**Production changes:** none.

## 1. Диагноз

Репозиторий уже содержит полезные архитектурные зачатки: отдельные install profiles, Python-пакеты configuration и routing, тестовый манифест, read-only checks и интеграционные адаптеры. Проблема не в отсутствии папок, а в том, что границы пока не являются обязательными контрактами.

Один пользовательский сценарий пересекает несколько слоёв:
- меню само определяет состояние и знает детали запуска;
- shell-модуль одновременно разбирает конфигурацию, принимает решения и изменяет систему;
- Python manager может объединять API, policy, filesystem backup, apply и CLI;
- несколько независимых инспекторов получают один runtime факт разными способами;
- состояние компонента одновременно выводится из env-флагов, systemd, socket, Docker, файлов и API;
- документы и тесты описывают схожие области, но не всегда имеют один актуальный источник истины.

Это создаёт риск ложного статуса «работает», дублирования политики, непредсказуемого порядка побочных эффектов и слишком крупных изменений, которые сложно безопасно проверить.

Цель — не переписать всё на Python и не построить фреймворк. Цель — сделать зависимости, состояние, владение ресурсами и операции явными.

## 2. Обязательные архитектурные принципы

1. Один владелец каждого факта: настройка, политика, runtime-наблюдение и запись состояния имеют определённый источник истины.
2. Observed ≠ Desired ≠ Attested. Наблюдаемое состояние системы, желаемая конфигурация и подтверждение оператора хранятся и показываются раздельно.
3. Inspect → Plan → Confirm → Apply → Verify. Мутация не должна быть побочным эффектом инспекции или планирования.
4. UI не является бизнес-логикой. Меню отображает доступные действия и собирает intent; оно не принимает системные решения.
5. Workflow координирует, adapter исполняет. Политика не размазывается по Bash, API клиентам и provider-specific коду.
6. Resource ownership is explicit. Наличие ресурса на хосте не означает, что проект вправе его перезаписывать или удалять.
7. Fail closed on uncertainty. UNKNOWN, CONFLICT и неполное доказательство блокируют опасные операции.
8. No implicit takeover. Выбор MTProxyL-managed или external HAProxy явный; обнаружение существующего сервиса не даёт разрешения захватить его.
9. Compatibility is capability-based. Неизвестная/неверифицированная установка может быть инспектирована и классифицирована; изменение разрешается только при доказанных возможностях и безопасном ownership, а не только по признаку «установка верифицирована».
10. Small reversible batches. Не смешивать перемещение кода, изменение поведения и изменение формата данных в одном коммите.
11. No production operations during refactor. Проверки на реальной системе — отдельная acceptance фаза с явным разрешением.
12. No fake atomicity. Если workflow не может гарантировать безопасный rollback, он обязан оставаться отключённым или явно обозначать recovery-required.

## 3. Целевые границы слоёв

### Presentation / entrypoints
Ответственность: CLI, интерактивные меню, локализация, сбор intent, форматирование состояния/плана/результата. Не отвечает за определение владельца порта, provider policy, HAProxy/Xray rendering, API PATCH, файловую запись и restart.

Текущие install.sh, manage.sh, installer/menu.sh и installer/manage.sh остаются стабильными фасадами. Их dispatch постепенно переводится на action registry и workflows.

### Profile composition
Profiles — композиции capabilities и workflows, а не копии логики. Профиль задаёт роль узла, обязательные/optional capabilities, порядок workflows, preconditions и postconditions. Стадии объявляют стабильный ID, зависимости, mutability, capability requirements и результат. В перспективе profile definitions становятся декларативными; существующие shell profile scripts пока остаются тонкими composition adapters.

Целевые профили: Remnawave Standard, Extended, Extended+, Cascade Entry и Cascade Exit/Panel.

### Application workflows
Workflow — единица пользовательского действия: install profile, enable SNI ingress, change ingress provider, update MTProxyL, apply routing protection, backup create/restore, uninstall component.

Workflow собирает snapshot, валидирует intent и preconditions, строит план, запрашивает подтверждение, вызывает transaction service/provider adapters, проверяет postconditions и возвращает структурированный результат. Workflow не реализует низкоуровневый HAProxy parser, Remnawave HTTP transport или atomic file write.

### Domain / policy
Чистые модели и решения: component/capability identity, state/evidence, configuration validation, routing policy, topology/port conflicts, provider capability matching, operation plan/result и ownership policy. Domain code не вызывает systemctl, Docker, subprocess, HTTP и не читает глобальные файлы напрямую.

### Inspectors
Только чтение: systemd, socket/process, filesystem, Docker, HAProxy, Xray, Remnawave API, nftables, MTProxyL settings/version. Каждый inspector возвращает нормализованные evidence records с источником, временем, freshness, confidence, безопасными деталями и ошибками. Он не меняет систему и не исправляет найденное состояние.

### Provider / integration adapters
Узкие адаптеры к systemd, Docker/Compose, HAProxy, Xray/Remnawave, MTProxyL/Telemt, eGamesAPI, nftables, routing source providers и filesystem. Adapter знает внешний формат/версию и переводит его в/из внутреннего контракта, но не определяет общую политику жизненного цикла.

### Transaction and persistence
Отдельный слой для resource-scoped locks, durable operation journal, protected backups, private staging, atomic file replacement, API read-back, controlled reload/restart, postcondition checks и rollback/recovery. Нельзя называть замену нескольких независимых файлов атомарной транзакцией без durable journal и доказанного rollback.

## 4. Целевая структура каталогов

Это назначение каталогов, а не требование одномоментно переместить все файлы. Существующие пути сохраняются как compatibility facades до завершения миграции.

    /
    ├── install.sh, manage.sh                 # стабильные entrypoints
    ├── installer/                            # TTY, меню, локализация, dispatch
    ├── profiles/                             # profile composition only
    ├── modules/                              # временные thin shell adapters
    ├── config/
    │   ├── settings.json                     # единственный install/runtime settings source
    │   ├── routing/                           # routing policy data, отдельный домен
    │   └── mtproxyl-compatibility.json       # upstream compatibility registry
    ├── lib/
    │   ├── configuration/                    # schema, loader, writer, CLI
    │   ├── contracts/                        # shared typed contracts
    │   ├── domain/                            # pure policy and models
    │   ├── inspection/                        # read-only inspectors
    │   ├── planning/                          # deterministic plans/diffs
    │   ├── transactions/                      # journal, locks, backup, rollback
    │   ├── providers/                         # ingress, proxy, remnawave, system, firewall
    │   ├── workflows/                         # user-facing operations
    │   ├── routing/                           # routing domain, staged decomposition
    │   └── integrations/                      # narrow external API clients
    ├── checks/                                # read-only inspector entrypoints
    ├── scripts/                               # release/source maintenance and dev tooling
    ├── tests/                                 # unit, contract, integration, fault injection, acceptance
    ├── docs/                                  # project, architecture, workstreams, platform, quality, history
    ├── vendor/                                # immutable upstream snapshots
    └── web/                                   # static assets

Не создавать пустые пакеты «на будущее». Каталог появляется вместе с первым реальным модулем и тестом. modules/ не нужно массово удалять: Bash удобен для host orchestration, но не должен содержать сложную политику.

## 5. Конфигурация и источники истины

| Данные | Авторитетный источник | Не является |
|---|---|---|
| Установочные настройки, пути, порты, provider selection, domains | config/settings.json | runtime status |
| Routing Profiles, lists, source manifests | config/routing/** | общие install settings |
| MTProxyL compatibility metadata | config/mtproxyl-compatibility.json | разрешение перезаписывать ресурсы |
| Секреты и API credentials | root-only state under /var/lib/server-deployment | tracked config |
| Operation journals and ownership ledger | root-only runtime state | user-editable settings |
| Active HAProxy/Xray/MTProxyL config | внешний применённый артефакт | canonical settings source |
| systemd/Docker/socket/API observations | inspectors | desired state |
| Operator acknowledgements | отдельные attestations with scope/time | machine-verified facts |

### JSON settings
На проверенном HEAD уже есть основа lib/configuration/{schema,loader,writer,cli}.py, но нет config/settings.json и legacy consumers ещё не переведены на общий loader. Конфигурационный фундамент нельзя считать завершённым.

Требования: strict schema/version, unknown keys rejected, typed values, no shell evaluation, валидация всех настроек до любой мутации, один writer с atomic replace/fsync/conflict control, явный provider selection без AUTO, feature/profile requirements на границе workflow, отсутствие секретов в settings JSON и отсутствие dual-source env/json precedence.

Поскольку это development repository и чистая переустановка приемлема, целевой cutover — clean-install only. Не создавать migration/import compatibility layer для старых .env. В одной согласованной фазе убрать старые файлы, source paths, parsers и fixtures после перевода всех readers/writers.

### Routing data остаётся отдельно
config/routing/**/*.yaml, domain/CIDR lists и source provenance — routing policy data, а не install settings. MTProxyL registry — самостоятельный контракт совместимости upstream.

## 6. Общая модель состояния

Разделять три измерения:
- DesiredState — что оператор настроил/хочет.
- ObservedState — что подтверждают runtime evidence.
- Attestation — что оператор подтвердил, но инспектор не может проверить автоматически.

Минимальный vocabulary:
- ACTIVE — все обязательные postconditions подтверждены;
- INACTIVE — ресурс отсутствует/остановлен с достаточным доказательством;
- DEGRADED — часть обязательных capabilities не работает;
- UNKNOWN — недостаточно данных или inspector error;
- CONFLICT — противоречивые владельцы/конфиги/listeners;
- UNMANAGED — ресурс существует, но ownership проекта не доказан;
- RECOVERY_REQUIRED — незавершённая операция/неподтверждённый rollback.

Состояние содержит evidence list и reason codes. Один bool не моделирует сложный компонент.

### Ownership ledger

The detailed normative contract is [RESOURCE_OWNERSHIP_CONTRACT.md](../02_architecture/RESOURCE_OWNERSHIP_CONTRACT.md). It defines ledger identity, evidence, explicit adoption, and revalidation immediately before mutation.

Перед управлением ресурсом фиксировать resource type + stable identity, owning component/provider, creation/adoption operation ID, exact managed path/unit/container labels/API object ID, expected config hash/marker, ownership confidence и lifecycle state.

Правила:
- обнаружить != владеть;
- adopt существующий ресурс — отдельный preview/confirm workflow;
- unmanaged/conflicting resource нельзя перезаписывать или удалять;
- uninstall удаляет только подтверждённые owned resources;
- unknown ownership означает preserve + report.

## 7. Ingress: provider и engine — разные оси

Provider axis:
- MTPROXYL_MANAGED: MTProxyL installation owns its HAProxy lifecycle/configuration path; проект интегрируется через узкий adapter и управляет только явно принадлежащими ему блоками/capabilities.
- EXTERNAL_HAPROXY: standalone HAProxy service/config явно выбраны и независимо принадлежат внешнему provider; adapter доказывает unit ExecStart, binary, config path, runtime owner и отсутствие конфликтов.

Engine axis:
- Telemt/MTProxyL engine обслуживает MTProto transport.
- Xray обслуживает VLESS/REALITY/XHTTP и связанные proxy protocols.
- Web/static/selfmask — отдельные backend/application concerns.
- HAProxy — ingress/frontend и routing layer, не proxy engine.

Не делать вывод, что upstream WEB_FRONTEND=haproxy-nginx реализует всю проектную топологию. Adapter проверяет upstream version/capabilities и фактическую конфигурацию. MTProxyL можно инспектировать, даже если он установлен не pinned installer; compatibility и ownership — разные проверки.

Provider switch — отдельный cutover workflow: inspect обоих providers, topology diff, port conflict detection, backend readiness, backups, staging, confirmation, последовательное переключение владельца, end-to-end verification и rollback evidence. Нет автоматического owner switching или silent adoption.

## 8. Единый workflow contract

Каждый mutating workflow:
1. Inspect — immutable snapshot, no mutation.
2. Validate intent — schema, feature requirements, provider capabilities, ownership.
3. Plan — детерминированный список reads/writes/restarts/deletes, downtime, backup и rollback.
4. Preview — точные targets и impact, без записи.
5. Confirm — класс подтверждения зависит от impact; non-TTY требует явного структурированного approval.
6. Revalidate — повторная проверка volatile facts/fingerprints перед apply.
7. Apply — resource locks, durable journal, staging и исполнение.
8. Verify — независимые postconditions, не только exit code команды.
9. Commit or rollback — terminal journal только после verification; иначе rollback или RECOVERY_REQUIRED.
10. Report — machine-readable result и операторское резюме.

Operation result содержит operation_id, workflow_id, component_id, status, stage results/reason codes, resources changed/evidence, backup/journal refs, postcondition verification, rollback status и recovery instructions.

Статусы: SUCCESS, SKIPPED, BLOCKED, FAILED, ROLLED_BACK, RECOVERY_REQUIRED. Рекомендуемые exit codes: 0 success; 2 invalid intent/config; 3 blocked/precondition; 4 failed but rolled back; 5 recovery required; 6 skipped by policy. Существующие exit codes сохраняются на shell facade до миграции callers.

## 9. Action registry и меню

Menu label не является dispatch key. Стабильная action definition включает localization key, read-only/mutating classification, component scope, required capabilities/state, confirmation class, workflow handler и visibility policy.

Меню получает разрешённые действия из registry по snapshot. Скрытая кнопка не является security boundary: workflow повторно проверяет все preconditions.

Группировка пользовательской навигации и рекомендуемые русские названия
(включая «нода» / «ноды») зафиксированы в [Management Navigation and Overview Contract](../02_architecture/MANAGEMENT_NAVIGATION_AND_OVERVIEW.md).
Это рабочее направление для TUI, а не окончательный неизменяемый список
экранов. Не создавать параллельные группы меню: Migration располагается в
Remnawave → Пользователи, Subscription Response Rules — в Remnawave →
Подписки и шаблоны, а диагностика — в соответствующей области системы или
входящего трафика. Для Remnawave Nodes использовать русские формы «нода» и
«ноды».

## 10. Python decomposition — по ответственности, не по размеру

Порядок:
1. Remnawave API: transport, auth/token store, endpoint contracts, typed API models; сохранить lib/remnawave_api.py facade.
2. Domain Route Inspector: pure domain/IP policy, DNS/runtime probes, route decision engine, report/CLI.
3. Whitelist lifecycle: source resolution, renderers, API discovery, plan, transactional apply.
4. Subscription settings/client protection: API adapter, response-rule domain, delivery mapping, preview/apply workflow.
5. Server Guard: policy compiler, source ingestion, Xray transformation, API adapter, host transaction. Последним среди high-risk modules.
6. HAProxy: parser/AST/renderer, provider-specific discovery, runtime inspector, apply workflow. Не объединять парсеры с разными syntax/trust boundaries.
7. WARP/MASQUE: protocol config builder, registration client, Panel adapter, profile workflow, state store.

Compatibility facades сохраняют imports/CLI до перевода всех callers. Domain не импортирует workflow/provider/CLI; циклических зависимостей быть не должно.

## 11. Тестовая архитектура

- Unit: pure schema, models, parsers, policy decisions, renderers, diff и state transitions.
- Contract: provider capability, adapter command/output, settings export parity, action registry, workflow result schema и ownership rules.
- Integration: fake systemd/Docker/nft/HAProxy, HTTP API fixtures, temp filesystem, PTY installer/menu, subprocess timeouts и failure propagation.
- Fault injection: crash между journal write и rename, partial API PATCH/read-back mismatch, reload failure, rollback failure, concurrent workflow, symlink/path race, stale snapshot, process killed на каждой transaction boundary.
- Acceptance: disposable VM per supported provider/profile; clean install; real MTProxyL/Telemt; external HAProxy; Panel API; Xray; ACME; cascade A/B; real client traffic. CI success не заменяет acceptance.

Каждый тест имеет одну canonical entry в tests/test-manifest.json: path, category, command, CI job, subsystem, evidence level и dependencies. Не дублировать suites в checks/ и tests/: compatibility wrappers временные и явно отмеченные.

## 12. Документация — один canonical owner на тему

- Target architecture: этот документ.
- Current implementation/source map: SOURCE_MODULE_INDEX.md.
- Settings inventory: CONFIGURATION_INVENTORY.md.
- Settings contract: CONFIGURATION_TARGET.md и runtime contract.
- Lifecycle/transaction safety: P0_LIFECYCLE_SAFETY_PLAN.md.
- Implementation order: REFACTORING_ROADMAP.md.
- Test inventory: TEST_CATALOG.md + manifest.
- Decisions: docs/06_history/DECISION_LOG.md.

Workstream docs описывают feature-specific поведение и ссылаются на canonical architecture. Historical docs остаются неизменными снимками с явной пометкой historical. Не копировать одно current-state описание в root README и несколько workstream документов.

## 13. Порядок реализации и gates

### Gate 0 — P0 safety
- Завершить uninstall ownership gates.
- Restore оставить отключённым до staged no-follow journaled apply и тестируемого rollback.
- Добавить archive resource limits и защиту от decompression bombs.
- Проверить race safety backup creation и размещение архива вне покрываемых путей.
- Доказать, что destructive operation не продолжается после failed stop, backup, ownership или postcondition check.

### Gate 1 — Architecture contracts
- Typed component/capability/state/evidence/operation contracts.
- Ownership ledger format и action registry contract.
- Error/exit status mapping.
- Contract tests и два pilot integrations без изменения поведения.

### Gate 2 — Configuration cutover (clean install)
- Завершить strict JSON schema и profile/feature-level validation.
- Создать settings.json contract/example.
- Перевести все readers/writers, включая shell wrappers и checks.
- Удалить старые env files и independent parsers одним final cutover; не оставлять dual source.
- Clean-install fixtures для всех профилей.

### Gate 3 — Inspection and planning
- Shared read-only inspectors и normalized snapshots.
- Отделить preview/planner от apply.
- Перевести SNI bootstrap HAProxy и один routing workflow как pilot.

### Gate 4 — Transactions and ownership
- Journal, resource locks, backup/staging, atomic file/API updates, rollback.
- Ownership ledger и safe adopt semantics.
- Перевести uninstall и provider cutover.

### Gate 5 — Workflow/menu convergence
- Action registry и workflow dispatch.
- Menu становится presentation-only.
- Bash modules становятся thin adapters или удаляются при доказанном отсутствии callers.

### Gate 6 — Python decomposition
- Следовать порядку раздела 10.
- Не делать mass rename/move до contracts и characterization tests.

### Gate 7 — Runtime acceptance and cleanup
- Disposable VM acceptance matrix.
- Обновить source index и test catalog по фактическому tree.
- Удалять compatibility facades только после zero callers и тестового доказательства.
- Закрывать defects только при наличии evidence.

## 14. Явные non-goals

- Нет migration support для старых .env installations; clean reinstall — поддерживаемый cutover.
- Нет rewrite всего shell-кода на Python.
- Нет одного generic parser для HAProxy, Xray, MTProxyL и routing formats.
- Нет автоматического provider discovery, меняющего ownership.
- Нет автоматического adopt/delete pre-existing resources.
- Нет обещания whole-filesystem atomic restore.
- Нет production VPS changes во время architecture refactor.
- Нет массового форматирования/перемещения без behavior-neutral characterization tests.


## 15. Source-review gaps against this target

These are concrete gaps observed in the current implementation, not claims that the target is already enforced:

1. **Configuration cutover is incomplete.** lib/configuration exists, but config/settings.json is absent from the tracked tree and legacy env readers remain active. Do not start moving feature managers until the canonical settings document and all-consumer cutover are ready.
2. **Provider selection is currently implicit by default.** lib/configuration/schema.py supplies MTPROXYL_MANAGED when ingress.provider is omitted, and tests/configuration-contract.py codifies that behavior. This conflicts with the target rule that a clean install must persist an explicit provider choice. Resolve the product decision and schema/test together; do not silently change the current default in an unrelated refactor.
3. **Settings ownership assumes the effective user owns the checkout config directory.** loader.py and writer.py compare directory/file ownership with os.geteuid(). A root-run management command against a non-root-owned checkout may be rejected. Define an explicit trusted-owner policy (for example root-owned config for privileged execution, or a separately validated project owner) and test root/non-root execution before wiring the adapter into every command.
4. **Uninstall ownership is not yet implemented.** `modules/09-uninstall-components.sh` now performs read-only discovery and exits before confirmation or mutation. Its former destructive implementation has been removed rather than left dormant. Component removal is intentionally unavailable until a durable ownership ledger, resource-creation records and explicit adoption workflow are implemented. The separate self-removal action is independent.
5. **The source index is stale.** docs/02_architecture/SOURCE_MODULE_INDEX.md does not list the current modules 10–15 and does not fully reflect the current package/test tree. Treat the index as a generated/validated artifact, or add a CI contract that fails when tracked entrypoints are missing from it.
6. **Restore remains fail-closed.** The backup restore entrypoint validates the archive and exits without modifying destination files. The backup.create journal is not a restore journal; restore still needs private staging, no-follow application, a restore-specific journal, rollback/recovery and fault injection.
7. **Generation-source is the first consumer of typed ActionPlan/ActionResult.** It uses plan, explicit TTY approval, flock, CAS, atomic replace, directory fsync and read-back, but has no durable journal or automatic rollback if verification fails after replacement.
8. **The next config editor candidate is not yet safe to migrate.** routing.sources.edit has private staging and explicit SAVE, but lacks a lock spanning read/backup/replace, stale-plan CAS, no-overwrite backup publication, complete fsync/read-back verification and normalized recovery_required handling.

The next architecture batch should resolve items 2–5 and close the mutation-lifecycle gaps in items 7–8 with focused tests and ADRs. Treat the generation-source selector as a bounded first typed-workflow slice, not a generic transaction engine. Do not broaden into a mass rewrite.
