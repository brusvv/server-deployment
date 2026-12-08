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

## 2. Портовая карта

### Публичные и связанные с Remnawave порты

| Порт / адрес | Процесс или компонент | Назначение | Примечание |
|---|---|---|---|
| TCP/443 | `rw-core` внутри `remnanode` | Публичный вход Xray / клиентский трафик | В инциденте после включения Node появился listener `*:443` |
| TCP/80 | Зависит от установленного web/ACME flow | HTTP / HTTP-01 | Нужен только если используется соответствующий сценарий |
| TCP/3000 на `127.0.0.1` | Remnawave Panel API | Локальный API для helper-скриптов | Значение по умолчанию `DEFAULT_API_URL` в `lib/remnawave_api.py`; проверьте реальную сетевую конфигурацию |
| Node control port | `remnanode` | Внутренние запросы Panel → Node | В eGamesAPI-помощниках встречается default TCP/2222; фактическое значение смотрите в Node settings/compose. Не открывайте всему интернету |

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

**Не путайте TCP/443 и loopback TCP/1443.** Порт 1443 — проектный HAProxy → Xray backend default. Публичный listener проверенной RemnaNode находился на 443. Порт 15443 — MTProto backend, а не Shadowsocks bridge.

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

### 3.2 Xray и Node

```bash
# Процессы внутри контейнера; не печатаем environment variables.
sudo docker top remnanode -eo pid,comm

# Последние сообщения Node, отфильтрованные по lifecycle/error-событиям.
sudo docker logs --since 30m remnanode 2>&1 \
  | grep -Ei 'XrayController|XrayService|s6|error|warn|failed' \
  | tail -n 120
```

Особенно важны сообщения:
- `XrayController ... requested to stop Xray` — Panel/Node control plane запросил остановку Xray;
- `XrayService ... s6: Xray process stopped` — supervisor остановил Xray;
- `Xray ... started` — Xray успешно поднялся.

Не публикуйте полный лог без проверки: в диагностическом выводе сторонних компонентов могут встречаться адреса, UUID и секретные параметры.

### 3.3 Публичный listener и socket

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
