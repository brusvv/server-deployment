# Remnawave: процессы, порты, диагностика и восстановление

> Runbook для текущей схемы eGamesAPI Panel + локальная RemnaNode. Значения портов и имена процессов ниже зафиксированы по фактической проверке инцидента и конфигурации репозитория. При расхождении приоритет имеют текущие `docker compose`, `config/ports.env`, `config/services.env` и вывод `ss` на самом VPS.

## 1. Контейнеры и процессы

В установленной eGamesAPI-схеме ожидаются следующие контейнеры:

| Контейнер | Назначение |
|---|---|
| `remnawave` | Panel / backend API |
| `remnawave-db` | База данных Panel |
| `remnawave-redis` | Redis |
| `remnawave-nginx` | Nginx для web/reverse-proxy |
| `remnawave-subscription-page` | Страница подписки |
| `remnanode` | RemnaNode, внутри которой работает Xray-core |

**Xray-процесс:** в наблюдаемой конфигурации процесс, принимающий публичный TCP/443, отображался как `rw-core`. Жизненным циклом Xray внутри `remnanode` управляет `s6`. Это важно: Panel может попросить Node остановить Xray, а `s6` покажет остановленный сервис. Сам факт, что Docker-контейнер `remnanode` имеет статус `running`, ещё не доказывает, что Xray внутри него запущен.

**Nginx:** `remnawave-nginx` в этой схеме не должен самостоятельно занимать публичный TCP/443. Проверенная конфигурация слушает общий Unix socket:

```nginx
listen unix:/dev/shm/nginx.sock ssl proxy_protocol;
```

Socket доступен и Nginx, и `remnanode`; публичный 443 обслуживает Xray/`rw-core`, который передаёт web-трафик во внутренний socket. Поэтому не нужно:
- добавлять `ports: 443:443` контейнеру `remnawave-nginx`;
- заменять `listen unix:/dev/shm/nginx.sock` на `listen 443`;
- запускать второй Nginx, чтобы «освободить» или занять 443.

Такие изменения ломают ожидаемую связку Xray → Unix socket.

### Сетевые режимы контейнеров в eGamesAPI 3.8.4

В закреплённом проектом eGamesAPI commit `93e6631aae5f7bff28eadfc45faab43150cc22c6` (версия `3.8.4`) Compose задаёт `network_mode: host` для **обоих** контейнеров `remnanode` и `remnawave-nginx`. Остальные основные компоненты используют bridge-сеть `remnawave-network` (с отдельными loopback-публикациями портов там, где они нужны).

Практические последствия host network:
- контейнер разделяет сетевое пространство имён хоста; процесс внутри него может непосредственно слушать `*:443` или `*:2222` на хосте;
- в `docker ps` у `remnanode` и `remnawave-nginx` поле `PORTS` обычно пустое. Это **ожидаемо** для `network_mode: host`: Docker не создаёт отдельные `host-port:container-port` mappings и `docker-proxy` для этих контейнеров;
- `ss -lntp` на хосте показывает реальные процессы из этих контейнеров (`rw-core`, `rw-node`), а не `docker-proxy`;
- `systemctl status <PID>` может показать transient scope вида `docker-<container-id>.scope`. Это подтверждает принадлежность процесса контейнеру, а не наличие отдельного host systemd unit `rw-core.service`.

В Compose для Node явно задано `NODE_PORT=2222`. Поэтому в обычной свежей установке `rw-node` может слушать `*:2222`, а `rw-core` после включения Xray — публичный `*:443`. eGamesAPI также добавляет UFW allow rule для TCP/2222 от Docker subnet `172.30.0.0/16`; однако наличие этой команды в установщике **не заменяет проверку фактического firewall**. Перед изменениями проверьте `ufw status numbered` и активный nftables/iptables ruleset. Не открывайте Node control port всему интернету.

Для read-only проверки сетевого режима используйте:

```bash
sudo docker inspect -f '{{.Name}} network_mode={{.HostConfig.NetworkMode}}' \
  remnanode remnawave-nginx remnawave remnawave-db remnawave-redis remnawave-subscription-page
```

Ожидается `host` у `remnanode` и `remnawave-nginx`, а у Panel/DB/Valkey/subscription — bridge-сеть `remnawave-network` (или её фактическое Compose-имя). Сверяйте вывод с реально установленным `/opt/remnawave/docker-compose.yml`: после ручных изменений он может отличаться от закреплённого upstream шаблона.

### Контейнеры bridge-сети и локальные публикации

В том же eGamesAPI шаблоне Panel API и metrics публикуются только на `127.0.0.1:3000` и `127.0.0.1:3001`, PostgreSQL — на `127.0.0.1:6767`, Subscription Page — на `127.0.0.1:3010`. Valkey использует Unix socket и запускается без TCP-порта (`--port 0`). Эти loopback mappings объясняют появление `docker-proxy` на хосте; они не означают, что компоненты доступны с публичных интерфейсов.

### Фактический read-only baseline VPS (2026-12-08)

Следующий снимок получен при аудите чистой eGamesAPI Panel + Node установки. Это **наблюдение конкретного VPS на указанную дату**, а не гарантия для всех установок или более позднего состояния.

**Listeners и Docker:**
- `rw-core` (из `remnanode`) слушает `*:443`;
- `rw-node` (из `remnanode`) слушает `*:2222`;
- `remnawave-nginx` не имеет отдельного TCP listener; `/dev/shm/nginx.sock` существует (`test -S` вернул PASS);
- `remnawave` опубликован на `127.0.0.1:3000-3001`, `remnawave-subscription-page` на `127.0.0.1:3010`, `remnawave-db` на `127.0.0.1:6767`;
- в полном `ss -ltnp` snapshot TCP/80 listener не обнаружен. Это не мешает уже работающему HTTPS, но HTTP-01/HTTP redirect нельзя считать готовым без отдельной проверки и настройки;
- `remnawave-redis` использует Unix socket, TCP listener для Valkey в snapshot отсутствовал.

**UFW:**

```text
Status: active
Default: deny (incoming), allow (outgoing), deny (routed)
22/tcp       ALLOW IN  Anywhere
443/tcp      ALLOW IN  Anywhere
2222/tcp     ALLOW IN  172.30.0.0/16
22/tcp (v6)  ALLOW IN  Anywhere (v6)
443/tcp (v6) ALLOW IN  Anywhere (v6)
```

Отдельная проверка `nft list ruleset` показала соответствующее правило в `ip filter` / `ufw-user-input`: `ip saddr 172.30.0.0/16 tcp dport 2222 accept`. На момент снимка его счётчик составлял 184 packets / 11040 bytes. Это подтверждает, что правило пропускало трафик, но не определяет конкретный контейнер или запрос-источник. Таблицы ip/ip6 filter помечены как управляемые `iptables-nft`; **не редактируйте их напрямую через nft**. Меняйте UFW только через согласованные UFW-команды после проверки последствий.

Интерпретация:
- входящий Node API `2222/tcp` не открыт для `Anywhere`; доступ ограничен Docker subnet `172.30.0.0/16`;
- правило разрешает весь указанный subnet, а не только один фиксированный IP контейнера Panel. При последующем ужесточении нужно учитывать динамический IP контейнера и фактический source address, который видит host;
- `443/tcp` разрешён UFW и для IPv4, и для IPv6, но это само по себе не доказывает доступность IPv6 listener/маршрута. Проверяйте `ss -4` и `ss -6` отдельно, а также IPv6 у провайдера;
- `deny (routed)` — default policy UFW для forwarded traffic. Не меняйте её ради локального HAProxy/Xray без отдельного доказательства, что требуемый путь действительно проходит через routed/FORWARD chain;
- публичный `443` всё ещё занят Xray `rw-core`; firewall allow rule не означает, что HAProxy уже установлен или может занять порт.

Для повторного снимка используйте:

```bash
sudo ufw status verbose
sudo ufw status numbered
sudo nft list ruleset | grep -n -C 3 -E '2222|172\.30\.0\.0/16' || true
sudo test -S /dev/shm/nginx.sock && echo 'PASS: nginx socket exists' || echo 'FAIL: nginx socket missing'
sudo ss -4 -lntp
sudo ss -6 -lntp
```

Не вставляйте полные nftables ruleset в публичные issues без редактирования: они могут раскрывать дополнительные сетевые детали.

### Повторный фактический read-only baseline VPS (2026-12-09)

Этот снимок получен после проверки установки MTProxyL и подготовки к добавлению loopback Xray inbound. Он дополняет, а не заменяет исторический baseline от 2026-12-08. Все команды в этой проверке были read-only.

**TCP/UDP listeners по целевым портам 80, 443, 1443 и 24443:**

```text
tcp LISTEN 0 4096 *:443 *:* users:(("rw-core",pid=117778,fd=7))
```

В проверенном фильтре обнаружен только `rw-core` на `*:443`:
- публичный TCP/443 остаётся за действующим Xray;
- listener на TCP/80 не обнаружен;
- listener на TCP/1443 не обнаружен — дополнительный Xray inbound ещё не создан или не применён;
- listener на TCP/24443 не обнаружен — временный MTProxyL bootstrap-порт свободен на момент проверки;
- в выводе фильтра других TCP/UDP listeners на этих четырёх портах не было.

**UFW:**

- статус `active`;
- defaults: `deny (incoming)`, `allow (outgoing)`, `deny (routed)`;
- правила: TCP/22 и TCP/443 разрешены для Anywhere по IPv4 и IPv6; TCP/2222 разрешён только от `172.30.0.0/16`;
- правила для TCP/80 нет; TCP/1443 и TCP/24443 не открывались.

Следствие: свободный локальный TCP/80 не означает, что HTTP-01 уже доступен извне. Входящий TCP/80 блокируется текущей политикой UFW, если нет другого вышестоящего разрешающего пути. Firewall провайдера этим снимком не проверялся. Не запускайте выдачу сертификата/HTTP-01, предполагая, что порт уже открыт. MTProxyL может самостоятельно менять host firewall при выпуске сертификата; такой шаг требует отдельного согласованного окна и повторного аудита.

**Контейнеры и процессы:**

| Компонент | Результат проверки |
|---|---|
| `remnanode` | `Up 33 hours` |
| `remnawave` | `Up 33 hours (healthy)` |
| `remnawave-db` | `Up 33 hours (healthy)` |
| `remnawave-subscription-page` | `Up 18 hours (healthy)` |
| `remnawave-redis` | `Up 33 hours` |
| `remnawave-nginx` | `Up 33 hours` |

В `docker top remnanode` присутствуют процессы `rw-node` и `rw-core`; `rw-core` соответствует PID 117778 из listener snapshot. `nginx -t` внутри `remnawave-nginx` завершился успешно, а `/dev/shm/nginx.sock` существует. Фильтр логов Node за последние 10 минут по словам `error|failed|started|stopped|xray` не вернул строк; это ограниченный фильтр, а не доказательство отсутствия любых ошибок.

**Вывод / статус Xray loopback gate: NOT READY.**

На момент снимка публичный inbound Xray продолжает работать на `*:443`, но отдельный backend `127.0.0.1:1443` не слушает. Запущенный Docker-контейнер `remnanode` и наличие процесса `rw-node` не подтверждают существование второго inbound. До его создания и проверки запрещено:
- удалять/отключать существующий публичный inbound на 443;
- освобождать или передавать публичный 443 HAProxy;
- включать HAProxy `send-proxy` без включённого и применённого `acceptProxyProtocol=true` на loopback inbound;
- считать проектный default `XRAY_LOOPBACK_HOST=127.0.0.1`, `XRAY_LOOPBACK_PORT=1443` фактическим listener.

**Условие закрытия gate:** создать отдельный inbound в Remnawave Config Profile с bind `127.0.0.1:1443`, согласованными VLESS/TCP/REALITY параметрами, уникальным tag и `streamSettings.sockopt.acceptProxyProtocol=true`; применить конфигурацию Node; подтвердить Online в Panel, наличие обоих listeners `*:443` и `127.0.0.1:1443`, а также корректный backend handshake с PROXY protocol. Секреты, UUID, REALITY private key и short IDs в документацию и диагностические логи не копировать.

### Обновлённое наблюдение после создания loopback inbound (2026-12-09)

Это более поздний read-only результат, полученный после добавления `Steal-Haproxy` и запуска диагностического PROXY v1 probe. Он обновляет listener-часть предыдущего baseline, но не заменяет полный Docker/Panel health check.

**Фактические listeners:**

```text
LISTEN 0 4096 127.0.0.1:1443 0.0.0.0:* users:(("rw-core",pid=1769798,fd=8))
LISTEN 0 4096 *:443 *:* users:(("rw-core",pid=1769798,fd=7))
```

Вывод:
- старый публичный inbound продолжает слушать `*:443`;
- новый inbound слушает строго `127.0.0.1:1443`;
- оба сокета принадлежат одному процессу `rw-core`;
- G1 runtime listener condition подтверждён. Полный P4 дополнительно требует проверки контейнера `remnanode` и статуса Node в Panel.

**Результат PROXY v1 smoke probe:**

```text
TCP connected; PROXY v1 preamble sent.
No immediate reply; Xray may be waiting for VLESS/REALITY data.
```

Это диагностический, но не окончательный результат:
- TCP connect прошёл и отправка заголовка завершилась без локальной socket error;
- отсутствие немедленного ответа совместимо с тем, что Xray ждёт последующие VLESS/REALITY bytes;
- probe не отправляет VLESS/REALITY handshake и не доказывает, что source address был разобран и сохранён;
- transport acceptance остаётся непроверенным до реального VLESS/REALITY подключения через HAProxy bootstrap и проверки логов/трафика.

**Результаты service/listener checks:**

- `systemctl is-active remnanode` вернул `inactive`. В этой eGamesAPI-схеме `remnanode` — Docker-контейнер с `network_mode: host`; это не эквивалентно состоянию контейнера и не доказывает остановку Node. Проверять нужно `docker inspect`, `docker top remnanode` и Node status в Panel.
- `systemctl is-active mtproxyl-haproxy.service` вернул `inactive`;
- listener на TCP/24443 в том же `ss` снимке отсутствовал;
- HAProxy bootstrap не готов. Наличие/отсутствие MTProxyL следует подтвердить через Docker/container inventory, unit files и ожидаемые пути `/opt/mtproxyl` и `/opt/mtproxyl-haproxy`.

**Следующие read-only проверки:**

```bash
sudo docker ps -a --filter name=remnanode \
  --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'
sudo docker inspect -f '{{.Name}} status={{.State.Status}} network_mode={{.HostConfig.NetworkMode}}' remnanode
sudo docker top remnanode -eo pid,comm | grep -E 'rw-core|rw-node|s6' || true
sudo docker logs --since 30m remnanode 2>&1 \
  | grep -Ei 'XrayController|XrayService|s6|error|warn|failed' \
  | tail -n 120

sudo systemctl list-unit-files 'mtproxyl*' --no-legend 2>/dev/null || true
sudo docker ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}' \
  | grep -Ei 'mtproxy|haproxy|NAME' || true
sudo ss -lntp | grep -E ':(80|443|1443|24443)\b' || true
```

Не запускайте restart/enable/install или firewall-команды на основании одного `systemctl inactive`. До подтверждения Docker Node state и реального VLESS/REALITY handshake не меняйте текущий публичный `443`, не включайте HAProxy `send-proxy` и не выполняйте cutover.

### Pinned MTProxyL wrapper prepared (2026-12-09)

The repository now vendors the MTProxyL 1.8.21 installer entrypoint and MIT license at `vendor/mtproxyl/1.8.21/`, pinned to upstream commit `10b789b29a079be295a3bf850660832716a8bb83`. The project wrapper is `scripts/mtproxyl-1.8.21-pinned-wrapper.sh`.

Run `sudo bash scripts/mtproxyl-1.8.21-pinned-wrapper.sh --check` from `/opt/server-deployment` for a read-only preflight. It validates configured WEB/Selfmask/Remnawave SNI names, IPv4 DNS resolution, free port 80 and configured bootstrap port, active Xray listener ownership, missing prior MTProxyL install and the pinned vendored-file Git blob hash. `--check` does not run upstream install or alter firewall/services.

The actual hand-off uses `MTPROXYL_INSTALLER_LOCAL=/opt/server-deployment/scripts/mtproxyl-1.8.21-pinned-wrapper.sh ./install.sh --run --stage mtproxyl`, with the stage's separate confirmation. The wrapper explicitly sets `WEB_LAYOUT=shared`, `FRONT_SERVER=haproxy`, `PROXY_PORT=24443`, and pins the upstream commit. It never opens UFW itself.

Do not run the install stage until the read-only wrapper preflight passes. The pinned upstream Selfmask Let's Encrypt code may add UFW `80/tcp` and `443/tcp`; it does not add an ALLOW rule for 24443. Keep bootstrap exposure source-restricted and make the firewall change separately after install has created the actual listener.

GitHub Actions run [48281040681](https://github.com/brusvv/server-deployment/actions/runs/48281040681) passed both Fast/static and Integration/filesystem jobs on branch HEAD commit `7628244bf457454d7dbf5642dadb7d6d8a96a85a`. The wrapper fixture confirms preflight behavior only; it does not install MTProxyL or alter the target VPS.

### Подтверждение Docker Node state и отсутствия MTProxyL (2026-12-09)

Следующий read-only вывод оператора уточнил предыдущий снимок:

**RemnaNode:**

```text
NAMES       STATUS        PORTS
remnanode   Up 35 hours
/remnanode status=running network_mode=host
21118 s6-svscan
21242 rw-node
1769798 rw-core
```

Интерпретация:
- контейнер `remnanode` работает (`status=running`, `Up 35 hours`);
- `network_mode=host` соответствует ожидаемой eGamesAPI-схеме;
- внутри присутствуют `rw-node` и `rw-core`; вместе с предыдущим `ss` это подтверждает, что Xray runtime активен на `*:443` и `127.0.0.1:1443`;
- `systemctl is-active remnanode → inactive` не является проблемой: в этой схеме RemnaNode — Docker container, а не host systemd service.

**MTProxyL / HAProxy:**

```text
No matching mtproxyl* unit files
No matching MTProxyL / HAProxy Docker container
MISSING: /opt/mtproxyl
MISSING: /opt/mtproxyl-haproxy
MISSING: /opt/mtproxyl-haproxy/sbin/haproxy
MISSING: /opt/mtproxyl/haproxy-custom.cfg
```

Вместе с отсутствием listener `24443` это подтверждает: MTProxyL/HAProxy не установлен в ожидаемой конфигурации. Это не ситуация «служба установлена, но остановлена».

**Решение по этапам:**
- G1 (оба Xray listeners) подтверждён;
- Docker Node runtime проверен; для полного P4 ещё отдельно зафиксировать Node Online в Panel;
- P5 остаётся INCONCLUSIVE: smoke probe не заменяет настоящий VLESS/REALITY handshake;
- G3 / MTProxyL installer пока BLOCKED до проверки локального installer source, порта 80, выбранного свободного bootstrap-порта (обычно 24443), firewall/ACME side effects и recovery baseline.

В `modules/04-mtproxyl.sh` предусмотрен явный confirmation hand-off. Он требует `MTPROXYL_INSTALLER_LOCAL` с абсолютным путём к регулярному non-symlink файлу; перед запуском выполняется `bash -n`, проверяются свободный публичный TCP/80 и свободный bootstrap TCP-порт 1024–65535. Занятый Xray TCP/443 допускается во время bootstrap. `--check` / dry-run только проверяют готовность и не запускают сторонний установщик.

Не выполнять installer, не менять firewall и не переключать публичный `443` только на основании того, что MTProxyL отсутствует. Сначала закрепить и просмотреть точный локальный installer и его побочные эффекты.

**UFW snapshot, предоставленный оператором (2026-12-09; время/часовой пояс не записаны):**

```text
Status: active
Logging: on (low)
Default: deny (incoming), allow (outgoing), deny (routed)
22/tcp       ALLOW IN Anywhere
443/tcp      ALLOW IN Anywhere
2222/tcp     ALLOW IN 172.30.0.0/16
22/tcp (v6)  ALLOW IN Anywhere (v6)
443/tcp (v6) ALLOW IN Anywhere (v6)
```

В текущем snapshot нет UFW ALLOW для TCP/80 и TCP/24443. При `Default: deny (incoming)` входящие HTTP-01/WEB подключения на TCP/80 и внешние подключения к bootstrap TCP/24443 будут блокироваться UFW, если соответствующий путь используется и отдельные разрешающие правила не добавлены. Это не доказывает, что сами TCP-порты свободны: перед изменениями обязательно проверить `ss`. Пока не добавлять firewall rules. Сначала проверить точный installer, определить ACME challenge method, проверить socket ownership и решить, нужно ли ограничить bootstrap-порт адресами тестовых клиентов. Firewall/security group у VPS-провайдера проверяется отдельно.

### Socket availability for MTProxyL bootstrap (2026-12-09)

The operator ran read-only TCP listener checks:

```text
=== TCP/80 ===
(no listener)
=== TCP/24443 ===
(no listener)
=== TCP/443 and 1443 ===
LISTEN 0 4096 127.0.0.1:1443 0.0.0.0:* users:( ("rw-core",pid=1769798,fd=8) )
LISTEN 0 4096 *:443 *:* users:( ("rw-core",pid=1769798,fd=7) )
```

Interpretation:
- TCP/80 is currently unoccupied at the host socket level;
- TCP/24443 is currently unoccupied at the host socket level and can be considered as the provisional bootstrap candidate;
- TCP/443 remains owned by `rw-core` and must stay untouched during bootstrap;
- `127.0.0.1:1443` remains the dedicated Xray loopback backend;
- this socket snapshot does not prove external reachability. The supplied UFW policy has no ALLOW rules for 80 or 24443 and defaults to `deny (incoming)`. Do not conflate 'free to bind' with 'allowed through the firewall'.

No UFW rules were added. Before any MTProxyL installation, confirm the exact installer and ACME challenge mode; then decide the narrowest required exposure for TCP/80 and the bootstrap port. Re-run `ss` immediately before installer hand-off because socket ownership can change.

### Дополнение: аудит pinned MTProxyL installer (2026-12-09)

Проверен upstream `Liafanx/MTProxyL` commit `10b789b29a079be295a3bf850660832716a8bb83`, файл `version` в нём содержит `1.8.21`. В `install.sh` default branch — `main`; при `BRANCH=main` установщик читает текущую `version` с branch URL и выбирает релизный архив. Для воспроизводимой установки Server Deployment должен передавать `MTPROXYL_BRANCH` с immutable commit SHA, а local installer должен быть сохранён из того же SHA.

**Конфликт интерактивного мастера:** `lib/install.sh` автоматически задаёт `WEB_LAYOUT=split`, если режим combined и `PROXY_PORT != 443`. При текущем Xray listener на `*:443` такой split пытается занять `WEB_PUBLIC_PORT=443`. Поэтому до установки требуется one-shot аргумент `--web-layout shared`; иначе bootstrap не соответствует целевой архитектуре. Для встроенного HAProxy нужен `--front haproxy`. `--web-frontend haproxy` — отдельный режим внешнего HAProxy, не использовать в этой схеме.

Аргументы для заранее подготовленного локального wrapper (заменить домены на собственные):

```text
--mode manager --engine binary --proxy-mode combined --port 24443
--web yes --web-layout shared --front haproxy
--selfmask SELFMask.example --selfmask-cert letsencrypt
--web-domain WEB.example
--zapret2 no --syn-limiter off --meko no
```

Wrapper должен экспортировать `MTPROXYL_BRANCH=10b789b29a079be295a3bf850660832716a8bb83` и запускать локальный upstream installer с `-- <arguments>`; в Server Deployment `MTPROXYL_INSTALLER_LOCAL` указывает на wrapper, поскольку `modules/04-mtproxyl.sh` не добавляет аргументы сам.

По pinned `lib/selfmask.sh`, при включённом UFW путь Let's Encrypt для `FRONT_SERVER=haproxy` автоматически выполняет `ufw allow 80/tcp` и `ufw allow 443/tcp`. Для `firewalld` открывает те же порты; fallback `iptables` вставляет ACCEPT для 80/443. Это ожидаемый, но реальный firewall mutation. Итоговый summary MTProxyL отдельно просит оператора открыть `PROXY_PORT`; не предполагать, что bootstrap TCP/24443 будет открыт автоматически. После installer hand-off выполнить повторный firewall audit.

Параметры `--zapret2 no --syn-limiter off --meko no` выбраны для первого прохода, чтобы не применять необязательные MTProxyL network fixes/limiters вместе с ingress bootstrap. Отдельно решать их после прохождения транспортных тестов.

## 2. Портовая карта

### Публичные и связанные с Remnawave порты

| Порт / адрес | Процесс или компонент | Назначение | Примечание |
|---|---|---|---|
| TCP/443 | `rw-core` внутри `remnanode` | Публичный вход Xray / клиентский трафик | В инциденте после включения Node появился listener `*:443` |
| TCP/80 | Зависит от установленного web/ACME flow | HTTP / HTTP-01 | Нужен только если используется соответствующий сценарий |
| TCP/3000 на `127.0.0.1` | Remnawave Panel API | Локальный API для helper-скриптов | Значение по умолчанию `DEFAULT_API_URL` в `lib/remnawave_api.py`; проверьте реальную сетевую конфигурацию |
| TCP/2222 | `rw-node` внутри `remnanode` (`network_mode: host`) | Node API / control plane | В закреплённом eGamesAPI Compose `NODE_PORT=2222`; в текущем аудите listener отображался как `*:2222`. Установщик добавляет UFW allow для `172.30.0.0/16`, но фактические firewall rules нужно проверить отдельно; не открывайте порт всему интернету |

### Остальные значения проекта

Эти значения — defaults из `config/ports.env`, а не обещание, что все сервисы установлены и слушают их на вашем VPS.

| Переменная | Default | Назначение |
|---|---:|---|
| `XRAY_LOOPBACK_HOST:XRAY_LOOPBACK_PORT` | `127.0.0.1:1443` | Loopback backend для HAProxy-adapter |
| `MTPROTO_BACKEND_HOST:MTPROTO_BACKEND_PORT` | `127.0.0.1:15443` | Исторический локальный MTProto backend |
| `WEB_HTTP_HOST:WEB_HTTP_PORT` | `127.0.0.1:15080` | Локальный web HTTP backend |
| `WEB_TLS_HOST:WEB_TLS_PORT` | `127.0.0.1:15444` | Локальный web TLS backend |
| `SELFSTEAL_HOST:SELFSTEAL_PORT` | `127.0.0.1:8444` | Локальный SelfSteal backend |
| `SS_BRIDGE_PORT` | `9999/tcp+udp` | Необязательный Shadowsocks bridge; `SS_BRIDGE_ENABLED=0` по умолчанию |
| `ACME_WEBROOT_HOST:ACME_WEBROOT_PORT` | `127.0.0.1:18080` | Необязательный ACME webroot backend из `config/services.env` |

**Не путайте TCP/443 и loopback TCP/1443.** Порт 1443 — проектный HAProxy → Xray backend default, но он не создаётся автоматически и в текущем чистом eGamesAPI baseline не слушает. Публичный listener `rw-core` находится на `*:443`. Порт 15443 — исторический MTProto backend, а не Shadowsocks bridge.

Чтобы HAProxy мог принять публичный TCP/443, сначала требуется отдельным, поддерживаемым способом изменить Xray listener в Remnawave Node так, чтобы `rw-core` слушал согласованный loopback endpoint (например, `127.0.0.1:1443`). После redeploy Node нужно подтвердить точный bind через `ss` и проверить backend протокольно. Одного значения `XRAY_LOOPBACK_HOST/PORT` в `config/ports.env` недостаточно: это конфигурационная цель адаптера, не перенастройка Xray. До фактического переноса не останавливайте `rw-core` и не запускайте HAProxy на занятом `*:443`.

## 3. Диагностика без изменений

Запускайте команды по порядку. Они читают состояние и не перезапускают сервисы.

### 3.1 Контейнеры

```bash
cd /opt/server-deployment

sudo bash checks/remnawave-container-audit.sh

sudo docker ps -a \
  --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
```

Ожидаемые имена перечислены в разделе 1. Для `remnawave-db`, `remnawave-redis` и `remnawave` container audit отдельно ожидает Docker health `healthy`.

Проверьте сетевые режимы: `remnanode` и `remnawave-nginx` должны быть `host` в исходной схеме eGamesAPI 3.8.4. Пустой столбец `PORTS` у них не является ошибкой. Если сетевые режимы отличаются, ориентируйтесь на фактический Compose и повторно проверьте bind addresses и firewall до применения HAProxy.

### 3.2 Xray и Node

```bash
# Процессы внутри контейнера; не печатаем environment variables.
sudo docker top remnanode -eo pid,comm

# Для найденного host PID можно проверить принадлежность контейнеру:
# замените PID без вывода полного command line.
sudo cat /proc/PID/cgroup

# Последние сообщения Node, отфильтрованные по lifecycle/error-событиям.
sudo docker logs --since 30m remnanode 2>&1 \
  | grep -Ei 'XrayController|XrayService|s6|error|warn|failed' \
  | tail -n 120
```

PID в `/proc/PID/cgroup`, содержащий `docker-<container-id>.scope`, принадлежит соответствующему контейнеру, даже если процесс виден в host `ss` и `ps`. Не публикуйте полный `ps auxww` или `/proc/PID/cmdline`: аргументы `rw-core` могут содержать внутренний URL получения конфига и authentication token. Для диагностики достаточно PID, имени процесса, cgroup и socket list.

Особенно важны сообщения:
- `XrayController ... requested to stop Xray` — Panel/Node control plane запросил остановку Xray;
- `XrayService ... s6: Xray process stopped` — supervisor остановил Xray;
- `Xray ... started` — Xray успешно поднялся.

Не публикуйте полный лог без проверки: в диагностическом выводе сторонних компонентов могут встречаться адреса, UUID и секретные параметры.

### 3.3 Публичный listener и socket

Сначала переснимите firewall и host-network evidence из раздела **«Фактический read-only baseline VPS»**: правила могут измениться независимо от Docker Compose. Не считайте сохранённый снимок текущим без повторной проверки.

```bash
# Кто занимает 80/443 и какие TCP-сокеты слушают на хосте.
sudo ss -lntp | grep -E '(:80|:443)([[:space:]]|$)' || true

# Отдельно — loopback API / HAProxy backends, если они используются.
sudo ss -lntp | grep -E ':(3000|1443|15443|15080|15444|8444|18080)([[:space:]]|$)' || true

# Общий socket Nginx ↔ Node.
sudo stat /dev/shm/nginx.sock
sudo test -S /dev/shm/nginx.sock && echo 'PASS: nginx Unix socket exists' || echo 'FAIL: nginx Unix socket is missing'

# Проверка Nginx внутри его контейнера.
sudo docker exec remnawave-nginx nginx -t
sudo docker exec remnawave-nginx nginx -T 2>/dev/null | grep -F 'listen unix:'
```

В проверенной схеме ожидается listener TCP/443 от `rw-core` и Unix socket `/dev/shm/nginx.sock`. Отсутствие публичного TCP/443 у контейнера `remnawave-nginx` здесь нормально.

### 3.4 Проверка извне

С внешнего клиента:

```bash
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' \
  --connect-timeout 5 --max-time 15 \
  https://YOUR_PANEL_DOMAIN/
```

HTTP-код приложения (например, 200, 301, 302 или 401) сам по себе не является проблемой TCP. Важно, что TLS/TCP соединение устанавливается. Ошибка `Connection refused` обычно означает, что на целевом адресе нет listener или соединение активно отклоняется.

### 3.5 Config Profile `StealConfig`: inbound snapshot (2026-12-08)

Получен redacted read-only срез через Remnawave API. В Panel Config Profile найден один inbound:

| Поле | Значение |
|---|---|
| tag / protocol | `Steal` / `vless` |
| listen / port | `listen` отсутствует / `443` |
| transport / security | `tcp` / `reality` |
| decryption | `none` |
| `streamSettings.sockopt` | отсутствует |
| REALITY `dest` | `/dev/shm/nginx.sock` |
| REALITY `xver` | `1` |
| REALITY `serverNames` | `storage.blockverse.pl` |
| `settings.fallbacks` | отсутствует |

Интерпретация и ограничения:

- В Xray пропущенный `listen` по умолчанию означает `0.0.0.0` (все интерфейсы). Поэтому будущий backend на TCP/1443 должен иметь явный `listen: "127.0.0.1"`; одного переноса порта недостаточно, иначе 1443 также может слушать публичные интерфейсы. См. [Xray InboundObject](https://xtls.github.io/en/config/inbound.html).
- Текущий fallback в этом профиле — REALITY target `dest` с `xver: 1`, а не массив VLESS `settings.fallbacks`. REALITY `xver` отправляет PROXY protocol к target. Текущий target — Unix socket Nginx.
- `sockopt.acceptProxyProtocol` не задан. Если перед Xray появится HAProxy, Xray inbound должен принимать PROXY protocol, а HAProxy должен отправлять его в backend (например, `send-proxy`). При включённом `acceptProxyProtocol: true` Xray ожидает PROXY v1/v2 сразу после установления TCP; соединение без заголовка будет закрыто. Поэтому это поле нельзя включать заранее на публичном inbound, пока клиенты подключаются напрямую. См. [Xray Sockopt](https://xtls.github.io/en/config/transports/sockopt.html) и [HAProxy send-proxy](https://www.haproxy.com/documentation/haproxy-configuration-manual/new/1-8r1/).
- `xver: 1` на REALITY target — отдельный, downstream шаг: Xray формирует PROXY-заголовок для Nginx. Не путать его с приёмом заголовка от HAProxy.
- Nginx listener `/dev/shm/nginx.sock` ранее подтверждён как `ssl proxy_protocol`. Дополнительно нужно проверить `set_real_ip_from` и `real_ip_header proxy_protocol`: приём PROXY protocol и применение адреса к Nginx `$remote_addr` — разные настройки. Xray docs показывают обе директивы в fallback-примере: [Fallback with SNI](https://xtls.github.io/en/document/level-1/fallbacks-with-sni.html).
- Сохранение исходного IP в цепочке HAProxy → Xray → REALITY target не считать подтверждённым только по наличию двух PROXY-настроек. Есть issue-report о потере proxy metadata в downstream VLESS fallback (#5545; это не тот же самый REALITY target path) и отдельный report об IPv6 PROXY address, который Xray прочитал как `0.0.0.0:0` (#5540). На нашем Xray build нужно провести end-to-end тесты IPv4 и IPv6, включая фактический IP, видимый Nginx: [#5545](https://github.com/XTLS/Xray-core/discussions/5545), [#5540](https://github.com/XTLS/Xray-core/issues/5540).
- `clients_count: 0` означает только, что в возвращённом Config Profile объекте список `settings.clients` пуст. Это само по себе не доказывает отсутствие пользователей в Panel или в эффективной конфигурации, которую Node получает от Remnawave; отдельно сверить runtime/effective config, не меняя список пользователей.

**Cutover gate:** будущий Xray listener на `127.0.0.1:1443` должен быть проверен вместе с HAProxy, который отправляет PROXY protocol. Не менять текущий inbound на `acceptProxyProtocol: true` до подготовленного HAProxy listener, согласованного времени cutover и проверенного rollback. Публичный TCP/443 пока остаётся у текущего Xray.

Текущий read-only срез не менял Config Profile, Node, listeners или firewall.

### 3.5.1 Remnawave profile, Node, Host and Squad semantics (reviewed 2026-12-09)

The Remnawave object model adds an important sequencing constraint to the loopback
inbound preparation:

- A Config Profile is a complete Xray configuration. A Node uses one Config Profile
  at a time, but can enable multiple Inbounds from that profile. Add the second
  inbound to the currently active `StealConfig`; do not switch the Node to a
  partial/new profile unless a complete copy of all existing Xray settings has
  been independently reviewed.
- The Node's Core Configuration decides which profile inbounds are active on that
  Node. Keep the existing public `Steal` enabled during bootstrap and enable
  `Steal-Haproxy` alongside it.
- Internal Squads define which inbounds a user's account can access. Enable the
  new loopback inbound in the same squad(s) that currently enable `Steal`, so
  the existing users are provisioned for the new VLESS inbound. Remnawave manages
  VLESS client provisioning; its server-side routing guide notes that it clears
  the `clients` array from the Node config by design. Do not manually paste or
  duplicate user UUIDs into the profile's `settings.clients`.
- A Host is separately bound to exactly one inbound and controls the client-facing
  address/port. Remnawave's Host documentation states that the port normally
  inherits from the selected inbound, but can be overridden for advanced setups.
  During bootstrap, leave existing public Host(s) bound to the original `Steal`
  inbound. Do not create a public Host for `Steal-Haproxy` and do not expose
  `1443` in a subscription.
- After the HAProxy listener is successfully cut over to public `:443`, change
  each public Host that currently points to `Steal` so it points to
  `Steal-Haproxy`; explicitly override its Host port to `443`, because the
  inbound's local listening port is `1443`. Preserve the existing public address,
  Host visibility, SNI and other Advanced Options. Review all Hosts that use the
  old inbound; do not assume there is only one.

This gives the intended two-layer model:

```text
Node runtime:   Steal-Haproxy listens 127.0.0.1:1443
HAProxy public: listens :443 and sends PROXY protocol to 127.0.0.1:1443
Remnawave Host: public address + port 443 -> Steal-Haproxy inbound
Squad access:   same user squads authorize users on the second VLESS inbound
```

Important distinction: adding the inbound to a Squad grants user authorization
for that inbound; the public Host is the separate object that publishes a
client-facing endpoint. While there is no Host referencing the loopback inbound,
it should not appear as a usable public subscription endpoint. Confirm the
actual subscription output during acceptance and before cutover.

Official references reviewed:
- [Config Profiles: full Xray configuration and adding inbounds](https://docs.rw/learn-en/config-profiles/)
- [Nodes: one profile per Node, multiple active inbounds](https://docs.rw/learn-en/nodes/)
- [Internal Squads: user access is controlled separately from Node inbounds](https://docs.rw/learn-en/squads/)
- [Hosts: one inbound per Host, inherited port and override capability](https://docs.rw/learn-en/hosts/)
- [Server-side routing: Remnawave clears the clients array from Node config](https://docs.rw/learn-en/server-routing/)
- [Xray Sockopt: acceptProxyProtocol is inbound-only and requires PROXY v1/v2 immediately after TCP connect](https://xtls.github.io/ru/config/transports/sockopt.html)

### 3.6 Nginx PROXY protocol and real-IP configuration (2026-12-08)

Read-only output from `docker exec remnawave-nginx nginx -T` was filtered for socket listeners, PROXY protocol, real-IP directives and virtual hosts. Findings:

- Four HTTP virtual hosts use `listen unix:/dev/shm/nginx.sock ssl proxy_protocol`: `api.blockverse.pl`, `sync.blockverse.pl`, `storage.blockverse.pl`, and the default server.
- Nginx was built with both `--with-http_realip_module` and `--with-stream_realip_module`.
- The expanded Nginx configuration contained no `set_real_ip_from` and no `real_ip_header` directives.
- In the `sync.blockverse.pl` server block, lines 287–288 explicitly set `X-Real-IP` and `X-Forwarded-For` to `$proxy_protocol_addr`.
- The filtered output did not show equivalent explicit `proxy_set_header` directives in the other three virtual hosts. Their complete `proxy_pass` / header behavior must be checked from the relevant server-block context before drawing a conclusion about application-visible IP.

Interpretation:

- `listen ... proxy_protocol` makes Nginx parse the PROXY header and expose `$proxy_protocol_addr`. The HTTP real-IP module being compiled does not mean it is configured or active.
- Without `set_real_ip_from` and `real_ip_header proxy_protocol`, do not assume `$remote_addr` is rewritten to the client address. An application can still receive the client IP when a specific proxy location explicitly forwards `$proxy_protocol_addr`, as seen in `sync.blockverse.pl`.
- Nginx documents `set_real_ip_from unix:` as the trust declaration for Unix-domain socket peers. This should be evaluated only with the actual intended peer and full trust boundary, not applied blindly. Official references: [HTTP Real-IP module](https://nginx.org/en/docs/http/ngx_http_realip_module.html), [Nginx PROXY protocol guide](https://nginx.org/en/docs/http/ngx_http_realip_module.html), [PROXY protocol configuration guide](https://github.com/nginx/documentation/blob/main/content/nginx/admin-guide/load-balancer/using-proxy-protocol.md).
- The existing Xray REALITY `xver=1` → Unix socket path and Nginx `listen ... proxy_protocol` are structurally compatible, but the IP seen by each upstream application depends on the individual vhost's proxy headers and Nginx real-IP configuration.

No Nginx configuration, Config Profile, Node, listener or firewall state was changed during this inspection.

### 3.8 Provenance and update lifecycle of `/opt/remnawave/nginx.conf` (eGamesAPI 3.8.4)

The repository pins eGamesAPI `3.8.4` to commit `93e6631aae5f7bff28eadfc45faab43150cc22c6` in `modules/02-remnawave.sh`. The live container mounts the host file `/opt/remnawave/nginx.conf` read-only at `/etc/nginx/conf.d/default.conf`, matching the Compose generated by that installer.

Verified in the exact pinned source:

- `src/nginx/install_panel_node.sh` writes the base file inline using `cat > /opt/remnawave/nginx.conf <<EOL` in the Panel + Node installation path. The base config is therefore a generated heredoc in the installer, not a separate Nginx template file copied into the container.
- The same heredoc generates the Panel vhost headers as `X-Real-IP $remote_addr` and `X-Forwarded-For $proxy_add_x_forwarded_for`, while the subscription vhost uses `$proxy_protocol_addr`. This matches the live config snapshot from 2026-12-08.
- A full rerun of that installation path can recreate the base file and overwrite local edits. Do not rerun the initial Panel + Node installer to apply a small Nginx header change.
- The normal Panel upgrade path in `src/modules/manage_panel.sh` copies `nginx.conf` into a private timestamped backup directory alongside `.env` and `docker-compose.yml` before the upgrade. The inspected Panel image-upgrade path does not regenerate the base Nginx file.
- The same management module has a Panel Access helper which changes the `8443` listener in-place, validates with `nginx -t`, reloads/recreates the Nginx service, and restores a backup if validation fails.
- The Xray Checker module appends/removes a marker-wrapped vhost block (`# >>> reverse-xray-checker-status >>>` / closing marker), takes backups, validates Nginx and rolls back on failure. For a Panel + Node host it explicitly selects the shared Unix socket and `$proxy_protocol_addr`.
- The NetBird module also writes marker-managed content to `/opt/remnawave/nginx.conf`. Its implementation deliberately writes through `cat > "$conf"` to preserve the inode of the single-file bind mount; it validates with `nginx -t` and restores the saved copy after failure.
- eGamesAPI's operator docs explicitly instruct administrators to edit `/opt/remnawave/nginx.conf` for domain/API changes, so this host file is the intended live customisation surface. Preserve any eGamesAPI marker blocks and certificate paths.

Important single-file bind-mount caveat:

- The container bind mount follows the host file's inode. A replacement operation such as `sed -i` may create a new inode on the host while the already-mounted container continues to see the old file.
- When a managed helper rewrites this file, the pinned implementation uses a temporary file and then streams its bytes into the existing target (`cat "$tmp" > "$target"`) to preserve the inode. For future changes use a backup + same-inode rewrite, run `docker exec remnawave-nginx nginx -t`, then reload only after validation. Do not edit the container's read-only path.
- Before applying any future patch, inventory the eGamesAPI marker blocks, current file metadata and checksum. Never replace the whole file with a short generic config.

Pinned upstream source references:
- [Panel + Node installer, nginx.conf heredoc](https://github.com/eGamesAPI/remnawave-reverse-proxy/blob/93e6631aae5f7bff28eadfc45faab43150cc22c6/src/nginx/install_panel_node.sh#L260-L520)
- [Panel upgrade backup and Panel Access in-place rewrite](https://github.com/eGamesAPI/remnawave-reverse-proxy/blob/93e6631aae5f7bff28eadfc45faab43150cc22c6/src/modules/manage_panel.sh#L446-L465)
- [Xray Checker managed Nginx vhost](https://github.com/eGamesAPI/remnawave-reverse-proxy/blob/93e6631aae5f7bff28eadfc45faab43150cc22c6/src/modules/xray_checker.sh#L410-L500)
- [NetBird marker-managed Nginx listener](https://github.com/eGamesAPI/remnawave-reverse-proxy/blob/93e6631aae5f7bff28eadfc45faab43150cc22c6/src/modules/netbird.sh#L2496-L2635)
- [eGamesAPI guide for manual nginx.conf changes](https://github.com/eGamesAPI/remnawave-reverse-proxy/blob/93e6631aae5f7bff28eadfc45faab43150cc22c6/docs/src/content/docs/ru/configuration/how-to-replace-a-domain.mdx#L165-L216)

No Nginx file, container, Config Profile or server state was changed during source inspection.

### 3.7 Nginx vhost forwarding and Unix socket permissions (2026-12-08)

A fuller read-only `nginx -T` inspection showed the relevant upstream behavior:

| Virtual host | Upstream behavior / client-IP header |
|---|---|
| `api.blockverse.pl` | `proxy_pass http://remnawave`; `X-Real-IP $remote_addr`; `X-Forwarded-For $proxy_add_x_forwarded_for` |
| `sync.blockverse.pl` | `proxy_pass http://json`; `X-Real-IP $proxy_protocol_addr`; `X-Forwarded-For $proxy_protocol_addr` |
| `storage.blockverse.pl` | No `proxy_pass` was present in the captured vhost excerpt; no upstream client-IP forwarding was evidenced |
| default `server_name _` | `ssl_reject_handshake on`; returns 444 |

The shared socket metadata on the host was:

```text
mode=666 owner=root group=root type=socket path=/dev/shm/nginx.sock
```

Interpretation:

- Nginx's PROXY listener exposes the source address in `$proxy_protocol_addr`. The HTTP real-IP module only changes `$remote_addr` when explicitly configured with `set_real_ip_from` and `real_ip_header proxy_protocol`; merely compiling the module or setting `listen ... proxy_protocol` does not configure this rewrite. Official reference: [ngx_http_realip_module](https://nginx.org/en/docs/http/ngx_http_realip_module.html).
- Therefore `api.blockverse.pl` currently does not explicitly pass the PROXY-derived address: its configured `X-Real-IP` uses `$remote_addr`, and its `X-Forwarded-For` appends that same variable to any incoming XFF. Since no real-IP rewrite directives were found, the config does not establish that either header contains the original client address.
- `sync.blockverse.pl` explicitly passes `$proxy_protocol_addr`, so its upstream headers use the address parsed from the PROXY preamble without depending on `$remote_addr` rewriting.
- Do not globally add `set_real_ip_from unix:` just to repair API headers. Nginx defines `unix:` as trusting **all** UNIX-domain sockets, not only `/dev/shm/nginx.sock`. The observed socket has mode `0666`, making it potentially connectable by any local process that can see the path and is permitted by the surrounding mount/namespace boundary. A local peer able to connect could provide a forged PROXY header. Verify the actual trust boundary and restrict socket access before considering global Unix-socket trust.
- A narrower candidate is to use `$proxy_protocol_addr` explicitly in the intended upstream headers for the affected vhost, matching the established `sync` pattern. This is a design candidate only; do not edit the generated eGamesAPI Nginx configuration by hand without identifying its source/template and update lifecycle.
- The captured output does not show what IP the Remnawave backend actually logs or trusts. A backend-side controlled probe/log check is still required to confirm runtime behavior. No request was made to change headers or permissions.

No Nginx configuration, socket permissions, Config Profile, Node, listeners or firewall state were changed during this inspection.

## 4. Если Panel показывает Node disabled, а Xray остановлен

### Наблюдавшийся сценарий

В разобранном инциденте Node API log содержал успешный запрос:

```text
POST /api/nodes/<NODE_UUID>/actions/disable ... 200
```

Сразу после него Node записала:

```text
[XrayController] Remnawave requested to stop Xray.
[XrayService] s6: Xray process stopped.
```

При read-only проверке состояния Node было `isDisabled=true`, `isConnected=false`, `xrayUptime=0`. Перезапуск Docker-контейнера сам по себе не снял флаг `isDisabled`: состояние отключения хранится на стороне Panel. Восстановление произошло после штатного Node action `enable`; затем Xray запустился и появился listener TCP/443.

Лог доказывает, что запрос на disable пришёл в API, но сам по себе не доказывает, какой пользователь или процесс инициировал действие. Для атрибуции нужны audit/access logs Panel и история действий.

### Безопасное включение Node через Panel API

1. В Panel откройте **Nodes**, найдите нужную Node и скопируйте именно её UUID (не UUID Config Profile).
2. Получите временный access token администратора штатным входом в Panel. Не используйте для этого сохранённый least-privilege Config Profiles token: он предназначен для Config Profile API, а не управления Node.
3. С хоста Panel можно вызвать официальный action endpoint. Подставьте адрес локального API и UUID нужной Node. Команда ниже читает токен без отображения и не сохраняет его в файл:

```bash
set +x
PANEL_API='http://127.0.0.1:3000'
NODE_UUID='PUT_NODE_UUID_HERE'
read -rsp 'Temporary Panel access token: ' PANEL_TOKEN
printf '\n'

curl --fail-with-body --silent --show-error \
  -X POST "${PANEL_API}/api/nodes/${NODE_UUID}/actions/enable" \
  -H "Authorization: Bearer ${PANEL_TOKEN}" \
  -H 'X-Forwarded-For: 127.0.0.1' \
  -H 'X-Forwarded-Proto: https' \
  -H 'X-Remnawave-Client-Type: browser'

unset PANEL_TOKEN
```

Если ваш локальный API использует другой адрес, замените `PANEL_API`. Не включайте shell tracing (`set -x`) и не вставляйте токен в URL или командную строку. Endpoint Node enable в Remnawave — `POST /api/nodes/{uuid}/actions/enable`; для него необходимы полномочия управления Node.

### После enable обязательно проверьте результат

```bash
# 1. Xray process появился внутри Node.
sudo docker top remnanode -eo pid,comm | grep -E 'rw-core|s6'

# 2. На хосте появился публичный listener.
sudo ss -lntp | grep -E ':443([[:space:]]|$)' || true

# 3. Socket Nginx существует и доступен.
sudo test -S /dev/shm/nginx.sock && echo 'PASS' || echo 'FAIL'

# 4. Panel domain отвечает снаружи.
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' \
  --connect-timeout 5 --max-time 15 https://YOUR_PANEL_DOMAIN/
```

Состояния `isConnected` и `xrayUptime` могут обновляться не мгновенно после action. Не оценивайте восстановление только по одному мгновенному ответу API: сопоставьте состояние Node, процесс `rw-core`, listener 443 и реальную проверку домена.

Если Node уже enabled, но Xray не поднялся, сначала читайте логи `remnanode` и проверяйте конфигурацию/socket. Не удаляйте контейнеры, volumes или базу Panel и не меняйте Nginx listen без отдельной причины.

## 5. Server Xray Guard: IPv4 и IPv6 DNS preflight

Server Xray Guard проверяет DNS-ответы 16 ALLOW apex-доменов до создания backup и до PATCH Config Profile. Поэтому ошибка DNS preflight означает, что конкретный APPLY не дошёл до изменения Config Profile.

Если apex-домен возвращает `EAI_NODATA` / не имеет A и AAAA, это предупреждение, а не блокировка. ALLOW создаётся как Xray `domain:` suffix-правило: оно может совпасть с поддоменом, даже когда сам apex не имеет IP-адреса. Preflight фиксирует такие имена в `apex_without_addresses` и продолжает проверку остальных доменов.

`EAI_NONAME` (`Name or service not known`) учитывается отдельно как `apex_not_found`: системный резолвер не распознал имя ALLOW apex. Это предупреждение, а не причина отменять весь APPLY, но оно отмечает потенциально устаревшее или несуществующее ручное исключение, которое следует проверить. Не смешивайте этот статус с `EAI_NODATA`: первый означает, что имя не найдено, второй — что у найденного имени нет адресных A/AAAA-ответов. Таймауты, временные ошибки, SERVFAIL и остальные ошибки резолвера остаются блокирующими.

Это не означает, что поддомены уже проверены: 16 apex-имен — только контрольные точки, поддомены перечисляются отдельно лишь при фактическом использовании.

### Отдельная диагностика ручных ALLOW

Для проверки всех 16 записей из `allow_domains` без выбора Config Profile и без обращения к Remnawave Panel используйте:

```bash
cd /opt/server-deployment
sudo python3 lib/routing/server_guard.py allowlist-status
```

Команда работает только на чтение: загружает ручной список, проверяет A/AAAA apex-имён и сравнивает полученные адреса с IPv4 `ru.zone` и, при наличии, IPv6 `ru6.zone`. Она не изменяет Config Profile, nftables или исходный список.

В каждой строке `manual_allow_diagnostics` отдельно показаны:
- `routing.priority = 1`, `outbound_tag = DIRECT`, `matcher = domain suffix` — место ручного ALLOW в **генерируемой политике** Server Guard;
- `dns.status = RESOLVES`, `NO_ADDRESS` или `NAME_NOT_FOUND` — независимый результат проверки apex-имени;
- `ru_zone.status = OVERLAP`, `NO_OVERLAP` или `NOT_CHECKED` — результат проверки IP по RU-zone.

`NAME_NOT_FOUND` не выключает и не переставляет ручное исключение: оно остаётся в исходном `allow_domains`, а при генерации ALLOW всё равно ставится первым правилом `routing.rules[0]` с `DIRECT`. При этом отчёт `allowlist-status` **не проверяет фактически установленный Config Profile** (`live_profile_verified = false`). Для сравнения ожидаемой конфигурации с выбранным профилем используйте обычный `preview` / `Preview Xray Server Guard` в меню. Временные ошибки DNS по-прежнему прерывают диагностику, а не маскируются как отсутствие домена.

В меню путь: **Управление сервером → Маршрутизация и защита → Защита сервера → Xray Server Guard → Статус ручных ALLOW**.

### Разделение источников

- `/etc/nftables.d/ru.zone` — текущий IPv4 RU-zone. Он используется Xray Guard для A-записей и nftables Guard.
- `/etc/nftables.d/ru6.zone` — отдельный IPv6 RU-prefix файл. Он используется Server Xray Guard для AAAA-записей. Не добавляйте IPv6 CIDR в IPv4 `ru.zone`.
- nftables Guard остаётся IPv4-only: он не начинает фильтровать IPv6 только оттого, что появился `ru6.zone`.

В Server Guard добавлен аргумент `--ru-zone-ipv6` (default `/etc/nftables.d/ru6.zone`) и переменная окружения `SD_RU_IPV6_ZONE_FILE`. Если у ALLOW-домена есть AAAA, а IPv6-файл отсутствует или некорректен, preflight останавливается. Если файл есть, IPv6 адреса проверяются по IPv6 CIDR отдельно от IPv4.

**Ручные ALLOW-исключения имеют приоритет.** Если A/AAAA-ответ ALLOW-домена попадает в RU-zone, Server Guard теперь не блокирует APPLY, а выводит предупреждение с доменом, адресом и совпавшей сетью. Это ожидаемо для явного исключения вроде `googlevideo.ru`: правило `domain:googlevideo.ru → DIRECT` стоит выше `geoip:ru → BLOCK`. Остальные домены по-прежнему подпадают под RU BLOCK.

### Источник IPv6-префиксов и его ограничения

Для начального источника используется [ipverse/geo-ip-blocks — Russia IPv6 prefixes](https://raw.githubusercontent.com/ipverse/geo-ip-blocks/master/country/ru/ru-ipv6.txt). Проект публикует ежедневно обновляемые IPv4/IPv6-префиксы на основе регистрации сетей. Сам автор отдельно предупреждает, что страна регистрации оператора не всегда совпадает с фактическим местом выхода трафика. Поэтому это классификационный список, а не абсолютная гарантия геолокации или поведения anycast/CDN. Для строгих требований используйте согласованный с вашей политикой коммерческий GeoIP/BGP источник и фиксируйте его версию.

### Установить / обновить IPv6-файл

Основной способ обновления — раздел **Routing & Protection → Source Auto-Update** в меню Server Deployment. Команды **Run now**, ежедневное и еженедельное расписание теперь загружают и проверяют обе базы: `ru.zone` (IPv4) и `ru6.zone` (IPv6). Обе базы входят в одну локальную транзакцию подготовки, backup и rollback; при ошибке проверки активные файлы остаются нетронутыми. Это не меняет Remnawave Config Profile и не применяет nftables.

Состояние IPv6-базы, её SHA-256 и количество префиксов отображаются в команде `source_auto_update.py status`. Последний отчёт содержит хеши и источник обеих баз.

Ручная установка ниже остаётся аварийным/первоначальным способом, если Source Auto-Update ещё не установлен или нужно восстановить файл отдельно. После обновления репозитория до версии с `load_ru_ipv6_zone`:

```bash
cd /opt/server-deployment

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT

curl -fsSL --retry 3 \
  'https://raw.githubusercontent.com/ipverse/geo-ip-blocks/master/country/ru/ru-ipv6.txt' \
  -o "$tmp"

# Строгая локальная проверка: CIDR, только IPv6, минимальное число записей,
# SHA-256 и сводка. До успешной проверки системный файл не заменяется.
sudo env PYTHONPATH=/opt/server-deployment/lib python3 - "$tmp" <<'PY'
import sys
from routing.server_guard import load_ru_ipv6_zone

zone = load_ru_ipv6_zone(sys.argv[1])
print(f"IPv6 RU-zone: {zone.raw_record_count} records / "
      f"{zone.unique_network_count} unique")
print(f"SHA-256: {zone.sha256}")
PY

sudo install -o root -g root -m 0644 "$tmp" /etc/nftables.d/ru6.zone
```

Если проверка завершилась ошибкой, не устанавливайте файл и не отключайте DNS preflight. Сначала выясните, изменился ли формат или состав источника.

### Preview и APPLY

```bash
cd /opt/server-deployment

sudo python3 lib/routing/server_guard.py preview \
  --profile-name 'EXACT_CONFIG_PROFILE_NAME'

sudo python3 lib/routing/server_guard.py apply \
  --profile-name 'EXACT_CONFIG_PROFILE_NAME'
```

При нестандартном пути укажите `--ru-zone-ipv6 /path/to/ru6.zone` в обеих командах. Preview должен показать число IPv4/IPv6 адресов, SHA-256 обеих zone-баз и итог DNS preflight. После проверки diff и выбранного профиля команда apply запросит ввод `APPLY`.

После успешного изменения Config Profile целевую RemnaNode/Xray необходимо штатно redeploy/restart из Panel. Не путайте этот шаг с enable/disable Node: обновление Config Profile само по себе не должно отключать Node.

## 6. Команды Server Guard для резервных копий и отката

Команды выполняются из корня репозитория и не заменяют независимый snapshot VPS.

```bash
cd /opt/server-deployment

# Прочитать состояние выбранного Config Profile.
sudo python3 lib/routing/server_guard.py inspect \
  --profile-name 'EXACT_CONFIG_PROFILE_NAME'

# Список backup после успешного Guard APPLY.
sudo python3 lib/routing/server_guard.py list-backups \
  --profile-name 'EXACT_CONFIG_PROFILE_NAME'

# Предпросмотр восстановления из выбранной резервной копии.
sudo python3 lib/routing/server_guard.py rollback-preview \
  --profile-name 'EXACT_CONFIG_PROFILE_NAME' \
  --backup 'BACKUP_FILENAME.json'

# Интерактивный откат: покажет preview и потребует ввести ROLLBACK.
sudo python3 lib/routing/server_guard.py rollback \
  --profile-name 'EXACT_CONFIG_PROFILE_NAME' \
  --backup 'BACKUP_FILENAME.json'
```

Rollback восстанавливает полный сохранённый Config Profile. Он проверяет, что текущая конфигурация соответствует ожидаемому post-Guard checksum, и не перезаписывает более поздние изменения. Перед PATCH создаётся recovery backup текущей конфигурации.

## 7. Что отправлять на разбор

Для первичной диагностики обычно достаточно:
- результата `checks/remnawave-container-audit.sh`;
- `docker ps` только с именами/статусами/портами;
- отфильтрованных строк `remnanode` вокруг ошибки или действия;
- вывода `ss -lntp` для 80/443;
- наличия Unix socket (без его содержимого);
- read-only Node status: `isDisabled`, `isConnected`, `xrayUptime`.

Перед отправкой удалите access tokens, JWT, API keys, Reality private keys, subscription UUID, пользовательские UUID и приватные адреса, если они не нужны для конкретного анализа. Не прикладывайте содержимое environment variables, `.env` и полные секретные конфиги.
