# Routing Protection — подробный план проверок и приёмки

> **Целевая ветка:** `feature/domain-route-inspector-mvp`  
> **Статус документа:** план приёмки; live-проверки не запускались этим документом.  
> **Общий статус:** IMPLEMENTATION_PRESENT / LOCAL_REGRESSIONS_PRESENT / INSTALLER_PROFILE_AND_PTY_WIRING_TESTED / LIVE_ACCEPTANCE_NOT_RUN.  
> **Назначение:** зафиксировать проверяемые сценарии для Client Whitelist, Server RU Guard (Xray) и nftables RU Guard, включая API-права, безопасное применение, восстановление, перезагрузку и интеграцию в установщик.

## Архитектурная спецификация

Проектирование Validation Core, проверки конфигураций через Xray Core, безопасного Apply workflow и интерактивного Domain Route Inspector вынесено в отдельный документ: [ROUTING_VALIDATION_CORE.md](../02_architecture/ROUTING_VALIDATION_CORE.md).

Этот acceptance plan отвечает за проверяемые сценарии и доказательства выполнения. Архитектурные решения, контракты модулей, поведение интерфейса и последовательность разработки описываются в спецификации, чтобы не дублировать их здесь.

## 1. Правила проведения

### 1.1 Уровни доказательств

Каждый тест получает отдельный статус и доказательство:

| Уровень | Что проверяется | Что он доказывает |
|---|---|---|
| L0 — source audit | Контракты, ownership, порядок операций, отсутствие опасных fallback | Только свойства кода на конкретном SHA |
| L1 — unit/regression | Рендереры, парсеры, валидация, фикстуры | Локальную корректность отдельных функций |
| L2 — mocked integration | API, nft, DNS, файловая система заменены контролируемыми doubles | Поведение при смоделированных ответах и отказах |
| L3 — disposable Panel | Реальный Remnawave Panel поддерживаемой версии | Совместимость API, scopes, payload и read-back |
| L4 — disposable VM | Реальный Xray, nftables, systemd, firewall на одноразовой VM | Поведение ядра и ОС |
| L5 — end-to-end | Реальные тестовые подписки/клиенты и сетевые направления | Фактическое поведение пользовательского трафика |

PASS на одном уровне не закрывает более высокий уровень. Нельзя называть функцию production-ready на основании только наличия исходников или mock-тестов.

### 1.2 Безопасность

- Использовать только одноразовые Panel, VM, тестовые профили, тестовые подписки и тестовые устройства.
- Перед L3/L4 сохранить snapshot VM и иметь out-of-band console/recovery.
- Не выполнять fault injection, firewall apply, отключение интерфейса или тесты блокировки SSH на production VPS.
- Не применять изменения к существующим рабочим Config Profiles или Subscription Templates.
- Не использовать production API token, реальные пользовательские UUID и персональные данные в логах.
- Для тестов nftables заранее зафиксировать исходные `nft list ruleset`, `ip route`, `ip -6 route`, правила UFW/iptables и доступность контрольного соединения.
- Если ownership существующего объекта/файла/таблицы не подтверждён, ожидаемый результат — отказ без перезаписи.
- Любой тест с изменением состояния должен иметь план возврата и проверку read-back после восстановления.

### 1.3 Формат записи результата

Для каждого сценария фиксировать:

- ID теста и уровень L0–L5;
- статус: `PASS`, `FAIL`, `BLOCKED`, `NOT_RUN`, `N/A`;
- branch и полный commit SHA;
- версии Panel, ОС, ядра, Xray, nftables и установленных зависимостей;
- snapshot/идентификатор одноразовой среды;
- точную команду и входные данные (секреты исключить);
- ожидаемое и фактическое состояние;
- ссылки на sanitized logs, backup, before/after hashes и скриншоты;
- defect/issue для каждого FAIL/BLOCKED;
- кто и когда выполнял тест.

Не заменять NOT_RUN на PASS после прохождения CI.

---

## 2. Архитектурная карта и текущие границы

### 2.1 Client Whitelist

Основные файлы:
- `lib/routing/whitelist/api.py`
- `lib/routing/whitelist/renderers.py`
- `lib/routing/whitelist/dlc.py`
- тесты: `tests/whitelist-api.py`, `tests/whitelist-renderers.py` (проверить актуальные имена в целевой ветке перед запуском).

Поддерживаемые форматы:
- Xray;
- sing-box;
- Mihomo;
- Stash;
- Clash.

API-контракт, который следует из текущего кода:
- список шаблонов: `GET /api/subscription-templates`;
- чтение шаблона: `GET /api/subscription-templates/{uuid}`;
- изменение шаблона: `PATCH /api/subscription-templates`.

Порядок apply:
1. загрузить и проверить generated client list;
2. получить shared Remnawave API credentials;
3. обнаружить ровно один однозначный шаблон каждого из пяти форматов (или использовать точный selector);
4. получить все шаблоны и построить локальный render plan до первого PATCH;
5. создать приватный backup;
6. перед каждым PATCH повторно прочитать объект и проверить optimistic concurrency;
7. выполнить PATCH и read-back;
8. сохранить sing-box ownership sidecar только после успешных Panel writes;
9. при ошибке компенсировать уже выполненные изменения в обратном порядке и восстановить sidecar.

Это серия компенсирующих PATCH/read-back операций, а не атомарная транзакция Panel.

### 2.2 Server RU Guard — Xray Config Profile

Основной файл: `lib/routing/server_guard.py`.

Текущая модель:
- использует Config Profile Remnawave API;
- сохраняет не принадлежащие модулю rules/outbounds;
- формирует ALLOW для перечисленных доменов, затем RU-domain BLOCK, затем `geoip:ru` BLOCK;
- правила `geoip:private` и `bittorrent` помечены как runbook-only и не должны автоматически добавляться;
- проверяет исходный RU-zone snapshot и DNS allowlist;
- текущая зона IPv4-only; обнаруженные AAAA-ответы должны приводить к отказу preflight, пока нет проверенного IPv6 RU-zone источника;
- после применения требуется перезапуск/перезагрузка конфигурации Xray через соответствующий управляемый процесс.

### 2.3 nftables RU Guard

Основной файл: `lib/routing/nft_guard.py`.

Текущая модель:
- собственная таблица `inet rw-guard`;
- набор `ru4` с IPv4-сетями из RU zone;
- цепочки `output` и `forward`;
- блокируются новые соединения к RU IPv4: `ct state new ip daddr @ru4 counter drop`;
- политики цепочек — accept; это не универсальный firewall и не default-deny;
- IPv6 не блокируется и не фильтруется этим набором;
- применяются owner marker, проверка SHA зоны, `nft -c`, backup, атомарная запись, optimistic concurrency, read-back и компенсационный rollback;
- существующая одноимённая таблица без подтверждённого ownership должна приводить к отказу;
- if-up hook восстанавливает правила при поднятии интерфейса;
- apply требует явного `confirmed=True`.

Важно: nftables RU Guard — отдельный системный слой. Он не эквивалентен Xray routing и не заменяет проверку фактического маршрута приложения.

### 2.4 Раздельные least-privilege API tokens — live-проверка ещё обязательна

В текущем исходном коде scope gap устранён архитектурно: consumers используют **раздельные токены и отдельные state-файлы**, а не один общий токен с объединёнными полномочиями.

| Consumer | State file | Минимальный scope contract |
|---|---|---|
| Server RU Guard и WARP/MASQUE | `/var/lib/server-deployment/remnawave/api.json` | Config Profiles list/get/update |
| Client Whitelist | `/var/lib/server-deployment/remnawave/client-whitelist-api.json` | Subscription Templates list/get/update |
| Domain Route Inspector | `/var/lib/server-deployment/remnawave/route-inspector-api.json` | Read-only Nodes/Config Profiles; дополнительные read scopes — только если они объявлены Panel |

Client Whitelist использует отдельный токен `sd-client-whitelist`, а не Config Profile token и не eGamesAPI Subscription Page token. Для него в `lib/remnawave_api.py` описаны точные endpoint scopes:

- `GET /api/subscription-templates` — `subscription-template:list`;
- `GET /api/subscription-templates/{uuid}` — `subscription-template:get`;
- `PATCH /api/subscription-templates` — `subscription-template:update`.

Resolver сопоставляет live scope catalog по точным resource + method + path + key, требует единственное совпадение и отказывается от wildcard/resource-wide fallback. Тесты `tests/remnawave-api.py` проверяют выдачу только template scopes, отсутствие Config Profile scopes в whitelist token, запрет повторного использования этого токена для Config Profiles, а также отказ от wildcard/broad scope.

**Оставшийся блокер — не отсутствие реализации resolver, а отсутствие L3-доказательства на disposable Panel.** Mock catalog и unit-тесты не доказывают, что выбранная поддерживаемая версия Panel реально публикует эти три endpoint scopes и принимает такой token payload.

Обязательные live-действия:

1. На disposable Panel зафиксировать версию/build и получить реальный `GET /api/tokens/scopes`.
2. Сверить для Subscription Templates точные resource, method, path и key с тремя scopes выше.
3. Создать выделенный Client Whitelist token и подтвердить, что он проходит GET list/detail и PATCH только для тестовых шаблонов.
4. Убедиться, что он не может читать/изменять Config Profiles, Nodes, users и другие не относящиеся к нему ресурсы.
5. Проверить read-back, отказ в лишних правах, revoke и повторный выпуск токена.
6. Повторить scope-isolation checks для Config Profile token и Route Inspector token.
7. При несовпадении каталога оставить поведение fail-closed и зафиксировать BLOCKED; не добавлять wildcard или resource-wide grant.

До L3-проверки Client Whitelist имеет статус **локально протестирован, но не принят для live apply**.
---

## 3. Общая подготовка тестовой среды

### ENV-01 — Disposable Remnawave Panel
**Уровень:** L3 · **Статус:** NOT_RUN

- Развернуть Panel той версии 3.x, которая соответствует закреплённому upstream/eGamesAPI install path.
- Зафиксировать точный version/build и способ установки.
- Создать отдельного администратора для теста и отдельный набор тестовых Subscription Templates и Config Profiles.
- Создать по одному шаблону каждого типа: XRAY_JSON, SINGBOX, MIHOMO, STASH, CLASH.
- Подготовить второй шаблон одного из типов для теста неоднозначности.
- Создать отдельный Config Profile с исходными rules/outbounds, которые должны сохраниться.
- Сохранить исходные JSON и SHA-256 всех объектов.
- Не импортировать реальные пользовательские подписки.

**PASS:** версия и fixture state воспроизводимы; все тестовые объекты изолированы; before-state сохранён.

### ENV-02 — Disposable Ubuntu/Debian VM
**Уровень:** L4 · **Статус:** NOT_RUN

- Использовать поддерживаемую проектом Ubuntu/Debian версию.
- Сохранить snapshot до установки/изменения.
- Зафиксировать kernel, nftables, iproute2, systemd, Xray, Python и зависимости.
- Проверить текущие firewall manager: nftables, iptables-nft/legacy, UFW и cloud firewall.
- Записать исходный ruleset, интерфейсы, маршруты, DNS, слушающие порты и SSH/control-plane путь.
- Подготовить serial/out-of-band console.
- Подготовить локальные тестовые адреса/сервисы, чтобы не зависеть от внешней сети для каждого сценария.

**PASS:** доступна гарантированная процедура восстановления snapshot/console; исходный firewall экспортирован.

### ENV-03 — Фиксация исходников и тестового набора
**Уровень:** L0–L2 · **Статус:** NOT_RUN для нового acceptance run

- Проверить точный HEAD ветки и clean working tree.
- Записать SHA в evidence record.
- Просмотреть текущие имена тестов в `tests/` и команды в `tests/ci-fast.sh` / `tests/ci-integration.sh`.
- Запустить fast/static и integration suite на том же SHA.
- Не считать CI, запущенный на другом SHA, доказательством для текущего кода.

**PASS:** CI run URL и SHA совпадают с проверяемым commit.

---

## 4. Client Whitelist — тестовая матрица

### WL-01 — Отдельный Client Whitelist token и scope coverage
**Уровень:** L0/L2/L3 · **Статус:** LOCAL_TESTED / LIVE_ACCEPTANCE_NOT_RUN

- Подтвердить отдельный state-файл `client-whitelist-api.json` и отсутствие повторного использования Config Profile token.
- Проверить live scope catalog для Subscription Templates: GET list, GET detail и PATCH с точными granular keys.
- Проверить, что выданный token содержит только `subscription-template:list`, `subscription-template:get`, `subscription-template:update`.
- Убедиться, что token не читает/изменяет Config Profiles, Nodes, users и другие не требуемые ресурсы.
- Проверить, что отсутствующий или неоднозначный scope останавливает выдачу до mint.
- Проверить revoke/rollback токена, если выдача прошла, но последующая проверка или сохранение не удались.

**PASS:** live Panel принимает минимальный набор scopes; разрешённые операции проходят, лишние запрещены; read-back корректен; token и credentials не попадают в логи.
### WL-02 — Discovery пяти форматов
**Уровень:** L2/L3 · **Статус:** NOT_RUN

Проверить:
- ровно один шаблон каждого поддерживаемого типа;
- пустой список и отсутствие одного типа;
- два шаблона одного типа без selector;
- точный selector по имени;
- selector не совпадает ни с одним объектом;
- selector совпадает с несколькими объектами;
- повтор UUID, malformed UUID, non-canonical UUID;
- неизвестный templateType игнорируется без ошибочного выбора;
- несовпадение UUID/name/type между list и detail;
- неожиданный envelope или неверный тип `templates`.

**PASS:** выбор всегда однозначен; любой malformed/ambiguous state останавливает операцию до PATCH.

### WL-03 — Входные данные и provenance
**Уровень:** L1/L2/L3 · **Статус:** NOT_RUN

Проверить:
- валидный generated expansion;
- пустой документ;
- malformed JSON;
- отсутствующие обязательные поля;
- дубликаты и некорректные записи;
- неизвестный источник/версия;
- stale generated data;
- частичная недоступность источников;
- повторный импорт одинаковых данных;
- изменение исходных данных после preview.

**PASS:** provenance и схема валидируются; пустой/неполный/устаревший набор не превращается в permissive whitelist; ошибка не меняет Panel.

### WL-04 — Рендеринг Xray
**Уровень:** L1/L2/L3 · **Статус:** NOT_RUN

- Проверить добавление управляемых правил в ожидаемый раздел.
- Проверить сохранение всех посторонних rules, outbounds, DNS и неизвестных ключей.
- Проверить порядок правил и отсутствие дублирования.
- Проверить типы данных и корректную сериализацию.
- Проверить пустой список клиентов и malformed исходный JSON.
- Проверить повторный render: второй запуск не создаёт diff.
- Проверить, что рендерер не удаляет неизвестные пользовательские элементы.

**PASS:** deterministic output, сохранение неуправляемых полей, idempotency.

### WL-05 — Рендеринг sing-box и ownership sidecar
**Уровень:** L1/L2/L3 · **Статус:** NOT_RUN

- Проверить добавление generated rules без изменения чужих rules.
- Проверить корректное чтение sidecar с версией схемы.
- Проверить неизвестные ключи, неверную версию, malformed UUID и некорректные managed rules.
- Проверить повторный apply и удаление/обновление только правил, ранее принадлежащих модулю.
- Проверить отсутствие sidecar до первого apply.
- Проверить конфликт sidecar, изменённого параллельным процессом.
- Проверить восстановление sidecar после ошибки Panel apply.
- Проверить права каталога/файла 0700/0600, symlink refusal и atomic write.

**PASS:** модуль изменяет только свои правила; sidecar не перезаписывает конкурентное состояние; rollback возвращает прежний sidecar.

### WL-06 — Рендеринг Mihomo, Stash и Clash
**Уровень:** L1/L2/L3 · **Статус:** NOT_RUN

Для каждого формата отдельно:
- валидный base64 UTF-8 вход;
- invalid base64;
- не-UTF-8 payload;
- malformed YAML;
- сохранение неизвестных пользовательских ключей;
- сохранение существующих proxy groups/rules/providers;
- корректное добавление managed entries;
- повторный render без изменений;
- round-trip encode/decode и сравнение результата.

**PASS:** валидный YAML сохраняет постороннюю конфигурацию; malformed payload приводит к отказу без PATCH.

### WL-07 — Preview не меняет состояние
**Уровень:** L2/L3 · **Статус:** NOT_RUN

- Запустить preview на каждом формате.
- Зафиксировать API method/path.
- Убедиться, что выполняются только GET.
- Сравнить Panel state, backup directory и sidecar до/после.
- Проверить, что preview сообщает количество объектов и before/after hashes.
- Изменить шаблон после preview и повторить apply.

**PASS:** preview не вызывает PATCH и не пишет sidecar/backup; устаревший preview не приводит к stale overwrite.

### WL-08 — Apply, backup и read-back
**Уровень:** L2/L3 · **Статус:** NOT_RUN

- Apply без explicit confirmation должен быть отклонён.
- До первого PATCH должны быть прочитаны и отрендерены все пять шаблонов.
- Backup должен содержать прежние payload и hashes.
- Перед каждым PATCH должен выполняться повторный GET и optimistic concurrency check.
- После каждого PATCH должен выполняться GET read-back.
- Проверить отказ при изменении шаблона между preview и apply.
- Проверить повторный apply: `already_current`, без лишних PATCH.
- Проверить private permissions backup/state и отсутствие секретов.

**PASS:** подтверждение обязательно; backup создан до mutation; каждый PATCH подтверждён read-back; повторный apply идемпотентен.

### WL-09 — Fault injection и компенсационный rollback
**Уровень:** L2/L3 · **Статус:** NOT_RUN

Инжектировать ошибку:
1. при GET списка;
2. при GET одного из пяти шаблонов;
3. во время render третьего формата;
4. при записи backup;
5. непосредственно перед первым PATCH;
6. после успешного PATCH первого шаблона;
7. после успешного PATCH нескольких шаблонов;
8. при timeout PATCH после возможного commit на стороне Panel;
9. при read-back mismatch;
10. при чтении шаблона во время rollback;
11. при PATCH восстановления;
12. при read-back восстановления;
13. при конфликте sidecar;
14. при записи sidecar после всех Panel PATCH.

Для каждого случая проверить:
- все уже затронутые объекты восстанавливаются в обратном порядке;
- объект, который не менялся, не PATCH-ится без необходимости;
- rollback проверяется read-back;
- sidecar возвращается к исходному состоянию или конфликтующая новая версия сохраняется;
- backup остаётся доступен;
- неполный rollback явно обозначается как ошибка с указанием recovery backup;
- нет ложного сообщения об успешном apply.

**PASS:** полное восстановление или явная диагностика неполного rollback; ни один частичный apply не маскируется как success.

### WL-10 — Реальные клиенты и подписки
**Уровень:** L5 · **Статус:** NOT_RUN

- Создать тестовые подписки/пользователей для каждого формата.
- Импортировать конфигурацию в актуальные клиенты соответствующего типа.
- Проверить синтаксическую загрузку, наличие ожидаемых managed rules и доступность тестовых направлений.
- Проверить, что пользовательские группы, proxy/outbound и ручные правила не исчезли.
- Проверить обновление подписки после изменения template.
- Проверить поведение при отключённом/недоступном источнике.
- Проверить отсутствие утечки трафика в обход ожидаемой политики.

**PASS:** все заявленные форматы реально принимаются соответствующими клиентами и выполняют ожидаемую политику. Один лишь успешный JSON/YAML parse не закрывает L5.

---

## 5. Server RU Guard — Xray Config Profile

### SG-01 — Source manifest и provenance
**Уровень:** L1/L2/L4 · **Статус:** NOT_RUN

- Проверить schema_version и обязательные поля manifest.
- Проверить, что source file и SHA-256 соответствуют утверждённому `server_bh.py`.
- Проверить invalid hash, неверное имя источника, symlink, oversized manifest, malformed YAML.
- Проверить пустые, повторяющиеся, некорректные и не-normalized domain/IP entries.
- Проверить минимальный размер и корректность RU-zone snapshot.
- Проверить duplicate CIDR, IPv6 в IPv4-only zone, malformed CIDR и слишком большой файл.
- Проверить stale/подменённую зону и расхождение SHA.

**PASS:** только известный и проверенный источник принимается; повреждённый или неоднозначный источник fail-closed.

### SG-02 — Policy semantics и порядок правил
**Уровень:** L1/L2/L5 · **Статус:** NOT_RUN

Проверить итоговую политику:
1. ALLOW домены из allowlist направляются напрямую;
2. RU-domain BLOCK применяется после allowlist;
3. `geoip:ru` BLOCK применяется после domain rules;
4. runbook-only `geoip:private` и `bittorrent` не добавляются автоматически.

Дополнительно:
- apex domain и все поддомены;
- punycode/IDN normalization;
- пересечение allow и RU domain;
- дубликаты и порядок;
- отсутствие широкого исключения для всех российских доменов;
- сохранение чужих rules/outbounds и неизвестных полей.

**PASS:** порядок соответствует утверждённой политике; ни один чужой элемент не удалён; runbook-only правила отсутствуют в автоматическом apply.

### SG-03 — DNS preflight allowlist
**Уровень:** L2/L4 · **Статус:** NOT_RUN

- Успешное разрешение всех apex allow domains.
- NXDOMAIN и timeout.
- Пустой ответ.
- Смешанный A/AAAA.
- Только AAAA.
- Изменение DNS между preflight и apply.
- DNS resolver недоступен.
- Проверить, что область проверки документирована: список apex domains не доказывает DNS всех произвольных поддоменов.

**PASS:** любой неподтверждённый allowlist элемент или IPv6 ответ при IPv4-only policy приводит к отказу до mutation; нет ложного утверждения о полной проверке всех поддоменов.

### SG-04 — Discovery и выбор Config Profile
**Уровень:** L2/L3 · **Статус:** NOT_RUN

- Список Config Profiles валиден.
- Пустой список, malformed envelope, duplicate UUID.
- Неизвестный/пустой профиль.
- Неверный UUID.
- Профиль исчезает/меняет имя после discovery.
- Чтение detail возвращает другой UUID.
- Проверить, что применяется только явно выбранный профиль.

**PASS:** профиль выбран однозначно; любые изменения identity приводят к остановке.

### SG-05 — Preview и сохранение чужой конфигурации
**Уровень:** L2/L3 · **Статус:** NOT_RUN

- Preview выполняет GET-only.
- Before/after SHA и количество создаваемых правил корректны.
- Не меняются Panel state, backups и live profile.
- Существующие чужие rules/outbounds сохраняются byte/semantic-wise.
- Повторный preview детерминирован.
- Изменение профиля после preview обнаруживается concurrency guard.

**PASS:** preview read-only; чужая конфигурация сохранена; stale write невозможен.

### SG-06 — Apply и Xray runtime validation
**Уровень:** L3/L4/L5 · **Статус:** NOT_RUN

- Apply без явного подтверждения отклоняется.
- Backup создаётся до PATCH.
- PATCH выполняется только для выбранного Config Profile.
- Read-back совпадает с planned config.
- Xray config проходит реальную проверку валидатором целевой версии Xray.
- Управляемый процесс перезагрузки/перезапускает Xray только после успешного изменения.
- После reload проверить service health, active config и отсутствие ошибок.
- Проверить реальный тестовый трафик RU и non-RU направлений.
- Проверить DNS и поведение IPv4/IPv6 в соответствии с явно заявленной политикой.

**PASS:** Panel config и runtime Xray совпадают; сервис healthy; трафик соответствует политике; чужие профили не затронуты.

### SG-07 — API failure, concurrency и rollback
**Уровень:** L2/L3/L4 · **Статус:** NOT_RUN

Инжектировать:
- GET list/detail failure;
- API 401/403/5xx и timeout;
- PATCH timeout после возможного commit;
- read-back mismatch;
- concurrent edit профиля;
- backup write failure;
- Xray validation failure;
- Xray reload failure;
- rollback PATCH failure;
- восстановление профиля прошло, но Xray reload не прошёл.

Проверить:
- компенсационный PATCH восстанавливает исходную конфигурацию только после GET, подтвердившего, что текущий Config Profile всё ещё точно равен конфигурации, отправленной этим Apply;
- read-back подтверждает исходный state;
- если PATCH завершился неоднозначно и последующий GET недоступен, компенсационный PATCH не отправляется: без текущего состояния нельзя безопасно отличить собственное изменение от конкурентного изменения оператора; backup сохраняется, операция обозначается как recovery-required;
- Xray возвращается к прежней конфигурации и healthy state;
- если Panel rollback успешен, а runtime rollback нет — результат не объявляется PASS;
- все ошибки и recovery actions отражены в сообщении и evidence.

**PASS:** исходное состояние восстановлено и проверено либо состояние честно обозначено как degraded/needs manual recovery с точными действиями. Отсутствие read-back не разрешает blind rollback.

### SG-08 — Повторное применение и отключение
**Уровень:** L3/L4 · **Статус:** NOT_RUN

- Повторный apply с тем же source/zone не создаёт дубликатов.
- Изменение source manifest меняет только owned rules.
- Обновление RU zone корректно пересобирает managed rules.
- Disable/remove удаляет только правила, принадлежащие guard.
- Чужие правила, outbounds и другие профили остаются.
- Reboot/reload не восстанавливает старую или неполную конфигурацию.

**PASS:** idempotency, ownership и безопасное удаление доказаны.

---

## 6. nftables RU Guard

### NFT-01 — Zone input и генерация ruleset
**Уровень:** L1/L2/L4 · **Статус:** NOT_RUN

- Валидная IPv4 RU zone.
- Пустая/слишком маленькая зона.
- Malformed CIDR, IPv6 entry, дубликаты и overlap.
- Подмена содержимого при сохранённом имени файла.
- Symlink и oversized file.
- Стабильный SHA и детерминированный render.
- Сгенерированная таблица имеет только ожидаемые элементы: `inet rw-guard`, set `ru4`, цепи `output` и `forward`.
- Правило ограничено `ct state new` и `ip daddr @ru4`; не трактовать это как блокировку уже established соединений или IPv6.

**PASS:** generated policy точно соответствует описанной IPv4-only модели; повреждённый input не применяется.

### NFT-02 — Ownership и защита существующих правил
**Уровень:** L2/L4 · **Статус:** NOT_RUN

- Таблица отсутствует.
- Таблица уже существует и имеет валидный owner marker.
- Таблица существует с другим owner marker.
- Таблица `inet rw-guard` существует, но структура не совпадает с распознаваемой legacy/current схемой.
- Rules file существует и принадлежит проекту.
- Rules file существует, но не принадлежит проекту.
- Hook существует и принадлежит проекту.
- Hook существует, но не распознаётся как project-owned.
- Symlink в любом компоненте защищённого пути.

**PASS:** обновляются только распознанные owned resources; чужая таблица, файл или hook никогда не перезаписываются.

### NFT-03 — Syntax check и preview
**Уровень:** L2/L4 · **Статус:** NOT_RUN

- Preview не меняет kernel ruleset, persistent files и hooks.
- Выполняется `nft -c` для кандидатного ruleset.
- Ошибка syntax check блокирует apply.
- Проверяется ожидаемый текущий table state и zone SHA.
- Проверяется mode persistent rules file и if-up hook.
- Проверить, что plan summary явно сообщает IPv4-only и область воздействия.

**PASS:** preview полностью read-only; invalid candidate не доходит до mutation.

### NFT-04 — Apply и kernel read-back
**Уровень:** L4 · **Статус:** NOT_RUN

- Apply без explicit confirmation отклоняется.
- До mutation сохраняются backup live table, rules file и hook.
- Kernel table обновляется только после syntax check.
- После apply читается фактическая таблица через nft и сравнивается с ожидаемым содержимым.
- Persistent rules file записывается атомарно с ожидаемыми permissions.
- if-up hook устанавливается с ожидаемыми permissions.
- Повторный apply без изменений не создаёт ненужных mutations.
- Проверить реальные новые соединения к тестовым RU IPv4 адресам и контрольным non-RU адресам.
- Проверить established connection semantics отдельно.
- Проверить IPv6: guard не должен создавать впечатление, что IPv6 RU traffic блокируется.

**PASS:** kernel state и persistent state совпадают с plan; фактическое поведение соответствует ограниченной политике.

### NFT-05 — Coexistence с существующим firewall
**Уровень:** L4 · **Статус:** NOT_RUN

- Проверить до/после ruleset с UFW включённым и выключенным (в отдельных snapshot).
- Проверить iptables-nft и, если поддерживается окружением, iptables legacy.
- Проверить Docker-created chains и bridge traffic.
- Проверить INPUT/FORWARD/OUTPUT interaction, NAT и policy routing.
- Проверить SSH/control-plane и установленные соединения.
- Проверить, что цепочки guard имеют только заявленные hooks/policies и не меняют чужие chains.
- Проверить конфликт при повторном использовании table name.
- Проверить cloud firewall отдельно от host nftables.

**PASS:** нет неожиданного влияния на unrelated chains, Docker networking, SSH или control plane; ограничения и несовместимости документированы.

### NFT-06 — Persistence и interface up
**Уровень:** L4 · **Статус:** NOT_RUN

- Перезагрузить VM после apply.
- Убедиться, что persistent rules загружены ровно один раз.
- Поднять/опустить тестовый интерфейс.
- Проверить if-up hook и повторное применение.
- Проверить поведение при недоступном zone file.
- Проверить повторное поднятие интерфейса и idempotency.
- Проверить порядок systemd/network hooks, чтобы не было окна с неожиданно permissive/duplicate rules.
- Проверить service/network health после reboot.

**PASS:** reboot и interface-up не создают дубликаты; kernel state восстанавливается из актуального persistent state.

### NFT-07 — Fault injection и rollback
**Уровень:** L2/L4 · **Статус:** NOT_RUN

Инжектировать ошибку:
1. чтение zone;
2. inspect существующей таблицы;
3. чтение rules/hook файлов;
4. генерация plan;
5. `nft -c`;
6. backup live table;
7. запись временного rules file;
8. atomic replace rules file;
9. установка hook;
10. apply live table;
11. kernel read-back;
12. ошибка после live apply, но до persistence commit;
13. rollback live table;
14. восстановление rules file;
15. восстановление hook;
16. повторный read-back.

Проверить, что:
- после каждой ошибки исходный live table восстановлен;
- persistent files и modes восстановлены;
- чужие ресурсы не затронуты;
- если rollback не удался, система явно сообщает о ручном восстановлении и не заявляет PASS;
- recovery через snapshot/console работает.

**PASS:** все mutation boundaries покрыты; исходное состояние подтверждено повторным inspect/read-back.

### NFT-08 — Disable/uninstall
**Уровень:** L4 · **Статус:** NOT_RUN

- Удаляется только owned table `inet rw-guard`.
- Удаляются только owned rules file и if-up hook.
- Чужая таблица/файл/hook не затрагиваются.
- Повторное disable идемпотентно.
- Проверить отсутствие остаточных unit/hooks/правил.
- Проверить, что удаление guard не сбрасывает остальной firewall.

**PASS:** после disable отсутствуют только ресурсы проекта; исходный сторонний firewall сохранён.

### NFT-09 — Фактическая маршрутизация и ограничения
**Уровень:** L5 · **Статус:** NOT_RUN

- Проверить исходящие новые TCP и UDP соединения к тестовым RU IPv4 адресам.
- Проверить non-RU IPv4 направления.
- Проверить established flow, созданный до apply.
- Проверить IPv6 RU и non-RU отдельно; явно зафиксировать, что текущий guard не обеспечивает IPv6 RU blocking.
- Проверить forwarded traffic через тестовую VM.
- Проверить DNS transport и приложения, которые используют собственный resolver.
- Проверить, что counters растут на ожидаемом правиле.
- Проверить отсутствие false positive на management endpoints.

**PASS:** реальное поведение совпадает с описанием guard; IPv6 gap явно принят или закрыт отдельной реализацией.

---

## 7. Общие cross-component сценарии

### INT-01 — Раздельные least-privilege API tokens по consumers
**Уровень:** L0/L2/L3 · **Статус:** LOCAL_TESTED / LIVE_ACCEPTANCE_NOT_RUN

Проверить отдельные credentials и границы полномочий:

- Config Profile token: Config Profiles list/get/update для Server RU Guard и WARP/MASQUE.
- Client Whitelist token: только Subscription Templates list/get/update.
- Route Inspector token: read-only Nodes/Config Profiles; optional read endpoints не превращаются в write-доступ.
- eGamesAPI Subscription Page token остаётся отдельной учётной записью и не мигрирует в Server Deployment state.

Проверить:
- каждый scope получен из live scope catalog по exact resource + method + path + key;
- duplicate/ambiguous entries, missing endpoints и broad scopes отвергаются;
- ни один token не содержит wildcard/resource-wide grants;
- token нельзя использовать вместо credential другого consumer;
- state-файлы и каталоги имеют permissions 0600/0700;
- revoke/rotation не ломают конфигурацию незаметно;
- rollback после неудачной выдачи или локального сохранения проверен;
- логи не раскрывают token, admin JWT или password.

**PASS:** каждый consumer работает со своим минимальным набором прав; попытки использовать token за пределами его назначения отклоняются.
### INT-02 — Установщик и пользовательский workflow
**Уровень:** L0/L2/L3/L4 · **Статус:** PROFILE_AND_PTY_REGRESSION_PRESENT / LIVE_ACCEPTANCE_NOT_RUN

Проверить:
- Extended+ доступен как отдельный пункт меню и отображается как Foreign Single, не как Cascade A/B.
- PTY test подтверждает точный порядок обязательных этапов: `api` и `routing-protection` входят в профиль, MTProxyL/HAProxy/WARP остаются необязательными.
- Отказ/ошибка обязательного Config Profile API token останавливает Extended+ до Routing & Protection; профиль не объявляется успешно установленным.
- Routing & Protection готовит DLC/ru.zone и локальный generated whitelist, затем показывает preview всех трёх компонентов до первой мутации.
- Client Whitelist, Xray Server Guard и nftables Guard требуют отдельного typed `APPLY` подтверждения.
- Отказ от очередного apply останавливает последовательность; ранее успешно применённые компоненты остаются в состоянии, указанном в диагностике. Не обещать cross-system transaction или автоматический rollback всех компонентов.
- check/dry-run не выполняет сетевые fetch, mint token, Panel PATCH или firewall apply.
- Preview и confirmation явно описывают область воздействия выбранного Config Profile и host-wide nftables.
- Live install на disposable VM подтверждает permissions, backups, retry/re-entry и итоговое состояние компонентов.

Не считать независимое управление каждым Guard через отдельные пункты главного install menu реализованным: сейчас три компонента входят в единый обязательный этап Extended+, а отдельные `APPLY` подтверждения защищают каждую мутацию.

**PASS:** профиль/порядок этапов подтверждены PTY-regression; live acceptance отдельно подтверждает фактический setup, отказ, retry, preview и safe recovery.
### INT-03 — Сетевые взаимодействия
**Уровень:** L4/L5 · **Статус:** NOT_RUN

- Проверить взаимодействие Xray routing и host nftables на тестовой VM.
- Проверить порядок обработки OUTPUT/FORWARD и фактический маршрут.
- Проверить, не блокирует ли nftables соединение, которое Xray должен направить через bridge.
- Проверить прямой и каскадный сценарии отдельно.
- Проверить IPv4/IPv6, TCP/UDP, DNS, MTU и long-lived connections.
- Проверить поведение при отключении bridge/Exit и отсутствие silent direct fallback, если политика запрещает его.
- Проверить reboot обоих узлов, если тестируется каскад.
- Проверить teardown и сохранение unrelated rules/inbounds.

**PASS:** политика каждого слоя согласована, трафик проверен packet-level/endpoint-level; отсутствие утечки подтверждено.

### INT-04 — Обновление источников и drift
**Уровень:** L2/L4 · **Статус:** NOT_RUN

- Изменить RU zone и повторно выполнить preview.
- Проверить hash drift.
- Проверить обновление whitelist expansion.
- Проверить смену upstream template schema.
- Проверить Panel API response drift.
- Проверить обновление Xray/nftables.
- Проверить, что несовместимый drift блокирует apply и сохраняет backup.
- Проверить, что обновление source не удаляет ручные пользовательские правила.

**PASS:** drift обнаруживается до изменения; несовместимость не превращается в destructive fallback.

---

## 8. Критерии готовности

Компонент не получает статус ACCEPTED, пока не выполнены все применимые пункты:

| Компонент | Минимум для локального ACCEPTED | Для runtime ACCEPTED |
|---|---|---|
| Client Whitelist | renderer/API regression + scope resolver tests | disposable Panel, all five templates, rollback, actual clients |
| Server RU Guard | source/DNS/policy/API regression | disposable Panel + Xray VM + real traffic + rollback |
| nftables RU Guard | generator/ownership/rollback mock tests | real kernel apply/read-back, coexistence, reboot, console recovery |
| Installer wiring | static/menu/PTY tests | fresh disposable VM install/upgrade/disable |
| Cross-component | API consumer/scope matrix | совместная проверка маршрутизации и отсутствие утечек |

Ни один компонент не может быть ACCEPTED при:
- неизвестном token scope contract;
- непроверенном ownership существующей таблицы/профиля/шаблона;
- отсутствующем backup или rollback evidence;
- read-back mismatch;
- непроверенном SSH/control-plane preservation для nftables;
- отсутствии точного SHA и evidence record.

## 9. Предлагаемый порядок выполнения

1. На disposable Panel проверить live scope catalog для Config Profiles, Subscription Templates и Route Inspector; зафиксировать exact endpoint-to-scope mapping.
2. Запустить существующие local regression tests для token lifecycle, whitelist API/renderers, Server Guard и nftables Guard на точном SHA.
3. Провести disposable Panel acceptance для трёх изолированных token consumers, включая denied requests вне scope.
4. Провести whitelist apply/read-back/rollback на пяти тестовых шаблонах.
5. Провести Server RU Guard preview/apply/rollback и Xray runtime checks на отдельном тестовом профиле.
6. Провести nftables syntax/apply/read-back/coexistence/reboot/rollback на одноразовой VM с console recovery.
7. Провести Extended+ installer acceptance: обязательный API setup, отказ/ошибка до Routing & Protection, три previews, отдельные APPLY и retry после частичного сбоя.
8. Провести совместную проверку Xray + nftables + реального пользовательского трафика; cascade/bridge тестировать отдельно от Foreign Single.
9. Только после L3–L5 evidence принимать решение о production readiness и включении по умолчанию.
## 10. Текущий статус и открытые блокеры

| Область | Наличие реализации | Локальные/mock тесты | Disposable Panel/VM | Installer wiring | Итог |
|---|---|---|---|---|---|
| Client Whitelist | Есть, отдельный token и scopes | API/renderers + exact-scope resolver, preview/apply/rollback mocks | NOT_RUN | Extended+ stage/PTY regression present | NOT_ACCEPTED: live Panel scopes и шаблоны не проверены |
| Server RU Guard | Есть, Config Profile token | source/DNS/policy/API/rollback mocks | NOT_RUN | Обязательный шаг Routing & Protection | NOT_ACCEPTED: live Profile и Xray traffic не проверены |
| nftables RU Guard | Есть, host-level IPv4 | generator/ownership/rollback mocks | NOT_RUN | Обязательный шаг Routing & Protection | NOT_ACCEPTED: kernel apply, coexistence и reboot не проверены |
| Installer wiring | Extended+ пункт меню и профиль подключены | profile declarations + PTY orchestration regression | NOT_RUN | PROFILE/PTY TESTED | NOT_ACCEPTED: fresh install на disposable VM не выполнен |
| Cross-component routing | Есть routing primitives и preview/apply | локальные mocked tests | NOT_RUN | NOT_VERIFIED end-to-end | NOT_ACCEPTED: нет packet-level и client egress evidence |

### Обязательные follow-up defects

- **RP-001 — Disposable Panel API scopes:** подтвердить реальные endpoint scopes и CRUD boundaries трёх отдельных token consumers на поддерживаемой Panel версии.
- **RP-002 — Credential isolation:** проверить на live Panel, что Client Whitelist token, Config Profile token и Route Inspector token не дают друг другу лишних прав.
- **RP-003 — Disposable Panel whitelist acceptance:** проверить scopes, пять template payload contracts, apply/read-back/rollback.
- **RP-004 — Disposable VM nftables acceptance:** проверить kernel behavior, coexistence с существующим firewall, persistence и console recovery.
- **RP-005 — Xray runtime acceptance:** проверить Config Profile update, local Node reload и реальный трафик после apply.
- **RP-006 — Extended+ live installer acceptance:** проверить fresh install, обязательность API этапа, previews, typed APPLY, повторный запуск и восстановление после частичного сбоя.
- **RP-007 — Cross-component traffic acceptance:** проверить Xray + nftables на реальном трафике без обхода RU policy; cascade/bridge проверять отдельным планом.


## 11. Evidence index

Создавать отдельные evidence bundles по компонентам:

- `evidence/routing-protection/<commit-sha>/client-whitelist/`
- `evidence/routing-protection/<commit-sha>/server-ru-guard/`
- `evidence/routing-protection/<commit-sha>/nftables-ru-guard/`
- `evidence/routing-protection/<commit-sha>/installer-wiring/`
- `evidence/routing-protection/<commit-sha>/cross-component/`

Каждый bundle должен содержать:
- `result.md` с матрицей PASS/FAIL/BLOCKED/NOT_RUN;
- `environment.txt` без секретов;
- команды запуска;
- sanitized stdout/stderr;
- before/after snapshots и SHA-256;
- backup/rollback evidence;
- ссылки на CI run и issues.

Не коммитить реальные токены, пароли, JWT, UUID реальных пользователей, IP/адреса production-инфраструктуры и полные клиентские конфигурации.
