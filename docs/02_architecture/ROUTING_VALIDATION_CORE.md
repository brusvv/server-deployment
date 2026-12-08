# Routing Validation Core — архитектура, реализация и UX-план

**Статус:** проектное предложение для ветки `feature/remnawave-api-auth-and-fresh-install`. Документ не утверждает, что описанные здесь новые возможности уже реализованы или прошли runtime acceptance.

**Назначение:** определить единый способ проверять Routing Profiles, генерируемые конфигурации, Xray routing, ссылки на объекты, GeoData и nftables, а также дать оператору возможность заранее увидеть, куда пойдёт конкретный домен или IP.

## 1. Цели и границы

Нужно развить существующую подсистему Routing & Protection, не создавать параллельную реализацию.

Сохраняются существующие компоненты:
- `lib/routing/common/models.py` — типизированная модель доменов, suffix/exact и CIDR, нормализация IDNA;
- `lib/routing/profiles/` — загрузка YAML Routing Profiles, проверка схемы, совместимости ролей и ссылок на списки;
- `lib/routing/whitelist/` — DLC expansion, рендереры Xray/sing-box/Mihomo/Stash/Clash и Panel API orchestration;
- `lib/routing/server_guard.py` — Server Xray RU Guard;
- `lib/routing/nft_guard.py` — nftables RU Guard.

Новые возможности должны использовать существующую модель, а не дублировать парсинг доменов и CIDR.

Подсистема не должна:
- менять поведение Standard и обычного Extended без явного выбора;
- автоматически создавать живой A→B bridge там, где он ещё не реализован и не принят;
- применять конфигурацию в режимах check или preview;
- трактовать mocked/unit tests как доказательство работы реального Panel, Xray или Linux kernel.

## 2. Предлагаемая структура Validation Core

Добавить слой `lib/routing/validation/`:

```text
lib/routing/
  common/models.py
  profiles/
  validation/
    __init__.py
    orchestrator.py
    report.py
    profile.py
    xray.py
    references.py
    geodata.py
    nftables.py
  whitelist/
  server_guard.py
  nft_guard.py
```

Ответственность модулей:

| Модуль | Назначение |
|---|---|
| `orchestrator.py` | Последовательно запускает применимые проверки и агрегирует результат |
| `report.py` | Единый тип результата, severity, code, field path, message и remediation |
| `profile.py` | Routing Profile schema, role/install-profile compatibility и policy invariants |
| `xray.py` | Проверка итогового Xray routing payload |
| `references.py` | Ссылочная целостность inboundTag, outboundTag, balancerTag, selector и fallback |
| `geodata.py` | Проверка доступности GeoIP/GeoSite-файлов, категорий и атрибутов |
| `nftables.py` | Проверка сетевых наборов, ownership, конфликтов и сгенерированного ruleset |

`common/models.py` остаётся источником типизированной нормализации доменов/CIDR. Не делать из него универсальный парсер Xray.

## 3. Единый контракт ValidationReport

Каждая проверка возвращает машинно-читаемый результат. Предлагаемые статусы:
- `PASS` — проверка выполнена и пройдена;
- `WARNING` — неблокирующее замечание;
- `FAILED` — конфигурация некорректна, Apply запрещён;
- `BLOCKED` — проверку нельзя завершить из-за отсутствующей зависимости или неизвестного состояния;
- `NOT_RUN` — проверка неприменима или не запускалась, с обязательным указанием причины.

Пример:

```json
{
  "status": "FAILED",
  "profile": "foreign-single",
  "checks": [
    {"id": "PROFILE_COMPATIBILITY", "status": "PASS"},
    {
      "id": "OUTBOUND_REFERENCES",
      "status": "FAILED",
      "errors": [{
        "path": "routing.rules[4].outboundTag",
        "code": "UNKNOWN_OUTBOUND_TAG",
        "message": "Referenced outbound does not exist: proxy-ru"
      }]
    },
    {"id": "XRAY_ENGINE", "status": "NOT_RUN", "reason": "blocked by reference errors"}
  ]
}
```

Результат должен включать:
- версию схемы и валидатора;
- ID и версию выбранного Routing Profile;
- install profile и server role;
- source/config SHA-256;
- версии/пути движков и GeoData;
- список checks с ID, status, severity, code, JSON path, человекочитаемым сообщением и рекомендацией;
- общий итог и причину блокировки.

Секреты, токены, UUID клиентов и приватные данные в отчёт не включать.

## 4. Слои валидации

### 4.1 Profile и source validation

Переиспользовать текущий profile loader и типизированный parser. Проверять:
- schema version и unknown/duplicate keys;
- ID и совместимость Routing Profile с install profile и server role;
- обязательные поля и policy invariants;
- ссылки на списки, допустимые типы записей;
- пустые, повреждённые, устаревшие и недоступные источники;
- symlink/path traversal и происхождение источников;
- целостность сгенерированных файлов по sidecar/hash.

Проверка должна различать исходные данные, сгенерированный артефакт и активное состояние.

### 4.2 Structural Xray validation

Для финального сгенерированного Config Profile проверять:
- JSON shape, типы и допустимые поля;
- уникальность outbound/balancer tags;
- обязательные DIRECT/BLOCK только там, где это требование выбранной политики;
- наличие outboundTag и balancerTag;
- ссылки balancer.selector и fallbackTag;
- inboundTag по актуальному inventory соответствующего Node, не только по одному Config Profile;
- корректность port/sourcePort и диапазонов;
- корректность IP/CIDR;
- корректность regexp;
- пустые условия, конфликтующие matcher-поля и неизвестные значения;
- сохранять unknown extension fields, если они допустимы upstream, а не удалять их ради жёсткой локальной схемы.

Нужно учитывать порядок правил Xray: раннее правило может затенять более позднее. Сообщать о доказуемом shadowing как WARNING/FAILED по policy; не пытаться вычислять произвольную логику всех matcher комбинаций собственным неполным анализатором.

### 4.3 Reference validation

Создать реестры tags:
- outbound tags из финального Config Profile и разрешённых runtime/subscription источников, если они применимы;
- balancer tags;
- inbound tags из Node inventory / API или подтверждённого локального источника;
- встроенные и зарезервированные значения по контракту конкретного Xray release.

Не путать Config Profile с фактическим runtime inventory. Если inventory недоступен, ссылки на runtime inbounds получают BLOCKED, а не ложный PASS.

### 4.4 GeoData validation

Проверять:
- какой asset directory действительно использует целевой Xray;
- наличие и читаемость необходимых geosite/geoip/ext-файлов;
- синтаксис ссылок, правильный тип GeoIP/GeoSite;
- существование category code;
- существование используемых category attributes;
- совместимость с конкретной версией GeoData.

Не пытаться проверять обычные домены через GeoData. DNS-resolution применяется отдельно, когда политика действительно требует проверки актуальных адресов (например, Guard ALLOW preflight).

### 4.5 Validation by Xray Core

Окончательную проверку допустимости Xray routing выполнять штатным конфигурационным загрузчиком Xray Core, а не самописным regex parser.

Предлагается небольшой Go helper, собираемый против той же закреплённой версии Xray Core, что используется целевым RemnaNode. Для routing-блока использовать соответствующий core config loader / RouterConfig.Build() либо актуальный публичный API конкретного закреплённого release.

Контракт helper:
- stdin: только финальный routing payload и необходимые несекретные metadata;
- stdout: JSON ValidationReport fragment;
- stderr: диагностические сообщения без секретов;
- exit 0: core build прошёл;
- exit code non-zero: ошибка валидации или невозможность проверки;
- версию helper и core указывать явно.

Перед запуском сверять версию helper с целевым Node Core. Несовпадение или отсутствие нужных GeoData — BLOCKED. Нельзя автоматически скачивать и запускать непроверенный бинарник. Сборка/доставка helper должна быть закреплена по версии и checksum.

Core build доказывает, что соответствующий блок может быть построен данным loader. Это не гарантирует, что полный конфиг Panel/Node успешно применится и запустится. Для этого нужны disposable Node acceptance и runtime health/read-back.

### 4.6 nftables validation

Переиспользовать `nft_guard.py`, расширяя его по отдельному плану:
- проверка полного source snapshot и CIDR;
- IPv4 и IPv6 при наличии подтверждённых источников обоих семейств;
- обнаружение пересечений и непреднамеренного покрытия управляющих адресов;
- подтверждение ownership собственной таблицы и hook;
- совместимость с UFW/iptables/nftables и существующим firewall;
- сохранение SSH/control-plane пути;
- `nft -c` для полного candidate batch;
- preview/diff, backup, apply, read-back, compensation rollback.

Пока нет проверенного IPv6 RU-zone источника и принятой IPv6 реализации, отчёт должен явно указывать IPv4-only coverage. Не обозначать это как dual-stack protection.

## 5. Domain Route Inspector — интерактивная проверка сайта

Это отдельная пользовательская возможность поверх Validation Core. Оператор вводит домен/IP, например `ozon.ru`, и получает объяснение, какой маршрут будет выбран текущей конфигурацией.

### 5.1 Принцип

Проверка должна отвечать на вопрос: «Как текущая или подготовленная конфигурация обработает подключение к этому назначению?»

Нужно различать два режима:

1. **Current / Active** — проверка реально применённой конфигурации и активного состояния движка.
2. **Preview / Candidate** — проверка конфигурации, которая только подготовлена для Apply, но ещё не применена.

В отчёте всегда указывать режим, snapshot/config hash, Node/role, версию движка и время проверки. Не выдавать preview за фактическое состояние.

### 5.1.1 Где выполняется проверка и где оператор вводит домен

**Выполнение — на стороне сервера/целевого Node. Ввод — через интерфейс управления.** Это два разных слоя:

- оператор задаёт домен и параметры в CLI или будущем web UI;
- серверный Inspector получает snapshot конфигурации, inventory inbound/outbound, Xray Core version и необходимые GeoData;
- решение маршрутизации проверяется в контексте целевого Node, а не в браузере или на компьютере оператора;
- клиентский браузер (в будущем web UI) только передаёт запрос и отображает отчёт. Он не читает Xray config и не определяет маршрут самостоятельно.

DNS для route decision должен выполняться тем DNS-механизмом и в том контексте, которые соответствуют проверяемому Xray Node. Нельзя подменять его DNS-разрешением в браузере пользователя или на произвольном management host.

#### MVP: текущая CLI-реализация

Точка входа:

`Manage → Validate → Domain Route Inspector`

Интерактивный сценарий в `lib/domain_route_inspector.py`:

1. Оператор вводит домен/IP.
2. Выбирает TLS, HTTP или отсутствие sniffed protocol (для TLS/HTTP формируется соответствующий атрибут).
3. Получает каталог Nodes из Panel API и выбирает Node по номеру.
4. Явно подтверждает, что выбранная Node установлена на **текущем сервере**.
5. Видит активный Config Profile выбранной Node и выбирает один Inbound либо `0 — все активные Inbound`.
6. При доступности пользовательского каталога может выбрать User; отсутствие доступа к `/users` не блокирует проверку.
7. Для каждого выбранного Inbound запускается отдельный локальный `RoutingService.TestRoute`, а результаты выводятся независимо.

**Ограничение идентификации Node:** RemnaNode запускает локальный Xray Core внутри контейнера. Выбор Node в Panel не переключает RPC на другую VPS. На текущем MVP имя/UUID Node и активный Config Profile берутся из Panel, а соответствие Node текущему серверу подтверждает оператор. Поле отчёта `nodeVerification=OPERATOR_CONFIRMED` — это именно подтверждение оператора, а не машинно доказанное соответствие. Если выбрана удалённая Node, локальный TestRoute всё равно проверит локальный контейнер. Автоматический Node-to-host identity binding остаётся отдельной задачей; нельзя выдавать выбор из Panel за доказательство удалённого выполнения.

**API credentials:** Route Inspector использует отдельное хранилище
`/var/lib/server-deployment/remnawave/route-inspector-api.json` с каталогом `0700` и файлом `0600`. Точный read-only scope set:

- `nodes:list` — `GET /api/nodes`;
- `config-profiles:list` — `GET /config-profiles`.

`config-profiles:get` не запрашивается: каталог использует только список
Config Profiles для сопоставления `activeConfigProfileUuid` с именем.
Предыдущие токены с точным старым набором read-only scopes
(`nodes:list`, `config-profiles:list`, `config-profiles:get`, `users:list`)
принимаются для совместимости; любые дополнительные scopes, включая write
или wildcard, отклоняются. Новые токены получают два обязательных scope. Дополнительно
`users:list` запрашивается только если Panel явно объявляет точную пару
`GET /api/users` → `users:list`; без неё токен остаётся Node/Profile-only, а
User context пропускается. Для проверки маршрута доступ к User directory не
требуется.

Этот токен отделён от общих Config Profile credentials и Client Whitelist token. Запрос `GET /api/users` — необязательная попытка получить User context; для неё не запрашивается scope, и отказ Panel не мешает Node/Profile/Inbound selection. Wildcard и write scopes не запрашиваются.

**Core adapter:** текущий MVP вызывает SDK внутри существующего контейнера `remnanode`, используя локальный abstract Unix socket RemnaNode. В RPC передаётся `PublishResult=false`. Успешный ответ подтверждает только то, что локальный Xray RoutingService обработал переданный RoutingContext и выбрал outbound. Это не connectivity test и не проверка фактического сетевого выхода/каскада.

**Статусы:**
- `CORE_CONFIRMED` — Xray вернул outbound для явно совпавшего правила.
- `DEFAULT_OUTBOUND` — RPC ответил ошибкой `common.ErrNoClue` / `not enough information`: явное правило не совпало, поэтому обычный Xray Dispatcher использует первый настроенный outbound. Это штатный fallback, а не BLOCK и не ошибка проверки.
- `BLOCKED` — RPC или обязательная локальная зависимость недоступны; при такой ошибке нельзя предполагать DIRECT или любой другой fallback.

Поведение `DEFAULT_OUTBOUND` намеренно повторяет UX 3x-ui: `matched=false` показывается как «ни одно правило не совпало — используется исходящий по умолчанию (первый)». Сам `RoutingService.TestRoute` не возвращает tag этого fallback, поэтому `decision.outboundTag` остаётся null, а `decision.fallback.strategy` имеет значение `FIRST_OUTBOUND`. Если найден локальный config snapshot, Inspector может показать первый outbound как `firstOutboundCandidate`, но обязательно с `runtimeVerified=false`: файл может не соответствовать активному runtime config. Если RemnaNode генерирует конфигурацию динамически и snapshot отсутствует, конкретный tag не выводится.

Для `DEFAULT_OUTBOUND` confidence остаётся `PARTIAL`: Core подтвердил отсутствие совпавшего явного правила, но не вернул tag первого outbound. Отсутствующие поля RoutingContext перечисляются отдельно как ограничения и сами по себе не доказывают причину отсутствия совпадения. `matchedRuleTag` остаётся null: TestRoute не возвращает идентификатор совпавшего правила. DNS A/AAAA берутся из system resolver как контекст и передаются в TargetIPs; это не доказывает совпадение system resolver с DNS-механизмом Xray.

Upstream UX reference: [3x-ui RouteTester](https://github.com/MHSanaei/3x-ui/blob/0fcf0486303e24618612ce2e203705090332c90a/frontend/src/pages/xray/routing/RouteTester.tsx) and [3x-ui TestRoute adapter](https://github.com/MHSanaei/3x-ui/blob/0fcf0486303e24618612ce2e203705090332c90a/internal/xray/api.go).

MVP реализует только **Active / read-only**. Preview/Candidate, автоматическая идентификация локальной Node, matched-rule trace, per-IP mixed-path analysis и A→B multi-hop verification не объявляются реализованными.

#### Будущий web UI

После CLI MVP можно добавить форму в аутентифицированный интерфейс управления. Она должна отправлять те же поля в ограниченный server-side validation endpoint/agent на целевом Node (или в management backend, который безопасно делегирует запрос Node). Результат и модель `ValidationReport` должны быть одинаковыми для CLI и web UI — не создавать отдельную реализацию маршрутизации.

Web UI требует отдельной реализации: аутентификация и RBAC, ограничение доступных Node, rate limiting, аудит запросов и read-only credentials. Web UI не должен предоставлять произвольное чтение файлов или возможность менять конфигурацию через Inspector. До появления такого интерфейса ввод доступен через интерактивный терминал Manage на сервере.

#### Граница read-only

Domain Route Inspector — диагностическая операция. В Active и Preview он не должен:

- выполнять PATCH/POST/DELETE в Remnawave Panel;
- менять Config Profile, subscription templates или routing rules;
- записывать candidate в активный Xray config;
- перезапускать Xray/RemnaNode;
- применять nftables rules или изменять firewall;
- менять DNS-настройки или системный resolver.

Для получения runtime-состояния использовать read-only API/диагностический интерфейс и минимально необходимые права. Если текущая интеграция не позволяет получить данные без записи, результат должен быть BLOCKED; нельзя обходить ограничение записью временной конфигурации в production.

### 5.2 Ввод и нормализация

- принимать hostname, FQDN или IP; scheme/path не принимать в поле домена (например, `https://ozon.ru/catalog` должен попросить ввести `ozon.ru`);
- нормализовать регистр, trailing dot и IDNA;
- проверять доменный синтаксис через существующий `normalize_domain()`;
- при необходимости разрешать A и AAAA с TTL и timestamp;
- не считать DNS единственным источником истины: Xray может маршрутизировать по домену, IP, sniffed protocol, inbound, user, port и network;
- позволять задать контекст проверки: Node/role, inbound, TCP/UDP, порт, user/email, sniffed protocol;
- если контекст не задан, использовать явно описанный default test context и предупреждать, что реальный клиентский поток может отличаться.

### 5.3 Предлагаемый pipeline

1. Получить актуальный active или candidate config snapshot.
2. Нормализовать введённый hostname/IP.
3. Для домена получить A/AAAA (если DNS необходимо для проверки IP/CIDR matcher); зафиксировать ответы и TTL.
4. Создать тестовый RoutingContext с выбранными inbound/network/port/user/protocol.
5. Сначала выполнить диагностический проход по правилам с сохранением индекса, комментария/имени и условия, которое совпало.
6. Получить фактическое решение от маршрутизатора Xray Core через штатный Route Test API, если он доступен для данного target Node/version.
7. Сопоставить результат core с диагностическим pass и вывести правило/условия. Если достоверно определить rule index нельзя, показать только доказанное решение и перечислить неопределённость; не угадывать.
8. Рассчитать следующий hop/bridge/egress policy только если он явно смоделирован и доступен. Для A→B проверять обе стороны отдельно и отображать всю цепочку.
9. Вывести результат и ограничения.

Предпочтительно использовать встроенный Route Test/diagnostic интерфейс Xray Core, если он доступен в целевой версии. Обычный `TestRoute` может вернуть outbound/balancer, но не обязательно rule index и не всегда все входные metadata; это требует проверки по закреплённой версии Core. Если нужен собственный trace, он должен использовать ту же matcher реализацию/порядок Xray и быть помечен как диагностический, а не как источник истины.

### 5.4 Отображение результата

Для `ozon.ru` UI может показать, например (условный сценарий, НЕ фактический текущий результат):

```text
Domain: ozon.ru
Mode: Preview
Node: VPS B / Exit

Decision: BLOCK
Matched rule: #3 — RU domain block
Matcher: geosite:category-ru
Outbound: BLOCK

DNS:
  A: <resolved addresses>
  AAAA: <resolved addresses>

Reason:
  Domain matched the RU-domain block rule.

Warnings:
  Actual result can differ for another inbound, user, port,
  network, protocol or a changed DNS response.
```

Реальное значение не должно быть захардкожено. Вывод строится только по полученному config snapshot и ответу движка.

Другие возможные маршруты:
- `DIRECT`;
- `PROXY / outbound tag`;
- `BALANCER / balancer tag` с выбранным target, если его можно подтвердить;
- `BRIDGE A → B → outbound`;
- `BLOCK`;
- `DEFAULT OUTBOUND`, если ни одно явное правило не совпало: Xray использует первый настроенный outbound; конкретный tag показывать только как runtime-confirmed при наличии подтверждённого runtime-порядка, иначе оставить неизвестным;
- `UNKNOWN / BLOCKED`, если не хватает состояния для достоверного вывода.

### 5.5 DNS и CDN caveats

- Для доменного правила Xray может использовать имя домена; DNS-ответы сами по себе не должны менять domain match.
- Для IP/CIDR/GeoIP-правил результат может зависеть от DNS answer, domainStrategy, sniffing и порядка правил.
- CDN возвращает динамические и географически различные IP. Сохранять набор ответов, TTL и resolver; не объявлять их вечными.
- Один и тот же сайт может иметь разные ответы для A и B, IPv4/IPv6, TCP/UDP и разных клиентов.
- DNS resolution failure даёт неполный результат (BLOCKED/partial), а не вывод «пойдёт direct».
- Для домена с несколькими IP полезно показывать decision для каждого адреса и итог «mixed», если пути различаются.

### 5.6 A→B cascade view

Для каскадной схемы показывать отдельные hops:
- VPS A: inbound -> matched rule -> DIRECT либо SS bridge outbound;
- если выбран bridge, VPS B: соответствующий inbound -> Server RU Guard -> final outbound/BLOCK;
- состояние bridge и доступность Node должны быть проверены;
- если B недоступен, не предполагать direct fallback; показывать отказ/unknown согласно действительной политике;
- проверять leak protection отдельными runtime-тестами.

### 5.7 Условия достоверности

Каждое отображение маркировать:
- **Core-confirmed** — решение подтверждено Route Test API работающего движка;
- **Config-simulated** — вычислено на snapshot без runtime подтверждения;
- **Partial** — отдельные matcher/next hops не удалось подтвердить;
- **Blocked** — отсутствует обязательный config, Node, geodata или DNS.

Нельзя показывать просто «будет proxy», если известен только outbound tag, но не подтверждён следующий сетевой hop.

### Дополнение: проверка контракта Xray gRPC по материалам server-manager-1

Проверена ветка `brusvv/server-manager-1:feat/users-only-backup-restore` на commit `5118aac5178fe1e2bc0dfdcd51cc7cb82c96ba46`.

Подтверждённые сведения:
- Remnawave Panel API обслуживает `127.0.0.1:3000`; это REST API панели, не Xray Router API.
- RemnaNode работает как контейнер `remnanode`, `network_mode: host`; его Xray — rw-core внутри контейнера.
- В `docs/ENGINEER.md` указано, что статистика RAM берётся через Xray gRPC `GetSysStats` на `:61000`.
- Порт `2222` в настройках Node — management/control связи ноды с Panel; он не подтверждён как публичный Route Test API.
- В указанной ветке не найден вызов `RoutingService.TestRoute`, его protobuf контракт, клиент или forwarding endpoint.

Следствие: цифра `:61000` подтверждает только наличие gRPC Stats endpoint в описанной архитектуре. Она НЕ доказывает, что на том же listener зарегистрирован `RoutingService`, что сервис доступен локальному CLI, что включён reflection или что его auth/security policy допускает диагностический вызов. Поэтому нельзя просто отправить туда `TestRoute` и объявить маршрут.

Для следующего шага требуются точный образ/tag/digest `remnawave/node` и соответствующий rw-core commit/build, затем проверка зарегистрированных gRPC services/proto в этом релизе. Только после этого добавлять адаптер. Не сканировать порты и не экспериментировать с production gRPC endpoint в обычном режиме Inspector.

## 6. Режимы работы и единый Apply workflow

Единые режимы для Installer, Manage и CLI:

### Check
- только чтение;
- не создавать временные production artifacts и не изменять Panel/Node/firewall;
- полный ValidationReport;
- отсутствующие зависимости — BLOCKED.

### Preview
- собрать все будущие артефакты;
- проверить source/config hashes;
- построить candidate Config Profiles и subscription templates;
- выполнить structural/reference/GeoData/Xray/nft checks;
- показать diff и план изменений;
- никаких live PATCH, firewall apply или перезапуска.

### Apply
- требовать явное подтверждение и root/operator context;
- повторить preflight непосредственно перед записью;
- проверить, что snapshot не изменился после Preview;
- создать приватные резервные копии;
- применять независимые компоненты транзакционными шагами;
- после каждого шага выполнять read-back и, где применимо, runtime health check;
- при неудаче выполнять compensation в обратном порядке;
- не перетирать более новое внешнее состояние;
- показывать полный статус rollback и путь recovery backup.

Panel API, Node runtime, nftables и subscription templates не образуют одну настоящую транзакцию. Оркестратор должен реализовывать Saga/compensating transactions с явным журналом шагов, а не обещать атомарный rollback.

## 7. Installer profiles и Manage integration

| Install profile | Routing Profile | Политика |
|---|---|---|
| Standard | не включать автоматически | текущее поведение без изменений |
| Extended | не включать автоматически | текущее поведение без изменений |
| Extended+ | `foreign-single` | Client Whitelist + Xray RU Guard + nftables RU Guard |
| Cascade A / Entry | `ru-entry` только после готовности Entry Node и bridge | RU direct, foreign via bridge |
| Cascade B / Exit | `foreign-exit` | Server Guard; Client Whitelist выключен по умолчанию |

Extended+ — вариант комплектации Extended, не новая топология. В нём Routing Protection является обязательным этапом. Если компонент не прошёл проверку или не применился, установщик не должен сообщать о полном успехе Extended+.

Обычные Standard и Extended не должны незаметно менять поведение.

Routing Protection должна быть доступна:
- как этап Extended+ installation;
- из Manage server для последующей настройки/обслуживания;
- в read-only check и preview;
- как отдельные операции статуса, preview, apply и disable для каждого компонента.

Первый этап интеграции в Manage предоставляет только проверку состояния,
подготовку закреплённого DLC-источника, локальную сборку Whitelist и три
предварительных просмотра. Действия Apply/Disable пока не предлагаются.
Они будут добавлены после проверки API scopes на живой Panel и предварительных
проверок хоста/firewall, с подтверждённым восстановлением после ошибки.

Cascade A нельзя считать готовым только потому, что YAML profile описывает bridge. До включения трафика необходима завершённая Entry Node lifecycle и L5 A→B acceptance.

## 8. API scopes и блокеры

В `lib/remnawave_api.py` реализованы два отдельных managed token stores:
- Config Profiles: `/var/lib/server-deployment/remnawave/api.json`;
- Client Whitelist: `/var/lib/server-deployment/remnawave/client-whitelist-api.json`.

Второй token запрашивает только точные `subscription-template:list`,
`subscription-template:get` и `subscription-template:update` scopes.
Ресурс и method/path/key сверяются с фактическим `GET /api/tokens/scopes`
самой Panel; неизвестная, неоднозначная или более широкая permission приводит
к fail-closed. Token первого consumer не мигрируется и не повышается до прав
второго consumer. Оба managed stores хранятся отдельно с каталогом `0700` и
файлом `0600`; eGamesAPI Subscription Page token не переиспользуется.

Runtime проверки прав на живой Panel всё ещё обязательны: mock tests не
подтверждают, что конкретная установленная версия Panel объявляет эти exact
scopes.

## 9. Тестирование и acceptance

Расширить существующие тесты, не дублировать тестовые entry points:
- `tests/routing-core.py` — модели, профили, политика;
- `tests/whitelist-renderers.py` — безопасное и повторяемое построение шаблонов;
- `tests/whitelist-api.py` — API план, read-back, concurrency и rollback;
- `tests/server-guard.py` — Config Profile merge/apply/rollback;
- `tests/nft-guard.py` — nft candidate, ownership, failure injection и restore;
- добавить `tests/routing-validation.py` — единый report/orchestrator/reference checks;
- добавить `tests/domain-route-inspector.py` — нормализация, DNS fixtures, contexts, per-IP mixed paths, route decisions и confidence labels;
- интегрировать новые тесты в `tests/ci-fast.sh` и manifest.

Acceptance уровни:
- L0 source audit;
- L1 unit/regression;
- L2 mocked integration;
- L3 disposable Remnawave Panel;
- L4 disposable VM с настоящими Xray/nftables/systemd;
- L5 тестовые подписки/клиенты и реальные направления трафика на двух узлах.

CI не доказывает L3–L5. Live acceptance фиксировать по точному SHA и среде.

## 10. Предлагаемая последовательность разработки

1. **Validation Core MVP:** ValidationReport, orchestrator, profile/source/reference structural checks.
2. **Xray Core adapter:** pinned Go helper, версия/asset contract, тесты реальных ошибочных и корректных конфигураций.
3. **Domain Route Inspector:** сначала Config-simulated с ясными limitations, далее Core-confirmed на disposable/live read-only Node.
4. **Safe apply orchestration:** общий журнал Saga, preview hashes, optimistic concurrency и проверяемые compensation steps.
5. **API permissions:** закрыть Subscription Templates scope gap на disposable Panel.
6. **nftables IPv6:** после подтверждения полноценного IPv6 RU-zone источника и отдельной runtime acceptance.
7. **Extended+ / Manage integration:** только после успешных предыдущих блокеров.
8. **L3–L5 acceptance:** Panel, VM, single-node и two-node cascade.

## 11. Критерии готовности

Validation Core:
- единый report формируется во всех entry points;
- каждая ошибка имеет код и точный path;
- неизвестное состояние не выдаётся за PASS;
- Check/Preview не изменяют live-состояние;
- Xray helper version соответствует target Node;
- reference inventory различает Panel config и runtime Node inventory.

Domain Route Inspector:
- принимает hostname/IP и валидирует ввод;
- показывает active или candidate snapshot;
- позволяет задавать inbound/network/port/user/protocol;
- выводит подтверждённое решение, совпавшее правило, outbound/balancer и известные следующие hops;
- отдельно показывает DNS A/AAAA, TTL, per-IP decisions и mixed outcomes;
- при недостатке данных показывает Partial/Blocked вместо выдуманного результата;
- для cascade показывает оба узла, только если доступны обе конфигурации и их runtime state;
- результат воспроизводим по hash snapshot и времени проверки.

Apply safety:
- ни один FAILED/BLOCKED обязательной проверки не допускается к Apply;
- операции подтверждаются отдельно, резервируются и read-back проверяются;
- fault injection доказывает компенсацию на одноразовых средах;
- более новое внешнее состояние не перезаписывается при rollback.

## 12. Связанные документы

- [Общая архитектура Routing & Protection](02_architecture/ROUTING_PROTECTION_ARCHITECTURE.md).
- [Подробный план runtime acceptance](05_quality/ROUTING_PROTECTION_ACCEPTANCE_PLAN.md).
- [Архитектура установщика](02_architecture/INSTALLER_ARCHITECTURE.md).
- [Контракт конфигурации](02_architecture/CONFIGURATION_CONTRACT.md).



## 13. Реализация Domain Route Inspector: Xray TestRoute

В ветке feature/domain-route-inspector-mvp реализован read-only адаптер к штатному **RoutingService.TestRoute** для актуального RemnaNode.

### 13.1 Транспорт и обнаружение

В текущем RemnaNode Xray API не следует вызывать через Panel REST API, Node management port или предположительный TCP :61000.

Node формирует Xray API config с сервисами **HandlerService**, **StatsService** и **RoutingService**, а API inbound слушает абстрактный Unix socket. Имя сокета динамически генерируется при старте и сохраняется в **/run/s6/container_environment/XTLS_API_SOCKET_PATH**. Node подключает SDK к этому адресу через **unix-abstract** resolver.

Inspector использует read-only **docker inspect** для обнаружения работающего **remnanode**, а затем запускает короткий Node.js helper через **docker exec -i --workdir /opt/app**. Helper:
- загружает те же **@grpc/grpc-js**, **nice-grpc** и **@remnawave/xtls-sdk**, которые находятся в runtime image (entrypoint для module resolution — **/opt/app/dist/main.js**);
- читает динамическое имя abstract socket;
- повторяет совместимый с RemnaNode **AbstractUdsResolver**;
- вызывает **api.router.rawClient.testRoute()** с deadline 7 секунд;
- выставляет **PublishResult: false** и закрывает gRPC channel.

Если используется нестандартный образ/расположение приложения, допустимы только явные локальные overrides:
- **SD_XRAY_CONTAINER** — имя контейнера (по умолчанию remnanode);
- **SD_XRAY_NODE_WORKDIR** — рабочий каталог в контейнере (по умолчанию /opt/app);
- **SD_XRAY_NODE_ENTRY** — JS entrypoint для createRequire (по умолчанию /opt/app/dist/main.js).

Никакой TCP-порт не открывается и не сканируется. Panel API token не используется. Если сокет, SDK, routing service или Core недоступны, результат — **BLOCKED**, не предположительный outbound.

Upstream contracts:
- [RemnaNode app module and abstract-socket SDK connection](https://github.com/remnawave/node/blob/main/src/app.module.ts)
- [RemnaNode abstract Unix resolver](https://github.com/remnawave/node/blob/main/src/common/utils/unix-abstract.resolver.ts)
- [RemnaNode-generated Xray API inbound and registered services](https://github.com/remnawave/node/blob/main/libs/contract/constants/xray/stats.ts)
- [Remnawave XTLS SDK RouterService](https://github.com/remnawave/xtls-sdk/blob/main/src/router/router.service.ts)
- [Xray RoutingService protobuf contract](https://github.com/XTLS/Xray-core/blob/main/app/router/command/command.proto)

### 13.2 RoutingContext

Inspector передаёт поля, которые реально поддерживаются Xray **RoutingContext**:
- destination: **TargetDomain** либо **TargetIPs**;
- **Network**: TCP = 2, UDP = 3;
- **TargetPort**;
- optional **InboundTag**, **SourceIPs**, **SourcePort**, **User**, **Protocol**, **Attributes**.

CLI flags:
- **--inbound-tag**
- **--target-ip** (repeatable, для нескольких A/AAAA адресов или IP/CIDR/GeoIP условий)
- **--source-ip**, **--source-port**
- **--user**, **--protocol**
- **--attribute key=value** (repeatable)

Для интерактивного запуска Manage сначала запрашивается домен/IP, затем протокол. Для домена системные A/AAAA ответы, если разрешение успешно, автоматически передаются в **TargetIPs**. Это именно синтетический routing context для **TestRoute**, а не DNS-запрос, выполненный самим Core в ходе реального соединения. Системный resolver может вернуть другой адрес, чем DNS resolver Xray во время реального трафика; оператор может переопределить список через **--target-ip**.

Если context-поле не задано, Inspector явно перечисляет связанные ограничения в отчёте. Например, без **InboundTag** нельзя считать проверенными правила с фильтром по inbound; для IP/CIDR/GeoIP matcher'ов важны адреса в **TargetIPs**.

Меню протокола задаёт только поле **Protocol** в передаваемом **RoutingContext** и повторяет набор Route Tester из 3x-ui: **HTTP** → `http`, **TLS** → `tls`, **QUIC** → `quic`, **BitTorrent** → `bittorrent`, **Do not specify protocol** → пустое значение. Inspector не выполняет TLS handshake или HTTP request и не извлекает SNI/Host. Он также не создаёт автоматически псевдо-атрибуты `tls.server_name` или `http.host`; дополнительные **Attributes** передаются только явно через **--attribute key=value**.



### 13.2.1 Быстрая проверка маршрута

В Manage добавлен отдельный раздел **Quick route checks**:
- **Check domain/IP** — одна проверка с выбором Inbound или без inbound-фильтра;
- **Check every active Inbound** — серия отдельных TestRoute-вызовов по всем активным Inbound выбранной Node.

Форма и краткий итог ориентированы на текущий Route Tester из 3x-ui (`frontend/src/pages/xray/routing/RouteTester.tsx`): destination, port (по умолчанию 443), TCP/UDP, inbound, protocol; при совпадении показываются outbound и balancer chain, при отсутствии совпадения — default first outbound. Наш CLI дополнительно предлагает выбрать Remnawave Node и автоматически связывает её с активным Config Profile, а также позволяет выбрать User. См. upstream [3x-ui Route Tester component](https://github.com/MHSanaei/3x-ui/blob/main/frontend/src/pages/xray/routing/RouteTester.tsx), [RoutingTab](https://github.com/MHSanaei/3x-ui/blob/main/frontend/src/pages/xray/routing/RoutingTab.tsx) и [Xray TestRoute adapter](https://github.com/MHSanaei/3x-ui/blob/main/internal/xray/api.go).

Node selector показывает пару **Node → active Config Profile**. Это намеренно не произвольный выбор любого профиля из каталога: локальный `RoutingService.TestRoute` выполняется на работающем Core текущего сервера и не принимает Config Profile UUID. Можно выбрать только активный на выбранной Node профиль; для другого профиля нужен Node, на котором он активен, либо отдельный snapshot-only preview без утверждения о live-маршруте.

Краткий результат разделяет три состояния:
- **MATCHED** — Core вернул выбранный outbound; при наличии показывается balancer chain;
- **DEFAULT OUTBOUND** — явное правило не совпало; первый outbound из конфигурационного snapshot показывается только как кандидат и помечается `not runtime-confirmed`, поскольку TestRoute не возвращает fallback tag;
- **NOT CONFIRMED** — RPC/Core недоступен или проверка завершилась ошибкой.

После краткого результата оператор может запросить полный диагностический отчёт. JSON output и существующий подробный режим не сокращаются и остаются пригодны для автоматизации/разбора. CLI equivalent: `python3 lib/domain_route_inspector.py --quick`; добавить `--all-inbounds`, чтобы проверить каждый активный inbound отдельно.

### 13.2.2 Выбор контекста из Remnawave Panel

Интерактивный Route Inspector использует числовой выбор из read-only каталога:
1. **Node** — оператор подтверждает, что выбрал Node, установленную на этом сервере.
2. **Config Profile** — автоматически берётся профиль, активный на выбранной Node.
3. **Inbound** — можно выбрать один активный inbound или проверить все активные inbounds отдельными TestRoute-вызовами.
4. **User** — необязательный контекст из каталога пользователей, если доступен `users:list`.

Произвольный/неактивный профиль не предлагается как выбор для локального TestRoute: запрос выполняется внутри локального `remnanode` и отражает состояние его работающего Core, а выбор неактивного профиля создал бы ложное впечатление, что тест выполняется именно на его конфигурации.

Дополнительные детали выбранного профиля загружаются только при наличии точного read-only scope:
- `config-profiles:get-computed` — предпочтительный `GET /api/config-profiles/{uuid}/computed-config`;
- `config-profiles:get` — fallback на `GET /api/config-profiles/{uuid}`.

Оба scope необязательны. Текущий токен только с `nodes:list`, `config-profiles:list` и `users:list` остаётся пригоден для выбора и TestRoute; в таком случае сводка профиля пропускается. При повторной настройке существующего list-only токена Manage предлагает явно подтвердить его замену. При согласии создаётся новый токен с дополнительными scopes только для точных GET endpoints, объявленных каталогом Panel; новый токен проходит проверку и сохраняется до попытки отозвать старый. При отказе текущий токен остаётся без изменений. Write scopes не запрашиваются.

Из профиля в отчёт переносится только безопасная routing-сводка: правила и их условия, outbound tags/protocols, balancers, inbound tags и domain strategy. Сырые outbound settings, Reality private keys, UUID клиентов и credentials не включаются. Любой outbound, полученный из Panel Config Profile, обозначается как **PANEL_PROFILE_SNAPSHOT** с `runtimeVerified=false`. Это кандидат из профиля, а не доказательство, что именно этот outbound первым стоит в активной runtime-конфигурации Core. Приоритет для локального persisted config snapshot сохраняется выше Panel snapshot.

### 13.3 Что означает Core-confirmed

**CORE_CONFIRMED** означает, что запущенный Xray Core выполнил **RoutingService.TestRoute** и вернул выбранный **OutboundTag** и, когда применимо, **OutboundGroupTags** для переданного контекста.

Это **не** означает:
- что был открыт TCP/UDP connection к destination;
- что outbound endpoint доступен или успешно установил туннель;
- что был проверен DNS lookup, TLS handshake или реальная клиентская сессия;
- что проверен следующий узел A→B или конечный маршрут каскада.

**TestRoute** возвращает routing context с выбранным outbound, но не предоставляет идентификатор совпавшего **ruleTag**. Поэтому **matchedRuleTag** намеренно остаётся null; Inspector не пытается угадать правило по одному outbound tag.

**PublishResult=false** исключает публикацию тестового результата в routing statistics stream. Сам запрос read-only и не меняет активный config.

### 13.4 Acceptance границы

CI покрывает:
- построение protobuf RoutingContext и enum TCP/UDP;
- IPv4/IPv6 byte encoding;
- передачу контекста адаптеру и разбор ответа;
- обработку gRPC error / недоступности;
- запуск Route Test при отсутствии persisted JSON config;
- запрет выдавать DIRECT при отсутствии контейнера или ошибки RPC.

Эти тесты используют mock границы Docker/gRPC. Они не доказывают live runtime совместимость с каждым образом Node. Перед production acceptance нужно запустить Inspector на тестовом/целевом VPS с точным Node image и подтвердить, что XRAY_ROUTE_TEST = PASS. Cascade A→B остаётся отдельной двухузловой проверкой.
