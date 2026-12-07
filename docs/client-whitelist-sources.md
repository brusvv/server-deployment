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
sudo python3 lib/routing/protection_manager.py prepare-dlc

# Проверить источники и RU-zone пересечения (без записи в Panel)
sudo python3 lib/routing/protection_manager.py client-source-preview \
  --ru-zone /etc/nftables.d/ru.zone

# Собрать локальный generated artifact + provenance sidecar
sudo python3 lib/routing/protection_manager.py client-build \
  --ru-zone /etc/nftables.d/ru.zone

# Только чтение: проверить, как пять шаблонов будут изменены
sudo python3 lib/routing/whitelist/api.py preview \
  --expanded-list /var/lib/server-deployment/routing/generated/client-whitelist.txt
```

Сборка не меняет Remnawave. После проверки можно отдельно запустить защищённую операцию `api.py apply`; она требует интерактивного подтверждения `APPLY`, делает backup, проверяет конкурентные изменения и читает результат обратно.

Меню `Manage → Routing & Protection → Edit domain sources` — это отдельный механизм runtime overrides: он сохраняет приватный override под `/var/lib/server-deployment`, а не редактирует файлы Git. Если override активен, его значения замещают базовый список источников. Для изменения tracked defaults редактируй файлы в репозитории и обновляй серверный checkout обычным Git-процессом.

## Выбор proxy outbound в Xray Subscription Template



Xray renderer направляет сгенерированные Client Whitelist rules в proxy outbound. По умолчанию ожидается тег `proxy`. Если в выбранном Panel template он называется иначе, можно посмотреть фактические теги без изменения Panel:



```bash

sudo python3 lib/routing/whitelist/api.py inspect-xray

```



Команда показывает только имя выбранного Xray Subscription Template и пары `tag / protocol`; она не выводит client UUID, server settings или секреты.



Если `proxy` отсутствует и в шаблоне ровно один подходящий outbound с распознанным protocol, preview выбирает его автоматически. Если кандидатов несколько, preview останавливается и перечисляет их. Не нужно создавать новый outbound или менять шаблон вручную.



Чтобы закрепить конкретный tag, добавь `xray_proxy_tag` в приватный selector-файл `/var/lib/server-deployment/routing/template-selectors.json`. Сохрани существующие значения в `templates`, если они уже заданы:



```json

{

  "schema_version": 1,

  "templates": {

    "xray": null,

    "singbox": null,

    "mihomo": null,

    "stash": null,

    "clash": null

  },

  "xray_proxy_tag": "YOUR_PROXY_OUTBOUND_TAG"

}

```



Файл должен принадлежать `root:root`, иметь режим `0600`, каталог — `0700`. После выбора тега повтори `client-build`, затем `whitelist/api.py preview`. Тег используется только как `outboundTag` у созданных правил; исходные outbounds не переименовываются и не переписываются.



## Обновление DLC

Для upstream DLC включён автоматический **предложитель обновлений**, но не автоматическое применение:

- Workflow `.github/workflows/dlc-update.yml` запускается каждый понедельник в 04:23 UTC; его также можно запустить вручную через GitHub Actions.
- Скрипт сравнивает закреплённый commit с текущим upstream HEAD, разворачивает старую и новую версии по тем же 34 выбранным тегам и считает diff suffix/exact.
- Если upstream изменился, workflow обновляет pin и все derived count baselines, добавляет отчёт с добавленными/удалёнными доменами и создаёт либо обновляет PR `automation/dlc-update`.
- PR не изменяет Remnawave, подписки или nftables. Он нужен для проверки состава и CI перед слиянием.

### После слияния PR на VPS

Обнови checkout самого Server Deployment до commit с новым pin, затем:

```bash
cd /opt/server-deployment
git pull --ff-only

# Безопасно подготовить ровно commit из manifest
sudo python3 lib/routing/protection_manager.py prepare-dlc

# Проверить источники и пересечения CIDR с актуальным ru.zone
sudo python3 lib/routing/protection_manager.py client-source-preview \
  --ru-zone /etc/nftables.d/ru.zone

# Пересобрать generated artifact и provenance sidecar
sudo python3 lib/routing/protection_manager.py client-build \
  --ru-zone /etc/nftables.d/ru.zone

# Посмотреть будущие изменения пяти шаблонов
sudo python3 lib/routing/whitelist/api.py preview \
  --expanded-list /var/lib/server-deployment/routing/generated/client-whitelist.txt
```

`prepare-dlc` теперь может продвинуть существующий DLC checkout только при одновременном выполнении всех условий: origin совпадает с выбранным provider, рабочее дерево чистое, новый commit из manifest является fast-forward от текущего. При локальных изменениях, чужом origin или переписанной истории команда остановится и не будет делать reset/pull поверх неизвестного состояния.

Generated artifact на VPS пересобирается явно. Даже после обновления pin и успешной CI проверки production-подписки не меняются сами: для live apply по-прежнему нужны отдельный preview, RU-zone overlap check и typed confirmation `APPLY`.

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
sudo python3 lib/routing/protection_manager.py prepare-dlc

# Проверить источники и RU-zone пересечения (без записи в Panel)
sudo python3 lib/routing/protection_manager.py client-source-preview \
  --ru-zone /etc/nftables.d/ru.zone

# Собрать локальный generated artifact + provenance sidecar
sudo python3 lib/routing/protection_manager.py client-build \
  --ru-zone /etc/nftables.d/ru.zone

# Только чтение: проверить, как пять шаблонов будут изменены
sudo python3 lib/routing/whitelist/api.py preview \
  --expanded-list /var/lib/server-deployment/routing/generated/client-whitelist.txt
```

Сборка не меняет Remnawave. После проверки можно отдельно запустить защищённую операцию `api.py apply`; она требует интерактивного подтверждения `APPLY`, делает backup, проверяет конкурентные изменения и читает результат обратно.

Меню `Manage → Routing & Protection → Edit domain sources` — это отдельный механизм runtime overrides: он сохраняет приватный override под `/var/lib/server-deployment`, а не редактирует файлы Git. Если override активен, его значения замещают базовый список источников. Для изменения tracked defaults редактируй файлы в репозитории и обновляй серверный checkout обычным Git-процессом.

## Обновление DLC

Автоматического обновления DLC или generated whitelist сейчас нет.

- Manifest фиксирует конкретный release и полный commit SHA.
- `prepare-dlc` клонирует именно этот commit, если checkout ещё отсутствует. Существующий checkout проверяется на точное совпадение commit и чистоту; команда не делает `git pull` и не передвигает pin.
- `client-build` повторно разворачивает уже закреплённый DLC commit и объединяет его с ручными файлами. Это пересборка, а не обновление источника.
- Текущий GitHub Actions workflow `ci.yml` запускает проверки при push, pull request и вручную (`workflow_dispatch`); расписания `schedule` для обновления DLC нет.

Безопасная модель будущего автообновления — периодически проверять новый upstream commit и создавать Pull Request с обновлением pin, изменением DLC-count baseline, diff списков и результатами тестов. Не следует автоматически менять production-подписки: новый DLC может расширить список доменов или изменить маршрутизацию. Сначала review PR, затем явная пересборка и отдельное применение.
