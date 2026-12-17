# Путь установки Remnawave Panel → MTProxyL → HAProxy

**Назначение:** пошагово пройти путь от выбора профиля Server Deployment до работающего SNI-мультиплексора MTProxyL/HAProxy на одном VPS с Remnawave Panel и локальной Node.

**Граница автоматизации:** Server Deployment устанавливает и проверяет Remnawave через закреплённый eGamesAPI installer, но не устанавливает MTProxyL самостоятельно и не меняет Remnawave Config Profile / Node / Hosts автоматически. Сетевой адаптер Remnawave — ручная операция. Этап HAProxy изменяет только уже установленную и активную пользовательскую конфигурацию HAProxy, которой управляет MTProxyL.

> Это runbook по текущему коду ветки. Перед применением на существующем VPS отдельно снимите состояние listeners, UFW/nftables, Docker, systemd и сделайте проверяемую резервную копию. Не считайте чистую установку и миграцию существующего публичного :443 одним сценарием.

## 1. Какой профиль выбрать в установщике

Запуск из checkout:

~~~bash
cd /opt/server-deployment
sudo ./install.sh
~~~

Интерактивный путь:

1. Выбрать язык интерфейса.
2. В главном меню выбрать **1 — Установка**.
3. Выбрать профиль:
   - **2 — Расширенная установка** (remnawave-extended) — Panel + Node, сетевой адаптер, необязательные MTProxyL и HAProxy. Подходит, когда нужна именно цепочка Panel → MTProxyL → HAProxy без обязательного этапа Routing & Protection.
   - **3 — Extended+** (remnawave-extended-plus) — та же цепочка Panel / Node / MTProxyL / HAProxy, но дополнительно обязательны общий Remnawave API token и Routing & Protection. Использовать, когда на этом VPS действительно нужен Extended+ набор защиты.
4. Проверить показанный список этапов и подтвердить **1 — Да, начать установку**.

Профиль **1 — Обычная установка** (remnawave-standard) не подходит для автоматического прохождения MTProxyL/HAProxy: он включает только preflight, backup, system, remnawave, api и validate.

| Профиль | Этапы, относящиеся к этому пути | Особенность |
|---|---|---|
| Standard | preflight → backup → system → remnawave → api → validate | Без adapter, MTProxyL и HAProxy |
| Extended | preflight → backup → system → remnawave → api → adapter → mtproxyl → haproxy → validate → warp-masque | api, mtproxyl, haproxy и warp-masque необязательны |
| Extended+ | preflight → backup → system → remnawave → api → adapter → mtproxyl → haproxy → validate → routing-protection → warp-masque | api и routing-protection обязательны; mtproxyl, haproxy и warp-masque необязательны |

Необязательный этап может быть пропущен или завершиться статусом warning, и установщик продолжит профиль. Это не означает, что соответствующий компонент установлен или что весь прокси-путь готов.

## 2. Подготовить конфигурацию до старта

В интерактивном установщике отдельный файл вручную создавать не нужно. После подтверждения профиля откроется мастер доменов, который заполнит `config/domains.env` до запуска Preflight:

1. Домен панели Remnawave.
2. Домен страницы подписок.
3. Домен Node / Selfsteal.
4. Отдельный домен MTProxyL Selfmask / FakeTLS.
5. Отдельный домен MTProxyL WEB.
6. Дополнительные SNI для Xray — необязательно, можно перечислить через запятую.
7. Политика HTTP → HTTPS: перенаправлять все домены или нет. При ответе «нет» можно перечислить только нужные домены через запятую; пустой ввод отключает редирект.

Мастер проверяет формат и уникальность имён, сохраняет основные Panel/Subscription/Node домены вместе с дополнительными SNI в `REMNAWAVE_SNI_DOMAINS`, а список редиректов — в `HTTP_REDIRECT_DOMAINS`. Файл создаётся с правами `0600`; при изменении существующего файла сначала сохраняется резервная копия. Нажатие Enter у доменного поля оставляет ранее сохранённое значение.

При запуске отдельных CLI-команд или `--check` без интерактивного меню файл нужно подготовить вручную:

~~~bash
cd /opt/server-deployment
sudo cp config/domains.env.example config/domains.env
sudoedit config/domains.env
sudo chown root:root config/domains.env
sudo chmod 0600 config/domains.env
~~~

Для полного сценария нужны следующие группы имён:

| Переменная | Назначение |
|---|---|
| PANEL_DOMAIN | HTTPS-имя панели |
| SUBSCRIPTION_DOMAIN | HTTPS-имя страницы подписок |
| SELFSTEAL_DOMAIN | hostname локальной Remnawave Node / Selfsteal |
| WEB_DOMAIN | отдельный SNI для WEB frontend MTProxyL |
| SELFMASK_DOMAIN | отдельный домен FakeTLS/Selfmask MTProxyL |
| REMNAWAVE_SNI_DOMAINS | список SNI, которые общий HAProxy должен передавать в Xray |

Условия доменной маршрутизации:

- PANEL_DOMAIN, SUBSCRIPTION_DOMAIN и SELFSTEAL_DOMAIN должны присутствовать в REMNAWAVE_SNI_DOMAINS, если эти имена должны попадать в Xray/REALITY fallback.
- WEB_DOMAIN должен быть отдельным от REMNAWAVE_SNI_DOMAINS.
- SELFMASK_DOMAIN должен быть отдельным от WEB_DOMAIN и Remnawave SNI.
- DNS-записи должны указывать на этот VPS и разрешаться корректно.
- HTTP_REDIRECT_DOMAINS — отдельная необязательная настройка HTTP → HTTPS; оставьте её пустой, пока не спроектированы публичный TCP/80 и ACME webroot.

Значения портов и путей по умолчанию находятся в:

- config/ports.env;
- config/services.env.

Ключевые defaults:

| Параметр | Значение | Что он означает |
|---|---:|---|
| XRAY_LOOPBACK_HOST | 127.0.0.1 | Ожидаемый локальный Xray backend для HAProxy |
| XRAY_LOOPBACK_PORT | 1443 | Ожидаемый порт отдельного loopback inbound |
| MTPROXYL_BOOTSTRAP_PORT | 24443 | Временный внешний порт MTProxyL/HAProxy на этапе проверки |
| HAPROXY_CONFIG | /opt/mtproxyl/haproxy-custom.cfg | Пользовательский конфиг MTProxyL-managed HAProxy |
| HAPROXY_BIN | /opt/mtproxyl-haproxy/sbin/haproxy | HAProxy binary от MTProxyL |
| HAPROXY_SERVICE | mtproxyl-haproxy.service | systemd unit MTProxyL-managed HAProxy |
| XRAY_SEND_PROXY | 0 | По умолчанию HAProxy не отправляет PROXY header в Xray |
| XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED | 0 | Операторское подтверждение поддержки PROXY loopback inbound |

**Критично:** порт 1443 в config/ports.env — только целевой адрес upstream для HAProxy. Это не создаёт inbound в Remnawave и не переносит Xray с публичного :443 на loopback.

## 3. Что последовательно делает установщик

### Этап 1 — Preflight

modules/00-preflight.sh:

- проверяет Debian/Ubuntu;
- загружает домены и проверяет обязательные значения/формат доменных списков;
- запускает checks/domains.sh;
- запускает checks/ports.sh для публичных HTTP/HTTPS портов и включённого (если включён) Shadowsocks bridge.

Занятый публичный порт показывается как предупреждение, а не считается доказательством, что его можно перехватить. Зафиксируйте владельца :443 до любых изменений.

### Этап 2 — Backup

Перед изменениями выполняется штатный этап резервного копирования проекта. Это не заменяет внешний snapshot VPS и не означает, что база данных и Docker volumes входят в архив Server Deployment.

### Этап 3 — System

modules/01-system.sh после подтверждения:

- обновляет APT package indexes;
- устанавливает базовые пакеты: ca-certificates, curl, git, jq, openssl, socat, iproute2, dnsutils, gettext-base, python3, python3-yaml;
- создаёт каталоги состояния, резервных копий и логов.

### Этап 4 — Remnawave Panel + local Node

modules/02-remnawave.sh загружает eGamesAPI Remnawave Reverse Proxy:

- версия установщика: **3.8.4**;
- закреплённый commit: 93e6631aae5f7bff28eadfc45faab43150cc22c6;
- меню upstream: **1 → 1** — Install Remnawave Components → Install panel and node on one server.

Таким образом на одном VPS разворачиваются Panel + локальная Node; bundled subscription page и reverse proxy входят в комбинированный сценарий.

Перед запуском скрипт запрашивает домены Panel, Subscription и Node, если они не заданы в конфигурации проекта, подставляет их в установщик и проверяет закреплённый commit. Интерактивный вывод установщика eGamesAPI отправляется непосредственно в терминал, а не в лог Server Deployment, поскольку итоговый вывод может содержать административные credentials.

**Ограничение upstream:** eGamesAPI не рекомендует комбинированный режим Panel + Node для production; рекомендуемая upstream-архитектура — раздельные Panel-only и Node-only. Кроме того, закреплённый commit фиксирует сам скрипт, но не все внешние зависимости: Docker installer, некоторые fallback-модули и mutable Docker image tags могут загружаться отдельно.

После завершения Server Deployment:

1. Проверяет шесть контейнеров: remnawave-db, remnawave-redis, remnawave, remnawave-nginx, remnawave-subscription-page, remnanode.
2. Требует, чтобы все они были запущены; для DB, Redis и Panel проверяет Docker health = healthy.
3. Применяет guarded Nginx hardening: добавляет server_tokens off; в /opt/remnawave/nginx.conf, предварительно создаёт backup, проверяет nginx -t, затем reload. При ошибке конфиг восстанавливается из backup.

Успешная установка контейнеров ещё не подтверждает готовность второго Xray listener на 1443.

### Этап 5 — Remnawave API

Профиль Extended считает API этап необязательным; Extended+ требует его как обязательный этап. API credential нужен для функций проекта, работающих с Panel API. Он не создаёт Xray loopback inbound автоматически.

### Этап 6 — Network Adapter: ручная подготовка второго Xray inbound

modules/03-network-adapter.sh — это инструкция оператору, а не автоматический редактор Config Profile.

В выбранном Remnawave Config Profile (в текущих проверках использовался StealConfig) создать второй inbound:

| Поле | Значение |
|---|---|
| Tag | уникальный, например Steal-Haproxy |
| Listen | 127.0.0.1 |
| Port | 1443 |
| Protocol / transport / security | VLESS и согласованная копия используемой структуры TCP/REALITY |
| REALITY fallback dest | /dev/shm/nginx.sock |
| REALITY fallback xver | 1 |
| streamSettings.sockopt.acceptProxyProtocol | true только на новом loopback inbound |

Не переносить статические UUID в settings.clients: список клиентов управляется Remnawave.

После создания inbound:

1. В **Nodes → Management → Node Card → Core Configuration** включить новый inbound для Node; старый публичный inbound Steal пока оставить включённым.
2. В Internal Squads включить Steal-Haproxy в тех же squad(s), которые сейчас выдают доступ к Steal.
3. Не создавать и не переключать публичный Host на новый inbound на этом этапе.
4. Применить/переdeploy Node.
5. Проверить, что Node остаётся Online и одновременно существуют:
   - старый публичный listener на :443;
   - новый loopback listener 127.0.0.1:1443.

Проверка сокетов:

~~~bash
sudo ss -H -lntp '( sport = :443 or sport = :1443 )'
~~~

Ожидаемый результат до cutover — оба listener существуют. Если 1443 отсутствует, не переходить к включению HAProxy send-proxy или cutover: нужно исправить выбор профиля/inbound в Node Core Configuration и убедиться, что Node загрузила обновлённый профиль.

#### PROXY protocol

acceptProxyProtocol=true на новом inbound означает, что Xray ожидает PROXY header от соединяющегося HAProxy. Поэтому:

- не включать это значение на текущем публичном inbound, куда напрямую подключаются клиенты;
- XRAY_SEND_PROXY=0 оставить до тех пор, пока loopback inbound с acceptProxyProtocol=true не сохранён и Node не перезапущена/redeployed с ним;
- только после фактического подтверждения выставить в config/services.env оба значения:
  - XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="1";
  - XRAY_SEND_PROXY="1".

Второе значение включает send-proxy только для backend remnawave_xray. Операторский confirmation — не автоматическое чтение Config Profile; его нельзя выставлять по одному факту наличия строки в локальном файле.

### Этап 7 — MTProxyL: внешний установщик и базовый HAProxy frontend

Server Deployment не скачивает и не устанавливает MTProxyL автоматически. modules/04-mtproxyl.sh принимает только локальный, заранее проверенный installer-файл:

~~~bash
sudo env MTPROXYL_INSTALLER_LOCAL=/absolute/path/to/reviewed-mtproxyl-installer.sh \
  ./install.sh --run --stage mtproxyl
~~~

Перед передачей управления модуль:

- проверяет, что публичный TCP/80 свободен;
- проверяет, что временный bootstrap TCP-порт свободен и находится в диапазоне 1024–65535;
- не требует освобождать TCP/443 на bootstrap этапе; текущий listener на 443 должен остаться работать;
- проверяет синтаксис локального installer через bash -n;
- требует отдельного подтверждения запуска.

До запуска проверьте происхождение installer, его версию/commit и SHA-256. Это сторонний код с root-доступом. Установка MTProxyL/ACME может менять firewall rules; после завершения отдельно проверьте фактическое состояние UFW/nftables, не полагаясь только на вывод установщика.

#### Важное уточнение по pinned MTProxyL 1.8.21

Для аудита использован upstream commit `10b789b29a079be295a3bf850660832716a8bb83` (версия из `version` — `1.8.21`). См. [pinned install.sh](https://github.com/Liafanx/MTProxyL/blob/10b789b29a079be295a3bf850660832716a8bb83/install.sh), [install wizard](https://github.com/Liafanx/MTProxyL/blob/10b789b29a079be295a3bf850660832716a8bb83/lib/install.sh), [install arguments](https://github.com/Liafanx/MTProxyL/blob/10b789b29a079be295a3bf850660832716a8bb83/lib/install_args.sh), [Selfmask firewall helper](https://github.com/Liafanx/MTProxyL/blob/10b789b29a079be295a3bf850660832716a8bb83/lib/selfmask.sh).

**Не запускать интерактивный wizard с дефолтами для текущего занятого `*:443`.** В `lib/install.sh` режим `MTProto + WEB` с `PROXY_PORT != 443` автоматически получает `WEB_LAYOUT=split`. В split WEB frontend пытается занять `WEB_PUBLIC_PORT` (по умолчанию `443`), который сейчас занят `rw-core`. Это конфликт с действующим Xray listener.

Для первого этапа нашей схемы используется **bootstrap-only MTProto + Selfmask**:

~~~bash
--mode manager --engine binary --proxy-mode mtproto --port 24443
--web no --front haproxy
--selfmask SELFMask.example --selfmask-cert letsencrypt
--zapret2 no --syn-limiter off --meko no
~~~

`--front haproxy` выбирает **встроенный HAProxy MTProxyL** как держатель Selfmask. WEB намеренно выключен: pinned MTProxyL 1.8.21 рассчитывает публичный WEB endpoint на TCP/443 и отклоняет WEB на `PROXY_PORT=24443`. Не добавлять `--web-domain` и `--web-layout` при `--web no`: upstream install-args validator отклоняет WEB-параметры без `--web yes`. Не добавлять `--web-frontend haproxy`: это отдельный режим внешнего WEB frontend, не встроенный MTProxyL HAProxy.

Для текущей ветки подготовлены реальные pinned-файлы:

- upstream entrypoint: `vendor/mtproxyl/1.8.21/install.sh`;
- upstream MIT license и commit metadata: `vendor/mtproxyl/1.8.21/`;
- local wrapper: `scripts/mtproxyl-1.8.21-pinned-wrapper.sh`;
- fixture checks: `tests/mtproxyl-pinned-wrapper.sh`.

Wrapper проверяет локальные `config/domains.env`, разделение Selfmask/WEB/Remnawave SNI, DNS A-запись Selfmask, свободные TCP/80 и TCP/24443, текущие Xray listeners `*:443` и `127.0.0.1:1443`, отсутствие прежней установки и Git blob hash pinned entrypoint. WEB DNS и WEB preflight отложены до отдельного этапа cutover. Wrapper экспортирует immutable `MTPROXYL_BRANCH=10b789b29a079be295a3bf850660832716a8bb83` и передаёт согласованные MTProto-only install arguments. Сам entrypoint скачивает остальные файлы MTProxyL только из этого commit.

**Ограничение DNS preflight:** текущий wrapper проверяет успешное IPv4-разрешение WEB_DOMAIN и SELFMASK_DOMAIN через системный resolver, но не сравнивает полученные адреса с публичным IPv4 этого VPS. Перед установкой оператор должен самостоятельно убедиться, что обе A-записи указывают на правильный публичный адрес сервера и DNS-провайдер не проксирует запросы через сторонний CDN/proxy, несовместимый с выбранным HTTP-01 сценарием. Не записывайте фактические домены или IP в этот runbook.

Сначала запустить read-only preflight:

~~~bash
cd /opt/server-deployment
sudo bash scripts/mtproxyl-1.8.21-pinned-wrapper.sh --check
~~~

Ожидается завершение с `Preflight only`; команда не запускает installer, не открывает firewall и не создаёт сервисы. При ошибке доменов/DNS/listeners сначала исправить условие, не обходить проверку.

**Исторический результат VPS preflight (2026-12-09): PASS для прежнего WEB-enabled wrapper.** Он подтвердил pinned MTProxyL 1.8.21, старую DNS-проверку WEB/Selfmask, разделение SNI, свободные bootstrap prerequisites и Xray listeners. Текущий wrapper не требует WEB DNS на bootstrap-фазе; WEB A-record и путь проверяются при подготовке финального cutover.

**Результат фактического прежнего installer hand-off (2026-12-09, около 10:55 UTC): PARTIAL / EXIT 1.** Установщик загрузил и проверил Telemt 3.5.17, установил MTProxyL-managed HAProxy 3.2.25/OpenSSL 3.5.7, получил Let's Encrypt сертификат и установил renewal hook. Selfmask HAProxy прошёл локальную проверку HTTP 200; его проверка также сообщила, что подходящий PQ OpenSSL binary не найден. После настройки Selfmask MTProxyL не запустил proxy engine автоматически. Затем WEB preflight остановил установку: для переданной комбинации `PROXY_PORT=24443`, `--front haproxy` и `--web-layout shared` вычисленный публичный WEB port оказался 24443, тогда как WEB-клиент MTProxyL рассчитан на публичный TCP/443. Установщик завершился с кодом 1. Это исторический результат ошибочной WEB-enabled bootstrap-комбинации; новый wrapper переводит первую фазу в MTProto-only и не запускает WEB.

**Важное исправление плана:** WEB нельзя включать на временном `PROXY_PORT=24443`. В `lib/web.sh` функция `web_public_port()` возвращает `PROXY_PORT`, а `web_preflight_problems()` блокирует WEB, если публичный port не 443. Поэтому первая фаза — MTProto-only + Selfmask + встроенный MTProxyL HAProxy; Server Deployment добавляет независимый SNI listener на TCP/24444. WEB/shared включается только в отдельной финальной cutover-фазе после освобождения публичного TCP/443. `--front haproxy` выбирает MTProxyL HAProxy как Selfmask frontend; это не эквивалентно `--web-frontend haproxy`.

Не повторять чистую установку на сервере, где уже существуют каталоги MTProxyL: pinned wrapper предназначен только для первого развёртывания. Для уже установленного экземпляра сначала снять read-only состояние listeners, systemd units, MTProxyL settings и HAProxy config. Текущий `proxy-stack` умеет возобновить настройку при наличии полного установленного комплекта: активирует native custom config и запускает SNI bootstrap manager. Не запускать вслепую `mtproxyl start`, не выполнять cutover и не освобождать Xray TCP/443.

**Firewall:** по выводу установщика UFW открыл TCP/80 и TCP/443 для Selfmask/Let's Encrypt. Wrapper не открывал TCP/24443; сам установщик не сообщил об открытии bootstrap port. Фактическую политику после установки нужно перепроверить. Не добавлять глобальный ALLOW для 24443 до подтверждения listener и выбора source-restricted test IP.

#### Режимы MTProxyL: различать два HAProxy выбора

- `--front haproxy` — встроенный MTProxyL HAProxy, выбранный как holder для Selfmask/TLS.
- `--web-frontend haproxy` — внешний WEB frontend; это другой режим и он не является способом превратить встроенный Selfmask HAProxy в универсальный bootstrap SNI mux.

Для WEB в pinned 1.8.21 нужен публичный endpoint TCP/443. Пока Xray занимает `*:443`, WEB оставляется выключенным. Bootstrap SNI на TCP/24444 уже реализован отдельным этапом; он проверяет путь HAProxy → Xray/Telemt, не забирая :443. WEB/shared и публичный cutover выполняются позднее после успешных end-to-end тестов и отдельного read-only preflight.

Встроенный frontend MTProxyL — это уже сам HAProxy. Отдельный второй HAProxy daemon upstream installer не устанавливает.

Перед применением HAProxy stage запускает layout checker checks/mtproxyl-readiness.py, который проверяет, в частности:

- FRONT_SERVER=haproxy;
- NGINX_CUSTOM_ENABLED=true;
- SELFMASK_ENABLED=true, WEB_ENABLED=true, WEB_LAYOUT=shared;
- совпадение доменов в domains.env и settings.conf;
- разделение WEB, Selfmask и Remnawave SNI;
- включение Panel / Subscription / Node имён в Remnawave SNI allowlist;
- структуру MTProxyL HAProxy frontends/backends;
- loopback bind Selfmask frontend;
- WEB TLS PROXY receiver и отправку PROXY от общего frontend к WEB TLS backend.

### Этап 8 — HAProxy adapter: патч существующего MTProxyL конфига

Запуск вручную при необходимости:

~~~bash
cd /opt/server-deployment
sudo ./install.sh --run --stage haproxy
~~~

Этап modules/05-haproxy.sh не является установщиком HAProxy. Он проверяет наличие:

- /opt/mtproxyl/settings.conf;
- /opt/mtproxyl/haproxy-custom.cfg;
- /opt/mtproxyl-haproxy/sbin/haproxy;
- активного mtproxyl-haproxy.service.

Также проверяется, что systemd unit ссылается именно на ожидаемые binary и config, что FRONT_SERVER=haproxy, включён NGINX_CUSTOM_ENABLED=true, а MTProxyL WEB + Selfmask readiness проходит без blockers. Это защита от изменения неактивного или чужого HAProxy конфига.

После discovery модуль автоматически использует layout, найденный в активном MTProxyL HAProxy config, или восстанавливает ранее сохранённый pending port plan. В обычном сценарии больше нет отдельного port-picker меню. Публичные HTTP/HTTPS binds сохраняются такими, какими они найдены в активном config. Для изменения публичного HTTPS bind по-прежнему требуется отдельное явное значение HAPROXY_TARGET_PUBLIC_HTTPS_PORT.

#### Что именно патчит адаптер

lib/haproxy_config.py бережно изменяет пользовательский MTProxyL config:

- добавляет или обновляет SNI ACL и маршрут REMNAWAVE_SNI_DOMAINS → remnawave_xray;
- сохраняет WEB SNI маршрут к WEB TLS backend;
- сохраняет default MTProto backend для прочих/неизвестных SNI;
- синхронизирует endpoint Xray с XRAY_LOOPBACK_HOST:XRAY_LOOPBACK_PORT (по умолчанию 127.0.0.1:1443);
- синхронизирует MTProto, WEB TLS, WEB HTTP, static и Selfmask endpoints;
- добавляет/обновляет HTTP redirect и ACME webroot только при соответствующей настройке;
- включает send-proxy только в Remnawave backend, когда это разрешено двумя флагами подтверждения.

Это не меняет Remnawave Config Profile и не создаёт Node inbound. Если секции Remnawave backend пока нет, адаптер может сформировать её с целевым 127.0.0.1:1443, но всё равно отдельно проверит фактический listener.

#### Проверки готовности backend

Перед изменением файла обязательны активные listeners на заданных адресах:

- Xray loopback;
- MTProto backend;
- WEB HTTP backend;
- Selfmask backend;
- static backend;
- ACME webroot, только если включены HTTP redirects.

При XRAY_LISTENER_REQUIRED=1 отсутствие Xray на 127.0.0.1:1443 блокирует применение. Если любой обязательный backend не готов, модуль сохраняет pending port plan и выходит без изменения активного HAProxy config и без reload. После запуска недостающих backend повторите stage.

Когда все проверки проходят:

1. Создаётся временная кандидатная конфигурация.
2. Выполняется haproxy -c -q -f <candidate>.
3. Показывается результат и запрашивается подтверждение.
4. Исходный конфиг копируется в backup.
5. Кандидат устанавливается на место активного config.
6. Выполняется reload только проверенного MTProxyL systemd unit.
7. Проверяются активность сервиса и binds HTTP, HTTPS, WEB TLS и Selfmask.
8. При ошибке восстанавливается исходный файл и выполняется попытка reload rollback-конфига.

Если кандидат идентичен активному файлу, лишний reload не выполняется.

## 4. Проверка bootstrap до переноса публичного 443

На первом проходе схема должна выглядеть так:

~~~text
Internet
  ├─ TCP/443 ──> текущий Remnawave/Xray inbound (оставить работающим)
  │
  └─ TCP/24444 ──> MTProxyL-managed HAProxy (temporary SNI bootstrap)
                    ├─ Remnawave SNI ──> 127.0.0.1:1443 (Xray loopback)
                    └─ default ────────> 127.0.0.1:24443 (Telemt)

MTProxyL direct MTProto endpoint / Telemt backend remains on TCP/24443.
WEB stays disabled during this first phase.
~~~

Это описание относится к будущей WEB + Selfmask shared-layout интеграции через `modules/05-haproxy.sh`, а не к первому bootstrap. Текущий единый профильный этап использует отдельный SNI listener TCP/24444; MTProxyL/Telemt остаётся на `PROXY_PORT=24443`, а старый Xray продолжает принимать публичный TCP/443. Не задавайте `HAPROXY_TARGET_PUBLIC_HTTPS_PORT=443` во время bootstrap.

До cutover выполнить реальные тесты клиентским профилем через SNI bootstrap endpoint на 24444:
- Remnawave SNI проходит через HAProxy в Xray loopback;
- non-Remnawave TLS/default маршрут доходит до Telemt на :24443;
- прямой MTProto endpoint на :24443 продолжает работать;
- Selfmask endpoint работает на своём loopback frontend;
- Panel, Subscription и Node остаются доступны, Node Online;
- проверена работа PROXY protocol, если send-proxy включён.

Одного nc/TCP connect недостаточно, чтобы подтвердить VLESS/REALITY или PROXY protocol end-to-end.

## 5. Финальный перенос публичного TCP/443

Перенос выполняется только после успешного теста через bootstrap port.

1. Убедиться, что loopback inbound 127.0.0.1:1443 стабильно работает и принимает тот PROXY protocol, который отправляет HAProxy.
2. Сохранить сведения о публичных Remnawave Hosts: Address, visibility, Remark, SNI, fingerprint, flow и остальные Advanced Options.
3. В Remnawave отключить/удалить старый inbound, который слушает публичный *:443, оставив новый loopback inbound на 127.0.0.1:1443.
4. Apply/redeploy Node и проверить, что Node снова Online, а TCP/443 действительно свободен.
5. Запустить HAProxy stage с явным целевым публичным HTTPS port:

~~~bash
cd /opt/server-deployment
sudo env HAPROXY_TARGET_PUBLIC_HTTPS_PORT=443 \
  ./install.sh --run --stage haproxy
~~~

6. Убедиться, что MTProxyL-managed HAProxy занял публичный 443 и прошёл проверки reload.
7. Только после этого переключить соответствующие публичные Remnawave Host(s) со старого inbound Steal на loopback inbound Steal-Haproxy.
8. На Host явно задать внешний клиентский Port = **443**. Не оставлять унаследованный inbound port 1443 — иначе внутренний порт может быть опубликован в клиентской конфигурации.
9. Сохранить внешний Address/SNI/fingerprint/flow и остальные необходимые клиентские override значения.
10. Проверить выдачу новой подписки и фактическое подключение клиента.

Не закрывать bootstrap port до тех пор, пока финальный public :443 не проверен. Старый inbound нельзя отключать до доказательства работы нового loopback inbound и bootstrap-маршрута.

## 6. Контрольные команды после установки

~~~bash
cd /opt/server-deployment

# Общий read-only preflight
sudo ./install.sh --check

# Состояние нужных listeners
sudo ss -H -lntp '( sport = :80 or sport = :443 or sport = :1443 or sport = :24443 or sport = :24444 )'

# Контейнеры Panel + Node
sudo bash checks/remnawave-container-audit.sh
sudo docker ps -a --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'

# Проверка Nginx
sudo docker exec remnawave-nginx nginx -t

# WEB + Selfmask shared-layout check; use only when WEB_ENABLED=true
sudo ./install.sh --check --stage haproxy

# Bootstrap-only SNI check for the current WEB-disabled MTProxyL runtime
sudo ./install.sh --check --stage haproxy-bootstrap

# Проверка HAProxy config штатным бинарником MTProxyL
sudo /opt/mtproxyl-haproxy/sbin/haproxy -c -q -f /opt/mtproxyl/haproxy-custom.cfg

# Проверка systemd unit
sudo systemctl is-active mtproxyl-haproxy.service
sudo systemctl cat mtproxyl-haproxy.service
~~~

Ожидаемые sockets зависят от фазы:

| Фаза | TCP/443 | TCP/1443 | TCP/24443 | TCP/24444 |
|---|---|---|---|---|
| После Panel, до adapter | Xray | отсутствует | отсутствует | отсутствует |
| После подготовки второго inbound | Xray | Xray loopback | отсутствует | отсутствует |
| MTProxyL direct engine (текущий runtime) | Xray | Xray loopback | Telemt | отсутствует |
| Bootstrap SNI mux | Xray | Xray loopback | Telemt | HAProxy |
| После отдельного финального cutover | HAProxy | Xray loopback | Telemt direct backend (до отдельного решения о закрытии) | временный HAProxy SNI mux, пока не отключён |

TCP/80 нужен только при включённом HTTP frontend/ACME сценарии и должен проверяться отдельно. Наличие UFW allow rule не доказывает, что listener поднят; наличие listener не доказывает, что firewall и внешний маршрут пропускают трафик.

## 7. Типовые причины остановки

| Симптом | Причина / что проверить |
|---|---|
| Профиль завершился, но HAProxy не появился | Выбран Standard, либо необязательный этап MTProxyL/HAProxy был пропущен |
| MTProxyL stage пропущен | Не задан MTPROXYL_INSTALLER_LOCAL, нет проверенного локального installer либо пользователь отказался от hand-off |
| MTProxyL stage блокируется до запуска | TCP/80 занят или bootstrap port занят/некорректен |
| MTProxyL WEB-shared readiness NOT READY | Это проверка только WEB + Selfmask shared layout; при `WEB_ENABLED=false` используй отдельный `haproxy-bootstrap` stage. Для него нужны Selfmask, включённый Custom config и подтверждённый Xray PROXY inbound |
| HAProxy stage сообщает missing prerequisites | Не установлены MTProxyL config/binary/settings либо MTProxyL systemd unit не активен |
| HAProxy stage отказывается работать с service | Unit использует другой binary или другой config path; не менять чужой unit автоматически |
| Xray backend not listening on 127.0.0.1:1443 | Значение 1443 есть только в defaults; inbound не добавлен/не включён в Node Core Configuration или Node не загрузила новый профиль |
| Pending HAProxy port plan создан | Один или несколько backend listeners не готовы; активный конфиг не менялся. Запустить backend и повторить stage |
| PROXY protocol mismatch | Сверить acceptProxyProtocol=true в loopback inbound и XRAY_SEND_PROXY; не включать PROXY на старом прямом listener |
| После cutover 443 занят | Старый публичный Xray inbound не освобождён; не пытаться принудительно запускать HAProxy поверх него |
| Host публикует порт 1443 | В Host не установлен внешний Port = 443 после переключения на loopback inbound |

## 8. Как применяется Routing & Protection и зависят ли правила от Xray ports

В Extended+ этот этап выполняется **после HAProxy и общей Validation**. Его нельзя смешивать с SNI-маршрутизацией HAProxy: это три разных слоя.

| Компонент | Точка применения | Действие | Зависимость от 443/1443 |
|---|---|---|---|
| Client Whitelist | Remnawave Subscription Templates | Включает Whitelist-only во всех пяти поддерживаемых форматах клиентских шаблонов и сохраняет исходный baseline для восстановления | Нет. Не меняет серверные inbounds и их ports |
| Xray Server RU Guard | Config Profile выбранной локальной Node | Ставит перед сохранёнными правилами ALLOW suffix domains → DIRECT, RU domains → BLOCK и geoip:ru → BLOCK | Не использует порт как matcher. Действует на весь трафик профиля, независимо от входного inbound |
| nftables RU Guard | Хостовая таблица inet rw-guard | Отбрасывает новые OUTPUT/FORWARD IPv4-соединения к адресам из ru.zone | Не зависит от Xray ports; это host-wide фильтр, не inbound ACL |

### Xray Server Guard подробнее

На этапе Extended+ сначала выбирается Config Profile по номеру из локальной Panel API. Оператор должен подтвердить, что это профиль, который действительно загружен локальной Node на этом VPS.

Текущий source manifest задаёт 16 доменов ручного ALLOW, 9 RU domain rules и BLOCK для geoip:ru. В конфигурации профиля требуются существующие outbounds:

- DIRECT с protocol freedom;
- BLOCK с protocol blackhole.

Генератор создаёт копию полного config и меняет только routing.rules: сохраняет неуправляемые правила и ставит управляемые ALLOW/BLOCK правила в начало. Он не переписывает inbounds, listen, port, VLESS/REALITY, transport или sockopt. Значит, если в одном профиле присутствуют оба inbound — старый публичный :443 и новый loopback :1443, — оба используют одну и ту же серверную политику маршрутизации. Разделения правил по портам или inbound tag здесь нет.

После применения требуется redeploy/restart локальной Node, чтобы активный Xray загрузил новые правила. Затем повторно проверьте оба listeners и реальные клиентские egress. Изменение профиля не доказывает, что HAProxy уже слушает публичный порт.

### nftables RU Guard подробнее

Текущая реализация создаёт таблицу inet rw-guard с цепочками output и forward и условием ct state new + IPv4 destination in ru.zone → drop. Цепочки input в этой таблице нет; она не предназначена для блокировки входящих клиентских подключений к :443 или :1443. Номер порта не участвует в правиле.

Но правило шире Xray: оно может блокировать новые исходящие/транзитные соединения любых host services к RU IPv4 адресам — например, зависимостей Panel, MTProxyL/Telemt, ACME и системных сервисов, если их назначения находятся в ru.zone. Сама nftables реализация IPv6 не фильтрует. Это требует отдельной проверки внешних зависимостей и фактических IPv4/IPv6 маршрутов.

### Последовательность применения и связь с HAProxy

Текущий Extended+ runner следует порядку:

~~~text
adapter → mtproxyl (optional) → haproxy (optional)
        → validate → routing-protection (required) → warp-masque (optional)
~~~

Adapter выводит ручную инструкцию и сам не доказывает, что 127.0.0.1:1443 уже слушает. MTProxyL и HAProxy — optional: при их пропуске/неуспехе runner всё равно продолжает обязательный Routing & Protection.

Это означает:

- Routing & Protection может примениться даже когда HAProxy не установлен или его stage был пропущен.
- Это не ошибка Xray routing: Server Guard по-прежнему может работать через существующий inbound :443.
- Но профиль Extended+ при этом не является полностью принятым как Panel → MTProxyL → HAProxy путь.
- Если Server Guard применился после HAProxy bootstrap, Node нужно перезапустить повторно и после этого заново протестировать backend на :1443 и входящий bootstrap traffic на :24443.
- Финальный перенос :443 разрешён только после проверки HAProxy, Node и egress policy; сам факт успешного применения Guard не является cutover gate.

**Практический вывод:** порты Xray критичны для HAProxy и сетевой доступности, но не являются параметрами Server RU Guard. Server RU Guard — профильная маршрутизация исходящего трафика; nftables RU Guard — host-wide IPv4 фильтр; Client Whitelist — защита шаблонов выдачи подписок. Не путать их с SNI ACL и backend ports HAProxy.


## 9. Связанные документы и исходники

- Профили: profiles/remnawave-standard/profile.sh, profiles/remnawave-extended/profile.sh, profiles/remnawave-extended-plus/profile.sh.
- Интерактивные меню: installer/main.sh, installer/menu.sh.
- Верхнеуровневый порядок: install.sh.
- Установка Panel: modules/02-remnawave.sh.
- Ручной Xray adapter: modules/03-network-adapter.sh.
- MTProxyL hand-off и портовые safety checks: modules/04-mtproxyl.sh.
- HAProxy adapter: modules/05-haproxy.sh (WEB + Selfmask shared layout).
- Bootstrap-only SNI adapter: modules/13-haproxy-bootstrap.sh.
- Bootstrap-only config builder: lib/haproxy_bootstrap_config.py.
- Bootstrap-only operating runbook: [MTPROXYL_BOOTSTRAP_SNI_STAGED_ROUTING.md](MTPROXYL_BOOTSTRAP_SNI_STAGED_ROUTING.md).
- MTProxyL layout checks: checks/mtproxyl-readiness.py.
- HAProxy port discovery и backend listener checks: lib/port-discovery.sh.
- HAProxy config patcher: lib/haproxy_config.py.
- Runtime baseline и recovery: [REMNAWAVE_RUNTIME_AND_RECOVERY.md](REMNAWAVE_RUNTIME_AND_RECOVERY.md).
- HAProxy/MTProxyL acceptance gates: [HAPROXY_MTPROXYL_ACCEPTANCE_PLAN.md](../05_quality/HAPROXY_MTPROXYL_ACCEPTANCE_PLAN.md).

---

**Статус автоматизации:** Panel + local Node — автоматизировано через закреплённый eGamesAPI installer с последующей проверкой. Remnawave loopback inbound — ручная операция. MTProxyL/Telemt и встроенный HAProxy устанавливаются независимо от loopback inbound; если `127.0.0.1:1443` ещё не готов, установка завершается с SNI bootstrap в состоянии OFF. После применения inbound к Node SNI-вход можно включить через менеджер Network Services. MTProxyL — проверяемый локальный installer hand-off. HAProxy — автоматизированное безопасное редактирование уже активной MTProxyL custom config с проверкой listeners, backup, syntax check, reload и rollback. End-to-end client traffic, PROXY source-IP preservation и финальный live cutover требуют отдельной приёмки на целевом VPS.
