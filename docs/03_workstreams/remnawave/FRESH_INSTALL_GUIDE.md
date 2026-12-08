# Установка с нуля: Remnawave и каскад A → B

> Этот runbook описывает фактическое состояние ветки `feature/remnawave-api-auth-and-fresh-install`. Он разделяет автоматически выполняемые стадии Server Deployment, ручные шаги eGamesAPI и ещё не автоматизированные части каскада. Не считайте профиль Cascade A полноценной установкой Node: сейчас он только готовит VPS.

## 1. Целевая схема

- **VPS B — зарубежный Panel + Exit.** Здесь размещаются Remnawave Panel, локальная Node/Exit и страница подписок. При необходимости здесь же устанавливаются MTProxyL/Telemt, HAProxy и WARP/MASQUE.
- **VPS A — российский Entry.** Здесь размещается отдельная Remnawave Node с клиентским VLESS + XHTTP inbound. Её исходящий трафик может идти напрямую или через отдельный Shadowsocks bridge к B.
- **A → B Shadowsocks** — межсерверный транспорт, не клиентский VLESS/XHTTP. Geo Bridge с политикой `direct` должен отправлять российские назначения напрямую с A, а выбранный нероссийский трафик — через B.
- **MTProto** — отдельный сервис на B; он не является частью SS bridge.

Схема:

```text
Клиент
  |
  | VLESS + XHTTP
  v
VPS A (RU / Entry Node)
  | \\
  |  \\ российские назначения -> DIRECT
  |
  +---- выбранный зарубежный трафик
             |
             | Shadowsocks (отдельный inbound/outbound)
             v
       VPS B (Panel + Exit Node)
             |
             +---- Internet / foreign egress
             |
             +---- MTProxyL / Telemt (отдельный путь)
```

## 2. Что подготовить до запуска

**Поддерживаемая версия панели:** Remnawave Panel 3.0.0 или новее. Установка и проверка Panel 2.x не входят в область поддержки этого проекта.

### Серверы

Используйте чистые поддерживаемые Debian/Ubuntu VPS с root-доступом. Для панели, базы и кэша нужен отдельный ресурсный запас; для Node требования ниже. Не запускайте этот сценарий поверх неизвестной существующей Remnawave-инсталляции без отдельного аудита и резервной копии.

Заранее запишите:
- публичные IP адреса A и B;
- SSH-доступ root (или эквивалентный способ автоматической установки Node с B на A);
- фактический source IP, с которого A приходит на B — он может отличаться от адреса интерфейса из-за NAT;
- какие сервисы уже занимают TCP 80/443 и выбранный порт bridge;
- доступ к панели провайдера для независимого snapshot VPS.

### Домены и DNS

Для B подготовьте отдельные имена панели, страницы подписки и локальной Node/Exit, например:
- `panel.example.com` → B;
- `sub.example.com` → B;
- `exit.example.com` → B;
- `cdn.example.com` → B (значение `WEB_DOMAIN`, обязательное для текущего preflight).

Для A:
- `entry.example.com` → A;
- `PANEL_DOMAIN` и `SUBSCRIPTION_DOMAIN` в локальном `domains.env` A всё равно указывают на имена B;
- `SELFSTEAL_DOMAIN` указывает на имя Node A;
- `WEB_DOMAIN` должен быть заполнен реальным доменом, который проходит preflight.

Создайте A/AAAA/CNAME-записи заранее и проверьте их с обоих VPS. Для сценариев eGamesAPI, использующих прямой выпуск сертификата и входящий трафик на 80/443, не проксируйте DNS через CDN-прокси: используйте DNS-only, если ваш конкретный сертификатный/сетевой сценарий не требует иного. Учитывайте AAAA: не оставляйте IPv6-запись, если IPv6-маршрут фактически не работает.


### Let's Encrypt / Certbot: где лежат сертификаты и как ими управлять

Certbot хранит активные сертификаты и ключи в каталоге `/etc/letsencrypt/live/<domain>/`. Для каждого домена используются:
- `fullchain.pem` — сертификат вместе с цепочкой;
- `privkey.pem` — закрытый ключ. Не публикуйте его, не отправляйте в чаты и не добавляйте в Git.

Для проверочного развёртывания на этом сервере в выводе Certbot были зафиксированы:
- два сертификата со статусом успешного выпуска;
- ещё один сертификат, запрос которого начался, но успешный выпуск не был подтверждён перед завершением записи.

Реальные доменные имена и даты сертификатов намеренно не записываются в репозиторий. Проверять актуальное состояние следует непосредственно на сервере.

Типовые пути:
- сертификат: `/etc/letsencrypt/live/<domain>/fullchain.pem`;
- закрытый ключ: `/etc/letsencrypt/live/<domain>/privkey.pem`.

Проверка состояния и конфигурации продления:
```bash
sudo certbot certificates
systemctl list-timers --all | grep -i certbot || true
sudo certbot renew --dry-run
```

Пути в `live/` обычно являются ссылками на версии файлов в `/etc/letsencrypt/archive/`. Не редактируйте файлы вручную и не удаляйте их отдельно от Certbot. Ограничьте доступ к `privkey.pem`; для проверки или настройки сервиса используйте путь к файлу, но никогда не выводите содержимое закрытого ключа. Если конкретный proxy/service не перечитывает сертификаты автоматически, после успешного продления ему может потребоваться reload через deploy hook или штатный механизм сервиса.


### Порты и firewall

Минимальные ориентиры для базового eGamesAPI:
- B: публичные TCP 80 и 443 для Panel, подписки и Node/Exit;
- A: публичный TCP 443 для Node/Entry; TCP 80 требуется выбранному HTTP-01/certificate flow;
- B → A SSH: TCP 22 (или фактический настроенный SSH port) нужен только для **Automatic via SSH** в eGamesAPI; ограничьте входящий SSH на A адресом B или используйте уже настроенный SSH-доступ;
- B → A Node control: TCP 2222 должен быть доступен панели с B до Node A. eGamesAPI Node-only и Add Node workflows создают правило UFW для TCP 2222, ограниченное IP-адресом Panel; не открывайте этот порт всему интернету;
- будущий Shadowsocks bridge: отдельный выбранный порт на B по TCP **и** UDP, разрешённый только с фактического source IP A.

Порт `9999` — лишь значение по умолчанию в `config/ports.env`, а не гарантия его доступности. Не включайте bridge в локальной конфигурации, пока inbound B, outbound A и firewall не созданы и не проверены.

## 3. Установить Server Deployment на каждом VPS

Команды выполняются отдельно на B и A. Ветка должна быть выбрана явно: bootstrap по умолчанию использует `main`.

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates git

sudo git clone --depth 1 --single-branch \
  --branch feature/remnawave-api-auth-and-fresh-install \
  https://github.com/brusvv/server-deployment.git \
  /opt/server-deployment

cd /opt/server-deployment
sudo cp config/domains.env.example config/domains.env
sudo chmod 0600 config/domains.env
sudoedit config/domains.env
```

Заполните `config/domains.env` отдельно для каждого сервера. Не копируйте один и тот же файл с B на A без изменения `SELFSTEAL_DOMAIN`. `WEB_DOMAIN` обязателен для текущего preflight; дополнительные `REMNAWAVE_SNI_DOMAINS` и `HTTP_REDIRECT_DOMAINS` можно оставить пустыми.

Проверьте `config/ports.env` и `config/services.env`. Для новой установки оставьте:

```bash
SS_BRIDGE_ENABLED="0"
```

Затем выполните read-only preflight:

```bash
sudo ./install.sh --check
```

Обратите внимание: DNS-проверка текущего preflight сообщает о нерезолвящихся именах как о предупреждении; это не подтверждает, что eGamesAPI сможет выпустить сертификат. Убедитесь в DNS и доступности портов самостоятельно до продолжения.

## 4. Вариант установки на одном VPS

Если полноценный каскад A → B не нужен и Panel, Node и выход в интернет будут на одном хосте:

1. После подготовки конфигурации из шага 3 запустите `sudo ./install.sh`.
2. Выберите **Установка → Обычная установка** для Panel + локальной Node без дополнительных компонентов или **Расширенная установка** для сетевого адаптера, MTProxyL/HAProxy и опционального WARP/MASQUE.
Выберите **Установка → Обычная установка** или **Расширенная установка**. В меню также отображается зарезервированный пункт **Extended+** (номер 3); он пока заблокирован и не выполняет изменений. Он будет доступен после завершения проверки API-разрешений Subscription Templates, источников RU-zone/DLC и приёмки безопасного применения Guard/Whitelist. Пункт **Каскадная установка** сдвинут на номер 4.
3. eGamesAPI stage использует закреплённый combined flow **1 → 1**. Он также устанавливает Subscription Page и reverse-proxy компоненты.
4. После container audit и Nginx hardening можно согласиться на общий Remnawave API token. Это необязательно; WARP использует его при последующей настройке.
5. Для Extended заранее задайте `MTPROXYL_INSTALLER_LOCAL` на проверенный локальный installer. HAProxy stage — только адаптер к уже запущенному MTProxyL-managed HAProxy и не устанавливает эти компоненты за вас.
6. Оставьте `SS_BRIDGE_ENABLED="0"`: для одиночной машины A → B bridge не нужен.

**Важно о Guard и Whitelist:** текущий профиль `remnawave-extended` не запускает ни Xray Server RU Guard, ни отдельный nftables RU Guard, ни Client Whitelist. Их библиотеки/модули в репозитории существуют отдельно, но в `PROFILE_STAGES` Extended эти операции не включены. Поэтому успешное завершение Extended не означает, что RU-фильтрация или whitelist уже применены. Xray Server RU Guard меняет routing rules выбранного Config Profile; nftables RU Guard устанавливает отдельную IPv4-защиту на уровне хоста; Client Whitelist обновляет пять Subscription Templates. Для каждого нужны собственные источники/предварительные проверки, backup и отдельное явное применение. Не считать их включёнными, пока соответствующий apply не завершился успешно и результат не проверен.

**Production caveat:** eGamesAPI прямо не рекомендует combined Panel + Node режим для production и советует разносить Panel-only и Node-only. Текущая автоматизированная стадия Server Deployment всё ещё использует combined flow. Не меняйте пункты eGamesAPI внутри неё без отдельной реализации и тестов раздельной установки. Если нужен production split даже без географического каскада, эту схему необходимо реализовать отдельным профилем.

## 5. Сначала развернуть VPS B


1. На B запустите `sudo ./install.sh`.
2. Выберите язык, затем **Установка → Каскадная установка → VPS B — Panel + Exit**.
3. Проверьте перечень стадий и подтвердите запуск.
4. На стадии eGamesAPI выберите **1 → 1 (Panel + Node на одном сервере)**. Это соответствует текущей реализации профиля B в этой ветке.
5. Введите домены B, если они не были подставлены из конфигурации.
6. Завершите eGamesAPI установки в том числе выдачу/сохранение админских реквизитов и секретного URL входа.
7. Дождитесь, пока eGamesAPI завершит перезапуск Panel/Node. Затем Server Deployment проверит контейнеры и health checks, сохранит сведения об image IDs/digests, применит Nginx `server_tokens off` с проверкой конфига и reload.

**Важная оговорка:** eGamesAPI в закреплённой версии прямо предупреждает, что combined Panel + Node mode не рекомендуется для production; upstream рекомендует раздельные Panel-only / Node-only варианты. Текущий профиль B использует combined mode, потому что именно так устроена текущая интеграция Panel + локальный Exit. Для production-архитектуры потребуется отдельная проверенная схема Panel-only + отдельная Node на B; не переключайте пункты eGamesAPI произвольно внутри автоматизированной стадии — её prefill и тесты рассчитаны на текущий путь 1 → 1.

### API-токены eGamesAPI и Server Deployment

В закреплённой версии eGamesAPI `3.8.4` (commit `93e6631aae5f7bff28eadfc45faab43150cc22c6`) при установке Panel + Node установщик сам генерирует имя и пароль администратора. Во время регистрации Panel возвращает временный admin JWT. Пока этот JWT находится в памяти процесса, eGamesAPI использует его для выпуска собственного API-токена `remnawave-reverse-proxy`: срок 3650 дней, scope `*`. Токен сохраняется в `/usr/local/remnawave_reverse/token` с правами `0600`. Поэтому eGamesAPI не просит повторно логин и пароль при первичной настройке собственного меню: он использует JWT из того же install flow и сохранённый затем API-токен.

Это широкий токен с полным набором API-разрешений. Server Deployment намеренно не импортирует его автоматически и не использует вместо токена с ограниченными правами.

Отдельно eGamesAPI выпускает токен для **Subscription Page** с набором разрешений, необходимых сервису страницы подписки, и записывает его в `/opt/remnawave/docker-compose.yml`. Этот токен не является токеном управления Config Profiles.

**Shared Remnawave API** Server Deployment — ещё один независимый токен. Он нужен для Config Profiles и создаётся с минимальными разрешениями:
- `config-profiles:list`;
- `config-profiles:get`;
- `config-profiles:update`.

Срок токена — 365 дней. Он хранится в `/var/lib/server-deployment/remnawave/api.json` (каталог `0700`, файл `0600`). Поскольку стадия Server Deployment выполняется уже после завершения eGamesAPI и не получает временный admin JWT из install flow, при первоначальной настройке она просит логин и пароль администратора; пароль считывается скрыто. После успешного сохранения повторный вход не требуется, пока токен действителен. Не сохраняйте токены в репозитории или `domains.env`.

## 6. Подключить VPS A как Entry Node

Текущий профиль **Cascade A / Entry** выполняет только preflight, backup и базовую подготовку ОС. Он **не устанавливает Node**, не регистрирует Node в Panel, не создаёт VLESS inbound и не настраивает A → B. После его выполнения хост только подготовлен.

Запустите профиль Cascade A на A, чтобы проверить настройки и подготовить пакеты. Затем на B используйте eGamesAPI **Add Node to Panel** для регистрации удалённой Node. В этой ветке Server Deployment пока не оборачивает этот шаг в отдельную стадию.

Чтобы повторно запустить точно закреплённую версию eGamesAPI с локальными `src/` модулями на B:

```bash
sudo git clone https://github.com/eGamesAPI/remnawave-reverse-proxy.git \
  /opt/egamesapi-remnawave
sudo git -C /opt/egamesapi-remnawave checkout --detach \
  93e6631aae5f7bff28eadfc45faab43150cc22c6
sudo bash /opt/egamesapi-remnawave/install_remnawave.sh
```

В меню eGamesAPI:
1. **Install Remnawave Components**;
2. **Add Node to Panel**;
3. подтвердите, что вы на сервере Panel (B);
4. выберите один из вариантов:
   - **Automatic via SSH** — eGamesAPI подключается с B к A и устанавливает Node сам; нужны root SSH-доступ, доступность A и корректная DNS-запись;
   - **Manual** — создаёт Node/Config Profile в Panel; затем на A запускается Node-only установка, куда передаются Selfsteal domain A, Panel IP B и Secret Key созданной Node.

Для manual Node-only на A сначала подготовьте тот же закреплённый checkout eGamesAPI:

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates git
sudo git clone https://github.com/eGamesAPI/remnawave-reverse-proxy.git \
  /opt/egamesapi-remnawave
sudo git -C /opt/egamesapi-remnawave checkout --detach \
  93e6631aae5f7bff28eadfc45faab43150cc22c6
sudo bash /opt/egamesapi-remnawave/install_remnawave.sh
```

В его меню выберите **Install Remnawave Components → Install only Node**, выберите web server и следуйте запросам. Укажите Selfsteal domain A, Panel IP B и Secret Key созданной на B Node. Secret Key берите из карточки Node в Panel. Не вставляйте его в конфигурационные файлы Server Deployment или в историю shell. Установка Node требует свободный TCP 443 и проверяет доступность Selfsteal-домена. eGamesAPI настраивает TCP 2222 для Panel IP; убедитесь, что firewall провайдера не блокирует это соединение.

После установки проверьте, что Node A отображается в Panel как connected, её адрес соответствует A, сертификат валиден, а control-plane connection доступен. Не переходите к bridge, пока эта проверка не пройдена.

## 7. Создать A → B Shadowsocks Geo Bridge

После регистрации и проверки обеих Node:

1. На B найдите фактический eGamesAPI Server Routing module и сначала запустите patchers только в режиме `--check`. Используйте команды из [README: eGamesAPI adapters и live bridge](../../../README.md#a-b-shadowsocks-bridge).
2. Если source context совпадает, примените same-box compatibility patch и bridge adapters через их подтверждаемые `--apply` режимы. При неизвестном контексте остановитесь; не редактируйте установленные скрипты вслепую.
3. В eGamesAPI **Node extensions → Server Routing (bridge)** выберите B как Exit и A как Entry; создайте выделенный Shadowsocks inbound на B и соответствующий outbound/routing на A.
4. Выберите Geo Bridge policy `direct`: российские назначения — DIRECT на A; остальные выбранные назначения — через bridge и Exit B.
5. Ограничьте входящий bridge-порт B фактическим source IP A для TCP и UDP. Проверьте firewall провайдера и ОС.
6. Проверьте реальный трафик и публичный egress с клиента. Локальное `SS_BRIDGE_ENABLED=1` — только параметр/предусловие адаптера: он не создаёт inbound, outbound, routing rules или firewall сам по себе.

При выключении или смене порта сначала выполните eGamesAPI Teardown и убедитесь, что A больше не использует bridge; затем удалите выделенный inbound на B и только после этого меняйте локальные параметры.

## 8. Дополнительные компоненты на B

- **MTProxyL/Telemt** — отдельный installer/сервис. В этой ветке Server Deployment запускает только заранее подготовленный, локально проверенный installer, переданный через `MTPROXYL_INSTALLER_LOCAL`. Он не скачивает и не выбирает произвольный installer за вас.
- **HAProxy** — adapter к уже работающей MTProxyL-managed конфигурации. Это не самостоятельная установка MTProxyL или HAProxy. Сначала запустите MTProxyL и проверьте backend/listeners, потом выполняйте HAProxy stage.
- **WARP/MASQUE** — дополнительный Xray outbound на локальном Exit B. Это не часть SS bridge. Для применения нужен совместимый Xray-core и выбранный Config Profile с одной attached Node; подтвердите LOCAL scope. Регистрация Cloudflare — отдельное явное согласие. Не включайте WARP на A, если цель — использовать B как Exit.

## 9. Приёмка перед передачей трафика

- [ ] Panel, DB, cache, Nginx, Subscription Page и Node B работают; необходимые health checks healthy.
- [ ] Nginx config проверен, reload успешен, внешний ответ не раскрывает версию Nginx.
- [ ] Node A зарегистрирована, connected, сертификат и control port проверены.
- [ ] Config Profiles и Hosts соответствуют ожидаемым Node и inbound.
- [ ] B bridge inbound доступен только с source IP A, по TCP/UDP.
- [ ] A outbound и Geo Bridge policy прочитаны обратно и соответствуют `direct`.
- [ ] Проверено, что российские destinations выходят через A, а выбранный зарубежный трафик — через B.
- [ ] MTProto проверен отдельно от A → B.
- [ ] WARP egress проверен отдельно от простого endpoint probe.
- [ ] Создан независимый VPS/provider snapshot и проверены project backup archives.

## 10. Границы автоматизации этой ветки

В текущей версии ветки:
- автоматизированы подготовка ОС, выбор профиля, pinned eGamesAPI combined Panel+Node на B, аудит контейнеров/health, Nginx hardening, необязательная выдача общего Remnawave API token, конфигурационные проверки, backup helpers и отдельные WARP/HAProxy/bridge adapters;
- A пока только подготавливается профилем Cascade A; установка/регистрация удалённой Node выполняется отдельным шагом eGamesAPI;
- live Shadowsocks bridge создаётся через eGamesAPI Server Routing после применения patchers;
- MTProxyL installation требует локальный операторский installer;
- HAProxy адаптирует уже существующий сервис, не устанавливает его;
- API token для Subscription Page и API token Server Deployment имеют разные назначения.

Эти ограничения должны сниматься отдельными протестированными стадиями. До этого runbook остаётся частично ручным; зелёное завершение профиля A само по себе не означает, что каскад готов принимать клиентский трафик.
