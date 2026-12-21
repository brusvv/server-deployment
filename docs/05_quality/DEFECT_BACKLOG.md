# Реестр дефектов

Единый backlog дефектов, обнаруженных при проверке установщика и его пользовательских сценариев.

## Правила ведения

1. Во время тестирования сначала фиксируем дефекты здесь, не прерывая сценарий точечными косметическими правками.
2. Каждому дефекту присваиваем ID, компонент, приоритет, шаги воспроизведения, фактический и ожидаемый результат, доказательство и статус.
3. Исправления группируем в отдельный batch после завершения текущего прохода проверки. Это не распространяется на критические дефекты безопасности или риск потери данных — их исправляем до продолжения затронутого сценария.
4. После batch исправлений повторяем исходный сценарий и связанные регрессионные тесты.
5. Дефект считается закрытым только после проверки на актуальном commit. Само изменение кода не является доказательством исправления.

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


## Installer audit findings — AUD-01–AUD-14

The consolidated source-review record is maintained in [INSTALLER_AUDIT_FINDINGS.md](INSTALLER_AUDIT_FINDINGS.md). It includes evidence boundaries, required follow-up and the proposed Latest/Pinned/Custom dependency version policy.

The following items remain open for implementation or acceptance; they are not closed by documentation:

| ID | Priority | Summary | Status |
|---|---|---|---|
| AUD-01 | P1 | Network adapter is a manual hand-off but can appear as a successful mandatory stage | OPEN |
| AUD-02 | P1 | Final validation may pass with required services inactive/missing | OPEN |
| AUD-03 | P1 | Backup is configuration/file-only; restore is not full application recovery | SOURCE HARDENING IMPLEMENTED — bounded descriptor-bound staging reconciliation and private backup directory guard; application-level recovery remains OPEN |
| AUD-04 | P2 | Cascade A is host preparation, not Entry Node deployment | DOCUMENTATION / SCOPE FOLLOW-UP |
| AUD-05 | P2 | Optional HAProxy skip must remain distinct from PASS | OPEN |
| AUD-06 | P1 | Dependency selection and reproducibility: Latest/Pinned/Custom | DESIGN RECORDED; IMPLEMENTATION OPEN |
| AUD-07 | P2 | Review archive validation/extraction race assumptions; not a confirmed vulnerability | REVIEW REQUIRED |
| AUD-08 | P2 | HAProxy parser supports a constrained config structure | OPEN |
| AUD-09 | P2 | MTProxyL installer is operator-supplied hand-off | OPEN |
| AUD-10 | P1 | Verify Nginx hardening directive against effective include context | ACCEPTANCE REQUIRED |
| AUD-11 | P1 | Verify API token creation against a disposable live Remnawave Panel | ACCEPTANCE REQUIRED |
| AUD-12 | P1 | WARP profile PATCH/read-back failure may leave ambiguous remote state | OPEN |
| AUD-13 | P1 | WARP local managed state may fail after remote Panel mutation | OPEN |
| AUD-14 | P1 | Panel profile update does not prove Node rollout | ACCEPTANCE REQUIRED |
| AUD-15 | P1 | Clearing HTTP_REDIRECT_DOMAINS leaves previously generated HAProxy redirect/ACME rules in place | OPEN |
| AUD-16 | P2 | HAProxy patcher can raise uncaught IndexError if expected default backend is absent | OPEN |

| AUD-17 | P2 | Cloudflare device registration can be orphaned after a partial failure before local credentials are committed | OPEN — confirmed source sequence; failure-injection tests required |


These entries are tracked in the consolidated audit document to avoid duplicating implementation detail here. Close an item only after its required regression or acceptance evidence is attached to the exact source SHA.
