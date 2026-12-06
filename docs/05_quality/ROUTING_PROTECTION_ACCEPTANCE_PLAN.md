# Routing Protection — подробный план проверок и приёмки

> **Целевая ветка:** `feature/remnawave-api-auth-and-fresh-install`  
> **Статус документа:** план приёмки; live-проверки не запускались этим документом.  
> **Общий статус:** IMPLEMENTATION_PRESENT / LOCAL_TESTS_EXIST / LIVE_ACCEPTANCE_NOT_RUN / INSTALLER_WIRING_NOT_VERIFIED.  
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

### 2.4 Критичный API scope gap — блокер до live whitelist

Общий helper `lib/remnawave_api.py` в текущей реализации разрешает только три fine-grained scope Config Profiles:
- `config-profiles:list`;
- `config-profiles:get`;
- `config-profiles:update`.

При этом Client Whitelist использует тот же shared token, но обращается к `/api/subscription-templates` (GET list, GET detail, PATCH). Поэтому текущий token contract **не доказывает**, что Client Whitelist сможет работать с этим токеном. Не считать whitelist live-ready до закрытия этого разрыва.

Обязательные действия:
1. На disposable Panel получить реальный `GET /api/tokens/scopes`.
2. Найти в каталоге точные endpoint entries для всех трёх операций Subscription Templates: method + path + key.
3. Проверить, поддерживает ли Panel отдельные list/get/update scopes именно для этих endpoint.
4. Расширить resolver только точными scope keys, которые реально объявлены каталогом, без угадывания имён.
5. Если каталог не предоставляет однозначные granular scopes, оставить fail-closed и зафиксировать BLOCKED; не использовать wildcard или resource-wide grant как workaround.
6. Добавить тесты на отсутствие scope, дубликат endpoint, неверный method/path, broad scope вместо endpoint scope и отсутствие wildcard fallback.
7. Проверить, что итоговый shared token содержит минимальный набор scopes для реально включённых consumers (Whitelist, Server Guard, WARP/MASQUE и другие подтверждённые потребители). Не добавлять права на несуществующие/неподключённые функции.

До этого исправления API-тесты Config Profiles не закрывают Client Whitelist.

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

### WL-01 — API token и scope coverage
**Уровень:** L0/L2/L3 · **Статус:** BLOCKED до закрытия scope gap

- Подтвердить, что shared token валиден через Config Profiles, как сейчас делает общий helper.
- Проверить фактический scope catalog для Subscription Templates.
- Проверить GET list, GET detail и PATCH отдельными операциями.
- Убедиться, что token не может изменять Config Profiles, пользователей, Node, inbound или другие ресурсы, не требуемые включёнными функциями.
- Проверить, что отсутствующий scope останавливает настройку до создания токена.
- Проверить revoke/rollback токена, если выдача токена прошла, но последующая проверка или сохранение не удались.

**PASS:** реальные запросы выполняются с минимальными granular scopes; нерелевантные операции запрещены; токен и credentials не попадают в логи.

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
- компенсационный PATCH восстанавливает исходную конфигурацию;
- read-back подтверждает исходный state;
- Xray возвращается к прежней конфигурации и healthy state;
- если Panel rollback успешен, а runtime rollback нет — результат не объявляется PASS;
- все ошибки и recovery actions отражены в сообщении и evidence.

**PASS:** исходное состояние восстановлено и проверено либо состояние честно обозначено как degraded/needs manual recovery с точными действиями.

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

### INT-01 — Один shared API token для нескольких consumers
**Уровень:** L0/L2/L3 · **Статус:** BLOCKED до закрытия scope gap

Составить матрицу потребителей и минимальных прав:
- Client Whitelist: Subscription Templates list/get/update;
- Server RU Guard: Config Profiles list/get/update;
- WARP/MASQUE: Config Profiles list/get/update;
- другие потребители — только после подтверждения реального использования.

Проверить:
- каждый scope получен из live scope catalog по exact method/path/key;
- дубли и неоднозначность отвергаются;
- отсутствующие scopes приводят к fail-closed;
- нет wildcard/resource-wide grants;
- token scopes соответствуют только включённым компонентам;
- revoke/rotation не ломает конфигурацию незаметно;
- секрет хранится с permissions 0600, каталог 0700;
- логирование не раскрывает token, admin JWT, password.

**PASS:** один shared token покрывает только реальные вызовы выбранных функций и не содержит лишних прав.

### INT-02 — Установщик и пользовательский workflow
**Уровень:** L0/L2/L3/L4 · **Статус:** NOT_RUN

Проверить:
- где именно в installer/menu доступен Routing Protection;
- доступны ли Client Whitelist, Xray RU Guard и nftables RU Guard как независимые функции;
- можно ли отказаться от каждого компонента отдельно;
- не включается ли firewall apply автоматически при установке;
- требуется ли explicit confirmation для каждого mutation;
- preview показывает точный scope изменений;
- install/upgrade не перезаписывает пользовательские selectors, sidecar, backups и source data;
- повторный запуск обнаруживает уже настроенные компоненты;
- состояние компонента отражается в status/diagnostics;
- отключение компонента не удаляет чужие правила;
- ошибка одного компонента не оставляет другой в частично изменённом состоянии без явной диагностики.

**PASS:** wiring подтверждено по меню/сценариям; каждый компонент имеет независимый opt-in, preview, apply, status и safe disable. Если wiring отсутствует, фиксировать NOT_IMPLEMENTED/NOT_WIRED, а не PASS.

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

1. **Сначала закрыть API scope gap.** Получить live catalog на disposable Panel и определить granular Subscription Template scopes. До этого Client Whitelist live apply заблокирован.
2. Запустить существующие local regression tests для whitelist API/renderers, Server Guard и nftables Guard на точном SHA.
3. Провести disposable Panel acceptance для token scopes и Client Whitelist discovery/preview.
4. Провести whitelist apply/read-back/rollback на пяти тестовых шаблонах.
5. Провести Server RU Guard preview/apply/rollback и Xray runtime checks на отдельном тестовом профиле.
6. Провести nftables syntax/apply/read-back/coexistence/reboot/rollback на одноразовой VM с console recovery.
7. Проверить каждый компонент отдельно через installer/menu и проверить отсутствие непреднамеренного auto-apply.
8. Провести совместную проверку Xray + nftables + cascade/bridge.
9. Только после L3–L5 evidence принимать решение о production readiness и включении по умолчанию.

## 10. Текущий статус и открытые блокеры

| Область | Наличие реализации | Локальные/mock тесты | Disposable Panel/VM | Installer wiring | Итог |
|---|---|---|---|---|---|
| Client Whitelist | Есть | Тесты в репозитории; точный CI SHA фиксировать отдельно | NOT_RUN | NOT_VERIFIED | BLOCKED: shared token пока документирован/разрешён только для Config Profiles scopes |
| Server RU Guard | Есть | Есть локальное тестовое покрытие | NOT_RUN | NOT_VERIFIED | NOT_ACCEPTED |
| nftables RU Guard | Есть | Есть локальное тестовое покрытие | NOT_RUN | NOT_VERIFIED | NOT_ACCEPTED |
| Cross-component routing | Частично реализованные primitives | Не доказывает совместную работу | NOT_RUN | NOT_VERIFIED | NOT_ACCEPTED |

### Обязательные follow-up defects

- **RP-001 — Subscription Template API scopes:** расширить scope resolver по фактическому live catalog либо зафиксировать BLOCKED без broad permissions.
- **RP-002 — Consumer inventory:** собрать полный список всех вызовов shared token и связать каждый method/path с точным scope.
- **RP-003 — Disposable Panel acceptance:** проверить scopes, CRUD ограничения, payload contracts, apply/read-back/rollback.
- **RP-004 — Disposable VM nftables acceptance:** проверить kernel behavior, coexistence, persistence и recovery.
- **RP-005 — Xray runtime acceptance:** проверить конфигурацию и реальный трафик после apply/reload.
- **RP-006 — Installer wiring audit:** подтвердить menu/profile wiring, opt-in, preview, apply, status и disable.
- **RP-007 — Cross-component traffic acceptance:** проверить Xray + nftables + bridge без silent fallback/leak.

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
