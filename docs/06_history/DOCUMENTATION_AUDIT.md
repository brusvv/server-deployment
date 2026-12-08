# Документационный аудит веток — первичный результат

Дата проверки: 2026-12-04  
Репозиторий: `brusvv/server-deployment`  
Проверяемая документационная ветка: `docs/structured-documentation`  
Кодовая база для сравнения: `feature/backup-restore-integration`

## 1. Объём и метод

Проверены:
- полный список веток GitHub;
- корневые README основной линии, документационной, миграционной, WARP- и Backup/Restore-веток;
- документационные индексы и основные документы `docs/structured-documentation`;
- ancestry и diff-статистика сравнением refs GitHub;
- workflow run #563 для commit `7f2cdf2ad7f88122db8fa39b92a03b9f50bc70f0`.

Это первичный аудит документации и истории. Он не является полным построчным аудитом всех исходников, тестов или live-инсталляций.

## 2. Снимок веток

GitHub возвращает 15 веток:

| Группа | Ветка |
|---|---|
| Основная | `main` |
| Основная линия | `feature/haproxy-port-discovery` |
| Основная линия | `feature/http-redirect-selfsteal-website` |
| Основная линия | `feature/remnawave-cascade-bridge` |
| Основная линия | `feature/remnawave-fingerprint-hardening` |
| Интеграционная | `feature/backup-restore-integration` |
| Документация | `docs/structured-documentation` |
| Отдельная функция | `feature/remnawave-user-migration` |
| Backup fixes | `fix/backup-restore-bootstrap-safety` |
| Backup fixes | `fix/backup-restore-bootstrap-safety-clean` |
| Backup fixes | `fix/backup-restore-bootstrap-final` |
| Backup fixes | `fix/backup-restore-bootstrap-clean-final` |
| WARP | `fix/warp-skip-and-redirect-all` |
| WARP | `test/warp-positive-path` |
| WARP | `fix/warp-local-panel-api` |

## 3. Подтверждённая основная линия

По ancestry GitHub:

```text
cae9894
├── main
└── feature/haproxy-port-discovery
    └── feature/http-redirect-selfsteal-website
        └── feature/remnawave-cascade-bridge
            └── feature/remnawave-fingerprint-hardening
                └── feature/backup-restore-integration
                    └── docs/structured-documentation
```

Документационная ветка — прямой потомок `feature/backup-restore-integration`. На исходном HEAD `7f2cdf2ad7f88122db8fa39b92a03b9f50bc70f0` сравнение показывало 45 коммитов впереди и 0 позади; после audit-only коммитов текущий счётчик вырос до 69 впереди и 0 позади. Diff между ветками содержит 36 файлов: 35 документов добавлены и 1 корневой `README.md` изменён. Исходники установщика и тесты в этом diff не менялись.

`main` разошёлся с интеграционной линией от `cae9894`: относительно `feature/backup-restore-integration` у него 2 собственных коммита, а интеграционная линия содержит 420 коммитов, отсутствующих в `main`. В двух собственных изменённых файлах `main` — `README.md` и `install.sh`. Их нужно сохранить и отдельно разобрать при будущем планировании merge.

## 4. Найденные несоответствия README

| Ветка | Наблюдение | Оценка / действие |
|---|---|---|
| `main` | README описывает односерверную интеграционную основу | Исторически отдельная линия; не переписывать без решения о целевой архитектуре |
| `feature/haproxy-port-discovery` | README описывает single-host и discovery активной MTProxyL HAProxy-конфигурации | Содержимое функционально специфично; проверить, что детали уже наследуются интеграционной веткой |
| `feature/http-redirect-selfsteal-website` | README различает реализованные HTTP→HTTPS redirects и запланированные варианты SelfSteal website | Это полезное различие статусов; сохранить при переносе документации |
| `feature/remnawave-fingerprint-hardening` | README утверждает, что описывает `feature/menu-redesign` | Устаревшее/ошибочное имя ветки |
| `feature/backup-restore-integration` | README всё ещё утверждает, что описывает `feature/remnawave-fingerprint-hardening` | Устаревшее имя ветки; README не отражает собственный статус baseline |
| `docs/structured-documentation` | Корневой README унаследовал то же описание fingerprint-ветки и двухсерверной архитектуры | Критичное несоответствие: документирующая ветка должна явно описывать baseline и указывать границы других workstream |
| `feature/remnawave-user-migration` | README называет себя описанием `feature/remnawave-cascade-bridge`; пункт о миграции пользователей присутствует дважды | Исправить branch identity и удалить дублирование после проверки полного README |
| WARP family | README отдельных WARP refs продолжает ссылаться на fingerprint-ветку как на описываемую ветку | Обновить branch identity; не путать происхождение кода и название текущего ref |

### Важная граница архитектуры

README основной линии и README каскадной линии описывают разные deployment scopes. Нельзя механически заменить один другим: нужно выбрать README интеграционной ветки, который описывает именно её текущие профили, а остальные архитектуры вынести в отдельные workstream-документы.

## 5. Ветки миграции, WARP и Backup/Restore

### 5.1 User migration

`feature/remnawave-user-migration` — потомок `feature/remnawave-cascade-bridge`, на 23 коммита впереди. В diff присутствуют:
- новый `lib/remnawave-users.sh` (479 строк);
- новый `modules/09-remnawave-user-migration.sh`;
- новый `docs/remnawave-user-migration.md`;
- изменения `manage.sh` и README;
- удаление `.github/workflows/shellcheck.yml`.

Удаление workflow — отдельный блокирующий вопрос для аудита: выяснить причину и восстановить/заменить CI-покрытие до интеграции миграции. Не переносить ветку целиком без ревью миграционного API, DB mapping, конфликтов и rollback.

### 5.2 WARP

Git ancestry подтверждает последовательность:

```text
fix/warp-skip-and-redirect-all
    └── test/warp-positive-path
        └── fix/warp-local-panel-api
```

Между первой и второй ветками — один коммит, меняющий `tests/warp-masque.py`. Следующая ветка содержит ещё 18 коммитов и расширяет `lib/warp_masque.py`, тесты, конфигурационный пример и документацию.

Последняя WARP-ветка не интегрирована в `feature/backup-restore-integration`: сравнение с ней показывает 22 коммита только со стороны WARP-ветки. Рекомендация: сначала сравнить конечное поведение и тесты, затем перенести единый проверенный change set. Не выполнять три merge подряд без промежуточного анализа.

### 5.3 Backup/Restore fixes

Четыре ветки не являются линейной последовательностью. Сравнения попарно показывают diverged histories:
- safety ↔ safety-clean: 38/39 коммитов в разные стороны;
- safety-clean ↔ final: 59/14;
- final ↔ clean-final: 16/24.

Повторяются изменения в `lib/backup_archive.py`, `modules/07-backup.sh`, `manage.sh`, тестах backup и bootstrap. Вариант `final` дополнительно затрагивает container audit, installer profile tests и stage logging. Нельзя выбирать ветку только по суффиксу `final` и нельзя сливать все четыре автоматически.

Следующий технический шаг: сравнить содержимое ключевых файлов и тестовые утверждения, затем собрать одну кандидатную ветку с минимальным набором нужных исправлений.

## 6. Оценка документации docs/structured-documentation

### Что сделано хорошо

- Документы разделены на project, architecture, workstreams, platform, quality и history.
- Установщик описан через четыре профиля и реальные ограничения автоматизации.
- Отделены автоматические действия от ручных операций eGamesAPI.
- В документации явно сказано, что Cascade A пока только готовит хост, а live A→B bridge автоматически не создаётся.
- Backup operations корректно отделяет файловые `.tar.gz` архивы от PostgreSQL/Valkey и Docker volumes.
- План тестирования отделяет CI/local tests от disposable VM, two-VPS и live acceptance.
- Source index прямо отмечает, что user-migration module отсутствует в baseline.

### Что нужно исправить или подтвердить

1. Корневой README не соответствует назначению документационной ветки и текущей базе `feature/backup-restore-integration`.
2. В `BRANCH_CONSOLIDATION_PLAN.md` и связанных исторических документах нужно обновить результаты текущего аудита, а не оставлять только предварительные формулировки.
3. Количества документов расходятся с фактическим diff: GitHub показывает 34 новых файла и 1 изменённый файл относительно integration baseline. Утверждения «33 новых документа» и «38 файлов в docs» требуют пересчёта по полному дереву, а не повторения из старого отчёта.
4. Утверждения source index о наличии конкретных файлов тестов и модулей нужно закрыть отдельной автоматической проверкой путей.
5. Все ссылки на исторические документы каскада/MTProto нужно проверить в целевой ветке; ранее уже находились ошибки относительных путей.
6. Текущие статусы CI должны быть привязаны к точному HEAD. Run #563 для `7f2cdf2` завершился `cancelled`; он не является PASS. Статус другого запуска (#566) в рамках этой проверки не подтверждён.

## 7. Предварительная стратегия консолидации

| Группа | Решение сейчас | Следующее действие |
|---|---|---|
| Основная feature-линия до backup integration | Считать ancestry-предками integration baseline | Проверить уникальные коммиты и сохранность изменений; затем можно закрывать как исторические |
| `docs/structured-documentation` | Оставить | Исправить README, завершить документальную сверку, проверить ссылки и CI |
| WARP (3 refs) | Свести в один change set | Diff/code/test audit конечной WARP-ветки относительно integration target |
| Backup fixes (4 refs) | Не сливать напрямую | Сравнить ключевые файлы, patch-equivalence и тесты; выбрать один минимальный набор |
| User migration | Оставить отдельно | Проверить API/DB safety и удалённый CI workflow; переносить выборочно |
| `main` | Сохранить независимо | Отдельно разобрать два собственных коммита перед любым merge |

**Запрет до завершения следующих фаз:** не удалять ветки, не делать force-push, не выполнять массовые merge. Для каждой интеграции требуется отдельный diff review и CI на точном merge candidate SHA.

## 8. Следующие действия аудита

1. Исправить корневой README документационной ветки так, чтобы он описывал integration baseline и ссылался на отдельные документы workstreams.
2. Проверить все относительные ссылки и существование путей из source index.
3. Сверить README/технические документы с кодом и тестами по каждому workstream.
4. Провести отдельный content audit WARP и четырёх Backup/Restore веток.
5. Проверить удаление ShellCheck workflow в migration branch.
6. После этого утвердить target branch и точный порядок cherry-pick/merge.

## 9. Статус

- Инвентаризация веток: **PASS** — 15 refs найдены.
- Основная ancestry-линия: **PASS** — подтверждена Git compare.
- Первичная сверка README: **FINDINGS** — обнаружены ошибки branch identity и scope.
- Документационная сверка: **IN PROGRESS**.
- Исходники/тесты всех веток: **NOT COMPLETE**.
- Live/VM acceptance: **NOT TESTED** этим аудитом.
- Слияния и удаления: **НЕ ВЫПОЛНЯЛИСЬ**.



## Проверка путей и ссылок (2026-12-04)

Проверка завершена на дереве `docs/structured-documentation` / commit `2082e1784a607423be8af41f76bf4fce77728c8a`:

- Из 52 путей, перечисленных в `SOURCE_MODULE_INDEX.md`, 50 существуют в source baseline `feature/backup-restore-integration`. Два отсутствующих пути (`modules/09-remnawave-user-migration.sh`, `lib/remnawave-users.sh`) намеренно отмечены как реализация из отдельной ветки `feature/remnawave-user-migration`, не входящая в baseline.
- Все 40 Markdown-файлов в `docs/` проверены на относительные Markdown-ссылки: неразрешённых локальных ссылок не обнаружено.
- В корневом README обнаружена и исправлена неверная branch identity: он называл `feature/remnawave-fingerprint-hardening`, а команды установки ссылались на `feature/menu-redesign`. Теперь README явно описывает baseline `feature/backup-restore-integration` и предупреждает, что `docs/structured-documentation` — документационная ветка, не deployment target.

Это проверка существования файлов и Markdown-ссылок, а не подтверждение корректности каждого технического утверждения или успешности установки.


## 10. WARP branch family — content audit (2026-12-04)

### Ancestry and divergence

The WARP refs are a linear chain:

```text
fix/warp-skip-and-redirect-all
  └── test/warp-positive-path
       └── fix/warp-local-panel-api
```

- First → second: 1 commit, only `tests/warp-masque.py` (+7 lines).
- Second → third: 18 commits; the final step adds local Remnawave API support, WARP tests/config and the dated single-VM HAProxy audit.
- Against `feature/backup-restore-integration`, the first ref is 3 commits ahead / 88 behind; the final ref is 22 ahead / 88 behind. Their merge base is `52ac98c7893109dcc15a83ebbf5a0ed6f20d85bc`.
- Final WARP-vs-baseline comparison reports 15 changed files. This is not a clean fast-forward candidate and must not be merged as a whole.

### Functional changes worth preserving

1. **Safe optional-stage prompt.** The WARP setup prompt accepts English and Russian keyboard-layout answers, handles EOF/Unicode decode errors as a safe skip, and returns the optional-stage skipped code. Unit tests mock `enable_flow` and assert it is not called on decline, undecodable input or invalid-then-decline input.
2. **Catch-all HTTP redirect.** `HTTP_REDIRECT_DOMAINS=all` is accepted only as the sole redirect value (case-insensitive). The HAProxy patch redirects every request on the HTTP frontend except ACME HTTP-01 challenges. The validator rejects `all` as an SNI/WEB hostname and rejects mixing it with explicit redirect hosts. Domain and port-discovery tests cover these cases.
3. **Local Remnawave Backend API.** `WARP_MASQUE_PANEL_API_URL` defaults to `http://127.0.0.1:3000`. URL validation allows plain HTTP only for loopback and HTTPS for remote Panels; rejects embedded credentials, paths, query strings and fragments. Forwarded headers are added only for loopback calls. The API token is stored in the root-managed state file using the existing secure-write path (0600 file / 0700 directory).
4. **Read-only profile inspection.** The WARP menu adds structural Config Profile inspection. It prints names/tags/routing metadata but does not print private keys or raw secrets. Tests use a fixture containing sentinel secrets and verify they do not appear in output.

### Risks and evidence limits

- WARP tests mock Panel calls and the registration/enable flow. They do not prove compatibility against a live Remnawave Backend, successful Cloudflare registration, actual Xray routing or real WARP egress.
- Two GitHub Actions runs for WARP HEAD `0fd628cc594d556ff102be17ba08f5c6ed1a745c` completed successfully: run #503 (`shellcheck`) and run #393 (`shell-and-haproxy-tests`). Logs include successful domain validation, eGamesAPI bridge tests, HAProxy regression checks and WARP unit tests. This is CI/local regression evidence only, not live acceptance.
- `README.md` on the WARP branch still identifies itself as `feature/remnawave-fingerprint-hardening`; do not copy it over the integration README.
- `docs/haproxy-single-node-audit.md` is a dated 2026-11-26 disposable-VM snapshot with operator observations and later design notes (including DLC/template ideas). Preserve it as historical evidence if needed; do not treat its listener state or recommendations as current universal instructions.
- Two changes in `modules/05-haproxy.sh` and `tests/egamesapi-bridge-integration.sh` are ShellCheck annotation edits, not functional changes.

### Integration recommendation

Do not merge the WARP branch wholesale. Port/review the functional pieces as separate changes against the current integration target:

- safe WARP optional prompt + regression tests;
- `HTTP_REDIRECT_DOMAINS=all` + domain validation + HAProxy patch + port-discovery tests;
- local Panel API validation/headers + secret-safe inspection + unit tests.

Keep the dated VM audit separate. Before accepting the local API adapter, run a disposable Remnawave 3.x Panel test and verify the actual ProxyCheckMiddleware behavior. Before accepting catch-all redirect, validate the generated config with the exact deployed HAProxy binary and test ACME HTTP-01.


## 11. Backup/Restore bootstrap-fix family — content audit (2026-12-04)

### What the refs actually contain

The four refs do not form a safe merge sequence. Their ancestry is divergent, and comparison against `feature/backup-restore-integration` reports:
- `fix/backup-restore-bootstrap-safety`: 39 ahead / 155 behind;
- `fix/backup-restore-bootstrap-safety-clean`: 14 ahead / 131 behind;
- `fix/backup-restore-bootstrap-final`: 24 ahead / 96 behind;
- `fix/backup-restore-bootstrap-clean-final`: 12 ahead / 92 behind.

The two later refs share identical key snapshots for `lib/backup_archive.py`, `modules/07-backup.sh` and `tests/backup-restore-safety.sh`. The two earlier refs also share a simplified backup module. Do not select by branch suffix.

### Comparison with the current integration baseline

The current `feature/backup-restore-integration` already contains the bootstrap refresh protections:
- `install.sh` on `fix/backup-restore-bootstrap-final` and `...-clean-final` is byte-identical to the integration baseline.
- `tests/bootstrap-refresh.sh` on `...-clean-final` is byte-identical to the integration baseline. The shorter test on `...-final` omits the mismatched-branch and divergent-history cases that the baseline test covers.
- The eight archive-validation test cases are already present in the baseline test helper. The later branch's test helper changes formatting/arrangement but adds no new test case names.

The later branch's backup implementation is not a superset of the baseline:

| Area | Integration baseline | Later fix snapshot |
|---|---|---|
| Backup browse directory | Separate `BACKUP_SOURCE_DIR` | Lists only `BACKUP_DIR` |
| Listing | Metadata plus structural VALID/INVALID result | Filename/date listing only |
| Explicit validation CLI | `validate ARCHIVE` supported | No `validate` action |
| Restore extraction | `--no-same-owner --no-same-permissions --no-overwrite-dir` | Uses `tar --numeric-owner` without those safeguards |
| Backup directory checks | Validates both output and browse directories | Validates output directory only |
| Pre-restore archive | Present | Present |

The later `lib/backup_archive.py` snapshot also drops the explicit regular/non-symlink archive-file check and narrows top-level exception handling from `ArchiveValidationError, OSError, tarfile.TarError` to `ArchiveValidationError`. The baseline contains the stronger checks.

The `manage.sh` in the later fix refs replaces the current thin wrapper to `installer/manage.sh` with an older standalone WARP/Backup menu. It would bypass the richer current management menu (backup browse/restore validation, WARP, A/B audit, bridge settings and preflight). Do not copy it over the baseline wrapper.

### CI evidence and its limits

For `fix/backup-restore-bootstrap-final` HEAD `09ebd1f9846ffbcb53755bc0aca5516157bb74d1`, two GitHub Actions runs completed successfully: run #457 (`shellcheck`) and run #347 (`shell checks`). Logs show the archive validator's eight unit tests, backup create/restore safety test, bootstrap refresh test and the wider shell/Python regression suite. This validates that branch's own snapshot, but does not make its backup module a suitable replacement for the more capable integration baseline. The tests do not establish live restore safety on a production filesystem.

### Integration recommendation

**No whole-branch merge is recommended.** The bootstrap refresh protections and core archive safety tests are already present in the integration baseline. Keep the current baseline implementation. If a future change is needed, create a small focused patch against the current baseline and preserve its separate browse directory, validated listing, explicit validate command and restricted tar extraction flags. Before any restore-related merge, add tests that assert the exact extraction flags and exercise symlink/permission behavior on a disposable filesystem.


## 12. Remnawave user-migration branch — content audit (2026-12-04)

### Provenance and changed files

`feature/remnawave-user-migration` is based on the cascade line (merge base with the current backup integration baseline: `455ec8058e3890008e9aaeb0d56040c552b1a10d`). Compared with `feature/backup-restore-integration`, it is 23 commits ahead / 202 behind and changes six paths:
- adds `lib/remnawave-users.sh` (two functions, 479 lines);
- adds `modules/09-remnawave-user-migration.sh`;
- adds `docs/remnawave-user-migration.md`;
- modifies `manage.sh` and `README.md`;
- removes `.github/workflows/shellcheck.yml`.

No dedicated migration test file is present in the branch tree. The branch has one CI workflow, `.github/workflows/ci.yml`; its HEAD `ef586b1afbb64c78a2085c9c330c125f65849e51` has a successful GitHub Actions run #472 (`shell checks`). This does not constitute migration API or database integration testing.

### What the implementation attempts

- Reads users from the source Panel's PostgreSQL database using a SELECT query.
- Maps Internal Squads by exact name against the target Panel.
- Validates all prepared CreateUser payloads before the first write.
- Checks source duplicate username/short UUID/VLESS UUID identifiers.
- Checks existing target users by username and short UUID; a username match is reconciled only if all fields sent to CreateUser match, otherwise migration stops.
- Supports dry-run and an explicit `yes` confirmation before API writes.
- Creates a restricted JSONL operation journal after confirmation; records created/reconciled/failed outcomes without protocol credentials.
- Uses a separate read-only audit for related traffic, HWID, node-usage and subscription-history tables. Related rows themselves are explicitly not migrated.

### Safety strengths

- Does not overwrite or delete target users.
- Does not copy the source database wholesale into the target.
- Keeps API token out of command-line arguments and uses a temporary curl config with mode 0600 inside a mode-0700 temporary directory.
- Exports PostgreSQL bigint-like identifiers as strings before JSON conversion and checks numeric API fields against the JavaScript-safe integer range.
- Validates the full source payload set and checks target conflicts before the first API POST.
- Stops on partial/ambiguous API outcomes and retains a journal for manual reconciliation.
- Explicitly documents that partial Apply is not rolled back and that related history/counters/HWID fingerprints/node IDs are not transferred.

### Blocking gaps before integration

1. **No dedicated automated tests.** The 479-line migration library has no unit, mocked-API, fixture-DB or disposable-Panel test suite in this branch. Existing CI success does not exercise this new module.
2. **No live API compatibility evidence.** The implementation depends on exact Remnawave API routes, payload field names, response shapes and scopes. These need to be verified against the target Remnawave version, not inferred from documentation alone.
3. **Schema coupling.** The SQL export/audit directly names PostgreSQL tables and columns. Add source-version/schema detection and fixture tests for the exact supported Remnawave DB schema before enabling Apply.
4. **No rollback for partial Apply.** This is disclosed, but the operator needs a recovery/reconciliation runbook and a disposable target test for timeout-after-success, HTTP error, duplicate conflict, journal write failure and process interruption.
5. **No full related-data transfer design.** The read-only audit is useful evidence only. Do not add related-table INSERTs until user/node ID mapping, target conflict rules, transactional behavior, idempotency, rollback and backup/restore are designed.
6. **Workflow provenance.** The migration branch diff records removal of `.github/workflows/shellcheck.yml` relative to its older merge base. The current integration baseline also has only `.github/workflows/ci.yml`, so this is not an additional workflow-file regression relative to the intended target. Confirm the current `ci.yml` job continues to run ShellCheck before integration.

The branch README also identifies itself as `feature/remnawave-cascade-bridge` and repeats the migration feature bullet. Do not copy its README or management wrapper wholesale.

### Integration recommendation

Keep user migration separate for now. If the feature is still wanted, port only the migration library/module and a deliberate menu integration into a fresh branch based on the current integration target. Add mocked API tests, SQL fixture/schema tests, and disposable Remnawave end-to-end tests first. Preserve the existing management menu rather than replacing it with the older branch's simplified `manage.sh`. Keep related-data migration deferred.


## 13. `main` branch — two-commit provenance check (2026-12-04)

`main` HEAD is `099b32315a513649778a705dc92be6fe608b759a`. It has exactly two commits after common ancestor `cae98947e6f8f19dc8422a3dd7cfa818a0922226`; the current integration baseline is 420 commits ahead and 2 commits behind `main`.

The two main-only commits touch only `README.md` and `install.sh`:
- README adds a note that the bootstrap tracks `main`, not the separate HTTP redirect/SelfSteal feature branch.
- install.sh adds stdin/remote-bootstrap handling for invocation without a local `BASH_SOURCE[0]` path and config export to child processes.

The current `feature/backup-restore-integration` already implements the equivalent behavior:
- `install.sh` detects an empty `BASH_SOURCE[0]`, clones/refreshes the requested branch and re-executes the local copy;
- `lib/config.sh` uses temporary `set -a` around configuration loading so child stage processes receive config values.

Therefore the two main-only commits do not require a separate merge. The main README scope note is not suitable for the current feature baseline, and `main` has an older workflow layout (`.github/workflows/shellcheck.yml`) while the current baseline uses `.github/workflows/ci.yml`. The current CI workflow has been observed running ShellCheck in the WARP and Backup/Restore branch CI logs.

### Integration recommendation

Do not merge `main` into the feature baseline merely to preserve those two commits: their installer behavior is already represented in the current code. Once the final integration target is approved, fast-forward `main` to that reviewed target rather than attempting to merge the old `main` history into the newer feature chain. This is a proposal only; no ref was moved.


## 14. CI evidence for the current integration baseline (2026-12-04)

The exact `feature/backup-restore-integration` HEAD `8701b8c0fdc3278863834f1184bf4d8b8bd9c215` had workflow run #520 (`shell checks`) cancelled. Its job reached the regression-test step, but that step was cancelled; this is not a PASS.

A rerun of the cancelled job was requested through GitHub Actions and is currently queued. Its result must be checked before calling the source baseline green. The latest documentation-only commit checked (`5a33f35e61b3574226f06261950062041ddbda4c`) has no workflow run returned by GitHub. Thus neither the source baseline rerun nor the documentation branch currently has a confirmed successful CI run for the final audited state.


## 15. Test-infrastructure follow-up (2026-12-04)

The follow-up work is isolated in `test/ci-suite-separation`, based on `docs/structured-documentation`. It is a candidate for test-infrastructure review, not an approved release target.

### Changes recorded in the candidate

- CI now defines separate `fast-static` and `integration-regression` jobs; `tests/shellcheck.sh` remains a local compatibility aggregator.
- `tests/test-manifest.json` records 20 tests and 11 missing acceptance requirements. Current lifecycle counts are 9 active, 8 completed and 3 needs_update; suite counts are 8 fast and 12 integration.
- Archive validation cases are consolidated in `tests/backup-archive-validation.py`; `checks/backup-archive-tests.py` remains a compatibility shim.
- Installer PTY orchestration is split into four focused modules, while `tests/installer-orchestration.py` remains the CI entrypoint.
- `tests/installer-profiles.sh` now checks profile stage declarations only. Static source contracts are isolated in `tests/installer-contracts.py`.

### Evidence boundary

No workflow run or status check was returned for the latest candidate commit when checked. Local test execution was not performed in this session. These changes therefore have **no PASS claim**. The source-contract suite remains static evidence and is classified `needs_update`; the candidate still lacks disposable Ubuntu, two-node Cascade, live API and real egress acceptance.

No source feature branch was merged, no branch ref was moved, and no branch was deleted during this follow-up.


## 16. Installer test follow-up (2026-12-04)

On `test/ci-suite-separation`, the language-selector and management-menu PTY tests were corrected to send actual newline characters rather than literal backslash-n sequences.

The mandatory system preparation decline check was moved from a brittle source-text assertion into `tests/installer-system-guard.py`. It executes the real module and common helper in a PTY with fake `apt-get` and `install` commands, asserting that a negative confirmation exits before either command is invoked. The test is registered in the manifest and integration runner. This is runtime evidence for the decline path only; it does not establish successful package installation.

At candidate HEAD `9f3448f986d587b898ea74c72d0b3b8bc4d5e85a`, GitHub returned no workflow run or status check for the exact SHA. Recent runs for older candidate commits were cancelled. A local clone attempt failed because github.com could not be resolved in the execution environment, so no local test run was possible. The candidate remains `NOT_RUN`; no merge or branch deletion was performed.
