> **Current status update — 2026-12-17:** GEOIP-01/02 are complete at branch HEAD 762ad4eff77e848574586807f0e0071542355ddf. The original task description in §2 and the copy-ready prompt in §14 are historical and superseded by §16. Continue with WL-01; do not repeat the GeoIP lifecycle work unless a new regression is found.

# Refactoring execution guide — 2026-12-17

> **Назначение:** практический handoff для coding-агента, который должен продолжить и завершить рефакторинг server-deployment, а не проводить ещё один полный аудит с нуля.
>
> **Главный принцип:** брать задачи по порядку, реализовывать один законченный resource/workflow slice, доказывать результат тестами и только затем переходить дальше. Не мигрировать мутации в dispatcher ради метрик. Не заменять рабочие узкие механизмы универсальным движком.

## 0. Зафиксированная исходная точка

### GitHub

| Параметр | Проверенное значение |
|---|---|
| Repository | brusvv/server-deployment |
| Branch | feature/mtproxyl-haproxy-nginx-inspector |
| Текущий branch HEAD на 2026-12-17 | 35019f3c7c8357c6a4f9125b8e070811296accb1 |
| Последний проверенный implementation HEAD | 2ca41cc3addb35bbd9dc5502fbb79154839df163 |
| PR | [#18](https://github.com/brusvv/server-deployment/pull/18) |
| PR state | OPEN, Draft, mergeable |
| PR base | feature/sni-cutover-manager-design |

Между implementation HEAD 2ca41cc и текущим HEAD 35019f3 вошло девять commits. Все девять изменяли только Markdown-документы; implementation-файлы не менялись. Поэтому кодовые выводы этого документа привязаны к 2ca41cc, а актуальный GitHub branch ref — к 35019f3.

Перед началом работы агент обязан:
1. fetch указанную ветку и проверить чистоту рабочей копии;
2. прочитать текущий PR #18 и актуальный HEAD;
3. сравнить текущий HEAD с 2ca41cc;
4. если после 2ca41cc появились кодовые изменения, перепроверить только затронутые workflow и обновить этот baseline; не переносить старые выводы автоматически;
5. не переписывать и не force-push чужие commits.

### CI для текущего HEAD 35019f3

Все перечисленные workflow завершились **SUCCESS**:

| Run | Что проверялось |
|---|---|
| [Push shell checks #49722408747](https://github.com/brusvv/server-deployment/actions/runs/49722408747) | Fast/static и Integration/filesystem — оба job SUCCESS |
| [PR shell checks #49722415014](https://github.com/brusvv/server-deployment/actions/runs/49722415014) | Fast/static и Integration/filesystem — оба job SUCCESS |
| [PR Migration/API fixtures #49722414986](https://github.com/brusvv/server-deployment/actions/runs/49722414986) | migration-api-fixtures SUCCESS |

workflow_dispatch run для этого SHA не найден. Зелёный CI подтверждает только запускаемые локальные/fixture/mock/protocol tests. Он не подтверждает disposable VM, live Panel/API, production ingress, firewall, restore на реальной системе, двухузловой cascade или реальный пользовательский трафик.

### Текущие метрики Management UI / CLI

Перепроверены на implementation HEAD:

| Показатель | Значение |
|---|---:|
| Registered actions в config/management-actions.json | 30 |
| Read-only registered actions | 25 |
| Mutating registered actions | 5 |
| Уникальные cases в installer/management-actions.sh | 30 |
| Menu catalog rows / menu keys | 60 / 60 |
| Различные action IDs в catalog | 56 |
| Shared-dispatcher rows | 32 |
| Legacy-direct rows | 28 |
| Read-only menu rows | 24 |
| Mutating menu rows | 35 |
| Destructive menu rows | 1 |
| Read-only rows через dispatcher | 24 из 24 |
| Mutating rows через dispatcher | 8 из 35 |
| Mutating legacy-direct rows | 27 из 35 |
| Destructive legacy-direct rows | 1 из 1 |
| Уникальные read-only action IDs в CLI | 25 |
| Mutating CLI action IDs | 0 |

Восемь mutating rows — пять action IDs, потому что routing.generation.source.select представлен четырьмя пунктами меню. JSON registry/catalog — метаданные и тестируемый контракт, но не executable source of truth: Bash dispatcher, CLI parser и screen handlers поддерживаются раздельно. Текущая навигация — legacy home menu из девяти пунктов. Целевая task-oriented навигация не реализована.

## 1. Как работать быстро и не повторять исследование

### 1.1. Не начинать с полного repository audit

Этот документ — рабочая карта. Для выбранной задачи агент должен:
- прочитать указанные source files и их точные функции;
- прочитать непосредственно связанные тесты;
- проверить вызывающую цепочку от меню/CLI до backend;
- проверить соответствующие пункты в tests/ci-fast.sh, tests/ci-integration.sh и tests/test-manifest.json;
- выполнить targeted tests и полный обязательный CI;
- обновить только затронутые документы и этот guide/checkpoint по факту результата.

Не нужно заново перечитывать весь репозиторий, все 80 тестов и каждый design document перед выполнением одного ограниченного slice.

### 1.2. Один законченный workflow за раз

Каждая задача проходит одинаковую последовательность:

1. **Observe** — собрать текущее состояние всех ресурсов и exact source identities.
2. **Plan** — сформировать immutable plan с digest, targets, preconditions, ownership и expected effects.
3. **Confirm** — показать оператору именно тот plan, который будет применён; confirmation относится к его digest.
4. **Revalidate** — под locks повторно проверить fingerprints и exact current state.
5. **Apply** — изменить только ресурсы, перечисленные в плане.
6. **Verify** — прочитать опубликованные значения обратно и сравнить с ожидаемыми digest/identity.
7. **Recover** — при сбое выполнить проверяемый rollback либо вернуть RECOVERY_REQUIRED, сохранив journal/backup/stage evidence.
8. **Report** — возвращать нормализованный ActionResult с результатом каждого ресурса и понятным recovery reference.

Это workflow contract, а не указание написать один общий engine. Для конкретного ресурса можно реализовать локальный executor и локальный journal. Повторно используй ActionPlanV3, ActionResult, file writer или GeoIPTransactionFS только там, где их семантика подходит данному ресурсу.

### 1.3. Что запрещено ради скорости

- Не мигрировать mutation в shared dispatcher, пока не готовы все стадии plan/confirm/revalidate/apply/verify/recovery.
- Не включать mutating CLI, если operation-specific lifecycle ещё не прошёл acceptance.
- Не считать наличие Python-модуля или menu label завершённым user workflow.
- Не делать multi-resource операцию «атомарной» только потому, что она запускает несколько операций последовательно.
- Не удалять backup/journal/stage при неопределённом результате publication или rollback.
- Не переводить RECOVERY_REQUIRED в обычный FAILED и не разрешать слепой retry.
- Не ослаблять tests/CI и не удалять fault-injection tests для получения зелёного статуса.
- Не менять live VPS, Panel, nodes, services, firewall, production Xray/HAProxy или production configuration.
- Не делать PR merge.
- Не строить новый универсальный transaction framework, если можно доказать безопасность одной узкой транзакцией для заданного ресурса.

### 1.4. Правило по commits

Предпочтительно одна вертикальная задача на один небольшой набор commits. Не делать один огромный commit с GeoIP, Client Whitelist, ingress и UI. После каждого функционального slice:
- targeted tests;
- Fast/static;
- Integration/filesystem;
- Migration/API fixtures, когда затронут Remnawave/migration contract;
- exact SHA и workflow links;
- актуальный status документации.

Если branch HEAD изменился от ожидаемого между чтением и записью, остановиться, сравнить diff и только после reconciliation продолжать. Не обновлять файл по устаревшему SHA.

---

## 2. P0 — GeoIP: довести descriptor-relative primitives до полного transaction lifecycle

**ПЕРВАЯ ЗАДАЧА.**

Почему это первый приоритет: в коде уже есть проверенный GeoIPTransactionFS и тестируемые _tx_write_stage() / _tx_write_journal() helpers, однако активные apply и recover по-прежнему используют pathname-based операции. Следовательно, самая важная заявленная защита от parent-directory substitution пока не применяется в реальной транзакции.

### 2.1. Фактическое состояние

Основные файлы:
- lib/routing/geoip_fs.py
- lib/routing/geoip_cache.py
- lib/routing/geoip_provider.py
- tests/geoip-provider.py

В geoip_fs.py уже реализованы:
- проверка требуемых O_DIRECTORY, O_NOFOLLOW и dir_fd capabilities;
- open_directory() и open_child_directory() с закреплением каталогов;
- GeoIPTransactionFS с pinned descriptors для state, routing, sources, cache, geoip-transactions;
- basename-only операции;
- open_file() с no-follow/nonblocking semantics;
- acquire_lock() с fstat type/owner/link-count/private-mode checks и flock;
- read_regular() с size bound и проверкой, что прочитанный размер не изменился;
- write_exclusive() с O_EXCL, fchmod, partial-write handling и file fsync;
- descriptor-relative stat, replace, unlink, fsync_file, fsync_directory, list_names.

В geoip_cache.py есть:
- _tx_write_stage(fs, ...);
- _tx_write_journal(fs, document).

Эти два новых helper используют pinned descriptors и проходят unit/regression test. Однако активные функции apply_geoip_preview_plan() и recover_geoip_cache_transaction() их ещё не используют.

Текущие pathname-based участки в geoip_cache.py:
- _fsync_file() / _fsync_dir();
- _check_path() / _read_regular();
- _write_stage() / _write_journal() / _journal_read();
- _matches() / _restore();
- _discard_unjournaled() / _cleanup_orphaned_stages() / _cleanup();
- _recover_locked() / _lock() / _validate_layout() / _targets();
- apply_geoip_preview_plan() / recover_geoip_cache_transaction().

В частности, active path по-прежнему содержит Path traversal, os.replace(path, path), pathname os.open, chmod, unlink и pathname fsync. Наличие GeoIPTransactionFS в import не означает интеграцию. Новый _tx_write_journal() в текущем коде не является writer-ом действующей транзакции.

### 2.2. Ресурсы и имена

Фиксированная раскладка внутри одного private STATE_DIR:

| Logical directory | Resource basename |
|---|---|
| sources | geoip-provider.yaml |
| cache | geoip.dat |
| geoip-transactions | geoip-cache.lock |
| geoip-transactions | geoip-cache.transaction.json |

Journal schema/phase contract уже существует. Сохраняй:
- PREPARED;
- APPLYING;
- COMMITTED;
- ROLLED_BACK;
- RECOVERY_REQUIRED.

Сохраняй существующие before_sha256, after_sha256, backup_name, stage_name, operation_id и привязку journal к фиксированным target paths. Не меняй schema version/digests без необходимости и отдельной миграционной регрессии.

### 2.3. Рекомендуемая последовательность реализации

#### GEOIP-01 — pinned layout и lock lifetime

1. Разделить текущий _validate_layout() на:
   - чистую lexical/plan validation (разрешённые logical paths, ожидаемые basenames, совпадающий STATE root, отсутствие target overlap);
   - descriptor-relative filesystem initialization/validation.
2. Создать ровно один GeoIPTransactionFS для одной public operation.
3. Закрепить directory descriptors до resource operations.
4. Открыть lock только через fs.acquire_lock("geoip-transactions", "geoip-cache.lock").
5. Удерживать полученный lock FD до завершения apply/recovery, включая cleanup и recovery-required ветви.
6. Убедиться, что __exit__ закрывает весь набор directory FDs, а lock FD закрывается в finally независимо от результата.
7. Проверить ошибочные пути: context init failure, lock open failure, contention, exception before journal, exception after journal, recovery-required.

Не оставляй path-based _lock() как альтернативный fallback активной транзакции.

#### GEOIP-02 — перевести journal и resource I/O

Переведи на GeoIPTransactionFS:
- bounded target/config reads;
- current digest calculation;
- journal read и строгую schema validation;
- stage creation;
- backup creation;
- PREPARED/APPLYING/COMMITTED/ROLLED_BACK/RECOVERY_REQUIRED publication;
- target replace;
- read-back;
- backup restore;
- unlink/cleanup.

Операции должны работать как (logical_directory, validated_basename), а не принимать произвольный путь из journal. Journal filenames нужно валидировать по текущим строгим правилам и ожидаемому target name.

Добавь или измени узкие методы GeoIPTransactionFS только если текущих недостаточно. Если нужен metadata для orphan age policy — получай его через stat(..., follow_symlinks=False)/fstat, а не через повторный path traversal.

#### GEOIP-03 — recovery и cleanup

Перепиши _recover_locked() так, чтобы он получал тот же fs и тот же lock/context, а не открывал другой path или повторно lock-ился.

Сохрани существенные crash semantics:
- PREPARED: ни один target ещё не должен быть заменён; оба stage name обязаны быть в journal.
- APPLYING: recovery определяет реальное положение ресурсов по before/after digest и verified backups; нельзя отвергать легитимный crash window после rename, но до journal update.
- COMMITTED: оба целевых digest уже подтверждены; ошибка последующей очистки не должна откатывать commit.
- ROLLED_BACK: восстановленные значения должны быть проверены read-back.
- RECOVERY_REQUIRED: journal и backups сохраняются до явного восстановления.

_cleanup_orphaned_stages() уже ограничивает число кандидатов и удаляет только подходящие старые private regular single-link files. Сохрани:
- filename pattern;
- возрастной порог;
- owner/mode/link-count checks;
- общий scan budget;
- запрет удаления неизвестных файлов;
- fsync directory после изменения;
- поведение при существующем journal.

Не превращай orphan cleanup в общий очиститель временных файлов.

#### GEOIP-04 — сохранить точную durability sequence

Для каждой публикации:
1. создать target-directory-relative stage через O_EXCL;
2. записать все bytes, обработав partial write;
3. fsync(stage_fd);
4. fsync(stage_directory_fd) если journal/rename ordering требует durability directory entry;
5. проверить target old digest под lock;
6. выполнить descriptor-relative rename;
7. fsync(target_directory_fd);
8. прочитать целевой ресурс через тот же pinned directory FD;
9. проверить ожидаемый digest;
10. обновить и durably publish journal phase.

Не закрывай lock до cleanup/recovery completion. Не удаляй stage/backup, пока не доказано состояние publication.

### 2.4. Тесты, которые нужно сохранить и расширить

Основной файл: tests/geoip-provider.py. В нём уже есть тесты для:
- provider protobuf/asset/checksum/tag validation;
- provider cache transaction;
- crash recovery;
- journal phase invariants;
- PREPARED/APPLYING/COMMITTED publication failures;
- target publication rename/fsync failure;
- backup-directory fsync failure;
- cleanup failure after COMMITTED;
- lock contention;
- hard-linked lock/journal/backup rejection;
- pinned directory replacement;
- symlink/FIFO/nonblocking cases;
- basename validation;
- bounded dirfd read/write;
- descriptor-relative journal stage/read-back/rename failure.

Новые обязательные regressions после полной интеграции:
- заменить routing pathname после открытия root FD;
- заменить sources pathname после pin;
- заменить cache pathname после pin;
- заменить geoip-transactions pathname после pin;
- подменить lock directory entry до/после lock open;
- заменить journal/target directory entry перед read/write;
- подменить stage basename между stat и unlink;
- rollback через pinned directory после parent pathname substitution;
- recovery повторно запускается и не требует второго lock;
- FD closure на success, exception, contention, rollback failure, recovery-required;
- нет pathname fallback ни на одном active apply/recovery path.

**Статический exit criterion:** в active GeoIP transaction path не остаётся pathname-based filesystem operation. Pathname может использоваться для lexical input/config representation вне transaction, но после начала transaction все managed resource operations обязаны идти через один pinned GeoIPTransactionFS.

### 2.5. Проверки

Минимальные локальные команды:

```bash
python3 tests/geoip-provider.py
python3 -m py_compile lib/routing/geoip_fs.py lib/routing/geoip_cache.py tests/geoip-provider.py
bash tests/ci-fast.sh
bash tests/ci-integration.sh
```

В CI эти проверки входят в:
- Fast/static: tests/ci-fast.sh, включая python3 tests/geoip-provider.py;
- Integration/filesystem: полный tests/ci-integration.sh;
- Migration/API fixtures остаётся обязательным smoke workflow на PR.

**После этого slice не добавляй GeoIP в registry/dispatcher/CLI и не активируй runtime.** Сначала backend acceptance и отдельный дизайн inspect/preview/apply/recover action API. runtime_active остаётся false.

---

## 3. P1 — Client Whitelist: закончить полный all-input plan и multi-resource workflow

**Это следующий приоритет после принятой GeoIP dirfd transaction.** Не смешивай эту работу с массовой миграцией других menu mutations.

### 3.1. Текущий пользовательский путь

Menu callsite:
- installer/management/menus/routing-domain-sources.sh, пункт manage_routing_update_whitelist;
- сейчас он напрямую вызывает python3 lib/routing/protection_manager.py client-update.

Backend:
- lib/routing/protection_manager.py
  - source_preview() — read-only source preview;
  - build_whitelist_artifact() — локальная генерация списка и provenance;
  - update_whitelist_and_templates() — local build, затем sync активного whitelist в Panel.
- lib/routing/client_whitelist_lifecycle.py
  - preview_managed_state_reconcile() / reconcile_managed_state();
  - enable_or_update();
  - preview_disable() / disable().
- lib/routing/whitelist/api.py
  - preview_client_whitelist();
  - _apply_plan() — template plan, backup, before-apply verification, patch, rollback;
  - apply_client_whitelist().
- lib/routing/client_protection.py — Preview / delivery policy / sync helpers.
- lib/routing/whitelist/dlc.py, lib/routing/generation_source.py, lib/routing/domain_sources.py, lib/routing/source_provider.py, lib/routing/source_provider_transaction.py — входные источники, provider state и overrides.

### 3.2. Что уже есть

- Генерация local Client Whitelist artifact и .manifest.json provenance sidecar.
- Проверка pinned Generation/DLC source.
- Provider config + domain override — отдельная journaled two-file transaction.
- Preview и apply шаблонов Remnawave для поддерживаемых template formats.
- Backup, optimistic concurrency, Panel PATCH/read-back и reverse rollback в whitelist API.
- Client Whitelist lifecycle state с OFF, APPLYING, ACTIVE, DISABLING, RECOVERY_REQUIRED.
- В enable_or_update() уже проверяются Response Rules delivery fingerprint и template plan fingerprint. Повторная проверка происходит непосредственно перед Panel patch.
- update_whitelist_and_templates() уже различает PARTIAL и RECOVERY_REQUIRED, но он не является единым typed plan для полного source-to-Panel workflow.

### 3.3. Что не закончено

Текущий build_whitelist_artifact() вызывает _load_generation_manifest(), verify_dlc_checkout() и expand_client_whitelist(), затем пишет output через write_expansion(). Все source inputs не bound к одному immutable plan и непрерывной lock lease от preview до publication.

update_whitelist_and_templates() сначала публикует local artifact, затем вызывает sync_active_client_whitelist(). Panel sync — отдельный side effect. Local artifact может быть уже новым при неуспешном Panel sync. Это должно быть выражено как реальные независимые resource outcomes, а не просто текстовое follow-up сообщение.

### 3.4. Что должно входить в plan

Сформируй versioned plan на базе ActionPlanV3, если типизация подходит. В plan должны быть exact observations/fingerprints:

1. Generation source selection/config и выбранный repository/ref.
2. Generation manifest — bytes и digest, из которых реально построен список.
3. Pinned DLC repo identity, requested ref, resolved commit, working-tree/dirty state и фактически использованные bytes.
4. Source provider config и provider manifest identity/digest.
5. Domain source overrides — exact bytes/digest и private/ownership checks.
6. RU-zone IPv4 и IPv6 inputs — path identity, file type, bounded size, content digest и parsed/validated counts.
7. Client Whitelist renderer/schema version и список output formats.
8. Existing artifact и provenance sidecar fingerprints.
9. Если whitelist активен: current Lifecycle state, Subscription Settings/Response Rules delivery fingerprint, discovered template targets/ETags-or-equivalent fingerprints и текущий template plan digest.

**Критично:** preview и apply должны использовать одни и те же bytes или строго проверять тот же content digest. Не вычисляй fingerprint по файлу, а затем заново читай другой файл для генерации без повторной проверки.

### 3.5. Locking и ordering

Определи явный порядок locks для managed local resources (Generation, DLC checkout, provider config, domain overrides, generated artifact pair). Нельзя захватывать locks в разном порядке из разных entrypoints.

- Внешние read-only inputs (remote refs/API metadata) re-observe под теми ограничениями, которые для них применимы; не держи файловые locks во время длительных network calls без конкретной необходимости.
- Для локального expansion/publication удерживай соответствующий ordered lock lease, чтобы исходные bytes не могли измениться между проверкой и использованием.
- Сначала получи complete source snapshot, проверь fingerprints, затем генерируй output.
- Panel synchronization — отдельный phase/resource с собственным concurrency/revalidation и компенсацией.

Не создавай global routing lock «на всякий случай». Locks должны защищать конкретные ресурсы и documented lock order.

### 3.6. Desired workflow и результаты

Предлагаемый bounded flow:

1. preview читает все source observations, валидирует Generation/DLC/provider/overrides/ru.zone, собирает exact candidate artifact + sidecar bytes, строит Panel template plan только если lifecycle ACTIVE, показывает counts/digests/targets.
2. confirm привязывается к exact plan digest. Изменение любого input инвалидирует approval.
3. apply-local повторно проверяет all local observations под locks, публикует artifact + provenance pair через локальную транзакцию, затем читает обратно и проверяет digest.
4. apply-panel выполняет отдельную template plan transaction с backup, optimistic concurrency, patch/read-back и rollback.
5. ActionResult возвращает local artifact, provenance и Panel templates отдельными ResourceOutcome.

Нужные semantics:
- local artifact + sidecar success, Panel sync failed без неопределённого изменения → PARTIAL;
- local artifact published, Panel response ambiguous и rollback не доказан → RECOVERY_REQUIRED;
- local apply failed до publication и cleanup доказан → FAILED;
- полная проверенная операция → VERIFIED/SUCCEEDED по используемому контракту.

Не называй всю операцию atomic: local files и remote Panel API не имеют общей транзакции. Не пытайся компенсировать успешную локальную publication удалением нового artifact автоматически, если Panel sync упал; сначала зафиксируй и покажи явные per-resource results.

### 3.7. Тесты и acceptance

Текущая база:
- tests/domain-sources.py;
- tests/client-protection.py;
- tests/whitelist-renderers.py;
- tests/whitelist-api.py;
- tests/subscription-settings.py;
- tests/routing-protection-manager.py;
- tests/source-provider.py.

Добавить отдельные тесты на:
- каждый input изменился после preview, до confirmation и до apply;
- concurrent writer меняет provider config/override/ru.zone/DLC checkout;
- dirty checkout или ref drift;
- same-bytes parsing and generation;
- local artifact write failure до rename;
- sidecar failure после artifact stage и обратная ситуация;
- read-back mismatch;
- Panel patch failure до commit;
- Panel timeout after server-side commit;
- reverse rollback failure;
- partial local success + Panel failure;
- retry после PARTIAL не пересоздаёт другой artifact из незамеченных новых inputs;
- RECOVERY_REQUIRED сохраняет backup/journal и блокирует слепой retry;
- idempotent no-change.

**Только после этих tests** добавить/update Action registry и shared dispatcher route для Client Whitelist update. До этого прямой menu backend route остаётся осознанным временным legacy path.

---

## 4. P1 — Source auto-update: завершить lifecycle promotion/rollback

Основной файл: lib/routing/source_auto_update.py.

Текущие функции:
- configure() — создание/обновление systemd timer/service и settings;
- state_lock() — сериализация части state operations;
- remote_head(), clone(), download_zone(), download_ipv6_zone(), expand_verified_source(), compare() — candidate generation;
- persist() — сохранение результатов;
- promote(candidate) — публикация candidate;
- menu actions schedule/run/approve/rollback остаются legacy-direct.

promote() уже делает backup active files, пишет backup index, перемещает checkout, публикует provider, zones, list и provenance, проверяет итог и пытается выполнить compensation rollback при ошибке. Но не считай это эквивалентом полностью принятого resource transaction journal: перепроверь все durable boundaries, recovery after process interruption и повторный запуск после partial promotion.

### Задачи

1. Описать exact resource set candidate и active state.
2. Связать pending candidate digest и source identities с явным operator approval.
3. Повторно проверить candidate и active fingerprints непосредственно под lock перед promotion.
4. Убедиться, что backup index durability precedes destructive movement/publication там, где это требуется.
5. Ввести operation journal/phase model только если он закрывает конкретные crash windows; не копировать слепо GeoIP schema.
6. Восстановление должно разбирать actual current digest/resource state и сохранять ambiguous backups.
7. Rollback action должен требовать выбранный/проверенный backup identity и read-back.
8. Описать поведение systemd timer при failure конфигурации и restart.

### Тесты

- tests/source-auto-update-i18n.py;
- tests/domain-sources.py;
- tests/source-provider.py;
- tests/routing-source-data.py;
- при изменениях user-facing menu — tests/management-menu-catalog.py, tests/management-cli.sh.

Нужны fault injection после каждого шага promotion (checkout move/install, provider config, IPv4/IPv6 zone, artifact, sidecar, backup index, state persistence), concurrent approval/promote, recovery retry и read-back/rollback.

Пока это не принято, все schedule/run/approve/rollback callsites остаются direct. Не добавляй их mutating action IDs в registry заранее.

---

## 5. P0/P1 — Ownership ledger и destructive component removal

Основные файлы:
- lib/ownership/schema.py;
- lib/ownership/store.py;
- modules/09-uninstall-components.sh;
- install/adoption writers для HAProxy, MTProxyL, Remnawave, WARP/MASQUE, Bridge, Xray/Panel resources.

OwnershipLedgerStore уже имеет no-follow directory traversal, проверку owner/mode/link count, lock, compare-and-swap и atomic fsync publication. Это подтверждает безопасность хранения ledger. Это не подтверждает, что каждая созданная/принятая установка ресурсная запись имеет точный owner/provenance.

Текущий modules/09-uninstall-components.sh находит кандидатов (Compose files, systemd services, configured paths), показывает их оператору и затем fail-closed завершает работу до подтверждения/side effects, потому что ownership proof отсутствует. Это безопасное временное ограничение, а не завершённый uninstall feature.

### Что сделать до включения удаления

1. Определить минимальную schema identity каждого resource type: canonical path/unit/Compose project/volume/container/config path, owner installation ID, creation/adoption provenance, identity fingerprint и version.
2. Подключить запись ledger к реальным create/adopt paths, а не заполнить его постфактум на основании найденных путей.
3. Отдельно обработать adoption существующего чужого/custom ресурса: без explicit operator approval не объявлять его managed.
4. Проверять drift перед удалением: текущий object identity должен совпадать с ledger identity.
5. Сформировать deletion plan с точными ресурсами, owners, dependencies и side effects.
6. Проверить stop/disable result и inactive state; при ошибке service stop не удалять файлы.
7. Docker data volumes, shared images, external services и unknown paths по умолчанию сохранять.
8. Выполнять удаление только для доказанно managed resources и отдельно подтверждённых destructive data targets.
9. Вести journal/rollback strategy для multi-resource removal, где восстановление возможно. Где оно невозможно — заранее показать irreversible effects и иметь явное отдельное подтверждение.
10. До завершения всего этого modules/09-uninstall-components.sh должен оставаться fail-closed.

### Тесты

- tests/ownership-schema.py;
- tests/ownership-store.py;
- tests/uninstall-contracts.py;
- tests/uninstall-pty.py;
- tests/installer-system-guard.py.

Добавь fixtures для foreign resource, adopted resource, missing ledger, stale identity, replaced symlink, unit stop failure, shared Docker image/volume, partial remove и recovery. Не заменяй их только mock проверкими текста.

---

## 6. P0/P1 — Backup restore остаётся отключённым

Основные файлы:
- modules/07-backup.sh;
- lib/backup_operation_journal.py;
- lib/backup_archive.py;
- tests/backup-restore-safety.sh;
- tests/backup-operation-journal.py;
- tests/backup-create-fault-injection.sh.

### Что есть сейчас

backup.create имеет confirmation plan digest, повторную проверку плана, operation lock, private journal, staged archive, archive validation, no-overwrite publication, final path digest и final validation. Reconciliation умеет различать подтверждённый архив и ambiguous operation.

Но архив содержит только configured backup paths. Это не full VPS backup: нельзя считать автоматически сохранёнными все Docker volumes, базы данных, TLS/ACME state, firewall или произвольные runtime files.

restore_backup() проверяет архив и затем намеренно прекращает работу до extraction с сообщением, что файлы не менялись. Restore disabled — это ожидаемая безопасная реализация.

### Restore implementation gate

1. Определить manifest, target roots и ownership policy.
2. Проверить archive member paths/types/duplicates/symlink/size/count limits до extraction.
3. Создавать staged restore tree под защищённым root; не извлекать прямо в production root.
4. Перед apply сверить destination identity и текущие target digests.
5. Сделать verified backup текущего состояния для каждого заменяемого ресурса.
6. Применять ограниченные ресурсы по journaled manifest с no-follow operations.
7. Выполнять read-back и content digest verification.
8. При failure выполнить rollback и verify rollback; при неопределённости — RECOVERY_REQUIRED и сохранить всё recovery material.
9. Тестировать process interruption между каждым durable phase на disposable filesystem/VM.
10. Только после acceptance включать restore action в меню.

Required tests: расширить tests/backup-restore-safety.sh, tests/backup-operation-journal.py, tests/backup-create-fault-injection.sh; добавить полный fault matrix и traversal/hard-link/symlink/destination substitution tests.

---

## 7. P2 — Management UI / CLI и registry convergence

Основные файлы:
- config/management-actions.json;
- config/management-menu-actions.json;
- installer/management-actions.sh;
- installer/management-cli.sh;
- installer/manage.sh;
- installer/management/menus/*.sh;
- tests/management-actions-contract.py;
- tests/management-action-contracts.py;
- tests/management-menu-catalog.py;
- tests/management-cli.sh.

### Реальное состояние

- 30 registry action IDs совпадают с 30 handwritten Bash dispatcher cases.
- 60 logical catalog rows: 32 shared, 28 direct.
- Все 24 read-only rows уже migrated.
- 8 mutating rows migrated, 27 mutating rows direct.
- 1 destructive row direct и fail-closed.
- CLI exposes 25 unique read-only action IDs; mutating CLI отсутствует.
- Catalog не является полной навигационной моделью: screen handlers вычисляют часть state/visibility сами.
- Home menu остаётся старым девятираздельным меню; согласованная task-oriented навигация — target, а не факт.

### Как двигаться

**Не начинать с миграции remaining mutations.** Сначала завершить resource-specific workflows из разделов 2–6.

Затем:
1. Сделать registry/catalog/dispatcher/CLI consistency mechanically testable. Не разрешать action, отсутствующий в allow-list.
2. Ввести проверку полного menu callsite map, включая duplicate callsites, nested menus и conditional branches. Не считать 60 catalog rows равным полному runtime call graph.
3. Выделить state probes и visibility policy из screen handlers только там, где есть повторное использование/дублирование.
4. Описать для каждого screen: entrypoint, state probe, visibility policy, actions, back navigation и external-tool handoff.
5. Реализовать target navigation в отдельном UX slice после стабилизации action map.
6. Migrating one mutation means proving workflow end-to-end from menu/CLI through dispatcher/adapter/backend to result and recovery — not just replacing a direct Python command by management_action.
7. Mutating CLI остаётся выключенным до завершённого workflow и отдельной CLI contract suite.

### Acceptance

- Registry action ID — unique и known.
- Dispatcher route — exact allow-list, argument validation and TTY/root policy.
- Menu callsite references exactly one registered or explicitly documented legacy operation.
- CLI route does not expose mutating operation without accepted workflow.
- PARTIAL and RECOVERY_REQUIRED remain distinguishable in actual TUI output.
- Screen state comes from tested backend probe rather than duplicated shell heuristics where practical.
- Navigation tests cover hidden/visible branches and back transitions.

---

## 8. P2 — Configuration and state source-of-truth

Relevant files:
- lib/configuration/schema.py;
- lib/configuration/loader.py;
- lib/configuration/writer.py;
- lib/configuration/cli.py;
- lib/ownership/schema.py;
- lib/ownership/store.py;
- docs/07_repository_audit/CONFIGURATION_INVENTORY.md;
- docs/02_architecture/CONFIGURATION_CONTRACT.md;
- tests/configuration-contract.py;
- tests/ownership-store.py.

lib/configuration/writer.py уже использует pinned parent directory FD, lock FD, no-follow opens, exclusive staging, file fsync, dirfd-relative replace и directory fsync. Configuration save — существующая хорошая primitive. Не дублируй её внутри другого generic writer.

Remaining work:
1. Build current key/read/write inventory from source, not stale docs.
2. Identify authoritative key owner and compatibility reader/writer for every config file.
3. Define migration compatibility and precedence while old *.env readers/writers still exist.
4. Route one bounded config family at a time through schema/loader/writer.
5. Add stale-plan and concurrent-write tests for each migration.
6. Remove a legacy reader only when no supported entrypoint depends on it and a migration/rollback test exists.
7. Keep secrets in secret-specific storage and never emit them in plans/logs.

Do not attempt one global config rewrite while the mutating workflow and rollback contracts are incomplete.

---

## 9. P1/P2 — Ingress, MTProxyL, HAProxy, Xray, Nginx/WEB, WARP and cascade

Relevant source map:
- lib/haproxy_bootstrap_manager.py;
- lib/haproxy_config.py;
- lib/haproxy_bootstrap_config.py;
- lib/warp_masque.py;
- lib/routing/haproxy_xray_inbound.py;
- checks/mtproxyl-runtime-inspect.py;
- checks/mtproxyl-web-preflight.py;
- checks/ingress-provider-discover.py;
- lib/ingress/provider_contract.py;
- lib/ingress/runtime_evidence.py;
- scripts/mtproxyl_compatibility.py;
- scripts/mtproxyl_release_discovery.py.

### Что CI уже доказывает

- Provider discovery and runtime evidence contracts.
- HAProxy bootstrap local config/preflight tests.
- MTProxyL runtime inspector mocks/fixtures.
- WEB preflight pinned source blob checks and no-mutation mocks.
- Offline renderer tests.
- Real HAProxy PROXY wire emission test.
- Real Xray PROXY v1/v2 receiver/forwarding test using an official downloaded Xray binary with published SHA-256 verification.
- WARP/MASQUE unit/local tests.
- Cascade audit/config fixture and Bridge adapter fixtures.

### Чего не доказывает

- Live public :443 SNI cutover.
- Full WEB/ACME/certificate lifecycle on supported MTProxyL release.
- Every external HAProxy topology.
- Production Nginx source-IP preservation.
- Full VLESS/REALITY user handshake and fallback behavior.
- Live WARP/MASQUE tunnel/egress.
- Two-node Cascade A→B with actual client traffic.

### Implementation sequence

1. Select one supported ingress topology at a time. Document exact owner/provider (embedded MTProxyL HAProxy vs external HAProxy), public listener, WEB TLS listener, MTProto listener, Xray inbounds and PROXY sender/receiver.
2. Inspect candidate state read-only; do not infer ownership from a process name or matching binary.
3. Render a complete candidate config and validate syntax before apply.
4. Preview exact port/service changes and SNI route order, including WEB/Panel/Xray precedence.
5. Bind PROXY send-proxy/send-proxy-v2 to the matching receiver acceptance. Do not enable sender alone.
6. Back up exact owned config/service state, apply, reload, inspect runtime and test traffic.
7. On failed health check, rollback and verify actual runtime state; if uncertain, stop and require manual recovery.
8. Treat external HAProxy as a separate provider only after inspecting its ownership contract and full route lifecycle.
9. Do not turn inspector evidence into a mutation plan without a fresh revalidation.

Tests: tests/haproxy-optional-sni.py, tests/haproxy-bootstrap-sni.py, tests/haproxy-xray-inbound.py, tests/haproxy-bootstrap-manager-ux.py, tests/mtproxyl-readiness.py, tests/test_ingress_provider_discovery.py, tests/test_ingress_provider_contract.py, tests/test_ingress_runtime_evidence.py, tests/mtproxyl-runtime-inspect.py, tests/mtproxyl-offline-render.py, tests/mtproxyl-web-preflight.py, tests/haproxy-proxy-protocol-wire.py, tests/haproxy-xray-proxy-protocol-wire.py, tests/warp-masque.py, tests/proxy-stack-orchestration.sh.

Live acceptance должен быть отдельной VM/nonproduction phase.

---

## 10. P3 — UX, diagnostics and technical debt

Do only after safety-critical workflows:
- make ActionResult rendering uniform across screens;
- standardize operator messages and recovery references;
- add timing and START/PASS/FAIL output to test wrappers if useful;
- remove duplicate source assertions when tests execute actual functions;
- consolidate metadata only after proving which file is canonical;
- optimize code only with a measured bottleneck.

Не трать время на массовое переименование файлов, импортов или создание абстракций, пока P0/P1 workflows не закрыты.

---

## 11. Test matrix — commands and expected evidence

### Fast/static

```bash
bash tests/ci-fast.sh
```

Ключевые tests, которые должны оставаться включёнными:
- python3 tests/management-actions-contract.py
- python3 tests/management-action-contracts.py
- python3 tests/management-menu-catalog.py
- python3 tests/configuration-contract.py
- python3 tests/ownership-schema.py
- python3 tests/ownership-store.py
- python3 tests/source-provider.py
- python3 tests/geoip-provider.py
- python3 tests/domain-sources.py
- python3 tests/client-protection.py
- python3 tests/whitelist-renderers.py
- python3 tests/whitelist-api.py
- python3 tests/subscription-settings.py
- python3 tests/server-guard.py
- python3 tests/nft-guard.py
- python3 tests/routing-protection-manager.py
- python3 tests/routing-dlc-prepare-resolver.py

### Integration/filesystem

```bash
bash tests/ci-integration.sh
```

Важные acceptance:
- installer orchestration and PTY;
- HAProxy and Xray PROXY Protocol wire acceptance;
- eGamesAPI bridge adapters;
- Remnawave/Nginx mocked container tests;
- backup dry-run, restore safety, operation journal and create fault injection;
- MTProxyL runtime inspection/WEB preflight/offline rendering;
- bootstrap refresh.

### Migration/API fixture

В PR workflow должен проходить migration-api-fixtures. Проверить конкретный job/run, не предполагать, что зелёный shell workflow автоматически включает migration fixtures.

### Manifest

tests/test-manifest.json на baseline содержит 80 entries: 50 fast, 30 integration. Для любой новой регрессии:
- добавь manifest entry с корректным suite, evidence_level, path и кратким объяснением;
- добавь фактический вызов в соответствующий runner;
- проверь python3 tests/validate-test-manifest.py;
- не объявляй test executed только по наличию manifest entry.

### Evidence levels

В итогах явно указывай, какая проверка реально выполнена:
- static/source contract;
- unit;
- mock API/Docker/commands;
- local filesystem/Git fixture;
- PTY/subprocess;
- fault injection/concurrency;
- real local HAProxy/Xray wire;
- disposable VM;
- live nonproduction Panel/API;
- two-node cascade/client traffic.

Не повышай уровень доказательств без реального теста соответствующей среды.

---

## 12. Порядок выполнения и зависимости

| Порядок | Task ID | Приоритет | Задача | Блокирует / зависит от |
|---:|---|---|---|---|
| 1 | GEOIP-01 | P0 | Полная dirfd integration GeoIP apply/recovery/cleanup | Начать сразу; не зависит от других mutations |
| 2 | GEOIP-02 | P0 | GeoIP substitution/fault/FD-close matrix и acceptance | GEOIP-01 |
| 3 | WL-01 | P1 | All-input Client Whitelist preview plan | Следующая задача после GeoIP |
| 4 | WL-02 | P1 | Ordered lock lease + local artifact/provenance transaction | WL-01 |
| 5 | WL-03 | P1 | Independent Panel sync outcome, PARTIAL/recovery/retry | WL-01, WL-02 |
| 6 | WL-04 | P1 | Menu/action dispatcher migration | WL-01..03 + complete acceptance |
| 7 | UPDATE-01 | P1 | Source-auto-update promotion/recovery contract | После Client Whitelist или отдельным строго ограниченным slice |
| 8 | OWN-01 | P0/P1 | Ownership recording in create/adopt paths | До component removal |
| 9 | BACKUP-RESTORE-01 | P0/P1 | Staged restore/rollback/recovery | Archive safety + ownership + VM tests |
| 10 | INGRESS-01 | P1 | One full supported ingress topology lifecycle | Ownership/evidence + disposable VM |
| 11 | CONFIG-01 | P2 | Key-by-key source-of-truth migration | После resource workflow definition |
| 12 | UI-01 | P2 | Registry/dispatcher/CLI/menu contract convergence | Stable backend actions |
| 13 | UI-02 | P2 | Target task-oriented navigation and centralized probes | UI-01 |
| 14 | MUTATION-REMAINING | P2 | Migrate other mutations one workflow at a time | Each operation-specific lifecycle accepted |
| 15 | VM-ACCEPTANCE | Mandatory separate gate | Install/upgrade/restore/ingress/panel/cascade/client traffic | Relevant implementation slices |

Не параллелить две задачи, которые меняют один transaction module, один journal schema или одни menu callsites. Если разные агенты работают параллельно, назначай им независимые файлы/worktrees и до cherry-pick/rebase сверяй assumptions.

---

## 13. Definition of Done для каждого task slice

Задача не считается завершённой, пока нет всех применимых пунктов:

- [ ] Source path и фактический caller path перечислены.
- [ ] Confirmed implementation отличён от target design.
- [ ] Plan digest покрывает все ресурсы/inputs, влияющие на operation.
- [ ] Confirmation относится к exact plan, а не общему намерению.
- [ ] Revalidation выполняется под нужными locks.
- [ ] Lock order/lifetime документированы и проверены concurrency tests.
- [ ] Staging/publishing использует правильную atomicity и fsync sequence.
- [ ] Read-back подтверждает опубликованные данные.
- [ ] Rollback проверяется read-back, не только exit code.
- [ ] PARTIAL / RECOVERY_REQUIRED возвращаются по фактическому resource outcome.
- [ ] Ambiguous journal/backup/stage evidence сохраняется.
- [ ] Fault injection покрывает каждый значимый durable boundary.
- [ ] Retry после interrupted operation безопасен и идемпотентен.
- [ ] User-facing path обновлён только после backend acceptance.
- [ ] Tests добавлены в manifest и CI runner.
- [ ] Targeted tests и полный нужный CI выполнены на exact HEAD.
- [ ] Документация обновлена и содержит source/test SHA, run links и remaining risks.
- [ ] Production/VPS не затрагивался.

---

## 14. Готовая инструкция для следующего coding-агента

Скопируй этот блок как задачу агенту. Он специально ограничивает scope, чтобы агент не тратил время на повторный полный аудит и не начинал все направления одновременно.

```text
Работай в репозитории brusvv/server-deployment, ветка
feature/mtproxyl-haproxy-nginx-inspector.

Сначала:
1. Проверь текущий HEAD, clean worktree и PR #18.
2. Сверь изменения после source baseline
   2ca41cc3addb35bbd9dc5502fbb79154839df163.
3. Прочитай docs/07_repository_audit/REFACTORING_EXECUTION_GUIDE_2026-12-17.md.
4. Не повторяй полный repository audit, если после baseline нет новых
   implementation commits.

Первая задача: GEOIP-01 + GEOIP-02 из execution guide.
Нужно завершить перенос ВСЕГО активного GeoIP apply/recovery lifecycle
на один GeoIPTransactionFS context. Перевести lock, journal read/write,
target observation, backup/stage creation, publication, read-back,
rollback, recovery и orphan cleanup на descriptor-relative operations.
Не смешивать pathname и dirfd операции внутри одной транзакции.
Сохранить текущие journal phases, CAS/digests, hard-link/owner/mode
checks, exact fsync ordering, crash semantics и scan budget.

Работай сначала в lib/routing/geoip_cache.py и lib/routing/geoip_fs.py,
тесты — tests/geoip-provider.py. Сохраняй существующие fault tests,
добавляй parent-directory substitution и FD-close coverage.
Не добавляй GeoIP в management registry/menu/CLI и не включай Xray runtime.

После implementation:
- python3 tests/geoip-provider.py
- bash tests/ci-fast.sh
- bash tests/ci-integration.sh
- PR Migration/API fixtures должны проходить на итоговом SHA.
- проверь, что active apply/recover не вызывает pathname helpers.
- проверь полный git diff на случай случайного изменения unrelated files.

Если все tests pass — commit, обнови GeoIP transaction design,
path-race audit, execution guide и branch checkpoint с exact SHA и CI runs.
Если test не проходит — исправь причину, не обходи проверку и не удаляй
регрессию.

Не переходи к Client Whitelist и другим задачам, пока GeoIP transaction
slice не принят. Не меняй production VPS, Panel, nodes, firewall,
services или production config. Не merge PR.
```

---

## 15. Главный handoff

**Начинать нужно с GEOIP-01, а не с UI migration и не с Client Whitelist.** Это ограниченный backend slice с понятными файлами, функциями и existing tests. После его принятия следующая крупная задача — WL-01: all-input Client Whitelist plan, затем lock lease/local publication, потом отдельный Panel outcome.

Текущая оценка общей готовности на source baseline остаётся около 51% (ориентировочный диапазон 47–55%). Этот документ не пересчитывает прогресс за количество commits и не считает дизайн или изолированные primitives завершёнными workflows.

Связанные документы:
- [Branch checkpoint](BRANCH_CHECKPOINT_2026-12-14.md)
- [Refactoring roadmap](REFACTORING_ROADMAP.md)
- [Mutating action inventory](MUTATING_ACTION_INVENTORY.md)
- [Management UI inventory](../02_architecture/MANAGEMENT_UI_INVENTORY.md)
- [GeoIP transaction design](GEOIP_CACHE_TRANSACTION_DESIGN.md)
- [GeoIP path-race audit](GEOIP_PATH_RACE_AUDIT.md)
- [Repository audit](REPOSITORY_AUDIT.md)


## 16. Current handoff refresh — 2026-12-17

This section supersedes the original §0 branch baseline and the old GEOIP-01/02 first-task instruction in §§2 and 14. Those paragraphs are historical task context, not the current next task.

### Current branch and accepted GeoIP slice

| Item | Current |
|---|---|
| Branch | feature/mtproxyl-haproxy-nginx-inspector |
| Exact source/test HEAD | 762ad4eff77e848574586807f0e0071542355ddf |
| PR #18 | OPEN, Draft, mergeable; base feature/sni-cutover-manager-design |
| GeoIP PR #30 | CLOSED / MERGED into this branch |
| Push Fast/static + Integration | PASS — [49945099104](https://github.com/brusvv/server-deployment/actions/runs/49945099104) |
| PR Fast/static + Integration | PASS — [49935150529](https://github.com/brusvv/server-deployment/actions/runs/49935150529) |
| Migration/API fixtures | PASS — [49935150484](https://github.com/brusvv/server-deployment/actions/runs/49935150484) |

GEOIP-01/02 are complete: public GeoIP apply and recovery use one pinned GeoIPTransactionFS and descriptor-relative lock; pathname transaction helpers were removed; path substitution, FD closure, bounded directory listing and durable crash/fault recovery tests pass. GeoIP remains cache-only with runtime_active=false, no action/menu/CLI and no Resource Directory/Panel/service integration. Keep the same-effective-UID threat-model limit explicit.

### Updated overall status

The weighted repository refactor estimate is 52% (48–56% range). Management UI metrics are unchanged: 30 registered actions (25 read-only, five mutating), 60 menu rows / 56 IDs, 32 dispatcher / 28 legacy-direct rows, eight of 35 mutating rows migrated, and zero mutating CLI routes.

### Next workstream — WL-01

Proceed to Client Whitelist all-input planning. Do not return to GeoIP-01/02 unless a new regression is found.

1. Map every input used by generation/expansion: Generation config and exact source bytes, DLC manifest and checkout identity, GeoSite provider, overrides, manual domain/IP files, RU-zone snapshot and any additional referenced file.
2. Build an immutable preview plan with safe present/absent fingerprints and exact resolved commits. Preserve supported dirty local Generation inputs, but reject post-preview changes.
3. Define deterministic lock order and retain the relevant source locks across revalidation, source expansion and local artifact + provenance-sidecar publication. Avoid reacquiring the same flock in nested writers.
4. Model Remnawave template synchronization separately from local publication. Preserve local success when Panel sync fails and return explicit PARTIAL/retry/recovery semantics.
5. Only after tests cover stale inputs, concurrent writers, partial Panel failure, rollback and restart/retry should the TUI action migrate to the shared dispatcher.

Do not migrate the Client Whitelist menu entry at the beginning of the task. Backend lifecycle and fault matrix come first.

### Current test inventory

The test manifest contains 80 entries (50 Fast/static, 30 Integration/filesystem). GeoIP provider/transaction tests run in Fast/static. On the current branch the 80-entry manifest's GeoIP record is corrected to describe local filesystem and fault-injection evidence, not only unit protobuf parsing.

### Next coding-agent prompt

Work in brusvv/server-deployment, branch feature/mtproxyl-haproxy-nginx-inspector.

Start by verifying the current branch HEAD and PR #18. Read this execution guide and the current branch checkpoint. GEOIP-01/02 are COMPLETE at 762ad4eff77e848574586807f0e0071542355ddf; do not redo them.

Implement WL-01 only:
- trace the complete Client Whitelist build/update call graph;
- enumerate every input and the exact bytes parsed;
- define a versioned immutable preview plan covering source commits, provider/manifest/override/manual-file/RU-zone fingerprints and present/absent target state;
- preserve supported dirty local Generation source state but reject any change after preview;
- add secure no-follow readers and focused stale-input tests;
- do not yet add CLI/TUI dispatcher exposure or Panel apply.

Then report the proposed WL-02 ordered lock lease and how it can be held through expansion/publication without nested same-flock deadlock. Run targeted tests and exact-HEAD CI, update the roadmap/checkpoint, and do not modify production VPS, Panel, nodes, services or firewall. Do not merge PR #18.
