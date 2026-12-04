# Снимок состояния веток — 4 декабря 2026

**Репозиторий:** `brusvv/server-deployment`  
**Снято:** 2026-12-04  
**Рабочий кандидат:** `test/ci-suite-separation`  
**HEAD кандидата:** `990a917a8ec857db04cd67b19cdb73050daa0dfc`

> Это снимок GitHub refs и открытых/закрытых PR на момент проверки. Он не заменяет сравнение ancestry, unique commits и файловых diff. По этому снимку не выполнялись merge, закрытие PR, удаление веток или перемещение refs.

## 1. Текущие ветки

На момент запроса GitHub вернул **16 веток**. Первоначальная инвентаризация в основном аудите содержала 15 refs; разница объясняется появлением `test/ci-suite-separation`.

| Ветка | HEAD SHA |
|---|---|
| `docs/structured-documentation` | `51aa9b04cfedfa1d015c106651704a323b44c31e` |
| `feature/backup-restore-integration` | `8701b8c0fdc3278863834f1184bf4d8b8bd9c215` |
| `feature/haproxy-port-discovery` | `9936650d503fb14770e7012635ab99447346921c` |
| `feature/http-redirect-selfsteal-website` | `9f847e0f6e042d5843a30d354de2db303de7b83d` |
| `feature/remnawave-cascade-bridge` | `455ec8058e3890008e9aaeb0d56040c552b1a10d` |
| `feature/remnawave-fingerprint-hardening` | `45cd7923e46c250bcd3fb3a3fc26f1078ed8ef48` |
| `feature/remnawave-user-migration` | `9cbbb9b1d4aa87f1e8ab423572aa0bd6f8eaf1b2` |
| `fix/backup-restore-bootstrap-clean-final` | `3f117dc549f0d21dbc67c1ed3f432fa685774a77` |
| `fix/backup-restore-bootstrap-final` | `09ebd1f9846ffbcb53755bc0aca5516157bb74d1` |
| `fix/backup-restore-bootstrap-safety` | `788d2fa6df51ca703a478767bc5aa37c52d4345c` |
| `fix/backup-restore-bootstrap-safety-clean` | `a6d78197ddf987a64d28acefd0fa0a9d1bab3234` |
| `fix/warp-local-panel-api` | `0fd628cc594d556ff102be17ba08f5c6ed1a745c` |
| `fix/warp-skip-and-redirect-all` | `c2dc8114980a60d528b4443eecbfbc57ffa4ee92` |
| `main` | `099b32315a513649778a705dc92be6fe608b759a` |
| `test/ci-suite-separation` | `990a917a8ec857db04cd67b19cdb73050daa0dfc` |
| `test/warp-positive-path` | `c7fcb3ba0ef2798334a24cc70be2be4019c66c5b` |

## 2. Pull requests

| PR | State | Head → base | Интерпретация |
|---|---|---|---|
| [#5 Integrate hardened backup and restore workflow](https://github.com/brusvv/server-deployment/pull/5) | Open | `feature/backup-restore-integration` → `feature/remnawave-fingerprint-hardening` | Не считать слитым. Проверить, нужен ли этот PR при сохранении текущей интеграционной линии и какие unique commits он содержит. |
| [#4 Harden project backup, restore and bootstrap](https://github.com/brusvv/server-deployment/pull/4) | Open | `fix/backup-restore-bootstrap-clean-final` → `feature/remnawave-fingerprint-hardening` | Открытый PR от отдельной fix-ветки. Не закрывать и не вливать без сравнения уникальных изменений. |
| #3 | Closed, not merged | `fix/backup-restore-bootstrap-final` → `feature/remnawave-fingerprint-hardening` | Исторический закрытый PR. |
| #2 | Closed, not merged | `fix/backup-restore-bootstrap-safety-clean` → `feature/remnawave-fingerprint-hardening` | Исторический закрытый PR. |
| #1 | Closed, not merged | `fix/backup-restore-bootstrap-safety` → `feature/remnawave-fingerprint-hardening` | Исторический закрытый PR. |

## 3. Проверка CI кандидата

Для HEAD `926383d4ff18957c14bb5c7540aa16f1df183d21` обнаружен GitHub Actions run [#47248160226](https://github.com/brusvv/server-deployment/actions/runs/47248160226), workflow `shell checks`, событие `push`.

На момент получения снимка:
- run status: `pending`;
- conclusion: отсутствует;
- jobs: ещё не созданы/не возвращены API.

Предыдущий exact SHA `c63ff3c95f2406ba8d2d544458315b3427866b90` имеет успешный run [#47248040304](https://github.com/brusvv/server-deployment/actions/runs/47248040304) с обоими jobs. Этот результат не переносится автоматически на последующие SHA.

## 4. Что делать дальше

1. Повторно проверить run #47248160226 и получить логи обоих jobs после появления.
2. Сравнить PR #5 и #4 с актуальной интеграционной линией по unique commits и diff; не делать выводов только по состоянию PR.
3. Отдельно разобрать WARP и migration ветки на предмет выборочного переноса.
4. Не удалять ветки, не закрывать PR и не менять `main`, пока не подтверждены provenance, уникальные изменения, требуемая приёмка и целевой integration SHA.
5. Вернуться к P0 acceptance из `TEST_CATALOG.md`: Standard, Extended, Cascade A→B и Backup/Restore fault injection.

## 5. Границы достоверности

- HEAD SHA, список веток, PR state и CI run status получены из GitHub API в момент снимка.
- Этот документ не утверждает ahead/behind, ancestry или отсутствие уникальных коммитов: эти сравнения в рамках данного снимка не выполнялись.
- Открытый PR не означает, что его изменения должны быть включены; закрытый PR не означает, что ветка безопасна для удаления.
- Исторический список из 15 refs в предыдущих документах не переписывается: он остаётся корректным для даты первоначального аудита.
## 6. Повторная проверка после создания снимка

После фиксации этого документа и ссылки в индексе ветка-кандидат продвинулась двумя документационными коммитами:

- `3888ef0bdcf5858a20f8f0bd5f860a674352a356` — добавлен этот снимок;
- `ac417a8cabc1fe173b784907e6c0bc4e166c0f9` — снимок добавлен в индекс.

Текущий HEAD на момент повторной проверки: `ac417a8cabc1fe173b784907e6c0bc4e166c0f9`.

GitHub Actions run [#47248760909](https://github.com/brusvv/server-deployment/actions/runs/47248760909) завершился `success` на этом exact SHA:
- Fast and static regressions — success;
- Integration and filesystem regressions — success.

### 6.1 Проверка ancestry и открытых PR

Повторное сравнение refs показало:

- `feature/backup-restore-integration` является предком кандидата: 152 коммита позади кандидата, уникальных коммитов относительно кандидата нет. PR #5 не содержит изменений, отсутствующих в текущем candidate ancestry.
- `fix/backup-restore-bootstrap-clean-final` разошлась с кандидатом: 12 уникальных коммитов на fix-ветке и 244 коммита на candidate стороне от общего предка. Файлы PR #4 — старые варианты backup module/manager и тестов. Текущий candidate содержит расширенную реализацию: независимый `BACKUP_SOURCE_DIR`, проверки обоих каталогов и symlink, более полный inventory/validation CLI, а также более строгие extraction flags. В PR #4 нет основания переносить весь набор повторно.
- `fix/warp-skip-and-redirect-all` имеет 3 уникальных коммита относительно общего предка кандидата; изменения включают специальный режим `HTTP_REDIRECT_DOMAINS=all` и дополнительные проверки.
- `fix/warp-local-panel-api` имеет 22 уникальных коммита относительно общего предка кандидата; кроме redirect/skip, содержит local Panel API и read-only Config Profile inspection. Это кандидат на выборочный перенос, не на merge всей ветки.
- `feature/remnawave-user-migration` имеет 23 уникальных коммита относительно общего предка кандидата и остаётся отдельным функциональным блоком с миграционными рисками, описанными в основном аудите.
- `feature/haproxy-port-discovery`, `feature/http-redirect-selfsteal-website` и `feature/remnawave-cascade-bridge` на момент сравнения были предками candidate branch; их HEAD не содержит изменений поверх кандидата.

PR #5 и #4 по-прежнему открыты. Состояние PR не изменялось. Никакие ветки не сливались и не удалялись.

### 6.2 Ограничения

Ancestry compare подтверждает наличие/отсутствие уникальных коммитов, но сам по себе не доказывает runtime-корректность кода. Вывод о Backup/Restore дополнительно основан на сравнении текущих файлов candidate и PR #4. WARP изменения ещё не перенесены; для них требуется отдельный patch с сохранением тестов текущей ветки.


## 7. Актуализация после продолжения аудита — 04.12.2026

GitHub API повторно вернул **16 веток**. PR state не изменился: #4 и #5 открыты; #1–#3 закрыты без merge. Ни один PR не закрывался, ни одна ветка не удалялась, `main` не изменялся.

### Текущие рабочие refs

- Candidate `test/ci-suite-separation`: HEAD `71ec19939f434f5cce3c508ed8e0ea9d055270d5`. Fast/static и integration/filesystem jobs прошли на exact SHA `71ec19939f434f5cce3c508ed8e0ea9d055270d5` в run [#47266147351](https://github.com/brusvv/server-deployment/actions/runs/47266147351). После него manifest обновлён документационным коммитом; manifest фиксирует PASS с last_verified_sha `71ec199...`.
- Fingerprint branch `feature/remnawave-fingerprint-hardening`: HEAD `45cd7923e46c250bcd3fb3a3fc26f1078ed8ef48`; исправлены неверные ссылки README на несуществующую `feature/menu-redesign`. Это документационный commit.
- Migration branch `feature/remnawave-user-migration`: HEAD `9cbbb9b1d4aa87f1e8ab423572aa0bd6f8eaf1b2`; добавлены mock API fixtures и отдельный workflow. Run [#47265781173](https://github.com/brusvv/server-deployment/actions/runs/47265781173) и shell checks [#47265781335](https://github.com/brusvv/server-deployment/actions/runs/47265781335) — success на exact HEAD.

### Migration branch comparison

Относительно candidate `test/ci-suite-separation` migration branch расходится от общего предка: **34 commits ahead / 408 behind**. Она остаётся изолированной. Добавленные fixtures подтверждают dry-run, partial Apply/retry, reconciliation, conflict, missing squad и журнал/временные credentials permissions; live Panel API/schema acceptance и адаптация к текущему multilingual manager ещё не выполнены.

### Ограничения

CI и mock API fixtures не заменяют чистые Ubuntu VM, disposable Remnawave Panel, реальную проверку eGamesAPI, Cloudflare egress, WARP routing или production cascade acceptance. Все эти направления остаются отдельными acceptance задачами.


## 8. Branch cleanup assessment — 04.12.2026

Fresh GitHub refs/PR inventory и compare против candidate HEAD `e12ddc68b0d009e23733557f125e562999d65e2d` выполнены. Cleanup matrix находится в `BRANCH_AUDIT_AND_CONSOLIDATION_PLAN.md`, раздел 19.

Краткий итог: четыре ancestry refs (`docs/structured-documentation`, `feature/haproxy-port-discovery`, `feature/http-redirect-selfsteal-website`, `feature/remnawave-cascade-bridge`) имеют 0 unique commits и являются кандидатами на удаление. Backup/Restore refs #1–#3 закрытых PR также можно рассматривать после финальной сверки; #4 и #5 остаются связаны с открытыми PR. WARP, fingerprint и User Migration ветки сохраняются. Ни одна ветка не удалена, PR state не изменён, `main` не изменён.

После cleanup audit commit candidate HEAD: `990a917a8ec857db04cd67b19cdb73050daa0dfc`. Shell checks на предыдущем exact code/docs HEAD `e12ddc68b0d009e23733557f125e562999d65e2d` завершились success в run [#47266266003](https://github.com/brusvv/server-deployment/actions/runs/47266266003). Последний полный fast/static + integration CI подтверждён на `71ec19939f434f5cce3c508ed8e0ea9d055270d5`, run [#47266147351](https://github.com/brusvv/server-deployment/actions/runs/47266147351). Последующий diff документальный; новую полную CI-проверку после cleanup matrix не считать выполненной до отдельного run.
