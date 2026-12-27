> **Historical archive notice:** Imported from `feature/remnawave-user-migration` during branch consolidation on 2026-12-27. This document preserves provenance and historical evidence only. It is not a statement of current implementation, CI, review, or runtime acceptance. Verify current source and exact-head evidence before relying on any procedure.

# Remnawave User Migration — Live Acceptance Runbook

**Статус:** подготовка сценария; live acceptance ещё не выполнялся.  

> **Текущий статус на 2026-12-08: BLOCKED / NOT RUN.** Сейчас нет доступной изолированной тестовой инфраструктуры для live acceptance. Это не ошибка тестов и не PASS: проверка отложена до появления disposable Remnawave Panel environment. До этого момента не запускать Apply и не подменять live acceptance mock fixtures.

### Отложенная проверка — возобновить при появлении тестовой среды

- [ ] Подготовить изолированную source Remnawave Panel с отдельной БД и только синтетическими пользователями.
- [ ] Подготовить изолированную target Remnawave Panel с отдельной БД и зафиксировать точную версию Panel.
- [ ] Подтвердить, что обе панели, домены, БД, API tokens и учётные записи не связаны с production.
- [ ] Сделать и проверить восстанавливаемые snapshots/backup обеих тестовых БД.
- [ ] Выполнить Gate A: сверить реальные endpoints, token scopes, JSON response envelope и типы полей с текущим migration client.
- [ ] Выполнить Gate B: Dry-run, убедиться в отсутствии POST, journal и изменений target.
- [ ] Только после PASS предыдущих gates выполнить Gate C: Apply на disposable target.
- [ ] Выполнить Gate D: сверить все поля пользователей, Internal Squad membership, подписки и фактическое подключение тестовых клиентов.
- [ ] Выполнить Gate E: повторный запуск без дублей и негативную проверку конфликтующего пользователя.
- [ ] Выполнить Gate F: отсутствие соответствующей Internal Squad должно остановить миграцию до первого POST.
- [ ] Сохранить redacted evidence, версии и commit SHA; отозвать тестовый API token и уничтожить/восстановить disposable target.

**Критерий снятия BLOCKED:** тестовая среда действительно изолирована и доступна, все перечисленные gates выполнены, результаты зафиксированы. До этого итоговый статус остаётся `INCOMPLETE — environment or evidence missing`.

**Целевая ветка:** `feature/remnawave-user-migration`.  
**Область:** проверка совместимости миграционного клиента с конкретной версией Remnawave Panel на изолированной тестовой среде.

> Этот runbook не является разрешением запускать Apply на рабочей панели. До прохождения всех preflight gates запрещено подключать production source/target, использовать production API token или реальные учётные записи.

## 1. Что уже доказано, а что нет

### Доказано автоматическими mock fixtures

- Dry-run не отправляет POST и не создаёт журнал.
- Apply сериализуется per-target через `flock`.
- После получения блокировки target reconciliation выполняется повторно.
- Частичный Apply, потерянный POST response, malformed 2xx, конфликт существующей записи, ошибки append/fsync и повреждённый JSONL обрабатываются fail-closed.
- Повторный запуск сверяет найденного пользователя по полям CreateUser и Internal Squad membership до пропуска записи.
- Dedicated migration workflow, fast/static и integration/filesystem CI прошли на merge commit `24c8a4ccb71a8d5580fee1aea198b84164bbbfb7`.

### Не доказано

- Реальная совместимость полей CreateUser и ответов API с конкретной версией Remnawave Panel.
- Фактические scopes и поведение API token на целевой панели.
- Формат и точность дат, числовых полей, protocol credentials и Internal Squad membership в реальном API.
- Корректность пользовательских подписок и подключений после миграции.
- Поведение на реальном Docker/PostgreSQL source экземпляре.

Mock fixtures не заменяют эти проверки.

## 2. Обязательные условия среды

Перед тестом должны быть подготовлены:

1. **Изолированная source Panel** — отдельный Remnawave экземпляр с отдельной БД и тестовыми пользователями. Не production backup с реальными секретами.
2. **Изолированная target Panel** — отдельный Remnawave экземпляр той версии, которую планируется поддерживать.
3. Отдельные тестовые домены/адреса и TLS, доступные с migration host.
4. Отдельный API token target Panel с минимальными scopes:
   - `users:create`
   - `users:by-username`
   - `users:by-short-uuid`
   - `internal-squads:list`
5. На target заранее создана Internal Squad с тем же именем, что и тестовая squad source.
6. Снимки/backup обеих тестовых БД до начала испытаний.
7. Доступ к журналу миграции и возможность уничтожить target целиком после испытания.

Если невозможно подтвердить, что обе панели и их БД изолированы от production, тест не начинать.

## 3. Минимальный тестовый набор

Создать в source Panel синтетические записи, не содержащие реальных пользовательских данных:

| Fixture | Что должно быть представлено | Что проверяем |
|---|---|---|
| LIVE-A | VLESS, активный статус, срок действия, traffic limit, Internal Squad | Базовый CreateUser и membership |
| LIVE-B | Trojan и Shadowsocks credentials, email/description/tag | Перенос разных protocol fields и metadata |
| LIVE-C | HWID device limit, Telegram ID, traffic strategy/reset date | Необязательные и числовые поля |
| LIVE-D | Disabled/expired user с валидным expireAt | Статус и дата окончания |
| LIVE-E | Пользователь без optional metadata | Пропуск NULL, отсутствие подстановки нулей |

Если конкретная версия Panel не позволяет создать запись с одним из указанных сочетаний, зафиксировать ограничение; не подменять его выдуманным успешным результатом.

Для проверки squad mapping использовать одну заранее созданную Internal Squad с совпадающим именем. Отдельный негативный прогон должен использовать target без такой squad и подтвердить остановку до первого POST.

## 4. Этап A — зафиксировать API contract

До Apply сохранить следующие сведения в отчёте:

- Версия Remnawave Panel и дата/время теста.
- Версия migration branch и точный commit SHA.
- Набор scopes токена (сам token не сохранять).
- HTTP status и безопасно очищенные схемы ответов:
  - `GET /api/internal-squads`
  - `GET /api/users/by-username/{username}`
  - `GET /api/users/by-short-uuid/{shortUuid}`
- Наличие ожидаемых путей JSON:
  - `.response.internalSquads[]`
  - `.response.id`
  - `.response.expireAt`
  - `.response.activeInternalSquads[].uuid`
- Тип `.response.id` (текущий код ожидает JSON number в безопасном диапазоне JavaScript).
- Фактические типы и представление полей дат, лимитов и credentials.

Не сохранять Authorization header, API token, VLESS UUID, Trojan password, Shadowsocks password, short UUID, реальные email/Telegram ID или полные тела ответов с credentials. Для доказательств использовать redacted JSON schema и synthetic accounts.

**Gate A — PASS:** все endpoint paths, scopes, response envelope и обязательные поля совпадают с ожиданиями кода.  
**Gate A — FAIL:** любой endpoint недоступен, структура ответа отличается или нужный scope не подтверждён. До исправления/адаптации кода Apply запрещён.

## 5. Этап B — read-only и Dry-run

1. Убедиться, что target не содержит тестовых usernames и short UUID.
2. Выполнить migration module в режиме Dry-run.
3. Проверить, что число подготовленных payloads равно числу тестовых source users.
4. Проверить сопоставление Internal Squad по имени и UUID target squad.
5. Проверить, что Dry-run не создал:
   - target users;
   - POST запросов;
   - migration journal;
   - lock file.
6. Проверить, что в терминальном выводе и временных логах нет токена или protocol credentials.

**Gate B — PASS:** все записи прошли подготовку, target state не изменился, POST отсутствуют, journal/lock не появились.

## 6. Этап C — Apply на disposable target

Apply допускается только после Gate A и Gate B.

1. Повторно проверить hostname target и убедиться, что это disposable Panel.
2. Убедиться, что target backup/snapshot завершён.
3. Запустить Apply и вручную подтвердить `yes`.
4. Дождаться завершения процесса, не прерывать его без необходимости.
5. Проверить JSONL journal:
   - каталог `0700`;
   - файл `0600`;
   - одна запись на каждый созданный или reconciled user;
   - статусы соответствуют результату;
   - отсутствуют credentials и API token.
6. Сверить количество созданных пользователей и membership на target.

Не запускать параллельно второй Apply для той же target Panel.

## 7. Этап D — проверка результата в Panel

Для каждого synthetic user сравнить source и target:

- username и status;
- expireAt;
- shortUuid;
- VLESS UUID;
- Trojan password;
- Shadowsocks password;
- trafficLimitBytes и trafficLimitStrategy;
- lastTrafficResetAt;
- description и tag;
- email и Telegram ID;
- hwidDeviceLimit;
- Internal Squad membership.

Значения credentials сверять внутри защищённой тестовой среды; не копировать их в PR, CI logs или отчёт.

Отдельно проверить:

1. Сгенерированную подписку каждого тестового пользователя.
2. Наличие ожидаемых протоколов и корректных ссылок/параметров подключения.
3. Фактическое подключение тестового клиента к disposable node.
4. Отображение статуса, срока действия и лимита в Panel.
5. Что перенос не создавал и не менял ноды, inbound, host settings или конфигурацию панели — эти объекты вне scope миграции.

**Gate D — PASS:** значения и подписки соответствуют source, а тестовые клиенты подключаются. Одного совпадения записей API недостаточно.

## 8. Этап E — повторный запуск и conflict safety

1. Повторить Dry-run и Apply на том же target.
2. Убедиться, что совпадающие записи получают `RECONCILED`, а не создаются повторно.
3. Сверить количество target users до и после повторного запуска: оно не должно увеличиться.
4. На disposable target вручную изменить одно безопасное поле одного synthetic user (например, description).
5. Повторить migration preflight.
6. Убедиться, что обнаружено несовпадение и процесс останавливается до новых POST.
7. Восстановить disposable fixture из snapshot или пересоздать target перед следующими испытаниями.

Не использовать для conflict test реальные аккаунты и не изменять credentials существующего пользователя.

## 9. Этап F — negative squad mapping

1. Подготовить чистый disposable target без Internal Squad с нужным именем.
2. Запустить migration до этапа подтверждения Apply.
3. Убедиться, что preflight сообщает об отсутствующей squad и прекращает работу.
4. Проверить отсутствие POST, journal и target users.

**PASS:** отсутствие squad блокирует миграцию до первой записи.

## 10. Критерии итогового решения

| Gate | Условие PASS | Если FAIL |
|---|---|---|
| A — API contract | API и JSON schema соответствуют коду | Исправить адаптер/контракт, повторить с начала |
| B — Dry-run | Нет изменений, ошибок и секретов в логах | Не выполнять Apply |
| C — Apply | Созданы только ожидаемые synthetic users | Остановить тест, сохранить evidence, не повторять вслепую |
| D — subscriptions | Поля, squad и подключения корректны | Не считать миграцию принятой |
| E — idempotency/conflict | Нет дублей; mismatch блокирует POST | Блокирующий дефект |
| F — squad mapping | Missing squad блокирует запись | Блокирующий дефект |

Итоговый статус может быть только одним из:

- `PASS — disposable live acceptance completed`
- `FAIL — blocking issue found`
- `INCOMPLETE — environment or evidence missing`

Даже полный PASS на одной версии Panel подтверждает только эту протестированную версию и конфигурацию. Поддержку других версий нужно проверять отдельно.

## 11. Очистка и сохранение доказательств

После испытания:

- Сохранить commit SHA, версию Panel, даты, результаты gates и redacted journal.
- Не публиковать токены, credentials, реальные user IDs и полные API payloads.
- Уничтожить disposable target или восстановить его исходный snapshot.
- Отозвать тестовый API token.
- Не удалять/изменять production users: этот runbook не предусматривает production cleanup.
- Связанные таблицы `user_traffic`, `hwid_user_devices`, `nodes_user_usage_history`, `user_subscription_request_history`, node IDs и external squads остаются вне scope.

## 12. Открытые технические вопросы перед расширением поддержки

Следующие пункты нужно подтвердить по API конкретной версии, а не предполагать:

- Уникальность и правила валидации Trojan и Shadowsocks credentials.
- Допустимость передачи `createdAt` и `lastTrafficResetAt` в CreateUser и сохранение этих полей API.
- Семантика `activeInternalSquads`: порядок, дубликаты и поведение при нескольких squads.
- Представление nullable полей и точность дат в ответах API.
- Совместимость числовых ID и лимитов с проверкой безопасного целого числа в текущем коде.
- Поддержка username/short UUID lookup для всех типов существующих пользователей.

Если live API выявит расхождение, сначала добавить redacted versioned fixture для соответствующей версии Panel и автоматический regression test; только затем менять runtime.

## 13. Команды текущего операционного интерфейса

Из корня репозитория:

```bash
sudo bash modules/09-remnawave-user-migration.sh
```

Прямой запуск миграции:

```bash
sudo bash modules/09-remnawave-user-migration.sh migrate
```

Read-only аудит связанных таблиц:

```bash
sudo bash modules/09-remnawave-user-migration.sh audit
```

Команды предназначены только для явно подготовленной тестовой среды. Не запускать их против production до отдельного решения и самостоятельного production change plan.
