# Каталог тестов и план их разделения

## Назначение

Документ фиксирует, какие тесты уже есть в baseline `feature/backup-restore-integration`, что из них следует оставить обязательной регрессией, какие проверки нужны проекту сверх текущих mock/fixture тестов и какие сценарии требуют актуализации.

Каталог не является доказательством успешного прогона. Статус покрытия, результат последнего запуска и уровень доказательности фиксируются отдельно.

## Как читать статусы

Используются две независимые оси.

### Состояние теста

| Статус | Значение |
|---|---|
| **Активный** | Актуален для текущего кода и должен оставаться в регулярном CI |
| **Требуется проекту** | Покрытие необходимо, но тест отсутствует либо текущая проверка не доказывает требуемое поведение |
| **Отработанный** | Сценарий и ожидаемый результат уже формализованы; отдельный ручной прогон не нужен при каждом изменении, но регрессия остаётся в CI, если тест влияет на критичный контракт |
| **Требует актуализации** | Сценарий полезен, но реализация/фикстуры/ожидания не полностью соответствуют текущей архитектуре |

### Результат конкретного запуска

`NOT_RUN`, `PASS`, `FAIL`, `BLOCKED`, `SKIPPED` — только для конкретного SHA, среды и команды. Статус «отработанный» не означает PASS на текущем SHA.

### Уровни доказательности

1. **Static** — синтаксис, ShellCheck, py_compile.
2. **Local regression** — локальные тесты с временными каталогами и фикстурами.
3. **Mocked integration** — подмена Docker/API/внешнего процесса.
4. **Disposable VM** — установка и восстановление на чистой временной Ubuntu VM.
5. **Two-node acceptance** — реальный трафик между VPS A и VPS B.
6. **Live acceptance** — проверка внешних endpoint, TLS/ACME, Panel и клиентского подключения.

Более низкий уровень не заменяет более высокий.

## Сводка текущего набора

Каталог описывает исходный набор baseline `feature/backup-restore-integration` и его разделение в ветке `test/ci-suite-separation`. Теперь CI запускает два задания: `tests/ci-fast.sh` и `tests/ci-integration.sh`. Локальная команда `bash tests/shellcheck.sh` сохраняется как агрегатор обоих наборов. Существующие тестовые файлы пока не перемещались — их пути и внутренние ссылки сохранены.

| Область | Текущие тесты | Состояние | Что доказывают |
|---|---|---|---|
| Синтаксис и стиль | ShellCheck, `bash -n`, `py_compile` в `tests/ci-fast.sh` | Активный | Статические ошибки shell/Python |
| Профили установки | `tests/installer-profiles.sh` | Активный | Контракт состава стадий профилей, optional/required и отдельные source assertions |
| Меню и диспетчер | `tests/installer-orchestration.py`, `tests/installer-system-guard.py` | Активный | PTY-сценарии меню, Standard/Extended/Cascade, остановка при ошибке обязательной стадии, пропуск optional stages, language selector, bridge wizard и отказ от обязательной системной подготовки без запуска команд |
| Backup dry-run | `tests/backup-dry-run.sh` | Отработанный, оставить в CI | Dry-run не создаёт backup каталог |
| Backup/Restore | `tests/backup-restore-safety.sh` | Активный | Создание нескольких архивов, list, restore, pre-restore backup, права каталогов, запрет опасных путей/симлинков |
| Archive validator | `tests/backup-archive-validation.py` (canonical), `checks/backup-archive-tests.py` (compatibility shim) | Активный; дальнейшее расширение требуется | Единый suite объединяет traversal, absolute/outside paths, duplicate/empty archive, hardlink/symlink, SUID/SGID, writes-through-link и destination symlink cases |
| Container audit | `tests/remnawave-container-audit.sh` | Активный | Mock Docker: наличие контейнеров, health, ожидание starting, image digest |
| Nginx hardening | `tests/remnawave-nginx-hardening.sh` | Активный | Mock Docker и конфиг: `server_tokens off`, backup, reload/idempotency, конфликтующие директивы |
| eGamesAPI local Exit | `tests/egamesapi-local-exit-compat.sh` | Активный | Патчер совместимости, check/apply и сохранение резервной копии |
| eGamesAPI installer hand-off | `tests/egamesapi-tty-handoff.py` | Активный | PTY-передача терминала, отказ без TTY, отказ оператора до Git-загрузки, передача exit code внешнего установщика и запрет post-install checks после ошибки |
| eGamesAPI bridge | `tests/egamesapi-bridge-adapters.sh`, `tests/egamesapi-bridge-integration.sh` | Активный | Адаптеры и managed bridge: проверки порта/режима, транзакционный rollback, ограничения конфигурации |
| HAProxy port discovery | `tests/port-discovery.sh` | Активный | Разбор fixture HAProxy, порты backend/frontend, ACME, redirect ACL, идемпотентность патча |
| Port validation | `tests/ports-validation.sh` | Активный | Некорректные/занятые/конфликтующие порты, отсутствие `ss` |
| Domain validation | `tests/domain-validation.sh` | Активный | Синтаксис доменов, дубли без учёта регистра, запрет URL |
| Logging | `tests/common-logging.sh`, `tests/stage-logging.sh` | Активный | Режимы check/dry-run, уникальность логов, права 0600/0700, вывод стадий и exit code |
| MTProxyL hand-off | `tests/mtproxyl-installer-guard.sh`, `tests/mtproxyl-tty-handoff.py` | Активный | Проверка локального installer path, optional skip, PTY-передача терминала, headless refusal и точная передача кода ошибки внешнего установщика |
| Bootstrap refresh | `tests/bootstrap-refresh.sh` | Активный | Локальный Git fixture: fast-forward, dirty tree, неверная ветка, diverged history |
| Cascade config | `tests/cascade-config.sh` | Активный | Загрузка и валидация bridge-параметров и зарезервированных портов |
| WARP/MASQUE | `tests/warp-masque.py` | Активный | Outbound/routing, safe opt-in/skip (включая русскую раскладку, EOF и invalid input), local Panel API URL/header policy, secure 0600 credential storage и secret-safe read-only Config Profile inspection; live registration/egress не проверяет |

## Разделение по рабочим группам

### 1. Активные — запускать в CI на каждый PR/push

**Fast/static job** (`tests/ci-fast.sh`):

- ShellCheck, `bash -n`, `py_compile`.
- `installer-profiles.sh`.
- `domain-validation.sh`, `ports-validation.sh`, `port-discovery.sh`.
- Единый `tests/backup-archive-validation.py`; старый `checks/backup-archive-tests.py` оставлен совместимым shim и больше не запускается отдельно.
- WARP/MASQUE unit tests и cascade config.

**Integration/local job** (`tests/ci-integration.sh`):

- `installer-orchestration.py` (PTY) и `installer-system-guard.py` (реальный system-stage prompt с fake `apt-get`/`install`).
- eGamesAPI local Exit и bridge adapter/integration tests.
- Container audit и Nginx hardening (mocked Docker/config).
- Common/stage logging, MTProxyL installer guard, а также PTY hand-off для eGamesAPI и MTProxyL (успешный запуск, отказ без controlling TTY и передача кода ошибки внешнего установщика; для eGamesAPI также проверяется отказ оператора до Git-загрузки).
- Backup dry-run, Backup/Restore safety и bootstrap refresh.

Оба задания должны быть обязательными для PR. Они не требуют доступа к реальным VPS/API; их прохождение само по себе не подтверждает live acceptance.

### 2. Требуется проекту — добавить отдельные acceptance suites

| Приоритет | Нужный тест | Почему текущего покрытия недостаточно |
|---|---|---|
| P0 | Чистая установка Standard на disposable Ubuntu | PTY проверяет порядок стадий, но не реальное развёртывание Panel + Node |
| P0 | Extended install: optional stages enabled/declined | Сейчас проверяется orchestration, но не вся связка реальных установщиков |
| P0 | Cascade A + B end-to-end | Профиль и конфиг проверяются локально; реальный трафик через bridge не подтверждён |
| P0 | Restore fault-injection | Нужны сбои во время распаковки/замены файлов, проверка частичного восстановления и отката |
| P1 | HAProxy runtime + `haproxy -c` на поддерживаемой версии | Текущие проверки в основном анализируют текст конфигурации и mock-патчинг |
| P1 | ACME HTTP-01 acceptance | Нужна проверка, что challenge доступен по HTTP и не уходит в redirect |
| P1 | eGamesAPI API compatibility smoke | Mock/source assertions не подтверждают фактическую совместимость закреплённого upstream |
| P1 | MTProxyL real installer hand-off | Guard тестирует локальный файл, а не весь внешний installer и его побочные эффекты |
| P1 | WARP Panel API + Cloudflare registration + egress | Unit tests мокают API/enable flow и не доказывают реальную регистрацию/маршрутизацию |
| P1 | Upgrade/re-run/idempotency matrix | Нет полного цикла повторного запуска каждого профиля на уже настроенном хосте |
| P2 | User migration API/schema suite | Fixture-backed API regression есть на отдельной migration branch; versioned upstream schema fixtures, live Panel compatibility и candidate integration ещё отсутствуют |
| P2 | Security/fingerprint acceptance | Проверить фактические HTTP headers, nginx response, отсутствие служебных заголовков и утечек секретов |

Acceptance suites должны запускаться отдельно от быстрого CI: по расписанию, вручную или перед релизом. Нужны точные версии Ubuntu, Remnawave/eGamesAPI, HAProxy, MTProxyL и Xray, а также обезличенные логи.

### 3. Отработанные сценарии — не удалять

Под «отработанными» здесь понимаются сценарии, где уже есть понятные фикстуры, проверки и ожидаемый результат. Это не означает, что они подтверждены на production VPS.

- Backup dry-run: сохранить как быстрый safety regression.
- Bootstrap refresh: локальный bare Git fixture уже моделирует безопасный fast-forward и отказ от dirty/mismatched/diverged checkout.
- Logging: локально проверяются режимы, права и захват stdout/stderr/exit code.
- Domain/port validation: локальные отрицательные и положительные кейсы.
- Nginx hardening: конфигурационные сценарии и mock reload.
- Container audit: mock Docker для отсутствующих/не healthy контейнеров.
- PTY menu tests: сценарии выбора профиля, пропуска optional stages и остановки на обязательной ошибке.

Не переносить их в архив и не исключать из CI только потому, что они уже «отработаны».

### 4. Требуют актуализации

1. **Archive tests — расширить acceptance.** Два набора объединены в `tests/backup-archive-validation.py`; `checks/backup-archive-tests.py` оставлен compatibility shim. Следующий шаг — проверка реальной распаковки с tar flags, владельцами, правами и fault injection; unit validator не заменяет restore acceptance.
2. **Installer orchestration — разнести по сценариям.** Сейчас большой Python-файл проверяет меню, языки, bridge wizard и профили. Разделить логически на модули, сохранив один агрегирующий entrypoint.
3. **HAProxy tests — добавить настоящий parser.** Fixture assertions оставить быстрыми; добавить отдельную проверку `haproxy -c` на целевой версии. Не считать grep по конфигу эквивалентом валидности HAProxy.
4. **Profile tests — уменьшить хрупкость source grep.** Проверки состава стадий оставить, а контрактные проверки переносить на исполняемые функции/fixtures там, где это возможно.
5. **WARP tests — selective port выполнен.** В candidate перенесены local Panel API URL validation, loopback-only forwarded headers, token storage 0600, secret-safe read-only Config Profile inspection и safe opt-in/skip. Unit tests не выполняют реальную Cloudflare registration и не доказывают routed egress; это остаётся live acceptance.
6. **eGamesAPI tests — зафиксировать upstream contract.** Сейчас есть source-level и mock coverage; добавить версионированные fixtures API/модуля и периодический compatibility smoke.
7. **Migration — fixture tests добавлены отдельно.** На `feature/remnawave-user-migration` проходят mock API tests для dry-run, partial Apply/retry, reconciliation, conflict, missing squad и journal permissions. До переноса всё ещё нужны versioned upstream SQL/API schema fixtures, timestamp/numeric-bound matrix, concurrency/fault coverage и live disposable Panel acceptance.

## Предлагаемая структура каталогов

Первый этап разделения CI уже реализован в `test/ci-suite-separation`: добавлены `tests/ci-fast.sh` и `tests/ci-integration.sh`, workflow запускает их отдельными jobs, а `tests/shellcheck.sh` остался агрегатором. Сами тесты пока не перемещались, чтобы не ломать их относительные пути. Следующий этап — manifest и аккуратное физическое перемещение небольшими группами.

Целевая структура:

```text
tests/
  unit/             # pure Python/shell logic, validation, archive parser
  regression/       # confirmed bug fixes and stable contracts
  integration/      # mocked Docker/API, filesystem, adapter transactions
  acceptance/       # disposable VM and two-node scenarios
  fixtures/         # HAProxy, configs, API payloads, fake binaries
  ci-fast.sh
  ci-integration.sh
  suites/
    acceptance-standard.sh
    acceptance-extended.sh
    acceptance-cascade.sh
    acceptance-backup-restore.sh
```

Машиночитаемый реестр находится в `tests/test-manifest.json`: `id`, `path`, `area`, `lifecycle`, `suite`, `evidence_level`, `requires`, `notes`. `tests/validate-test-manifest.py` проверяет уникальность записей, существование файлов и соответствие suite runner. Результат запуска хранится отдельно от lifecycle; пока нет зелёного CI для кандидата, общий статус — `NOT_RUN`.

## Рекомендуемый порядок работ

1. Разделить CI на fast/static и integration/local suites, сохранив прежние пути тестов — выполнено в `test/ci-suite-separation`.
2. Запустить оба новых CI jobs и исправить выявленные ошибки — ожидает результата workflow.
3. Завести manifest и каталог как единый реестр тестов.
4. Объединить archive tests в единый suite и сохранить старый путь как compatibility shim — выполнено; расширенные filesystem/tar fault cases остаются предметом следующего acceptance этапа.
5. Разнести большие orchestration tests по логическим модулям без изменения покрытия — выполнено; `tests/installer-orchestration.py` сохранён как единый CI entrypoint.
6. Перенести WARP API tests только вместе с selective port соответствующего кода.
7. Добавить disposable Ubuntu acceptance для Standard и Extended.
8. Добавить двухузловой Cascade acceptance и отдельный Backup/Restore fault-injection suite.
9. После появления достоверных результатов записывать PASS по exact SHA в `ACCEPTANCE_EVIDENCE_TEMPLATE.md`.

## Текущие ограничения доказательств

- Наличие двух jobs в workflow не доказывает их успешное выполнение; результат фиксируется только по конкретному run и SHA.
- Новая ветка `test/ci-suite-separation` создана для изолированной проверки изменений. До завершения workflow результат новых наборов остаётся `NOT_RUN`.
- Локальный запуск тестов в этой сессии не выполнялся.
- Реальные VPS, Panel API, Cloudflare registration, клиентский трафик и restore на disposable VM здесь не проверялись.

Поэтому для текущего baseline результат набора следует считать `NOT_RUN` до появления свежего workflow с conclusion `success` и отдельной acceptance evidence для сценариев, которые CI не покрывает.


## Installer orchestration decomposition

The PTY orchestration coverage is split into focused modules under `tests/orchestration/`: `profiles.py` (profile flows and stage failure), `language_selector.py` (language preference), `management_menu.py` (English/Russian menu smoke tests), and `bridge_wizard.py` (bridge configuration and dry-run). `tests/installer-orchestration.py` remains the single compatibility entrypoint used by CI. This is a structural refactor; scenario assertions are retained.


## Installer profile declarations and source contracts

`tests/installer-profiles.sh` now checks only the four profile stage declarations. The mandatory system-preparation decline is now exercised at runtime by `tests/installer-system-guard.py`: the real module runs in a PTY with fake `apt-get`/`install`, and declining must stop before either command. Remaining source-text contracts (pinned eGamesAPI revision, HAProxy backend checks and legacy backup-before-system ordering) live in `tests/installer-contracts.py` and run in the fast suite. eGamesAPI and MTProxyL TTY hand-off are now exercised behaviorally by PTY tests. This improves failure diagnostics and makes the remaining source-level evidence explicit; it is **not** a behavioral test replacement. Both entries remain `needs_update` until the brittle source assertions are replaced by executable contracts and disposable-VM acceptance.


## Mandatory system-stage decline regression

`tests/installer-system-guard.py` copies the real `modules/01-system.sh` and `lib/common.sh` into a temporary fixture, runs the module in `SD_MODE=run` through a PTY, and supplies `n`. Fake `apt-get` and `install` commands record any invocation. The expected result is exit code 1 with the explicit decline message and no command log. This verifies the fail-closed path without changing the host; it does not test successful package installation or the full Ubuntu setup.


## CI evidence for the candidate branch

GitHub Actions run [#47247894476](https://github.com/brusvv/server-deployment/actions/runs/47247894476) completed successfully for exact SHA `4b26a1fcc07bf49058160f557dad8a18fa6fe50a`:

- `fast-static`: success — ShellCheck, manifest validation, archive tests, port/domain/cascade checks, installer source contracts and WARP/MASQUE unit tests.
- `integration-regression`: success — PTY orchestration, mandatory system-stage decline guard, eGamesAPI adapters, Nginx/container checks, logging, MTProxyL guard, Backup/Restore safety and bootstrap refresh.

The run first exposed two test defects, both corrected before this successful run:
1. `installer-contracts.py` used the first global occurrence of `exit 10`, so the HAProxy ordering assertion matched an earlier optional-prerequisite exit rather than the exit inside the `READY == 0` branch. `require_order` now searches sequentially from the previous match.
2. `backup-restore-safety.sh` rewrote `config/services.env` as the unprivileged runner after restore had correctly recreated the fixture as root-owned. The test now writes its config fixture through a privileged helper, preserving the restore ownership/mode behavior under test.

This PASS applies only to the exact SHA above and the two GitHub Actions jobs. It is not disposable-VM, live VPS, two-node Cascade, external API, or production acceptance. The manifest records this exact-SHA result separately from test lifecycle.


The candidate was rechecked after the audit documents were added and indexed. Run [#47248040304](https://github.com/brusvv/server-deployment/actions/runs/47248040304) passed both jobs on exact SHA `c63ff3c95f2406ba8d2d544458315b3427866b90`. The machine-readable manifest's `run_status.last_verified_sha` points to this run. This is CI-only evidence, not VM/two-node/live acceptance.


## Актуальное CI evidence — 04.12.2026

GitHub Actions run [#47257277144](https://github.com/brusvv/server-deployment/actions/runs/47257133708) завершился успешно на точном HEAD SHA `bedca2ad760db72f9bbd79062f218f77f536702d`:

- Fast and static regressions — success.
- Integration and filesystem regressions — success.

Машиночитаемый `tests/test-manifest.json` обновлён на этот SHA. Результат подтверждает только два CI job; disposable Ubuntu, live eGamesAPI/Panel, Cloudflare registration, real WARP egress и two-node Cascade остаются отдельными acceptance задачами.


## MTProxyL TTY hand-off behavioral coverage

`tests/mtproxyl-tty-handoff.py` executes the real `modules/04-mtproxyl.sh` against a fake local installer in a pseudo-terminal. It asserts that the external installer sees a TTY and that the stage refuses to execute it when no controlling TTY is available. The external installer is a fixture and performs no network or service changes. This is a behavioral regression, not a full upstream MTProxyL installer acceptance.


## eGamesAPI TTY hand-off behavioral coverage

`tests/egamesapi-tty-handoff.py` exercises the real eGamesAPI stage with fake Git/Docker/check commands and a fake installer at the pinned revision contract. It verifies the installer sees a TTY and that headless execution fails before the fake installer runs. No upstream code, network, Docker services or host changes are executed.

Exact-HEAD CI evidence: [run #47258976789](https://github.com/brusvv/server-deployment/actions/runs/47258976789) passed both jobs on `2ecbb9eed96e6a2d776e5f0fdcc06915c335e077`; logs explicitly confirm both MTProxyL and eGamesAPI TTY hand-off behavioral tests.


## HAProxy backend listener readiness

`tests/haproxy-backend-readiness.sh` executes the real `check_backend_listener` helper against controlled `ss` output. It covers IPv4/IPv6 loopback, wildcard binds, process-hint mismatch, wrong host/port and absent listener. This validates endpoint matching logic; the full HAProxy stage, real systemd service reload and `haproxy -c` remain disposable-VM acceptance items.

Exact-HEAD CI evidence for HAProxy backend readiness: [run #47259205501](https://github.com/brusvv/server-deployment/actions/runs/47259205501) passed both jobs on `abe31c776a95ac5aaa50b8b33ef7a689608bba47`.


## HAProxy stage readiness fail-closed acceptance

`tests/haproxy-stage-readiness.py` runs the real HAProxy stage in a PTY against a valid MTProxyL config fixture and fake `ss`, `systemctl`, and HAProxy binary. With backend listeners absent, the stage must return optional-skip status 10, save a mode-0600 pending plan, leave the active config byte-for-byte unchanged and never reload HAProxy. A headless invocation must fail before creating the plan. This is mocked integration, not a real HAProxy parser/service acceptance.

Exact-HEAD CI evidence for HAProxy stage readiness: [run #47259780906](https://github.com/brusvv/server-deployment/actions/runs/47259780906) passed both jobs on `91db2bb5c702cd4e08e600bbfef57451627210c4`; the integration log explicitly confirms the fail-closed PTY test.


## External installer failure propagation

The eGamesAPI and MTProxyL PTY hand-off tests now exercise three distinct outcomes against fake local installers: success, headless refusal before the installer runs, and a child installer returning a non-zero status. The stage must preserve the child's exit code and must not report completion after failure. The eGamesAPI test additionally declines the mandatory stage and verifies that no Git source retrieval begins; after a successful child run it verifies that container and Nginx post-install checks execute, while a failed child run skips both. These are fixture-backed behavioral regressions and do not run the upstream installers or alter a VPS.
