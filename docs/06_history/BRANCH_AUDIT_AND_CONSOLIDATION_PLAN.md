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

Порядок скорректирован по результатам CI и выборочного переноса WARP. Не выполнять следующий функциональный перенос, пока текущий candidate не имеет подтверждённого CI на точном HEAD.

**P0 — 1. CI на точном HEAD — выполнено для текущей точки**
- Candidate: `test/ci-suite-separation`, SHA `88102e800fab3e3d4a5a86e2b8974afebef10abe`.
- Run [#47257401147](https://github.com/brusvv/server-deployment/actions/runs/47257401147): `Fast and static regressions` — success; `Integration and filesystem regressions` — success.
- Предыдущее падение на SHA `7faaee99` было вызвано неверно экранированными shell expansions в `tests/domain-validation.sh`; исправлено в коммите `fb811260`.
- WARP safe opt-in, local Panel API, Config Profile inspection и обновлённые audit/plan docs включены в этот SHA.
- При следующих изменениях проверять новый точный HEAD; успех run #47257401147 не переносится на будущие SHA.

**P0 — 2. Завершить аудит веток**
- Истории четырёх Backup/Restore refs проверены по unique commit subjects и substantive diff-группам; candidate содержит наиболее полный функциональный набор. Не переносить старые реализации целиком. Перед окончательным disposition повторно проверить PR state и точные refs.
- Для `fix/warp-local-panel-api` оставить отдельный environment-specific HAProxy VM audit документ; при необходимости адаптировать только общие, воспроизводимые выводы.
- Перед любым cleanup повторно получить HEAD, ahead/behind, unique commits и PR state.

**P0 — 3. Реальная установка на disposable Ubuntu**
- Standard: Panel + Node, eGamesAPI, Docker health, Nginx hardening и публичные headers.
- Extended: adapter, MTProxyL, HAProxy, WARP/MASQUE; отдельно фиксировать skip/manual/installed.
- Backup/Restore: create/list/validate/restore, fault injection и recovery.
- Cascade A и B: подтвердить фактическую границу host preparation/B-side Panel + Exit, затем отдельным двухузловым стендом проверить A → B, TCP/UDP, routing, firewall и egress.
- Не использовать production VPS. Без disposable VM/two-node стенда эти пункты остаются BLOCKED.

**P0 — 4. Усилить автоматизированную проверку установщика**
- Перевести оставшиеся brittle source-text assertions в поведенческие тесты.
- Проверить обязательные/optional stages, отказ, EOF, ошибки и повторный запуск.
- Проверить TTY hand-off для eGamesAPI/MTProxyL и отсутствие секретов в persistent logs.
- Проверить HAProxy backend readiness, candidate validation, reload и rollback.
- Проверить domain validation для SNI/WEB, redirect hostname и sentinel `all`.

**P1 — 5. WARP local Panel API — выборочный перенос выполнен**
- Перенесены loopback/HTTPS URL policy, запрет credentials/path/query/fragment, forwarded headers только для loopback, безопасное хранение токена и read-only Config Profile inspection.
- Добавлены unit tests и документация; CI green на SHA `69a1650`.
- Осталась live acceptance на disposable Remnawave 3.x Panel: local Backend API, remote HTTPS proxy, чтение Config Profiles, отказ несовместимого API и проверка отсутствия изменений при read-only inspect.

**P1 — 6. Migration branch**
- Оставить `feature/remnawave-user-migration` изолированной. Не переносить её `manage.sh`: он заменяет существующий интерфейс и не интегрирован в текущий multilingual `installer/manage.sh`.
- Fixture-backed API tests теперь добавлены на отдельной ветке и проходят CI: dry-run, partial Apply, reconciliation/retry, conflict, missing squad и journal permissions. До интеграции всё ещё нужны pinned/versioned schema fixtures с реальной версией Remnawave, timestamp/numeric-bound matrix, concurrency guard и live Panel acceptance.
- Адаптировать entrypoint к текущему manager и языковым каталогам, добавить PTY tests. Related-data transfer не реализовывать без отдельной схемы ID remapping и тестов.
- Только после этих шагов провести live API acceptance на disposable Panels; частичный Apply остаётся необратимым и должен быть явно отражён в UX/runbook.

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

`feature/remnawave-user-migration` сейчас имеет 34 unique commits относительно общего предка candidate (405 commits behind candidate). Код выполняет предварительную валидацию пользователей, squad mapping, duplicate checks и reconciliation целевых пользователей до первого POST; токен передаётся через защищённый временный curl config, журнал ограничен правами 0700/0600.

На ветке добавлены API fixture tests и отдельный CI workflow. Они покрывают dry-run, partial Apply, reconciliation/retry, conflict, missing squad и права/очистку временных файлов. Во время тестирования исправлена jq scope ошибка в exact reconciliation helper.

Ограничения сохраняются: Apply может завершиться частично, созданные записи не откатываются автоматически; related-data audit не переносит traffic, HWID, node usage или subscription history. Live API/schema acceptance отсутствует.

**Решение:** не переносить migration в installer candidate целиком. Сначала адаптировать только проверенные части к современному manager, закрепить versioned upstream API/schema contract, concurrency behavior и live disposable-Panel acceptance.

### Остальные ancestry результаты

На момент сравнения `feature/haproxy-port-discovery`, `feature/http-redirect-selfsteal-website` и `feature/remnawave-cascade-bridge` были предками candidate. `fix/warp-skip-and-redirect-all` имеет 3 unique commits; `fix/warp-local-panel-api` — 22 unique commits; `feature/remnawave-user-migration` — 23 unique commits. WARP local API и migration остаются разными блоками и не должны переноситься одним merge.


## 14. Матрица проверки веток (актуально на 04.12.2026)

Матрица основана на свежем списке refs GitHub (16 веток) и выполненном сравнении ancestry/diff. Статусы описывают глубину аудита ветки, а не качество кода и не runtime acceptance.

| Ветка | Статус проверки | Что именно проверено / что осталось |
|---|---|---|
| `main` | Два unique commits проверены | `Fix stdin bootstrap and export loaded config` и README clarification сопоставлены с candidate: runtime-код уже присутствует. Полезное описание stdin bootstrap и exported config ported в candidate README; уточнение про default `main` сохранено с учётом выбора `SD_GIT_REF`. |
| `docs/structured-documentation` | Проверена как документационная база | Проверены 40 Markdown-файлов, относительные ссылки и source index; runtime-код не является предметом отдельной проверки этой ветки. |
| `feature/haproxy-port-discovery` | Проверена по ancestry | Подтверждено, что ветка — предок candidate; повторный построчный аудит всей истории не выполнялся. |
| `feature/http-redirect-selfsteal-website` | Проверена по ancestry | Подтверждено включение в candidate ancestry; отдельная повторная runtime-проверка не проводилась. |
| `feature/remnawave-cascade-bridge` | Проверена по ancestry и функциональному контексту | Проверена ancestry и описаны ручные/автоматические границы каскада; реальная двухузловая приёмка не проводилась. |
| `feature/remnawave-fingerprint-hardening` | Проверена как baseline | Проверялись связанные installer/fingerprint изменения и документация; live HTTP header acceptance отсутствует. |
| `feature/backup-restore-integration` | Проверена как backup baseline | Текущая реализация сравнивалась с PR #4; disposable filesystem/fault-injection acceptance отсутствует. |
| `feature/remnawave-user-migration` | Fixture-backed API tests PASS; production acceptance не пройдена | 34 unique commits относительно candidate common base. Проверены library, module, README/guide, preflight, payload mapping, squad mapping, dry-run/apply, journal и read-only related audit. Добавлены API fixtures для partial Apply/retry, conflict, missing squad и journal security; workflow #47265781173 PASS на SHA `9cbbb9b1d4aa87f1e8ab423572aa0bd6f8eaf1b2`. Live API/schema acceptance и manager integration ещё нужны; legacy `manage.sh` не переносить. |
| `fix/backup-restore-bootstrap-safety` | История и функциональные diff-группы проверены | Просмотрены все 39 unique commit subjects и substantive diff groups: archive validator, create/restore, race window, bootstrap refresh, manager, test/CI additions. Candidate функционально новее; уникального поведения для переноса не выявлено. Не выполнялся буквальный построчный review каждого повторяющегося documentation/test commit. |
| `fix/backup-restore-bootstrap-safety-clean` | История и функциональные diff-группы проверены | Просмотрены 14 unique commit subjects и substantive diffs по privileged modes, destination symlink и acceptance tests; эти защиты есть в candidate. Перенос не требуется. |
| `fix/backup-restore-bootstrap-final` | История и функциональные diff-группы проверены | Просмотрены 24 unique commit subjects и substantive diffs по root/nested destinations, symlinked backup destination, recovery messaging, deduplication и tests/docs; candidate содержит соответствующие меры и более полный restore flow. |
| `fix/backup-restore-bootstrap-clean-final` | История и функциональные diff-группы проверены | Просмотрены 12 unique commit subjects и substantive diffs по финальному backup/bootstrap hardening и mismatch/divergence tests. Candidate содержит более полный manager, separate `BACKUP_SOURCE_DIR`, regular-file archive guard, archive-created/destination symlink checks и безопасные tar flags. |
| `fix/warp-skip-and-redirect-all` | Проверена по функциональным изменениям | Изучены redirect `all` и безопасная обработка optional WARP prompt; оба блока выборочно перенесены с тестами. Ветка целиком не сливалась. |
| `test/warp-positive-path` | Проверена; полезные изменения перенесены выборочно | Изучены 4 unique commits: общие WARP изменения и отдельный affirmative opt-in test. В candidate перенесены безопасный prompt и mocked tests для yes/no, EOF/Unicode error и invalid input. |
| `fix/warp-local-panel-api` | Частично проверена; основной API-блок перенесён | Проверены URL validation, loopback policy, forwarded headers, 0600 token storage и secret-safe Config Profile inspection. Код, tests, env example, README и validation plan выборочно перенесены. Не перенесён environment-specific `docs/haproxy-single-node-audit.md`; полный review 22 unique commits не завершён. |
| `test/ci-suite-separation` | Проверена по тестовой инфраструктуре; CI green | Изучены CI, manifest, PTY orchestration, backup tests, WARP ports, MTProxyL/eGamesAPI TTY hand-off и HAProxy backend readiness/stage readiness. На SHA `91db2bb5c702cd4e08e600bbfef57451627210c4` оба CI job завершились success (run #47259780906). |

**Сводка:** исходная инвентаризация охватывала 16 refs. Backup/Restore family и User Migration изучены по истории unique commits и ключевым функциональным diff. Для User Migration теперь есть fixture-backed API regression на отдельной feature-ветке, но нет live API/schema acceptance. `fix/warp-local-panel-api` и WARP positive path изучены по основной реализации и selective port. Несколько ancestry-веток проверены только на включение в candidate, а не построчно. Ни один из этих статусов не является разрешением на merge или удаление.

**Свежие refs:** список получен из GitHub API 04.12.2026. HEAD SHA каждого ref сохранён в ответе инвентаризации, но перед следующими решениями необходимо обновить snapshot, так как refs могут измениться.



## 15. Дополнение к матрице: WARP/Backup review и CI (04.12.2026)

### WARP

- Из `test/warp-positive-path` выборочно перенесены safe opt-in flow и tests: English/Russian yes/no, retry invalid input, EOF/Unicode decode safe skip, affirmative path с замоканным `enable_flow`.
- Из `fix/warp-local-panel-api` перенесены `is_loopback_host`, `normalize_panel_url`, `panel_headers`, обновлённые `panel_call`/`configure_panel`, read-only `inspect_profile`, пункт меню и тесты. Конфиг по умолчанию использует `http://127.0.0.1:3000`; remote Panel требует HTTPS. Forwarded headers добавляются только для loopback. Тесты проверяют отсутствие secret fields в выводе inspect и права 0600 на сохранённом credential file.
- Не переносился файл `docs/haproxy-single-node-audit.md`: это подробный snapshot конкретной тестовой VM от 26.11.2026, а не универсальная инструкция. Его можно отдельно архивировать/адаптировать после сверки с актуальным состоянием проекта.

### Backup/Restore branch family

- Сверены ключевые файлы всех четырёх backup fix refs с candidate: archive validator, backup stage, manager, safety tests и bootstrap tests; для старшей safety-ветки дополнительно сверены adapters, ports и logging tests.
- В текущем candidate уже присутствуют защита от записи внутрь archive-created symlink, проверка существующего archive как regular non-symlink file, проверка symlink в destination parents, отдельный `BACKUP_SOURCE_DIR`, CLI validate и extraction flags `--no-same-owner --no-same-permissions --no-overwrite-dir`.
- В сравниваемых backup fix snapshots не обнаружено более полного набора, который следовало бы переносить целиком. Старые backup implementations не заменяют текущую.
- Это focused file review, не полный line-by-line audit каждого unique commit; ветки остаются сохранены.

### Exact-HEAD CI

Run [#47256832793](https://github.com/brusvv/server-deployment/actions/runs/47256832793) на SHA `69a165013a2ea3caba4bbce39687660d2c00dd9e` завершился success:
- Fast and static regressions — success.
- Integration and filesystem regressions — success.

Логи подтверждают выполнение WARP MASQUE unit tests, unified backup archive validation, domain validation, HAProxy discovery, installer PTY orchestration, system decline guard, eGamesAPI adapters, Nginx hardening, container audit, logging, MTProxyL guard, backup create/restore и bootstrap refresh tests. Это не live Panel API, disposable VPS или two-node cascade acceptance.


## 16. Углублённый Backup/Restore и User Migration review (04.12.2026)

### Backup/Restore family — focused review завершён, полный commit review открыт

Сравнение актуального candidate с четырьмя refs:

| Ref | Unique commits относительно candidate | Вывод focused review |
|---|---:|---|
| `fix/backup-restore-bootstrap-safety` | 39 | Candidate содержит более поздний backup stage, archive validator, bootstrap tests и более полный integration surface. Старый manager не соответствует современной структуре. |
| `fix/backup-restore-bootstrap-safety-clean` | 14 | Те же ранние backup/bootstrap implementations; candidate содержит дополнительную валидацию и разнесённые источники/назначения архивов. |
| `fix/backup-restore-bootstrap-final` | 24 | Ветка содержит более поздние тексты и тесты в сравнении с safety-clean, но candidate всё равно имеет более полный backup/restore contract. |
| `fix/backup-restore-bootstrap-clean-final` | 12 | Самая близкая финальная реализация. Её archive-created symlink ancestor check есть и в candidate; переносить этот блок повторно не нужно. |

Подтверждённые отличия candidate:
- `manage.sh` — тонкий compatibility entrypoint в `installer/manage.sh`; современное меню включает backup create/list/restore, выбор архива, предварительную валидацию, WARP, cascade audit, bridge и validation. Legacy `manage.sh` из backup fix refs не заменяет его без регрессии функций.
- `modules/07-backup.sh` разделяет проверку каталогов и архива, поддерживает отдельный `BACKUP_SOURCE_DIR`, CLI validate и более полный restore flow. Старые snapshots содержат упрощённый `validate_backup_directory`.
- `lib/backup_archive.py` в candidate дополнительно проверяет, что входной архив — regular non-symlink file; CLI перехватывает `OSError`/tar errors. В обеих версиях есть path traversal, hardlink, symlink target, special mode, archive-created symlink ancestor и destination symlink checks.
- Candidate restore использует безопасные tar extraction flags `--no-same-owner --no-same-permissions --no-overwrite-dir`; старый финальный snapshot извлекает через обычный `tar -xzf`.
- Candidate safety tests расширены проверками root-owned config fixture, backup output/source separation и дополнительными архивными сценариями.

Решение: не cherry-pick/merge backup fix refs целиком. Завершить оставшийся review unique commits по commit subjects и только при обнаружении конкретного пропущенного поведения создавать отдельный regression test/patch. Все refs оставить.

### User Migration — code review и ограничения

Изучены `lib/remnawave-users.sh` (479 строк), `modules/09-remnawave-user-migration.sh`, `manage.sh` и `docs/remnawave-user-migration.md` на branch `feature/remnawave-user-migration`.

Положительные механизмы, подтверждённые кодом:
- target URL ограничен HTTPS hostname/port; token вводится скрыто через `/dev/tty`, ограничен безопасным алфавитом и передаётся curl через временный config в каталоге 0700/файле 0600; shell variable очищается, временный каталог удаляется trap.
- Сначала экспортируются и валидируются все исходные пользователи; Internal Squads сопоставляются по точному имени. Есть проверки username/tag, source ID, обязательного expireAt/short UUID, безопасных numeric ranges и длины Trojan/SS passwords.
- Проверяются дубликаты username, short UUID и VLESS UUID. Перед записью сверяется существующий target username по полям CreateUser и squad membership; если данные отличаются, процесс останавливается. При отсутствии username отдельно проверяется short UUID collision.
- Dry-run не делает POST и не создаёт journal. Apply требует явного `yes`; JSONL journal использует каталог 0700 и файл 0600, не содержит API token или протокольные credentials. При повторном запуске уже созданные записи могут быть reconciled по точному совпадению полей.
- Related-data audit выполняет read-only запросы и выводит агрегаты, не выводя значения IP/HWID. Он не переносит related tables.

Ограничения/риски, которые не следует скрывать:
- Apply не транзакционный и не откатывает уже созданные записи при последующем API/journal failure. Код корректно останавливается и оставляет журнал/частичный результат для ручной сверки; это не rollback.
- Нет отдельного lock от двух одновременных запусков. Перед live acceptance нужен concurrency test и, вероятно, lock на target host/journal.
- На отдельной migration-ветке теперь есть dedicated fixture suite, но он пока использует контролируемый API mock, а не pinned schema snapshot живой версии Panel. Timestamp parsing/serialization, numeric bounds и API version drift требуют дополнительных versioned fixtures и compatibility tests.
- Проверка source duplicate IDs охватывает username/shortUuid/vlessUuid; уникальность Trojan/SS credential fields должна быть сверена с реальными API/DB constraints и зафиксирована в fixtures.
- Ветка добавляет свой legacy `manage.sh`, который перезаписывает структуру текущего manager. В candidate используется `installer/manage.sh` с языковым меню; миграцию надо интегрировать отдельным пунктом и переводами, а не заменять файл целиком.
- Related-data audit проверяет соответствия пользователей и нод и orphan counts, но перенос связанных таблиц (traffic, HWID, node usage, subscription history) не реализован. Для этого требуется отдельный ID remapping design.

Решение: оставить ветку отдельно. Fixture-backed поведенческие тесты добавлены и проходят CI; следующий шаг — versioned API/schema fixtures и concurrency/fault tests, затем адаптация manager integration. Не объявлять migration ready for production.

### Текущий CI evidence

Run [#47258661307](https://github.com/brusvv/server-deployment/actions/runs/47258661307) завершился success на SHA `21e1716f97c1db303f4ea148ece41b8ef6cf9690`: оба job (fast/static и integration/filesystem) — success. В integration log подтверждён вывод `MTProxyL TTY hand-off behavioral tests passed.` Этот результат подтверждает CI/PTY regression, но не live migration API, disposable Ubuntu или two-node acceptance.


## 17. MTProxyL/eGamesAPI controlling TTY guard (04.12.2026)

### Проблема

Старое условие `[[ -r /dev/tty && -w /dev/tty ]]` проверяло доступность device node по правам, но не факт наличия controlling terminal. В headless процессе проверка могла пройти, после чего redirection `> /dev/tty` завершался ошибкой. Это создавало ложное обещание безопасного hand-off и не давало точного отказа до запуска внешнего установщика.

### Исправление

В `modules/02-remnawave.sh` и `modules/04-mtproxyl.sh` проверка заменена на реальную попытку открыть `/dev/tty` в subshell до запуска внешнего процесса. При отсутствии controlling TTY стадия завершает работу с явным отказом; внешний installer не запускается. Вывод внешнего установщика по-прежнему направляется напрямую в TTY, а не в persistent run log.

### Поведенческая регрессия

Добавлены `tests/mtproxyl-tty-handoff.py` и `tests/egamesapi-tty-handoff.py`, включены в integration suite. Они запускают реальные MTProxyL/eGamesAPI stages с fake installers и fake Git/Docker/check commands:
- в PTY fake installer подтверждает, что stdout является TTY, и маркер появляется в PTY transcript;
- без controlling TTY стадия завершается ошибкой до создания marker-файла — fake installer не исполняется.

Это не запускает upstream MTProxyL/eGamesAPI installers и не выполняет сетевых/системных изменений. Fake Git для eGamesAPI дополнительно проверяет, что stage запрашивает закреплённый commit SHA. Две проверки заменили прежние source-text assertions о прямом перенаправлении stdout в `/dev/tty`.

CI run [#47258661307](https://github.com/brusvv/server-deployment/actions/runs/47258661307) на exact SHA `21e1716f97c1db303f4ea148ece41b8ef6cf9690`: fast/static — success; integration/filesystem — success. Integration log содержит явное подтверждение MTProxyL PTY test.


## 18. Состояние TTY behavioral tests после eGamesAPI покрытия

`tests/installer-contracts.py` больше не проверяет TTY hand-off через grep по строке перенаправления. Вместо этого оба внешних installer hand-off исполняются в PTY tests с fake upstream components. Это повышает доказательность по сравнению с source assertions, но не заменяет запуск реальных upstream installers на disposable Ubuntu.

Exact-HEAD CI [#47259205501](https://github.com/brusvv/server-deployment/actions/runs/47259205501) на SHA `abe31c776a95ac5aaa50b8b33ef7a689608bba47`: оба job success.


## 19. HAProxy backend readiness helper regression

Добавлен `tests/haproxy-backend-readiness.sh` в integration suite. Он запускает реальную `check_backend_listener` функцию из `lib/port-discovery.sh` и подменяет только вывод `ss`. Проверяются IPv4 loopback, IPv6 loopback, wildcard bind, правильный process hint, отказ при неверном процессе, host/port mismatch и отсутствующий listener.

Лог run [#47259205501](https://github.com/brusvv/server-deployment/actions/runs/47259205501) содержит `HAProxy backend listener readiness tests passed.` Это подтверждает endpoint/process matching helper, но не весь HAProxy stage, systemd reload, `haproxy -c` или ACME на реальном хосте. Они остаются disposable-VM acceptance.


## 20. Bootstrap documentation port from `main`

В `main` были два unique commits относительно candidate: stdin bootstrap support/config export и пояснение, что remote bootstrap по умолчанию использует `main`, если `SD_GIT_REF` не задан. Проверка показала, что runtime-код уже присутствует в candidate: stdin entrypoint клонирует requested ref и re-executes local checkout; `load_config` экспортирует значения для child stages.

Полезное описание добавлено в candidate README без неверного утверждения, что пользователь обязательно запускает `main`: default ref — `main`, для этой ветки требуется явный `SD_GIT_REF`/локальный checkout. Это documentation-only selective port; `main` не изменялась.


## 21. HAProxy stage readiness fail-closed behavioral regression

В `modules/05-haproxy.sh` заменена проверка `[[ -r /dev/tty && -w /dev/tty ]]` на фактическую попытку открыть `/dev/tty` в subshell. Как и у eGamesAPI/MTProxyL, проверка прав device node сама по себе не доказывает наличие controlling terminal.

Добавлен `tests/haproxy-stage-readiness.py`: запускает реальную HAProxy stage в PTY с валидным HAProxy fixture, fake `ss`, `systemctl` и executable HAProxy stub. При отсутствии backend listeners ожидается exit 10, pending plan с правами 0600, неизменённый active config и отсутствие systemd reload. Дополнительно проверяется headless запуск: он должен отказать до создания pending plan.

Run [#47259780906](https://github.com/brusvv/server-deployment/actions/runs/47259780906) на exact SHA `91db2bb5c702cd4e08e600bbfef57451627210c4`: fast/static — success; integration/filesystem — success. Лог содержит `HAProxy stage readiness/rollback guard tests passed.` Это mocked stage acceptance; live HAProxy parser/service/ACME acceptance остаётся на disposable Ubuntu VM.


## 18. User Migration API fixtures и exact-reconciliation fix (04.12.2026)

На `feature/remnawave-user-migration` добавлены:
- `tests/remnawave-user-migration-api.py` — запуск реальной Bash-функции в PTY с fake Docker/curl и контролируемыми API fixtures;
- `.github/workflows/remnawave-user-migration.yml` — отдельный workflow;
- `REMNAWAVE_MIGRATION_JOURNAL_DIR` — безопасное переопределение каталога журнала для изолированных тестов (default не меняется);
- обновлённый README с правильным именем feature branch и без дублированного migration bullet.

Тестовый сценарий подтверждает: Dry-run не делает POST и не создаёт journal; partial Apply сохраняет успешную запись и фиксирует ошибку; повторный Apply reconciles совпадающего пользователя и повторяет только неуспешный; конфликт данных и отсутствие squad блокируют новые POST; journal и curl config имеют ограниченные права, временный config удаляется.

Во время тестирования обнаружена и исправлена production-ошибка: jq helper `same_if_sent` ссылался на `$target` из внешнего scope, хотя jq не захватывает такую переменную в определении функции. Теперь `$source` и `$target` передаются helper явно. Это восстановило корректную проверку совпадения существующей записи после partial Apply.

Текущая migration branch HEAD: `9cbbb9b1d4aa87f1e8ab423572aa0bd6f8eaf1b2`. Fixture workflow [#47265781173](https://github.com/brusvv/server-deployment/actions/runs/47265781173) и shell checks [#47265781335](https://github.com/brusvv/server-deployment/actions/runs/47265781335) завершились success на этом SHA. Relative comparison с `test/ci-suite-separation`: 34 commits ahead / 405 behind; branch остаётся изолированной, merge не выполнялся.

Это подтверждает mocked API behavior, но не совместимость с конкретной версией Remnawave API, не миграцию связанных таблиц и не production readiness. Автоматического rollback частичного Apply по-прежнему нет.


## 19. Повторная инвентаризация и cleanup disposition (04.12.2026)

Повторно получены все refs, их HEAD SHA, GitHub PR state и сравнения относительно `test/ci-suite-separation` (candidate HEAD на момент сравнения: `e12ddc68b0d009e23733557f125e562999d65e2d`). **Ни одна ветка этим проходом не удалялась.** Это оценка кандидатов на cleanup, а не выполнение удаления.

### 19.1 Можно удалить после сохранения контрольного снимка

Следующие ветки имеют 0 уникальных коммитов относительно candidate и являются его предками:

| Branch | HEAD | Candidate ahead | PR | Disposition |
|---|---|---:|---|---|
| `docs/structured-documentation` | `51aa9b04` | 137 | нет | Можно удалить |
| `feature/haproxy-port-discovery` | `9936650d` | 576 | нет | Можно удалить |
| `feature/http-redirect-selfsteal-website` | `9f847e0f` | 545 | нет | Можно удалить |
| `feature/remnawave-cascade-bridge` | `455ec805` | 415 | нет | Можно удалить; commit history сохранена в candidate |

Для всех четырёх compare вернул `ahead_by=0` со стороны старой ветки. Удаление refs не удалит commits, достижимые из candidate.

### 19.2 Backup/Restore — код заменён candidate, PR state учитывать отдельно

| Branch | HEAD | Unique commits on branch | PR | Disposition |
|---|---|---:|---|---|
| `feature/backup-restore-integration` | `8701b8c0` | 0 | #5 Open | Кандидат на удаление после решения/закрытия PR #5 |
| `fix/backup-restore-bootstrap-safety` | `788d2fa6` | 39 | #1 Closed, not merged | Можно удалить: substantive backup/bootstrap implementation reviewed; candidate содержит более полную реализацию |
| `fix/backup-restore-bootstrap-safety-clean` | `a6d78197` | 14 | #2 Closed, not merged | Можно удалить после сохранения исторического SHA |
| `fix/backup-restore-bootstrap-final` | `09ebd1f9` | 24 | #3 Closed, not merged | Можно удалить после сохранения исторического SHA |
| `fix/backup-restore-bootstrap-clean-final` | `3f117dc5` | 12 | #4 Open | Не удалять до отдельного решения по PR #4 |

У этих fix refs есть уникальные исторические commits, но review ранее сравнил их substantive backup/bootstrap changes с candidate. Candidate сохраняет более развитую реализацию и regression coverage; старые реализации целиком переносить не требуется. Не приравнивать closed PR к автоматическому разрешению удаления без сохранения SHA и последней проверки дерева.

### 19.3 Сохранять

| Branch | Причина |
|---|---|
| `feature/remnawave-fingerprint-hardening` | 1 unique README commit относительно candidate; оставить до отдельного решения по синхронизации README/docs |
| `feature/remnawave-user-migration` | 34 unique commits, migration implementation, fixtures и workflow; live API/schema acceptance ещё не завершена |
| `fix/warp-local-panel-api` | 22 unique commits; содержит отдельный `docs/haproxy-single-node-audit.md`, отсутствующий в candidate; environment-specific audit намеренно сохраняется отдельно |
| `fix/warp-skip-and-redirect-all` | 3 unique commits; полезные WARP изменения переносились выборочно, сохранить до завершения cleanup review |
| `test/warp-positive-path` | 4 unique commits; сохранить тестовую историю до финального WARP provenance review |
| `test/ci-suite-separation` | Основная рабочая ветка |
| `main` | Не менять |

### 19.4 Открытые PR

- PR #5: `feature/backup-restore-integration` → `feature/remnawave-fingerprint-hardening`, Open. Source branch ancestry candidate; сначала принять решение о закрытии PR, затем удалять ref.
- PR #4: `fix/backup-restore-bootstrap-clean-final` → `feature/remnawave-fingerprint-hardening`, Open. Не удалять source ref до решения по PR.
- PR #1–#3 закрыты без merge.

### 19.5 Безопасная последовательность cleanup

1. Сохранить refs/SHA в этом документе и убедиться, что candidate remote HEAD не изменился.
2. Удалить только четыре ancestry branches из 19.1 после явного подтверждения пользователя.
3. Закрыть/разрешить PR #5 и #4 отдельно; затем удалять соответствующие source refs только после повторной проверки.
4. Удалить три закрытые Backup/Restore fix refs из 19.2 после финальной сверки содержимого и явного подтверждения.
5. WARP, fingerprint и User Migration refs пока не трогать.
6. `main` не fast-forward и не переписывать в рамках cleanup.

**Статус на конец прохода:** cleanup-кандидаты определены; destructive actions не выполнялись. Compare подтверждает ancestry/unique commit counts, а решение по Backup/Restore дополнительно основано на ранее выполненном substantive diff review. Эта матрица не является разрешением на массовое удаление.
