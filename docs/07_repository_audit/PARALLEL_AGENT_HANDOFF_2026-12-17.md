# Parallel agent handoff — 2026-12-17 (historical)

> Исторический стартовый baseline: этот документ сохранён для provenance. Его SHA, PR статусы и инструкции ниже не являются актуальным состоянием; authoritative current handoff приведён в конце.

> Назначение: согласованные инструкции трём агентам после интеграции GeoIP. Этот документ заменяет старые стартовые SHA, где GeoIP, Client Whitelist и Backup/Restore были основаны на HEAD 7e55e49f.

## 0. Общая актуальная точка

| Параметр | Значение |
|---|---|
| Repository | brusvv/server-deployment |
| Integration branch | feature/mtproxyl-haproxy-nginx-inspector |
| Integration HEAD | 762ad4eff77e848574586807f0e0071542355ddf |
| PR #18 | OPEN, Draft; head совпадает с integration branch |
| GeoIP PR #30 | MERGED |
| GeoIP PR #31 | MERGED |
| GeoIP final merge | 762ad4eff77e848574586807f0e0071542355ddf |

GeoIP transaction lifecycle уже завершён в рамках этого workstream. Не начинать GeoIP заново и не переносить старые GeoIP-коммиты/cherry-pick поверх текущего integration HEAD.

### Правила для всех трёх агентов

1. Сначала получить свежие refs, проверить HEAD своей ветки, PR/base и чистоту рабочей копии. Не полагаться на SHA из старых checkpoint-файлов.
2. Перед новой реализацией синхронизировать свою рабочую ветку с feature/mtproxyl-haproxy-nginx-inspector@762ad4e. Сохранять историю обычным merge/rebase по политике команды; не делать force-push и не переписывать чужие commits.
3. Одна ветка — один владелец. Не работать в integration branch и не делать production mutation.
4. Не менять файлы другого workstream. Не менять общие tests/ci-fast.sh, tests/ci-integration.sh и tests/test-manifest.json без отдельного согласования. Предпочитать dedicated workflow и targeted tests.
5. Любая неоднозначность файловой публикации/удалённого API должна возвращать PARTIAL или RECOVERY_REQUIRED; не маскировать неизвестное состояние как success.
6. Не включать destructive/uninstall/Restore/runtime-функции только потому, что unit tests прошли. Включение — отдельный gate после fault-injection и требуемого внешнего acceptance.
7. В каждом checkpoint фиксировать: актуальный baseline SHA, branch HEAD, exact CI run IDs, пройденные тесты, остаточные риски, что НЕ проверено, production safety statement.
8. Не проводить повторный полный аудит всего репозитория. Перепроверять только свои файлы и зависимые контракты.

---

## 1. Agent 1 — Ownership provenance / lifecycle

**Рабочая ветка:** feature/ownership-provenance-lifecycle  
**Стартовый HEAD:** 762ad4eff77e848574586807f0e0071542355ddf

Ветка уже создана от актуального integration HEAD.

### Контекст

В репозитории есть:
- lib/ownership/schema.py — строгая схема ledger;
- lib/ownership/store.py — root-owned, no-follow, atomic/CAS ledger persistence;
- docs/02_architecture/RESOURCE_OWNERSHIP_CONTRACT.md — нормативный ownership contract;
- modules/09-uninstall-components.sh — намеренно fail-closed. Он обнаруживает ресурсы, но прекращает работу до подтверждения/side effects, потому что provenance не доказывается.

Главный разрыв: install/adoption paths не записывают проверяемые provenance-записи для ресурсов, созданных или явно принятых Server Deployment. Наличие systemd unit, Compose-файла, имени каталога или совпадающего префикса не является доказательством владения.

### Задание

Провести ограниченный аудит ownership write-paths, затем реализовать первый полноценный provenance lifecycle slice.

1. Составить inventory конкретных точек создания ресурсов: systemd units, Compose projects, filesystem resources. Для каждой указать creator, точку после side effect, способ read-back identity, текущую возможность доказать владельца.
2. Проверить и при необходимости усилить транзакционный контракт записи ledger. Использовать текущие OwnershipLedgerStore, schema, CAS и root-owned directory policy; не создавать параллельный storage backend.
3. Внедрить явный coordinator/API для записи ownership lifecycle: PLANNED → создание ресурса → проверка identity → ACTIVE. До внешнего side effect должно быть устойчиво зафиксировано намерение/operation ID; при неопределённом исходе — RECOVERY_REQUIRED, а не OWNED.
4. Для уже существующего ресурса разрешать ADOPTED только через отдельное явное действие оператора, с typed confirmation и независимым read-back. Не делать auto-adoption при обнаружении.
5. Начать с одного vertical pilot, где можно доказать полный lifecycle (предпочтительно конкретный systemd unit или конкретный Compose project). Не пытаться сразу перевести все компоненты.
6. Проверить drift: unit name + exact FragmentPath + content/ExecStart fingerprint; Compose project name + canonical project dir + exact compose files + project labels; filesystem path + canonical identity/marker. Нельзя считать provider/name/path alone достаточным доказательством.
7. Обеспечить idempotency, CAS/concurrency, crash recovery и понятное состояние MISSING/CONFLICT/UNMANAGED.
8. Обновить ownership docs/checkpoint и добавить тесты на success, повторный запуск, частичный create, crash boundaries, stale CAS, symlink/hard-link, parent substitution, owner/mode, drift и explicit adoption.

### Ограничения

- Не реализовывать и не включать удаление компонентов. modules/09-uninstall-components.sh остаётся fail-closed.
- Не менять Backup/Restore: modules/07-backup.sh, lib/backup_*.py, tests/backup-*.py принадлежат Agent 3.
- Не менять Client Whitelist: lib/routing/** и его тесты принадлежат Agent 2.
- Не менять Management Action registry/dispatcher и TUI/CLI сейчас: этот слой будет мигрировать после принятия конкретных resource workflows.
- Никаких production VPS, live Panel, Docker/systemd mutation или удаления ресурсов.

### Definition of Done

- Один production-facing creator путь пишет полный verifiable provenance record; один и тот же resource может быть прочитан и проверен без доверия к одному имени.
- Неуспешная/неопределённая операция остаётся видимой в ledger и не выдаёт ложное OWNED.
- Adoption отдельный, явный и tested.
- Uninstall остаётся disabled.
- Fast/static, Integration/filesystem и targeted ownership tests проходят на exact final HEAD.
- Checkpoint не заявляет полного Ownership coverage, если pilot покрывает только один resource type.

---

## 2. Agent 2 — Client Whitelist transaction lifecycle

**Рабочая ветка:** feature/client-whitelist-transaction-lifecycle  
**Текущий branch HEAD:** cccdd805446c00e2e8344a526f9ae7322524cc46  
**Старый baseline этой ветки:** 7e55e49f06ba66af46ebbed71ef15cd4091fd4eb  
**Новый integration baseline:** 762ad4eff77e848574586807f0e0071542355ddf

**CI на текущем HEAD до синхронизации:**
- Push shell checks #49931526094 — SUCCESS.
- Dedicated Client Whitelist candidate regressions #49931526134 — SUCCESS.
- Эти результаты не являются CI после merge нового integration baseline.

### Что уже сделано

WL-01..WL-03 foundation: immutable persisted candidate, точные input/output bytes, ordered resource lock lease, CAS/revalidation, exact-byte artifact + sidecar publication, Panel preview/apply against same candidate, lifecycle serialization и typed VERIFIED/PARTIAL/RECOVERY_REQUIRED outcomes. Отдельная candidate workflow и полный Fast/static + Integration/filesystem были зелёными на implementation HEAD 7b1e0e41e6621723650ce9bdf487460406afffa0.

**Не продолжать старую ветку feature/client-whitelist-all-input-plan и не открывать заново закрытый PR #33.** Её WL-01 подход заменён более полным candidate lifecycle в этой ветке.

### Первые действия

1. Получить актуальный integration branch и проверить diff. Ветка отстаёт/разошлась от текущего integration HEAD, потому что была создана от старой базы 7e55e49f.
2. Влить текущий integration branch в свою рабочую ветку без force-push. Проверить конфликты и убедиться, что GeoIP lifecycle из PR #30/#31 сохранён.
3. Повторно запустить dedicated candidate workflow, Fast/static и Integration/filesystem на exact merged HEAD.
4. Обновить Client Whitelist checkpoint: новая base SHA, merge SHA, tests/run IDs, изменившийся scope.

### Оставшаяся работа

1. Проверить полный список user-facing writer entrypoints: candidate-backed path, build-only path, standalone DLC --apply, provider/source edits, Generation source switching, source-auto-update promotion/rollback.
2. Закрыть gap source-auto-update: active Panel template synchronization после локального promotion сейчас отдельный preview/apply flow. Решить, должен ли он сохранять/использовать тот же candidate record; если да — реализовать тот же digest/precondition contract без заявления remote/local atomicity.
3. Перепроверить lock graph: каждый writer использует согласованный resource lock set и стабильный порядок; исключить обходы и nested flock.
4. Только после acceptance WL-01..WL-03 завершить WL-04: интегрировать client-update в единый typed Action registry/dispatcher, мигрировать конкретную menu route и CLI route. Plan → confirm → revalidate → apply → verify → recovery должны быть связаны одним operation identity/digest.
5. Dispatcher migration не должна менять семантику preview/apply, обходить confirmation, делать скрытый Panel PATCH или превращать remote API в часть локально-атомарной транзакции.
6. Добавить action contract, menu visibility/state, PTY/i18n и negative tests. OFF/ACTIVE/RECOVERY_REQUIRED должны показываться по фактическому lifecycle state.
7. Проверить legacy direct routes и доказать, что ни один пользовательский путь не обходит candidate workflow.

### Ограничения

- Не трогать lib/ownership/** и ownership creator paths Agent 1.
- Не трогать Backup/Restore files Agent 3.
- Не включать/менять Client Whitelist на production Panel или VPS.
- Не редактировать shared CI scripts/test manifest без отдельного согласования.
- Не заявлять cross-filesystem/remote-Panel atomicity.

### Definition of Done

- Все реальные writers проходят через один accepted candidate lifecycle или имеют документированное и доказанное безопасное исключение.
- Active Panel sync использует тот же bound candidate либо явно признан отдельным, безопасно согласованным resource workflow.
- WL-04 action/dispatcher/menu/CLI migration завершена с full regression coverage.
- Exact-head candidate, Fast/static, Integration/filesystem и targeted tests SUCCESS.
- Нет production acceptance claim без отдельной staging проверки.

---

## 3. Agent 3 — Backup / Restore transaction lifecycle

**Рабочая ветка:** feature/backup-restore-transaction-lifecycle  
**PR:** #32  
**Текущий branch HEAD:** 710d448c52109434c495b519e8b5f745907bfb32  
**Старый recorded baseline:** 7e55e49f06ba66af46ebbed71ef15cd4091fd4eb  
**Новый integration baseline:** 762ad4eff77e848574586807f0e0071542355ddf

**CI на текущем HEAD до синхронизации:**
- Push shell checks #49932271918 — SUCCESS.
- PR shell checks #49932281358 — SUCCESS.
- Ранее code/test HEAD 55f6ff6f0b3372fe369733ebf9aa30641f870887 проходил Fast/static + Integration/filesystem. Текущий 710d448c — checkpoint/source-inventory increment, не новый restore apply acceptance.

### Что уже сделано

- Descriptor-bound archive validation, canonical manifest и bounded resource limits.
- Read-only Observe/Plan/Revalidate.
- Private descriptor-relative stage extraction.
- Verified current-state snapshot.
- Journaled preparation coordinator до PREPARED.
- Read-only recovery evidence inspector.
- Parent/child artifact identity binding.
- Backup-only reconcile не удаляет и не поглощает Restore evidence.

**Restore по-прежнему DISABLED.** Planner всегда возвращает apply_ready=false. CLI/UI не должны запускать apply.

### Первые действия

1. Синхронизировать рабочую ветку с актуальным integration HEAD 762ad4e через обычный merge/rebase; проверить diff и все конфликты.
2. Не заменять текущую descriptor-bound реализацию старой упрощённой extraction logic из закрытых PR #4/#5.
3. Повторить exact-head archive, plan, snapshot, prepare, recovery, journal и full shell tests после синхронизации.
4. Обновить PR #32/checkpoint: актуальная base SHA, integration merge SHA, точные CI run IDs.

### Оставшаяся работа — закрыть apply/recovery, а не UI

1. Restart rediscovery: после процесса/системного рестарта безопасно восстановить archive identity, immutable plan, allowlist и operation context. Нельзя полагаться на то, что вызывающая сторона повторно передаст исходный open archive FD/plan.
2. Destination-local publication: descriptor-relative no-follow проверка destination root/parent, повторная проверка inode/device/mode/owner и CAS before-state; запись во временный файл/каталог на той же FS, read-back/hash, atomic replace/rename и fsync parent.
3. Per-resource journal: до каждого destination mutation устойчиво фиксировать intent и immutable resource identity; после операции фиксировать verified result. Чётко различать PREPARED/APPLYING/COMMITTED/ROLLED_BACK/RECOVERY_REQUIRED.
4. Crash-window classification: для каждого target определить исход после падения до rename, после rename, после fsync и до journal update. Recovery должна идентифицировать состояние по digest + inode/device + journal evidence.
5. Rollback/recovery executor: reverse-order compensation, idempotent retry, preservation of backups/stages/snapshot on uncertainty. Нельзя удалять evidence, пока commit/rollback outcome не доказан.
6. Absent targets: не создавать target без явной owner/group/mode policy. До реализации — блокировать apply для absent targets.
7. Concurrent writers: все managed targets сериализуются по deterministic lock order; перед публикацией повторяется Observe/Plan/Revalidate.
8. Result contract: typed per-resource outcomes и aggregate VERIFIED/PARTIAL/RECOVERY_REQUIRED; не выдавать success при неясном результате.
9. Fault injection: заменить/подменить parent/target, symlink/FIFO/hardlink, stale digest, crash на каждой durability boundary, file/dir fsync failure, journal publication uncertainty, partial rollback, retry после restart, concurrent apply/recovery.
10. Disposable VM acceptance только после полного automated matrix. Production VPS/live backup не использовать.

### Ограничения

- Не менять Client Whitelist или Ownership files.
- Не менять GeoIP transaction files.
- Не включать Restore, не подключать restore apply к modules/07-backup.sh, Management UI, action registry или CLI до полного acceptance.
- Не менять существующую Backup creation semantics без отдельного scope.
- Не выполнять реальные restore, Docker/DB/volume/service/firewall mutation.

### Definition of Done

- Restart recovery самостоятельно rediscover-ит immutable operation evidence.
- Destination apply и rollback полностью descriptor-relative, crash-consistent и fault-tested.
- Exact resource identities, backups и snapshots проверяются до и после publication.
- PARTIAL/RECOVERY_REQUIRED корректно сохраняются и восстанавливаются при retry.
- Disposable VM interruption/recovery acceptance пройдена.
- Exact-head Fast/static, Integration/filesystem и targeted backup/restore workflows SUCCESS.
- Только после этого можно предложить отдельный Restore enablement PR; текущий PR #32 остаётся Draft до тех пор.

---

## 4. Branch cleanup — подтверждённая классификация

### Можно удалить: refs стали избыточными, код/история сохранены в более новой ветке

| Branch | Почему безопасно |
|---|---|
| feature/geoip-transaction-fs-hardening | PR #30 merged; branch HEAD — ancestor integration |
| feature/geoip-transaction-lifecycle | PR #31 merged; branch HEAD — ancestor integration |
| feature/backup-restore-integration | PR #5 закрыт как уже интегрированный; compare: 0 ahead, 3377 behind |
| docs/remnawave-live-acceptance | PR #13 merged в feature/remnawave-user-migration; source HEAD — ancestor destination branch |
| fix/warp-skip-and-redirect-all | полный commit history содержится в fix/warp-local-panel-api |
| test/warp-positive-path | полный commit history содержится в fix/warp-local-panel-api |

Для последних двух Warp веток сохранять fix/warp-local-panel-api: она на 19 commits опережает fix/warp-skip-and-redirect-all и включает её историю. Саму fix/warp-local-panel-api не удалять: она ещё diverged от integration и содержит уникальные изменения.

### Пока не удалять

| Branch | Причина |
|---|---|
| feature/client-whitelist-all-input-plan | PR #33 закрыт как superseded, но branch содержит отдельный старый WL-01 module/test. Оставить архивом до окончательного WL acceptance Agent 2 |
| feature/domain-route-inspector-mvp | base для открытых PR #15 и #16 |
| feature/mtproxyl-runtime-inspector | base для открытого PR #17 |
| feature/sni-cutover-manager-design | base для открытого PR #18 |
| feature/installer-menu-routing-protection | PR #15 содержит уникальные изменения Config Profile inspector/nftables Guard; mergeability false |
| feature/remnawave-fingerprint-hardening | остался отдельный README commit, который не включён в current integration; сначала сохранить/сверить этот diff |
| feature/remnawave-user-migration | самостоятельный живой workstream |
| fix/warp-local-panel-api | единственная полная ветка Warp fix из текущего набора |
| feature/client-whitelist-transaction-lifecycle | рабочая ветка Agent 2 |
| feature/backup-restore-transaction-lifecycle | рабочая ветка Agent 3 / PR #32 |
| feature/ownership-provenance-lifecycle | новая рабочая ветка Agent 1 |
| feature/mtproxyl-haproxy-nginx-inspector, main | integration и default branch |

fix/backup-restore-bootstrap-clean-final отсутствует в текущем branch listing; не пытаться удалять или восстанавливать её по старому checkpoint.

### Execution note

В этой задаче ветки не удалялись. Установленный GitHub action набор не предоставляет delete-ref/delete-branch операции. Таблица выше — проверенный список refs, которые можно удалить через GitHub UI/CLI после проверки, что их HEAD не используется локальной рабочей копией другого агента. Не заменять удаление force-update/перемещением refs.

---

## 5. Координация, порядок и сдача

- Agent 1 — только lib/ownership/** и согласованные ownership creator paths; не трогает Backup/Restore и lib/routing/**.
- Agent 2 — только Client Whitelist/source update lifecycle и его tests/workflow; не трогает lib/ownership/** и lib/backup_*.py.
- Agent 3 — только Backup/Restore transaction files, modules/07-backup.sh и соответствующие tests; не трогает lib/ownership/** и lib/routing/**.
- Все три агента работают в отдельных branches. Любое расширение scope или общий файл согласовать заранее.
- Ни один агент не закрывает/не мержит PR #18, #15, #32 или чужие PR.
- Когда vertical slice готов, агент публикует checkpoint и exact CI. Только затем создаётся/обновляется PR в feature/mtproxyl-haproxy-nginx-inspector.


---

## Current handoff update — 2026-12-21

The authoritative integration checkpoint is canonical HEAD 965f1ac85db5618b41597a2e427c2531779d9e7a on feature/mtproxyl-haproxy-nginx-inspector.

### Agent 1 — Ownership

- PR #35 remains OPEN on feature/ownership-provenance-lifecycle at 3533f5ab105ebcdd0d7653ebb16518632c08088b.
- Do not merge. VM-01…VM-08 are NOT RUN. Continue code review, static tests, fixture coverage, runner hardening and runbook preparation only.
- No systemd ownership lifecycle change on production VPS and no disposable-VM acceptance without a separate user decision.

### Agent 2 — Client Whitelist

- PR #36 remains OPEN / Draft at 2795c095ce6ae061c79ef18a08bfc7325957887a.
- #38 and #39 remain candidate-only. Do not merge candidate history wholesale.
- Preserve all required WL lifecycle corrections and nine joint Ownership/Whitelist scenarios; do not repeat already accepted WL-01…WL-04 absent a proven defect.

### Agent 3 — Backup / Restore

- PR #32 is CLOSED / MERGED at 73000da723a5c9ae449f259f6ec5e33139f90ce6.
- Restore Apply remains DISABLED / NOT ACCEPTED. The seven transaction fixture suites are CI coverage only. No live restore, production VPS, or disposable-VM acceptance occurred.

### Shared controls

- Current exact HEAD is listed above. The integrated P0 uninstall bootstrap fix, AUD-06 producer/Compose gate and eGamesAPI/transitive helper source pins are CI-green at source and post-merge HEADs as recorded in BRANCH_CONSOLIDATION_AND_EXECUTION_PLAN_2026-12-21.md.
- Use exact current branch and PR SHA before every operation. No force-push or branch history rewrite.
- PR #15–#18 remain a separate legacy ingress/SNI chain; do not delete their base branches until their unique code is separately reviewed.
- Branch deletion is not available through the connected GitHub action set in this session. Use the safe-to-delete list in the consolidation plan only after fresh compare and local-agent dependency confirmation.
- Production VPS/VM mutation remains prohibited by this handoff. Disposable-VM testing requires the explicit gate decision.


---

## Current GitHub handoff — after PR #54, 2026-12-21

The authoritative canonical Integration HEAD is now
\`12f64cd5d010eb76abe4e7032ff0f65684924850\`. PR #54 merged the current
consolidation/runbook docs; its post-merge shell CI passed both required jobs.

### Agent 1 — Ownership
- PR #35 remains OPEN/unmerged at
  \`ebddce124cd4c9b087fa774b13ce299069e91086\`.
- It is 276 commits ahead / 58 behind canonical, merge base
  \`f86896a2bec9b007b677082a3578b5ee781ccdf5\`, and GitHub reports dirty.
- Runbook-only refresh CI passed (\`50860334637\`). VM-01…VM-08 remain NOT
  RUN. Do static/fixture work and runner/runbook improvements only. No
  production systemd lifecycle operation. Disposable VM requires separate
  user authorization.

### Agent 2 — Client Whitelist
- PR #36 remains OPEN / Draft at
  \`2795c095ce6ae061c79ef18a08bfc7325957887a\`.
- #38/#39 remain candidate-only; #39 HEAD
  \`36274d560d04f95c98cd6dc6e85aff9207d6f21e\`.
- The candidate checkpoint explicitly marks all nine joint scenarios
  BLOCKED / NOT RUN. Preserve the nested recovery lock, sealed-bundle retry,
  post-sync lifecycle CAS, Response Rules format binding, lock parity,
  artifact-pair recovery and cleanup-failure recovery. Do not move candidate
  history wholesale into canonical.

### Agent 3 — Backup / Restore
- The seven transaction fixture suites are registered in canonical CI.
- Restore Apply remains DISABLED / NOT ACCEPTED. No application restore,
  production VPS operation, or disposable-VM acceptance has occurred.

### Shared controls
- The source consolidation refs are 0 ahead / 0 changed files against
  canonical after merge; their branches are safe candidates for removal only
  after local/external agent checkout dependency is checked. The connected
  action set does not expose branch deletion.
- PR #15–#18 remain a legacy ingress/SNI dependency chain. Audit every
  branch's unique commits and dependency direction before merge/deletion.
- No force-push, no production VPS or VM operation, no Restore Apply.
