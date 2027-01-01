# Routing & Protection — архитектура и аудит исходного VPN-комплекта

**Статус документа:** целевая архитектура и аудит источника; Routing Core v1, пять Client Whitelist renderers, mocked Panel API managers, Server Xray RU Guard и transactional nftables RU Guard реализованы частично в feature/remnawave-api-auth-and-fresh-install. Live Panel/Node/kernel acceptance, verified RU-zone source delivery, Router Export и installer/manage integration остаются незавершёнными.  
**Проверенная ветка:** `test/user-migration-fault-injection`  
**Проверенный HEAD:** `25a87fd44a481a8b0cbbe9d29d8b710f96dab6f5`  
**Назначение:** зафиксировать архитектуру маршрутизации и защиты, сохранить функциональную полноту исходного комплекта и отделить реально реализованный код от требований runbook и будущего поведения.

> Наличие Routing Core означает только проверку модели данных и совместимости Routing Profiles. Оно не означает, что правила уже установлены на VPS или что панель, Xray, nftables и маршрутизаторы уже управляются новым модулем. Все изменения live-конфигурации требуют отдельных renderers, guarded apply/rollback и acceptance tests.

## 1. Основное архитектурное решение

Routing & Protection — отдельная подсистема `server-deployment`, подключаемая к совместимым ролям. Она не вводит новую топологию сервера и не заменяет четыре базовых сценария развёртывания:

1. **Standard** — одиночный сервер, Panel + локальная Node.
2. **Extended** — одиночный сервер с дополнительными сетевыми компонентами.
3. **Cascade A / Entry** — российская точка входа.
4. **Cascade B / Panel + Exit** — зарубежная Panel и локальная Exit Node.

Для одиночного зарубежного сервера вводится вариант установки **Extended+**: это та же топология Extended, но при первоначальной установке дополнительно подключается Routing & Protection с Client Whitelist и серверным RU Guard. Существующий Extended сохраняет прежнее поведение; Extended+ — отдельный вариант комплектации, а не новая топология и не пятый тип сервера.

Routing & Protection должна быть доступна как этап первоначальной установки для Extended+ и совместимых ролей, а также как отдельный раздел последующего управления через существующий `installer/manage.sh`. Check-only и dry-run не должны менять Panel, Node, firewall или файлы активной конфигурации.

Routing & Protection логически состоит из независимых компонентов:

| Компонент | Назначение | Где действует |
|---|---|---|
| **Client Whitelist** | Отправляет выбранные домены и CIDR в прокси, остальное оставляет `direct`; управляет шаблонами подписок | Remnawave Subscription Templates / клиентские конфиги |
| **Server Xray RU Guard** | Блокирует запрещённые RU-домены и RU IP на серверном маршруте; допускает явно проверенные исключения | Remnawave Config Profile / Xray |
| **nftables RU Guard** | Независимо блокирует новые исходящие и транзитные IPv4-соединения к российским подсетям | ОС сервера |
| **Router Export** | Выгружает домены и CIDR для Keenetic, OpenWrt, AdGuard Home и других внешних маршрутизаторов | Файлы экспорта; не меняет Panel |
| **Routing Profiles** | Выбирает совместимую комбинацию перечисленных политик и наборов списков | Локальная конфигурация `server-deployment` |

Client Whitelist, Server Xray RU Guard, nftables RU Guard и Router Export не следует объединять в одну неразделимую операцию. Их включение, проверка и отключение должны быть раздельными, с учётом зависимостей и роли конкретной VPS.

### Что не входит в эту подсистему

- Установка Remnawave Panel/Node, создание пользователей, squad, Host и inbound.
- Автоматическое создание живого A→B Shadowsocks bridge и eGamesAPI Server Routing объектов. Текущие bridge adapters остаются отдельной интеграцией.
- MTProxyL/Telemt: его клиентский вход и собственный исходящий трафик не являются ни Client Whitelist, ни Shadowsocks bridge.
- WARP/MASQUE: остаётся отдельной дополнительной функцией и не поглощается Routing & Protection.
- BBR/FQ, установка сертификатов, Nginx/HAProxy и общесистемная подготовка.

## 2. Политики и совместимость с ролями

Набор политик должен быть ортогонален четырём установочным профилям. Начальный набор шаблонов Routing Profile:

| Routing Profile | Совместимая роль | Client Whitelist | Server Xray RU Guard | nftables RU Guard | Географическая политика |
|---|---|---:|---:|---:|---|
| `foreign-single` | Standard / Extended / Extended+ на зарубежном одиночном сервере | Включён по умолчанию: whitelist → proxy, остальное → direct | Включён | Включён | Не используется |
| `ru-entry` | Cascade A / Entry | Выключен по умолчанию | Выключён | Выключён | RU → DIRECT на A; остальной выбранный трафик → SS bridge к B |
| `foreign-exit` | Cascade B / Exit | Выключен | Включён | Включён | Принимает трафик из bridge; не должен подменять географическую маршрутизацию Entry |
| `custom` | Совместимая роль по явному разрешению | Настраивается | Настраивается | Настраивается | Только явно заданная и проверенная схема |

**Важные ограничения:**

- На **VPS A** нельзя включать RU Guard только потому, что это «российская защита»: A должен иметь возможность выпускать российские назначения напрямую. При выключенном bridge географические правила не применяются, и профиль A не должен оставаться с catch-all, ведущим в отсутствующий SS outbound.
- На **VPS B** RU-защита нужна как страховочный слой: если ошибочный маршрут всё же направит RU-адрес на зарубежный Exit, Xray и/или firewall должны его остановить.
- В каскаде Client Whitelist по умолчанию выключен. Клиентский default-direct whitelist может отправить невыбранный трафик напрямую с устройства и тем самым обойти A→B. Его можно включить только как осознанный дополнительный фильтр сервисов, после проверки результирующей цепочки.
- В одиночном зарубежном сценарии Client Whitelist и серверная RU-защита решают разные задачи и могут работать одновременно.
- MTProto на B — отдельный Telemt path к Telegram DC. Не включать его в SS bridge и не пытаться управлять им через Xray whitelist.

## 3. Предлагаемая структура каталогов

Конфигурационные данные отделяются от исполняемого кода. Это позволяет менять выбранный профиль/наборы списков без правки Python-модулей.

```text
config/
  routing/
    profiles/
      ru-entry.yaml
      foreign-exit.yaml
      foreign-single.yaml
      custom.yaml
    lists/
      geo/
        ru-domain-suffix.txt
        ru-domain-exact.txt
        ru-ipv4.txt
        ru-ipv6.txt
        private-ipv4.txt
        private-ipv6.txt
      services/
        google.txt
        youtube.txt
        telegram.txt
        discord.txt
        openai.txt
        meta.txt
        ...
      custom/
        ru-hosts-outside-ru.txt
        proxy-domain-suffix.txt
        proxy-domain-exact.txt
        proxy-ipv4.txt
        proxy-ipv6.txt
        direct-domain-suffix.txt
        direct-domain-exact.txt
        direct-ipv4.txt
        direct-ipv6.txt
      router/
        curated.txt
    routing.env.example

lib/
  routing/
    common/
    profiles/
    whitelist/
      dlc/
      renderers/
    guard/
      xray/
      nftables/
    router/

modules/
  <routing-protection-stage>.sh
```

Имена каталогов и ответственность:

- `lib/routing/common/` — общая модель домена/CIDR, нормализация, валидация, атомарная запись и общие ошибки.
- `lib/routing/profiles/` — чтение профиля, проверка схемы, совместимости с `Standard` / `Extended` / `Extended+` / `Cascade A` / `Cascade B`, разрешение ссылок на списки.
- `lib/routing/whitelist/` — DLC expansion, подготовка клиентского whitelist и рендереры каждого формата подписки.
- `lib/routing/guard/xray/` — отдельная работа с серверным Config Profile и RU исключениями/блокировками.
- `lib/routing/guard/nftables/` — получение/проверка zone-файлов, построение nft ruleset, применение и восстановление.
- `lib/routing/router/` — экспорт доменов, CIDR и тематических списков.
- `config/routing/profiles/` — декларативные политики, а не код.
- `config/routing/lists/` — редактируемые исходные списки. Geo, service, custom и router-curated списки не следует смешивать.

Текущий выбор профиля и runtime-state не должны записываться поверх отслеживаемых Git шаблонов. Активный профиль, локальные override и результаты генерации должны храниться в root-only каталоге состояния, например `/var/lib/server-deployment/routing/`. Сгенерированные файлы nftables размещаются в системном каталоге, например `/etc/nftables.d/`, только после проверки и резервного копирования. Точные пути закрепляются в конфигурационном контракте при реализации.

`routing.env.example` содержит только безопасные примеры путей и параметров. Токены, UUID шаблонов/профилей, ключи, SS-пароли и live hostnames/IP не попадают в Git. Активная конфигурация создаётся локально из примера.

### Модель списков

Каждая запись должна сохранять тип совпадения. Нельзя сводить все значения к неразличимым строкам:

- `domain:example.com` — доменный суффикс и поддомены.
- `full:login.example.com` — только точное имя.
- CIDR — отдельная IPv4 или IPv6 сеть.

Внутренняя модель должна явно различать суффиксы, exact domains, IPv4 CIDR и IPv6 CIDR. Нельзя автоматически сворачивать домены до «регистрируемого корня»: `youtube.co.ae` нельзя преобразовывать в `co.ae`. Нельзя без проверки смешивать списки для клиентского proxy, серверного block/allow и роутера: у них разные назначение и направление трафика.

## 4. Формат Routing Profile

Профиль — версионируемый декларативный YAML. До появления загрузчика и валидатора приведённый ниже пример является схемой-направлением, а не действующим конфигом:

```yaml
schema_version: 1
id: foreign-single
compatible_install_profiles:
  - remnawave-standard
  - remnawave-extended
  - remnawave-extended-plus

client_whitelist:
  enabled: true
  default_route: direct
  proxy_lists:
    - services/google.txt
    - services/youtube.txt
    - services/telegram.txt
    - services/discord.txt
    - services/openai.txt
    - services/meta.txt

server_ru_guard:
  xray:
    enabled: true
    ru_domain_list: geo/ru-domain-suffix.txt
    ru_ipv4_list: geo/ru-ipv4.txt
    allow_lists:
      - custom/ru-hosts-outside-ru.txt
  nftables:
    enabled: true
    ipv4_list: geo/ru-ipv4.txt
    ipv6_list: geo/ru-ipv6.txt
    hooks:
      - output
      - forward

router_export:
  enabled: true
  include:
    - client_whitelist
    - router/curated.txt
```

Требования к загрузчику:

1. Проверять `schema_version`, обязательные поля, неизвестные ключи и типы значений.
2. Проверять, что все упомянутые list files существуют, читаемы, не пусты там, где это запрещено, имеют правильный тип содержимого и не содержат некорректных доменов/CIDR.
3. Проверять совместимость профиля с ролью сервера и состоянием bridge. Например, `ru-entry` нельзя применять на foreign Exit, а `foreign-exit` нельзя применять на RU Entry.
4. Запрещать опасную комбинацию `default_route: direct` на клиенте как незаметную замену географического маршрута в каскаде без отдельного подтверждения.
5. Не считать отсутствие DLC, zone-файла или обязательного списка допустимым основанием для применения неполного whitelist/guard.
6. Разрешать ссылки на списки только внутри разрешённого каталога; блокировать traversal и symlink escape.
7. Сохранять исходные пользовательские правила и заменять только правила, принадлежащие подсистеме.

## 5. Сохранение функций оригинального комплекта

Целевой перенос должен быть рефакторингом, а не сокращением возможностей. Каждая функция из оригинальных файлов должна получить соответствующий компонент и тест.

### 5.1 `whitelist.py` → Client Whitelist

Исходная функция:

- Получает локальную базу `v2fly/domain-list-community` из `/root/dlc/data`.
- Рекурсивно раскрывает `include:` с защитой от повторного обхода через `visited`.
- Отбрасывает `regexp:` и `keyword:`; обрабатывает `domain:` как суффикс и `full:` как exact.
- Убирает exact-запись, если тот же домен уже покрыт suffix-записью.
- Добавляет ручные `EXTRA_DOMAINS` и `EXTRA_CIDRS`.
- Патчит пять типов Subscription Templates: Xray JSON, sing-box, Mihomo, Stash и Clash.
- Сохраняет модель «по умолчанию direct, выбранное через proxy».
- Для Xray выставляет `domainStrategy: IPOnDemand`, `domainMatcher: hybrid`, добавляет домены и CIDR в proxy route, а в конце — `network: tcp,udp → direct`.
- В Clash-family использует proxy group `→ Remnawave`, а не произвольную группу `proxy`.
- Оставляет `GEOIP` пустым по текущему решению автора, но сохраняет `GEOIP_ALL` для обнаружения и очистки правил прошлых поколений.
- Предоставляет `--dry-run`, затем отдельное применение.
- Использует маркеры для пересборки собственного блока правил.

Все пункты выше — часть функционального контракта и должны быть учтены при реализации. При этом небезопасные детали текущей реализации (широкая очистка чужих правил, недостаточная проверка DLC, устаревший sing-box формат) переносить как есть нельзя; их надо заменить безопасной реализацией с тем же целевым поведением.

#### Пять целевых рендереров

| Исходный builder | Формат | Что нужно сохранить |
|---|---|---|
| `build_xray` | Xray JSON | suffix + exact domains, CIDR, `IPOnDemand`, hybrid matcher, whitelist proxy route, catch-all direct, `direct`/`block` outbounds |
| `build_sing` | sing-box JSON | suffix/exact/CIDR правила, final direct, интерфейсный auto-detect и локальный resolver — после миграции на схему поддерживаемой версии sing-box |
| `build_yaml` | Mihomo | `mode: rule`, корректный `→ Remnawave`, доменные и IP правила, правильный порядок MATCH |
| `build_yaml` | Stash | собственная проверка совместимости формата Stash, не только общее предположение, что он эквивалентен Mihomo |
| `build_yaml` | Clash | `mode: rule`, корректный `→ Remnawave`, доменные и IP правила, правильный порядок MATCH |

Общие Xray/Clash/Sing-box структуры могут быть переиспользованы только там, где форматы действительно совместимы. Для каждого шаблона нужна отдельная fixture и валидатор целевого формата.

### 5.2 `server_bh.py` → Server Xray RU Guard

Исходный скрипт подтверждённо реализует ровно три managed groups: ALLOW,
RU-domain BLOCK и `geoip:ru` BLOCK. `geoip:private` и `bittorrent` в нём не
создаются и должны оставаться существующими пользовательскими/runbook rules.

Исходная функция:

- Получает `Config Profile` из локального Remnawave API.
- Выбирает профиль по UUID и сохраняет существующие неуправляемые routing rules.
- Ставит allow-исключения перед блокирующими правилами, так как Xray использует first-match-wins.
- Добавляет RU domain block с `geosite:category-ru` и TLD/IDN зонами: `.ru`, `.su`, `.рф` (`xn--p1ai`), `.moscow` и указанными IDN зонами.
- Добавляет `geoip:ru` в block.
- Содержит 16 явно перечисленных allow-хостов с русским TLD/именной зоной, но размещённых вне RU IP ranges: Google ccTLD, `lordserial.su` и корпоративные домены Bosch/Dell/Disney/Intel/JetBrains.
- Предоставляет dry-run и отдельный PATCH Config Profile.
- Требует перезапуска Node/Xray после применения, чтобы активный runtime прочитал профиль.

Список 16 исключений в исходнике: `google.ru`, `youtube.ru`, `blogspot.ru`, `googlevideo.ru`, `googleusercontent.ru`, `gstatic.ru`, `ggpht.ru`, `googleapis.ru`, `ytimg.ru`, `lordserial.su`, `bosch-home.ru`, `dell.ru`, `dell.com.ru`, `disney.ru`, `intel.ru`, `jetbrains.ru`.

Исключения должны применяться только после проверки фактических A/AAAA адресов домена против актуальных RU CIDR. Проверка DNS на момент настройки не гарантирует постоянное географическое положение CDN/Anycast адресов; нужны повторная проверка и безопасное поведение при изменении адресов.

### 5.3 `gen_ru_guard.py` → nftables RU Guard

Исходная функция:

- Читает IPdeny `ru.zone`.
- Разбирает адреса как CIDR, прекращает работу при количестве записей меньше 1000.
- Нормализует/схлопывает пересекающиеся сети через `ipaddress.collapse_addresses`.
- Генерирует таблицу `inet rw-guard`, набор `ru4` с `flags interval` и `auto-merge`.
- Создаёт цепи `output` и `forward` с `policy accept`; новые исходящие/транзитные IPv4 соединения к `ru4` получают `counter drop`.
- Не удаляет уже установленные соединения, так как ограничение задано через `ct state new`.
- Записывает результат в `/etc/nftables.d/ru-guard.nft`; само скачивание zone, установка hook и применение nft — отдельные команды runbook.

Новый модуль должен сохранить эти требования, но сделать генерацию и применение безопасными при повторном запуске, атомарными и проверяемыми. IPv6 необходимо поддержать отдельным набором и правилами либо явно запретить включение IPv6-защиты до готовности реализации. Нельзя выдавать `table inet` за доказательство поддержки IPv6: текущий исходник использует `ipv4_addr` и `ip daddr`.

### 5.4 `router_list.py` → Router Export

Исходная функция:

- Переиспользует доменные данные `whitelist.py`.
- Создаёт `/root/router-domains.txt` — плоский список всех suffix и exact записей, вошедших в клиентский whitelist.
- Создаёт `/root/router-sites.txt` — список с группировкой по DLC tags, ручными доменами, фильмами и Telegram CIDR.
- Не сворачивает домены к регистрируемому корню.
- Содержит отдельную MOVIES-группу.

Нужно сохранить минимум два динамических формата экспорта: flat и grouped. Экспорт не должен требовать Panel API token: текущий импорт `whitelist.py` косвенно открывает файл token при импорте модуля, хотя `router_list.py` не вызывает API. Общие данные и DLC expansion должны быть вынесены в независимый чистый модуль.

### 5.5 `router-curated.txt` → curated router list

Это отдельный статический, вручную отобранный файл, а не третий результат запуска `router_list.py`. Он содержит тематические группы:

- кино-сайты;
- Telegram CIDR;
- YouTube/Google CIDR;
- YouTube/Google domains;
- Meta;
- остальные сервисы;
- пользовательские ручные домены.

В приложенном исходнике — 187 строк, из них 169 непустых некомментарных записей. Содержимое должно быть перенесено в отдельный `config/routing/lists/router/curated.txt` без потери строк, а не пересобираться приблизительно из DLC. Перед переносом нужно сравнить полный diff и сохранить исходный порядок/группировку. Его нельзя автоматически считать идентичным Client Whitelist: состав и назначение различаются.

## 6. Аудит: исходный код против runbook

Проверены именно файлы из `vpn-handoff.tar.gz`, а не пересказ или предположение о том, что должен делать комплект. Ниже фиксируется состояние файлов на дату аудита. Это список расхождений, а не автоматический план исправления исходного архива.

### 6.1 Различия количеств и списков

| Элемент | `vpn-rebuild-guide.md` утверждает | Фактический исходник | Расхождение |
|---|---:|---:|---|
| `DLC_TAGS` | 34 | 33 | В коде отсутствует `google`, указанный в runbook |
| `EXTRA_DOMAINS` | 41 | 35 | В коде отсутствуют `google.com`, `accounts.google.com`, `gvt1.com`, `gvt2.com`, `gvt3.com`, `bosch-home.ru` |
| `EXTRA_CIDRS` | 18 | 9 | В коде находятся только 9 Telegram IPv4 сетей; 9 Google/YouTube IPv4 сетей из runbook отсутствуют |

Девять Google/YouTube CIDR, указанных в runbook, но отсутствующих в `whitelist.py`:

```text
74.125.0.0/16
142.250.0.0/15
172.217.0.0/16
173.194.0.0/16
209.85.128.0/17
216.58.192.0/19
216.239.32.0/19
64.233.160.0/19
108.177.0.0/17
```

Поскольку каталог DLC (`/root/dlc/data`) в архив не включён, фактическое раскрытие тегов, итоговые 2921/282/2953/3235 записей из runbook и отсутствие всех `geosite:` в реально отрендеренных шаблонах по архиву проверить нельзя. Эти количества в инструкции являются ожидаемыми контрольными значениями, но не результатом воспроизведённого запуска текущего архива.

### 6.2 `server_bh.py` не полностью совпадает с описанием

- Runbook описывает пять групп правил: ALLOW, RU domain block, `geoip:ru`, `geoip:private`, `bittorrent`.
- Код скрипта формирует только три группы: ALLOW, RU domain block и `geoip:ru` block. Он сохраняет остальные правила профиля, но сам не создаёт `geoip:private` или `bittorrent`.
- Runbook говорит, что allow entries используют `domain:`-суффиксное совпадение. Реальный `ALLOW_DOMAINS` содержит голые имена без `domain:`. Поэтому заявленное покрытие поддоменов кодом не обеспечено в том виде, как описано в инструкции.
- Runbook утверждает, что скрипт узнаёт и удаляет только свои правила. Фактическая очистка использует маркеры `domain:ru`, `geoip:ru` и `google.ru`; при переносе ownership следует сделать явным и узким, а не расширять эвристику.

### 6.3 Ошибки/ограничения рендереров `whitelist.py`

- `expand_dlc()` сообщает отсутствующие теги как `WARN`, но продолжает генерацию. Это может привести к применению неполного whitelist при неполном или отсутствующем DLC. Для обязательной базы новый модуль должен завершаться fail-closed.
- `_is_ours_rule()` удаляет все правила с `geosite:`, все правила с доменным элементом `domain:` и все правила `network: tcp,udp`, независимо от того, созданы ли они этим скриптом. Это может уничтожить сторонние/пользовательские правила.
- `build_yaml()` добавляет `- MATCH,DIRECT` внутрь собственного блока до сохранённых `kept` правил. Правила после catch-all становятся недостижимыми. Порядок правил нужно исправить, сохранив прежнюю семантику default-direct.
- `build_sing()` удаляет из `route.rules` каждое правило с ключом `outbound`, а не только правила с marker этого инструмента. Это также может уничтожить пользовательские правила.
- Sing-box builder использует старое поле `outbound` и нестандартный `rw-whitelist`. При переносе требуется renderer под конкретную поддерживаемую версию sing-box и её актуальную схему, а не копирование JSON как есть.
- YAML renderer объединяет Mihomo, Stash и Clash в одну функцию. Сходство форматов не заменяет независимой проверки каждого типа шаблона.
- Xray renderer назначает proxy rules с `outboundTag: proxy`, но затем заменяет `outbounds` массивом только из `direct` и `block`. Это потенциальное несоответствие ссылки `proxy` существующему outbound и требует отдельной проверки реального Panel-rendered результата. При переносе нельзя терять proxy outbound или другие существующие объекты; нужно сохранить ссылки панели и валидировать получившийся клиентский конфиг.

### 6.4 Ограничения nftables и persistence

- Сгенерированный набор `ru4` и выражения `ip daddr` покрывают только IPv4. IPv6 не блокируется.
- Файл генерирует последовательность `flush table inet rw-guard`, затем повторно объявляет таблицу/набор/цепи. Повторное применение с теми же объектами нужно проверить на целевой версии nftables; runbook называет это идемпотентным, но сама последовательность не является достаточным доказательством безопасного повторного применения.
- `gen_ru_guard.py` только генерирует файл. Он не скачивает IPdeny, не устанавливает hook и не настраивает persistence.
- Runbook использует `/etc/network/if-up.d/ru-guard`. На системах с Netplan/systemd-networkd такой hook не следует автоматически считать гарантированной точкой запуска. Выбор persistence механизма должен быть проверен на поддерживаемой Ubuntu конфигурации (например, systemd unit/networkd-dispatcher) и иметь отдельный reboot test.
- Порог 1000 CIDR защищает от явно пустой/короткой загрузки, но сам по себе не подтверждает актуальность источника, корректную версию набора или наличие обеих IP-семейств.

### 6.5 Несоответствие экспорта роутера и runbook

- `router_list.py` записывает два файла: `router-domains.txt` и `router-sites.txt`.
- `router-curated.txt` уже находится в архиве как отдельный статический файл. Скрипт `router_list.py` его не генерирует.
- В руководстве сказано, что `router_list.py` даёт три файла; это не соответствует фактическому коду.
- `router_list.py` содержит отдельный список `MOVIES`, а `whitelist.py` также содержит кино-домены в `EXTRA_DOMAINS`. Эти данные частично дублируются и могут разойтись.
- `router_list.py` импортирует `whitelist.py`, который на уровне импорта читает `/usr/local/remnawave_reverse/token`. Поэтому даже операция экспорта без API-запроса зависит от наличия токен-файла.
- `router-curated.txt` шире и иначе сгруппирован, чем Client Whitelist; в частности, в нём отдельно имеются Google/YouTube CIDR и категории сервисов. Нельзя заменять его динамическим export без diff.

### 6.6 Конфигурация и внешние зависимости

- `whitelist.py` и `server_bh.py` содержат локальный API base URL, путь к token file, фиктивный Host header и placeholder UUID шаблонов/профиля. Это нужно вынести в локальный конфигурационный контракт; реальные секреты не коммитить.
- DLC отсутствует в исходном архиве. Его источник, версия/commit, дата обновления и локальный путь должны задаваться явно; генератор должен проверять полноту и не применять неполный список.
- IPdeny `ru.zone` загружается отдельно; версия/дата/контрольная сумма и источник данных должны записываться в state/metadata.
- Скрипты не предоставляют полноценной модели управления несколькими профилями (RU/foreign/single/custom), независимого включения компонентов и выбора активного состояния. Это новая ответственность Routing Profiles, а не готовая функция оригинального комплекта.

## 7. Правила безопасного переноса

1. **Не удалять исходное поведение ради упрощения.** Все функции из раздела 5 должны быть отражены в target module и тестах. Ошибки реализации исправлять отдельно от функционального parity.
2. **Менять только принадлежащие проекту элементы.** Использовать управляемые маркеры/идентификаторы, проверку предыдущего состояния и точечные изменения; не удалять все `geosite`, `domain`, `outbound` или произвольные правила.
3. **Поддерживать пять форматов подписки.** Ни один renderer нельзя исключить без отдельного согласованного решения и тестов совместимости.
4. **Сохранять доменную семантику.** `domain:` и `full:` должны иметь разные типы в data model и тестироваться отдельно.
5. **Сохранять ручные исключения.** Включая 16 allow domains и пользовательские curated router entries; исключение допускается только после проверки их текущих адресов против RU CIDR.
6. **Сохранять различие между Templates и Config Profiles.** Client Whitelist меняет Subscription Templates; Server RU Guard меняет серверный Config Profile; firewall rules меняют ОС. Эти операции имеют отдельные backup/validate/apply/readback шаги.
7. **Сохранять независимость двух серверных слоёв.** Xray domain/IP guard и nftables IP guard выполняют разные функции. Отключение одного не означает автоматического отключения другого.
8. **Сохранять Router Export отдельно от Panel API.** Export должен работать офлайн из локальных списков и DLC checkout, не требуя токена или доступности панели.
9. **Не терять IPv6.** Если конкретная версия реализации первоначально поддержит только IPv4, это должно быть явно отражено в профиле и предупреждении, а не скрыто за `table inet`.
10. **Не делать silent fallback.** Отсутствующий DLC, список, шаблон, Node, профиль или zone должны останавливать соответствующую операцию; частичная политика не применяется как успешная.
11. **Применять правила поэтапно.** Проверка данных → preview/diff → backup → валидация конфигурации → apply → read-back → runtime check. Никакой firewall/Panel mutation при check-only/dry-run.
12. **Не предполагать, что dry-run доказывает реальный egress.** Нужны отдельные runtime и E2E тесты на disposable или контролируемом сервере.

## 8. Интеграция в установщик и меню управления

Routing & Protection интегрируется отдельной стадией `routing-protection`, но режим её обязательности зависит от выбранного варианта установки:

- Для **Extended+** стадия `routing-protection` обязательна: профиль `foreign-single` включает Client Whitelist, Server Xray RU Guard и nftables RU Guard. Отсутствие валидных списков, API-доступа или возможности безопасно применить Guard должно завершать Extended+ с ошибкой, а не объявлять установку успешно завершённой с неполной защитой.
- Для базового **Extended** подсистема не включается автоматически; её можно подключить позднее через `installer/manage.sh`. Сам Extended сохраняет прежнее поведение.
- Для **Cascade B** подсистема может подключаться отдельно с профилем `foreign-exit`; Client Whitelist выключен по умолчанию. **Cascade A** не получает RU Guard.
- Не закреплять номер файла стадии заранее: сначала сверить общий stage registry и существующие модули, затем выбрать свободное имя файла. Логический stage ID остаётся `routing-protection`.
- Вариант Extended+ должен использовать общий Remnawave API helper целевой ветки (`lib/remnawave_api.py`). Не создавать второй механизм авторизации, отдельный token store или повторный запрос учётных данных, если уже есть действительный управляемый токен.
- В `installer/manage.sh` предусмотреть отдельный пункт для просмотра активного routing profile, dry-run/switch, проверки и отключения отдельных компонентов.
- Не заменять существующий bilingual menu, выбор языка, подтверждение действий и stage orchestration.
- Не запускать live eGamesAPI Server Routing flow из этого модуля. Он остаётся отдельной интеграцией и требует своей процедуры подтверждения.
- Не менять поведение Standard, Extended и Cascade A/B ради появления подсистемы. Extended+ добавляется как отдельный вариант комплектации Extended; базовый Extended остаётся совместимым со старым контрактом.

Пример разделения обязанностей будущего интерфейса управления:

| Действие | Ожидаемое поведение |
|---|---|
| Status | Показывает роль сервера, выбранный profile, состояние компонентов и источник списков; ничего не меняет |
| Preview / Dry-run | Показывает diff отдельно для Subscription Templates, Config Profile, nftables и exports |
| Apply Client Whitelist | Резервирует и изменяет только нужные Subscription Templates, затем читает их обратно |
| Apply Server RU Guard | Резервирует и патчит выбранный Config Profile, проверяет порядок правил, затем предлагает/выполняет предусмотренный restart |
| Apply nftables Guard | Валидирует zone и сгенерированный ruleset, резервирует активный state, применяет контролируемо и проверяет counters |
| Router Export | Генерирует плоские, сгруппированные и curated файлы; не обращается к Panel API |
| Disable component | Удаляет только управляемые правила/объекты после preview и подтверждения, не трогая пользовательские настройки |

## 9. Минимальная программа тестирования

До включения стадии в профили установки должны появиться отдельные локальные и integration tests.

### Profile/list tests

- Валидные/невалидные schema versions, обязательные параметры и несовместимые роли.
- Отсутствующие файлы, пустые обязательные файлы, повреждённые строки, path traversal и symlink escape.
- Повторные DLC includes и циклические `include:`; корректное завершение на отсутствующем tag.
- Сохранение `domain:` suffix и `full:` exact без потери семантики.
- Проверка IPv4/IPv6 отдельно; запрет смешивания семей в одном collapse operation.
- Проверка того, что custom/curated list не перезаписывается динамической генерацией.

### Subscription-template tests

- Отдельные fixture для Xray JSON, sing-box, Mihomo, Stash и Clash.
- Проверка default-direct и proxy только для заданных service domains/CIDR.
- Проверка порядка: whitelist rules раньше catch-all direct; никаких правил после catch-all, которые должны срабатывать.
- Повторное применение даёт тот же результат (идемпотентность).
- Пользовательские/панельные правила, outbounds и rule-sets остаются нетронутыми.
- Xray config validation через поддерживаемый `rw-core`/Xray version; для sing-box и YAML-family — валидаторы тех версий, которые поддерживает проект.
- Пропущенный DLC tag не приводит к применению неполного шаблона.

### Server Xray Guard tests

- Исключения расположены до блоков.
- `domain:` suffix semantics работают для apex и subdomains; `full:` exact не расширяет совпадение.
- Все RU zones/IDN варианты и `geosite:category-ru` проверяются.
- `geoip:ru` и private/bittorrent политики проверяются раздельно с учётом того, какие именно из них реализованы модулем и какие остаются штатными в существующем профиле.
- 16 исходных allow exceptions сохранены и проверяются против тестового RU CIDR набора.
- Повторное применение и отключение не удаляют сторонние правила.

### nftables tests

- Валидный ru.zone, пустой файл, короткий файл, некорректный CIDR, mixed family, пересечения, duplicate ranges.
- `nft -c -f` проходит до применения.
- Повторное применение проверено на поддерживаемой версии nftables и не приводит к конфликту таблиц/цепей/sets.
- Отдельная проверка IPv4 и IPv6 поведения.
- Счётчики растут при ожидаемом блоке; established sessions ведут себя согласно утверждённой политике.
- Reboot/persistence test подтверждает, что ruleset действительно восстанавливается после перезапуска.

### Router export and E2E tests

- Сверка export со всеми источниками, включая `router-curated.txt`, без потери и случайной редукции доменов.
- Экспорт работает без Panel token и сетевого API.
- Реальный тест подписки с различными User-Agent/типами клиентов.
- Runtime test через временный SOCKS, как в исходном runbook; тестовый процесс корректно завершается и освобождает порт.
- Проверка ожидаемого egress для whitelist-сервисов, direct fallback и RU blocks.
- Проверка nft counters и состояния Remnawave Node после применения.

## 10. Текущая реализация server-deployment и недостающая работа

На момент исходного аудита в ветке отсутствовала подсистема Routing & Protection. В целевой ветке feature/remnawave-api-auth-and-fresh-install теперь реализован первый ограниченный инкремент — Routing Core v1:

- создана типизированная модель suffix/exact domains и IPv4/IPv6 CIDR в lib/routing/common/models.py;
- добавлена нормализация IDNA hostname, дедупликация и удаление exact-записей, уже покрытых suffix;
- добавлен безопасный YAML loader и validator Routing Profiles в lib/routing/profiles/__init__.py;
- добавлены шаблоны foreign-single, ru-entry, foreign-exit и custom в config/routing/profiles/;
- добавлены unit/fixture tests tests/routing-core.py, подключённые к fast CI;
- строгая проверка ссылок на list files отклоняет отсутствующие/пустые обязательные файлы, traversal и symlink.

При этом следующие части ещё не реализованы:

- импорт полного исходного набора router-curated.txt, service lists, RU domain/IP datasets и проверка их контрольных сумм;
- автоматический bootstrap/download DLC checkout и service-list refresh orchestration; сам verifier/recursive expander для точного pinned commit уже реализован;
- Panel GET/PATCH, preview/apply/read-back для Subscription Templates; pure renderers для пяти форматов уже реализованы отдельно от API;
- Server Xray RU Guard для Remnawave Config Profile;
- nftables RU Guard: загрузка IP базы, IPv4/IPv6 ruleset, атомарное применение, persistence и rollback;
- Router Export flat/grouped/curated outputs;
- управление Routing & Protection через installer/manage.sh;
- stage routing-protection и профиль установки remnawave-extended-plus.

Отсутствующие list files намеренно не заменены фиктивными или приблизительными данными. Поэтому шаблоны routing policy пока нельзя применить с validate_files=True; это fail-closed состояние, пока не выполнен source-data migration. Никакого изменения Panel, Xray или firewall Routing Core v1 не выполняет.

Существующий A→B Geo Bridge — отдельная географическая маршрутизация на стороне Entry. Он не заменяет Client Whitelist и не является реализацией Server RU Guard. Текущий bridge adapter только ограничивает/адаптирует eGamesAPI workflow; фактическое создание inbounds/outbounds/rules и firewall остаётся отдельным live workflow. Поэтому при реализации необходимо сохранить границу между:

1. client-side subscription routing;
2. server-side RU filtering on Xray;
3. OS-level IP guard;
4. A→B Geo Bridge routing;
5. MTProto/Telemt path.

## 11. Происхождение и контрольные суммы источника

Аудит выполнен по пользовательскому архиву `vpn-handoff.tar.gz` и содержащемуся в нём `vpn-rebuild-guide.md`. Отдельно предоставленный `vpn-rebuild-guide.md` побайтно совпадает с копией из архива.

| Источник | SHA-256 |
|---|---|
| `vpn-handoff.tar.gz` | `428a2282e735a18c920ea9aee482b2e373c2e2053c8f486bbdb27c79fece5797` |
| `whitelist.py` | `4960e5e7bbb2b68282d545232a4850001f0848786ad8800eb5a970a7f2d05217` |
| `server_bh.py` | `5ec811db7fd41203969c970672f21267a947dba7fcbe266a930c48c24ada0ecb` |
| `gen_ru_guard.py` | `6e52f473c4851edf4a6324af618c37a69bb7711e514c9bd9f53e65deb673f6f5` |
| `router_list.py` | `4d30c866ab68d7317638af38bbbd47b074dfdbab105e8a96cb24126fcc252122` |
| `router-curated.txt` | `6e4a059f8d39a40d94e20088c41a4b726f5b071ae29876714e061fdba745dc96` |
| `vpn-rebuild-guide.md` | `fc6e5ebdae63da714a738163c58f1c1658763512833a8c6f52badddca668622a` |

Archive does not include the DLC checkout `/root/dlc/data`, `ru.zone`, server backups, active Panel Config Profiles, Subscription Templates, UUIDs or live credentials. Therefore this audit verifies source contents and documentation claims, not a live VPS state or the actual expanded DLC output.

## 12. Итоговый принцип

Переносить нужно **весь функциональный охват** исходного комплекта — пять subscription formats, DLC includes и suffix/exact semantics, ручные domains/CIDRs, server allow exceptions, RU domain/IP protection, независимый nftables слой, все router export формы и ручной curated list. При этом текущие ошибки и чрезмерно широкие изменения чужих правил не должны становиться частью нового проекта.

Новый модуль должен обеспечить прежние полезные сценарии, но управлять ими через валидируемые Routing Profiles, изолированные списки, точечные операции, backups, dry-run/read-back и полноценные тесты. До реализации и подтверждения тестами этот документ фиксирует план, а не статус готовой функции.

## 13. Точный инвентарь исходных данных

Этот раздел фиксирует литералы из исходного кода. При переносе их следует сверять с архивными SHA из раздела 11. Это **исходный инвентарь**, а не подтверждение того, что все записи корректны или актуальны на текущую дату.

### 13.1 `whitelist.py` — списки и параметры

`DLC_TAGS` — все 33 тега, в исходном порядке:

```python
DLC_TAGS = [
    "youtube", "meta", "whatsapp", "telegram", "discord", "twitter",
    "linkedin", "signal", "soundcloud", "patreon", "medium",
    "rutracker", "bbc", "speedtest", "category-ai-!cn", "openai",
    "anthropic", "notion", "jetbrains", "docker", "canva", "slack",
    "atlassian", "intel", "dell", "hp", "cisco", "oracle", "netflix",
    "spotify", "disney", "hbo", "supercell",
]
```

Комментарии в исходнике также являются частью контекста: Viber намеренно исключён, потому что он не работал в конкретном сценарии автора; Miro отсутствует в DLC и покрывается ручными доменами.

`EXTRA_DOMAINS` — все 35 доменов:

```python
EXTRA_DOMAINS = [
    "gemini.google.com", "aistudio.google.com", "googleapis.com",
    "gstatic.com", "googleusercontent.com", "clients6.google.com",
    "home-connect.com", "singlekey-id.com", "bosch-home.com",
    "bsh-group.com", "spaceship.com", "spaceship.dev", "spacemail.com",
    "spaceship-cdn.com", "api.revved.com",
    "miro.com", "miroapp.com",
    "kinogo.ec", "kinogo.biz", "kinogo.la", "kinogo.zone",
    "kinogo.no", "kinogo.is", "kinogo.ai", "kinogo.moi",
    "lordfilm.bar", "lordfilm.pics", "lordfilm.free", "lordfilmx13.ink",
    "lfx.rest", "image.tmdb.org", "lordserial.fun", "lordserial.mobi",
    "lordserial-2026.click", "lordserial.su",
]
```

`EXTRA_CIDRS` — все 9 Telegram IPv4 сетей из кода:

```text
91.108.4.0/22
91.108.8.0/22
91.108.12.0/22
91.108.16.0/22
91.108.20.0/22
91.108.56.0/22
91.105.192.0/23
149.154.160.0/20
185.76.151.0/24
```

Другие literal-параметры клиентского whitelist:

- `GEOIP = []` — в текущем коде новые GEOIP proxy rules выключены по решению автора.
- `GEOIP_ALL = [telegram, google, facebook, twitter, netflix]` — сохраняется для поиска/удаления правил прошлых поколений.
- `PROXY_TAG = proxy` и `DIRECT_TAG = direct`.
- DLC root: `/root/dlc/data`.
- Управляемые YAML markers: `# rw-whitelist-start/end`; legacy markers: `# rw-ru-direct-start/end`.
- Пять placeholder Subscription Template UUID: `TPL_XRAY`, `TPL_SING`, `TPL_MIHOMO`, `TPL_STASH`, `TPL_CLASH`. Реальные UUID не включены в архив.

### 13.2 `server_bh.py` — RU зоны и исключения

Точный массив `RU_DOMAINS` из исходника:

```python
RU_DOMAINS = [
    "geosite:category-ru",
    "domain:ru", "domain:su", "domain:xn--p1ai",
    "domain:moscow", "domain:xn--80adxhks", "domain:tatar",
    "domain:xn--p1acf", "domain:xn--d1acj3b",
]
```

Точный массив `ALLOW_DOMAINS` — 16 исключений в исходном порядке:

```python
ALLOW_DOMAINS = [
    "google.ru", "youtube.ru", "blogspot.ru", "googlevideo.ru",
    "googleusercontent.ru", "gstatic.ru", "ggpht.ru", "googleapis.ru",
    "ytimg.ru", "lordserial.su", "bosch-home.ru", "dell.ru",
    "dell.com.ru", "disney.ru", "intel.ru", "jetbrains.ru",
]
```

Исходник использует `MARK_DOMAIN = domain:ru`, `MARK_ALLOW = google.ru`, `BLOCK` и `DIRECT` tags. Важно: фактические элементы `ALLOW_DOMAINS` не имеют префикса `domain:`, хотя комментарий в коде описывает suffix matching. Это расхождение зафиксировано выше и не должно исправляться потерей самих 16 исключений.

### 13.3 Функциональный инвентарь Python-файлов

| Файл | Функции/entry point в исходнике | Обязательная область parity |
|---|---|---|
| `whitelist.py` | `expand_dlc`, `call`, `patch_tpl`, `_is_ours_rule`, `build_xray`, `build_sing`, `build_yaml`, `main` | DLC recursion, API GET/PATCH, ownership/filtering, 5 render targets, dry-run/apply and reporting |
| `server_bh.py` | `call`, `main` | Config Profile GET, rule cleanup/merge, ordered allow + domain/IP block, dry-run/PATCH |
| `gen_ru_guard.py` | top-level generator (no named function) | ru.zone parse/validation, CIDR collapse, nftables file generation |
| `router_list.py` | top-level export (no named function) | flat export, grouped tag export, MOVIES group, manual domains and Telegram CIDR |
| `router-curated.txt` | static data file | exact preservation of all category headings, domains and CIDR; not regenerable from DLC alone |

### 13.4 `router-curated.txt` — отдельный источник

- В исходном файле 187 строк всего: 169 непустых строк данных и строки заголовков/комментариев.
- Он содержит отдельные группы Кино, Telegram CIDR, YouTube/Google CIDR, YouTube/Google domains, Meta, остальные сервисы и ручные домены.
- В нём присутствуют девять Google/YouTube CIDR из runbook, которых нет в `whitelist.py:EXTRA_CIDRS`.
- Файл нельзя пересоздавать только из `DLC_TAGS` и `EXTRA_DOMAINS`: это приведёт к потере ручных групп и отдельных CIDR.
- Контрольная сумма оригинала: `6e4a059f8d39a40d94e20088c41a4b726f5b071ae29876714e061fdba745dc96`. При миграции в `config/routing/lists/router/curated.txt` требуется побайтовая сверка или осознанный diff с сохранением истории.

### 13.5 Правило parity для будущих изменений

Перед закрытием миграции каждый literal-набор и renderer должен иметь test fixture, а результаты — manifest/diff against this inventory. Ни один элемент не удаляется из списков только потому, что он отсутствует в другом источнике (например, в DLC или runbook). Различия между кодом, runbook и curated-файлом остаются явными до отдельного решения о нормализации.


## 14. Вариант установки Extended+

**Extended+ — это расширенная комплектация одиночного зарубежного сервера на базе Extended.** Она не меняет топологию Panel + локальная Node, не заменяет Extended и не затрагивает Cascade A/B.

Идентификатор профиля установки: `remnawave-extended-plus`; целевой файл: `profiles/remnawave-extended-plus/profile.sh`. Это новый профиль комплектации, который повторяет базовые стадии Extended и добавляет обязательную `routing-protection`.

### Состав

| Компонент | Extended | Extended+ |
|---|---|---|
| Remnawave Panel + local Node | Да | Да |
| Общий Remnawave API token | Опционально | Обязателен действительный API-доступ для Routing & Protection |
| Network adapter | Да | Да |
| MTProxyL | Опционально | Опционально |
| HAProxy adapter | Опционально | Опционально |
| Client Whitelist | Не устанавливается автоматически | Включён |
| Server Xray RU Guard | Не устанавливается автоматически | Включён |
| nftables RU Guard | Не устанавливается автоматически | Включён |
| Router Export | Отдельная функция | Предлагается как отдельный выбор внутри Routing & Protection |
| WARP / MASQUE | Опционально | Опционально, независимо от Routing & Protection |

### Порядок установки

Целевой порядок для Extended+:

`preflight → backup → system → remnawave → api → adapter → mtproxyl? → haproxy? → routing-protection → validate → warp-masque?`

Знак `?` означает optional stage. В Extended+ API-доступ и `routing-protection` являются обязательными; MTProxyL, HAProxy и WARP/MASQUE сохраняют независимый optional status. Routing & Protection следует запускать после готовности Panel/Node и общего API token, но до итоговой валидации профиля.

### Правила поведения

1. При выборе Extended+ явно показывать, что Client Whitelist и оба слоя Server RU Guard будут включены.
2. Использовать Routing Profile `foreign-single`; не предлагать `ru-entry` или `foreign-exit` для одиночной установки.
3. Проверить роль/географию сервера и совместимость до применения политики. Не определять критичную роль только по локальному hostname или пользовательской подписи сервера.
4. Перед изменениями Subscription Templates, Config Profile и nftables выполнить preview, backup и отдельную валидацию каждого слоя.
5. Если любой обязательный компонент не прошёл проверку или не применился, Extended+ не должен отображаться как завершённый. Предложить rollback либо явный возврат к базовому Extended без тихого пропуска Guard.
6. Router Export не блокирует установку и остаётся независимым выбором.
7. WARP/MASQUE остаётся отдельной возможностью; его включение не должно менять выбранную политику Client Whitelist или Guard без отдельного согласованного правила.

**Статус:** проектное решение для реализации. Пока stage, renderers и проверки Routing & Protection не добавлены в код целевой ветки, Extended+ не должен появляться в пользовательском меню как рабочий вариант.


## 15. Routing Core v1 — реализация в целевой ветке

Первый инкремент ограничен общим data model и безопасным чтением Routing Profiles.

### Реализованные контракты

- Domain suffix (domain:) и exact hostname (full:) представлены разными типами.
- Домены приводятся к lower-case ASCII IDNA; одна завершающая DNS root dot нормализуется, некорректные labels отклоняются.
- IPv4 и IPv6 представлены отдельными CIDR network objects; одиночный IP без prefix не принимается.
- Дубликаты удаляются с сохранением исходного порядка; exact hostname удаляется только если его уже покрывает suffix rule.
- YAML загружается через SafeLoader с отказом при duplicate keys, unknown schema fields, неизвестной версии schema и несовпадении filename/id.
- Routing Profile проверяется на совместимость с install profile/server role. ru-entry не может включить Client Whitelist или RU Guard; foreign-exit требует оба серверных Guard слоя и выключенный Client Whitelist; foreign-single требует все три функции.
- Путь каждого list file должен быть относительным, находиться внутри config/routing/lists/, быть regular file и не содержать symlink/traversal.
- При отсутствии обязательного списка или при пустом/невалидном содержимом строгая проверка прерывается.

### Зависимости и границы

Для YAML требуется PyYAML: в Ubuntu он устанавливается пакетом python3-yaml; CI устанавливает PyYAML для выбранной версии Python. Стадия modules/01-system.sh устанавливает только библиотеку парсинга; никакой live routing компонент от этого не активируется.

Тест tests/routing-core.py покрывает parser, IDNA, CIDR families, suffix/exact, role compatibility, missing/empty lists, traversal, symlink, duplicate YAML keys и filename/id mismatch. Этот уровень проверки не доказывает правильность источников данных, API схем Remnawave, совместимость клиентских шаблонов или реальную блокировку трафика.


## 16. Source data import and DLC expansion

Исходный `vpn-handoff.tar.gz` проверен по SHA-256
`428a2282e735a18c920ea9aee482b2e373c2e2053c8f486bbdb27c79fece5797`.
Все пять переносимых исходных файлов совпали с хешами раздела 13. Данные разложены
в `config/routing/sources/` и `config/routing/lists/`; legacy Python-скрипты
не запускаются и не копируются в `modules/`.

Сверка источников показала, что исходный архивный `whitelist.py` содержит 33 DLC tags, 35 extra domains и 9 Telegram CIDR, тогда как более поздний `vpn-rebuild-guide.md` задаёт 34 / 41 / 18. Различия подтверждены поимённо: добавлен DLC tag `google`, 6 manual domains и 9 YouTube/Google CIDR. Hash обоих источников и оба count-set сохранены в source manifest; текущая целевая генерация следует runbook. Это снимает неопределённость между версиями, а не утверждает, что массивы в архивном скрипте совпадают с runbook.

DLC source manifest закрепляет release `20261205032744` и полный commit
`3b638b55da25c985a89e9e00fe124030dea87eab` репозитория
`v2fly/domain-list-community`. Release tag опубликован 2026-12-05 и immutable.
`lib/routing/whitelist/dlc.py`:
- проверяет origin, exact HEAD и чистое состояние локального Git checkout;
- рекурсивно раскрывает `include:`, отказывает при missing tag/cycle/path escape;
- различает `domain:` suffix и `full:` exact, игнорирует `regexp:`/`keyword:`;
- объединяет DLC с 41 ручным доменом и 18 IPv4 CIDR из более позднего runbook;
- требует RU-zone preflight: минимум 1,000 unique IPv4 records и нулевое пересечение с любым из 18 client proxy CIDR;
- делает dry-run summary либо atomically writes mode-0600 generated output вместе с SHA-256/provenance sidecar.

Pure renderers и отдельные API managers для пяти Subscription Templates и
Server Xray RU Guard реализованы с mock/fixture tests, но пока не доказали
live-совместимость на disposable Panel/Node. Полный RU IPv4/IPv6 database и
nftables application ещё не реализованы; для Xray Guard требуется текущий
`ru.zone` snapshot и DNS preflight allowlist перед любым apply.


## 17. Client Whitelist renderer v1 — offline implementation

Добавлены чистые renderers в `lib/routing/whitelist/renderers.py`. Они работают только с переданными fixture/template-объектами и не обращаются к Panel API, не читают токены и не меняют live Subscription Templates.

- **Xray:** создаёт proxy-правила с suffix/exact domains и CIDR, использует уникальные `ruleTag` ownership identifiers, сохраняет остальные routing rules и outbounds, выставляет `IPOnDemand`/hybrid matcher и обеспечивает direct fallback. Не-direct либо неоднозначный catch-all приводит к ошибке.
- **sing-box 1.11+:** использует актуальный route action с полями `action: route` и `outbound`. Домены и IP создаются отдельными правилами, чтобы не смешать их в одно логическое AND-условие. Так как формат не предоставляет Xray-подобный informational ruleTag, функция возвращает точный managed-rule sidecar; следующий вызов удаляет только сохранённое число совпадений, не стирая дополнительные пользовательские дубликаты.
- **Mihomo / Stash / Clash:** отдельные public entry points и отдельная проверка каждого формата. Сохраняются исходные строки и комментарии вне управляемых marker-блоков. Старый `rw-ru-direct` block распознаётся и удаляется только как явно помеченный block. Whitelist-правила добавляются перед существующим final MATCH/DIRECT, либо получают собственный MATCH/DIRECT в конце.
- Для всех форматов повторная генерация с теми же данными идемпотентна. Неизвестные правила, outbounds и proxy groups не переписываются или удаляются.

Локальные fixture tests покрывают порядок правил, default direct, suffix/exact, IPv4/IPv6 CIDR, сохранение чужих элементов, sidecar ownership для sing-box, конфликты catch-all и повторное применение. Это source-level renderer acceptance; реальные Subscription Templates из Panel и реальные sing-box/Mihomo/Stash/Clash parsers ещё необходимо проверить отдельно для поддерживаемых версий.


## 18. Runbook/archive count reconciliation and RU-zone preflight

The supplied source files are two revisions, not a single identical input set:

| Input | Archive `whitelist.py` baseline | Runbook target | Difference |
|---|---:|---:|---:|
| DLC tags | 33 | 34 | add `google` |
| Extra domains | 35 | 41 | add 6 guide entries |
| Extra CIDRs | 9 | 18 | add 9 YouTube/Google front-end networks |

The exact target lists are the 34 tags, 41 domains and 18 IPv4 CIDRs in
`config/routing/sources/client-whitelist.yaml`. The two original source files
remain traceable by SHA-256:
- archive: `428a2282e735a18c920ea9aee482b2e373c2e2053c8f486bbdb27c79fece5797`;
- guide: `fc6e5ebdae63da714a738163c58f1c1658763512833a8c6f52badddca668622a`.

Runbook section 5 explicitly requires checking the proxy CIDRs against the RU
blocklist before adding them. Because the handoff does not include `ru.zone`,
the expander now requires a separately supplied IPv4 snapshot, at least 1,000
unique parsed CIDRs, and proves no overlap with any of the 18 client proxy
ranges. Missing, truncated, malformed, IPv6-containing or overlapping zone
data is a hard preflight failure. No trusted generated artifact is written
without that evidence. The generated artifact is accompanied by a private
mode-0600 sidecar recording the list SHA-256, archive/guide source hashes,
pinned DLC commit and RU-zone SHA/count/overlap result.

This is an input validation gate only. It does not fetch or update IPdeny data,
modify nftables, change Xray Config Profiles or apply Subscription Templates.
Source refresh and every live apply operation remain separate, explicit stages.


## 19. Subscription Template API manager v1

Реализован отдельный API manager `lib/routing/whitelist/api.py`. Он использует
только общий токен Server Deployment из `lib/remnawave_api.py`; token из
eGamesAPI Subscription Page не читается и не переиспользуется.

### Discovery и выбор шаблонов

Manager получает `GET /api/subscription-templates` и выбирает ровно по одному
шаблону для типов `XRAY_JSON`, `SINGBOX`, `MIHOMO`, `STASH`, `CLASH`.
UUID не зашиты в конфиг и не угадываются по порядку:
- если у типа ровно один template — он выбирается автоматически;
- если у типа несколько templates — operation прекращается до PATCH, пока
  `/var/lib/server-deployment/routing/template-selectors.json` не задаст
  точное имя;
- после discovery каждый full GET сверяется по UUID, templateType и name.

Конфигурационный пример находится в
`config/routing/template-selectors.json.example`. Он содержит только имена
или `null`, не UUID и не credentials. Runtime selector-файл должен иметь
mode `0600` в каталоге `0700`.

### Preview и Apply

`preview`:
1. проверяет generated list и его provenance sidecar через
   `load_generated_expansion()`;
2. валидирует общий Panel token;
3. обнаруживает пять templates и получает полный каждый объект;
4. рендерит все пять до любого изменения;
5. возвращает имена/типы/UUID, before/after SHA-256 и количество изменений.

Preview не вызывает PATCH, не создаёт backup и не меняет sidecar.

`apply` требует интерактивного подтверждения точной строкой `APPLY`.
После повторной discovery и полной генерации плана он:
1. сохраняет все пять исходных managed fields в private backup (0700/0600);
2. непосредственно перед каждым PATCH делает повторный GET и сверяет исходное
   поле, чтобы не перезаписывать конкурентное изменение;
3. выполняет PATCH `/api/subscription-templates` с UUID и только обновляемым
   `templateJson` или `encodedTemplateYaml`;
4. читает каждый template обратно и сравнивает поле с подготовленным результатом;
5. сохраняет sing-box ownership sidecar только после успешной проверки всех пяти.

При ошибке каждый attempted template, включая запрос с неоднозначным timeout,
восстанавливается в обратном порядке и читается обратно. Если rollback не
удался, инструмент явно сообщает об этом и указывает recovery backup. Это
compensating rollback поверх нескольких PATCH, а не атомарная транзакция Panel.

### Команды

После генерации verified runtime list и adjacent `.manifest.json`:

```bash
python3 lib/routing/whitelist/api.py preview \
  --expanded-list /var/lib/server-deployment/routing/lists/services/client-whitelist.txt

python3 lib/routing/whitelist/api.py apply \
  --expanded-list /var/lib/server-deployment/routing/lists/services/client-whitelist.txt
```

Backup по умолчанию сохраняется в
`/var/lib/server-deployment/routing/backups/`; sing-box ownership state —
в `/var/lib/server-deployment/routing/client-whitelist-sidecar.json`.
Реальные API credentials берутся из общего `remnawave/api.json`.

Это самостоятельный CLI-инкремент, не installer/manage-menu stage. Mock API
tests проверяют discovery, selectors, read-only preview, backup permissions,
успешный read-back, idempotence, concurrent edit protection, timeout после
Panel commit, reverse rollback и сообщение о неполном rollback. Live
совместимость с конкретной Panel build, реальные пять templates и клиенты
остаётся обязательным acceptance на disposable окружении.


## 20. Server Xray RU Guard v1 — source-backed implementation

Добавлен `lib/routing/server_guard.py`. Он использует общий
`remnawave_api.get_managed_config()`, не создаёт отдельный token store и
не читает токен из старого файла eGamesAPI/Subscription Page.

### Правила и ownership

Из исходного `server_bh.py` мигрированы без расширения поведения:

1. ALLOW: 16 исходных доменов с русским TLD/именной зоной.
2. RU-domain BLOCK: `geosite:category-ru` плюс 8 source domain suffix rules.
3. RU-IP BLOCK: `geoip:ru`.

Исходник содержал bare ALLOW domains, хотя описание runbook заявляло suffix
matching. Новая реализация явно нормализует их в `domain:<suffix>`, чтобы
получить задуманное покрытие поддоменов. ALLOW находится перед обоими BLOCK
правилами, поскольку Xray применяет first-match-wins. Используется
`domain:<name>`: по документации Xray это совпадение apex и всех поддоменов.
DNS preflight проверяет только 16 перечисленных apex names — полный перебор
произвольных поддоменов невозможен. Следовательно, успешная проверка не
доказывает географию каждого потенциального поддомена; это ограничение явно
показывается перед apply и остаётся предметом операторского review.

Удаляются только точные signatures трёх известных source-generated rules из
старого/нового поколения. Правила с дополнительными полями, частичными
маркерами и все остальные правила сохраняются. Проверяется наличие
`DIRECT/freedom` и `BLOCK/blackhole` outbounds; они не пересоздаются и
не заменяются. `geoip:private`, `bittorrent`, пользовательские маршруты,
inbounds и все outbounds остаются без изменений.

Важно: runbook упоминает `geoip:private` и `bittorrent` как группы, однако
фактический `server_bh.py` их не создаёт. Они не добавляются автоматически.

### DNS и RU-zone safety gate

До preview/apply модуль требует:
- IPv4 `ru.zone` — регулярный файл, не symlink, не более 32 MiB;
- минимум 1,000 записей и 1,000 уникальных валидных IPv4 CIDR;
- каждый настроенный DNS resolver должен вернуть согласованный результат
  отдельно для A и AAAA;
- все положительные адреса из всех resolver RRsets объединяются и проверяются
  против соответствующей IPv4 `ru.zone` или IPv6 `ru6.zone`;
- при наличии хотя бы одного AAAA-адреса IPv6 RU-zone обязательна.

Разные положительные RRsets от разных resolver endpoints допустимы: CDN,
Anycast и GeoDNS могут выдавать разные адреса в зависимости от региона и
резолвера. Это не majority vote и не доказательство независимости провайдеров:
все выбранные endpoints должны вернуть `RESOLVED` для данного record type,
а полный union адресов включается в диагностику и plan fingerprint.

DNS-состояния A и AAAA оцениваются независимо:
- `RESOLVED + NODATA` или `NODATA + RESOLVED` — успешное dual-family
  preflight; отсутствие одного семейства нормально;
- `NODATA + NODATA` — отдельное предупреждение: у apex нет адресов;
- `NXDOMAIN + NXDOMAIN` — отдельное предупреждение: apex не существует;
- смешанные статусы, `SERVFAIL`, `REFUSED`, `TIMEOUT`, сетевые или
  некорректные ответы — `UNVERIFIED`, применение блокируется.

Полный-name `NODATA` и `NXDOMAIN` видны в `dns_warnings`, status counts,
`apex_without_addresses` и `apex_not_found`. Они не маскируются под
`RESOLVED`. Если весь ALLOW-набор не содержит ни одного пригодного адреса,
preflight также блокируется. Одно семейство с `NODATA` не создаёт warning,
если другое семейство успешно разрешилось.

DNS check — снимок текущего разрешения, не постоянная гарантия географии
CDN/Anycast. Повторный preview и apply повторяют DNS check; любой найденный
IPv4/IPv6 адрес проверяется против соответствующего RU-zone snapshot.

### Config Profile API

Подтверждённый SDK контракт:
- `GET /api/config-profiles` для списка;
- `GET /api/config-profiles/{uuid}` для полного объекта;
- `PATCH /api/config-profiles` с `{uuid, config}`.

Выбор выполняется по точному `--profile-name`; при нуле или нескольких
совпадениях операция прекращается. Preview только читает и строит hash/counts.
Apply требует TTY и точную строку `APPLY`, делает mode-0600 backup полного
Config Profile config, проверяет отсутствие конкурентного изменения перед
PATCH, читает результат обратно и делает compensating restore при ошибке,
включая timeout после возможного Panel commit.

После успешного API apply требуется restart/redeploy целевого RemnaNode/Xray:
сам API manager не перезапускает Node и не утверждает, что runtime уже загрузил
новый Config Profile. Mock tests не доказывают live API/Node acceptance.

### CLI

```bash
python3 lib/routing/server_guard.py preview \
  --profile-name "Exact Config Profile name" \
  --ru-zone /etc/nftables.d/ru.zone

python3 lib/routing/server_guard.py apply \
  --profile-name "Exact Config Profile name" \
  --ru-zone /etc/nftables.d/ru.zone
```

Backup сохраняется по умолчанию в
`/var/lib/server-deployment/routing/backups/`. Команды не перезапускают Node.


## 21. nftables IPv4 RU Guard v1 — transactional implementation

Добавлен `lib/routing/nft_guard.py`. Он реализует исходную server-guard схему
для IPv4, не расширяя её на IPv6:

- owned table: `inet rw-guard`;
- interval set: `ru4`, `type ipv4_addr`, `flags interval`, `auto-merge`;
- base chain `output`: `type filter hook output priority 0; policy accept`;
- base chain `forward`: `type filter hook forward priority 0; policy accept`;
- обе цепочки содержат только `ct state new ip daddr @ru4 counter drop`.

Таблица получает comment marker с версией manager и SHA-256 исходного
`ru.zone`. В отличие от глобального `flush ruleset`, manager никогда не
трогает чужие таблицы и отказывается заменять неизвестную таблицу с тем же
именем. Узнаются только новый marker или узкий legacy-shape оригинального
`gen_ru_guard.py`.

### Apply sequence

1. Загрузить текущий `ru.zone`: regular non-symlink file, IPv4 only, не более
   32 MiB, минимум 1,000 уникальных валидных CIDR.
2. Построить candidate table и inspect текущей таблицы, rules file и if-up hook.
3. Непосредственно перед записью повторно проверить, что ни таблица, ни файлы
   не изменились после preview.
4. Создать private backup (каталог 0700, файл 0600) с прежним live table и
   точными байтами persistent files.
5. Атомарно обновить rules file `/etc/nftables.d/ru-guard.nft` и hook
   `/etc/network/if-up.d/ru-guard`.
6. Если сама таблица отличается, сформировать единый batch:
   `delete table inet rw-guard` (только если он уже существует) плюс новый
   table declaration. Выполнить `nft -c -f` перед `nft -f`.
7. Прочитать table обратно и проверить owner marker, set, обе chains и ровно
   две source rules.
8. При ошибке восстановить только состояние, которое всё ещё совпадает с
   нашим candidate. Если внешний администратор успел изменить table/file,
   не перезаписывать его — вернуть explicit incomplete rollback и recovery
   backup path.

Когда live table уже актуальна, а отличается только persistent hook/rules file
или его mode, manager обновляет только нужный файл и не пересоздаёт table, не
сбрасывая counters. Rules file обязан иметь mode 0644, hook — 0755; прежние
права сохраняются в private backup. If-up hook повторяет ownership check и syntax-check перед reload;
ошибки nft не подавляются через `|| true`.

### CLI и ограничения

```bash
python3 lib/routing/nft_guard.py preview \
  --ru-zone /etc/nftables.d/ru.zone

python3 lib/routing/nft_guard.py apply \
  --ru-zone /etc/nftables.d/ru.zone
```

Apply требует root, интерактивный TTY и точный ответ `APPLY`.
Backup сохраняется в `/var/lib/server-deployment/routing/backups/`.
RU dataset и правила сейчас IPv4-only: manager не создаёт IPv6 set и не
заявляет защиту от IPv6-трафика. Full IPv6 RU database остаётся отдельной
задачей.

Fixture tests use a fake nft command runner. Они подтверждают порядок вызовов,
ownership checks, rollback и файловую транзакцию, но не запускают настоящий
`nft -c`/`nft -f`, не проверяют kernel acceptance, не подтверждают работу
ifupdown hook после reboot и не доказывают фильтрацию реальных пакетов. Для
live acceptance потребуется disposable VPS на целевом Ubuntu/kernel/nftables
version, актуальный verified ru.zone и тестирование output/forward packets.


## 22. Client Whitelist typed enable contract and Protection scope binding

The Client Whitelist enable path is a typed action-registry workflow. Public API, CLI, Extended+ and active source synchronization reach `routing.clientwhitelist.enable`; they do not call a parallel template writer. The Response Rules compatibility preview owns the canonical effective scope field `protection_scope.mode`. The dispatcher must read that exact key; a missing or empty value is an invalid preview and is rejected rather than defaulted.

The enable ActionPlan binds the exact generated artifact and its provenance separately, the managed Sing-box sidecar as PRESENT + SHA or ABSENT, Lifecycle state as PRESENT + SHA or ABSENT, the template-plan SHA, the Subscription Settings delivery fingerprint and the resolved scope mode. Apply repeats the preview and rejects a different target fingerprint, template plan, delivery fingerprint or scope before entering Lifecycle. Lifecycle still performs its own state/sidecar revalidation and Panel read-back immediately before mutation.

The active Response Rules path requires its dedicated Subscription Settings API token. CI uses a temporary valid token and a mock Panel transport, while running the real typed dispatcher preview/apply contract. Missing token remains a fail-closed error. The Extended+ installation path remains explicitly scoped to all five supported formats and binds the `EXPLICIT_ALL_FIVE_FORMATS` delivery marker; it is not inferred from Response Rules.

Client Whitelist changes Subscription Templates. Server Xray RU Guard changes the server Config Profile. nftables RU Guard changes host firewall state. These remain independent protection planes with separate plans, credentials, backups and recovery. No Client Whitelist dispatcher change authorizes a firewall mutation.

The current WL branch CI evidence and the pending Ownership integration boundary are recorded in `docs/07_repository_audit/CLIENT_WHITELIST_REFACTORING_CHECKPOINT.md` and `CLIENT_WHITELIST_WRITER_PATH_AUDIT.md`. PR #35 must merge before the shared source-updater/Ownership files are reconciled; both `lib/routing/source_auto_update.py` and `tests/source-provider.py` require semantic preservation of the two branches.