# Реестр дефектов

Единый backlog дефектов, обнаруженных при проверке установщика и его пользовательских сценариев.

## Правила ведения

1. Во время тестирования сначала фиксируем дефекты здесь, не прерывая сценарий точечными косметическими правками.
2. Каждому дефекту присваиваем ID, компонент, приоритет, шаги воспроизведения, фактический и ожидаемый результат, доказательство и статус.
3. Исправления группируем в отдельный batch после завершения текущего прохода проверки. Это не распространяется на критические дефекты безопасности или риск потери данных — их исправляем до продолжения затронутого сценария.
4. После batch исправлений повторяем исходный сценарий и связанные регрессионные тесты.
5. Дефект считается закрытым только после проверки на актуальном commit. Само изменение кода не является доказательством исправления.

## Открытые дефекты

### UI-003 — Повторный ввод языка и доменов при запуске eGamesAPI

| Поле | Значение |
|---|---|
| Компонент | `modules/02-remnawave.sh`, временная копия eGamesAPI 3.8.4 |
| Приоритет | P2 — UX |
| Статус | FIX IMPLEMENTED — REGRESSION PENDING |
| Обнаружен | 2026-12-04 |
| Рабочая ветка исправления | `fix/egamesapi-prefill` |

**Шаги воспроизведения**

1. Выбрать язык интерфейса Server Deployment.
2. Запустить профиль с установкой Remnawave/eGamesAPI.
3. Выбрать в eGamesAPI установку Panel + Node на одном сервере.

**Фактический результат**

- eGamesAPI повторно спрашивает язык, хотя Server Deployment уже знает выбранный язык.
- eGamesAPI повторно спрашивает домен панели, домен подписки и selfsteal-домен ноды, даже если соответствующие значения уже заданы в конфигурации Server Deployment.

**Ожидаемый результат**

- Язык передаётся автоматически и повторный языковой prompt не появляется.
- Домены, уже заданные в конфигурации, используются без повторного ввода.
- Если значение отсутствует, Server Deployment запрашивает его один раз в своём интерактивном потоке, затем передаёт eGamesAPI.
- Проверку доменов и дальнейшую логику установки по-прежнему выполняет eGamesAPI.

**Реализация в рабочей ветке**

1. Использовать `SD_LANGUAGE` для выбора языка eGamesAPI; upstream хранит выбор в `selected_language`, но не предоставляет документированный CLI-параметр для передачи языка.
2. Передавать `PANEL_DOMAIN`, `SUB_DOMAIN` и `SELFSTEAL_DOMAIN` через окружение.
3. Перед запуском применять к временному pinned checkout узкий патч: eGamesAPI пропускает интерактивный prompt только для переменных, уже имеющих непустое значение. Не менять исходный репозиторий eGamesAPI и не трогать его постоянную установку.
4. Патчировать только при точном совпадении проверяемых upstream-якорей; при изменении исходника завершать stage с ошибкой, а не применять fuzzy-патч.
5. Сохранять прямой TTY hand-off: административные credentials из финального баннера eGamesAPI не должны попадать в run log.

**Что проверить**

- English и Русский: язык eGamesAPI совпадает с выбором Server Deployment, повторного language prompt нет.
- Все три домена уже заданы: повторных запросов нет.
- Одно или несколько значений отсутствуют: спрашиваются только отсутствующие значения; после этого eGamesAPI не спрашивает их повторно.
- Проверить оба backend-варианта eGamesAPI: Caddy и Nginx.
- Неверные домены должны быть отклонены штатной проверкой eGamesAPI.
- Неинтерактивный запуск и безопасный отказ при отсутствии TTY не должны регрессировать.
- Run log не должен содержать административные credentials.

**Критерий приёмки**

Все сценарии выше проходят на закреплённом eGamesAPI commit `93e6631aae5f7bff28eadfc45faab43150cc22c6`. До выполнения runtime-проверок дефект остаётся открытым для приёмки.

---

### UI-001 — Несогласованное выравнивание значений в блоке «Состояние сервера»

| Поле | Значение |
|---|---|
| Компонент | Главное меню установщика, блок «Состояние сервера» |
| Приоритет | P3 — визуальный дефект |
| Статус | FIX IMPLEMENTED — REGRESSION PENDING |
| Обнаружен | 2026-12-04 |
| Доказательство | Скриншот главного меню, Ubuntu 24.04.4 LTS |

**Шаги воспроизведения**

1. Запустить `./install.sh` без аргументов.
2. Открыть главное меню.
3. Посмотреть на значения полей «Хост», «ОС», «Docker CLI» и «Compose-файл».

**Фактический результат**

Значения начинаются на разных горизонтальных позициях. После коротких подписей «Хост» и «ОС» отступ визуально отличается от отступа после более длинных подписей. В результате блок выглядит как набор строк с вручную подобранными пробелами, а не как таблица с общей колонкой значений.

**Ожидаемый результат**

Все значения начинаются в одной фиксированной колонке независимо от длины подписи. Отступы должны формироваться форматированием с заданной шириной поля, а не цепочками вручную подобранных пробелов. Длинные подписи и значения не должны ломать разметку на поддерживаемой ширине терминала.

**Реализация в рабочей ветке**

- Форматирование ширины подписи вычисляется через `wc -L`, чтобы учитывать ширину UTF-8 текста в терминальных колонках.
- Значения выводятся с вычисленным количеством пробелов и единой целевой шириной поля.

**Что проверить при исправлении**

- единый helper форматирования строк label/value;
- одинаковое выравнивание всех строк блока;
- длинные hostname, версии ОС и статусы Docker/Compose;
- минимальную поддерживаемую ширину терминала и перенос/обрезку длинных значений;
- отсутствие регрессии в других экранах меню.

**Регрессионный критерий**

Автоматизированная проверка вывода меню (snapshot/PTY либо проверка позиций текстовых колонок) должна подтверждать одинаковую позицию начала значений для всех строк блока. После исправления повторить ручную проверку на тестовой VPS.

---



## Проверенные случаи, не подтвердившиеся как дефекты

### UI-002 — Редактирование подтверждения после смены раскладки

| Поле | Значение |
|---|---|
| Компонент | Интерактивное подтверждение `modules/01-system.sh` |
| Статус | FIX IMPLEMENTED — REGRESSION PENDING |
| Дата проверки | 2026-12-04 |

**Наблюдение**

В prompt Server Deployment пользователь ввёл кириллическую `н` при русской раскладке, удалил её, переключил раскладку на английскую и ввёл `y`. Подтверждение было воспринято как отказ.

В аналогичном интерактивном меню eGamesAPI пользователь может переключить раскладку, удалить ошибочный символ и ввести `y`; подтверждение принимается.

**Реализация в рабочей ветке**

- Интерактивное подтверждение использует Bash Readline (`read -e`) с чтением непосредственно из `/dev/tty`, чтобы Backspace и Ctrl+U обрабатывались терминалом последовательно.
- Для подтверждений `y/n` добавлены русские клавиши физической раскладки: `н` соответствует `y`, `т` соответствует `n`.
- PTY-регрессия `tests/installer-confirmation-ux.py` проверяет кириллические ответы и удаление ошибочного символа.

**Повторная проверка Server Deployment**

После очистки всей строки через `Ctrl+U`, переключения на English и повторного ввода `y` подтверждение сработало.

**Вывод**

Чистый ввод `y` работает. Первоначальный отказ не удалось воспроизвести после очистки строки. Однако сравнение с eGamesAPI показывает UX-различие: обычное удаление ошибочного символа после смены раскладки следует отдельно проверить. Это пока не подтверждённый дефект обработчика ввода и не основание менять код без воспроизведения.

**Что проверить при следующем UX/regression проходе**

- ввести символ при русской раскладке, удалить его Backspace, переключиться на English и ввести `y`;
- повторить тот же сценарий с `Ctrl+U`;
- сравнить поведение с eGamesAPI на том же терминале;
- если отличие воспроизводится, добавить PTY-тест на редактирование строки и унифицировать обработчик подтверждений с меню, не ломая non-interactive режим и `SD_ASSUME_YES=1`.




## Итоги batch-исправлений

| Batch | Дефекты | Commit | Регрессия | Статус |
|---|---|---|---|---|
| Пока не запущен | UI-001 | — | — | OPEN |


## Installer audit findings — AUD-01–AUD-19

The consolidated source-review record is maintained in [INSTALLER_AUDIT_FINDINGS.md](INSTALLER_AUDIT_FINDINGS.md). It includes evidence boundaries, required follow-up and the proposed Latest/Pinned/Custom dependency version policy.

The following items remain open for implementation or acceptance; they are not closed by documentation:

| ID | Priority | Summary | Status |
|---|---|---|---|
| AUD-01 | P1 | Network adapter direct stage is a manual hand-off | SOURCE FIXED — reports NOT_CONFIGURED / exit 10; operator and runtime evidence pending |
| AUD-02 | P1 | Default validation is diagnostic; explicit strict service acceptance is opt-in | SOURCE GATE IMPLEMENTED — stub regressions PASS; runtime acceptance pending |
| AUD-03 | P1 | Backup archive is configuration/file-only; not full VPS/application recovery | PR #32 source hardening PASS: descriptor-bound, bounded staging hash and hostile staging recovery regressions; full application/DB/volume restore remains OPEN |
| AUD-04 | P2 | Cascade A is host preparation, not Entry Node deployment | DOCUMENTATION / SCOPE FOLLOW-UP |
| AUD-05 | P2 | Optional HAProxy skip must remain distinct from PASS | OPEN |
| AUD-06 | P1 | Dependency selection and reproducibility: Latest/Pinned/Custom | LOCK SCHEMA + VALIDATOR + OCI RESOLVER integrated; atomic common lock producer PR #44 and read-only Compose digest gate PR #46 have exact-HEAD green CI but remain unmerged; installer wiring, all Compose-variant digests/rendering, APT snapshots, Telemt/Git/archive pinning and post-install RepoDigest/package read-back remain OPEN |
| AUD-07 | P2 | Review archive validation/extraction race assumptions; not a confirmed vulnerability | REVIEW REQUIRED |
| AUD-08 | P2 | HAProxy parser supports a constrained config structure | OPEN |
| AUD-09 | P2 | MTProxyL installer is operator-supplied hand-off | OPEN |
| AUD-10 | P1 | Verify Nginx hardening directive against effective include context | ACCEPTANCE REQUIRED |
| AUD-11 | P1 | Verify API token creation against a disposable live Remnawave Panel | ACCEPTANCE REQUIRED |
| AUD-12 | P1 | WARP Panel mutation needs durable pre-PATCH journal and ambiguous-state reconciliation | SOURCE JOURNAL / RECOVERY IMPLEMENTED — mocked regressions PASS; live Panel pending |
| AUD-13 | P1 | WARP local managed-state commit can fail after remote Panel mutation | SOURCE JOURNAL / RECOVERY IMPLEMENTED — mocked persistence-failure regression PASS; live Panel pending |
| AUD-14 | P1 | Panel profile update does not prove Node rollout | ACCEPTANCE REQUIRED |
| AUD-15 | P1 | Clearing HTTP_REDIRECT_DOMAINS previously left stale HAProxy redirect/ACME rules | SOURCE FIXED — ownership markers, exact legacy migration and foreign ACL/backend adversarial regressions PASS on #18 exact HEAD; HAProxy runtime pending |
| AUD-16 | P2 | HAProxy patcher previously raised uncaught IndexError when the MTProto default route was absent | SOURCE FIXED — controlled-failure regression PASS |

| AUD-17 | P2 | Cloudflare device registration can be orphaned after a partial failure before local credentials are committed | OPEN — confirmed source sequence; failure-injection tests required |
| AUD-18 | P1 | Safe resume/recovery after partial eGamesAPI installation is not proven | SOURCE MITIGATION IMPLEMENTED — unsafe re-entry blocks with RECOVERY_REQUIRED/exit 20; automatic resume and VM interruption matrix remain OPEN |
| AUD-19 | P1 | Caddy selected in eGamesAPI conflicts with the Nginx-specific managed post-install path | SOURCE FIXED — Caddy rejected before install/reinstall; real eGamesAPI runtime acceptance pending |


These entries are tracked in the consolidated audit document to avoid duplicating implementation detail here. Close an item only after its required regression or acceptance evidence is attached to the exact source SHA.

## Consolidated checkpoint — 2026-12-21 (supersedes earlier Integration #18 snapshots)

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `8ecb9f35fc74547826b6741372d6f82e48b83868` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #18 exact-head CI evidence:
- Push run `50701475747`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request run `50701481478`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures `50701481489`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

Source-level disposition:
- **AUD-01:** the direct adapter helper reports `NOT_CONFIGURED` and exits with status 10; it is not presented as completed network configuration. Standard install profiles do not include this manual adapter stage. Operator configuration and runtime evidence remain pending.
- **AUD-02:** ordinary validation is explicitly diagnostic. An opt-in strict service gate requires an explicit `SD_REQUIRED_SERVICES` list and fails closed for empty, malformed, missing or inactive systemd/Docker targets. Stub regressions pass; actual service acceptance remains environment-specific and pending.
- **AUD-12/AUD-13:** WARP profile mutation journals before Panel PATCH, performs bounded read-back/reconciliation, serializes per-profile and shared managed-state writes, and preserves ambiguous transactions without blind compensating PATCH. Mocked regressions pass; disposable live Panel acceptance remains pending.
- **AUD-15:** clearing redirect domains removes only helper-owned HAProxy redirect/ACME rules. Backend deletion/edit requires the explicit ownership marker and exact managed server shape; legacy/unmarked or foreign backend sections are preserved. IPv6 and enable/disable/re-enable regressions pass; real HAProxy parse/reload/runtime acceptance remains pending.
- **AUD-16:** a missing MTProto default route produces a controlled failure without traceback/IndexError or candidate publication; regression passes Fast/static CI.
- **AUD-19:** the pinned eGamesAPI menu rejects Caddy in this managed workflow before initial install and before either destructive reinstall path. Nginx remains the only supported managed backend. Patcher/unit/TTY source fixtures pass; no real eGamesAPI install/reinstall was executed.
- **Still OPEN/PENDING P1:** AUD-03 (application-level restore proof), AUD-06 (fully reproducible Latest/Pinned/Custom dependency selection), AUD-10 (effective Nginx include/hardening acceptance), AUD-11 (disposable live Panel API token acceptance), AUD-14 (Node rollout proof), AUD-18 (automatic resume and full partial-install recovery matrix; unsafe retry is source-mitigated).
- **Still open/review P2:** AUD-04, AUD-05, AUD-07, AUD-08, AUD-09 and AUD-17. AUD-07 is a threat-model/review question, not a confirmed vulnerability; AUD-17 still needs failure-injection tests.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload, or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription, or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only. It is not proof of systemd, live Panel, Node rollout, real HAProxy traffic, or production runtime correctness.

## Consolidated follow-up checkpoint — 2026-12-21 (AUD-18 re-entry mitigation; exact #18 HEAD)

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `0df8be42d49573a9a295e3f3f5a8545bc5fd11e7` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #18 exact-head CI evidence:
- Push shell run `50702553137`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50702557970`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures run `50702558047`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

**AUD-18 — mitigation implemented; finding remains OPEN for safe recovery.** The new read-only `egamesapi_install_state_check` gate runs before full-profile replay and before the direct eGamesAPI stage. It inspects the three pinned Compose roots (`/opt/remnawave`, `/opt/remnanode`, `/opt/subscription`), all Docker containers including stopped ones (`docker ps -a`), and matching persistent volume names. Any found state, or an unavailable/incomplete Docker inventory, returns `RECOVERY_REQUIRED` (exit 20) before upstream Git retrieval/installer execution. It does not stop containers, remove directories/volumes, change Compose files, or mutate Panel objects.
  
Fast/static and PTY regressions cover clean state, partial Compose directory with sentinel preservation, stopped containers, retained DB volume, Docker daemon unavailable and container inventory failure; PTY checks prove no upstream fetch or post-install action occurs when blocked. Exact-head CI is green above.
  
**Not implemented:** automatic resume, phase journal for the upstream eGamesAPI installer, idempotent Panel object reconciliation, or destructive recovery. Those remain OPEN and require fault injection after Compose startup, database initialization, Panel registration, Node creation and post-install hardening, plus disposable Ubuntu 24.04 VM evidence. Do not select upstream Reinstall as an automatic recovery path.

Source-level disposition:
- **AUD-01:** direct adapter helper reports `NOT_CONFIGURED` and exits 10; it is not presented as completed network configuration. Operator and runtime evidence remain pending.
- **AUD-02:** ordinary validation is diagnostic; explicit strict service acceptance requires `SD_REQUIRED_SERVICES` and fails closed for missing/inactive systemd/Docker targets. Stub regressions pass; actual service acceptance remains pending.
- **AUD-12/AUD-13:** WARP profile mutation journals before Panel PATCH, performs bounded read-back/reconciliation, serializes per-profile/shared managed-state writes and preserves ambiguous transactions without blind compensating PATCH. Mocked regressions pass; live Panel acceptance pending.
- **AUD-15:** HAProxy redirect cleanup removes only helper-owned redirect/ACME rules; backend edits/removal require an explicit ownership marker and exact managed shape. Legacy/foreign sections are preserved. IPv6 and toggle regressions pass; real HAProxy parse/reload pending.
- **AUD-16:** missing MTProto default route produces controlled failure without traceback/IndexError or candidate publication; regression passes Fast/static.
- **AUD-19:** pinned eGamesAPI menu rejects Caddy before managed installation and destructive reinstall paths. No live install/reinstall was executed.
- **AUD-18:** unsafe retries after partial eGamesAPI setup are now blocked before upstream installer execution. The fresh-install-only gate is source-mitigated; automatic safe resume/recovery and VM phase-interruption acceptance remain OPEN.
- **Still OPEN/PENDING P1:** AUD-03 application-level restore proof; AUD-06 fully reproducible Latest/Pinned/Custom dependency selection; AUD-10 effective Nginx include/hardening acceptance; AUD-11 disposable live Panel API token acceptance; AUD-14 Node rollout proof; AUD-18 automatic resume and full recovery matrix.
- **Still open/review P2:** AUD-04, AUD-05, AUD-07, AUD-08, AUD-09 and AUD-17. AUD-07 remains a threat-model question, not a confirmed vulnerability; AUD-17 still needs failure-injection tests.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only. It is not proof of systemd, live Panel, Node rollout, real HAProxy traffic or production runtime correctness.

## Current exact-head checkpoint — 2026-12-21 (AUD-18 adversarial re-entry coverage)


| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `0df8be42d49573a9a295e3f3f5a8545bc5fd11e7` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `53749b42374185a8847cad980e64990322a20529` | OPEN / Draft / unmerged; push/PR Fast/static and Integration/filesystem PASS; 0 unresolved threads; Restore Apply DISABLED |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #18 exact-head CI evidence:
- Push shell run `50702553137`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50702557970`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures run `50702558047`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

**AUD-18 — mitigation implemented; finding remains OPEN for safe recovery.** The read-only `egamesapi_install_state_check` gate runs before full-profile replay and before the direct eGamesAPI stage. It inspects the three pinned Compose roots (`/opt/remnawave`, `/opt/remnanode`, `/opt/subscription`), all Docker containers including stopped ones (`docker ps -a`), and matching persistent volume names. Existing state, a symlinked root, or an unavailable/incomplete Docker container or volume inventory returns `RECOVERY_REQUIRED` (exit 20) before upstream Git retrieval/installer execution. It performs no cleanup, restart, compose, volume deletion, or Panel mutation.

Fast/static and PTY regressions cover clean state, partial Compose directory with sentinel preservation, symlinked Compose root, stopped containers, retained DB volume, Docker daemon unavailable, failed container inventory and failed volume inventory. PTY checks prove no upstream fetch or post-install action occurs when blocked. Exact-head push/PR CI and migration fixtures pass.

**Not implemented:** automatic resume, a phase journal for the upstream eGamesAPI installer, idempotent Panel object reconciliation, or destructive recovery. Those remain OPEN and require fault injection after Compose startup, database initialization, Panel registration, Node creation and post-install hardening, plus disposable Ubuntu 24.04 VM evidence. Do not select upstream Reinstall as an automatic recovery path.

Source-level disposition:
- **AUD-01:** direct adapter helper reports `NOT_CONFIGURED` and exits 10; operator and runtime evidence remain pending.
- **AUD-02:** ordinary validation is diagnostic; explicit strict service acceptance requires `SD_REQUIRED_SERVICES` and fails closed for missing/inactive systemd/Docker targets. Runtime acceptance pending.
- **AUD-12/AUD-13:** WARP profile mutation journals before Panel PATCH, performs bounded read-back/reconciliation, serializes state writes and preserves ambiguous transactions without blind compensating PATCH. Mocked regressions pass; live Panel pending.
- **AUD-15:** HAProxy redirect cleanup removes only helper-owned redirect/ACME rules; foreign/unmarked sections are preserved. Source regressions pass; HAProxy runtime pending.
- **AUD-16:** missing MTProto default route produces controlled failure without traceback/IndexError or candidate publication.
- **AUD-19:** pinned eGamesAPI menu rejects Caddy before managed installation and destructive reinstall. No live install executed.
- **AUD-18:** unsafe retries are source-mitigated; automatic safe resume/recovery and VM phase-interruption acceptance remain OPEN.
- **Still OPEN/PENDING P1:** AUD-03 application-level restore proof; AUD-06 reproducible Latest/Pinned/Custom dependencies; AUD-10 effective Nginx include/hardening acceptance; AUD-11 disposable live Panel API token acceptance; AUD-14 Node rollout proof; AUD-18 automatic resume/full recovery matrix.
- **Open/review P2:** AUD-04, AUD-05, AUD-07, AUD-08, AUD-09 and AUD-17. AUD-07 is a threat-model question, not a confirmed vulnerability; AUD-17 still needs failure-injection tests.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only, not production runtime correctness.

## Backup/Restore checkpoint — 2026-12-21 (PR #32 exact head)

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `189a0cd4e33366b082cf7c9f00c0878723781094` | OPEN / Draft / unmerged; push/PR Fast/static and Integration/filesystem PASS; migration fixtures PASS; 0 unresolved |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `53749b42374185a8847cad980e64990322a20529` | OPEN / Draft / unmerged; push/PR Fast/static and Integration/filesystem PASS; 0 unresolved; Restore Apply DISABLED |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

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

## AUD-06 / Backup follow-up checkpoint — 2026-12-21

## AUD-06 / Backup follow-up checkpoint — 2026-12-21

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `189a0cd4e33366b082cf7c9f00c0878723781094` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `53749b42374185a8847cad980e64990322a20529` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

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

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No VPS operation, maintenance-window change, live Panel mutation, eGamesAPI installation/reinstallation, HAProxy/Nginx reload or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only, not production runtime correctness.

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

## Exact-head checkpoint — 2026-12-21 (GitHub revalidation)

| PR | State | Exact head | CI / review |
|---|---|---|---|
| #18 | OPEN / Draft | 510acd4f2abc9fc1146676d60a62599d6e1f3bf2 | Push + PR Fast/static and Integration/filesystem PASS; migration fixtures PASS; 0 unresolved |
| #35 | OPEN | 9e5e9f7d31411ec26261ad8ac4ae1504478fceb4 | Push + PR Fast/static and Integration/filesystem PASS; 11 threads, all resolved; GitHub mergeable=true / clean |
| #36 | OPEN / Draft | b52710deb47b32c0f5519d169688d54691d5716b | Push + PR shell and Client Whitelist candidate regressions PASS; 0 unresolved |
| #39 | OPEN / Draft | 36274d560d04f95c98cd6dc6e85aff9207d6f21e | Push + PR shell and candidate regressions PASS; 1 thread, resolved |
| #32 | CLOSED / MERGED | 8c496d86d9729ebd71566e9b6fbc287398f86f95 | Merged externally into #18 workstream; Restore Apply remains DISABLED |
| #40 | OPEN / Draft | 64e8c4c96cca9e0a33fb95aab5d710f9126365ef | Source Intelligence, Fast/static and Integration/filesystem all PASS on push and PR |
| #41 | CLOSED / MERGED | 1b7418f02d36f3a3b166b530f89df1595db2cf99 | Merged externally into #18 workstream |

### Current source dispositions

- AUD-15 — SOURCE FIXED / EXACT-HEAD CI PASS. HAProxy redirect cleanup uses explicit ownership markers for newly generated groups; legacy known_http_host migration is restricted to its exact historical shape; ambiguous or operator-expanded groups fail closed. Adversarial regressions preserve foreign ACLs, custom ACME backend/dispatch and custom frontend actions. #18 exact HEAD above passes push and PR Fast/static, Integration/filesystem and Remnawave migration fixtures. HAProxy parse/reload and real enable → disable → re-enable acceptance remain pending.
- AUD-01 / AUD-02 — SOURCE GATES IMPLEMENTED. Manual network-adapter hand-off remains NOT_CONFIGURED / exit 10; strict service validation remains explicit opt-in and fail-closed. Operator/runtime acceptance remains pending.
- AUD-03 — OPEN. Backup journal/archive/publication primitives have bounded descriptor-relative recovery and hostile-file regressions, but no end-to-end application/database/Docker-volume restore proof exists. Restore Apply stays DISABLED.
- AUD-06 — OPEN. Cross-component Latest/Pinned/Custom policy, immutable image/package resolution and durable install manifest are not implemented.
- AUD-10 / AUD-11 / AUD-14 — ACCEPTANCE REQUIRED. Effective Nginx include context, disposable live Panel token creation, and Node rollout/read-back/heartbeat evidence have not been collected.
- AUD-12 / AUD-13 — SOURCE JOURNAL/RECOVERY IMPLEMENTED. Mocked failure and reconciliation tests pass; live disposable Panel acceptance remains pending.
- AUD-18 — SOURCE MITIGATION IMPLEMENTED. Unsafe installer re-entry is blocked; disposable-VM interruption/resume matrix remains pending.
- #40 additional source fix — C1 revision validation is tightened in manifest and runtime inventory. Source Intelligence workflow and Fast/static push/PR pass at exact HEAD above; Integration/filesystem checks PASS on push and PR.

### Integration and candidate constraints

- #35 has been synchronized with current Integration using two-parent merge commit 9e5e9f7; behind_by=0, GitHub mergeable=true / clean, push and PR Fast/static + Integration/filesystem all PASS. PR remains open and unmerged.
- #39 remains a separate candidate based on integration/workstreams-candidate. It contains the unique post-sync recovery regression tests/source-update-recovery-lock.py (Panel read-back, no repeat of completed mutation, forged-baseline rejection, conflict handling and lock ordering). Preserve this test and its CI registration during any future reconciliation. Candidate and current #35/#36 histories are divergent; no automatic cherry-pick or merge was performed.
- #32 and #41 are now closed/merged as observed on GitHub; this does not imply any additional merge by this workstream.

### Runtime and safety boundary

Ownership VM-01…VM-08 have NOT been run. No VPS operation, maintenance-window change, live Panel mutation, HAProxy/Nginx reload, production uninstall, firewall/nftables change, subscription/client-config change, or Restore Apply was performed. Public listener :443, existing Remnawave Hosts and Config Profiles remain untouched. XRAY_SEND_PROXY=0 remains required. CI is source/static/mock/filesystem evidence only, not production runtime proof.

## AUD-06 follow-up — dependency lock contract

A common immutable dependency-lock schema and read-only validator are now added in `config/dependency-lock.schema.json` and `lib/dependency_lock.py`. The contract covers OCI images, Git sources, release archives and APT packages/snapshots; every entry records a Latest/Pinned/Custom selection and a resolved immutable digest, commit/tree or snapshot/index hash. Local adversarial tests cover mutable references, malformed hashes, duplicate JSON keys/IDs, ordering, untrusted URLs, path traversal, symlinks, FIFOs and oversized lock files.

This is a contract/validator milestone, not an end-to-end dependency resolver. The initial pinned eGamesAPI hand-off now verifies the exact upstream commit and Git tree and rejects missing bundled language/module files instead of falling back to mutable main. The later upstream self-update lifecycle remains separate and can still follow its configured source branch. A read-only Docker Hub OCI resolver now emits verified platform-specific lock entries from mocked-tested manifest/index/config metadata; it never pulls images or rewrites Compose. No live lock was fabricated because actual image digests, APT snapshot/index hashes and Telemt artifact digests were not collected. Remnawave Compose digest resolution/rewrite, Telemt immutable artifact pinning, APT snapshot binding, atomic lock production and post-install read-back remain OPEN. AUD-06 remains P1.

OCI resolver source support is Docker Hub public repositories only. Integration across all Compose variants, multi-registry credentials, atomic full-lock generation, digest-bound Compose rendering and post-install RepoDigest verification remain PENDING; AUD-06 remains P1.


## Current Agent 0 checkpoint — 2026-12-21 (exact GitHub state)

This checkpoint supersedes the older PR/branch status tables above. Earlier
snapshots remain historical evidence and are not rewritten retroactively.

### Active PR and branch state

| PR | Branch / purpose | Exact HEAD | Current state |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` — integration | `f86896a2bec9b007b677082a3578b5ee781ccdf5` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` — Ownership | `3533f5ab105ebcdd0d7653ebb16518632c08088b` | OPEN / unmerged; do not merge |
| #36 | `feature/client-whitelist-transaction-lifecycle` — Client Whitelist | `82c062bdc35197426816cd843d7b53b84f565881` | OPEN / Draft / unmerged |
| #32 | Backup / Restore source hardening | `8c496d86d9729ebd71566e9b6fbc287398f86f95` | CLOSED / MERGED; no reintegration |
| #38 | `integration/workstreams-candidate` — Client Whitelist candidate | `82c062bdc35197426816cd843d7b53b84f565881` | OPEN / not mergeable; keep isolated |
| #39 | `integration/workstreams-candidate-wl-reconciled` — Ownership + WL candidate | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft; preserve unique recovery regression |
| #40 | `feature/source-intelligence-quality-layer` | `417afee1e534fae3642c7f20e3ddfc3517557bba` | OPEN / Draft / unmerged |
| #41 | self-uninstall state-path boundary | `1b7418f02d36f3a3b166b530f89df1595db2cf99` | CLOSED / MERGED |
| #43 | AUD-06 OCI duplicate-key rejection | `5f347151110b0028d9f98362ad23ac3efa3bd701` | OPEN / Draft / unmerged |
| #44 | AUD-06 common dependency-lock producer | `32c23b1854af05016c0a44ffa1554bca4bc3f96b` | OPEN / Draft / unmerged |

Do not merge #35, #36, #38, #39, #40, #43 or #44 as a side effect of this
checkpoint. PR #18 remains Draft. PR #32 is already merged. No branch was
deleted. PR #39 contains the unique `tests/source-update-recovery-lock.py`
regression coverage; retain it during any future candidate reconciliation.

### Exact-HEAD repository CI evidence

- Ownership #35 docs/provenance refresh at `3533f5ab105ebcdd0d7653ebb16518632c08088b`:
  Push run [50723965415](https://github.com/brusvv/server-deployment/actions/runs/50723965415)
  and PR run [50723972696](https://github.com/brusvv/server-deployment/actions/runs/50723972696):
  Fast/static and Integration/filesystem **PASS**.
- Client Whitelist #36 at `82c062bdc35197426816cd843d7b53b84f565881`:
  candidate regressions run 50721677103 and shell checks run 50721677105:
  **PASS**. These checks do not replace the remaining integration/runtime
  acceptance gates.
- OCI parser hardening #43 at `5f347151110b0028d9f98362ad23ac3efa3bd701`:
  Push run [50723592292](https://github.com/brusvv/server-deployment/actions/runs/50723592292)
  and PR run [50723596268](https://github.com/brusvv/server-deployment/actions/runs/50723596268):
  Fast/static and Integration/filesystem **PASS**.
- Common lock producer #44 at final docs-corrected HEAD
  `32c23b1854af05016c0a44ffa1554bca4bc3f96b`:
  Push run [50724951875](https://github.com/brusvv/server-deployment/actions/runs/50724951875)
  and PR run [50724961158](https://github.com/brusvv/server-deployment/actions/runs/50724961158):
  Fast/static and Integration/filesystem **PASS**.
- #40 Source Intelligence source/fast tests were green at the inspected
  `417afee1e534fae3642c7f20e3ddfc3517557bba` checkpoint. This is a read-only
  quality layer, not a control-plane apply path.

### P0 — current disposition

- **Ownership / provenance remains OPEN.** PR #35 is deliberately unmerged.
  The runner's pinned source-under-test is
  `a6b79e813a57595d2e225ec280e017d64d1857eb`; the separate harness is
  `4b8a33a2436a1d46d0f5b7beac7958ba3fa333c8`, exact source-to-harness compare
  98 ahead / 0 behind. The current Integration branch is diverged from that
  immutable source pin; the runbook records the current compare and historical
  merge-base explicitly. All 75 local adversarial runner tests pass, but
  VM-01…VM-08 are **NOT RUN**. No disposable VM execution is authorized by CI.
- **GeoIP FD lifecycle is source-complete and integrated.** Both public
  apply/recovery entry points use a retained descriptor-relative
  `GeoIPTransactionFS` context for lock, observations, backup/stage, journal,
  publication, rollback, recovery and orphan cleanup. The implementation is
  integrated; it remains private cache-only with `runtime_active: false`.
  No Xray Resource Directory publication, Panel mutation or service reload is
  included. The old P0 GeoIP migration item is historical, not an open task.
- **Self-uninstall deletion boundary is source-hardened and merged** by #41.
  Its canonical state-path protections have source regressions; no live
  production uninstall has been executed.
- **Restore Apply remains DISABLED.** The CLI safety regression confirms that
  a restore attempt returns the disabled message and leaves the target file
  unchanged. The executor's implementation and mocked fault tests are not
  whole-application recovery proof.
- Preserve fail-closed handling for ambiguous ownership, interrupted
  transactions and uncertain stage/backup/journal evidence. Do not enable
  destructive component removal or Restore Apply without their separately
  required acceptance gates.

### P1 — current disposition

- **Client Whitelist:** #36 WL-01..WL-04 source work and candidate regressions
  are present; PR remains Draft. Full plan/lease/read-back/Panel-sync outcome
  and concurrent/fault acceptance must be reviewed before integration.
  Candidate #38 is not mergeable; #39 remains a separate reconciled candidate.
- **AUD-06 Dependency Reproducibility:** #43 rejects duplicate JSON keys in
  OCI registry documents; #44 aggregates already-resolved OCI/Git/archive/APT
  entries, binds OCI architecture and APT architecture to the lock platform,
  and publishes the canonical lock with create-only/SHA-256 CAS, flock,
  atomic rename, fsync and read-back. The producer does not resolve mutable
  upstreams and does not invent digests. Actual APT snapshots, all Compose
  image digests, Telemt pinning, later eGamesAPI self-update policy,
  complete Compose-variant lock generation, installer pre-install enforcement,
  digest-bound Compose rendering, post-install RepoDigest/package read-back
  and provenance/backup persistence remain OPEN.
- **AUD-03 Backup/Restore:** source hardening is merged via #32. Full DB,
  application data, Docker volumes, Let's Encrypt and VPS restore/recovery
  have not passed disposable-VM acceptance; Restore remains disabled.
- **AUD-10/11/14:** effective Nginx include/hardening, disposable live Panel
  API-token acceptance and actual Node rollout proof remain pending.
- **AUD-18:** unsafe re-entry is source-blocked with RECOVERY_REQUIRED; safe
  automatic resume, complete failure-phase recovery and VM interruption
  acceptance remain open.
- **AUD-01/02/12/13/15/16/19:** source gates/mitigations or mocked regressions
  exist as described in the earlier register; corresponding runtime
  acceptance (adapter configuration, strict service health, live Panel
  mutation/read-back, HAProxy reload/traffic, real eGamesAPI install/reinstall)
  is still separate and pending where applicable.

### P2 and UI register

- AUD-04/05/07/08/09/17 remain documentation, scope, parser, review or
  failure-injection follow-ups as marked in the historical register. AUD-07
  remains a threat-model review question, not a confirmed vulnerability.
- UI-001 and UI-003 are marked FIX IMPLEMENTED — REGRESSION PENDING; do not
  close them until the required regression evidence is attached. UI-002 was
  not confirmed as a defect.
- Continue CLI/TUI/dispatcher convergence only after the backend action
  lifecycles have the required plan/confirm/revalidate/apply/read-back/recovery
  evidence.

### Runtime and safety boundary

No production VPS mutation, live Panel API mutation, live eGamesAPI
install/reinstall, HAProxy/Nginx reload, production uninstall, firewall change,
or disposable VM acceptance was performed in this checkpoint. CI is
repository/source/mock/filesystem evidence only. Ownership VM-01…VM-08 remain
NOT RUN. `XRAY_SEND_PROXY=0` remains required. Restore Apply stays DISABLED.



### Post-checkpoint PR #36 exact-HEAD update — 2026-12-21

After this checkpoint was authored, PR #36 advanced from
`82c062bdc35197426816cd843d7b53b84f565881` to
`2795c095ce6ae061c79ef18a08bfc7325957887a`. The update moves the scheduled
updater's config read and `enabled` check under the shared admission
`flock`, and adds `tests/updater-config-admission-race.py`, which uses a
real inter-process lock against temporary fixture files to prove that a
scheduled worker waiting behind Disable observes the committed disabled
state before recovery or network work.

Exact-head CI at `2795c095ce6ae061c79ef18a08bfc7325957887a`:

- Candidate filesystem regressions: push run
  [50726278629](https://github.com/brusvv/server-deployment/actions/runs/50726278629)
  and PR run
  [50726285016](https://github.com/brusvv/server-deployment/actions/runs/50726285016):
  **PASS**.
- Fast/static + Integration/filesystem: push run
  [50726278624](https://github.com/brusvv/server-deployment/actions/runs/50726278624)
  and PR run
  [50726285005](https://github.com/brusvv/server-deployment/actions/runs/50726285005):
  **PASS**.

PR #36 remains OPEN / Draft / unmerged. This update is local-fixture and
repository CI evidence, not live systemd acceptance or proof of the combined
Ownership + Client Whitelist integration.

### Post-checkpoint AUD-06 and uninstall status — 2026-12-21 (Agent 0)

- PR #46 `feature/aud06-compose-preinstall-gate` is OPEN / Draft / stacked on PR #44. Exact HEAD: `7c0a333ac05a1670e7b877b47e4e521640ff3307`. Push run [50747722960](https://github.com/brusvv/server-deployment/actions/runs/50747722960) and PR run [50747730287](https://github.com/brusvv/server-deployment/actions/runs/50747730287) both pass Fast/static and Integration/filesystem. The read-only gate consumes rendered Compose JSON, requires every service image to be an exact OCI repository@sha256 reference present in the canonical lock, detects host platform from `/etc/os-release` and runtime architecture, and rejects mutable/unlisted images, build contexts, duplicate keys and platform mismatch. Dependency-lock file reads now reject symlinked path components, lexical parent traversal, hardlinks, writable files/directories and read-time substitution.
- PR #46 does not resolve any upstream digest, render or modify Compose, invoke Docker, pull/start containers, or wire itself into installation. AUD-06 remains OPEN/P1. Remaining work includes all Compose variants and actual OCI metadata, APT snapshots/package pins, Telemt pinning, Git/archive resolution, eGamesAPI self-update policy, installer enforcement, digest-bound Compose migration/rollback, post-install RepoDigest/package read-back and provenance/backup persistence. PR #46 must not be merged independently of PR #44.
- PR #41 is CLOSED / MERGED. Its final head is `1b7418f02d36f3a3b166b530f89df1595db2cf99`; merge commit is `9d94b3dfb820ef47e011e4508e7dc8cacfd12303`, already an ancestor of integration HEAD `f86896a2bec9b007b677082a3578b5ee781ccdf5`. Exact final-head push run [50708984111](https://github.com/brusvv/server-deployment/actions/runs/50708984111) and PR run [50708988805](https://github.com/brusvv/server-deployment/actions/runs/50708988805) passed. This is source-level uninstall hardening only; no destructive/live uninstall was run.
- The merged uninstall self-removal path permits deletion only for `/opt/server-deployment` and `/var/lib/server-deployment`, requires an interactive exact `DELETE`, rejects non-canonical state paths, symlink/mount paths and unknown/empty mount inventories, checks nested mounts below every removal root, and repeats the mount/path preflight after confirmation. Component removal remains disabled because resource ownership is not yet provable. This does not close the general Ownership P0.
- PR #35 remains OPEN/unmerged and prohibited from merge. Its disposable-VM runner is development/fixture/CI checked only; VM-01…VM-08 remain NOT_RUN. PR #36 remains Draft and needs full acceptance before integration. PR #18 remains Draft. PR #32 remains already merged. Restore Apply stays DISABLED; no VPS or disposable-VM runtime action was performed.

### P0 uninstall bootstrap follow-up — PR #47 (2026-12-21)

- Adversarial review after PR #41 merge found that `modules/10-uninstall-self.sh` sourced `$ROOT_DIR/lib/common.sh` before checking effective UID and canonical project path. Because `ROOT_DIR` accepted caller-controlled `SD_ROOT`, privileged execution could source attacker-controlled shell code before later path rejection.
- Draft PR #47 `fix/p0-uninstall-bootstrap-boundary`, exact HEAD `502713356d1c3c241a19fc40997d4e4d7c4dac7c`, moves root and canonical `/opt/server-deployment` validation before every project-controlled source, rejects symlinked bootstrap components, and confirms required bootstrap files exist. A PTY fixture supplies a malicious `SD_ROOT/common.sh` and a canonical-root symlink to prove neither helper code nor `rm` is reached.
- Exact-head push run [50748907564](https://github.com/brusvv/server-deployment/actions/runs/50748907564) and PR run [50748917226](https://github.com/brusvv/server-deployment/actions/runs/50748917226) both pass Fast/static and Integration/filesystem. The PR remains OPEN / Draft and is not merged; therefore this new bootstrap boundary is fixed only in the PR branch, not yet in integration.
- This does not close general Ownership P0, component-removal ownership, root-owned resource provenance, or live uninstall acceptance. No destructive uninstall, VPS, or disposable-VM test was run.

### Post-checkpoint CI update — PR #48 and P0 bootstrap #47 — 2026-12-21

- PR #48 `test/backup-restore-fixtures-in-ci`, exact HEAD `24b80ee3847194a3c3fb83cb832e5c67139e750c`, passed push run [50750677066](https://github.com/brusvv/server-deployment/actions/runs/50750677066) and PR run [50750683938](https://github.com/brusvv/server-deployment/actions/runs/50750683938). Both Fast/static and Integration/filesystem jobs are green. Seven existing Restore transaction-level fixture suites are now run in Integration CI and registered in the test manifest. This is fixture-only coverage; public Restore remains disabled and no VM/VPS runtime acceptance occurred.
- PR #47 has advanced to exact HEAD `64ee7c390ca7e00e96ef78ae932dbdcaff21b5ba`. The prior integration failure was a test/portability mismatch: Ubuntu 26.04 exposes `/usr/bin/stat` through a system-managed symlink, while the initial guard rejected any symlink at that trusted system binary. The guard now requires the executable absolute system path while retaining strict root ownership/mode/link checks for project-controlled paths. The current push shell-check run [50751483960](https://github.com/brusvv/server-deployment/actions/runs/50751483960) is pending; full exact-head Integration/PR CI has not yet been confirmed. PR #47 remains OPEN / Draft / unmerged; the integration P0 therefore remains open.
- PR #45 itself is green at its prior exact HEAD `c6f25c8b20a10f61bac76b20492b514d8986781b`: push [50749644484](https://github.com/brusvv/server-deployment/actions/runs/50749644484) and PR [50749655507](https://github.com/brusvv/server-deployment/actions/runs/50749655507), both with Fast/static and Integration/filesystem success.

### Latest exact-head P0 uninstall acceptance — 2026-12-21

PR #47 `fix/p0-uninstall-bootstrap-boundary` now passes exact HEAD `c5636c488a534a891edb81c93466977256f01c30`: push [50751712913](https://github.com/brusvv/server-deployment/actions/runs/50751712913) and PR [50751718257](https://github.com/brusvv/server-deployment/actions/runs/50751718257), with both Fast/static and Integration/filesystem jobs SUCCESS. Integration logs confirm `Destructive uninstall PTY safety tests passed`. The latest code checks root privilege and canonical path before sourcing project helpers, rejects untrusted/symlinked/writable bootstrap paths, and uses an absolute trusted PATH for privileged system commands. On hosted runners whose `/opt` is not root-owned, the PTY fixture verifies early refusal and does not create test install trees below `/opt`. PR #47 remains OPEN / Draft / unmerged; the integration P0 remains open until the separate merge decision.

Historical notes below describing earlier #47 heads/failures are superseded by this latest exact-head result. CI is not live uninstall acceptance.

## Branch consolidation and execution-order checkpoint — 2026-12-21

- Canonical integration target remains `feature/mtproxyl-haproxy-nginx-inspector` at planning snapshot `f86896a2bec9b007b677082a3578b5ee781ccdf5`.
- Proposed steady-state is one integration branch plus Ownership #35 and Client Whitelist #36 as the only long-lived blocked feature branches. #35 remains prohibited from merge pending its separate VM acceptance decision; #36 remains blocked by full combined acceptance.
- Merge-ready candidates with green exact-head CI at this snapshot: #47, #48, #43, #44, #46 (stacked on #44), #40 and docs #45. Merge serially; #44 must precede #46. Revalidate each exact head/base and CI before merge, and rerun integration CI after every merge.
- #49 is not merge-ready: Integration/filesystem fails on `d0643e4d6d5b5b68b87994702943383fcbd2834b` in `egamesapi-prefill.py` because the patcher reports `expected exactly one patch anchor, found 0`. Fix and retest before merge.
- Candidate #38/#39 are not trunk integration branches. Audit unique commits, port only missing changes to canonical #35/#36 or close them as superseded; do not merge the candidate branches wholesale.
- #18 has the canonical integration branch as its head and an older SNI design branch as its base. It must not be merged in the reverse direction to clean up branches. Reclassify only after preserving any unique SNI design work.
- PR #32/#41 are already merged. #15–#17, #34 and orphan branches require a separate ancestry/unique-commit audit; no deletion by branch-name age alone.
- Full execution and deletion gates are defined in `docs/07_repository_audit/BRANCH_CONSOLIDATION_AND_EXECUTION_PLAN_2026-12-21.md`.