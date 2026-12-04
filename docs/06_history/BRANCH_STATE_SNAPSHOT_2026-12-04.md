# Снимок состояния веток — 4 декабря 2026

**Репозиторий:** `brusvv/server-deployment`  
**Снято:** 2026-12-04  
**Рабочий кандидат:** `test/ci-suite-separation`  
**HEAD кандидата:** `926383d4ff18957c14bb5c7540aa16f1df183d21`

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
| `feature/remnawave-fingerprint-hardening` | `8f42937b75534109db790ac8cad50553035adf22` |
| `feature/remnawave-user-migration` | `ef586b1afbb64c78a2085c9c330c125f65849e51` |
| `fix/backup-restore-bootstrap-clean-final` | `3f117dc549f0d21dbc67c1ed3f432fa685774a77` |
| `fix/backup-restore-bootstrap-final` | `09ebd1f9846ffbcb53755bc0aca5516157bb74d1` |
| `fix/backup-restore-bootstrap-safety` | `788d2fa6df51ca703a478767bc5aa37c52d4345c` |
| `fix/backup-restore-bootstrap-safety-clean` | `a6d78197ddf987a64d28acefd0fa0a9d1bab3234` |
| `fix/warp-local-panel-api` | `0fd628cc594d556ff102be17ba08f5c6ed1a745c` |
| `fix/warp-skip-and-redirect-all` | `c2dc8114980a60d528b4443eecbfbc57ffa4ee92` |
| `main` | `099b32315a513649778a705dc92be6fe608b759a` |
| `test/ci-suite-separation` | `926383d4ff18957c14bb5c7540aa16f1df183d21` |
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
