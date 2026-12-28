# Client Whitelist: ручные источники и обновление

## Где хранить ручные правила

Ручные правила хранятся отдельно от автоматически разворачиваемого Domain List Community (DLC):

| Файл | Содержимое | Формат |
|---|---|---|
| `config/routing/lists/custom/client-extra-domains.txt` | Ручные домены-суффиксы (текущие 41 записи из гайда) | `domain:example.com` |
| `config/routing/lists/custom/client-extra-exact-domains.txt` | Ручные точечные хосты | `full:host.example.com` |
| `config/routing/lists/custom/client-extra-cidrs.txt` | Ручные IPv4-подсети Telegram и Google/YouTube | `198.51.100.0/24` |

Пути объявлены в `config/routing/sources/client-whitelist.yaml`. Не дублируй содержимое этих файлов в YAML: YAML задаёт пути и политику проверки, а сами файлы — единственный tracked source of truth для ручных записей.

## Как правила объединяются с DLC

Генератор формирует три независимых набора:

1. Суффиксы: DLC `domain:` + ручной `client-extra-domains.txt`. Совпадающие записи дедуплицируются.
2. Точные хосты: DLC `full:` + ручной `client-extra-exact-domains.txt`. Совпадающие точные записи дедуплицируются. Exact-запись не удаляется только потому, что её покрывает более широкий suffix.
3. IPv4: CIDR из `client-extra-cidrs.txt`; перед генерацией обязательно проверяется отсутствие пересечения с актуальным `ru.zone`.

Таким образом, например, DLC `full:analytics.google.com` сохраняется как точное правило, даже если ручной список содержит `domain:google.com`. Не превращай `full:` в `domain:` и не удаляй его вручную из DLC-данных.

Каждый ручной файл включается в provenance sidecar с путём, количеством записей и SHA-256. После изменения любого из них ранее сгенерированный артефакт считается устаревшим; preview/apply не должны принимать его до повторной сборки.

## Как добавить запись и пересобрать

Внеси запись в соответствующий tracked-файл:

- для всего домена и его поддоменов — `domain:example.com`;
- только для одного хоста — `full:host.example.com`;
- для IP-диапазона — IPv4 CIDR без префикса.

Далее на сервере из checkout `/opt/server-deployment`:

```bash
cd /opt/server-deployment

# Убедиться, что checkout DLC соответствует commit из manifest
sudo python3 lib/routing/protection_manager.py prepare-dlc-stage

# Проверить источники и RU-zone пересечения (без записи в Panel)
sudo python3 lib/routing/protection_manager.py client-source-preview \
  --ru-zone /etc/nftables.d/ru.zone

# Одна операция: собрать список и синхронизировать уже активные шаблоны
sudo python3 lib/routing/protection_manager.py client-update \
  --ru-zone /etc/nftables.d/ru.zone

# Для диагностики без обращения к Remnawave — только локальная сборка
sudo python3 lib/routing/protection_manager.py client-build \
  --ru-zone /etc/nftables.d/ru.zone
```

`client-update` выполняет сборку, RU-zone/provenance проверки и предпросмотр шаблонов в одном запуске. Если Client Whitelist уже имеет состояние `ACTIVE`, команда обновляет только форматы, разрешённые текущими Response Rules. При наличии изменений lifecycle сразу обновляет шаблоны: делает private backup, проверяет fingerprint Response Rules (или сохраняет явный scope Extended+), выполняет PATCH только изменившихся шаблонов, читает их обратно и при ошибке пытается восстановить прежнее состояние. Дополнительная команда или ввод `APPLY` не нужны: явным подтверждением служит выбор `client-update`. Если diff пустой, повторных PATCH нет. Если lifecycle имеет статус `OFF`, команда только собирает локальный артефакт и не включает защиту автоматически.

Меню `Manage → Routing & Protection → Edit domain sources` — это отдельный механизм runtime overrides: он сохраняет приватный override под `/var/lib/server-deployment`, а не редактирует файлы Git. Если override активен, его значения замещают базовый список источников. Для изменения tracked defaults редактируй файлы в репозитории и обновляй серверный checkout обычным Git-процессом.

## Выбор proxy outbound в Xray Subscription Template

Client Whitelist направляет Xray domain/IP rules в outbound с тегом `proxy`. Этот тег должен вести к Host, через который клиент подключается к текущему Remnawave Node.

**`addVirtualHostAsOutbound` — не балансировщик и не настройка каскада.** При одном сервере и одном Host это обычный способ попросить Panel сформировать в клиентской подписке outbound `proxy` из этого Host. Дополнительный сервер или второй hop директива не создаёт.

Если в шаблоне уже есть статический outbound с тегом `proxy`, директива не нужна. У штатного `Default Xray JSON` могут быть только `direct` и `block`; тогда, если Client Whitelist должен направлять разрешённые домены через Host, используй root-level Remnawave directive:

```json
"remnawave": {
  "addVirtualHostAsOutbound": true
}
```

Добавь её в существующий Xray Subscription Template через Remnawave Panel → Templates → нужный `XRAY_JSON` template. Не заменяй весь JSON: сохрани существующие `routing`, `inbounds`, `outbounds` и пользовательские настройки. Объект `remnawave` должен находиться на корневом уровне рядом с `routing` и `outbounds`.

Для обычного одиночного Host проверь:
- у Host в поле Xray JSON Template назначен выбранный шаблон;
- Host включён и не скрыт;
- Host связан с inbound Config Profile, включённым на целевой RemnaNode;
- адрес Host указывает на сервер, где работает соответствующий inbound;
- поле Nodes в карточке Host можно использовать для визуальной группировки, но оно не является обязательной runtime-привязкой и не блокирует проверку;
- Host не исключён из типа подписки `XRAY_JSON`;
- inbound, связанный с Host, доступен пользователю через его Squad;
- Remnawave поддерживает directives (версия 2.6.3 или новее).

### Автоматическая проверка Host binding

Для проверки Host добавлен отдельный read-only API token `sd-client-host-inspector` только со scope `hosts:list`. Он не может менять Hosts, шаблоны, Config Profiles или пользователей. API setup создаёт/проверяет его вместе с двумя остальными Extended+ tokens.

Обнови/проверь tokens через меню API (или командой):

```bash
sudo python3 lib/remnawave_api.py configure-extended-plus
```

Затем выполни:

```bash
sudo python3 lib/routing/whitelist/api.py inspect-client-xray
```

В отчёте `host_binding_check.status: PANEL_READY` означает, что Panel нашла хотя бы один Host, привязанный к выбранному Xray-шаблону, включённый, видимый, с корректным inbound binding и явно проверенным `excludeFromSubscriptionTypes`, не содержащим `XRAY_JSON`. Пустой `nodes[]` не является ошибкой: поле Nodes в карточке Host — только визуальная связь для администратора. Этот статус не подтверждает, что адрес Host ведёт на нужный Node или что inbound активен на нём; это проверяется отдельно. Если список исключений отсутствует или имеет неизвестный формат, проверка завершается ошибкой. При `addVirtualHostAsOutbound` успешная проверка выставляет `dynamic_proxy_panel_ready: true`; иначе Preview остановится с ошибкой.

Это именно preflight на уровне Panel, а не гарантия фактической доступности для каждого пользователя. В `dynamic_proxy_verification` поля `user_squad_access` и `generated_subscription_proxy` остаются `NOT_VERIFIED`: общий токен не получает доступ к Users/Squads или персональным подпискам.

Это проверка конфигурации Host на стороне Panel, **не** проверка конкретного пользователя. API token намеренно не получает доступ к Users/Squads или персональным подпискам. Поэтому `user_squad_access` и `generated_subscription_proxy` будут явно отмечены как `NOT_VERIFIED`: после Preview проверь клиентскую подписку отдельно — outbound `proxy` должен реально присутствовать, а inbound Host должен быть доступен пользователю через Squad.

Если вместо dynamic Host используется собственный статический proxy outbound, Remnawave Host binding check не требуется. Не смешивай статический outbound `proxy` с Remnawave-директивой, которая также генерирует `proxy`: Preview блокирует эту комбинацию из-за риска дублирующихся тегов. Если proxy-tag отсутствует, не создавай фиктивный VLESS outbound и не копируй в шаблон server credentials: их формирует Panel при генерации подписки. `injectHosts` с `tagPrefix: "proxy"` — отдельный механизм для выборки набора Hosts; текущая проверка не вычисляет его selector и намеренно не пропускает Preview только на основании существования виртуального Host. Для одиночного Host используй проверяемый `addVirtualHostAsOutbound` без `injectHosts`.

### Catch-all в Mihomo / Stash / Clash

Client Whitelist добавляет выбранные домены и CIDR перед финальным правилом и направляет их в группу `→ Remnawave`. Поэтому для режима «только выбранные назначения через прокси, остальное напрямую» конечное правило должно быть `MATCH,DIRECT`. Штатный Mihomo-шаблон Remnawave использует `MATCH,→ Remnawave`, то есть отправляет через прокси весь трафик, не совпавший с предыдущими правилами. Это другая политика: Preview намеренно откажется менять её молча. Проверь свою политику и, если нужен режим whitelist-only, измени последнюю строку в Mihomo Subscription Template на `- MATCH,DIRECT`, сохранив все предшествующие пользовательские правила.

Mihomo обрабатывает правила сверху вниз; `MATCH` должен оставаться последним. Не добавляй правила после него. См. [официальный Mihomo template Remnawave](https://github.com/remnawave/templates/blob/main/remnawave-default/subscription-templates/mihomo.yaml) и [документацию Mihomo по правилам](https://wiki.metacubex.one/en/config/rules/).

Официальные материалы: [Xray JSON Advanced — Remnawave directives](https://github.com/remnawave/panel/blob/main/docs/learn/xray-json-advanced.md) и [официальный Default Xray JSON template](https://github.com/remnawave/templates/blob/main/remnawave-default/subscription-templates/xray-json.json).

## Два независимых режима Xray: клиент и сервер

Не смешивай Xray Subscription Template и Xray Config Profile: это разные объекты Remnawave, с разными ролями и проверками.

### Клиентская подписка — `Default` / `XRAY_JSON`

Проверяется через Client Whitelist API:

```bash
sudo python3 lib/routing/whitelist/api.py inspect-client-xray
```

Ожидаемая роль и маршруты:

- `direct` (`freedom`) — прямой выход клиента;
- `block` (`blackhole`) — блокировка;
- `proxy` — outbound в итоговой подписке клиента. Он может быть добавлен динамически через корневую директиву `remnawave.addVirtualHostAsOutbound`, поэтому его отсутствие в сохранённом `outbounds` шаблона не является ошибкой при включённой директиве.

Это тот самый шаблон, в котором находятся SOCKS/HTTP inbounds и клиентские настройки. В нём не нужно размещать серверный outbound до VPS-A.

### Серверный узел — Config Profile

Отдельная проверка работает с Config Profile, который назначен RemnaNode на этом VPS:

```bash
sudo python3 lib/routing/server_guard.py inspect --profile-name "StealConfig"
```

Для серверного профиля используются собственные теги Server RU Guard:

- `DIRECT` (`freedom`);
- `BLOCK` (`blackhole`);
- реальный transport outbound до VPS-A — например, `VLESS`, `VMess`, `Trojan` или `Shadowsocks`.

Серверный профиль **не обязан** содержать outbound с тегом `proxy`. Вместо этого Extended+ показывает кандидатов egress и просит выбрать номер того, который действительно подключается к VPS-A:

```bash
sudo python3 lib/routing/server_guard.py select-vps-a --profile-name "StealConfig"
```

Нужно выбрать номер и подтвердить его словом `YES`. Выбор сохраняется только локально в `/var/lib/server-deployment/routing/server-profile-selectors.json` с правами `0600`; Panel и сам Config Profile эта операция не изменяет. Во время Extended+ Routing & Protection этот выбор выполняется автоматически после выбора Config Profile.

Server RU Guard preview затем проверяет, что выбранный outbound всё ещё существует в том же профиле и реально участвует в маршрутизации одним из поддерживаемых способов: через прямой `routing.rules[].outboundTag`, через `routing.rules[].balancerTag` и подходящий префикс `routing.balancers[].selector`, либо как первый outbound по умолчанию, когда нет универсального catch-all rule и routing script. Xray использует первое совпавшее правило: ссылки после универсального catch-all не считаются достижимыми. Если задан `routing.script`, статические `routing.rules` не используются как доказательство маршрута, поэтому проверка не подтвердит VPS-A только по этим правилам. Если профиль сменился, тег исчез или маршрут больше на него не ссылается, preview блокируется. Сам Server RU Guard не создаёт и не переписывает outbound до VPS-A: он добавляет только свои ALLOW/BLOCK правила и сохраняет остальные правила/outbounds.

Важно: проверка подтверждает наличие outbound и ссылки на него в routing rules, но не устанавливает сетевое соединение с VPS-A и не проверяет доступность удалённого узла, корректность учётных данных или фактический runtime-трафик. Это проверяется отдельно после redeploy/restart RemnaNode.

### Как читать результаты

| Проверка | Клиентский Subscription Template | Серверный Config Profile |
|---|---|---|
| `direct` / `DIRECT` | `direct` (`freedom`) | `DIRECT` (`freedom`) |
| `block` / `BLOCK` | `block` (`blackhole`) | `BLOCK` (`blackhole`) |
| `proxy` | Статический либо динамически добавляемый Remnawave outbound | Не требуется |
| VPS-A egress | Не проверяется здесь | Выбирается из реальных серверных outbound |
| Изменение Panel при inspect/select | Нет | Нет |

## Обновление DLC

Для upstream DLC предусмотрен **отчёт об обновлениях** без автоматического применения. Выбранные категории (`dlc.tags`) — отдельный reviewed allowlist, а не все категории upstream. Их количество не сверяется с гайдом или заранее заданным baseline: генератор разворачивает фактический список тегов из manifest и считает получившиеся правила на лету. Добавление или удаление категории не требует вручную менять ожидаемое количество доменов:

- Workflow `.github/workflows/dlc-update.yml` настроен на понедельник 04:23 UTC и ручной запуск. GitHub выполняет `schedule` и предлагает ручной запуск только для файлов из default-ветки (`main`), поэтому пока файла там нет, используйте `python3 scripts/update-dlc-pin.py --report <путь>` локально.
- Скрипт сравнивает закреплённый commit с текущим upstream HEAD, разворачивает старую и новую версии по текущему списку выбранных тегов из manifest и считает diff suffix/exact.
- Если upstream изменился, workflow публикует артефакт `dlc-update-report`: отчёт с фактическими количествами и diff добавленных/удалённых доменов и файл `proposed-pin.patch`. Ветки, commit и PR не создаются. Эти числа информационные и не становятся gate-условиями сборки.
- Отчёт не изменяет Remnawave, подписки или nftables. После проверки patch применяется вручную в Canonical Integration.

### После применения нового pin на VPS

Обнови checkout самого Server Deployment до commit с новым pin, затем:

```bash
cd /opt/server-deployment
git pull --ff-only

# Безопасно подготовить ровно commit из manifest
sudo python3 lib/routing/protection_manager.py prepare-dlc-stage

# Проверить источники и пересечения CIDR с актуальным ru.zone
sudo python3 lib/routing/protection_manager.py client-source-preview \
  --ru-zone /etc/nftables.d/ru.zone

# Собрать новый список и синхронизировать уже активные шаблоны
sudo python3 lib/routing/protection_manager.py client-update \
  --ru-zone /etc/nftables.d/ru.zone

# При необходимости — отдельно посмотреть план без применения
sudo python3 lib/routing/protection_manager.py client-templates-preview
```

`prepare-dlc-stage` теперь может продвинуть существующий DLC checkout только при одновременном выполнении всех условий: origin совпадает с выбранным provider, рабочее дерево чистое, новый commit из manifest является fast-forward от текущего. При локальных изменениях, чужом origin или переписанной истории команда остановится и не будет делать reset/pull поверх неизвестного состояния.

После обновления pin на VPS запусти `client-update`: она заново соберёт артефакт и синхронизирует уже активные Subscription Templates. Отдельная команда `preview` остаётся доступной для предварительного просмотра без записи; при обычном обновлении она не нужна. Новый DLC попадёт в шаблоны только после успешных проверок и явного запуска `client-update` либо после opt-in планового обновления источников.

## Где хранить ручные правила

Ручные правила хранятся отдельно от автоматически разворачиваемого Domain List Community (DLC):

| Файл | Содержимое | Формат |
|---|---|---|
| `config/routing/lists/custom/client-extra-domains.txt` | Ручные домены-суффиксы (текущие 41 записи из гайда) | `domain:example.com` |
| `config/routing/lists/custom/client-extra-exact-domains.txt` | Ручные точечные хосты | `full:host.example.com` |
| `config/routing/lists/custom/client-extra-cidrs.txt` | Ручные IPv4-подсети Telegram и Google/YouTube | `198.51.100.0/24` |

Пути объявлены в `config/routing/sources/client-whitelist.yaml`. Не дублируй содержимое этих файлов в YAML: YAML задаёт пути и политику проверки, а сами файлы — единственный tracked source of truth для ручных записей.

## Как правила объединяются с DLC

Генератор формирует три независимых набора:

1. Суффиксы: DLC `domain:` + ручной `client-extra-domains.txt`. Совпадающие записи дедуплицируются.
2. Точные хосты: DLC `full:` + ручной `client-extra-exact-domains.txt`. Совпадающие точные записи дедуплицируются. Exact-запись не удаляется только потому, что её покрывает более широкий suffix.
3. IPv4: CIDR из `client-extra-cidrs.txt`; перед генерацией обязательно проверяется отсутствие пересечения с актуальным `ru.zone`.

Таким образом, например, DLC `full:analytics.google.com` сохраняется как точное правило, даже если ручной список содержит `domain:google.com`. Не превращай `full:` в `domain:` и не удаляй его вручную из DLC-данных.

Каждый ручной файл включается в provenance sidecar с путём, количеством записей и SHA-256. После изменения любого из них ранее сгенерированный артефакт считается устаревшим; preview/apply не должны принимать его до повторной сборки.

## Как добавить запись и пересобрать

Внеси запись в соответствующий tracked-файл:

- для всего домена и его поддоменов — `domain:example.com`;
- только для одного хоста — `full:host.example.com`;
- для IP-диапазона — IPv4 CIDR без префикса.

Далее на сервере из checkout `/opt/server-deployment`:

```bash
cd /opt/server-deployment

# Убедиться, что checkout DLC соответствует commit из manifest
sudo python3 lib/routing/protection_manager.py prepare-dlc-stage

# Проверить источники и RU-zone пересечения (без записи в Panel)
sudo python3 lib/routing/protection_manager.py client-source-preview \
  --ru-zone /etc/nftables.d/ru.zone

# Одна операция: собрать список и синхронизировать уже активные шаблоны
sudo python3 lib/routing/protection_manager.py client-update \
  --ru-zone /etc/nftables.d/ru.zone

# Для диагностики без обращения к Remnawave — только локальная сборка
sudo python3 lib/routing/protection_manager.py client-build \
  --ru-zone /etc/nftables.d/ru.zone
```

`client-update` выполняет сборку, RU-zone/provenance проверки и предпросмотр шаблонов в одном запуске. Если Client Whitelist уже имеет состояние `ACTIVE`, команда обновляет только форматы, разрешённые текущими Response Rules. При наличии изменений lifecycle сразу обновляет шаблоны: делает private backup, проверяет fingerprint Response Rules (или сохраняет явный scope Extended+), выполняет PATCH только изменившихся шаблонов, читает их обратно и при ошибке пытается восстановить прежнее состояние. Дополнительная команда или ввод `APPLY` не нужны: явным подтверждением служит выбор `client-update`. Если diff пустой, повторных PATCH нет. Если lifecycle имеет статус `OFF`, команда только собирает локальный артефакт и не включает защиту автоматически.

Меню `Manage → Routing & Protection → Edit domain sources` — это отдельный механизм runtime overrides: он сохраняет приватный override под `/var/lib/server-deployment`, а не редактирует файлы Git. Если override активен, его значения замещают базовый список источников. Для изменения tracked defaults редактируй файлы в репозитории и обновляй серверный checkout обычным Git-процессом.

## Восстановление Lifecycle после изменения только управляемых правил

Если `client-update` обнаруживает расхождение с сохранённым managed-состоянием, не удаляй lifecycle JSON или Sing-box sidecar и не отключай Whitelist вслепую. Пока состояние остаётся `ACTIVE`, используй отдельное согласование:

```bash
sudo python3 lib/routing/protection_manager.py client-reconcile-state
```

Команда сначала выполняет read-only проверку всех управляемых Subscription Templates. Она разрешает согласование только если:
- в Xray отличаются исключительно правила с зарезервированным `server-deployment:client-whitelist:v1:` ruleTag;
- в Sing-box разница ограничена правилами, точно перечисленными в ownership sidecar, а все такие правила присутствуют в текущем шаблоне;
- в Mihomo, Stash и Clash изменения ограничены зарезервированными блоками `# rw-whitelist-start` / `# rw-whitelist-end` и legacy cleanup-блоком `# rw-ru-direct-start` / `# rw-ru-direct-end`; обычные правила вне этих блоков сохраняются и сравниваются;
- все остальные настройки и правила совпадают с предыдущим managed-снимком; sidecar не содержит изменений за пределами управляемого Sing-box шаблона.

Если найдены сторонние изменения, нарушенные маркеры или неполный sidecar, команда завершается с `CONFLICT` и ничего не принимает. При безопасном расхождении она показывает preview и просит ввести `RECONCILE`.

Согласование меняет только локальный Lifecycle checkpoint. Оно:
- сохраняет исходные `original_payload` и `baseline_sidecar` для будущего отключения;
- принимает текущие проверенные managed-блоки и текущую managed-запись sidecar как checkpoint;
- создаёт приватную резервную копию предыдущего Lifecycle состояния и принятых payload;
- не отправляет PATCH в Remnawave, не переписывает sidecar и не меняет nftables.

После успешного согласования повтори штатное обновление через меню **Источники доменов и Whitelist → Обновить Whitelist и синхронизировать шаблоны** или команду `client-update`. Она применит актуальный сгенерированный список поверх согласованного checkpoint. При отключении Whitelist будут восстановлены первоначальные шаблоны, сохранённые до первого включения, а не промежуточный checkpoint.

## Пересборка белого списка и синхронизация шаблонов

- Manifest фиксирует конкретный release и полный commit SHA. Выбранный набор `dlc.tags` включается в provenance через SHA-256; изменение тегов делает старый generated artifact недействительным.
- `prepare-dlc-stage` подготавливает закреплённый commit и проверяет чистоту checkout.
- `client-build` — низкоуровневая локальная сборка для диагностики; она не обращается к Remnawave.
- `client-update` — штатная операция после изменения источников: сборка + проверки + синхронизация ACTIVE Subscription Templates через lifecycle.
- Плановый `source_auto_update.py` после успешного продвижения небольшого обновления также синхронизирует шаблоны. Крупные изменения сначала остаются в pending-кандидате; после подтверждения `PROMOTE` синхронизация выполняется автоматически.
- Если Client Whitelist выключен (`OFF`), ни ручное, ни плановое обновление источников не включит его само. Если шаблоны уже совпадают с результатом генерации, PATCH не отправляется.
- Если синхронизация завершается ошибкой, локальный валидированный source snapshot и backup остаются доступны; отчёт показывает ошибку и подсказывает повторить `client-update` после устранения причины. При состоянии `RECOVERY_REQUIRED` нужно сначала выполнить диагностику lifecycle, не запускать повторные PATCH вслепую.

Автообновление источников остаётся opt-in и управляется через меню `Manage → Routing & Protection → Source Auto-Update`. Оно не изменяет Server Guard, Config Profiles или nftables.


## Источник данных для генерации: GitHub или локальная копия

В меню Manage → Routing & Protection → Domain Sources & Whitelist → Client Whitelist generation data source выбирается, откуда генератор читает `client-whitelist.yaml` и перечисленные в нём ручные файлы:

- **GitHub** — перед подготовкой DLC, предпросмотром источников и сборкой артефакта обновляется отдельная копия репозитория из GitHub. Используется ветка, на которой установлен текущий checkout `/opt/server-deployment` (при необходимости её можно явно задать через `SD_GENERATION_GITHUB_BRANCH`). Источник фиксируется полным commit SHA в метаданных генерации.
- **Локальная копия** — генератор читает YAML и ручные файлы из текущего `/opt/server-deployment`, не обращаясь к GitHub.

GitHub snapshot находится в `/var/lib/server-deployment/routing/sources/generation-source-checkout`. Он изолирован от исполняемого checkout: выбор GitHub не выполняет `git pull` в `/opt/server-deployment` и не обновляет код сервера. При обнаружении локальных изменений в snapshot синхронизация прекращается, а изменения не перезаписываются. Первоначальный режим — `Локальная копия`, что сохраняет прежнее поведение.

Этот параметр не заменяет выбор DLC-провайдера `v2fly / RoscomVPN / Custom` и не меняет runtime overrides: он выбирает только Git/YAML-дерево, из которого читаются manifest и tracked ручные списки.
