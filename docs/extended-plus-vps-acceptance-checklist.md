# Extended+ — установка и приёмочный чек-лист тестового VPS

> Актуально для ветки `feature/installer-menu-routing-protection`. Это отдельный профиль **Foreign Single**: Panel + локальная Node + Client Whitelist + Xray Server RU Guard + host-wide nftables RU Guard. Это не сценарий VPS A / RU Entry и не сценарий VPS B / Cascade Exit.

## 0. Важные ограничения и подготовка

- Первую проверку выполняйте на **отдельном чистом Debian/Ubuntu VPS**, не на рабочем узле. Установщик не переустанавливает ОС и не очищает старую Remnawave-инсталляцию.
- Сделайте независимый snapshot VPS у провайдера. Проектный backup не заменяет snapshot и не является гарантированным backup Docker volumes / базы Panel.
- Для Extended+ eGamesAPI устанавливает Panel + Node в комбинированном режиме. Upstream eGamesAPI не рекомендует этот combined mode для production; это отдельный риск, который нужно учитывать при решении о боевом развёртывании.
- У Xray Guard область действия — весь выбранный Config Profile и весь трафик, который его использует, а не один inbound.
- nftables Guard действует на весь хост: IPv4 OUTPUT и FORWARD для новых соединений. IPv6 этим guard не фильтруется.
- Три применения Routing & Protection независимы. Если второй или третий APPLY не прошёл, ранее применённые компоненты не откатываются автоматически одной общей транзакцией.
- Не включайте MTProxyL, HAProxy или WARP/MASQUE ради проверки Extended+. Эти компоненты optional и для базового acceptance не требуются.

## 1. Установить репозиторий

Команды выполняются на тестовом VPS. Сначала установите Git, затем явно клонируйте нужную ветку — bootstrap по умолчанию использует `main`.

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates git

sudo git clone --filter=blob:none --no-checkout --depth 1 --single-branch \
  --branch feature/installer-menu-routing-protection \
  https://github.com/brusvv/server-deployment.git \
  /opt/server-deployment

sudo git -C /opt/server-deployment sparse-checkout init --no-cone
sudo git -C /opt/server-deployment sparse-checkout set --no-cone '/*' '!*.md' '!/docs/'
sudo git -C /opt/server-deployment checkout --quiet
cd /opt/server-deployment
```

На сервере остаются исполняемые исходники и конфигурация, но не Markdown-файлы и не каталог `docs/`. Параметр `--filter=blob:none` не загружает содержимое исключённых Markdown-файлов.

Для уже существующего полного clone выполните один раз. Markdown-файлы исчезнут из рабочей копии, а будущие fetch смогут пропускать их blob-содержимое:

```bash
sudo git -C /opt/server-deployment config extensions.partialClone origin
sudo git -C /opt/server-deployment config remote.origin.promisor true
sudo git -C /opt/server-deployment config remote.origin.partialclonefilter blob:none
sudo git -C /opt/server-deployment sparse-checkout init --no-cone
sudo git -C /opt/server-deployment sparse-checkout set --no-cone '/*' '!*.md' '!/docs/'
```

Будущие обновления можно получать через filtered remote `origin`:

```bash
sudo git -C /opt/server-deployment fetch --filter=blob:none origin feature/installer-menu-routing-protection
sudo git -C /opt/server-deployment merge --ff-only FETCH_HEAD
```

Уже скачанный полный clone сохраняет старые Markdown Git-объекты внутри `.git`: sparse checkout удалит их копии из рабочей директории, но не отменит первоначальную загрузку и не уменьшит старый pack-файл. Чтобы не скачивать их изначально, нужен новый filtered clone.

Проверьте, что загружена именно нужная ветка и рабочее дерево чистое:

```bash
sudo git -C /opt/server-deployment remote -v
sudo git -C /opt/server-deployment branch --show-current
sudo git -C /opt/server-deployment log -1 --oneline
sudo git -C /opt/server-deployment status --short
sudo git -C /opt/server-deployment diff --check
```

Ожидаемая ветка:

```text
feature/installer-menu-routing-protection
```

Подготовьте домены:

```bash
sudo cp config/domains.env.example config/domains.env
sudo chown root:root config/domains.env
sudo chmod 0600 config/domains.env
sudoedit config/domains.env
```

Заполните реальные домены, которыми вы управляете. Для примера — четыре разных имени, указывающих A-записями на IP тестового VPS:

```bash
PANEL_DOMAIN="panel.example.net"
SUBSCRIPTION_DOMAIN="sub.example.net"
SELFSTEAL_DOMAIN="node.example.net"
WEB_DOMAIN="web.example.net"
```

Замените `example.net` на свои домены. Не оставляйте example-домены. Добавляйте AAAA-записи только при реально настроенном и доступном IPv6. `WEB_DOMAIN` обязателен для preflight; остальные три значения нужны последующим стадиям eGamesAPI.

### Если домены уже сохранены или их нужно изменить до установки

Все исходные домены установщика хранятся в одном файле репозитория:

```bash
/opt/server-deployment/config/domains.env
```

Установщик читает этот файл при загрузке конфигурации. Поэтому редактировать домены нужно **до** запуска `sudo ./install.sh` (включая `--check`), а не в файлах eGamesAPI или Remnawave вручную.

Откройте сохранённый файл:

```bash
cd /opt/server-deployment
sudo ls -l config/domains.env
sudoedit config/domains.env
```

Изменяйте значения непосредственно в существующих строках, сохраняя имена переменных и формат `KEY="value"`. Основные поля:

```bash
PANEL_DOMAIN="panel.YOUR_DOMAIN"
SUBSCRIPTION_DOMAIN="sub.YOUR_DOMAIN"
SELFSTEAL_DOMAIN="node.YOUR_DOMAIN"
WEB_DOMAIN="web.YOUR_DOMAIN"
```

Дополнительные поля необязательны:

```bash
# Дополнительные SNI-имена, направляемые HAProxy на Xray.
# Не дублируйте PANEL_DOMAIN, SUBSCRIPTION_DOMAIN, SELFSTEAL_DOMAIN или WEB_DOMAIN.
REMNAWAVE_SNI_DOMAINS="sni1.YOUR_DOMAIN,sni2.YOUR_DOMAIN"

# Пустое значение — не менять политику HTTP redirect.
# "all" — перенаправлять все HTTP Host на HTTPS.
# Либо перечислите конкретные домены через запятую.
HTTP_REDIRECT_DOMAINS=""
```

После редактирования проверьте, что файл читается как shell-конфигурация, содержит обязательный WEB_DOMAIN и имеет закрытые права:

```bash
sudo bash -n config/domains.env
sudo grep -nE '^(PANEL_DOMAIN|SUBSCRIPTION_DOMAIN|SELFSTEAL_DOMAIN|WEB_DOMAIN|REMNAWAVE_SNI_DOMAINS|HTTP_REDIRECT_DOMAINS)=' config/domains.env
sudo chown root:root config/domains.env
sudo chmod 0600 config/domains.env
```

Команда `grep` показывает доменные имена. Не используйте её для файлов с секретами; в `domains.env` секретов быть не должно.

Если файл содержит старые или ошибочные значения, не создавайте второй файл и не редактируйте `domains.env.example`: исправьте именно `config/domains.env`. Шаблон `domains.env.example` нужен только для первоначального создания файла.

Проверьте DNS уже для новых доменов:

```bash
for d in "panel.YOUR_DOMAIN" "sub.YOUR_DOMAIN" "node.YOUR_DOMAIN" "web.YOUR_DOMAIN"; do
  echo "===== $d ====="
  getent ahosts "$d" || true
done
```

Замените примеры на реальные FQDN. Все обязательные имена должны разрешаться в ожидаемый публичный IP этого VPS. Если меняете домен после того, как Panel/eGamesAPI уже установлены, изменение `domains.env` само по себе **не** переименовывает существующие URL, сертификаты, reverse proxy или ссылки подписок; это отдельная миграция, не часть предварительной настройки.


## 2. Проверки репозитория до установки

Установите инструменты для полного локального CI-набора:

```bash
sudo apt-get install -y shellcheck python3-yaml
```

Запустите тесты от обычного пользователя из каталога репозитория:

```bash
cd /opt/server-deployment
sudo bash tests/ci-fast.sh
sudo bash tests/ci-integration.sh
```

Оба набора должны завершиться строкой об успешном прохождении. Первый проверяет ShellCheck, Bash-синтаксис, компиляцию Python и быстрые регрессии. Второй запускает интеграционные и filesystem-тесты в локальных тестовых окружениях.

Проверьте конфигурацию и доступность портов:

```bash
sudo ./install.sh --help
sudo ./install.sh --check
sudo ss -lntup
```

На preflight не должно быть ошибок доменов, DNS, неподдерживаемой ОС или занятых обязательных портов. Не освобождайте порт вслепую: сначала установите, какой сервис его слушает.

Перед установкой сохраните текущий nftables ruleset, чтобы после применения можно было сравнить изменения:

```bash
sudo sh -c 'nft -s list ruleset > /root/nftables-before-extended-plus.txt'
sudo chmod 0600 /root/nftables-before-extended-plus.txt
```

## 3. Запустить Extended+

Откройте интерактивный установщик:

```bash
cd /opt/server-deployment
sudo ./install.sh
```

Выберите:

1. Язык интерфейса.
2. **Install**.
3. **Extended+ — защита и whitelist** (пункт 3).
4. Посмотрите список стадий и подтвердите запуск пунктом 1.

До подтверждения профиль показывает стадии:

```text
preflight
backup
system
remnawave
api
adapter
mtproxyl        # optional
haproxy         # optional
validate
routing-protection
warp-masque     # optional
```

Во время установки:

- На System подтвердите установку базовых пакетов.
- В eGamesAPI для этого однохостового профиля выберите **1 → 1**: Install Remnawave Components → Install panel and node on one server. Подтвердите установку после изучения предупреждения о combined Panel + Node.
- Дождитесь post-install audit контейнеров и Nginx hardening.
- На API-стадии Extended+ создайте/проверьте три отдельных least-privilege token через один Panel administrator sign-in: Config Profiles, Subscription Templates и Client Host Inspector. Третий token имеет только read-only scope `hosts:list` и нужен для проверки Host, назначенного Xray Subscription Template.
- Если часть token уже настроена и проходит проверку, установщик переиспользует их. При отсутствии одного или нескольких token потребуется один ввод логина и пароля администратора; пароль не сохраняется.
- MTProxyL, HAProxy и WARP/MASQUE на первом acceptance пропустите, если их установка отдельно не запланирована.
- На Routing & Protection подтвердите понимание host-wide области действия nftables.
- Дождитесь списка Config Profiles, полученного из локального Remnawave Panel API. Выберите номер профиля, активного на RemnaNode этого VPS, и подтвердите выбор вводом `YES`. Не выбирайте профиль, принадлежащий только другому VPS.
- В профиле **Foreign Single** установщик не требует outbound до VPS-A: это не каскадная схема. Server RU Guard проверяет `DIRECT`/`BLOCK` и добавляет свои RU-правила, сохраняя остальную маршрутизацию профиля.
- Опциональная команда `select-vps-a` и флаг `--require-vps-a` предназначены только для отдельной cascade-топологии; не используйте их для обычного single-server acceptance.
- Изучите preview всех трёх компонентов до применения.
- Для каждого из трёх компонентов отдельно введите `APPLY` только после проверки preview.
- Для первого теста автообновление источников в конце лучше оставить выключенным (`N`). Его проверим отдельно после базовой приёмки.

Если обязательная стадия завершилась ошибкой, остановитесь и устраните её перед повторным запуском. Не запускайте повторно весь профиль вслепую, особенно после частичного успешного APPLY.

## 4. Приёмка Panel, контейнеров и API

Проверка контейнеров и health:

```bash
cd /opt/server-deployment
sudo bash checks/remnawave-container-audit.sh
```

Должны быть запущены контейнеры:

- `remnawave-db`
- `remnawave-redis`
- `remnawave`
- `remnawave-nginx`
- `remnawave-subscription-page`
- `remnanode`

Для БД, Redis и Panel audit ожидает Docker health status `healthy`.

Проверка Nginx:

```bash
sudo bash checks/remnawave-nginx-hardening.sh --check
sudo docker exec remnawave-nginx nginx -t
```

Статус API tokens — команды не выводят сами секреты:

```bash
sudo python3 lib/remnawave_api.py status
sudo python3 lib/remnawave_api.py status-client-whitelist
sudo python3 lib/remnawave_api.py list-config-profiles
```

Повторная пакетная настройка Extended+ из интерактивного терминала (если API-стадия ранее не завершилась):

```bash
sudo python3 lib/remnawave_api.py configure-extended-plus
```

Команда переиспользует валидные token, при необходимости запрашивает один admin sign-in и создаёт недостающие token отдельно. Административный пароль и короткоживущий JWT не сохраняются.

Ожидается, что оба token store настроены. Пути хранения по умолчанию:

- `/var/lib/server-deployment/remnawave/api.json`
- `/var/lib/server-deployment/remnawave/client-whitelist-api.json`

Проверьте только владельца и права, не выводя содержимое файлов:

```bash
sudo stat -c '%a %U:%G %n' \\
  /var/lib/server-deployment/remnawave \\
  /var/lib/server-deployment/remnawave/api.json \\
  /var/lib/server-deployment/remnawave/client-whitelist-api.json
```

Ожидаемые права каталога и файлов — `700` и `600`.

Дополнительно:

```bash
sudo docker ps --format 'table {{.Names}}\\t{{.Status}}\\t{{.Image}}'
sudo docker logs --tail 100 remnawave
sudo docker logs --tail 100 remnanode
```

В логах не должно быть постоянных рестартов, ошибок подключения к Panel или ошибок загрузки конфигурации.

## 5. Приёмка Routing & Protection

Базовый статус и активный provider:

```bash
sudo python3 lib/routing/protection_manager.py status --ru-zone /etc/nftables.d/ru.zone
sudo python3 lib/routing/protection_manager.py source-provider-show
sudo python3 lib/routing/protection_manager.py sources-show
```

Проверьте, что ru.zone и generated Client Whitelist существуют и не пустые:

```bash
sudo test -s /etc/nftables.d/ru.zone
sudo test -s /var/lib/server-deployment/routing/generated/client-whitelist.txt
sudo test -s /var/lib/server-deployment/routing/generated/client-whitelist.txt.manifest.json
sudo sha256sum \\
  /etc/nftables.d/ru.zone \\
  /var/lib/server-deployment/routing/generated/client-whitelist.txt \\
  /var/lib/server-deployment/routing/generated/client-whitelist.txt.manifest.json
```

Read-only диагностика двух разных Xray-конфигураций и preview компонентов:

```bash
# Client Subscription Template: direct/block, proxy tag и Remnawave Host binding
sudo python3 lib/routing/whitelist/api.py inspect-client-xray

# Server Node Config Profile: DIRECT/BLOCK и реальные серверные outbound-кандидаты
sudo python3 lib/routing/server_guard.py inspect --profile-name "ИМЯ_ВАШЕГО_CONFIG_PROFILE"

# Только для cascade-схемы: выбрать upstream outbound до VPS-A
# Для Foreign Single эта команда не нужна
sudo python3 lib/routing/server_guard.py select-vps-a --profile-name "ИМЯ_ВАШЕГО_CONFIG_PROFILE"

# Preview всех трёх компонентов
sudo python3 lib/routing/protection_manager.py client-templates-preview
sudo python3 lib/routing/server_guard.py preview --profile-name "ИМЯ_ВАШЕГО_CONFIG_PROFILE"
sudo python3 lib/routing/nft_guard.py preview --ru-zone /etc/nftables.d/ru.zone
```

Вместо `ИМЯ_ВАШЕГО_CONFIG_PROFILE` укажите точное имя из Panel. Клиентский Subscription Template и серверный Config Profile не взаимозаменяемы: у клиента используются `direct`/`block` и `proxy` в подписке; на сервере — `DIRECT`/`BLOCK` и его собственные правила маршрутизации. Отсутствие `proxy` в сохранённом клиентском шаблоне допустимо, если Panel добавляет outbound из назначенного Host через `remnawave.addVirtualHostAsOutbound`. Эта директива не создаёт балансировщик, второй сервер или каскад.

В `host_binding_check.status: PANEL_READY` ожидается хотя бы один Host, связанный с выбранным Xray Template, включённый, видимый и имеющий inbound binding; `excludeFromSubscriptionTypes` должен быть получен и не содержать `XRAY_JSON`. Поле `nodes[]` у Host — только визуальная связь для администратора и не является обязательным условием. При dynamic proxy и провале этого теста Client Whitelist preview должен завершиться ошибкой. `dynamic_proxy_panel_ready: true` подтверждает только состояние Host в Panel, но не соответствие адреса Host целевому Node и не активность inbound на Node. Проверка не подтверждает, что inbound разрешён конкретному пользователю через Squad, и не читает итоговый JSON его подписки: отдельно проверь, что выданная подписка содержит outbound `proxy` и пользователь имеет доступ к Host через Squad. Preview также должен блокировать сочетание динамического и статического outbound с одинаковым тегом `proxy`.

Команда `select-vps-a` и флаг `--require-vps-a` — необязательные инструменты только для каскадной схемы: selector записывает локальную привязку к UUID/имени профиля и тегу outbound с правами `0600`; он не изменяет Config Profile или Panel. При включённом `--require-vps-a` Preview проверяет, что выбранный outbound существует и используется прямым `outboundTag`, через `balancerTag`/префиксный selector либо как первый outbound по умолчанию. Ссылка должна быть достижима до универсального catch-all; при заданном `routing.script` статические правила не считаются подтверждением egress. Для **Foreign Single** это условие отключено. Все три preview должны завершиться без ошибки. Preview не применяет изменения.

Проверка nftables после APPLY:

```bash
sudo nft list table inet rw-guard
sudo nft -a list table inet rw-guard
sudo ls -l \\
  /etc/nftables.d/ru.zone \\
  /etc/nftables.d/ru-guard.nft \\
  /etc/network/if-up.d/ru-guard
sudo sh -c 'nft -s list ruleset > /root/nftables-after-extended-plus.txt'
sudo diff -u /root/nftables-before-extended-plus.txt /root/nftables-after-extended-plus.txt || true
```

В ruleset ожидается принадлежащая проекту таблица `inet rw-guard`. При сравнении убедитесь, что прочие таблицы и ранее существовавшие правила не были неожиданно изменены. Guard управляет только своей таблицей; при обнаружении чужой таблицы с тем же именем он должен отказаться от её перезаписи.

После успешного изменения Xray Config Profile нужно перезапустить локальную Node в согласованное окно обслуживания:

```bash
sudo docker restart remnanode
sudo docker logs --since 10m remnanode
```

Затем проверьте connected/status Node в Panel и протестируйте реальные клиентские подключения. Используйте тестовый профиль и контролируемые endpoint'ы в RU и вне RU; проверяйте фактический egress IP. Проверка `curl` на самом VPS не заменяет клиентский тест через Xray.

Проверка host IPv4/IPv6 egress:

```bash
curl -4 -sS https://api.ipify.org; echo
curl -6 -sS https://api64.ipify.org; echo
```

Отсутствие IPv6-связности может дать ошибку второй команды. Это не означает, что IPv6 защищён: данный nftables Guard IPv6 не фильтрует. IPv6-политику нужно проверять и проектировать отдельно.

Также проверьте подписки всеми пятью форматами, которые обслуживает Client Whitelist: Xray JSON, sing-box, Mihomo, Stash и Clash. Убедитесь, что нужные домены и IP попали в ожидаемые правила, а обычный трафик не сломан.

## 6. Проверить автообновление источников

Сначала оставьте таймер выключенным и запустите ручную проверку:

```bash
sudo python3 lib/routing/source_auto_update.py status
sudo python3 lib/routing/source_auto_update.py run-now
sudo python3 lib/routing/source_auto_update.py report
sudo python3 lib/routing/source_auto_update.py status
```

Ручной `run-now` разрешён и при отключённом timer. Он скачивает актуальный upstream DLC commit и IPdeny ru.zone, валидирует источники, собирает Client Whitelist и сравнивает наборы правил.

Интерпретация результата:

- `NO_CHANGE` — исходные данные уже совпадают. Новый backup point не создаётся.
- `PREPARED` — изменения проверены и автоматически продвинуты локально; должна быть создана резервная копия.
- `REVIEW_REQUIRED` — крупный diff или отсутствующий baseline; ничего не продвигается, кандидат ждёт явного подтверждения.
- `REVIEW_ALREADY_PENDING` — уже существует кандидат на проверку; изучите report прежде чем что-либо делать.
- `FAILED` — остановитесь и изучите текст ошибки; не повторяйте команду многократно без диагностики.

Для `REVIEW_REQUIRED`:

```bash
sudo python3 lib/routing/source_auto_update.py report
sudo python3 lib/routing/source_auto_update.py approve-pending
```

Команда approval интерактивная и требует точного ввода `PROMOTE`. Она меняет только локальные pin/source/generated файлы, не Panel и не firewall. Подтверждайте только после ручной проверки diff.

После `PREPARED` или успешного `approve-pending` снова выполните:

```bash
sudo python3 lib/routing/protection_manager.py status --ru-zone /etc/nftables.d/ru.zone
sudo python3 lib/routing/protection_manager.py client-templates-preview
sudo python3 lib/routing/server_guard.py preview --profile-name "ИМЯ_ВАШЕГО_CONFIG_PROFILE"
sudo python3 lib/routing/nft_guard.py preview --ru-zone /etc/nftables.d/ru.zone
```

Автообновление **не** обновляет Subscription Templates, Xray Config Profiles и nftables. После продвижения локальных источников эти preview нужно изучить отдельно; live APPLY остаётся самостоятельным действием.

## 7. Проверить ручной rollback

Проверяйте rollback только на тестовом VPS и только сразу после результата `PREPARED` или успешного `approve-pending`, когда отчёт содержит путь к новому backup point.

**Не запускайте rollback, если последний запуск вернул `NO_CHANGE`**: в этом случае новая резервная копия не создавалась, и `rollback-latest` может выбрать более старое обновление.

Команда интерактивная, требует root и точного ввода `ROLLBACK`:

```bash
sudo python3 lib/routing/source_auto_update.py rollback-latest
```

После подтверждения проверьте:

```bash
sudo python3 lib/routing/protection_manager.py source-provider-show
sudo python3 lib/routing/protection_manager.py status --ru-zone /etc/nftables.d/ru.zone
sudo sha256sum \\
  /etc/nftables.d/ru.zone \\
  /var/lib/server-deployment/routing/generated/client-whitelist.txt \\
  /var/lib/server-deployment/routing/generated/client-whitelist.txt.manifest.json
sudo python3 lib/routing/protection_manager.py client-templates-preview
sudo python3 lib/routing/server_guard.py preview --profile-name "ИМЯ_ВАШЕГО_CONFIG_PROFILE"
sudo python3 lib/routing/nft_guard.py preview --ru-zone /etc/nftables.d/ru.zone
```

Rollback возвращает предыдущий provider pin, ru.zone, generated Client Whitelist + sidecar и предыдущий DLC checkout. Он не возвращает Panel Subscription Templates, Xray Config Profile, nftables или фактический runtime Node. Он отказывается работать при pending candidate, изменённых после promotion файлах или некорректной резервной копии.

## 8. Проверить systemd timer

Для отдельного теста установки timer включите weekly schedule:

```bash
sudo python3 lib/routing/source_auto_update.py configure --enable --schedule weekly
sudo systemctl is-enabled server-deployment-routing-sources.timer
sudo systemctl is-active server-deployment-routing-sources.timer
sudo systemctl list-timers --all | grep server-deployment-routing-sources
sudo systemctl cat server-deployment-routing-sources.service
```

Ожидается enabled/active. Weekly расписание: понедельник 04:23 UTC с рандомизированной задержкой до 30 минут. Чтобы проверить фактический service run не дожидаясь расписания:

```bash
sudo systemctl start server-deployment-routing-sources.service
sudo systemctl status server-deployment-routing-sources.service --no-pager
sudo journalctl -u server-deployment-routing-sources.service -n 100 --no-pager
```

Отключите timer после проверки или оставьте включённым только по осознанному решению:

```bash
sudo python3 lib/routing/source_auto_update.py configure --disable
sudo systemctl is-enabled server-deployment-routing-sources.timer || true
sudo systemctl is-active server-deployment-routing-sources.timer || true
sudo python3 lib/routing/source_auto_update.py status
```

После `--disable` status должен показывать `enabled: false`, timer — inactive. Если настройка systemd завершается ошибкой, конфигурация должна остаться fail-closed (`enabled: false`).

## 9. Проверка после перезагрузки

На отдельном VPS, после snapshot и только в согласованное окно:

```bash
sudo reboot
```

После повторного подключения:

```bash
cd /opt/server-deployment
sudo bash checks/remnawave-container-audit.sh
sudo bash checks/remnawave-nginx-hardening.sh --check
sudo docker ps --format 'table {{.Names}}\\t{{.Status}}'
sudo nft list table inet rw-guard
sudo systemctl status server-deployment-routing-sources.timer --no-pager
sudo python3 lib/routing/source_auto_update.py status
```

Проверьте, что контейнеры восстановились, таблица Guard присутствует, timer в ожидаемом состоянии, Panel и локальная Node доступны, а реальные клиентские тесты проходят.

## 10. Финальный acceptance

- [ ] VPS — отдельный чистый Debian/Ubuntu test host, snapshot сделан.
- [ ] Клонирована ветка `feature/installer-menu-routing-protection`, рабочее дерево чистое.
- [ ] `tests/ci-fast.sh` завершился успешно.
- [ ] `tests/ci-integration.sh` завершился успешно.
- [ ] Все четыре домена разрешаются в ожидаемый адрес.
- [ ] `install.sh --check` завершился без ошибок.
- [ ] eGamesAPI Panel + Node установлены; все шесть ожидаемых контейнеров запущены; health БД/Redis/Panel — healthy.
- [ ] Nginx `server_tokens off;` присутствует, `nginx -t` проходит.
- [ ] Config Profile и Client Whitelist API tokens настроены/проверены через один admin sign-in при необходимости; scopes разделены, права файлов 0600.
- [ ] Config Profile выбран по номеру из локального Panel API; подтверждено, что он активен на этой Node.
- [ ] Все три preview прошли; каждый APPLY применён отдельно и успешно.
- [ ] Node перезапущена; в Panel она connected; проверены клиентские подписки и реальные egress.
- [ ] Таблица `inet rw-guard` присутствует; прочие nftables таблицы не изменились неожиданно.
- [ ] Проверено восстановление контейнеров и Guard после reboot.
- [ ] Auto-update проверен через `run-now`; mode и diff изучены.
- [ ] На тестовом VPS проверен rollback после свежего `PREPARED`.
- [ ] Weekly timer активен только если его включение действительно требуется.
- [ ] Независимый VPS snapshot и все результаты приёмки сохранены.

## 11. Диагностика

Быстрый набор команд для сбора состояния без вывода секретов:

```bash
cd /opt/server-deployment
git status --short
git branch --show-current
git rev-parse HEAD
sudo ./install.sh --check
sudo bash checks/remnawave-container-audit.sh
sudo bash checks/remnawave-nginx-hardening.sh --check
sudo python3 lib/remnawave_api.py status
sudo python3 lib/remnawave_api.py status-client-whitelist
sudo python3 lib/routing/protection_manager.py status --ru-zone /etc/nftables.d/ru.zone
sudo python3 lib/routing/protection_manager.py source-provider-show
sudo python3 lib/routing/source_auto_update.py status
sudo systemctl status server-deployment-routing-sources.timer --no-pager
sudo journalctl -u server-deployment-routing-sources.service -n 100 --no-pager
sudo nft list table inet rw-guard
sudo ss -lntup
```

Перед отправкой диагностического вывода кому-либо проверьте его на публичные/частные IP, домены и другие сведения об инфраструктуре. Никогда не прикладывайте содержимое API token JSON, admin пароль, subscription UUID, приватные ключи или полный Docker environment.


## 12. Дополнительный план приёмки nftables Guard и журнала Extended+ — 09.12.2026

Этот раздел дополняет базовую приёмку после добавления kernel-level preflight через network namespace и сохранения путей резервных копий в Extended+ journal. Проверки выполнять только на disposable VPS/VM со snapshot и доступом к консоли провайдера. Не использовать рабочий VPS как тестовую площадку для fault injection, disable или restore.

### 12.1. Автоматизированные проверки на точном SHA

Зафиксируйте исходный commit и запустите оба CI-набора:

```bash
cd /opt/server-deployment
git rev-parse HEAD
git status --short
sudo bash tests/ci-fast.sh
sudo bash tests/ci-integration.sh
```

Отдельно убедитесь, что в локальном наборе присутствуют и проходят регрессии:

```bash
python3 tests/nft-guard.py
python3 tests/extended-plus-journal.py
```

Проверяемые контракты:

- namespace preflight: `PASS`, явный `SKIPPED` при недоступном `unshare`, отказ apply при ошибке nftables внутри доступного namespace;
- preflight не изменяет host ruleset;
- полный live batch по-прежнему проходит обязательный `nft -c -f` до host mutation;
- journal сохраняет `backup_path` и роль `pre_apply` для успешного компонента, `recovery` — для backup, созданного при неуспешном применении;
- `capture_path` записывается до запуска компонента и остаётся доступным при прерывании процесса;
- после штатной записи результата journal поле `capture_path` очищается; если обновить journal не удалось, staging-файл сохраняется для ручного разбора.

Результат CI относится только к тестам, реально запущенным на указанном SHA. Он не заменяет kernel-level проверку на VM и не подтверждает live Panel/Xray/firewall acceptance.

### 12.2. Kernel preflight на отдельной VM

До любых изменений сохраните контрольный ruleset и его checksum:

```bash
sudo nft -s list ruleset > /root/nftables-before-kernel-preflight.txt
sudo chmod 0600 /root/nftables-before-kernel-preflight.txt
sudo sha256sum /root/nftables-before-kernel-preflight.txt
```

Запустите preview:

```bash
sudo python3 lib/routing/nft_guard.py preview --ru-zone /etc/nftables.d/ru.zone
```

В поле `kernel_preflight` допустимы два результата:

| Результат | Что означает | Приёмка |
|---|---|---|
| `PASS` | Кандидатная таблица применена через `nft -f` внутри disposable network namespace | Kernel preflight пройден |
| `SKIPPED` | `unshare` отсутствует или network namespace запрещён окружением | Не считать kernel preflight пройденным; продолжить можно только с обязательным `nft -c`, а VM acceptance оставить частично непроверенной |

Если namespace доступен, подтвердите, что используется именно изолированный вызов `unshare --net`, а не изменение host ruleset. После preview повторно сравните checksum host ruleset с исходным: он должен совпасть.

Затем проведите apply в согласованное окно:

```bash
sudo python3 lib/routing/nft_guard.py apply --ru-zone /etc/nftables.d/ru.zone
```

Требуется интерактивное подтверждение `APPLY`. До подтверждения проверьте preview. После применения зафиксируйте:

- `kernel_preflight.status` из результата apply;
- путь к pre-apply backup;
- права backup-файла и каталога (`0600` и `0700`);
- успешный read-back таблицы `inet rw-guard`;
- содержимое и права persistence-файлов;
- checksum ruleset и отсутствие неожиданных изменений других таблиц;
- фактическую работу IPv4 policy и отдельно — отсутствие ложного вывода о защите IPv6.

### 12.3. Отказы, coexistence и rollback nftables

На disposable VM выполнить отдельные прогоны с восстановлением snapshot между сценариями:

| ID | Сценарий | Ожидаемый результат |
|---|---|---|
| NFT-K-01 | `unshare` отсутствует | Preview сообщает `SKIPPED` с причиной; обязательный live `nft -c` не отключается |
| NFT-K-02 | `unshare --net` запрещён политикой VM | Явный `SKIPPED`; нет попытки выдать это за kernel PASS |
| NFT-K-03 | Кандидат не применяется в доступном namespace | Apply прекращается до host mutation |
| NFT-K-04 | Полный live batch не проходит `nft -c` | Нет изменений host table и persistence-файлов |
| NFT-K-05 | Таблица `inet rw-guard` уже принадлежит постороннему компоненту | Guard отказывается перезаписывать её |
| NFT-K-06 | Во время apply возникает ошибка записи persistence-файла или live batch | Запускается компенсирующее восстановление; read-back сравнивается с исходным состоянием |
| NFT-K-07 | После apply выполняется reboot | Принадлежащая Guard таблица восстанавливается persistence hook; остальные firewall tables сохранены |
| NFT-K-08 | Перед disable/restore изменена чужая таблица или managed-файл | Операция отказывается перезаписывать состояние, которое не совпадает с ожидаемым snapshot |

Для disable/recovery отдельно проверить preview, typed confirmation, создание pre-recovery snapshot, восстановление таблицы и persistence-файлов, а также read-back. При ошибке restore должен вернуть состояние, которое существовало непосредственно перед попыткой восстановления; если compensating rollback не удался, оператор должен получить путь к pre-recovery snapshot и явное сообщение о неполном rollback.

### 12.4. Совместимость форматов backup — известный блокер

На текущей реализации существуют два разных формата:

- Apply backup: `kind = server-deployment-nft-ru-guard`.
- Disable recovery backup: `kind = server-deployment-nft-ru-guard-disable`.

Текущие CLI-действия `restore-preview` и `restore` используют загрузчик disable-backup и принимают только второй формат. Поэтому **apply backup нельзя считать проверенным средством ручного восстановления** и нельзя передавать его в текущую команду restore как будто форматы взаимозаменяемы.

Статус: **BLOCKED / требует реализации**. До production acceptance необходимо либо расширить restore с отдельной строгой обработкой apply-backup schema, либо предоставить отдельную явно названную команду восстановления apply snapshot. После реализации добавить тесты:

- корректное восстановление обоих форматов;
- отклонение неизвестного `kind` и неподдерживаемой `schema_version`;
- отклонение повреждённого JSON/base64, неверных типов, отсутствующих полей и превышения лимитов;
- проверка hash/ownership для сохранённой таблицы и содержимого файлов;
- отказ при symlink, foreign table, изменившихся persistence-файлах и внешнем изменении состояния после preview;
- typed confirmation, pre-recovery snapshot, read-back и compensating rollback;
- проверка, что попытка восстановления не меняет посторонние nftables tables.

До закрытия этого блокера не отмечать пункт «проверено восстановление из apply backup» как PASS.

### 12.5. Проверка Extended+ journal и захвата вывода

На тестовом прогоне Extended+ проверьте journal до, во время и после каждого компонента:

```bash
sudo python3 lib/routing/extended_plus_journal.py status
```

В каждом компоненте, который успешно завершил apply, ожидается:

- `status: APPLIED`;
- абсолютный `backup_path`, если компонент вернул путь к резервной копии;
- `backup_role: pre_apply`;
- отсутствие `capture_path` после успешной фиксации результата.

При ошибке компонента, если был создан recovery backup, ожидается `status: FAILED`, `backup_role: recovery` и путь к нему. При аварийном прерывании процесса ожидается `RECOVERY_REQUIRED`; у прерванного компонента должен остаться `capture_path`. Сначала изучите этот файл и фактическое состояние Panel, Config Profile и nftables, и только потом выполняйте ручную reconciliation. Reconciliation сама по себе не доказывает, что компонент применён или восстановлен.

Не публикуйте необработанный capture output, если в нём могут оказаться чувствительные данные. Перед сохранением evidence удалите токены, пароли, JWT, приватные ключи, пользовательские UUID и адреса инфраструктуры.

### 12.6. Текущая фиксация результатов

На момент обновления документации:

| Проверка | Статус | Основание |
|---|---|---|
| Fast/static regressions | PASS | GitHub Actions run [#48258423214](https://github.com/brusvv/server-deployment/actions/runs/48258423214), SHA `eaca846e942da369daca3779db8dd823a4688713` |
| Integration/filesystem regressions | PASS | Тот же run и SHA |
| Unit/regression coverage namespace preflight | PASS | Fake-runner сценарии входят в `tests/nft-guard.py` и CI |
| Реальный kernel preflight в network namespace на GitHub runner | SKIPPED | Runner не предоставил требуемую возможность namespace; это не считается kernel PASS |
| Реальный kernel preflight на отдельной VM | NOT_RUN | Требуется disposable VM с доступным `unshare --net` |
| Live apply/disable/reboot на disposable VPS | NOT_RUN | Требуется отдельная тестовая машина и console recovery |
| Restore apply-backup формата | BLOCKED | Текущий restore loader принимает только disable-backup format |
| Проверка journal backup_path/backup_role/capture_path регрессиями | PASS | `tests/extended-plus-journal.py` и integration CI |
| Live Extended+ с disposable Panel и реальным клиентским трафиком | NOT_RUN | CI не подтверждает live API, Xray runtime или egress |

Evidence фиксировать по exact SHA в [шаблоне приёмки](05_quality/ACCEPTANCE_EVIDENCE_TEMPLATE.md). Не переносить PASS между разными SHA без повторного запуска CI.

### Дополнение к финальному acceptance checklist

- [ ] Preview/apply показывает kernel preflight `PASS` на VM с доступным `unshare --net`; `SKIPPED` записан как неполная kernel acceptance.
- [ ] Подтверждено, что namespace preflight не меняет host nftables ruleset.
- [ ] Проверены отказы namespace, candidate nft, live `nft -c`, foreign table и compensating rollback.
- [ ] Проверена persistence после reboot на disposable VPS.
- [ ] Проверены journal `backup_path`, `backup_role` и `capture_path` для success/failure/interruption.
- [ ] Закрыт блокер совместимости restore для apply backup; проверены оба backup формата.
- [ ] Сохранены sanitized evidence bundle и независимый VPS snapshot.
