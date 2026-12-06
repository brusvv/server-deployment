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

## Обновление DLC

Автоматического обновления DLC или generated whitelist сейчас нет.

- Manifest фиксирует конкретный release и полный commit SHA.
- `prepare-dlc` клонирует именно этот commit, если checkout ещё отсутствует. Существующий checkout проверяется на точное совпадение commit и чистоту; команда не делает `git pull` и не передвигает pin.
- `client-build` повторно разворачивает уже закреплённый DLC commit и объединяет его с ручными файлами. Это пересборка, а не обновление источника.
- Текущий GitHub Actions workflow `ci.yml` запускает проверки при push, pull request и вручную (`workflow_dispatch`); расписания `schedule` для обновления DLC нет.

Безопасная модель будущего автообновления — периодически проверять новый upstream commit и создавать Pull Request с обновлением pin, изменением DLC-count baseline, diff списков и результатами тестов. Не следует автоматически менять production-подписки: новый DLC может расширить список доменов или изменить маршрутизацию. Сначала review PR, затем явная пересборка и отдельное применение.
