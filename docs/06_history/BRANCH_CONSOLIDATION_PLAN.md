# План аудита документации и консолидации веток

Дата подготовки: 2026-12-04  
Репозиторий: `brusvv/server-deployment`  
Рабочая ветка документа: `docs/structured-documentation`  
HEAD перед последним обновлением плана: `67ed00918b8cb221e3b81ab8074145cf73eac1dc`

## 1. Цель

Сократить количество активных веток без потери уникальных изменений, устранить расхождения между README/документацией и реальным кодом, определить одну интеграционную линию и подготовить безопасную последовательность слияний.

План не разрешает немедленное удаление или слияние перечисленных веток. Сначала выполняются инвентаризация, сопоставление документации, анализ исходников и тестирование. Каждое слияние — отдельная контролируемая операция с проверкой результата.

## 2. Исходная картина

На момент аудита GitHub возвращает 15 веток:

| Группа | Ветка | HEAD |
|---|---|---|
| Основная | `main` | `099b32315a513649778a705dc92be6fe608b759a` |
| Основная линия | `feature/haproxy-port-discovery` | `9936650d503fb14770e7012635ab99447346921c` |
| Основная линия | `feature/http-redirect-selfsteal-website` | `9f847e0f6e042d5843a30d354de2db303de7b83d` |
| Основная линия | `feature/remnawave-cascade-bridge` | `455ec8058e3890008e9aaeb0d56040c552b1a10d` |
| Основная линия | `feature/remnawave-fingerprint-hardening` | `8f42937b75534109db790ac8cad50553035adf22` |
| Основная линия | `feature/backup-restore-integration` | `8701b8c0fdc3278863834f1184bf4d8b8bd9c215` |
| Документация | `docs/structured-documentation` | `67ed00918b8cb221e3b81ab8074145cf73eac1dc` |
| Отдельная функция | `feature/remnawave-user-migration` | `ef586b1afbb64c78a2085c9c330c125f65849e51` |
| Backup fixes | `fix/backup-restore-bootstrap-safety` | `788d2fa6df51ca703a478767bc5aa37c52d4345c` |
| Backup fixes | `fix/backup-restore-bootstrap-safety-clean` | `a6d78197ddf987a64d28acefd0fa0a9d1bab3234` |
| Backup fixes | `fix/backup-restore-bootstrap-final` | `09ebd1f9846ffbcb53755bc0aca5516157bb74d1` |
| Backup fixes | `fix/backup-restore-bootstrap-clean-final` | `3f117dc549f0d21dbc67c1ed3f432fa685774a77` |
| WARP | `fix/warp-skip-and-redirect-all` | `c2dc8114980a60d528b4443eecbfbc57ffa4ee92` |
| WARP | `test/warp-positive-path` | `c7fcb3ba0ef2798334a24cc70be2be4019c66c5b` |
| WARP | `fix/warp-local-panel-api` | `0fd628cc594d556ff102be17ba08f5c6ed1a745c` |

> В таблице 15 уникальных веток. Строки «основная линия» и «отдельная функция» описывают роль одной и той же ветки, а не дополнительные refs. Не считать эту таблицу списком веток для удаления.

## 3. Предварительно подтверждённая топология

Сравнение commit ancestry подтверждает основную последовательность:

```text
общая точка с main: cae9894
│
├── main
│
└── feature/haproxy-port-discovery
     └── feature/http-redirect-selfsteal-website
          └── feature/remnawave-cascade-bridge
               └── feature/remnawave-fingerprint-hardening
                    └── feature/backup-restore-integration
                         └── docs/structured-documentation
```

Дополнительные линии:

- `feature/remnawave-user-migration` ответвляется от истории каскадной ветки. Её HEAD содержит миграционный функционал, которого нет в backup-integrated baseline.
- WARP-линия: `fix/warp-skip-and-redirect-all` → `test/warp-positive-path` → `fix/warp-local-panel-api`. Эти refs имеют общий предок в более поздней истории проекта; WARP-изменения нельзя считать автоматически включёнными в backup baseline без проверки конкретного diff.
- Четыре `fix/backup-restore-bootstrap-*` ветки имеют несколько общих предков и расходятся между собой. Они не образуют одну линейную цепочку. Между ними обнаружены diverged-сравнения; требуется анализ patch/content, а не последовательное слияние всех четырёх.

GitHub показывает ancestry и merge-base, но не хранит надёжное поле «пользователь создал ветку от имени ветки X». Поэтому в отчёте фиксировать подтверждённого общего предка и отношения предок/потомок; не выдавать предполагаемый источник создания за факт.

## 4. Почему начинаем с документации

Первичное чтение README и документации выявило потенциальные рассогласования, которые необходимо проверить по исходникам:

1. README `main` описывает более раннюю односерверную модель и отличается от профилей/каскадной модели в поздних feature-ветках.
2. README ветки миграции называет себя описанием `feature/remnawave-cascade-bridge`, а не собственной ветки миграции.
3. В README миграционной ветки повторяется пункт про миграцию пользователей.
4. Документы установщика в разных ветках имеют разный уровень детализации и разные утверждения о меню, стадиях, backup и acceptance.
5. Миграция пользователей существует в отдельной ветке; её описание не означает, что реализация присутствует в backup baseline.
6. Исторические планы и статусы нельзя автоматически переносить в актуальную документацию без проверки исходников и тестов.

Это предварительные находки по сравнению документов. До завершения фаз 1–2 они не являются полным перечнем ошибок и не дают основания для merge.

## 5. Этапы работ и критерии выхода

### Фаза 0 — Зафиксировать исходное состояние

**Действия**
- Сохранить список веток, HEAD SHA, дату и ссылки на CI.
- Для каждой ветки зафиксировать merge-base с основной линией и список уникальных коммитов.
- Проверить открытые PR, статусы CI и незакоммиченные/неперенесённые изменения, если доступны.
- Не удалять ветки и не переписывать историю.

**Результат:** baseline refs и ancestry matrix.

**Выходной критерий:** у каждой ветки есть зафиксированный HEAD и классификация по назначению.

### Фаза 1 — Сопоставить документацию (первая рабочая фаза)

**Ветки для сравнения**
- `main`
- `feature/haproxy-port-discovery`
- `feature/http-redirect-selfsteal-website`
- `feature/remnawave-cascade-bridge`
- `feature/remnawave-fingerprint-hardening`
- `feature/backup-restore-integration`
- `feature/remnawave-user-migration`
- четыре backup-fix ветки
- три WARP ветки

**Документы для инвентаризации**
- корневые `README.md` и инструкции установки;
- `docs/README.md`, если присутствует;
- installer architecture и installation profiles;
- cascade bridge plan;
- fingerprint/hardening notes;
- backup/restore design and operations;
- MTProto/Telemt network model;
- user migration guide;
- installer validation plan и test inventory;
- changelog/decision log и комментарии к PR, если они объясняют решение.

**Метод**
1. Получить перечень документов и SHA blob для каждой ветки.
2. Сгруппировать документы по теме, а не только по имени файла.
3. Сравнить текстовые версии и отметить добавления, удаления, противоречия и устаревшие инструкции.
4. Для каждого фактического утверждения найти соответствующий код, конфиг или тест.
5. Разделить статусы: implemented, partial/manual, planned, absent, historical, needs verification.
6. Отметить источник истины и целевую версию документа для каждого workstream.

**Артефакт:** матрица `branch × document × discrepancy × source evidence × action`.

**Выходной критерий:** все существенные функции и ограничения имеют согласованное описание; неизвестные факты явно помечены как NEEDS_VERIFICATION.

### Фаза 2 — Проверить код и тесты относительно документации

Проверить для каждой функции:
- фактические entry points и модули;
- зависимости и контракты конфигурации;
- поведение меню, CLI и bootstrap;
- предусловия, fail-closed поведение и rollback;
- соответствующие автоматические тесты;
- что именно проверяется в CI и что требует VM/two-VPS/live acceptance.

Особое внимание:
- профили Standard / Extended / Cascade A / Cascade B;
- eGamesAPI pinning и интеграционные границы;
- nginx fingerprint hardening;
- MTProxyL и HAProxy ownership/config adapter;
- WARP/MASQUE;
- A→B bridge и ручные действия в eGamesAPI;
- backup archive vs database/volume backup;
- user migration и related-data audit.

**Артефакт:** feature matrix с source paths, tests, branch of origin, implementation status, risk и required action.

**Выходной критерий:** ни одно изменение не предлагается к слиянию только на основании README или названия коммита.

### Фаза 3 — Определить целевую интеграционную линию

Предварительная рекомендация — использовать `feature/backup-restore-integration` как кандидата на integration branch, потому что текущая документационная ветка основана на ней и она наследует основную линию cascade/fingerprint.

Но до утверждения проверить:
- не отстаёт ли она от нужных WARP/Haproxy/redirect изменений;
- какие коммиты из отдельных веток ещё не включены;
- нет ли regressions/конфликтов с актуальными исходниками;
- какие требования должны войти в ближайший release.

`main` не считать автоматически целевой веткой для всех merge: её история разошлась с feature-line и содержит собственные коммиты.

**Артефакт:** утверждённая схема target branch и merge order.

**Выходной критерий:** определена одна интеграционная ветка и описано, что должно попасть в неё, а что остаётся deferred.

### Фаза 4 — Слияния небольшими контролируемыми порциями

Рекомендуемый порядок после прохождения предыдущих фаз:

1. **WARP fixes/tests:** свести три WARP ветки в один проверяемый набор изменений. Учитывать ancestry; не сливать их в случайном порядке. Сначала сравнить итоговый diff с integration target, затем выбрать один PR/merge.
2. **Backup/Restore fixes:** сопоставить четыре bootstrap-fix ветки по patch-id/изменённым файлам/поведению тестов. Выбрать минимальный набор уникальных исправлений. Не делать merge всех четырёх подряд.
3. **User migration:** переносить выборочно в integration target после ревью модулей, API-контрактов, связанных таблиц и тестов. Related-data migration не расширять без отдельного дизайна ID mapping, conflict policy, transaction/rollback и backup.
4. **Остальные уникальные feature changes:** включать только если Phase 1–2 подтвердили актуальность и отсутствие уже включённого эквивалента.
5. **Документация:** после интеграции кода обновить текущие docs, ссылки, source index и status; исторические документы сохранить с SHA и датой.

Каждое слияние:
- отдельный PR/коммит;
- зафиксированный base/head SHA;
- diff review;
- CI на merge candidate;
- локальные regression tests;
- проверка отсутствия неожиданных изменений;
- обновление branch audit.

**Выходной критерий:** интеграционная ветка проходит согласованный regression suite, а все уникальные изменения либо включены, либо явно отложены с причиной.

### Фаза 5 — Сократить количество веток

Кандидаты на закрытие/удаление определяются только после доказательства, что их необходимые изменения:
- уже достижимы из целевой ветки, либо
- сознательно отклонены и сохранены в issue/decision record, либо
- сохранены в архивном tag/ref, если нужна историческая точка.

Перед удалением:
- проверить ahead/behind и unique commits;
- проверить PR state;
- проверить, что HEAD не содержит незамещённых изменений;
- сохранить финальный SHA в branch audit;
- получить явное подтверждение владельца репозитория, если удаление не было заранее разрешено.

Не удалять `main`, текущую интеграционную ветку, документационную ветку до её принятия, а также ветки с незавершёнными/непроверенными функциями.

### Фаза 6 — Финальная приёмка и схема

- повторно получить полный список веток;
- сравнить их с планом;
- обновить roadmap, branch audit, decision log и README;
- выполнить CI для точного финального SHA;
- опубликовать схему оставшихся веток и список закрытых/удалённых веток с причинами.

**Целевое состояние:** `main` + одна интеграционная/release ветка при необходимости + только реально активные feature branches. Краткоживущие fix/test branches закрываются после попадания изменений в integration.

## 6. Предварительная стратегия по текущим веткам

| Ветка/группа | Предварительное действие | Условие |
|---|---|---|
| `main` | Сохранить; проверить отличающиеся 2 коммита и расхождение с feature-line | Не перезаписывать и не force-push |
| `feature/backup-restore-integration` | Кандидат на integration target | После аудита уникальных WARP/backup/user migration изменений |
| `docs/structured-documentation` | Оставить до принятия документации | Проверить и обновить по результатам сверки |
| `feature/remnawave-user-migration` | Сохранить как отдельную feature до selective port | Проверить исходники и API/DB safety |
| `fix/backup-restore-bootstrap-*` | Рассматривать как одну fix-серию, не четыре автоматических merge | Сравнить patch/content/test coverage |
| `fix/warp-*` + `test/warp-positive-path` | Свести в один WARP change set | Проверить уникальные коммиты и регрессии |
| `feature/haproxy-port-discovery`, `feature/http-redirect-selfsteal-website`, `feature/remnawave-cascade-bridge`, `feature/remnawave-fingerprint-hardening` | Считать историческими предками integration line, если ancestry и diff подтвердят полное включение | Не удалять до проверки unique commits и PR |

## 7. Проверки перед каждым merge

- [ ] Зафиксированы base SHA и head SHA.
- [ ] Уникальные коммиты и изменённые файлы изучены.
- [ ] Нет случайного включения секретов, runtime конфигов и локальных данных.
- [ ] README/docs не обещают отсутствующую автоматизацию.
- [ ] Сохранены fail-closed и rollback гарантии.
- [ ] Добавлены/обновлены тесты для нового поведения.
- [ ] ShellCheck, shell regression, Python tests и профильные tests прошли.
- [ ] CI относится к точному merge candidate SHA.
- [ ] При необходимости выполнены disposable VM / two-VPS проверки.
- [ ] Результат и дальнейшая судьба исходной ветки записаны в branch audit.

## 8. Текущий CI статус документационной ветки

Workflow `shell checks`, run #563, commit `7f2cdf2ad7f88122db8fa39b92be2a03b9f50bc70f0` завершился со статусом `cancelled`, а не `success` и не `failure`. Подготовительные шаги прошли; основной regression test step был отменён. Поэтому этот run не является PASS. Повторный CI запуск требуется после завершения документационной сверки/обновлений.

Ссылка: https://github.com/brusvv/server-deployment/actions/runs/47231743711

## 9. Журнал выполнения

| Дата | Фаза | Результат | Ссылка/commit |
|---|---|---|---|
| 2026-12-04 | Подготовка плана | План создан; кодовые слияния и удаление веток не выполнялись | `docs/structured-documentation` |



## 10. Фактический результат аудита (2026-12-04)

Текущая проверенная точка:
- В репозитории по-прежнему 15 веток.
- `docs/structured-documentation` — прямой потомок `feature/backup-restore-integration`, на 69 коммитов впереди и 0 позади. Diff к baseline: 36 файлов, из них корневой README изменён и 35 документов добавлены; исходники и тесты не изменены.
- Все 40 Markdown-файлов документационной ветки проверены на относительные локальные ссылки: broken links не обнаружены.
- В `SOURCE_MODULE_INDEX.md` 52 уникальных пути: 50 существуют в baseline, 2 migration-only пути намеренно отмечены как отсутствующие в baseline.
- Корневой README документационной ветки исправлен: описание теперь привязано к `feature/backup-restore-integration`, команды bootstrap не используют несуществующую `feature/menu-redesign`.
- Полная детализация и доказательства: `DOCUMENTATION_AUDIT.md`.

### Обновлённая оценка групп веток

| Группа | Результат аудита | Решение для консолидации |
|---|---|---|
| Основная feature-линия до `feature/backup-restore-integration` | Все ветки — предки текущего baseline | Не выполнять повторные merge; после утверждения target можно закрывать как поглощённые |
| `docs/structured-documentation` | Документационный потомок baseline, исходники/тесты не меняет | Кандидат на новый reviewed integration/release target после CI |
| WARP: 3 ветки | Есть два функциональных блока: безопасный optional prompt / catch-all redirect и local Panel API + read-only inspection; HEAD имеет успешные CI run #503 и #393 | Не merge всей ветки; selective port отдельными изменениями и live Panel/HAProxy acceptance |
| Backup/Restore: 4 ветки | Большинство исправлений уже есть в baseline; поздний snapshot уступает baseline по функциям списка/валидации и флагам tar extraction | Не merge ни одной целиком; оставить baseline |
| User migration | 479-строчная реализация и модуль без dedicated tests; API/schema coupling и partial Apply без rollback | Оставить отдельной feature; тесты и disposable Panel до selective port |
| `main` | Два main-only коммита: README scope и bootstrap/config export; поведение bootstrap уже реализовано в baseline | Не merge main в feature line; после утверждения target — fast-forward main |

### CI статус

- WARP HEAD `0fd628cc594d556ff102be17ba08f5c6ed1a745c`: два успешных workflow run (#503 и #393), включая ShellCheck, shell/Python/HAProxy regression и WARP unit tests.
- Backup final HEAD `09ebd1f9846ffbcb53755bc0aca5516157bb74d1`: два успешных run (#457 и #347); тесты проходят для собственного snapshot, но код не подходит как замена текущему backup baseline.
- User migration HEAD `ef586b1afbb64c78a2085c9c330c125f65849e51`: run #472 успешен, но migration-specific tests отсутствуют.
- Последний проверенный docs-only commit `5a33f35e61b3574226f06261950062041ddbda4c`: GitHub API не вернул workflow runs. CI PASS не подтверждён. Integration baseline HEAD `8701b8c0fdc3278863834f1184bf4d8b8bd9c215` имел cancelled run #520; повторный запуск job запрошен и на момент обновления находится в очереди.

### Текущий статус фаз

- Фаза 0 — inventory/ancestry: **выполнена для 15 refs**.
- Фаза 1 — документация: **частично выполнена** (документационная ветка, README identities, ссылки, source index и ключевые branch docs сверены; полная тематическая сверка всех historical docs ещё требует завершения).
- Фаза 2 — source/tests: **частично выполнена** (профили, source index, WARP, backup fixes, migration и CI evidence проверены; live acceptance не выполнен).
- Фаза 3 — target branch: **предварительно** рекомендовать `docs/structured-documentation` как target после CI и финального review.
- Фазы 4–6 — merge, cleanup и final acceptance: **не начинались**. Ни одна ветка не слита и не удалена.

### Следующий безопасный шаг

Сначала получить CI на точном docs HEAD (или эквивалентном merge candidate), затем подготовить отдельный WARP candidate PR/branch, не меняя backup baseline. User migration держать вне релизной линии. Только после проверки этих кандидатов можно fast-forward `main` и закрывать поглощённые предковые ветки. Удаление refs требует отдельного подтверждения владельца.


## 15. Обновление плана после разделения CI и аудита тестов (2026-12-04)

### Рабочая ветка-кандидат

Для изолированной подготовки тестов создана ветка `test/ci-suite-separation` от `docs/structured-documentation`.

- [Ветка-кандидат](https://github.com/brusvv/server-deployment/tree/test/ci-suite-separation)
- Она предназначена для изменений тестовой инфраструктуры и пока **не является утверждённой release/integration веткой**.
- `main`, `feature/backup-restore-integration`, `docs/structured-documentation` и остальные feature/fix refs не перемещались.
- Merge и удаление веток не выполнялись.

### Что уже сделано в кандидате

1. CI разделён на два независимых job: `fast-static` и `integration-regression`. Старый `tests/shellcheck.sh` сохранён как локальный агрегатор.
2. Добавлен машиночитаемый `tests/test-manifest.json` и валидатор связности реестра с CI runners.
3. Два набора archive validation объединены в `tests/backup-archive-validation.py`; старый путь `checks/backup-archive-tests.py` оставлен compatibility shim. Уникальные проверки symlink/SUID/hardlink не выброшены.
4. PTY orchestration разбит на `tests/orchestration/profiles.py`, `language_selector.py`, `management_menu.py`, `bridge_wizard.py`. Старый `tests/installer-orchestration.py` сохранён как единая точка входа.
5. Проверки профилей и source-text contracts разделены: `tests/installer-profiles.sh` проверяет stage declarations, `tests/installer-contracts.py` — статические контракты критичных участков. Последние всё ещё являются source-level evidence, а не поведенческими тестами.

### Текущий инвентарь тестов

По manifest в кандидате: **20 тестовых записей** и **11 требований к недостающему acceptance coverage**. Lifecycle — 9 active, 8 completed, 3 needs_update; распределение runner — 8 fast и 12 integration. Lifecycle означает зрелость/роль теста, а не результат последнего запуска.

Общий результат запуска в manifest остаётся `NOT_RUN`. Для последнего проверенного SHA GitHub не вернул workflow runs или status checks; локальный запуск в этой сессии не выполнялся. Нельзя трактовать добавление теста в CI как доказательство его успешного прохождения.

### Что остаётся до принятия кандидата

- Получить успешные оба CI jobs на точном HEAD кандидата и изучить логи, а не только общий conclusion.
- Перевести наиболее хрупкие source-text assertions в поведенческие проверки; в особенности отказ/ошибки обязательных и необязательных этапов, eGamesAPI/MTProxyL hand-off и HAProxy backend readiness.
- Добавить disposable Ubuntu acceptance для Standard и Extended.
- Добавить Backup/Restore fault injection на disposable filesystem/VM.
- Добавить двухузловой Cascade A → B acceptance с проверкой реального клиентского трафика.
- Сохранить отдельные live acceptance для HAProxy/ACME, eGamesAPI, MTProxyL, WARP/Cloudflare egress и fingerprint HTTP headers.

### Обновлённый порядок консолидации

1. Завершить тестовую инфраструктуру на `test/ci-suite-separation`, добиться воспроизводимого CI и review.
2. Утвердить, должна ли эта ветка быть отдельным test-infra PR поверх документационной ветки или изменения нужно перенести в отдельную финальную integration candidate. До решения не сливать её в `main`.
3. После зелёного CI проверить/портировать WARP функциональные блоки выборочно: optional prompt; `HTTP_REDIRECT_DOMAINS=all`; local Panel API и read-only profile inspection. Не выполнять merge WARP-ветки целиком.
4. Backup/Restore fix-ветки не сливать целиком: baseline функциональнее. Любые будущие исправления делать отдельными небольшими patches поверх проверенной версии.
5. User migration оставить отдельной до появления API/schema fixtures, mocked API tests, fault injection и recovery runbook.
6. Только после успешной интеграционной и VM/two-node приёмки утвердить target SHA; затем подготовить fast-forward `main`.
7. Удаление поглощённых refs — отдельный этап после проверки unique commits, PR state и сохранения финальных SHA; требуется отдельное подтверждение владельца.

### Статусы фаз

| Фаза | Статус на 2026-12-04 |
|---|---|
| 0. Inventory и ancestry 15 исходных refs | Выполнена на момент исходного аудита; список refs нужно обновить перед cleanup |
| 1. Документационная сверка | Частично выполнена; исторические документы сверены не полностью |
| 2. Source/test audit | Частично выполнена; добавлена классификация тестов, live acceptance отсутствует |
| 3. Выбор integration target | Предварительный кандидат — документационная линия; окончательное решение отложено до CI/review |
| 4. Контролируемые merge/port | Не начиналась; WARP только запланирован к selective port |
| 5. Сокращение refs | Не начиналась; ничего не удалено |
| 6. Финальная приёмка | Не начиналась; нет PASS на точном candidate SHA и нет VM/two-node evidence |

**Правило статусов:** `PASS` ставится только для конкретного SHA и конкретного окружения при наличии результата CI/acceptance. `NOT_RUN`, `BLOCKED`, `SKIPPED` и `FAIL` не заменяются оценкой готовности по коду или наличию тестов.


### Проверка GitHub для candidate SHA

На момент обновления плана последний проверенный candidate SHA — `715f9202e70c464480757ab4c7597f2bf7d9504e`. Для него GitHub не вернул push workflow runs и commit status checks. Это `NOT_RUN`, а не PASS/FAIL. Разделы 8 и 14 выше сохраняют исторические результаты старых refs и не описывают текущий candidate.


## 16. Поведенческое покрытие installer guard и повторная проверка CI (2026-12-04)

### Новые изменения тестов

После повторного чтения PTY-модулей обнаружены буквальные последовательности `\\n` в тестовом вводе `language_selector.py` и `management_menu.py`. Они заменены на реальные newline в передаваемых байтах и fixture-файлах.

Отдельно добавлен `tests/installer-system-guard.py`:
- запускает реальный `modules/01-system.sh` с реальным `lib/common.sh` в PTY;
- отвечает `n` на обязательное подтверждение;
- подменяет `apt-get` и `install` fake-командами, которые записывают факт вызова;
- ожидает exit code 1, сообщение об отказе и отсутствие вызовов обеих команд.

Проверка добавлена в integration runner, а её синтаксис — в fast py_compile. Статическое требование к строке отказа удалено из `installer-contracts.py`; остальные source-text contracts пока сохранены.

### Обновлённый инвентарь

- Manifest: **21 тестовая запись**, 11 недостающих acceptance требований.
- Lifecycle: **10 active**, 8 completed, 3 needs_update.
- Suites: **8 fast**, 13 integration.
- Новый тест имеет evidence level `pseudo_terminal_and_fake_commands`; это локальный runtime regression для негативного пути, не проверка успешной установки пакетов и не disposable-VM acceptance.

### Текущая точка и ограничения

- Candidate HEAD: `9f3448f986d587b898ea74c72d0b3b8bc4d5e85a`.
- Сравнение с `docs/structured-documentation`: 54 commits ahead / 0 behind; 22 changed files.
- Для exact HEAD GitHub API не вернул workflow run или status check. Последние найденные workflow runs для более ранних SHA завершились `cancelled`; они не доказывают прохождение текущего кандидата.
- Локальный `git clone` не состоялся из-за DNS resolution failure для github.com, поэтому локальный запуск тестов не выполнялся.
- Manifest run status остаётся `NOT_RUN`; ни один тест не помечен PASS по текущему SHA.

Слияний, перемещений других refs и удалений веток не выполнялось. Следующий шаг — добиться одного завершённого CI run именно на актуальном HEAD, затем изучить job logs и исправить фактические ошибки до перехода к disposable Ubuntu acceptance.
