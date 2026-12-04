# Аудит веток и план консолидации

**Дата актуализации:** 4 декабря 2026  
**Репозиторий:** `brusvv/server-deployment`  
**Рабочая ветка:** `test/ci-suite-separation`

> Этот документ фиксирует исходный аудит веток и актуальный план безопасной консолидации. Количество refs в первоначальной инвентаризации — исторический снимок. Перед любым cleanup список веток, SHA, PR state и уникальные коммиты необходимо получить заново.

## 1. Цель и принципы

Цель — сократить число активных веток без потери уникальных изменений, согласовать документацию с кодом, выбрать проверенную интеграционную линию и выполнить контролируемую консолидацию.

До выполнения критериев приёмки:

- не сливать ветки автоматически;
- не удалять refs и не переписывать историю;
- не считать наличие теста или его включение в CI доказательством PASS;
- фиксировать результаты только для конкретного commit SHA и окружения;
- отличать автоматизированную часть каскада от ручных операций в eGamesAPI.

## 2. Исходный аудит веток

На момент исходной инвентаризации было обнаружено 15 refs.

**Основная линия:**
- `main`
- `feature/haproxy-port-discovery`
- `feature/http-redirect-selfsteal-website`
- `feature/remnawave-cascade-bridge`
- `feature/remnawave-fingerprint-hardening`
- `feature/backup-restore-integration`
- `docs/structured-documentation`

**Отдельная функция:** `feature/remnawave-user-migration`.

**Backup/Restore:**
- `fix/backup-restore-bootstrap-safety`
- `fix/backup-restore-bootstrap-safety-clean`
- `fix/backup-restore-bootstrap-final`
- `fix/backup-restore-bootstrap-clean-final`

**WARP:**
- `fix/warp-skip-and-redirect-all`
- `test/warp-positive-path`
- `fix/warp-local-panel-api`

Основная ancestry-цепочка подтверждена:

`cae9894` → `feature/haproxy-port-discovery` → `feature/http-redirect-selfsteal-website` → `feature/remnawave-cascade-bridge` → `feature/remnawave-fingerprint-hardening` → `feature/backup-restore-integration` → `docs/structured-documentation`.

WARP и Backup/Restore fix-серии расходятся с основной линией. Их нельзя сливать по названию или суффиксу ветки. User migration — отдельная функциональная ветка на базе каскадной линии.

Перед финальной очисткой необходимо заново получить полный список refs, HEAD SHA, ahead/behind, PR state и уникальные коммиты: первоначальные 15 refs — исторический снимок, а не гарантия текущего числа веток.

## 3. Выводы по группам

### 3.1. Основная feature-линия

Ветки до `feature/backup-restore-integration` являются предками интеграционной линии. Повторно сливать их не нужно, если актуальная ancestry и diff-проверка подтверждают полное включение изменений. Закрытие возможно только после проверки unique commits и PR state.

`feature/backup-restore-integration` остаётся исходным кодовым baseline для текущей документационной линии. Это не означает, что она прошла финальную приёмку.

### 3.2. WARP

Три WARP refs образуют последовательность:

`fix/warp-skip-and-redirect-all` → `test/warp-positive-path` → `fix/warp-local-panel-api`.

Полезные изменения для выборочного переноса:

- безопасный отказ от optional WARP stage, включая ввод на русском/английском и обработку EOF/ошибочного ввода;
- `HTTP_REDIRECT_DOMAINS=all` как единственное значение, с исключением ACME HTTP-01;
- локальный Remnawave Backend API, проверка URL и ограничение forwarded headers loopback-вызовами;
- read-only просмотр структуры Config Profile без вывода секретов.

**Решение:** не сливать WARP-ветку целиком. Переносить небольшими patches вместе с тестами. Успешные старые CI runs подтверждают только тесты тех SHA, но не live Panel API, Cloudflare registration, Xray routing или реальный WARP egress.

### 3.3. Backup/Restore

Четыре fix-ветки расходятся и не образуют последовательность, которую нужно сливать одну за другой.

Текущий baseline функциональнее поздних fix snapshots:

- отдельный `BACKUP_SOURCE_DIR`;
- listing с метаданными и структурным VALID/INVALID;
- команда `validate ARCHIVE`;
- более безопасные tar extraction flags: `--no-same-owner`, `--no-same-permissions`, `--no-overwrite-dir`;
- проверка директорий и архивного файла.

**Решение:** не сливать ни одну backup-fix ветку целиком. Сохранять текущий baseline. Будущие исправления переносить отдельными patches с тестами точных tar flags, symlink и permission behavior.

### 3.4. User migration

Ветка содержит миграционный модуль и библиотеку, но на момент аудита не имела собственных dedicated tests. Есть привязка к PostgreSQL schema и Remnawave API, а частичный Apply не имеет автоматического rollback.

**Решение:** оставить отдельно. До переноса нужны SQL schema fixtures/version detection, mocked API tests, disposable Panel acceptance, fault injection и recovery/reconciliation runbook. Related data (traffic, HWID, node usage, subscription history) не переносить без отдельного дизайна mapping, conflict policy, idempotency и rollback.

### 3.5. main

В `main` были два уникальных коммита после общей точки. Их bootstrap/config behavior уже представлен в текущем integration baseline; README note относится к более старой модели веток.

**Решение:** не вливать старый `main` в feature line ради этих двух коммитов. После утверждения финального integration target рассмотреть fast-forward `main`. Это предложение, а не выполненная операция.

## 4. Документационная сверка

Проверено 40 Markdown-файлов документационной ветки: broken relative links не обнаружены. В `SOURCE_MODULE_INDEX.md` было 52 уникальных пути: 50 присутствовали в baseline, два migration-only пути относились к отдельной ветке. Исправлен корневой README: он должен описывать `feature/backup-restore-integration`, а не устаревшие имена веток.

Проверка ссылок и наличие файлов не заменяют полную проверку утверждений по исходникам. Для каждой функции использовать статусы: `implemented` / `partial-manual` / `planned` / `absent` / `historical` / `needs verification`.

## 5. Тестовая инфраструктура

Создана отдельная ветка `test/ci-suite-separation` на основе `docs/structured-documentation`. Это кандидат для тестовой инфраструктуры, не утверждённая release/integration ветка.

В кандидате:

- CI разделён на `fast-static` и `integration-regression` jobs;
- `tests/shellcheck.sh` сохранён как локальный агрегатор;
- создан `tests/test-manifest.json` и валидатор `tests/validate-test-manifest.py`;
- archive validation объединены в `tests/backup-archive-validation.py`; старый `checks/backup-archive-tests.py` сохранён как compatibility shim;
- PTY orchestration разделён на `tests/orchestration/profiles.py`, `language_selector.py`, `management_menu.py` и `bridge_wizard.py`;
- `tests/installer-orchestration.py` сохранён как единая точка входа;
- `tests/installer-profiles.sh` проверяет stage declarations;
- статические source contracts выделены в `tests/installer-contracts.py`;
- добавлен runtime PTY-тест `tests/installer-system-guard.py`, проверяющий, что отказ от обязательной системной подготовки не запускает `apt-get` и `install`.

### Актуальный inventory

По manifest на последней проверенной точке:

| Показатель | Значение |
|---|---:|
| Тестовых записей | 21 |
| Требований к отсутствующему acceptance coverage | 11 |
| Active | 10 |
| Completed | 8 |
| Needs update | 3 |
| Fast | 8 |
| Integration | 13 |

Lifecycle — классификация зрелости/назначения теста, а не результат последнего запуска. Source-contract проверки остаются статическими. Они не доказывают поведение установщика и не заменяют disposable VM или live acceptance.

## 6. Текущие ограничения доказательств

Последняя проверенная точка до добавления этих двух документов в репозиторий:

- candidate SHA: `482b76af4ec06fa1bf1444328829c29632f84db6`;
- сравнение с `docs/structured-documentation`: 58 commits ahead / 0 behind;
- 23 изменённых файла на момент этого сравнения;
- GitHub API не вернул workflow run или status check для точного SHA;
- более ранние runs для этой ветки завершились `cancelled`;
- локальный clone не состоялся из-за DNS resolution failure для `github.com`;
- полный локальный запуск fast и integration suite не выполнялся;
- для нового Python-теста отдельно проверялся синтаксис через `compile()`, что не заменяет запуск самого теста.

Статус кандидата остаётся **NOT_RUN**, а не PASS/FAIL. После добавления документации HEAD изменится; CI необходимо проверить повторно на новом точном HEAD.

Не подтверждены:

- чистая установка Standard/Extended на disposable Ubuntu;
- реальный трафик Cascade A → B;
- fault injection при Backup/Restore;
- `haproxy -c` и ACME HTTP-01 на поддерживаемой версии;
- live eGamesAPI API compatibility;
- полный MTProxyL installer hand-off;
- WARP Panel API, Cloudflare registration и реальный egress;
- upgrade/re-run/idempotency;
- live fingerprint HTTP headers.

## 7. Актуальный план работ (обновлён 04.12.2026)

Порядок скорректирован по фактическому состоянию candidate и последнему CI run. Работать последовательно; не начинать следующий кодовый перенос до выяснения причины падения текущего fast job.

**P0 — 1. Разобрать и исправить CI на точном HEAD**
- Проверяемая точка: `test/ci-suite-separation`, SHA `7faaee99faed199a9e7ee9be1060bc233ac9a29a`.
- Run [#47250512940](https://github.com/brusvv/server-deployment/actions/runs/47250512940): `Integration and filesystem regressions` — success; `Fast and static regressions` — failure.
- Лог fast job обрывается на `tests/domain-validation.sh`: вложенный Bash пытается source-ить `/home/runner/work/server-deployment/lib/common.sh`, файла по этому пути нет. Найти источник неверного `SD_ROOT`/рабочего пути, исправить тест или его вызов по фактической структуре репозитория и добавить проверку корректного root path.
- После исправления запустить оба CI job на новом точном SHA; проверить полный лог, а не только итоговый статус.
- Не делать новых функциональных переносов до получения результата.

**P0 — 2. Закончить аудит оставшихся веток**
- Полностью сравнить содержимое `test/warp-positive-path` с candidate и обеими WARP fix-ветками.
- Провести полный diff/code review всех трёх оставшихся Backup/Restore fix refs, не ограничиваться ancestry и PR #4.
- Для `fix/warp-local-panel-api` выполнить построчный review всех 22 уникальных коммитов и сопоставить тесты с текущим candidate; не переносить ветку целиком.
- Перепроверить HEAD, ahead/behind, unique commits и PR state непосредственно перед любым решением о консолидации.

**P0 — 3. Усилить автоматизированную проверку установщика**
- Перевести оставшиеся brittle source-text assertions в поведенческие тесты.
- Проверить обязательные/optional stages, отказ, EOF, ошибки и повторный запуск.
- Проверить TTY hand-off для eGamesAPI/MTProxyL и отсутствие секретов в persistent logs.
- Проверить HAProxy backend readiness, candidate validation, reload и rollback.
- Проверить domain validation для SNI/WEB, redirect hostname и sentinel `all`.

**P0 — 4. Реальная установка на disposable Ubuntu**
- Standard: Panel + Node, eGamesAPI, Docker health, Nginx hardening и публичные headers.
- Extended: adapter, MTProxyL, HAProxy, WARP/MASQUE; отдельно фиксировать skip/manual/installed.
- Backup/Restore: create/list/validate/restore, fault injection и recovery.
- Cascade A и B: сначала проверить, что текущие профили дают только host preparation и B-side Panel + Exit; затем отдельным двухузловым стендом проверить реальный A → B bridge, TCP/UDP, routing, firewall и egress.
- Не использовать production VPS. До выделения disposable VM/two-node стенда эти пункты остаются BLOCKED, а не PASS.

**P1 — 5. Выборочный WARP local Panel API**
- После CI green и полного review решить, переносить ли URL validation, loopback-only HTTP/forwarded headers, secure token handling и read-only Config Profile inspection.
- Переносить код и тесты одним небольшим patch; live Remnawave 3.x API acceptance — отдельный критерий.

**P1 — 6. Migration branch**
- Оставить `feature/remnawave-user-migration` изолированной.
- Подготовить API/schema fixtures, duplicate/conflict tests, partial-Apply failure tests, journal recovery и runbook; без них не переносить в installer candidate.

**P2 — 7. Интеграционная линия и cleanup**
- Утвердить точный target SHA после CI и host acceptance.
- Проверить ancestry, unique commits, открытые PR и документацию.
- Только после отдельного согласования решать fast-forward `main`, закрытие PR или удаление refs. До этого refs сохраняются.

**P2 — 8. Финальная документация**
- Обновить README, source index, branch matrix, decision log и installer validation plan по фактическому поведению.
- Приложить точные SHA, CI run IDs, окружения и протоколы VM/two-node acceptance.
- Не маркировать ручные шаги eGamesAPI/Server Routing как автоматизированные.

## 8. Что не делать

- Не merge-ить четыре Backup/Restore ветки по очереди.
- Не merge-ить WARP целиком.
- Не переносить User Migration без API/schema/fault tests.
- Не считать CI старых SHA доказательством текущего кандидата.
- Не удалять refs до проверки уникальных коммитов.
- Не fast-forward `main` до финального target review и acceptance.
- Не объявлять каскад полностью автоматизированным, пока ручные операции eGamesAPI остаются частью процесса.

## 9. Статус на 04.12.2026

**Выполнено:**
- первичная инвентаризация и ancestry audit 15 исходных refs;
- аудит WARP, Backup/Restore fix family, User Migration и `main`;
- документационная сверка и исправление README;
- разделение CI, manifest, archive test consolidation;
- разделение PTY orchestration и source-contract suite;
- исправление PTY newline в language selector и management menu;
- добавление runtime guard-теста отказа от обязательной системной подготовки;
- обновление branch consolidation plan, decision log и documentation audit.

**В процессе:**
- получение CI результата для точного candidate HEAD;
- перевод оставшихся source-level contracts в поведенческие тесты;
- подготовка disposable VM и two-node acceptance.

**Не начиналось:**
- selective WARP port;
- merge в `main`;
- удаление веток;
- финальная release acceptance.

Ни одна исходная feature/fix ветка не была слита или удалена в рамках этого обновления.

## 10. Ссылки

- [Candidate branch](https://github.com/brusvv/server-deployment/tree/test/ci-suite-separation)
- [CI workflow](https://github.com/brusvv/server-deployment/blob/test/ci-suite-separation/.github/workflows/ci.yml)
- [Test catalog](https://github.com/brusvv/server-deployment/blob/test/ci-suite-separation/docs/05_quality/TEST_CATALOG.md)
- [Machine-readable test manifest](https://github.com/brusvv/server-deployment/blob/test/ci-suite-separation/tests/test-manifest.json)
- [Branch consolidation plan](https://github.com/brusvv/server-deployment/blob/test/ci-suite-separation/docs/06_history/BRANCH_CONSOLIDATION_PLAN.md)
- [Branch audit](https://github.com/brusvv/server-deployment/blob/test/ci-suite-separation/docs/06_history/DOCUMENTATION_AUDIT.md)
- [Decision log](https://github.com/brusvv/server-deployment/blob/test/ci-suite-separation/docs/06_history/DECISION_LOG.md)
- [Test infrastructure follow-up](TEST_INFRASTRUCTURE_FOLLOWUP_2026-12-04.md)

---
*История веток и CI в разделах выше отражает результаты исходного аудита и последующих проверок на указанных SHA. Она не заменяет повторную проверку refs и CI перед merge/cleanup.*


## 11. Первый успешный CI-кандидат (2026-12-04)

GitHub Actions run [#47247894476](https://github.com/brusvv/server-deployment/actions/runs/47247894476) завершился успешно на точном SHA `4b26a1fcc07bf49058160f557dad8a18fa6fe50a`:

- `Fast and static regressions`: success;
- `Integration and filesystem regressions`: success.

Перед успешным запуском run #47247647323 выявил две проблемы тестовой инфраструктуры. Исправлено:
- `require_order()` в `tests/installer-contracts.py`: поиск фрагментов теперь последовательный, поэтому повторяющийся `exit 10` не приводит к ложному падению HAProxy contract;
- `tests/backup-restore-safety.sh`: запись последующих конфигурационных fixtures выполняется через privileged helper, поскольку restore корректно восстанавливает root ownership.

В успешном integration log видны прохождение PTY orchestration и `installer-system-guard.py`, eGamesAPI adapters, Nginx/container checks, logging, MTProxyL guard, Backup/Restore create/list/restore safety и bootstrap refresh. Fast log подтверждает ShellCheck, manifest validation (21 tests / 11 required coverage items), archive validation, port/domain/cascade tests, installer source contracts и WARP/MASQUE unit tests.

Manifest фиксирует `PASS` только для SHA `4b26a1fcc07bf49058160f557dad8a18fa6fe50a`. Это не означает PASS для последующих documentation-only commits и не заменяет disposable Ubuntu, two-node Cascade, live API, real egress или production acceptance.

Кандидат остаётся отдельной test-infrastructure веткой. Merge в `main`, selective WARP port и удаление refs не выполнялись.


## 12. Повторный CI на документально обновлённом candidate (2026-12-04)

После добавления двух документов аудита, индексации их в `docs/06_history/README.md` и обновления журнала решений GitHub Actions run [#47248040304](https://github.com/brusvv/server-deployment/actions/runs/47248040304) завершился **success** на SHA `c63ff3c95f2406ba8d2d544458315b3427866b90`.

- Fast and static regressions — success.
- Integration and filesystem regressions — success.
- Сравнение с `docs/structured-documentation` на этой точке: 69 commits ahead / 0 behind, 27 changed files.
- Manifest фиксирует PASS для exact SHA `c63ff3c95f2406ba8d2d544458315b3427866b90`.

Таким образом, оба CI jobs успешно прошли не только на кодовом candidate `4b26a1f`, но и повторно после добавления документов и индексирования. Это подтверждает CI candidate на SHA `c63ff3c`; VM/two-node/live acceptance остаётся отдельным незакрытым этапом.

Никакие feature refs не перемещались, merge в `main` и удаление веток не выполнялись.

## 13. Повторная проверка PR и selective WARP port (04.12.2026)

### Backup/Restore PR disposition

Сравнение candidate `test/ci-suite-separation` с refs GitHub:

- `feature/backup-restore-integration`: HEAD является предком candidate; candidate на 152 коммита впереди, ветка не имеет unique commits относительно candidate. Открытый PR #5 не требует повторного переноса.
- `fix/backup-restore-bootstrap-clean-final`: общий предок `9f6aeec1756aa239427abaa2b11acac3c4e36dff`; fix-ветка имеет 12 уникальных коммитов, candidate — 244. PR #4 открыт, mergeable=false на момент проверки.
- Сравнение файлов показало, что PR #4 содержит более ранний backup module/manager snapshot. Candidate сохраняет дополнительные меры: отдельный `BACKUP_SOURCE_DIR`, проверки output и browse каталогов, отказ от symlink-каталогов, более полный archive inventory/validation, безопасные extraction flags `--no-same-owner --no-same-permissions --no-overwrite-dir` и расширенные тесты. Повторно переносить эти старые версии не следует.

**Решение:** PR #5 уже представлен в ancestry candidate; PR #4 не вливать целиком. Не закрывать оба PR автоматически: состояние PR не менялось, закрытие/cleanup остаётся отдельным действием после финального target approval.

### WARP selective port: catch-all HTTP redirect

Из `fix/warp-skip-and-redirect-all` перенесён только функциональный блок `HTTP_REDIRECT_DOMAINS=all`, без merge ветки. Изменены:

- `lib/domain-validation.sh`: разрешает `all` только как единственное значение redirect list; SNI/WEB по-прежнему требуют hostname.
- `modules/00-preflight.sh`: передаёт allow-all только валидатору redirect allowlist.
- `checks/domains.sh`: не пытается разрешать sentinel `all` через DNS.
- `lib/haproxy_config.py`: генерирует catch-all redirect для всех Host, но сохраняет исключение ACME HTTP-01.
- `tests/domain-validation.sh` и `tests/port-discovery.sh`: добавлены проверки sole-value, mixed-value rejection, SNI rejection, DNS skip, catch-all HAProxy rule и ACME backend.
- `config/domains.env.example`, README и installer validation plan документируют политику.

Это выборочный перенос трёх-коммитной ветки. Остальные её изменения не считаются перенесёнными автоматически. Следующий шаг — дождаться exact-HEAD CI и проверить логи; затем отдельно решать local Panel API/Config Profile inspection из `fix/warp-local-panel-api`.

### User Migration disposition

`feature/remnawave-user-migration` имеет 23 unique commits относительно общего предка candidate. Код выполняет предварительную валидацию пользователей, squad mapping, duplicate checks и reconciliation целевых пользователей до первого POST; токен передаётся через защищённый временный curl config, журнал ограничен правами 0700/0600.

Но Apply может завершиться частично: созданные записи остаются на целевой панели, автоматического rollback нет. При ошибке API или журнала скрипт останавливается и сообщает partial migration. Read-only related-data audit не мигрирует связанные таблицы. Отдельных migration tests и live API/schema acceptance в ветке не обнаружено.

**Решение:** не переносить migration в installer candidate до появления API fixtures, тестов partial failure/journal recovery, versioned schema fixtures и документированного восстановления после частичного Apply.

### Остальные ancestry результаты

На момент сравнения `feature/haproxy-port-discovery`, `feature/http-redirect-selfsteal-website` и `feature/remnawave-cascade-bridge` были предками candidate. `fix/warp-skip-and-redirect-all` имеет 3 unique commits; `fix/warp-local-panel-api` — 22 unique commits; `feature/remnawave-user-migration` — 23 unique commits. WARP local API и migration остаются разными блоками и не должны переноситься одним merge.


## 14. Матрица проверки веток (актуально на 04.12.2026)

Матрица основана на свежем списке refs GitHub (16 веток) и выполненном сравнении ancestry/diff. Статусы описывают глубину аудита ветки, а не качество кода и не runtime acceptance.

| Ветка | Статус проверки | Что именно проверено / что осталось |
|---|---|---|
| `main` | Частично проверена | Сравнены уникальные коммиты и их смысл относительно integration line; полный повторный code review не проводился. |
| `docs/structured-documentation` | Проверена как документационная база | Проверены 40 Markdown-файлов, относительные ссылки и source index; runtime-код не является предметом отдельной проверки этой ветки. |
| `feature/haproxy-port-discovery` | Проверена по ancestry | Подтверждено, что ветка — предок candidate; повторный построчный аудит всей истории не выполнялся. |
| `feature/http-redirect-selfsteal-website` | Проверена по ancestry | Подтверждено включение в candidate ancestry; отдельная повторная runtime-проверка не проводилась. |
| `feature/remnawave-cascade-bridge` | Проверена по ancestry и функциональному контексту | Проверена ancestry и описаны ручные/автоматические границы каскада; реальная двухузловая приёмка не проводилась. |
| `feature/remnawave-fingerprint-hardening` | Проверена как baseline | Проверялись связанные installer/fingerprint изменения и документация; live HTTP header acceptance отсутствует. |
| `feature/backup-restore-integration` | Проверена как backup baseline | Текущая реализация сравнивалась с PR #4; disposable filesystem/fault-injection acceptance отсутствует. |
| `feature/remnawave-user-migration` | Частично проверена | Изучены основные сценарии, credential/journal handling и риски partial Apply; полный построчный аудит и API/schema tests не выполнены. |
| `fix/backup-restore-bootstrap-safety` | Не проверена по коду | Присутствует в инвентаризации; требуется сравнение unique commits и файлов с candidate. |
| `fix/backup-restore-bootstrap-safety-clean` | Не проверена по коду | Присутствует в инвентаризации; требуется сравнение unique commits и файлов с candidate. |
| `fix/backup-restore-bootstrap-final` | Не проверена по коду | Присутствует в инвентаризации; требуется сравнение unique commits и файлов с candidate. |
| `fix/backup-restore-bootstrap-clean-final` | Частично проверена | Сравнены 12 unique commits, PR #4 и ключевые backup files; полный review всех уникальных изменений ещё нужен. |
| `fix/warp-skip-and-redirect-all` | Проверена частично; один блок перенесён | Изучен и перенесён catch-all redirect с тестами. Остальные изменения ветки не считаются перенесёнными/проверенными автоматически. |
| `test/warp-positive-path` | Не проверена | Требуется сравнить уникальные изменения и тестовые сценарии с обеими WARP fix-ветками и candidate. |
| `fix/warp-local-panel-api` | Частично проверена | Предварительно изучены URL validation, loopback policy, token handling и Config Profile inspection; полный review 22 unique commits и совместимости с candidate не завершён. |
| `test/ci-suite-separation` | Проверена по тестовой инфраструктуре, CI не green | Изучены изменения CI, manifest, PTY orchestration, backup tests и selective WARP port. На SHA `7faaee99faed199a9e7ee9be1060bc233ac9a29a` integration job PASS, fast job FAIL; причина зафиксирована в плане работ. |

**Сводка:** 16 refs инвентаризированы. Полноценный построчный review каждой ветки ещё не завершён. Три Backup/Restore safety/final ветки и `test/warp-positive-path` остаются без проверки содержимого; несколько ancestry-веток проверены только на включение в candidate. Ни один из этих статусов не является разрешением на merge или удаление.

**Свежие refs:** список получен из GitHub API 04.12.2026. HEAD SHA каждого ref сохранён в ответе инвентаризации, но перед следующими решениями необходимо обновить snapshot, так как refs могут измениться.

