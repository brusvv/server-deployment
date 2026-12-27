# Реестр дефектов

Единый backlog дефектов, обнаруженных при проверке установщика и его пользовательских сценариев.

## Правила ведения

1. Во время тестирования сначала фиксируем дефекты здесь, не прерывая сценарий точечными косметическими правками.
2. Каждому дефекту присваиваем ID, компонент, приоритет, шаги воспроизведения, фактический и ожидаемый результат, доказательство и статус.
3. Исправления группируем в отдельный batch после завершения текущего прохода проверки. Это не распространяется на критические дефекты безопасности или риск потери данных — их исправляем до продолжения затронутого сценария.
4. После batch исправлений повторяем исходный сценарий и связанные регрессионные тесты.
5. Дефект считается закрытым только после проверки на актуальном commit. Само изменение кода не является доказательством исправления.

## Current P1 status — 2026-12-27 (authoritative; supersedes dated checkpoints below)

Baseline source reviewed at `e2efb63d`; follow-up hardening applied at `9a1df57`. "Unit" means fixtures or mocks only. Nothing below is closed without disposable-VM or live external-system evidence.

| ID | Source implementation | Unit / fixture tests | Disposable VM | Live external system | Status |
|---|---|---|---|---|---|
| AUD-03 | Partial: configuration/file backup; Restore is disabled in the menu; no application/database/volume restore | PASS | NOT_RUN | Not applicable | OPEN |
| AUD-06 | Partial: eGamesAPI stage runs the digest lock and runtime read-back; APT snapshots and Telemt pinning not verified as complete | PASS | NOT_RUN | NOT_RUN | OPEN |
| AUD-10 | `server_tokens` check with `nginx -t`; effective include context is not verified | PASS | NOT_RUN | Not applicable | ACCEPTANCE REQUIRED |
| AUD-11 | Token creation implemented | PASS (mocked Panel) | NOT_RUN | NOT_RUN | ACCEPTANCE REQUIRED |
| AUD-14 | No proof of Node rollout; validation says so explicitly | None can prove rollout | NOT_RUN | NOT_RUN | ACCEPTANCE REQUIRED |
| AUD-18 | Unsafe re-entry is blocked; automatic resume not implemented | PASS | NOT_RUN | Not applicable | OPEN (mitigated) |

### Findings from the 2026-12-27 targeted source review

| ID | Priority | Finding | Status |
|---|---|---|---|
| AUD-20 | P1 | WARP PATCHed a whole Config Profile from a snapshot taken before operator confirmation, losing concurrent Panel edits | SOURCE FIXED — regression added; GET-to-PATCH window remains (no Panel compare-and-swap); live Panel pending |
| AUD-21 | P2 | HAProxy SNI bootstrap stages replaced a config edited after the candidate was built | SOURCE FIXED — enable and disable regressions added; a small check-to-rename window remains |
| AUD-22 | P1 | `modules/10-uninstall-self.sh` deleted STATE_DIR and could destroy pending WARP, Client Whitelist or backup journals | SOURCE FIXED — self-uninstall now preserves the entire STATE_DIR; exact-head CI pending |
| AUD-23 | P2 | One mismatched entry in the shared Client Whitelist lock registry blocks unrelated lifecycle operations (fails closed) | OPEN — requires a safe isolation design; corrupt identity records must not be silently ignored |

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
| AUD-06 | P1 | Dependency selection and reproducibility: Latest/Pinned/Custom | Digest lock and runtime read-back are wired into the eGamesAPI stage; remaining gaps and evidence levels are in the current P1 status table |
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


### AUD-06 eGamesAPI transitive Backup/Restore source pin — 2026-12-21 (implementation in review)

- The eGamesAPI source remains pinned to commit `93e6631aae5f7bff28eadfc45faab43150cc22c6` / tree `1d489eea6bbcc9744896c0f40436302b7c829ab8`. Its bundled Backup/Restore launcher is rewritten to fetch `distillium/remnawave-backup-restore` at verified signed commit `68cb909eb74da1c98f0a74578ea48724441a58b2` (v4.5.2; tree `ffa1ce5b30276325c93686583c69c011f2a7ac8e`).
- The helper is staged in a private mode-0700 per-invocation directory. Before execution, `lib/backup-restore-source-pin.py` requires exactly one original `SCRIPT_REPO_URL=.../main/backup-restore.sh` anchor and atomically rewrites it to the same immutable commit. Missing, duplicate or drifted anchors, symlinks, hard links, unsafe ownership/modes, size overflow or read-back mismatch fail closed; the shell removes the staged helper and does not execute it.
- Added offline adversarial tests and repaired the TTY fixture's missing source-config/function anchors without weakening strict patch-anchor counts. Restore Apply remains DISABLED / NOT ACCEPTED.
- AUD-06 remains OPEN/P1: OCI digest resolution/rendering across Compose variants, APT snapshots, Telemt artifacts, installer admission/wiring and post-install image/package read-back remain outstanding.


## Agent 0 execution checkpoint — 2026-12-21 (exact GitHub state)

Canonical integration HEAD: 965f1ac85db5618b41597a2e427c2531779d9e7a. The branch-consolidation wave integrated PRs #47, #48, #43, #50, #51, #52 and #53 with exact-head and post-merge Fast/static + Integration/filesystem success. Their merge commits and run IDs are recorded in BRANCH_CONSOLIDATION_AND_EXECUTION_PLAN_2026-12-21.md.

### P0 disposition

- Uninstall bootstrap boundary: IMPLEMENTED / CI_GREEN via #47; not runtime accepted.
- Component removal / resource ownership: OPEN P0; #35 remains blocked, VM-01…VM-08 NOT RUN.
- Restore Apply: DISABLED / NOT ACCEPTED; expected-inode CAS, independent durable journal witness, descriptor-relative apply, rollback/recovery and disposable-VM hard-reset acceptance remain blockers.
- No production VPS or VM test was performed.

### P1 disposition

- AUD-06: OPEN P1. Source milestones are integrated: OCI duplicate-key rejection, common dependency lock producer, read-only Source Intelligence, read-only Compose lock gate, eGamesAPI and transitive Backup/Restore helper pins. Still open: full digest resolution/rendering for all Compose variants, installer gate wiring, Git/archive/APT acquisition and APT snapshots, Telemt artifacts, and post-install RepoDigest/package provenance read-back.
- Client Whitelist: OPEN; PR #36 remains Draft and separate from canonical. Preserve all nine joint Ownership/Whitelist scenarios; #38/#39 remain candidate only.
- Remnawave API/installer recovery: preserve the prior token provisioning / consumer-assertion retry and unattended CI prompt issue as OPEN until fixed and exact-head tested.

### P2 and remaining architecture

- Keep P2 entries already present in this backlog unchanged: source-provider scope, HAProxy parser limitations, MTProxyL operator hand-off, and archive/race review items remain open where their existing rows say so.
- Continue roadmap phases for routing control plane, ingress convergence, shared dispatcher/CLI/TUI, fault injection and release readiness. Do not downgrade any existing P0/P1/P2 entry during consolidation.


---

## Authoritative post-PR #54 status — 2026-12-21

Canonical HEAD is
\`12f64cd5d010eb76abe4e7032ff0f65684924850\`; PR #54 post-merge Fast/static
and Integration/filesystem both passed.

### P0
- Uninstall bootstrap trust boundary: IMPLEMENTED / CI_GREEN via #47 and
  canonical post-merge CI. No runtime uninstall acceptance is claimed.
- Ownership/resource-removal lifecycle: OPEN P0. PR #35 head is
  \`ebddce124cd4c9b087fa774b13ce299069e91086\`; its static runbook refresh
  passed push CI, but branch remains diverged 276 ahead / 58 behind and PR
  is not mergeable. VM-01…VM-08 are NOT RUN.
- Restore Apply: DISABLED / NOT ACCEPTED; all transactional and disposable-VM
  blockers remain.

### P1
- AUD-06 remains OPEN P1. Source milestones are integrated and CI-green, but
  full all-Compose-variant digest resolution/rendering, installer gate wiring,
  Git/archive/APT acquisition and APT snapshots, Telemt pin, and post-install
  RepoDigest/package provenance read-back remain open.
- Client Whitelist remains OPEN. #36 is Draft; #38/#39 are candidate-only.
  All nine joint Ownership/Whitelist scenarios remain BLOCKED / NOT RUN. The
  seven reconciliation corrections and acceptance definitions are recorded
  in \`CLIENT_WHITELIST_CONSOLIDATION_STATUS_2026-12-21.md\`.
- Preserve open Remnawave API/installer retry, token consumer assertion and
  unattended prompt issues until exact-head tests prove closure.
- Preserve the existing AUD-03, AUD-10, AUD-11, AUD-14 and AUD-18 statuses;
  no item is closed by this branch consolidation.

### P2
Keep all previously recorded P2 findings (including AUD-04/05/07/08/09/17,
provider scope, HAProxy parser limits, MTProxyL operator handoff and
archive/race review) in their existing states. Do not downgrade any existing
finding during branch cleanup.

---

## Client Whitelist F-02 crash recovery — Agent 5 checkpoint, 2026-12-25

**Implementation status: IMPLEMENTED / EXACT-HEAD CI VERIFIED; independent review and runtime gates remain separate.** The accepted source/test checkpoint is `f7d306d1dbf6140cc0bc0d5e4fe3b7b28b040475`, verified by Push #8957 (`51784944058`): Fast/static job `160092826790` SUCCESS; Integration/filesystem job `160092826406` SUCCESS. The exact source/test tree includes the raw same-JSON/different-byte THIRD recovery assertion, schema-v2 APPLY/DISABLE backup validation, raw-byte sidecar publication/restore and the full subprocess crash matrix. Later commits are documentation/manifest/checkpoint updates only; Push #8958, #8959 and #8960 also completed successfully. Do not conflate this with F-05 server-side CAS, independent review, Ubuntu Runtime Acceptance, integration or MUP.

### Authoritative branch and preservation

- Authoritative isolated candidate: `work/client-whitelist-recovery-audit-20261225`.
- Audit baseline: `c605f66a0985e8d0dc4f3e9799c97d7e3c9df5ba`.
- No merges to Canonical, PR #83, PR #70 or main; no branch deletion, force push, reset or rebase. All 13 refs remain present.
- Agent 2's duplicate ADR requirements and Long recovery implementation/checkpoint changes have been reviewed and the normative raw-byte contract is carried in the canonical `ADR_CLIENT_WHITELIST_CRASH_RECOVERY.md`; do not maintain two competing ADRs.
- F-01 `3e4231d7960647a4b02cbf66a80a8204cba9d9e8`, F-03 `718446f06b576e0d498e1884be40aa9c03c84945`, and F-04 `10e34693f168ee8484dae5574db31e21d889653e` remain in the common audit history. Their regression assertions were retained, not weakened.

### Implemented transaction and recovery contract

- Journal schema v2 stores exact sidecar PRESENT/ABSENT identity, canonical payload SHA, raw-byte SHA-256 and exact raw bytes (base64). Existing before-images are never reconstructed from parsed JSON. Key order, whitespace, newline and UTF-8 byte variations classify THIRD even if parsed JSON is equal.
- APPLY/UPDATE and DISABLE write private schema-v2 before-image backups before durable transaction intent. Journal binds backup path and raw SHA. Recovery validates backup bytes/schema, exact template UUID set, template before-images and sidecar raw before/after images before Panel inventory or compensation. Corrupt/missing/mismatched backups are UNKNOWN; no Panel PATCH is attempted.
- Existing sidecar publication uses Linux `renameat2(RENAME_EXCHANGE)`, verifies captured previous inode/raw SHA, fsyncs file and parent directory, and verifies exact published bytes. Absent sidecar publication uses `RENAME_NOREPLACE`. Sidecar removal uses an atomically captured tombstone. No unconditional replace fallback is permitted; unavailable `renameat2` fails closed.
- Raw-byte recovery compensation has durable sidecar intent and verified events. A fresh process can resume after SIGKILL immediately after exchange using the persisted journal and actual file bytes.
- Corrupt lifecycle/journal/backup evidence-write failures fail closed. Existing corrupt state bytes are preserved; diagnostic evidence is adjacent and explicit.
- BEFORE/AFTER/BOTH/THIRD/UNKNOWN classification is exact. BOTH is accepted only when all semantic and raw-byte before/after images are identical. THIRD/UNKNOWN blocks automatic modification.
- DISABLE performs final full-resource GET/read-back after sidecar restore and before COMMIT_INTENT. Late third-party Panel/sidecar changes block OFF and are preserved.

### Fault-injection and subprocess evidence in the checked code/test checkpoint

- Raw-byte tests cover whitespace, key order, newline, UTF-8 differences, PRESENT/ABSENT, exact restore, corrupt backup, concurrent existing-file replacement, concurrent create, file fsync failure, directory fsync failure after publication/exchange, and missing renameat2 with no fallback.
- Sidecar safety covers symlink, hardlink, owner, mode and private parent checks, atomic replacement failure, directory fsync and concurrent modification.
- Real child processes receive SIGKILL with a file-backed Panel mock. Recovery runs in a new interpreter and reloads the durable journal and fixture files; no parent in-memory Panel/lifecycle state is reused.
- APPLY from OFF: SIGKILL after every one of five template PATCHes; exact PATCH_INTENT/PATCH_VERIFIED counts; recovery returns OFF and restores every before-image.
- UPDATE from ACTIVE: SIGKILL after the third template PATCH; fresh recovery restores the prior ACTIVE managed images, not OFF.
- APPLY windows: after PATCH before read-back; after read-back before PATCH_VERIFIED journal update; after raw sidecar publication before fsync/read-back; and after COMMIT_INTENT/archive before ACTIVE checkpoint write.
- DISABLE: SIGKILL after backup before journal; after durable PREPARED journal before first PATCH; after each of five template PATCHes; after raw sidecar restore exchange; after full participant restore/read-back but before durable COMMIT_INTENT; and after COMMIT_INTENT/archive before OFF checkpoint write.
- Repeated preview/recovery, corrupt APPLY and DISABLE backup, corrupt journal, evidence-write failure, third-party raw sidecar drift and late operator edit are explicitly checked.
- The raw same-JSON/different-byte THIRD recovery assertion is included in `f7d306d...` and passed Push #8957; recovery preserves exact third-party bytes, issues no Panel PATCH and leaves the transaction `RECOVERY_REQUIRED`.

### CI evidence

- Push #8953, run `51783834592`, source/test SHA `9f87c678bd3df0f9e9b3e053e201c6078f8a9422`: Fast/static and Integration/filesystem SUCCESS. Includes schema-v2 backups, raw-byte implementation, five-by-five PATCH SIGKILL matrix, UPDATE and terminal/sidecar boundaries.
- Push #8955, run `51784278659`, docs SHA `1251e79e65e5f0b68b49b431fdd63e0478d91992`: both CI jobs SUCCESS.
- Push #8956, run `51784628637`, code/test SHA `296a422fe5a2fbf93a108ba1cbc11d34ac9b3bf8`: Fast/static `160091898153` SUCCESS; Integration/filesystem `160091897872` SUCCESS. This includes the added DISABLE durable-journal-before-first-PATCH and before-COMMIT_INTENT subprocess boundaries.
- Push #8957, run `51784944058`, source/test SHA `f7d306d1dbf6140cc0bc0d5e4fe3b7b28b040475`: Fast/static `160092826790` SUCCESS; Integration/filesystem `160092826406` SUCCESS.
- Push #8958, run `51785112702`, documentation/backlog checkpoint: SUCCESS.
- Push #8959, run `51785254501`, manifest checkpoint `51d283d210a95e0a9b21589aebe79c8639508d62`: Fast/static and Integration/filesystem SUCCESS.
- Push #8960, run `51785539292`, DELIVERY_CONTROL checkpoint `d7634097ec3fde6058bf5a98d5a07fe676ba8cbf`: Fast/static and Integration/filesystem SUCCESS.
- Branch consolidation checkpoint document added at commit `e5eea45ddc08e3d19f2ad85f26774aeeb51f5fa8`; Push #8961 is pending for that documentation-only commit at this update.


Branch/PR disposition and all 13 ref snapshots are recorded in `docs/07_repository_audit/BRANCH_CONSOLIDATION_CHECKPOINT_2026-12-25.md`. It distinguishes KEEP from ARCHIVE CANDIDATE and DELETE CANDIDATE; no branches were deleted or archived.

### Remaining separate gates

1. **Independent Code Review:** pending. The implementation and local CI evidence are ready for review; do not self-certify independent review.
2. **Security Review:** pending.
3. **Runtime Acceptance:** NOT_RUN. No separate disposable Ubuntu Server 24.04 VM was used. Production VPS and live Panel were not touched. Live Panel acceptance remains NOT_RUN and prohibited without permission.
4. **F-05 server-side CAS:** OPEN. Reviewed backend path still provides no demonstrated server-enforced ETag/If-Match/revision predicate/lock; local flock and GET/compare/PATCH are not server-side CAS.
5. **Integration:** not performed. The recovery branch remains isolated and no PR/Canonical/main merge is authorized.
6. **MUP:** NOT READY; do not infer MUP from Client Whitelist CI.

### F-05 source review reference

Reviewed Remnawave backend main snapshot: `6853666801d6d1925b6aec55824106100485777a`. Controller passes PATCH body UUID/name/template fields without revision header; contract schema has no version/revision; service calls findByUUID then update; repository uses Prisma update filtered only by UUID. File snapshots: controller `68e8b492c61923a6e5a1e81ae7a93568022ce6b0`, command `0a7e8eddd647960462b4386a42147fd4c15a29c6`, service `7cf9f07470b46e39c0ffbe940f6209c738a486b5`, repository `c3303ab260b4f7d8d7dc81062fa656dcc31772d9`. Latest public Panel release checked: 3.4.11 (2026-11-14); deployed Panel build was not live-pinned.


## 2026-12-26 — F-02 P1 Sidecar TOCTOU

**Status: PARTIALLY MITIGATED / exact-head acceptance pending.** Root cause:
raw bytes and semantic JSON were read independently, and COMMIT_INTENT
terminalization reused initial inventory. The candidate adds descriptor-backed
single-snapshot classification and fresh full-participant terminal revalidation.
Deterministic tests cover pathname replacement, in-place mutation and same-JSON
raw-byte drift between initial inventory and terminal check.

Residual: privileged independent writers can mutate the file after final
revalidation and before state publication unless all writers obey a shared
enforced lock. Do not mark P1 CLOSED until exact-head CI and concurrency
contract are reviewed and accepted.

## 2026-12-26 — Agent 8 final adversarial verification

**F-02 P1: PARTIALLY MITIGATED — not closed.** Agent 8 added deterministic adversarial scenarios and found two additional snapshot acquisition gaps: an ABSENT Sidecar was accepted without checking its parent privacy, and pathname replacement during JSON parsing was not detected by the earlier pre-parse identity check. Both were fixed in 6dd619417dd33cf5107a502da6fea693e8089081. Run #8975 passed both Fast/static and Integration/filesystem at that source/test SHA and logged the new adversarial block.

The added expected-PRESENT/missing-path regression is in 4557e78eb4c7a8c59e8691ab0dd7c4ed2cf7d63d; Run #8976 is the exact-head CI for that additional test. Run #8974 is intentionally recorded as a reproduction: it failed on the missing-file/private-parent assertion before the fix.

The final concurrency proof is deliberately limited: cooperative lifecycle writers sharing the same state lock are serialized; Sidecar publication/removal has raw-byte compare/exchange; an independent privileged writer is not constrained by flock. The deterministic after-final-revalidation race reproduces both COMMIT_INTENT → ACTIVE and COMMIT_INTENT → OFF finalizing despite a third-party Sidecar replacement before journal archival/state publication. No global terminal CAS exists. Keep this residual as P1; do not call the recovery terminal boundary fully atomic.

Normal APPLY/UPDATE/DISABLE and compensation paths still include some separate raw-byte and semantic Sidecar reads. Their later exact raw-byte CAS prevents blind overwrite at publication, but inconsistent observations can fail closed or produce false drift; they are not claimed as single-snapshot readers. Keep under follow-up review unless a dedicated destructive reproduction proves a separate overwrite path.

- **F-05:** OPEN; Panel PATCH has no demonstrated server-side revision/ETag predicate.
- **Runtime Acceptance:** NOT_RUN; no disposable Ubuntu Server 24.04 VM used.
- **Integration:** BLOCKED pending a clean minimal diff; the remediation branch contains unrelated ancestors.
- **MUP:** NOT READY.

## Agent 8 final source/test gate update — 2026-12-26

The final source/test SHA is 6289ce7ead0fe42a95efe4973bab751f6ba6150f. Run #8984 (51872939164) passed exact-head Fast/static job 160374553305 and Integration/filesystem job 160374553842. The final change adds O_NONBLOCK to the snapshot descriptor flags and a FIFO non-blocking fail-closed regression. Agent 8's acquisition checks also cover parser-time pathname replacement, missing Sidecar under a non-private parent, expected-PRESENT but missing file, corrupt JSON, symlink, hardlink, owner/mode, non-regular objects and duplicate JSON keys.

Run #8974 remains the recorded pre-fix reproduction; #8975 and #8976 verified intermediate fixes. The final #8984 result is the exact current source/test acceptance.

P1 remains PARTIALLY MITIGATED: a privileged writer can replace Sidecar after terminal revalidation and before journal archive/state publication, allowing APPLY recovery to publish ACTIVE and DISABLE recovery to publish OFF against changed bytes. The deterministic test reproduces both. Do not mark the terminal gates PASS.

## 2026-12-26 — Agent 9 terminal-state Sidecar concurrency

**Disposition: terminal-state P1 is closed only within the declared supported-writer trust model; it remains unprotected against arbitrary host root or same-service-UID code deliberately bypassing the protocol.** The previous replaceable .client-whitelist-lifecycle.lock file was not a sufficient terminal barrier. New code uses exclusive flock on pinned private directory inodes containing lifecycle state and the lifecycle Sidecar. The lease is held from before lifecycle work through the final journal archive and ACTIVE/OFF fsync.

All supported in-repository Sidecar writers are routed through enable_or_update, disable, recover_interrupted_lifecycle or their Action Registry wrappers. Low-level Sidecar writers _atomic_private_bytes, _remove_private_file_expected, _restore_sidecar_bytes and _apply_plan are internal helpers in these paths. The old _restore_sidecar helper has no active call site. The generated artifact .manifest.json writer in whitelist/dlc.py is a distinct, journaled provenance pair, not the lifecycle Sidecar.

The lease opens all participating directories first, validates service UID and exact mode 0700, pins their device/inode identity, acquires locks in device/inode order, revalidates the pathnames, and retains descriptors through terminal publication. This avoids stale lock-file inode replacement and avoids lock-order deadlock when callers provide multiple directories in different path orders. Process death releases the lock when the last descriptor closes. The old lock-file pathname is left inert.

**Trust boundary:** unrelated non-root UIDs are excluded by the 0700 directories; supported application writers must use the same service identity, same lifecycle state path and public lifecycle protocol. Root/capability-equivalent administrators and same-UID programs that intentionally bypass the API remain trusted principals. flock is advisory and does not stop them. No claim of absolute root protection is made. If the deployment requires protection from hostile host root, P1 remains OPEN and requires a stronger external administration boundary; no Python filesystem check can remove that capability.

Run #9004 (51876618467) passed exact source/test SHA 88c13a6165a36eb19ffbbd3010416ff88ffa77d4: Fast/static 160386317917 SUCCESS; Integration/filesystem 160386317643 SUCCESS. Fast log contains crash-recovery, Agent 8 adversarial, Agent 9 directory-inode, and Agent 9 multi-directory/SIGKILL lock-release pass markers. Earlier Agent 9 intermediate CI failures were fixed before this accepted SHA: the duplicate decorator was removed, and test fixtures with a custom temporary lifecycle state and absent default Sidecar directory no longer try to inspect a nonexistent system path.

- **F-01/F-03/F-04:** existing rollback/operator-drift/raw-byte drift assertions remain enabled and passed as part of the Fast/static suite.
- **Runtime Acceptance:** NOT_RUN (no disposable Ubuntu Server 24.04 VM with isolated filesystem and mock Panel).
- **F-05:** OPEN; Panel conditional PATCH/ETag remains a separate issue.
- **Canonical/main:** untouched; no merge; PR #70/#83 untouched.

## Final Agent 9 P1 disposition — 2026-12-26

**Terminal-state P1: CLOSED WITHIN THE DECLARED TRUST MODEL.** The supported-writer race is closed by a pinned directory-inode flock spanning the final Sidecar snapshot through terminal journal archive and ACTIVE/OFF state fsync. Both terminal paths are included in deterministic two-process contention tests. The test suite also demonstrates that a same-service-UID writer which intentionally bypasses flock can still mutate the file. That principal is explicitly outside the trust boundary; if root/same-UID bypass is adversarial, P1 remains OPEN.

Exact source/test SHA 793c1dfffe38ca7d8bcbe78bd5747dc84de3ae58 passed Run #9013: Fast/static job 160389601301 SUCCESS and Integration/filesystem job 160389601554 SUCCESS. Fast log contains all Agent 9 directory, terminal-state SIGKILL, file operation matrix and lock-bypass markers.

**F-02:** READY FOR INDEPENDENT REVIEW, not accepted/released. **Runtime Acceptance:** NOT_RUN. **F-05:** OPEN.

## Agent 9 additional pre-publication crash boundary — 2026-12-26

The previously untested SIGKILL interval after Sidecar temp preparation/fsync but before renameat2 publication is now covered. Child process exits via SIGKILL after the staging inode is fully written and fsynced. Fresh-interpreter recovery restores Panel before-images, preserves exact ABSENT live Sidecar state, retains the private backup and orphan stage bytes, and completes OFF only after full read-back. Run #9027 (51878923841) on SHA 466a2d4ea0a616a94bae8d500454ac5c35b5127b passed Fast/static job 160393873205 and Integration/filesystem job 160393872897; the new fast log marker is Agent 9 Sidecar pre-publication temp-stage SIGKILL recovery test passed.

This changes that specific crash row from NOT_RUN to PASS. It does not change the declared root/same-UID bypass trust boundary, the remaining untested pairwise lifecycle orchestration cases, Runtime Acceptance NOT_RUN, or F-05 OPEN.


## Agent 11 F-02 remediation checkpoint — 2026-12-26

- A10-01 — RESOLVED IN CODE / EXECUTED PASS: stable Sidecar pathname-derived resource-lock identity, persistent state-path registry, positional/keyword signature binding, and C-09 absent-parent/different-state-path plus ABSENT-to-PRESENT stability proof.
- A10-02 — RESOLVED IN CODE / EXECUTED PASS: no explicit LOCK_UN, close-only lease cleanup, enforced Python fork-child exit code 125, and C-11 inherited-FD subprocess proof.
- A10-03 — RESOLVED IN CODE / EXECUTED PASS: C-01…C-14 full subprocess matrix and partial-acquisition/exception/cancellation fault injection.
- A10-04 — RESOLVED FOR THIS CHECKPOINT: source/test SHA and exact Push Run #9066/job IDs recorded in manifest and linked documents.
- F-05 — OPEN / OUT OF SCOPE: Panel GET/PATCH remains without proven server-side conditional update/revision CAS.
- Runtime Acceptance — NOT_RUN: disposable Ubuntu Server 24.04 VM not available; production VPS not used.
- Independent Agent 12 review — PENDING.

Exact source/test baseline: `197427741621008d0458e21a98da153989c51dc2`; Push Run #9066 (`51899825228`), Fast/static `160460540404` SUCCESS, Integration/filesystem `160460540516` SUCCESS. This status is READY FOR INDEPENDENT RE-AUDIT only, not ACCEPTED.

## 2026-12-26 — Claude F-02 findings N-1…N-7 and final Agent 11 verification

Exact source/test SHA: 662fe050d98c3ea7c5f445baae428bf3f18e302a. Push Run #9081 (51905195675): Fast/static 160477793002 SUCCESS; Integration/filesystem 160477792532 SUCCESS.

| Finding | Resolution | Evidence | Disposition |
|---|---|---|---|
| N-1 DISABLE timeout after Panel/Sidecar commit | Preserve tx ID before journal removal; terminal state and archive share exact ID. | Timeout after each of five committed Panel PATCHes and after committed Sidecar exchange; exact before-images restored; repeat Recovery NOT_REQUIRED. | CLOSED / PASS |
| N-2 terminal archive retry | Immutable transaction/image/backup comparison with append-only recovery-evidence prefix semantics. | Unit retry/idempotence test and R2 end-to-end crash after durable archive; repeat Recovery succeeds without rewriting archive bytes. | CLOSED / PASS |
| N-3 terminal APPLY state persistence | Build ACTIVE terminal state from copy; keep COMMIT_INTENT journal until terminal persistence; failures retain RECOVERY_REQUIRED + journal. | Pre-write, payload write, file fsync, atomic replace and post-replace directory fsync fault injection; fresh Recovery completes ACTIVE. | CLOSED / PASS |
| N-4 canonical identity | Bidirectional Sidecar→state and state→Sidecar registries, state lock serialization, strict canonical validation and one-way-registry migration. | Concurrent one-winner registration, corruption fail-closed, legacy migration with prior binding and unbound legacy refusal. | CLOSED / PASS |
| N-5 Recovery Sidecar path | Schema-v3 journal contains exact normalized Sidecar path; mismatch rejected before Panel API. | Alternate-path preview and Recovery with zero Panel calls. | CLOSED / PASS |
| N-6 arbitrary directory chmod | Existing state, generic JSON and backup directories retain mode; only newly created directories receive 0700. | Existing 0755 negative fixtures for each path. | CLOSED / PASS |
| N-7 path replacement | Supported second writer remains serialized across rename/recreate by stable resource lock; pre-entry replacement rejected. Direct same-UID bypass remains outside trust model. | C-13, historical R8 supported-writer contention and explicit same-UID bypass trust-boundary regression. | EXECUTED / PASS WITH DECLARED TRUST LIMIT |

A10-01…A10-04 and C-01…C-14 are executed/pass on the same SHA. F-01/F-03/F-04 existing assertions remain enabled. F-05 remains OPEN. Runtime Acceptance remains NOT_RUN. Independent Agent 12 review pending.