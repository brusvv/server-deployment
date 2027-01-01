> **Current checkpoint — 2027-01-01.** This detailed acceptance history is supplemented by [VPS2_CURRENT_EXECUTION_PLAN.md](../01_project/VPS2_CURRENT_EXECUTION_PLAN.md). The reviewed code/test baseline is `0bc3e87660fb2a17579d9faa22bfe424cae4d3da`; exact-head CI #9594 passed both primary jobs. Later checkpoint commits are documentation-only. The old VM/listener snapshots and dates below are historical evidence only. MTProxyL release discovery is dynamic; no fixed version allowlist is used. Runtime acceptance for the independent Variant B provider remains NOT_RUN.

---

# HAProxy + MTProxyL: план установки и приёмки

**Ветка:** `feature/mtproxyl-runtime-inspector`  
**Область:** профили Extended и Extended+ на одном сервере; каскад A/B не входит в эту приёмку.

## Текущий статус и план следующих этапов

**Обновлено:** 2026-12-12  
**Рабочая ветка:** `feature/mtproxyl-haproxy-nginx-inspector`  
**Среда:** disposable Ubuntu 24.04.4 VM; это не production VPS.  
**Safety state (обновлено 2026-12-12):** исходный Xray inbound `Steal` на публичном `:443` сохранён. Оператор подтвердил, что `Steal-Haproxy` включён в Node Core Configuration и добавлен в те же Internal Squad(s), что и `Steal`. Переданный вывод `ss` показывает оба listener под одним `rw-core`: `127.0.0.1:1443` и `*:443`. Это операторское evidence, не независимый Panel/API read-back. Ещё не выполнены независимая проверка Node Online/heartbeat, внешний тест недоступности `:1443`, аудит Hosts/subscription exposure и end-to-end PROXY/client traffic. `XRAY_SEND_PROXY=0`; HAProxy/MTProxyL runtime не принят, WEB shared-mode и публичный cutover не выполнялись. Firewall, Remnawave Config Profile/Hosts и действующие службы не изменялись в рамках этой проверки.

### Исторический baseline репетиции (snapshot 2026-12-10; не текущий listener state)

- eGamesAPI завершил установку Panel + Node. В установочном аудите PostgreSQL, Valkey и Panel имели Docker health `healthy`; все ожидаемые Panel/Node контейнеры были запущены.
- Backend v3.4.11 завершил миграции и seed; процессы `api`, `jobs`, `scheduler` перешли в `online`; очереди подключились.
- Node v3.4.6 и Xray 26.11.9 запустились. Node отображается в Panel как **Online**; пользовательская проверка показала контейнер `remnanode Up 9 minutes`.
- Последний listener snapshot для фильтра `:443/:1443`: найден только `*:443`, владелец `rw-core` (PID 86649). `:1443` отсутствует. Это подтверждает, что текущий публичный входящий не заменён, но не является полным снимком всех сокетов VPS.
- Validation сообщила, что TCP/80 свободен, а TCP/443 занят `rw-core`. Домены `api.blockverse.pl`, `sync.blockverse.pl`, `storage.blockverse.pl`, `cdn.blockverse.pl` разрешались через DNS.
- `mtproxyl-haproxy.service` не найден; optional proxy-stack был пропущен из-за отсутствия `MTPROXYL_INSTALLER_LOCAL`. Значит, MTProxyL/Telemt/HAProxy runtime на этой VM пока не принят.
- Общий API-токен Remnawave `server-deployment` настроен и проверен на этом сервере: вывод установщика подтвердил одного токена для пяти категорий потребителей, десять endpoint-scopes и права каталога/файла 0700/0600. Значение токена не записывается в acceptance-документ. WARP/MASQUE пропущен.
- Шаблон маскировочного сайта YouTube был скопирован в `/var/www/html`. Это факт подготовки файлов; он не доказывает наличие публичного HTTP listener (при validation TCP/80 был свободен).
- Ранние `ECONNREFUSED` в логах Panel/Node появились во время последовательного запуска. Позже Node сообщила `Started node`, Xray — `is up and running`, а Panel показывает Node Online. В последних логах за запрошенный пятиминутный интервал новых строк не было. Постоянная ошибка пока не подтверждена.
- Полный listener/Docker/UFW/nft snapshot приложен пользователем (снимок `2026-12-10T22:52:24+01:00`): `*:443 → rw-core`, `*:2222 → rw-node`; Docker proxy только на loopback: `:3000/:3001` (Panel API), `:3010` (Subscription Page), `:6767` (PostgreSQL). На `:80`, `:1443`, `:24443`, `:24444` listeners не обнаружено. Valkey/Redis не опубликован на host interface. Node и Nginx работают в host network mode; Nginx использует host-mounted `/dev/shm/nginx.sock` и `/var/www/html`. Отдельные host systemd units с именами remnawave/node/xray/haproxy/mtproxyl/telemt в отфильтрованном выводе не показаны.
- UFW active, defaults `deny incoming / allow outgoing / deny routed`. IPv4/IPv6 allow: TCP/22 и TCP/443; IPv4 source `172.30.0.0/16` → TCP/2222. Это согласуется с Panel → host-network Node на текущей схеме. Docker-managed NAT/filter chains присутствуют; их не редактировать напрямую.
- В nftables видны таблицы `ip remnanode` и `ip6 remnanode6` с plugin sets для ingress/egress/torrent filters. Их наборы на момент снимка пусты; эти строки сами по себе не означают включение Server Guard/nftables Guard проекта.
- Важная security observation: `/dev/shm/nginx.sock` — Unix socket `root:root`, mode `0666`. Любому локальному процессу, имеющему доступ к этому path/mount namespace, потенциально разрешено подключение. Не менять mode вслепую, поскольку socket используется Xray fallback; перед production проверить ожидаемого peer и границу доверия PROXY header, затем спроектировать минимальные права/доступ. Не включать глобальное доверие ко всем Unix sockets.

**Ограничение baseline:** runtime-состояние зафиксировано частично. Перед установкой MTProxyL нужно ещё сохранить полный read-only baseline: все TCP/UDP listeners, systemd units, `docker inspect` network modes/mounts, UFW/nftables rules, ownership всех целевых портов и проверенный recovery point/provider console. Не копировать секреты и содержимое env-файлов в отчёт.

| Этап | Статус | Условие завершения / блокировка |
|---|---|---|
| 0. Свежий VPS baseline + recovery point | **PARTIAL — disposable VM базово установлена** | Уже зафиксированы Panel/DB/Valkey health, Node Online, `:443` → `rw-core`, отсутствие `:1443`, свободный `:80` по validation. До следующих изменений снять `ss -lntup`, systemd, Docker inspect, UFW/nftables, владельцев `:80/:443/:1443/:24443/:24444`; подтвердить provider console и snapshot/backup recovery. |
| 1. Xray dedicated inbound | **PARTIAL — operator reports Node/Squad enabled; independent runtime acceptance pending** | Управляемое добавление в выделенный тестовый профиль `StealConfig` ранее сообщило `Applied: ACTIVE`; backup: `/var/lib/server-deployment/remnawave/config-profile-backups/haproxy-xray-inbound-add-20261210T234922Z.json`. Оператор подтвердил включение `Steal-Haproxy` в Node Core Configuration и те же Internal Squad(s), что у `Steal`; переданный `ss` показал `127.0.0.1:1443` и сохранённый `:443`, оба под `rw-core`. Это не заменяет независимую проверку Node Online/heartbeat, API read-back, внешней недоступности 1443, отсутствия публикации 1443 через Hosts/subscriptions и VLESS/REALITY/PROXY-трафика. Исходный публичный inbound не менять.
| 2. Временный SNI bootstrap `:24444` | **BLOCKED BY STAGE 1 ACCEPTANCE — MTProxyL install pending** | После независимой проверки Node heartbeat, listener exposure и PROXY-контракта установить только закреплённый MTProxyL wrapper в disposable VM. Проверить Remnawave SNI → Xray и FakeTLS → Telemt реальным клиентом; отдельно direct MTProto и Selfmask. WEB shared-mode пока выключен. После возможного будущего перехода на общий WEB ingress мигрировать bootstrap default backend с direct `:24443` на private PROXY-aware MTProto endpoint. |
| 3. Native MTProxyL shared WEB | **Read-only preflight + offline renderer implemented; live activation blocked** | Требуются завершённые stage 1–2, сохранённые pre-WEB settings/config snapshots, точные pinned upstream blob hashes, WEB DNS/certificate, готовность static listener и реальная disposable-VM проверка renderer/rollback. Не запускать `mtproxyl web enable` до этих gates. |
| 4. Инспектор нативной HAProxy-схемы | **Implemented; mocked CI PASS; live acceptance pending** | Mocked acceptance проверяет endpoint-порты, `send-proxy` / `accept-proxy`, SNI precedence, Selfmask, listener owner и read-only behavior. CI — только тест кода; на этой VM HAProxy ещё не установлен. |
| 5. Temporary bootstrap + WEB local acceptance | **NOT RUN** | После stage 2 проверить Remnawave SNI → Xray и Telegram/FakeTLS через bootstrap `:24444`; отдельно direct MTProto и Selfmask. После WEB enable Telemt переезжает с direct `:24443` на private `WEB_MTPROXY_PORT`, а bootstrap backend должен перейти на этот loopback endpoint с `send-proxy`. WEB listener `:15080` и TLS receiver `:15444` проверять отдельно. |
| 6. Disposable-VM rehearsal | **IN PROGRESS — dual listeners and Squad enabled by operator report; traffic and rollback gates pending** | Panel + Node установлены, API token настроен; `Steal-Haproxy` сохранён в выделенном Config Profile, оператор подтвердил Node Core Configuration и Internal Squad membership, `ss` показал оба listeners. Независимый heartbeat/read-back, external isolation, Host/subscription exposure, PROXY negotiation, MTProxyL/HAProxy installation, traffic tests, fault injection and rollback acceptance ещё не выполнены. Продолжать только на disposable VM, не на production VPS. |
| 7. Cutover Manager | **Design in PR #17; apply-code not implemented** | Read-only audit → verified backup → offline render/rebase + candidate → typed maintenance confirmation → supported Remnawave change → HAProxy bind `:443` → verify. No `kill rw-core`, no direct edits to generated Xray config. |
| 8. Public `:443` cutover | **BLOCKED** | Requires passing disposable-VM rehearsal, fresh full baseline, exact Xray/Host read-back, valid WEB certificate, tested renderer/rebase, out-of-band access and rollback. Remnawave Host stays on existing public inbound; never expose `:1443`. |
| 9. Rollback and final acceptance | **NOT RUN** | Restore Xray `:443`, MTProxyL settings/Telemt, previous HAProxy custom config, services.env flags and only firewall rules created by this operation. Record real client evidence. |


### Зафиксированная стратегия Remnawave inbound: два на репетиции → один после приёмки

Решение для этой репетиции — **вариант B**. Не преобразовывать основной публичный inbound сразу. Сначала добавить второй inbound, провести тестирование параллельно со старым, выполнить cutover и только после успешной эксплуатации консолидировать Config Profile до одного inbound.

#### Фаза B1 — параллельная репетиция

- Исходный `Steal` остаётся публичным `*:443`, принимает обычный VLESS/REALITY и **не** включает `acceptProxyProtocol`.
- Управляемый helper добавляет `Steal-Haproxy` на `127.0.0.1:1443` с `streamSettings.sockopt.acceptProxyProtocol=true`. REALITY-параметры клонируются из исходного inbound; исходный inbound не переписывается.
- Config Profile должен быть назначен только предназначенной disposable/test Node. Если Profile общий с другими Node, остановиться и подготовить отдельный тестовый Profile.
- После сохранения Profile отдельно включить `Steal-Haproxy` на тестовой Node и в тех же Internal Squad(s), где доступен `Steal`. Проверить read-back после перезапуска Node и подтвердить одновременно `*:443` и `127.0.0.1:1443`.
- Во время bootstrap Host остаётся привязан к старому `Steal`. Тестовый HAProxy SNI-вход на `:24444` используется только для проверки маршрута к loopback Xray backend; это не является утверждением, что native shared-WEB режим MTProxyL поддерживает публичный WEB на `:24444`.
- До перехода далее нужны полноценные клиентские проверки VLESS/REALITY через HAProxy с PROXY Protocol, direct VLESS через старый inbound, fallback, SNI precedence и доказательство, что порт `:1443` недоступен извне.

#### Фаза B2 — cutover на HAProxy

- Только после успешной локальной и клиентской приёмки HAProxy получает публичный `:443`; старый Xray listener `Steal` освобождает этот порт.
- `Steal-Haproxy` остаётся Xray backend на `127.0.0.1:1443`. Host переводится на этот inbound с сохранением внешнего порта `443`; порт `1443` никогда не публикуется.
- Старое определение `Steal` временно сохраняется в Config Profile как rollback-кандидат, но не должно активировать публичный Xray listener после cutover. Не удалять его до завершения cutover acceptance и проверки восстановления.

#### Фаза B3 — отдельная консолидация до одного inbound

Это отдельная операция после успешного cutover и подтверждённой стабильной работы, а не часть первоначального переключения:

1. Снять свежие резервные копии Config Profile и зафиксировать фактические привязки Node, Internal Squad(s), Hosts и используемых subscription templates.
2. Подтвердить, что Host использует loopback backend inbound, а внешний endpoint остаётся публичным `:443` на HAProxy.
3. Удалить из Config Profile только старый прямой `Steal` на публичном `:443`. Единственным Xray inbound остаётся бывший `Steal-Haproxy` на `127.0.0.1:1443` с `acceptProxyProtocol=true`.
4. Для снижения риска на первом проходе сохранить тег `Steal-Haproxy`. Переименование его в `Steal` — необязательная отдельная миграция: выполнять её только после инвентаризации и согласованного обновления всех ссылок в Hosts, Squads и других объектах Remnawave.
5. Проверить весь итоговый Config Profile через Xray config-test, выполнить API read-back и проверить Node Online, единственный listener `127.0.0.1:1443`, отсутствие Xray listener на публичном `:443` и реальные клиентские подключения через HAProxy.
6. Проверить rollback отдельно: восстановление прежнего Profile с двумя inbound само по себе не должно занимать `:443`, пока HAProxy владеет публичным портом. Возврат прямого Xray `:443` разрешён только после согласованного освобождения порта HAProxy.

**Граница реализации:** текущий `lib/routing/haproxy_xray_inbound.py` умеет безопасно добавить и удалить именно управляемый loopback inbound. Его операция `remove` удаляет `Steal-Haproxy`, поэтому **её нельзя использовать для фазы B3**. Консолидация требует отдельной транзакции/команды с собственным preview, полным backup, проверкой ссылок, Xray config-test, optimistic concurrency, PATCH/read-back и тестами на drift/rollback. До реализации и проверки этой отдельной операции фазу B3 выполнять вручную через поддерживаемые действия Remnawave нельзя.

Текущий операторский checkpoint B1 (2026-12-12): `Steal-Haproxy` ранее добавлен в выделенный Config Profile `StealConfig`; helper сообщил `Applied: ACTIVE`. Оператор подтвердил активацию inbound в Node Core Configuration и в тех же Internal Squad(s), что и `Steal`. Переданный вывод `ss` показал `127.0.0.1:1443` и исходный `*:443`, оба под одним `rw-core`. Это подтверждает наличие обоих listeners на момент снимка, но не закрывает независимую проверку Node Online/heartbeat, внешней недоступности :1443, отсутствия публикации через Hosts/subscriptions, protocol-level PROXY negotiation и клиентского трафика. HAProxy/MTProxyL не приняты; `XRAY_SEND_PROXY=0`, публичный :443 cutover не выполнялся.

### Найденные несоответствия в installer orchestration — добавить в кодовый backlog

1. **API voluntary skip в Extended отображается как failure.** В `modules/11-remnawave-api.sh` пользовательский отказ возвращает upstream status 10, но обычная ветка Extended затем завершает модуль с кодом 11. Исправить так, чтобы только Extended+ трактовал отказ как блокирующую ошибку, а Extended сохранял семантику voluntary skip (код 10). Добавить regression для обоих профилей.
2. **Proxy-stack skip отображается как success.** В `install.sh` helper `run_optional_stage()` превращает exit 10 от `modules/15-proxy-stack.sh` в exit 0. Внешний orchestrator поэтому выводит «успешно» и не добавляет этап в список skipped. Сохранить distinguishable skip status между дочерним stage runner и `installer/main.sh`; добавить regression, подтверждающий, что отсутствие `MTPROXYL_INSTALLER_LOCAL` отображается именно как пропуск, а не успешная установка.

Эти два пункта — ошибки статуса/отчётности, не доказательство повреждения Panel/Node. Их нужно исправить и прогнать fast + integration CI до следующей финальной версии PR.

### Upstream lifecycle constraints — pinned 1.8.21

1. **WEB port is not a temporary-port feature.** For the embedded `FRONT_SERVER=haproxy` path, `web_frontend_has_haproxy()` does not select the external-HAProxy path. `web_public_port()` therefore resolves to `PROXY_PORT`, and `web_port_is_443()` rejects anything except 443. Do not mark WEB shared mode as tested on `:24443` or publish client links for that port as standard WEB acceptance.

2. **WEB enable does not refresh a custom HAProxy config.** With `NGINX_CUSTOM_ENABLED=true`, `_selfmask_configure_nginx()` delegates to `front_configure_alt()`, which merely validates and reactivates the existing custom file. The new `mtproxyl_web_tls` / `mtproxyl_web` sections are not automatically merged into it.

3. **Do not call `mtproxyl selfmask nginx-config reset/recreate` from the manager.** Upstream `nginx_custom_reset()` backs up the custom file to `.bak`, replaces it wholesale with generated config and activates it. That destroys Server Deployment's managed Remnawave/bootstrap blocks and can apply an unreviewed config immediately.

4. **Offline renderer is implemented; live rehearsal remains a gate.** `checks/mtproxyl-offline-render.py` runs only the pinned native HAProxy config renderer functions in an isolated Bash process, sources no `settings.conf`, does not call MTProxyL lifecycle commands, and never writes/reloads the active config. It verifies six source blob hashes, uses separate `--baseline-settings` and `--baseline-config` snapshots taken **before changing `PROXY_PORT` or enabling WEB**, requires the active custom config to remain byte-identical to that snapshot, checks that only the explicit WEB transition keys changed, and compares the old config with the pinned WEB-disabled upstream render. It then patches only Server Deployment's Remnawave SNI route and the managed bootstrap Telemt server, validates the full candidate topology (including bootstrap ACL/route/default order and TCP modes, WEB/MTProto PROXY contract, Selfmask site/static routing and public versus loopback listener scope), checks the live `mtproxyl-static` listener, runs the exact installed HAProxy binary with `-c`, rechecks input hashes, and publishes a new 0600 candidate with a no-overwrite atomic link. It does not apply that candidate. Mocked regression coverage is in `tests/mtproxyl-offline-render.py`; latest push and PR CI both passed (runs [#48425781890](https://github.com/brusvv/server-deployment/actions/runs/48425781890), [#48425791104](https://github.com/brusvv/server-deployment/actions/runs/48425791104)). Disposable-VM proof against the real installed source/HAProxy/Telemt is still required.

5. **Bootstrap Telemt backend migration:** after successful `web enable`, MTProxyL moves MTProto from the bootstrap direct listener `:24443` to private `WEB_LISTEN_ADDR:WEB_MTPROXY_PORT` (normally `127.0.0.1:15443`) with PROXY enabled. Any surviving `:24444` SNI bootstrap route must be updated to this loopback endpoint with `send-proxy`; leaving the old direct backend is a known regression.

6. **Certificate path / port 80:** with Selfmask enabled and no valid certificate covering WEB hostname(s), upstream `_web_obtain_cert()` may call `front_start_acme()`. For `FRONT_SERVER=haproxy`, this temporarily activates an ACME-only HAProxy config on :80, interrupting existing HAProxy custom listeners such as :24444. Xray public :443 remains a separate listener, but the bootstrap listener can be interrupted. Before activation, verify DNS, UFW/provider reachability on TCP/80, certificate SANs and a tested restoration of the prior HAProxy config.

7. **Staging versus public acceptance:** before cutover, WEB can be checked through its private Telemt listener and a candidate-only local/test HAProxy configuration on an alternate test port in a disposable VM. That is not official external WEB acceptance. The real client-facing WEB/SNI path must be verified after the final HAProxy bind owns public :443.

8. **There is no upstream read-only WEB dry-run.** Pinned MTProxyL 1.8.21 exposes `web status`, `web enable` and `web disable`, but no `web check` command. The manager must not use `web enable` as a preflight because it saves settings, may obtain/renew certificates, regenerates the Telemt config, restarts the engine and reactivates the configured frontend. Server Deployment now has `checks/mtproxyl-web-preflight.py`; it is a read-only local gate, not an upstream dry-run or cutover authorization. It verifies the pinned version/commit marker **and exact Git blob hashes** for the six reviewed MTProxyL source files, required explicit settings (including `WEB_ENABLED=false` and `WEB_LAYOUT=shared`), loopback WEB bind, target `:443`, bootstrap/Telemt/Xray listener state, DNS A and certificate/key/SAN/expiry, protection side effects, private port availability, active HAProxy syntax and systemd identity. Mocked tests verify no file changes and negative cases. It does not prove provider-side inbound TCP/80, full IPv6/CDN behavior, real ACME issuance or real WEB traffic. Run it only as a read-only gate; require fresh live backup and maintenance confirmation before any mutating command.

### Offline renderer — порядок использования и обязательные снимки

Снимки нужно снять **до staging `PROXY_PORT=443` и до `mtproxyl web enable`**:
- `settings.conf` в состоянии `WEB_ENABLED=false`, `PROXY_MODE=mtproto`, прежний `PROXY_PORT=24443`;
- активный `haproxy-custom.cfg` с единственной полной парой bootstrap markers.

Хранить оба файла вне перезаписываемых MTProxyL путей, root-only, с контрольными суммами. После WEB activation custom-конфиг должен остаться byte-identical; если изменился — renderer блокирует работу. Baseline settings используется для воспроизведения исходного WEB-disabled config; target settings — для WEB-enabled candidate. Допустимый diff между snapshots ограничен `WEB_ENABLED`, `PROXY_MODE`, `PROXY_PORT` и возможной инициализацией `WEB_FP_SEED`.

Пример запуска после успешного pre-enable gate и WEB activation на Disposable VM (пути snapshot подставляются из проверенной recovery-копии):

```bash
sudo python3 checks/mtproxyl-offline-render.py \\
  --mtproxyl-dir /opt/mtproxyl \\
  --settings /opt/mtproxyl/settings.conf \\
  --baseline-settings /root/mtproxyl-pre-web/settings.conf \\
  --domains config/domains.env \\
  --ports config/ports.env \\
  --services config/services.env \\
  --active-config /opt/mtproxyl/haproxy-custom.cfg \\
  --baseline-config /root/mtproxyl-pre-web/haproxy-custom.cfg \\
  --output /root/mtproxyl-candidates/haproxy-web-candidate.cfg \\
  --haproxy-binary /opt/mtproxyl-haproxy/sbin/haproxy \\
  --lets-encrypt-dir /etc/letsencrypt/live \\
  --show-diff
```

Candidate создаётся новым файлом с mode 0600; существующий путь не перезаписывается. Успех означает только `CANDIDATE READY`: он не даёт разрешения на reload/cutover. Diff необходимо просмотреть, после чего отдельно провести disposable-VM traffic/rollback acceptance.

### Проверки по уровням

| Уровень | Что запускать / проверять | Что доказывает |
|---|---|---|
| Unit / fixture | `python3 tests/mtproxyl-runtime-inspect.py`, `python3 tests/mtproxyl-web-preflight.py` и `python3 tests/mtproxyl-offline-render.py` | Runtime inspector: HAProxy/PROXY endpoint mapping и owner checks. WEB preflight: source blob pinning, pre-enable settings, DNS/cert/port/systemd gates и no-mutation. Offline renderer: pinned source, candidate topology, bootstrap migration, static listener, exact HAProxy syntax and no-apply behavior. |
| Fast CI | `sudo bash tests/ci-fast.sh` | Parser/source contracts и быстрые регрессии. |
| Integration CI | `sudo bash tests/ci-integration.sh` | Mocked orchestration/filesystem acceptance; это не live VPS acceptance. |
| Target-VPS read-only | `sudo ./install.sh --check --stage haproxy-bootstrap` и runtime inspector | Реальные local paths, systemd, listeners и TCP reachability; не включает WEB и не выполняет cutover. |
| Disposable VM | Настоящий pinned MTProxyL 1.8.21, его HAProxy `-c`, Telemt listeners и reboot/restore tests | Совместимость upstream lifecycle и конфигурации на реальном стеке. |
| Live external | Реальные VLESS/REALITY, Telegram, browser HTTPS; IPv4 и IPv6 отдельно | Фактическое прохождение протоколов и client-IP, не только TCP connect. |

**Не считать cutover-ready:** успешный `haproxy -c`, открытый порт, TCP connect к backend, Node Online или наличие SNI ACL по отдельности. Runtime inspector возвращает диагностический статус, а не разрешение на disruptive apply.


## Целевая схема

```text
Internet :443
  -> один MTProxyL-managed HAProxy (mtproxyl-haproxy.service)
       |-- REMNAWAVE_SNI_DOMAINS -> 127.0.0.1:1443 + send-proxy
       |                              -> Xray / REALITY fallback
       |-- WEB SNI -> backend mtproxyl_web_tls + send-proxy
       |              -> same HAProxy: frontend mtproxyl_web
       |                 127.0.0.1:WEB_TLS_PORT accept-proxy ssl
       |              -> Telemt WEB 127.0.0.1:WEB_LISTEN_PORT
       `-- default -> mtproxyl_mtproto + send-proxy
                      -> Telemt MTProto 127.0.0.1:WEB_MTPROXY_PORT

Same HAProxy process:
  - Selfmask TLS frontend 127.0.0.1:SELFMASK_NGINX_BACKEND_PORT
  - HTTP/ACME frontend :80 when Let's Encrypt is used
```

For the current one-host setup, the fastest supported path is to reuse MTProxyL's own HAProxy frontend (its **HAProxy MTProxyL** option), then let Server Deployment add the Remnawave SNI route to MTProxyL's custom config. A separate standalone HAProxy installer is not present in this repository.

## Архитектурное решение после проверки исходников MTProxyL

Использовать **MTProxyL-managed HAProxy** как общий SNI multiplexer на публичном TCP/443, а не вводить второй/отдельный HAProxy daemon:

- В MTProxyL выбрать встроенный frontend **HAProxy MTProxyL** (пункт 3 в меню Frontend WEB Proxy / держателя). Upstream lib/front.sh генерирует TCP frontend mtproxyl_public, WEB SNI route и default MTProto backend. Собственная служба — mtproxyl-haproxy.service; бинарник устанавливается MTProxyL под /opt/mtproxyl-haproxy.
- В проекте уже согласованы пути: /opt/mtproxyl/haproxy-custom.cfg, /opt/mtproxyl-haproxy/sbin/haproxy, mtproxyl-haproxy.service, /opt/mtproxyl/settings.conf. modules/05-haproxy.sh проверяет их, убеждается, что unit запускает ровно этот бинарник с этим конфигом, и отказывается менять чужой service/config.
- Для адаптера нужен MTProxyL FRONT_SERVER=haproxy и NGINX_CUSTOM_ENABLED=true. В MTProxyL сначала сгенерировать пользовательский HAProxy config из текущих настроек (Custom config → «Переписать актуальным», с backup .bak), затем включить Custom config. MTProxyL предупреждает, что после этого перестаёт автоматически пересобирать пользовательский файл при изменении его настроек; синхронизация делается вручную. Server Deployment может затем безопасно патчить именно этот файл.
- Не путать этот режим с External HAProxy (пункт 4) и командой mtproxyl web haproxy-config: последняя печатает отдельный WEB fragment для внешнего HAProxy, а не полный конфиг MTProxyL-managed frontend.

**Уточнение по pinned MTProxyL 1.8.21 (2026-12-09):** для единого встроенного HAProxy с сохранением Selfmask используется `FRONT_SERVER=haproxy`, `NGINX_CUSTOM_ENABLED=true`, `SELFMASK_ENABLED=true`, `WEB_LAYOUT=shared`, `PROXY_MODE=combined`. MTProxyL генерирует в том же HAProxy `mtproxyl_public`, `mtproxyl_web_tls`, loopback `mtproxyl_web` с `accept-proxy ssl`, `mtproxyl_mtproto` и `mtproxyl_selfmask`. В shared-mode `WEB_TLS_PORT` обычно 15444, `WEB_MTPROXY_PORT` 15443, `WEB_LISTEN_PORT` 15080. `WEB_FRONTEND=haproxy-nginx` — другая схема с `FRONT_SERVER=nginx` и внешним HAProxy; для этой однопроцессной схемы его не задавать. См. [SNI Cutover Manager design](SNI_CUTOVER_MANAGER_DESIGN.md) и точный [upstream lib/front.sh](https://github.com/Liafanx/MTProxyL/blob/10b789b29a079be295a3bf850660832716a8bb83/lib/front.sh), [lib/web.sh](https://github.com/Liafanx/MTProxyL/blob/10b789b29a079be295a3bf850660832716a8bb83/lib/web.sh).
- MTProxyL custom config manager требует включённый Selfmask или WEB Proxy, чтобы был исходный конфиг для генерации. Если на MTProxyL планируется только MTProto без WEB/Selfmask, это необходимо решить отдельно: штатный HAProxy frontend-holder может не быть создан.
- В текущем server-deployment нет автоматического MTProxyL installer или pinned MTProxyL commit. modules/04-mtproxyl.sh выполняет только передачу управления проверенному локальному installer-файлу. До установки следует записать путь, SHA-256 и commit/версию этого installer.
- В текущей ветке parser `lib/haproxy_config.py` уже поддерживает opt-in `--xray-send-proxy 0|1`: при `1` он добавляет `send-proxy` только к `backend remnawave_xray`, при `0` удаляет `send-proxy` / `send-proxy-v2` только из этой managed server line. MTProto/WEB PROXY options сохраняются. Значение по умолчанию — `0`.
- В `config/services.env` добавлены `XRAY_SEND_PROXY=0` и `XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=0`. HAProxy stage требует для включения PROXY сразу три условия: `XRAY_SEND_PROXY=1`, `XRAY_LISTENER_REQUIRED=1` и явное подтверждение `XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1`. Последнее — операторская отметка, а не автоматическая проверка Config Profile: выставлять её только после сохранения `streamSettings.sockopt.acceptProxyProtocol=true` в loopback inbound и подтверждённого restart/redeploy Node.
- Добавлен regression test: send-proxy opt-in, повторное применение без дубликатов, выключение, очистка также старого `send-proxy-v2` на Remnawave backend и сохранение PROXY options у MTProto/WEB. Это проверка parser logic; реальный HAProxy reload и end-to-end client-IP пока не проходили.
- **Сохранение исходного IP ещё не подтверждено live:** текущий inbound `StealConfig` имеет `sockopt={}`. До cutover оставить оба флага равными `0`; после подготовки Xray loopback inbound `127.0.0.1:1443` с `acceptProxyProtocol=true` можно согласованно включить оба флага.

Regression evidence (2026-12-08):
- GitHub Actions workflow `shell checks`, run [#48105586719](https://github.com/brusvv/server-deployment/actions/runs/48105586719), completed with success for code commit `27c63783c2a03fea457e9f454c22dbcfe4a23035`.
- Fast/static job: PASS, including `HAProxy discovery and config patch tests passed` and `Optional Xray SNI and PROXY protocol regressions passed`.
- Integration/filesystem job: PASS, including the HAProxy stage readiness/rollback guard and the broader installer/integration regressions.
- Scope limitation: tests exercise parser output, opt-in/off behavior, idempotency, and stage guards. They do not validate a live Xray PROXY listener, an actual HAProxy reload on this VPS, REALITY fallback source-IP propagation, or IPv4/IPv6 end-to-end behavior.

- acceptProxyProtocol и HAProxy send-proxy должны включаться согласованно. Сейчас в фактическом inbound StealConfig sockopt пустой, поэтому не включать send-proxy и не запускать cutover до подготовки Xray inbound.
- REMNAWAVE_SNI_DOMAINS должен содержать все нужные Remnawave имена, которые сейчас обслуживает fallback/Nginx. В зафиксированном live snapshot это api.blockverse.pl, sync.blockverse.pl, storage.blockverse.pl; WEB hostname остаётся отдельным WEB_DOMAIN. Не ограничиваться только REALITY serverNames: HAProxy должен направить на Xray и те SNI, которые должны попасть в Nginx fallback.
- После подготовки loopback inbound и согласования PROXY protocol existing stage sudo ./install.sh --run --stage haproxy сможет применить SNI route, проверить config через haproxy -c, сделать backup и reload точного MTProxyL unit. Он не устанавливает MTProxyL и не меняет Config Profile.

Upstream source review:
- [MTProxyL frontend generator](https://github.com/Liafanx/MTProxyL/blob/6b53d47f5f8bd74a0d152d6252a4c45ff89777f0/lib/front.sh)
- [MTProxyL custom-config lifecycle](https://github.com/Liafanx/MTProxyL/blob/6b53d47f5f8bd74a0d152d6252a4c45ff89777f0/lib/selfmask.sh)
- [MTProxyL WEB fragment generator](https://github.com/Liafanx/MTProxyL/blob/6b53d47f5f8bd74a0d152d6252a4c45ff89777f0/lib/web.sh)

## Порядок установки — строго последовательно

### 0. Baseline и резервная точка
- Зафиксировать Ubuntu/kernel, IP, маршруты, DNS, MTU.
- Снять `ss -lntup`, systemd services, Docker containers/images/networks/volumes.
- Сохранить UFW/nftables/iptables и конфиги с правами/владельцами/checksum.
- Проверить доступ к Panel/Node и доступность управления VPS.
- Подготовить и проверить recovery point. Архив проекта не является полным backup VPS/DB/Docker volumes.
- **Gate:** не продолжать, пока не выяснен владелец публичного TCP/UDP 443 и не проверено восстановление.

### 1. Remnawave Panel + Node
- Установить базовый стек Standard/Extended.

#### Чистый baseline eGamesAPI 3.8.4 (Panel + Node на одном VPS)
Закреплённый в `modules/02-remnawave.sh` commit `93e6631aae5f7bff28eadfc45faab43150cc22c6` создаёт Compose с `network_mode: host` у `remnanode` и `remnawave-nginx`. В этой схеме:
- `rw-core` внутри `remnanode` занимает host `*:443` после включения Node/Xray;
- `rw-node` внутри `remnanode` слушает Node control port `*:2222` (`NODE_PORT=2222`);
- `remnawave-nginx` использует `/dev/shm/nginx.sock` с `ssl proxy_protocol`, а не публичный TCP/443;
- `docker ps` обычно не показывает `PORTS` для двух host-network контейнеров. Это ожидаемо и не означает, что listener отсутствует;
- eGamesAPI добавляет UFW правило для TCP/2222 от `172.30.0.0/16`; действующее firewall состояние всё равно проверяется на самом VPS.

До переноса входящего TCP/443 зафиксируйте `docker inspect` network modes, `ss -lntp`, процессы внутри `remnanode`, UFW/nftables и Node online status. `XRAY_LOOPBACK_HOST=127.0.0.1` / `XRAY_LOOPBACK_PORT=1443` в проектных defaults — только ожидаемая цель будущего HAProxy backend: это **не** означает, что чистый eGamesAPI уже слушает `127.0.0.1:1443`. Сначала нужен отдельный поддерживаемый Xray/Remnawave listener и protocol-level probe на loopback, при этом Node должна оставаться online.


- Проверить контейнеры Panel, DB, Redis/Valkey, reverse proxy, subscription, Node и health.
- Проверить HTTPS Panel, subscription endpoint, регистрацию и online-состояние Node.
- Проверить Xray и применение конфигурации, затем restart/reboot.
- Не устанавливать HAProxy поверх существующего Xray listener на `*:443`.

#### Firewall и внутренний Nginx socket: подтверждённый снимок 2026-12-08

В live read-only проверке UFW был `active`, с defaults `deny (incoming)`, `allow (outgoing)`, `deny (routed)`. Входящие правила: TCP/22 и TCP/443 — `Anywhere` для IPv4 и IPv6; TCP/2222 — только source `172.30.0.0/16`. `nft list ruleset` подтвердил это правило в `ufw-user-input`; его счётчик в момент проверки был 184 packets / 11040 bytes. UFW/NFT состояние нужно переснимать непосредственно перед каждым применением: counters сбрасываемы, а правила могут измениться.

`/dev/shm/nginx.sock` проверен как Unix socket и существовал. TCP/80 listener в полном `ss -lntp` snapshot не найден, отдельного `80/tcp ALLOW` в UFW также не было. Поэтому действующий HTTPS подтверждён, но HTTP-01 и HTTP redirect не следует включать до отдельного проектирования listener, UFW rule и проверки ACME пути. IPv6 allow для 443 не доказывает, что Node слушает IPv6 или что IPv6-маршрут провайдера работает.

Не редактировать напрямую таблицы `ip filter` / `ip6 filter`, помеченные `iptables-nft`: ими управляет UFW. `deny (routed)` не требуется менять для локального HAProxy → loopback Xray пути без отдельного доказательства необходимости forwarded traffic. Firewall правило `2222` допускает всю Docker-подсеть, а не только отдельный Panel container IP; это известная ширина текущего eGamesAPI правила.

Полный датированный runtime snapshot и команды повторного аудита находятся в [Remnawave runtime runbook](../04_platform/REMNAWAVE_RUNTIME_AND_RECOVERY.md#фактический-read-only-baseline-vps-2026-12-08).


### 2. Сетевой адаптер Xray
- Изучить реальный inbound и текущие listeners.
- Подготовить отдельный Xray listener `127.0.0.1:1443` с согласованными transport/security/settings.
- Проверить config validation, `ss`, локальное соединение и protocol-level probe.
- Убедиться, что Node остаётся online и управляется через Panel.
- Помнить: этап network adapter в проекте — guided/manual hand-off, а не доказательство автоматического изменения Config Profile.
- **Gate:** публичный 443 не освобождать, пока loopback listener не доказан и не подготовлен rollback.

#### Nginx configuration source-of-truth and safe edit lifecycle

Live bind inspection and the pinned eGamesAPI source confirm that the mounted host file is `/opt/remnawave/nginx.conf`, mounted read-only in the container as `/etc/nginx/conf.d/default.conf`. eGamesAPI 3.8.4 (commit `93e6631aae5f7bff28eadfc45faab43150cc22c6`) generates the base file inline from a heredoc in `src/nginx/install_panel_node.sh`; it is not generated at Nginx container startup and is not stored as a separate template file. The full installer path can recreate the base file, so do not rerun it to apply a focused header adjustment.

The pinned source has multiple live-file consumers/editors: Panel upgrade backs `nginx.conf` up; Panel Access makes a guarded in-place 8443 edit; Xray Checker and NetBird add/remove their own marker blocks with validation/rollback. Preserve these blocks and use the host file as the edit target. Because it is a single-file bind mount, avoid `sed -i`/atomic replacement that changes the host inode; follow the project's same-inode write pattern (temporary file, then `cat temp > /opt/remnawave/nginx.conf`), backup first, run `nginx -t`, then reload. Do not overwrite the config wholesale.

The generator itself confirms the current header mismatch: Panel vhost uses `$remote_addr` / `$proxy_add_x_forwarded_for`, while subscription vhost uses `$proxy_protocol_addr`. A future minimal change must preserve auth maps, OAuth locations, certificate references, and all marker-managed blocks. The `0666` socket permission/trust-boundary issue remains unresolved; this does not authorize global `set_real_ip_from unix:`.

See [runtime provenance and live-edit lifecycle](../04_platform/REMNAWAVE_RUNTIME_AND_RECOVERY.md#provenance-and-update-lifecycle-of-optremnawavenginxconf-egamesapi-384-2026-12-08).

#### Подтверждённый inbound `StealConfig` и PROXY protocol gate (2026-12-08)

Read-only снимок Config Profile `StealConfig`: один inbound `Steal`, VLESS/TCP/REALITY, port 443; `listen` отсутствует (Xray default `0.0.0.0`); REALITY `dest=/dev/shm/nginx.sock`, `xver=1`, serverName `storage.blockverse.pl`; `streamSettings.sockopt` и `settings.fallbacks` отсутствуют.

Отсюда следуют обязательные условия:

- Будущий Xray backend должен явно слушать `127.0.0.1:1443`, иначе отсутствие `listen` оставит bind на всех интерфейсах.
- HAProxy → Xray должен использовать один согласованный режим PROXY protocol. Для Xray `acceptProxyProtocol=true` означает обязательный PROXY v1/v2 header от каждого TCP peer на этом listener. HAProxy backend server должен включать `send-proxy` либо `send-proxy-v2`; обычное соединение без заголовка не совместимо.
- Текущий REALITY `xver=1` работает в обратном направлении — Xray → `/dev/shm/nginx.sock`. Он не включает приём PROXY protocol от HAProxy.
- Не активировать `acceptProxyProtocol` на текущем публичном inbound до совместного cutover: иначе прямые клиенты, не присылающие PROXY header, перестанут подключаться.
- Сохранение исходного client IP через весь путь не считать подтверждённым по конфигурации. Проверить фактический remote IP в Nginx для IPv4 и IPv6; есть Xray issue reports #5545 (downstream fallback proxy metadata) и #5540 (IPv6 PROXY address parsing). #5545 относится к VLESS fallback, а не доказывает идентичный дефект именно для REALITY `dest`, поэтому это тестовый риск, не установленный факт.
- Nginx baseline (2026-12-08): все четыре vhost слушают `unix:/dev/shm/nginx.sock ssl proxy_protocol`; оба realip-модуля скомпилированы, но `nginx -T` не содержит `set_real_ip_from` и `real_ip_header`. `api.blockverse.pl` передаёт `X-Real-IP $remote_addr` и `X-Forwarded-For $proxy_add_x_forwarded_for`, поэтому в конфигурации нет явной передачи `$proxy_protocol_addr` до Remnawave backend. `sync.blockverse.pl` передаёт `$proxy_protocol_addr` напрямую в оба заголовка. `storage` не показал `proxy_pass`, default vhost отклоняет неизвестный SNI. Socket имеет `mode 0666 root:root`. Не добавлять `set_real_ip_from unix:` вслепую: Nginx трактует `unix:` как доверие ко всем UNIX-domain sockets, а не только к этому пути; сначала ограничить доступ к socket и подтвердить trust boundary. Более узкий design candidate — передавать `$proxy_protocol_addr` только в headers затронутого vhost, после нахождения источника/шаблона eGamesAPI и проверки backend behavior. См. [Nginx runtime snapshot](../04_platform/REMNAWAVE_RUNTIME_AND_RECOVERY.md#nginx-vhost-forwarding-and-unix-socket-permissions-2026-12-08) и [официальную документацию realip](https://nginx.org/en/docs/http/ngx_http_realip_module.html).
- Пустой `settings.clients` в API snapshot не считать признаком отсутствия Panel users: подтвердить effective config/runtime user injection отдельно.

Ссылки: [Xray Inbound](https://xtls.github.io/en/config/inbound.html), [Xray Sockopt](https://xtls.github.io/en/config/transports/sockopt.html), [Xray REALITY](https://xtls.github.io/en/config/transports/reality.html), [Xray Fallback with SNI](https://xtls.github.io/en/document/level-1/fallbacks-with-sni.html), [HAProxy send-proxy](https://www.haproxy.com/documentation/haproxy-configuration-manual/new/1-8r1/).

### 3. MTProxyL / Telemt
- До запуска локального инсталлятора записать источник/путь, версию или commit, выбранный engine.
- Зафиксировать unit/service name, config/secret paths (значения секретов не копировать), bind addresses, TCP/UDP ports, backend и firewall changes.
- Проверить executable/version, enabled+active, startup logs, фактические sockets и адреса bind.
- Проверить локальный protocol/backend probe и внешний probe, если он предусмотрен.
- Проверить restart и reboot; убедиться, что сервис не занял публичный 443 неожиданно.
- Текущая интеграция репозитория — hand-off локальному операторскому инсталлятору, а не управляемая установка с pin версии.
- **Gate:** не конфигурировать HAProxy на предполагаемый порт; сначала подтвердить реальный backend.

### 4. HAProxy discovery и конфигурация
- Использовать согласованную выше схему: MTProxyL-managed HAProxy — владелец публичного TCP/443 и SNI multiplexer; Server Deployment — guarded editor пользовательского HAProxy config.
- Текущая `modules/05-haproxy.sh` не устанавливает MTProxyL/HAProxy и не создаёт базовый frontend. Она ожидает активные MTProxyL `settings.conf`, custom HAProxy config, binary и systemd unit; в `settings.conf` должны быть `FRONT_SERVER=haproxy` и `NGINX_CUSTOM_ENABLED=true`.
- Для варианта с независимым standalone HAProxy потребовался бы другой installer/service/config lifecycle; он не является текущим путём интеграции и сейчас не нужен для переиспользования имеющегося MTProxyL mux.
- Сохранить исходный HAProxy config.
- Найти все frontend/backend, bind lines, default_backend, server targets, health checks, redirect/ACME rules и неуправляемые правила.
- Проверить intended public ports и реальные backend endpoints.
- Настроить Xray backend на `127.0.0.1:1443`, MTProxyL backend — на фактический listener Telemt/MTProxyL.
- Проверить TCP mode, protocol options, health checks, SNI/ALPN, TLS termination/passthrough, IPv4/IPv6.
- Убедиться, что чужие frontend/backend правила сохранены.
- Проверить повторное применение (idempotency).
- Проверить сценарий включить redirect -> очистить redirect domains -> убедиться, что старые managed redirect/ACME rules удалены (AUD-15).
- Проверить отсутствующий default backend: ожидается контролируемая ошибка, не IndexError (AUD-16).
- Выполнить `haproxy -c -f <effective-config>` до reload. Это необходимая, но недостаточная проверка.

### 5. Перенос публичного 443 на HAProxy
- Убедиться в наличии out-of-band console/альтернативного SSH доступа.
- Освободить `*:443` у прежнего Xray listener.
- Подтвердить, что Xray продолжает слушать `127.0.0.1:1443`.
- Запустить/reload HAProxy и проверить, что именно он владеет нужным public TCP port.
- Повторно проверить Panel <-> Node management и работу всех сервисов.
- Не делать blind stop/start по единственному SSH-каналу.

### 6. Функциональные и отказные проверки
- Отдельно проверить HAProxy -> Xray loopback и HAProxy -> MTProxyL backend.
- Проверить SNI routing, HTTP redirect и ACME HTTP-01, если включены.
- Проверить backend unavailable/recovery, reload с валидной конфигурацией, отказ на invalid config.
- Проверить rollback после failed reload и фактическую readiness после rollback.
- Проверить TCP и UDP там, где это требуется конкретным MTProxyL engine/config.
- Проверить повторный запуск адаптера, reboot и восстановление всех listeners.
- Зафиксировать local и external probes. Один `haproxy -c` не означает функциональный PASS.

### 7. Xray routing и HAPP — только в конце
- Проверить порядок routing rules, DIRECT/BLOCK, WARP/MASQUE, DNS, IPv4/IPv6.
- Затем проверить HAPP subscription и реальное подключение.
- Подтвердить egress IP для каждого тестового назначения.

## Чек-лист HAProxy

| ID | Проверка | Ожидаемый результат |
|---|---|---|
| HP-01 | Port discovery | Верно определены занятые TCP/UDP ports |
| HP-02 | Реальный MTProxyL config | Корректно распознаны frontend/backend |
| HP-03 | IPv4/IPv6 binds | Разбираются без порчи конфигурации |
| HP-04 | Нет ожидаемого default backend | Контролируемая диагностическая ошибка |
| HP-05 | Несколько/неоднозначные bind/server | Поддержаны или безопасно отклонены |
| HP-06 | Добавление redirect/ACME | Добавлены только managed rules |
| HP-07 | Очистка redirect domains | Старые managed rules удалены (AUD-15) |
| HP-08 | Повторное применение | Нет дублей, результат стабилен |
| HP-09 | Invalid config | Текущая рабочая конфигурация сохранена |
| HP-10 | Reload failure/rollback | Старая конфигурация восстановлена, readiness перепроверена |
| HP-11 | Backend health | Реальный probe успешен |
| HP-12 | Reboot | Все сервисы и listeners восстановлены |
| HP-13 | HAProxy → Xray PROXY | Xray принимает только согласованный PROXY v1/v2 header на loopback backend |
| HP-14 | Client IP passthrough | Реальный IP виден в Nginx fallback для IPv4 и IPv6; результат проверен end-to-end |
| HP-15 | Nginx real-IP handling | `proxy_protocol`, `set_real_ip_from` и `real_ip_header` согласованы и проверены |

## Чек-лист MTProxyL / Telemt

| ID | Проверка | Ожидаемый результат |
|---|---|---|
| MT-01 | Provenance | Источник и точная версия записаны |
| MT-02 | Installer result | Явный PASS/FAIL, hand-off не считается установкой |
| MT-03 | Config/startup | Сервис стартует с выбранной конфигурацией |
| MT-04 | Listener map | Слушает только ожидаемые адреса/порты |
| MT-05 | Backend probe | Локальная protocol-level проверка проходит |
| MT-06 | External probe | Внешняя доступность подтверждена, если нужна |
| MT-07 | Logs | Нет повторяющихся fatal/config errors |
| MT-08 | Restart/reboot | Сервис автоматически восстанавливается |
| MT-09 | HAProxy integration | HAProxy достигает реального backend |
| MT-10 | Failure/retry | Частичный отказ виден, повтор не дублирует unit/config |

## Связанные открытые findings
- AUD-02 P1 — strict validation может предупреждать вместо отказа при неактивных Xray/HAProxy.
- AUD-05 P2 — optional HAProxy skip должен отображаться как SKIPPED, не PASS.
- AUD-08 P2 — parser поддерживает ограниченную грамматику; нужен реальный MTProxyL template.
- AUD-09 P2 — MTProxyL installer передаётся оператором локально; provenance/version не закреплены.
- AUD-15 P1 — пустой redirect domains оставляет старые redirect/ACME rules.
- AUD-16 P2 — отсутствующий default backend может вызвать uncaught IndexError.
- AUD-18 P1 — нет безопасного resume/recovery после частичной eGamesAPI установки.

Новых AUD ID этот план не создаёт.

## Формат фиксации результата
Для каждого теста сохранять ID, Ubuntu/VM image, branch+commit SHA, версии компонентов и provenance, baseline, команду/действие, expected/actual, статус PASS/PARTIAL/FAIL/NOT TESTED, ссылку на redacted log и связанный AUD ID. Не сохранять токены, пароли, private keys, MTProxy secrets или credential-bearing env files.

## Ограничения
- Это план, не доказательство выполненной установки.
- В прежней архитектурной заметке был исторический snapshot: Xray владел `*:443`, HAProxy ещё не был установлен, `127.0.0.1:1443` отсутствовал. Состояние нужно переснять; не считать его актуальным автоматически.
- Реальная VPS, MTProxyL installer, production HAProxy reload, TCP/UDP probes и reboot при подготовке документа не выполнялись.
- Не менять исходники в рамках runtime acceptance без отдельно согласованного scope.

## WEB + Selfmask: separate domains and pre-cutover readiness gate

The WEB + Selfmask decision uses three independent hostname roles. Do not reuse the eGamesAPI Node hostname for MTProxyL Selfmask:

| Project setting | Purpose | HAProxy / traffic role |
|---|---|---|
| `PANEL_DOMAIN` | Remnawave Panel | Must be included in `REMNAWAVE_SNI_DOMAINS` and routed to Xray |
| `SUBSCRIPTION_DOMAIN` | Subscription endpoint | Must be included in `REMNAWAVE_SNI_DOMAINS` and routed to Xray |
| `SELFSTEAL_DOMAIN` | Remnawave Node / Selfsteal hostname | Must be included in `REMNAWAVE_SNI_DOMAINS` and routed to Xray |
| `WEB_DOMAIN` | MTProxyL WEB service | Separate SNI route to the WEB TLS frontend |
| `SELFMASK_DOMAIN` | MTProxyL Selfmask / FakeTLS masking hostname | Separate from WEB and Remnawave SNI; not the Remnawave Node hostname |

Example only (replace every name with a hostname you control):

```bash
PANEL_DOMAIN="api.example.net"
SUBSCRIPTION_DOMAIN="sync.example.net"
SELFSTEAL_DOMAIN="storage.example.net"
WEB_DOMAIN="cdn.example.net"
SELFMASK_DOMAIN="mask.example.net"
REMNAWAVE_SNI_DOMAINS="api.example.net sync.example.net storage.example.net"
```

The new `SELFMASK_DOMAIN` variable is optional for existing non-MTProxyL configurations, but required by the WEB + Selfmask readiness gate. The project sample explicitly distinguishes it from `SELFSTEAL_DOMAIN`. The generic domain preflight checks syntax and case-insensitive duplicate names; the MTProxyL readiness gate additionally compares the project values with MTProxyL's saved `SELFMASK_DOMAIN` and effective `WEB_DOMAIN`.

### MTProxyL activation is a live cutover, not offline preparation

**Do not follow an enable-first sequence while Xray still owns public TCP/443.** Inspection of the pinned MTProxyL source shows that several seemingly preparatory actions activate or restart the frontend:

- `selfmask setup` and `selfmask apply` finish by calling `_selfmask_configure_nginx`. When `FRONT_SERVER=haproxy`, this calls `front_configure_alt`, which writes the generated config and calls `_front_activate`.
- `_front_activate` validates the config, writes the unit, stops the previous MTProxyL frontend units, frees the required ports and restarts `mtproxyl-haproxy.service`. It does not coordinate with Remnawave's Xray service.
- WEB enable/apply goes through the same frontend configuration path when WEB uses the managed frontend.
- `mtproxyl selfmask nginx-config reset` and `on` are **not offline file operations**. Reset calls the frontend configuration path to generate a fresh config; enabling the custom config validates and activates it.
- When a new/renewal Let's Encrypt HTTP-01 certificate is actually needed (there is no valid existing certificate), a non-nginx frontend calls `_selfmask_open_public_ports` and `front_start_acme`. The helper attempts to open TCP/80 and TCP/443 in UFW (or firewalld/raw iptables), then starts a temporary HAProxy config on TCP/80. A valid existing certificate can skip this branch. Treat issuance as an automatic firewall change, not a read-only certificate check.

The behavior was first reviewed against the source snapshot used during initial integration, then cross-checked against current upstream `main` on 2026-12-08. The current-main files inspected were:
- [HAProxy activation and ACME frontend](https://github.com/Liafanx/MTProxyL/blob/b38e88033fb096d0230354077f1f186b35459709/lib/front.sh)
- [Selfmask setup, certificate flow and custom-config lifecycle](https://github.com/Liafanx/MTProxyL/blob/c342d49508b2f3ae74f3b5eaf52eafe6c62d638b/lib/selfmask.sh)
- [WEB shared/split layout and activation flow](https://github.com/Liafanx/MTProxyL/blob/f83f0ceb9cc0f8cbae4845500e14734bca28dd5/lib/web.sh)
- [WEB interactive menu](https://github.com/Liafanx/MTProxyL/blob/504b50ae4dc0d9e0a5b0bc9e4b78c2e625cfab7e/lib/tui_web.sh)

The current-main implementation retains the same live-activation and HTTP-01 firewall behavior described above.

The safe operational sequence for the current VPS is therefore:

1. **Before the maintenance window:** take an independent provider snapshot and database/volume backup. Keep the current public Xray inbound on `*:443` unchanged. Add a **second** Remnawave inbound on `127.0.0.1:1443` with a unique tag, copying the current VLESS/REALITY settings and credentials, preserving `dest=/dev/shm/nginx.sock` and `xver=1`, and adding `streamSettings.sockopt.acceptProxyProtocol=true`. Apply/restart the Node and prove both the original public inbound and the new loopback listener work. Do not enable PROXY reception on the public inbound.
2. **Install MTProxyL on a temporary port:** the project default is `MTPROXYL_BOOTSTRAP_PORT="24443"` in `config/services.env`. The Server Deployment hand-off checks that public TCP/80 and this bootstrap port are free. It deliberately permits the existing Xray listener on TCP/443 and prints its owner. In the MTProxyL install wizard choose **24443** at the “Порт прокси” prompt; in MTProxyL's argument installer use `--port 24443`. Do not choose 443 while Xray owns it. If 24443 is occupied, select another free port and update `MTPROXYL_BOOTSTRAP_PORT` before hand-off.
3. **Configure WEB + Selfmask while Xray still owns 443:** choose the built-in **HAProxy MTProxyL** frontend, not External HAProxy; enable Selfmask with the dedicated `SELFMASK_DOMAIN`; enable WEB with `WEB_LAYOUT=shared` and the separate `WEB_DOMAIN`. Keep MTProxyL `PROXY_PORT` at the temporary bootstrap port. MTProxyL's setup/apply workflows activate HAProxy rather than generating an offline config, but at this stage its public listener is on 24443 and does not contend with Xray on 443.
4. **Account for certificates and firewall side effects:** this adapter currently requires the generated `frontend mtproxyl_http` and is tested with Selfmask's Let's Encrypt mode. When a certificate is missing/invalid, MTProxyL's `_selfmask_open_public_ports` attempts to open TCP/80 and TCP/443 through UFW, firewalld or raw iptables, then starts a temporary HTTP-01 frontend on :80. This is a real host firewall mutation. Confirm provider-level TCP/80 reachability first, then audit firewall state after setup. Do not assume the MTProxyL helper is read-only. Self-signed mode is not covered by the current HTTP-frontend adapter path.
5. **Freeze the MTProxyL custom config only after all MTProxyL settings are final:** generate/reset the config, check the `.bak`, inspect the diff, validate it, then enable Custom config. These commands restart/activate the frontend on the bootstrap port; they are not offline file operations. Later changes to WEB/Selfmask settings require a deliberate reset and reapplication of the Server Deployment adapter.
6. **Add Remnawave routing on the bootstrap port:** after the loopback Xray inbound is up and confirmed to accept PROXY, set `XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1` and `XRAY_SEND_PROXY=1` in `config/services.env`. Run the HAProxy adapter while `HAPROXY_TARGET_PUBLIC_HTTPS_PORT` remains empty. It preserves the active bootstrap bind, adds Panel/Subscription/Node SNI routing to `127.0.0.1:1443`, validates the candidate with `haproxy -c`, backs up the config and reloads. Test the SNI routes locally through the bootstrap listener before cutover.
7. **Perform the explicit 443 cutover:** set `HAPROXY_TARGET_PUBLIC_HTTPS_PORT="443"` in `config/ports.env`. Run `sudo ./install.sh --run --stage haproxy` once while Xray still owns :443; the new gate must report the occupied target, save a pending plan, and leave the active HAProxy config untouched. Then remove only the old public `*:443` Xray inbound from the selected Config Profile, keep the loopback inbound on 1443, restart/redeploy Node and verify with `ss` that public :443 is free. Rerun the HAProxy stage. It changes the public bind from the bootstrap port to 443 and applies the SNI routes in the same guarded transaction. If the reload fails, the adapter restores the previous config and attempts to reload it.
8. **After a successful HAProxy bind on :443:** run `mtproxyl settings set PROXY_PORT 443` so MTProxyL generates client links with the final public port. This command also re-applies port-bound geo/zapret/nft rules and restarts the proxy engine; keep the custom HAProxy config enabled, because MTProxyL intentionally does not auto-regenerate a custom frontend config. Keep `HAPROXY_TARGET_PUBLIC_HTTPS_PORT="443"` as the declared final target.
9. Run full acceptance for the systemd unit, actual listeners, WEB, MTProto, Selfmask, Xray SNI, IPv4/IPv6, original client IP, provider-level external reachability, reload, reboot and rollback. If post-cutover tests fail, restore the public Xray inbound only after stopping the HAProxy owner of :443; the loopback inbound can remain available while recovery is performed.

Do not run `selfmask setup/apply`, `web enable`, `mtproxyl front set haproxy` or `selfmask nginx-config reset/on` as an exploratory preparation step on the final public port while Xray still owns :443. The temporary bootstrap port is the required separation. The Server Deployment installer hand-off does not change Xray or automatically pass the port into MTProxyL's interactive wizard; the operator must select the printed bootstrap port there.

### Read-only readiness command

After MTProxyL is configured and its custom config has been generated, run:

```bash
sudo ./install.sh --check --stage mtproxyl
```

This check parses `/opt/mtproxyl/settings.conf` as data; it never sources or executes that file and does not run the third-party installer. It verifies:

- `FRONT_SERVER=haproxy` and `NGINX_CUSTOM_ENABLED=true`;
- `SELFMASK_ENABLED=true`, `WEB_ENABLED=true` and `WEB_LAYOUT=shared`;
- agreement between the project `SELFMASK_DOMAIN` and MTProxyL's saved Selfmask domain;
- agreement between `WEB_DOMAIN` and MTProxyL's saved/effective WEB hostname;
- the three configured Remnawave hostnames are in `REMNAWAVE_SNI_DOMAINS`, while WEB and Selfmask are not;
- the expected public, WEB, Selfmask, MTProto and static-site sections exist in the custom HAProxy config;
- the public frontend routes the configured WEB SNI to `mtproxyl_web_tls` and leaves the default route on MTProto;
- the project `SELFSTEAL_PORT` (default `8444`), MTProxyL `SELFMASK_NGINX_BACKEND_PORT` and the one Selfmask bind all agree, with the bind restricted to `127.0.0.1`;
- shared WEB TLS has one loopback `accept-proxy` bind and the matching WEB TLS backend sends PROXY protocol.

The same check is a hard gate before the HAProxy adapter can patch the custom config or reload the service. A successful result is a **configuration-structure readiness result only**. It does not prove DNS, certificate validity, open firewall ports, listener health, a successful `haproxy -c`, service readiness or real traffic. Those remain separate acceptance checks.

### Certificate and public port gates

The current VPS audit (2026-12-08) found Xray still owns public TCP/443, and found no public TCP/80 listener or UFW allow rule. Therefore:

- Do not start or enable `mtproxyl-haproxy.service` yet. It must not contend with the existing Xray listener on `*:443`.
- The current VPS audit (2026-12-08) found public TCP/443 owned by Xray, no TCP/80 listener, and no UFW allow rule for TCP/80. The installer hand-off now checks that HTTP-01's public port and the configured bootstrap port are free, but intentionally allows the existing Xray owner on TCP/443 during bootstrap.
- In Let's Encrypt mode, MTProxyL itself attempts to open UFW/firewalld/raw-iptables ports 80 and 443 when it needs to issue a certificate. Provider firewall rules are separate and must be checked independently. Audit UFW after Selfmask setup.
- The final HAProxy port migration is opt-in through `HAPROXY_TARGET_PUBLIC_HTTPS_PORT`, empty by default. When set to 443, the HAProxy stage checks the target with `ss`; if any process (including Xray) still owns it, the stage saves a pending port plan and does not alter or reload the active config.
- Do not solve the port conflict by stopping Xray before the loopback inbound is proven. Keep the public inbound while the loopback listener and PROXY protocol are tested on the temporary MTProxyL port; only then remove the public inbound and apply the explicit 443 target.
- The current adapter requires the MTProxyL HTTP frontend (`frontend mtproxyl_http`); its validated path is Let's Encrypt mode. Self-signed/no-HTTP-frontend mode is not yet supported by this adapter.

No live service, listener, firewall rule, certificate or Remnawave Config Profile is changed by the read-only readiness gate. The MTProxyL installation/setup flows themselves are live operations and can change listeners, services and firewall rules as described above.


## Runtime inspector — read-only gate

The management menu exposes **MTProxyL / HAProxy runtime inspection (read-only)** under Network Services. It runs `checks/mtproxyl-runtime-inspect.py` and does not edit configuration, reload/restart units, alter firewall rules, or move listeners.

The inspector checks MTProxyL frontend settings; the selected systemd unit's loaded/active/running state, enabled state, MainPID and ExecStart; active HAProxy syntax via `-c -f`; configured HTTP/public/WEB/Selfmask binds against `ss -lntp`; SNI routes and the MTProto fallback; the Remnawave SNI ACL/backend; the expected Xray loopback endpoint (default `127.0.0.1:1443`); and TCP reachability of loopback backend endpoints.

Only loopback backend endpoints are actively probed. Non-loopback backend targets are reported as WARN and are not contacted. WARN also covers a bootstrap port that is not yet the final public 443, or an unenabled unit whose reboot persistence needs review. Any BLOCK produces a non-zero exit code.

This remains a local runtime gate, not external acceptance. It does not verify DNS, public TLS certificates, external SNI traffic, MTProto protocol negotiation, REALITY fallback source-IP preservation, or client connectivity. The public 443 cutover remains a separate explicitly confirmed operation.

## Live checkpoint: Xray loopback and MTProxyL installation state (2026-12-09)

This checkpoint records the operator-provided read-only VPS audit from 2026-12-09. It supersedes the assumption that the first Xray/loopback preparation gate may already have been completed; it does not claim that any server-side changes were made by this documentation update.

### Observed state

- `rw-core` is the only process shown listening on the filtered target ports, bound to `*:443` (PID 117778).
- No listener was shown on TCP/80, TCP/1443 or TCP/24443. The bootstrap port 24443 was free at the time of the snapshot.
- UFW is active with incoming default deny. TCP/22 and TCP/443 are allowed from Anywhere for IPv4/IPv6; TCP/2222 is allowed only from `172.30.0.0/16`. There is no TCP/80 allow rule.
- Docker reports `remnanode` Up, Panel/DB/Subscription healthy, Redis Up, and `remnawave-nginx` Up. `docker top remnanode` shows both `rw-node` and `rw-core`.
- Nginx configuration test passed and `/dev/shm/nginx.sock` exists.
- The filtered Node log command for the last 10 minutes returned no matching lines. This is not a full log audit.
- MTProxyL is not installed: `/opt/mtproxyl`, `/opt/mtproxyl-haproxy` and `mtproxyl-haproxy.service` were absent in the preceding runtime inspection. Therefore the runtime inspector's BLOCK on the missing `/opt/mtproxyl/settings.conf` is expected at this stage, not evidence of a broken HAProxy installation.

### Gate status: Xray loopback backend NOT READY

The required second inbound has **not** been observed. The only verified Xray listener remains public `*:443`; `127.0.0.1:1443` is not listening. A running `remnanode` container or a visible `rw-node` process does not prove that the second inbound exists or that Node applied it.

Do not proceed to the public 443 cutover, disable the current inbound, or enable HAProxy `send-proxy`. Keep both project flags at their safe defaults until the loopback inbound is independently configured and confirmed to accept PROXY protocol:

- `XRAY_SEND_PROXY=0`
- `XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=0`

### Required next steps

1. In the Remnawave Config Profile, add a **second** inbound with a unique tag, `listen=127.0.0.1`, port `1443`, VLESS/TCP/REALITY settings copied consistently from the currently working inbound, and `streamSettings.sockopt.acceptProxyProtocol=true`. Preserve the required REALITY fallback to `/dev/shm/nginx.sock` with `xver=1` where applicable. Do not edit or remove the existing public inbound on 443.
2. Apply/redeploy the Node configuration in a maintenance window. Verify Node is Online and confirm `ss -lntp` shows both `*:443` and `127.0.0.1:1443`. Run an explicit local protocol/backend test that sends a PROXY header; a plain TCP connect alone does not prove PROXY protocol compatibility.
3. Only after this gate passes, continue with the reviewed MTProxyL installer hand-off on the free bootstrap port `24443`. Keep the existing Xray listener on 443 throughout bootstrap.
4. Before a Selfmask Let's Encrypt HTTP-01 flow, resolve the TCP/80/firewall plan. The current audit has no TCP/80 listener and no UFW allow rule. Provider firewall reachability is unknown. MTProxyL's certificate path may mutate UFW/firewalld/raw iptables automatically; do not treat the install/setup action as read-only.

### Safety boundary

This checkpoint changes documentation only. It does not create the Xray inbound, modify a Remnawave Config Profile, install MTProxyL, open TCP/80, change firewall rules, start HAProxy, or move public TCP/443. Re-run the runtime checks immediately before any live change; this snapshot is not a substitute for a fresh baseline.

## Remnawave object model for the loopback inbound (reviewed 2026-12-09; API manager added 2026-12-11)

The second VLESS inbound is an internal Xray listener behind HAProxy, not a
second public client endpoint. The supported Config Profile API workflow is
implemented in `lib/routing/haproxy_xray_inbound.py` and is exposed from the
Manage server → Network Services → Remnawave → MTProxyL SNI ingress menu.

1. Ensure the single shared `server-deployment` API token is configured
   through **Manage server → API**. Its exact least-privilege contract contains
   ten granular endpoint scopes covering Config Profiles, Subscription
   Templates, Hosts (read-only), Subscription Settings and Nodes (read-only).
   The loopback inbound helper uses only the Config Profile list/get/update
   subset; it never creates or broadens tokens. See
   [Remnawave API authentication](../02_architecture/REMNAWAVE_API_AUTH.md)
   for the complete scope audit and legacy-token migration behavior.
2. Open **Remnawave Config Profile: loopback Xray inbound**, choose the intended
   profile and review the dry-run candidate. The profile must be assigned only
   to the disposable/test Node. If it is shared with another Node, cancel and
   use a dedicated profile; the helper does not inspect or change Node
   assignments.
3. The helper clones the selected public `Steal` VLESS/TCP/REALITY inbound
   into `Steal-Haproxy` on `127.0.0.1:1443`. It preserves the existing REALITY
   privateKey, shortIds, serverNames, fallback, sniffing and other inbound
   settings so existing public Host/client material does not need to change
   for this additional listener. Only the clone receives
   `streamSettings.sockopt.acceptProxyProtocol: true`; the public `Steal`
   inbound remains unchanged.
4. Before applying, the helper tests the complete candidate using Xray inside
   the Node container, creates a root-only full-profile backup (directory
   `0700`, file `0600`), checks that the profile has not changed since
   preview, PATCHes the profile and verifies the read-back. It fails closed on
   tag/port conflicts, stale profile state, invalid Xray config or an inbound
   that exists but is not tracked by Server Deployment. Removal is available
   only for the exact inbound fingerprint recorded by the helper.
5. The API operation only saves the Config Profile. It does not deploy or enable
   the inbound on the Node and does not edit Internal Squads, Hosts,
   `services.env`, Xray runtime files or firewall rules.
6. In **Nodes → Management → Node Card → Core Configuration**, keep the same
   dedicated Config Profile selected and enable both the current `Steal`
   inbound and the new `Steal-Haproxy` inbound. A Node uses one profile at a
   time but can activate multiple inbounds within it.
7. In **Internal Squads**, enable `Steal-Haproxy` in the same squad(s) that
   already enable `Steal`. Do not create a public Host for it during
   bootstrap; existing public Host(s) remain attached to `Steal`.
8. Confirm the Node remains Online and `ss` shows both `*:443` and
   `127.0.0.1:1443`. A plain TCP connect to 1443 is not a protocol-level test.
   Test a real client through the MTProxyL bootstrap listener after HAProxy has
   been configured to send PROXY protocol; do this before the public 443 cutover.
9. At the final cutover only, after HAProxy owns public `:443`, edit every
   applicable public Host that points to `Steal`: select `Steal-Haproxy`,
   keep the external Host port explicitly at `443` (not the inbound's local
   port 1443), and preserve its public address, visibility, SNI and other
   client-facing overrides. Re-check subscription output. This Host update is
   not part of bootstrap.

Why the Host port override matters: Remnawave binds one Host to one Inbound,
normally inherits the Inbound port, and allows the Host port to override it for
advanced configurations. The internal inbound must listen on loopback port 1443,
while clients continue connecting to the public HAProxy port 443.

This is based on the official Remnawave docs for
[Config Profiles](https://docs.rw/learn-en/config-profiles/),
[Nodes](https://docs.rw/learn-en/nodes/), [Hosts](https://docs.rw/learn-en/hosts/),
[Internal Squads](https://docs.rw/learn-en/squads/), and
[server-side routing / managed clients](https://docs.rw/learn-en/server-routing/),
plus the [Xray Sockopt reference](https://xtls.github.io/ru/config/transports/sockopt.html).



## Дополнение: согласование Extended+ с Routing & Protection (2026-12-09)

Область этого плана расширена: проверяется не только профиль Extended, но и **Extended+ на одном VPS**. Каскад A/B по-прежнему вне scope.

### Что делает Routing & Protection и что именно меняется

Extended+ выполняет три независимых применения. Это не единая транзакция: если второй или третий шаг не проходит, предыдущие успешные изменения могут остаться активными.

| Компонент | Где применяется | Что меняет | Зависимость от inbound-портов Xray |
|---|---|---|---|
| Client Whitelist | Remnawave Subscription Templates | Включает Whitelist-only для пяти поддерживаемых форматов подписок. Сохраняет исходный baseline шаблонов для точного восстановления. | Не зависит от 443/1443 и не меняет серверные inbound |
| Xray Server RU Guard | Один выбранный Remnawave Config Profile локальной Node | Добавляет в начало routing.rules 16 ручных ALLOW domain suffix правил → DIRECT, 9 RU domain rules → BLOCK и geoip:ru → BLOCK. Существующие неуправляемые rules сохраняются. | Порт не участвует в matcher. Правила применяются ко всему трафику этого Config Profile, независимо от того, через какой inbound он вошёл |
| nftables RU Guard | Хостовая таблица inet rw-guard | Фильтрует новые исходящие OUTPUT и транзитные FORWARD IPv4-соединения к адресам из ru.zone. Состояние и файлы правил принадлежат Server Deployment. | Не привязан к Xray, inbound или номеру порта. Не создаёт INPUT-правило для блокировки входящих подключений к 443/1443 |

**Ответ по портам Remnawave:** 443 и 1443 важны для ingress / HAProxy / доступности Xray listener и согласования PROXY protocol. Они не являются условием генерации или матчинга Server RU Guard. Если оба inbound находятся в одном выбранном Config Profile и включены на одной Node, то один и тот же набор routing.rules действует для обоих. Server Guard не выбирает inbound по tag/port и не разделяет политику по слушающим портам.

Реализация Server Guard делает deepcopy полного Config Profile и заменяет только routing.rules; inbounds, их listen/port, transport, REALITY и sockopt не являются целями этого генератора. При PATCH отправляется конфигурация профиля целиком, поэтому изменения оператора между preview и apply защищаются повторным чтением и сверкой checksum. После успешного применения Node необходимо redeploy/restart, чтобы Xray загрузил новые routing rules.

**Граница nftables:** текущая таблица содержит OUTPUT и FORWARD, но не INPUT. Условие фильтрации — ct state new и destination IPv4 ∈ ru.zone; это не портовый ACL. Воздействие шире Xray: новые соединения локальных/транзитных процессов к RU IPv4 адресам могут блокироваться для Panel, Telemt/MTProxyL, системных служб и других процессов. Текущая реализация не управляет IPv6 nftables. До применения проверить исходящие зависимости и после применения — Panel/API, сертификаты, Telemt, WEB и клиентский трафик.

### Важное поведение самого Extended+ runner

Фактический порядок профиля:

1. preflight
2. backup
3. system
4. remnawave
5. api
6. adapter
7. mtproxyl (optional)
8. haproxy (optional)
9. validate
10. routing-protection (required)
11. warp-masque (optional)

Сетевой adapter — инструкция оператору, а не hard gate: он не подтверждает, что 127.0.0.1:1443 действительно появился. MTProxyL и HAProxy объявлены optional. Если любой из них возвращает код 10/11, runner продолжает профиль. Поэтому обязательный Routing & Protection будет запущен и при пропущенном HAProxy.

Это допустимо технически: Server Guard может применить routing к работающему Xray на :443 без loopback inbound и без HAProxy. Но такой запуск **не доказывает готовность HAProxy** и не должен считаться успешной приёмкой всей целевой схемы. Если HAProxy нужен, его отдельные runtime/traffic gates обязательны.

### Обновлённый порядок работ и acceptance gates

- [ ] **G0 — Baseline / recovery:** свежий read-only аудит ss, Docker, systemd, UFW/nftables, DNS, сертификатов и доступности Panel/Node; отдельный VPS snapshot. Не считать архив Server Deployment полным backup.
- [ ] **G1 — Xray dual-listener:** сохранить рабочий публичный inbound на :443; создать второй inbound 127.0.0.1:1443 в том же Config Profile; включить его в Node Core Configuration; настроить нужные Internal Squads. Проверить Node Online, оба sockets и реальный loopback протокол. Не включать PROXY на старом публичном inbound.
- [ ] **G2 — PROXY protocol:** подтвердить acceptProxyProtocol=true только на loopback inbound и выполнить protocol-level test с PROXY header. Лишь после этого допустимы XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=1 и XRAY_SEND_PROXY=1.
- [ ] **G3 — MTProxyL bootstrap:** проверить локальный installer, версию/commit и SHA-256; разрешить отдельно вопрос TCP/80 и provider firewall; установить встроенный MTProxyL HAProxy frontend на свободном временном TCP/24443. Существующий Xray :443 не останавливать.
- [ ] **G4 — HAProxy bootstrap:** проверить custom config, unit/binary, все backend listeners; применить SNI route через HAProxy stage. Выполнить VLESS/REALITY, WEB, MTProto и Selfmask traffic tests через 24443. Одного syntax check/TCP connect недостаточно.
- [ ] **G5 — Extended+ Routing & Protection:** выполнить подготовку RU-zone/DLC и previews. Подтвердить локальный Config Profile, применить Client Whitelist, Xray Server Guard и nftables Guard по отдельности. Сохранить backup/report каждого слоя. Учитывать, что nftables — host-wide и IPv4-only.
- [ ] **G6 — Node reload после Server Guard:** redeploy/restart локальной Node после изменения Config Profile. Повторно доказать Node Online, наличие *:443 и 127.0.0.1:1443, затем повторить клиентские тесты через bootstrap :24443. Этот restart нужен для загрузки новых routing.rules; портовая конфигурация при этом не должна исчезнуть.
- [ ] **G7 — Final :443 cutover:** только после успешных G1–G6 убрать старый публичный Xray listener, убедиться, что :443 свободен, применить HAPROXY_TARGET_PUBLIC_HTTPS_PORT=443, проверить HAProxy bind, затем переключить публичные Remnawave Hosts на loopback inbound с внешним Host Port = 443.
- [ ] **G8 — Post-cutover:** проверить подписки, реальное подключение, исходящий маршрут DIRECT/BLOCK, влияние nftables на host services, IPv4 и отдельно IPv6. Оставить временный bootstrap port до подтверждения финального :443.

### Приоритет ближайших задач по текущему checkpoint 2026-12-09

1. **Сейчас:** G1 — добиться появления 127.0.0.1:1443 в effective Node config. Последний подтверждённый snapshot показывал только rw-core *:443; loopback listener отсутствовал.
2. **После G1:** решить HTTP-01/firewall для MTProxyL и проверить сторонний installer до запуска.
3. **После G2/G3:** пройти HAProxy bootstrap на :24443, не трогая публичный :443.
4. **После G4:** применить Extended+ Routing & Protection и выполнить G6 повторную проверку listeners/трафика.
5. **Только после этого:** G7 final cutover.

HAProxy не считается включённым по факту завершения Extended+ profile: его optional stage может быть пропущен. Источник истины — успешный runtime inspector и end-to-end traffic acceptance на bootstrap/final port.

### Регрессионные проверки для дальнейшей автоматизации

- [ ] Тест, что Server Guard меняет только routing.rules и сохраняет inbounds[] byte-for-byte/структурно, включая оба inbound, listen/port и sockopt.
- [ ] Тест одного Config Profile с inbound :443 и loopback :1443: одинаковая серверная routing policy, без port-based branching.
- [ ] Тест, что Extended+ не отображает HAProxy как READY, если optional stage был пропущен или вернул 10/11.
- [ ] Отдельное acceptance подтверждение, что nftables Guard имеет только ожидаемые OUTPUT/FORWARD hooks, не добавляет INPUT drop policy и не управляет IPv6.
- [ ] PTY/disposable-VM сценарий полного Extended+ runner, где optional HAProxy failure не маскируется как успешно включённый HAProxy, а обязательный Routing & Protection остаётся отдельным результатом.



## Дополнительный acceptance-чек-лист PROXY protocol

Подробная пошаговая матрица с кликами в Remnawave Panel, read-only командами для VPS, smoke probe и отдельными проверками сохранения IPv4/IPv6 находится в [PROXY_PROTOCOL_END_TO_END_ACCEPTANCE.md](PROXY_PROTOCOL_END_TO_END_ACCEPTANCE.md).

Этот документ разделяет:
- приём PROXY header на Xray loopback inbound;
- передачу PROXY header от HAProxy;
- downstream REALITY `xver=1` → Nginx;
- фактическую передачу исходного IP в upstream application.

P5 (низкоуровневый preamble probe) — только диагностическая проверка. Решающий транспортный тест — реальное VLESS/REALITY подключение через HAProxy bootstrap port (P8). Успешный syntax check HAProxy или наличие listener не закрывает acceptance.


### Work and verification update — 2026-12-12 00:35 MSK

- Fixed two installer status-contract defects recorded in the backlog:
  1. In Standard/Extended, an intentional decline of shared Remnawave API setup now exits with status `10` (optional skip). Extended+ still treats the same result as mandatory failure (`11`).
  2. Explicit `install.sh --stage proxy-stack` now calls the stage runner directly and propagates status `10` to `installer/main.sh`; the all-stages legacy runner retains its optional-stage handling.
- Added `tests/remnawave-api-stage-skip.py`: PTY-based test with a fake API helper returning status 10; Standard expects 10 and Extended+ expects 11. Registered it in `tests/ci-integration.sh` and `tests/test-manifest.json`.
- Extended installer profile tests with a regression assertion that explicit proxy-stack dispatch uses `run_stage`, not `run_optional_stage`.
- CI environment issue: the unrelated Microsoft APT source was isolated from ShellCheck installation. On run [#48841838592](https://github.com/brusvv/server-deployment/actions/runs/48841838592), Install ShellCheck passed and Integration/filesystem passed, but Fast/static was cancelled while its suite step was running. The cancellation is not a test failure and is not a pass. A retry was requested for that job; the later installer fixes are newer than that run and still require CI.
- Current code head at this update: `386c4edd3b8b1b317f8f75114b0be0cb31f3e9b4`. No current-head CI result is recorded yet.
- No VPS, Panel, Node, firewall, service or public :443 changes were performed. Runtime and disposable-VM acceptance remain pending.


### Runtime checkpoint — operator evidence received 2026-12-11

- PASS (operator-provided): `rw-core` listens on `127.0.0.1:1443` for `Steal-Haproxy`.
- PASS (operator-provided): existing `*:443` listener remains active under the same `rw-core` process.
- PASS (operator confirmation): `Steal-Haproxy` is included in the same Internal Squads as the existing `Steal`.
- NOT_RUN: independent Node Online/heartbeat read-back, external reachability test for :1443, Host/subscription exposure check and end-to-end client traffic.
- NOT_ENABLED: HAProxy PROXY-protocol sending and public :443 cutover remain disabled. Keep `XRAY_SEND_PROXY=0`; do not reassign the public Host or listener before the remaining acceptance gates.


## Consolidated readiness checkpoint — 2026-12-21

This checkpoint supersedes older dated status snapshots above where they conflict. It records repository/CI evidence only; it does not claim live VPS, disposable-VM, Panel, Node, firewall, or client-traffic acceptance.

### Integration baseline

- Integration branch: `feature/mtproxyl-haproxy-nginx-inspector`
- Integration HEAD at this checkpoint: `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36`
- PR #18 remains OPEN / Draft / unmerged. Fast/static and Integration/filesystem CI passed together on this exact Integration HEAD in the previously recorded runs `50677656678` and `49966670309`.
- The historical Python UTF-8 PTY / MTProxyL `_localized_label()` regression and one-SHA CI gate are closed for this exact Integration HEAD. Documentation synchronization and runtime acceptance are separate remaining gates.

### Workstream status

| Workstream | Current PR / HEAD | Repository status | Remaining gate |
|---|---|---|---|
| Integration / MTProxyL / HAProxy | #18 / `0ab33db0ecfb5f1e93c5fa43580cdeb688760b36` | Draft; exact-head Fast/static + Integration/filesystem PASS | Align acceptance docs; disposable-VM install/update/backup/restore/uninstall; native HAProxy/PROXY/client traffic; keep public :443 cutover separately gated |
| Ownership lifecycle | #35 / `03045291b1ced584a681f490b3bc9fc014dc31c5` | CI PASS; PR open | Two unresolved P1 runner trust-boundary findings must be fixed and re-reviewed before VM-01…VM-08 |
| Client Whitelist | #36 / `0f14aab239d8177e01cfad172ce9b7e2f8bd39d1` | Draft; CI PASS; no unresolved inline threads recorded | Cross-workstream transaction/recovery acceptance with Ownership |
| Backup / Restore | #32 / `9af8d63f2e45958e5578b393584b37282468d9cb` | Draft; CI PASS | Continue adversarial audit; Restore remains DISABLED until independent acceptance |
| Ownership + Whitelist candidate | #39 / `34f9f976865c24fc9d55ec5584d4d1b15bc8cc32` | Draft candidate; CI PASS; clean compare | Reconcile only after component PRs pass their own gates; do not merge automatically |
| Source Intelligence | #40 / `8b9e3cf09689d26c28d9ff7f01d8a48fa4a46149` | Draft; dedicated and shell CI PASS | Adversarial review; read-only isolated layer only; no feed activation or integration yet |
| Self-uninstall path safety | #41 / latest `093f90e3727003ecbfcddd58f79e13bba70c0c49` | Draft; prior integration PTY exposed stale fixture assumptions; updated fixture and newline handling; exact-head CI pending | Require exact-head Fast/static + Integration/filesystem PASS and adversarial review before considering P0 closed |

### Active P0/P1 gates

1. **P0 self-uninstall:** automatic state deletion is limited to canonical `/var/lib/server-deployment`; custom paths must fail closed. Symlink and mount-point guards must run before confirmation. PR #41 is not accepted until both CI jobs pass on one exact HEAD and the deletion-target review is complete.
2. **P0 acceptance documentation:** this checkpoint synchronizes the three installer/HAProxy acceptance documents. Historical evidence remains historical; it is not upgraded into a live runtime PASS.
3. **P1 Ownership runner trust:** unresolved review findings require (a) authentication of the entrypoint before its code executes, via a separately trusted launcher/verification boundary, and (b) pinned source-under-test loading that rejects bytecode and preloaded-module substitution. CI alone cannot close real-systemd behavior.
4. **P1 lifecycle runtime:** no Ownership VM-01…VM-08 run until both P1s are fixed, exact-head CI passes, the runner is adversarially reviewed, and a separate operator authorization is given.
5. **P1 Client Whitelist / Backup:** transaction, recovery, ownership and cross-workstream behavior remain subject to review; Backup/Restore Restore remains disabled.

### VPS and cutover safety

- No VPS, VM, systemd lifecycle, Docker, firewall, Remnawave Config Profile/Host, subscription, or public listener changes are authorized by this checkpoint.
- Keep `XRAY_SEND_PROXY=0`.
- Keep public `:443` and existing Hosts unchanged. The final HAProxy `:443` cutover remains a separate post-acceptance operation.
- Disposable-VM acceptance must precede any VPS acceptance. A VPS run must use a separate, explicitly approved plan and maintenance window after the disposable-VM evidence is reviewed.
- Never treat a green mocked/CI suite as proof of systemd manager behavior, external port isolation, Panel API scope enforcement, or end-to-end client traffic.


## Consolidated architectural readiness checkpoint — 2026-12-21 (current PR/CI evidence)

This checkpoint supersedes earlier dated status entries where they conflict. It records GitHub repository, static review, and CI evidence only. It does **not** claim disposable-VM, VPS, live Panel API, live Node, firewall, or end-to-end client-traffic acceptance.

### Integration baseline

- Integration branch: \`feature/mtproxyl-haproxy-nginx-inspector\`
- Integration HEAD before this documentation-only checkpoint: \`bd7e1519049b4ef703b68be26b1781bfd5450130\`
- PR #18 remains OPEN / Draft / unmerged.
- Fast/static and Integration/filesystem CI passed together on the immediately previous Integration HEAD \`bd7e1519049b4ef703b68be26b1781bfd5450130\` (push run \`50684468922\`).
- Historical Python UTF-8 PTY / MTProxyL \`_localized_label()\` regression and one-SHA CI gate remain closed for the corresponding Integration code. This documentation refresh does not claim that public listener cutover or runtime acceptance has occurred.

### Workstream status

| Workstream | Current PR / HEAD | Repository / review status | Exact remaining gate |
|---|---|---|---|
| Integration / MTProxyL / HAProxy | #18 / \`bd7e1519049b4ef703b68be26b1781bfd5450130\` before this docs update | Draft; latest pre-doc Integration CI PASS | Disposable-VM RU/EN install/update/backup/restore/uninstall; native HAProxy and PROXY sender/receiver; Node heartbeat; actual client traffic; explicit public :443 cutover approval |
| Ownership lifecycle + VM Runner | #35 / \`9c4b5df1ba567b93e64fe2a443ae86a90a765fa2\` | Ready for review; Fast/static + Integration/filesystem PASS on push and PR; all inline review threads resolved | VM-01…VM-08 NOT_RUN. Runner pin: \`4b8a33a2436a1d46d0f5b7beac7958ba3fa333c8\` / tree \`5f3f461eba96efd541d35b921a10354190103a12\`. Before execution: separate user authorization and verified disposable Ubuntu 24.04 VM. |
| Client Whitelist transactional lifecycle | #36 / \`708154cdb12e7249480d4ebd2105948ea337dc65\` | Draft; Fast/static + Integration/filesystem and dedicated Candidate regressions PASS on both push and PR; no unresolved inline threads | Cross-workstream transaction/recovery acceptance with Ownership; no live Panel operation claimed |
| Ownership + Client Whitelist candidate | #39 / \`34f9f976865c24fc9d55ec5584d4d1b15bc8cc32\` | Draft; shell + Candidate workflows PASS on push and PR; post-sync recovery P1 review thread resolved | Final reconciliation after component PR acceptance; no merge performed |
| Backup / Restore transaction lifecycle | #32 / \`9af8d63f2e45958e5578b393584b37282468d9cb\` | Draft; CI PASS; no unresolved inline review threads | Further adversarial review and isolated acceptance. Restore remains explicitly DISABLED and is not imported by the CLI/menu/action registry. |
| Source Intelligence quality layer | #40 / \`e5129a74e43b798cc0d063a63c61faf3786c5b5d\` | Draft; dedicated Source Intelligence workflow PASS on PR; Fast/static + Integration/filesystem PASS on push and PR; no unresolved inline threads | Remains read-only. No feed fetching, scheduled refresh, persistence, policy activation, or Whitelist/Server Guard integration is enabled. |
| Self-uninstall deletion boundary | #41 / \`3684280d8d8489b7e2c7b96273570395272e\` | Draft; Fast/static + Integration/filesystem PASS on push and PR | Disposable-VM uninstall acceptance only after the complete lifecycle safety gate. No production uninstall is authorized. |

### Ownership Runner trust gates — static acceptance

The two previously blocking P1 findings on PR #35 were fixed and the review threads resolved after exact-head CI and code review:

1. Entrypoint execution is now performed by a separately installed root-owned launcher. It verifies the clean canonical harness checkout, pinned HEAD/tree, entrypoint/support file paths and bytes before compiling/executing the entrypoint. The runbook no longer directs operators to invoke the mutable entrypoint scripts directly.
2. Source-under-test loading installs a dedicated importer for the \`routing\` and \`ownership\` namespaces. It purges preloaded modules, rejects worktree/source byte mismatch against the pinned Git object, compiles the verified Git source bytes directly and does not consult \`.pyc\` caches. Adversarial fixtures cover timestamp-valid poisoned caches and preloaded module substitution.

These are static trust-boundary and fixture results only. They do not prove the real systemd PID 1 state machine or replace VM-01…VM-08. The separate VM run remains NOT_RUN until the user authorizes it.

### Client Whitelist adversarial hardening

PR #36 now opens candidate inputs and persisted candidates with \`O_NONBLOCK\` in addition to \`O_NOFOLLOW\`/close-on-exec flags. The regression creates FIFO fixtures for both paths and requires an immediate fail-closed CandidateError under a subprocess timeout. Exact-head Candidate and main CI workflows are green on \`708154c…\`.

### Backup / Restore safety boundary

- Backup creation, journal reconciliation and archive validation remain enabled subject to the existing plan/digest and explicit TTY confirmation gates.
- Restore Apply remains disabled in \`modules/07-backup.sh\`; the UI/action registry does not expose the Restore executor.
- The executor and publication primitives remain disconnected from the production CLI/menu. Its tests are offline/disposable fixtures, not a live Restore acceptance.
- Do not enable Restore until the separate transaction, restart-recovery, rollback and hostile-filesystem acceptance plan is completed and reviewed.

### VPS and cutover safety

- No VPS, VM, systemd lifecycle, Docker, firewall, Remnawave Config Profile/Host, subscription, or public listener changes were performed by this checkpoint.
- Keep \`XRAY_SEND_PROXY=0\`.
- Keep existing public \`:443\` listener and Remnawave Hosts unchanged.
- Complete and review disposable-VM evidence before any VPS test. The requested later VPS test must use a separate runbook, explicit maintenance window, pre-change snapshot/backup, operator-confirmed rollback path and a final go/no-go decision. CI green is not runtime proof.


## Consolidated readiness checkpoint — 2026-12-21 (CI and review refresh)

This checkpoint supersedes earlier status snapshots where they conflict. It records repository and CI evidence only. It does not claim disposable-VM, VPS, Panel, Node, firewall, or client-traffic acceptance.

### Exact-head CI and review status

| Workstream | PR / exact HEAD | Current repository evidence | Remaining gate |
|---|---|---|---|
| Integration / MTProxyL / HAProxy | #18 / `f34e8450cdf3c9ce4bddfbeea04d1ade61104481` | Push and PR shell checks PASS; Remnawave user migration fixtures PASS | Complete disposable-VM runtime/cutover acceptance; no public :443 changes yet |
| Ownership lifecycle + VM runner | #35 / `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | Push and PR shell checks PASS; all 11 review threads resolved | Runbook-prepared disposable Ubuntu 24.04 VM acceptance; still NOT_RUN |
| Client Whitelist | #36 / `708154cdb12e7249480d4ebd2105948ea337dc65` | Push and PR shell checks PASS; push and PR Client Whitelist candidate regressions PASS; no inline review threads | Integration/recovery acceptance with Ownership |
| Ownership + Client Whitelist candidate | #39 / `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | Push and PR shell checks PASS; push and PR candidate regressions PASS; post-sync recovery review thread resolved | Keep candidate separate until component-level acceptance is complete |
| Backup / Restore | #32 / `d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0` | Push and PR shell checks PASS | Continue backup/restore adversarial review; Restore remains DISABLED |
| Source Intelligence | #40 / `e5129a74e43b798cc0d063a63c61faf3786c5b5d` | Push and PR shell checks PASS; PR Source Intelligence workflow PASS; push Source Intelligence workflow was cancelled during a newer update | Adversarial review; read-only isolated layer only, no source-feed activation |
| Self-uninstall safety | #41 / `3684280d8d8489b7e2c7b96273570395272e382e` | Push and PR runs both PASS for Fast/static and Integration/filesystem; no open review threads | P0 source/fixture fix is CI-validated; no destructive VM/VPS uninstall has been performed |

### P0/P1 closure state

- **P0 self-uninstall path boundary:** CI-validated on the exact #41 HEAD above. Automatic state deletion is restricted to canonical `/var/lib/server-deployment`; custom paths fail closed. Symlink and mount-point guards execute before the interactive confirmation. The PTY fixture exercises canonical deletion through an intercepted `rm` and verifies that custom state paths are preserved. This is source/test validation, not live uninstall acceptance.
- **P0 one-SHA CI for Integration:** PASS on the current #18 HEAD above for the shell workflow and the Remnawave migration fixture workflow. Historical Python UTF-8 PTY / MTProxyL localization fixes remain covered by this suite.
- **P1 Ownership runner trust boundary:** both previously raised P1 review threads are resolved on #35. The runbook pins harness commit `4b8a33a2436a1d46d0f5b7beac7958ba3fa333c8` / tree `5f3f461eba96efd541d35b921a10354190103a12`, installs a root-owned trusted launcher, and requires `/usr/bin/python3 -I -S -B`. The launcher authenticates entrypoint bytes before executing them; the source-under-test importer purges preloaded `routing`/`ownership` modules and compiles verified Git source bytes instead of using `.pyc`.
- **P1 Client Whitelist post-sync recovery:** the candidate #39 review thread is resolved. Exact candidate CI (shell plus dedicated candidate regressions) is green on the current HEAD.
- **VM lifecycle acceptance:** still NOT_RUN. The CI and local adversarial fixture suite do not prove systemd PID 1 behavior, reboot recovery or real unit read-back.

### Runtime and VPS boundary

- No disposable VM or VPS was operated during this update.
- No production systemd lifecycle, Docker, firewall, Remnawave Config Profile/Host, subscription, or public listener was changed.
- Keep `XRAY_SEND_PROXY=0`; keep the current public `:443` listener and Hosts unchanged.
- Complete and review disposable-VM evidence before any VPS test. Treat VPS acceptance as a separate maintenance operation with its own backup, rollback and explicit scope. A green GitHub Actions run is not permission or evidence for production changes.
- Backup/Restore Restore stays disabled until its independent acceptance criteria are met.


## Unified workstream readiness checkpoint — 2026-12-21 (exact-head CI)

This checkpoint supersedes earlier dated status entries where they conflict. It records GitHub repository, static review, and CI evidence only. It does NOT claim disposable-VM, VPS, live Panel API, live Node, firewall, or end-to-end client-traffic acceptance.

### Integration baseline

- Integration branch: feature/mtproxyl-haproxy-nginx-inspector.
- Integration HEAD before this documentation-only refresh: 13fde35b3d543e161cbde13dd4245c7a29db2125
- PR #18 remains OPEN / Draft / unmerged.
- Fast/static and Integration/filesystem passed together on this exact pre-refresh Integration HEAD in push and PR workflows (run 50688469788).
- The historical Python UTF-8 PTY / MTProxyL _localized_label() regression and one-SHA CI gate remain closed for the current Integration code.
- This refresh does not claim that public listener cutover, WEB enablement, live Panel mutation or client runtime acceptance has occurred.

### Workstream status and exact accepted CI checkpoints

| Workstream | PR / exact code HEAD | CI and review status | Remaining acceptance |
|---|---|---|---|
| Integration / MTProxyL / HAProxy | #18 / 13fde35b3d543e161cbde13dd4245c7a29db2125 before this docs refresh | Draft; exact-head Fast/static + Integration/filesystem PASS (push + PR) | Disposable-VM RU/EN install/update/backup/restore/uninstall; native HAProxy and PROXY sender/receiver; Node heartbeat; actual client traffic; explicit public :443 cutover approval |
| Ownership lifecycle + VM Runner | #35 / d6aaa9e5a54b754d30d537cda5c9c8f33e966c98 | Ready for review; Fast/static + Integration/filesystem PASS on push and PR; zero unresolved inline review threads | VM-01…VM-08 NOT_RUN. Harness runner pin: 4b8a33a2436a1d46d0f5b7beac7958ba3fa333c8 / tree 5f3f461eba96efd541d35b921a10354190103a12. Separate user authorization and verified disposable Ubuntu 24.04 VM required before execution. |
| Client Whitelist transactional lifecycle | #36 / 708154cdb12e7249480d4ebd2105948ea337dc65 | Draft; Fast/static + Integration/filesystem and dedicated Candidate workflow PASS on push and PR; zero unresolved inline review threads | Cross-workstream transaction/recovery acceptance with Ownership; no live Panel operation claimed |
| Ownership + Client Whitelist reconciled candidate | #39 / 36274d560d04f95c98cd6dc6e85aff9207d6f21e | Draft; main Fast/static + Integration/filesystem PASS on push and PR; Candidate filesystem workflow PASS on push and PR; zero unresolved inline review threads | Final reviewed reconciliation only after component PR acceptance; remains unmerged |
| Backup / Restore transaction lifecycle | #32 / d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0 | Draft; Fast/static + Integration/filesystem PASS on push and PR; zero unresolved inline review threads | Continue hostile-filesystem, transaction/recovery and rollback acceptance. Restore remains explicitly DISABLED and is not exposed by production CLI/menu/action registry. |
| Source Intelligence quality layer | #40 / e5129a74e43b798cc0d063a63c61faf3786c5b5d | Draft; dedicated Source Intelligence workflow PASS on PR; Fast/static + Integration/filesystem PASS on push and PR; zero unresolved inline review threads | Read-only isolated layer only. No feed fetching, scheduled refresh, persistence, policy activation, or Whitelist/Server Guard integration is enabled. |
| Self-uninstall deletion boundary | #41 / 3684280d8d8489b7e2c7b96273570395272e | Draft; Fast/static + Integration/filesystem PASS on push and PR; zero unresolved inline review threads | Disposable-VM uninstall acceptance only after complete lifecycle safety gates. No production uninstall is authorized. |

### Ownership Runner trust boundary — P1 disposition

The two previously blocking P1 findings on PR #35 were fixed, independently exercised by adversarial fixtures, and their review threads resolved:

1. Entrypoint authentication before execution: every protected preflight/runner entrypoint is invoked through a separately installed root-owned launcher. The launcher checks the clean canonical harness checkout, pinned HEAD/tree, no-follow file metadata, and exact entrypoint/support bytes from the pinned Git object before compiling/executing the entrypoint. The Fast/static CI smoke test now uses that same launcher and isolated Python invocation.
2. Pinned source-under-test loading: the runner purges preloaded routing/ownership modules and installs a custom importer. Every tested source file is checked against its exact pinned Git blob, compiled directly from those bytes, and never loaded from .pyc. Adversarial fixtures create timestamp-valid poisoned caches and preloaded modules, then assert only pinned source is executed.

These results close the source-level runner trust findings on the current reviewed code. They do NOT prove the actual systemd PID 1 state machine or replace VM-01…VM-08. Those scenarios remain NOT_RUN pending separate user authorization and actual execution in a disposable Ubuntu 24.04 VM.

The #39 reconciled candidate now includes the same trusted runner, launcher, source importer, CI registration and adversarial tests as #35. Its VM runbook routes every VM-01…VM-08 side effect through the trusted launcher and runner; old direct source_auto_update.py mutation examples have been removed from the scenario instructions. Only independent read-only systemd observations remain manual.

### Client Whitelist adversarial disposition

PR #36 and the reconciled #39 candidate both contain the FIFO hardening:
- candidate input and persisted-candidate read-only opens use O_NONBLOCK with O_NOFOLLOW/close-on-exec;
- adversarial tests create FIFO paths for both input and persisted candidate;
- tests require prompt fail-closed CandidateError under a subprocess timeout rather than a blocked reader.

The dedicated Candidate workflow and main shell/filesystem workflows pass on the exact component/candidate heads above.

### Backup / Restore safety boundary

- Backup creation, journal reconciliation, archive validation and staged Restore executor primitives are implemented in isolated source/test code.
- The production Restore Apply path remains intentionally disabled pending independent transactional acceptance and explicit CLI enablement.
- The current CLI message no longer claims the staged rollback implementation is missing; it accurately says Restore is disabled pending separate acceptance and enablement.
- Do not expose Restore in the CLI/menu/action registry or change its disabled gate as part of this checkpoint.

### Source Intelligence safety boundary

- The Source Intelligence layer remains isolated and read-only.
- source_revision validation now rejects C0 controls and DEL (U+007F), with an explicit regression fixture.
- No upstream fetcher, scheduling, persistence, automatic baseline refresh, policy activation or Whitelist/Server Guard connection is enabled.

### VPS and cutover safety

- No VPS, VM, systemd lifecycle, Docker, firewall, Remnawave Config Profile/Host, subscription, or public listener changes were performed by this work.
- Keep XRAY_SEND_PROXY=0.
- Keep existing public :443 listener and Remnawave Hosts unchanged.
- Complete and review disposable-VM evidence before any VPS test. The requested later VPS test must use a separate runbook, explicit maintenance window, pre-change snapshot/backup, operator-confirmed rollback path and final go/no-go. CI green is not runtime proof.



## Consolidated readiness checkpoint — 2026-12-21 (current exact-head evidence)

This checkpoint supersedes earlier workstream HEAD and CI tables in this document. It records GitHub repository, source-review and fixture/CI evidence only. It does NOT claim disposable-VM, VPS, live Panel API, live Node, firewall, or end-to-end client-traffic acceptance.

### Exact workstream status

| Workstream | PR / exact code HEAD | Exact-head CI and review evidence | Remaining acceptance |
|---|---|---|---|
| Integration / MTProxyL / HAProxy | #18 / `189a0cd4e33366b082cf7c9f00c0878723781094` | OPEN / Draft / unmerged. Push shell 50706649326 PASS; PR shell 50706653341 PASS; migration fixtures 50706653365 PASS. Fast/static and Integration/filesystem pass on push and PR. Base remains `feature/sni-cutover-manager-design`; inspect before integration. | Disposable-VM RU/EN install/update/backup/restore/uninstall; effective Nginx include-context; live Panel API and WARP; HAProxy parse/reload/client traffic; Node heartbeat; AUD-18 interruption/resume evidence; explicit public :443 cutover approval. |
| Ownership lifecycle + VM Runner | #35 / d6aaa9e5a54b754d30d537cda5c9c8f33e966c98 | Push shell 50689324449 PASS; PR shell 50689329307 PASS; 11 review threads, 0 unresolved. | VM-01…VM-08 remain NOT_RUN. Runner pin: 4b8a33a2436a1d46d0f5b7beac7958ba3fa333c8 / tree 5f3f461eba96efd541d35b921a10354190103a12. Separate user authorization and verified disposable Ubuntu 24.04 VM are still required. |
| Client Whitelist | #36 / 708154cdb12e7249480d4ebd2105948ea337dc65 | Push/PR shell 50687699586 / 50687704853 PASS; push/PR candidate tests 50687699572 / 50687704832 PASS; 0 unresolved threads. | Cross-workstream transaction/recovery acceptance with Ownership; no live Panel operation claimed. |
| Ownership + Client Whitelist candidate | #39 / 36274d560d04f95c98cd6dc6e85aff9207d6f21e | Push/PR shell 50690462348 / 50690575293 PASS; push/PR candidate tests 50690462323 / 50690575315 PASS; 1 thread, 0 unresolved. | Remains an unmerged candidate on its separate candidate base; it does not replace the Integration branch. |
| Backup / Restore | #32 / `53749b42374185a8847cad980e64990322a20529` | OPEN / Draft / unmerged. Push shell 50705848894 PASS; PR shell 50705853440 PASS; 0 unresolved review threads. | Continue hostile-filesystem and full application recovery acceptance. Restore Apply remains DISABLED; staging journal hardening does not prove DB/volume/application recovery. |
| Source Intelligence | #40 / 3189e9c725e639284c1a50fc22fb17868749ec40 | Push/PR Source Intelligence 50691242377 / 50691246323 PASS; push/PR shell 50691242383 / 50691246335 PASS; 0 review threads. | Isolated, offline, read-only quality layer only. No feed fetching, scheduling, persistence, policy activation, or Whitelist/Server Guard integration. |
| Self-uninstall deletion boundary | #41 / 3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc | Push/PR shell 50691203886 / 50691207885 PASS; both Fast/static and Integration/filesystem; 0 review threads. | Source/test P0 boundary CI-validated. Destructive disposable-VM uninstall acceptance remains NOT_RUN. |

### Source-level gates now closed

- **Uninstall P0 (#41):** automatic state deletion is restricted to canonical /var/lib/server-deployment; custom paths fail closed. Symlinked path components and mount-point targets are rejected before confirmation. PTY fixtures exercise canonical deletion through an intercepted rm, custom-path refusal, mount-point refusal and confirmation behavior. This is not live uninstall acceptance.
- **Ownership Runner P1 (#35):** both prior P1 review findings are resolved. Protected entrypoints require the separately installed root-owned launcher, pinned harness identity and exact entrypoint/support bytes before execution. The source-under-test importer rejects bytecode/preloaded-module substitution and compiles source bytes matching pinned Git objects. Adversarial fixtures and exact-head CI pass. This does not prove systemd PID 1 behavior.
- **Client Whitelist recovery P1 (#39):** recovery recognizes only the exact original pre-sync checkpoint or a candidate-bound durable post-sync ACTIVE checkpoint with the immutable original disable baseline. Post-sync recovery performs read-only Panel read-back and does not repeat the mutating lifecycle transaction. The review thread is resolved and candidate CI is green.
- **Integration guard contracts (#18):** Server Guard fixture covers public :443, loopback :1443 and a third non-default inbound, and compares the entire rendered Config Profile after normalizing only routing.rules. DNS, policy, observatory, stats, API, inbounds and outbounds are included in the preservation fixture. nftables fixture checks no INPUT chain/hook and no IPv6 rule/hook. Installer profile contracts distinguish optional-stage status 10 (SKIPPED) and 11 (WARNING); either prevents a fully-deployed success message. All tests are offline/mock/source fixtures and do not mutate a live Config Profile, kernel firewall or service.
- **HAProxy HTTP redirect lifecycle (#18):** the candidate helper now removes only known managed HTTP/ACME rules when redirect is disabled, preserves unknown operator redirect rules, and removes the ACME backend only when its sole server directive exactly matches the expected host and port. Offline fixtures cover disable/re-enable idempotency, operator-rule preservation, and foreign/custom backend preservation. This does not apply or reload an active HAProxy configuration.
- **Source Intelligence parser (#40):** bounded input is parsed by streaming line iteration rather than materializing a splitlines() list; CR-only line endings are covered. The layer accepts supplied bytes only and remains disconnected from policy activation.
- **Backup / Restore (#32):** Backup create/list/validation is covered by CI. Restore Apply stays disabled. The production action registry exposes backup create/list only; direct Restore invocation fails closed before destination mutation. The staged Restore executor remains unaccepted.

### What remains before runtime testing

1. Review exact source and harness pins, current PR refs and the prepared runbooks.
2. Execute Ownership VM-01…VM-08 only in a verified disposable Ubuntu 24.04 VM, through the trusted launcher, after a separate explicit authorization. Preserve digest-bound evidence and review every PASS / FAIL / BLOCKED / NOT_RUN.
3. Complete the applicable disposable-VM installer and MTProxyL/HAProxy/PROXY matrix, including rollback, before any VPS test. Restore remains disabled unless its independent ADR and hard-reset acceptance gates are separately satisfied.
4. Only after disposable-VM evidence is reviewed, prepare the VPS acceptance window using a fresh read-only host inventory, verified provider snapshot/backup, explicit scope, operator-confirmed rollback path and final go/no-go.
5. The VPS test has NOT_RUN. No VPS or VM operation was performed by this checkpoint.

No PR was merged. No production systemd lifecycle, Docker, firewall, Remnawave Config Profile/Host, subscription, or public listener was changed. Keep XRAY_SEND_PROXY=0; keep the current public :443 listener and Remnawave Hosts unchanged. CI PASS is not runtime proof or authorization for production changes.

## Current source and runtime checkpoint — 2026-12-21 (supersedes earlier PR #18 snapshots)

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `e1cbb9fbfb109845b86a5d29adae6f7cbfb4a0a4` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #18 exact-head CI evidence:
- Push run `50699255284`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request run `50699260526`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures `50699260611`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

Source-level disposition:
- **AUD-01:** the direct adapter helper reports `NOT_CONFIGURED` and exits with status 10; it is not presented as completed network configuration. Standard install profiles do not include this manual adapter stage. Operator configuration and runtime evidence remain pending.
- **AUD-02:** ordinary validation is explicitly diagnostic. An opt-in strict service gate requires an explicit `SD_REQUIRED_SERVICES` list and fails closed for empty, malformed, missing or inactive systemd/Docker targets. Stub regressions pass; actual service acceptance remains environment-specific and pending.
- **AUD-12/AUD-13:** WARP profile mutation journals before Panel PATCH, performs bounded read-back/reconciliation, serializes per-profile and shared managed-state writes, and preserves ambiguous transactions without blind compensating PATCH. Mocked regressions pass; disposable live Panel acceptance remains pending.
- **AUD-15:** clearing redirect domains removes only helper-owned HAProxy redirect/ACME rules. Backend deletion/edit requires the explicit ownership marker and exact managed server shape; legacy/unmarked or foreign backend sections are preserved. IPv6 and enable/disable/re-enable regressions pass; real HAProxy parse/reload/runtime acceptance remains pending.
- **AUD-16:** a missing MTProto default route produces a controlled failure without traceback/IndexError or candidate publication; regression passes Fast/static CI.
- **AUD-19:** the pinned eGamesAPI menu rejects Caddy in this managed workflow before initial install and before either destructive reinstall path. Nginx remains the only supported managed backend. Patcher/unit/TTY source fixtures pass; no real eGamesAPI install/reinstall was executed.
- **Still OPEN/PENDING P1:** AUD-03 (application-level restore proof), AUD-06 (fully reproducible Latest/Pinned/Custom dependency selection), AUD-10 (effective Nginx include/hardening acceptance), AUD-11 (disposable live Panel API token acceptance), AUD-14 (Node rollout proof), AUD-18 (partial eGamesAPI install resume/recovery).
- **Still open/review P2:** AUD-04, AUD-05, AUD-07, AUD-08, AUD-09 and AUD-17. AUD-07 is a threat-model/review question, not a confirmed vulnerability; AUD-17 still needs failure-injection tests.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload, or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription, or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only. It is not proof of systemd, live Panel, Node rollout, real HAProxy traffic, or production runtime correctness.

Still required before operational acceptance: disposable Ubuntu 24.04 VM, separate before/after observations and rollback evidence; pinned eGamesAPI Nginx install/reinstall; effective Nginx include-context check; live Remnawave Panel token and WARP profile tests; Node rollout/heartbeat and actual client traffic; HAProxy configuration parse/reload and redirect lifecycle. VM-01…VM-08 have not been run.

## Current source/runtime checkpoint — 2026-12-21 (AUD-18 re-entry mitigation; exact #18 HEAD)

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `8ecb9f35fc74547826b6741372d6f82e48b83868` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #18 exact-head CI evidence:
- Push run `50701475747`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request run `50701481478`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures run `50701481489`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

**AUD-18 — mitigation implemented; finding remains OPEN for safe recovery.** The new read-only `egamesapi_install_state_check` gate runs before full-profile replay and before the direct eGamesAPI stage. It inspects the three pinned Compose roots (`/opt/remnawave`, `/opt/remnanode`, `/opt/subscription`), all Docker containers including stopped ones (`docker ps -a`), and matching persistent volume names. Any found state, or an unavailable/incomplete Docker inventory, returns `RECOVERY_REQUIRED` (exit 20) before upstream Git retrieval/installer execution. It does not stop containers, remove directories/volumes, change Compose files, or mutate Panel objects.

Fast/static and PTY regressions cover clean state, partial Compose directory with sentinel preservation, stopped containers, retained DB volume, Docker daemon unavailable and container inventory failure; PTY checks prove no upstream fetch or post-install action occurs when blocked. Exact-head CI is green above.

**Not implemented:** automatic resume, phase journal for the upstream eGamesAPI installer, idempotent Panel object reconciliation, or destructive recovery. Those remain OPEN and require fault injection after Compose startup, database initialization, Panel registration, Node creation and post-install hardening, plus disposable Ubuntu 24.04 VM evidence. Do not select upstream Reinstall as an automatic recovery path.

Source-level disposition:
- **AUD-01:** direct adapter helper reports `NOT_CONFIGURED` and exits 10; it is not presented as completed network configuration. Operator and runtime evidence remain pending.
- **AUD-02:** ordinary validation is diagnostic; explicit strict service acceptance requires `SD_REQUIRED_SERVICES` and fails closed for missing/inactive systemd/Docker targets. Stub regressions pass; actual service acceptance remains pending.
- **AUD-12/AUD-13:** WARP profile mutation journals before Panel PATCH, performs bounded read-back/reconciliation, serializes per-profile/shared managed-state writes and preserves ambiguous transactions without blind compensating PATCH. Mocked regressions pass; live Panel acceptance pending.
- **AUD-15:** HAProxy redirect cleanup removes only helper-owned redirect/ACME rules; backend edits/removal require an explicit ownership marker and exact managed shape. Legacy/foreign sections are preserved. IPv6 and toggle regressions pass; real HAProxy parse/reload pending.
- **AUD-16:** missing MTProto default route produces controlled failure without traceback/IndexError or candidate publication; regression passes Fast/static.
- **AUD-19:** pinned eGamesAPI menu rejects Caddy before managed installation and destructive reinstall paths. No live install/reinstall was executed.
- **AUD-18:** unsafe retries after partial eGamesAPI setup are now blocked before upstream installer execution. The fresh-install-only gate is source-mitigated; automatic safe resume/recovery and VM phase-interruption acceptance remain OPEN.
- **Still OPEN/PENDING P1:** AUD-03 application-level restore proof; AUD-06 fully reproducible Latest/Pinned/Custom dependency selection; AUD-10 effective Nginx include/hardening acceptance; AUD-11 disposable live Panel API token acceptance; AUD-14 Node rollout proof; AUD-18 automatic resume and full recovery matrix.
- **Still open/review P2:** AUD-04, AUD-05, AUD-07, AUD-08, AUD-09 and AUD-17. AUD-07 remains a threat-model question, not a confirmed vulnerability; AUD-17 still needs failure-injection tests.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only. It is not proof of systemd, live Panel, Node rollout, real HAProxy traffic or production runtime correctness.

Still required before operational acceptance: disposable Ubuntu 24.04 VM, separate before/after observations and rollback evidence; pinned eGamesAPI clean install plus interruption/resume matrix; effective Nginx include-context check; live Remnawave Panel API token and WARP profile tests; Node rollout/heartbeat and real client traffic; HAProxy config parse/reload/redirect lifecycle. VM-01…VM-08 have not been run.

## Current exact-head checkpoint — 2026-12-21 (AUD-18 adversarial re-entry coverage)


| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `0df8be42d49573a9a295e3f3f5a8545bc5fd11e7` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `d93e8e2fae4c5bc8136ed8130afa7d5c8d19c4f0` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #18 exact-head CI evidence:
- Push shell run `50702553137`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50702557970`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures run `50702558047`: PASS.
- Review threads: 0 unresolved at this checkpoint.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

**AUD-18 — mitigation implemented; finding remains OPEN for safe recovery.** The read-only `egamesapi_install_state_check` gate runs before full-profile replay and before the direct eGamesAPI stage. It inspects the three pinned Compose roots (`/opt/remnawave`, `/opt/remnanode`, `/opt/subscription`), all Docker containers including stopped ones (`docker ps -a`), and matching persistent volume names. Existing state, a symlinked root, or an unavailable/incomplete Docker container or volume inventory returns `RECOVERY_REQUIRED` (exit 20) before upstream Git retrieval/installer execution. It performs no cleanup, restart, compose, volume deletion, or Panel mutation.

Fast/static and PTY regressions cover clean state, partial Compose directory with sentinel preservation, symlinked Compose root, stopped containers, retained DB volume, Docker daemon unavailable, failed container inventory and failed volume inventory. PTY checks prove no upstream fetch or post-install action occurs when blocked. Exact-head push/PR CI and migration fixtures pass.

**Not implemented:** automatic resume, a phase journal for the upstream eGamesAPI installer, idempotent Panel object reconciliation, or destructive recovery. Those remain OPEN and require fault injection after Compose startup, database initialization, Panel registration, Node creation and post-install hardening, plus disposable Ubuntu 24.04 VM evidence. Do not select upstream Reinstall as an automatic recovery path.

Source-level disposition:
- **AUD-01:** direct adapter helper reports `NOT_CONFIGURED` and exits 10; operator and runtime evidence remain pending.
- **AUD-02:** ordinary validation is diagnostic; explicit strict service acceptance requires `SD_REQUIRED_SERVICES` and fails closed for missing/inactive systemd/Docker targets. Runtime acceptance pending.
- **AUD-12/AUD-13:** WARP profile mutation journals before Panel PATCH, performs bounded read-back/reconciliation, serializes state writes and preserves ambiguous transactions without blind compensating PATCH. Mocked regressions pass; live Panel pending.
- **AUD-15:** HAProxy redirect cleanup removes only helper-owned redirect/ACME rules; foreign/unmarked sections are preserved. Source regressions pass; HAProxy runtime pending.
- **AUD-16:** missing MTProto default route produces controlled failure without traceback/IndexError or candidate publication.
- **AUD-19:** pinned eGamesAPI menu rejects Caddy before managed installation and destructive reinstall. No live install executed.
- **AUD-18:** unsafe retries are source-mitigated; automatic safe resume/recovery and VM phase-interruption acceptance remain OPEN.
- **Still OPEN/PENDING P1:** AUD-03 application-level restore proof; AUD-06 reproducible Latest/Pinned/Custom dependencies; AUD-10 effective Nginx include/hardening acceptance; AUD-11 disposable live Panel API token acceptance; AUD-14 Node rollout proof; AUD-18 automatic resume/full recovery matrix.
- **Open/review P2:** AUD-04, AUD-05, AUD-07, AUD-08, AUD-09 and AUD-17. AUD-07 is a threat-model question, not a confirmed vulnerability; AUD-17 still needs failure-injection tests.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No disposable VM acceptance, VPS operation, maintenance-window action, live Remnawave Panel mutation, eGamesAPI install/reinstall, Nginx/HAProxy reload or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only, not production runtime correctness.

Still required before operational acceptance: disposable Ubuntu 24.04 VM, separate before/after observations and rollback evidence; pinned eGamesAPI clean install plus interruption/resume matrix; effective Nginx include-context check; live Remnawave Panel API token and WARP profile tests; Node rollout/heartbeat and real client traffic; HAProxy config parse/reload/redirect lifecycle. VM-01…VM-08 have not been run.

## Backup/Restore exact-head checkpoint — 2026-12-21 (PR #32)

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `ee6919763896118f28787085d7d29dc2ba4316ac` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `53749b42374185a8847cad980e64990322a20529` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #32 exact-head CI evidence:
- Push shell run `50705848894`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50705853440`: Fast/static PASS; Integration/filesystem PASS.
- Review threads: 0 unresolved.
- PR #32 remains Draft and unmerged, based on `feature/mtproxyl-haproxy-nginx-inspector`.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

**AUD-03 disposition remains OPEN.** PR #32 adds source-level recovery hardening for the Backup operation journal: published staging artifacts are opened via a pinned directory/file descriptor with `O_NOFOLLOW|O_NONBLOCK`; the file must be regular, owned and have an expected link count; a post-publication two-link crash window is accepted only when staging and final archive are the same device/inode. SHA-256 is streamed in 1 MiB chunks with a 1 GiB cap and before/after `fstat` signature comparison. Staging is removed using directory-relative operations only after the open FD and named entry still match the recorded signature. Unsafe, oversized, symlink, FIFO or digest-mismatched staging remains untouched and the operation is recorded as `ambiguous`, not `verified`.

Regression fixtures cover the legitimate hard-link publication crash, sparse oversized staging, symlink replacement with outside sentinel preservation, FIFO without blocking, digest mismatch, and Restore-vs-Backup operation ID separation. Exact-head push/PR CI passes above.

**What this does not prove:** the archive remains a configured application/config-file backup. Docker volumes, database data, Let's Encrypt state, firewall and full VPS recovery are excluded. There is still no accepted end-to-end application restore or live Restore Apply. `Restore Apply` remains DISABLED.

Safety/runtime boundary:
- Restore Apply remains DISABLED; no destination restore, Panel mutation, VPS operation, VM acceptance, service restart or public listener change was performed.
- No Docker volume/database restoration is implied by these archive/journal tests.
- `XRAY_SEND_PROXY=0` remains required. Public `:443`, existing Remnawave Hosts/Profiles, firewall/nftables and client subscriptions remain unchanged.
- CI proves source/static/mock/filesystem regressions only, not production runtime correctness.

Still required: isolated disposable-VM restore matrix, interruption/restart/recovery evidence, explicit rollback acceptance, database and Docker-volume recovery design, certificate/firewall/application health proof. None of these operational tests has been run.

## AUD-06 / Backup follow-up checkpoint — 2026-12-21

## AUD-06 / Backup follow-up checkpoint — 2026-12-21

| PR | Branch | Exact HEAD | Status |
|---|---|---|---|
| #18 | `feature/mtproxyl-haproxy-nginx-inspector` | `189a0cd4e33366b082cf7c9f00c0878723781094` | OPEN / Draft / unmerged |
| #35 | `feature/ownership-provenance-lifecycle` | `d6aaa9e5a54b754d30d537cda5c9c8f33e966c98` | OPEN / unmerged |
| #36 | `feature/client-whitelist-transaction-lifecycle` | `708154cdb12e7249480d4ebd2105948ea337dc65` | OPEN / Draft / unmerged |
| #39 | `integration/workstreams-candidate-wl-reconciled` | `36274d560d04f95c98cd6dc6e85aff9207d6f21e` | OPEN / Draft / unmerged |
| #32 | `feature/backup-restore-transaction-lifecycle` | `53749b42374185a8847cad980e64990322a20529` | OPEN / Draft / unmerged |
| #40 | `feature/source-intelligence-quality-layer` | `3189e9c725e639284c1a50fc22fb17868749ec40` | OPEN / Draft / unmerged |
| #41 | `fix/p0-uninstall-state-path-boundary` | `3b44648b8abfbe08d9ddc8d23308b4ca7f8c42cc` | OPEN / Draft / unmerged |

PR #18 exact-head CI evidence:
- Push shell run `50706649326`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50706653341`: Fast/static PASS; Integration/filesystem PASS.
- Remnawave user migration fixtures run `50706653365`: PASS.
- Review threads: 0 unresolved.
- PR #18 remains Draft and unmerged. Its base `feature/sni-cutover-manager-design` is intentional: the feature is stacked as #16 (`feature/mtproxyl-runtime-inspector`) → #17 (`feature/sni-cutover-manager-design`) → #18 (`feature/mtproxyl-haproxy-nginx-inspector`). Keep this dependency order. Downstream workstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch.

PR #32 exact-head CI evidence:
- Push shell run `50705848894`: Fast/static PASS; Integration/filesystem PASS.
- Pull-request shell run `50705853440`: Fast/static PASS; Integration/filesystem PASS.
- Review threads: 0 unresolved.
- PR #32 remains Draft and unmerged; Restore Apply remains DISABLED.

**AUD-06 — source reporting corrected; dependency reproducibility remains OPEN.** The pinned eGamesAPI audit now accurately says that image references, local image IDs and available RepoDigests are displayed in console output only; no durable dependency lock/manifest is written yet. EN/RU regression tests cover that wording. The current pinned upstream Compose still contains mutable refs including `remnawave/backend:3`, `remnawave/subscription-page:latest` and `remnawave/node:latest`; the install flow also relies on a mutable upstream branch fallback in one path and apt package repositories without a version snapshot. The upstream script Git commit pin is not a lock for container image digests or OS package versions. MTProxyL is stronger: its release resolver maps a release to immutable commit plus SHA-256 archive, but that does not create one cross-component Latest/Pinned/Custom policy or persistent install manifest.

No image tags, apt package versions, production Compose files or live running containers were changed. Full AUD-06 closure still requires an explicit policy for Latest/Pinned/Custom per component, trusted version resolution, digest pinning, a durable pre-install dependency manifest and verification that the installed container image digests match that manifest.

**AUD-03 remains OPEN.** PR #32 adds a descriptor-bound, bounded staging journal recovery hash: `O_NOFOLLOW|O_NONBLOCK`, regular-file/owner/link checks, 1 MiB streaming SHA-256 chunks, 1 GiB cap, before/after `fstat` comparison, hard-link identity verification after publication, and directory-relative unlink of the verified operation-owned staging name. Symlink/FIFO/oversized/mismatched staging is preserved and recorded `ambiguous`, not `verified`. Tests cover those paths and the legitimate hard-link crash window. This does not restore databases, Docker volumes, Let's Encrypt state, firewall or full VPS/application state. Restore Apply stays DISABLED.

Runtime and safety boundary:
- Ownership VM-01…VM-08 have NOT been run. No VPS operation, maintenance-window change, live Panel mutation, eGamesAPI installation/reinstallation, HAProxy/Nginx reload or production uninstall was performed.
- No public listener `:443`, existing Remnawave Host or Config Profile, firewall/nftables rule, working subscription or client configuration was changed.
- `XRAY_SEND_PROXY=0` remains required. Restore Apply remains DISABLED.
- CI proves source/static/mock/filesystem regressions only, not production runtime correctness.

Still required before operational acceptance: disposable Ubuntu 24.04 VM, separate before/after observations and rollback evidence; pinned eGamesAPI install plus interruption/resume matrix; effective Nginx include-context; live Panel API token and WARP profile tests; Node rollout/heartbeat and real client traffic; HAProxy parse/reload and redirect lifecycle; full Backup/Restore app/database/volume recovery design. VM-01…VM-08 have not been run.

## Stacked-PR dependency note — 2026-12-21

PR #18 is intentionally based on `feature/sni-cutover-manager-design` (PR #17), following the linear dependency stack #16 → #17 → #18. This is not a base mismatch. Downstream PRs #32, #34, #35, #36, #40 and #41 separately target the #18 branch. Exact-head CI at `d9cd137351f4fb629947441eaedacd55ac1b2005`: push 50707113069 PASS, PR 50707119030 PASS, migration fixtures 50707119091 PASS.

## Current source/runtime checkpoint — 2026-12-21

AUD-15 source fix is complete on Integration #18 exact HEAD 510acd4f2abc9fc1146676d60a62599d6e1f3bf2. Push and PR Fast/static + Integration/filesystem checks pass; Remnawave migration fixtures pass. Cleanup now has explicit ownership markers, conservative migration of the exact legacy known_http_host shape, preservation of operator ACLs and foreign ACME routes, and fail-closed handling of partial/expanded marker blocks. Runtime acceptance still requires disposable-environment HAProxy parse, reload, and enable → disable → re-enable checks with a foreign frontend/backend fixture.

Current workstream topology: #18 remains OPEN / Draft. #32 and #41 are now CLOSED / MERGED on GitHub; #35, #36, #39 and #40 remain open. #35 was subsequently synchronized with Integration at 9e5e9f7; GitHub now reports mergeable=true / clean and push/PR Fast/static + Integration/filesystem PASS. PR remains open. #39 remains a separate reconciled candidate and uniquely carries the post-sync Panel recovery regression; do not collapse it into component branches without preserving that regression and its CI registration.

Other source/runtime boundaries: #40 C1 revision validation fix is committed at 64e8c4c96cca9e0a33fb95aab5d710f9126365ef; its Source Intelligence, Fast/static and Integration/filesystem checks all PASS on push and PR. AUD-03 full application/database/volume restore remains OPEN and Restore Apply remains DISABLED. AUD-10/11/14 still require effective Nginx / live Panel / Node rollout evidence. Ownership VM-01…VM-08 remain unrun.

No HAProxy/Nginx reload, Panel mutation, public :443 change, firewall operation, production uninstall, VPS operation or Restore Apply was performed. XRAY_SEND_PROXY=0 remains required.
