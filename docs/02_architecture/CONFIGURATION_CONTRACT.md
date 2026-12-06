# Контракт конфигурации

## Файлы

| Файл | Содержание |
|---|---|
| `config/domains.env.example` | Домены и SNI |
| `config/ports.env` | Bridge port/settings и сетевые порты |
| `config/services.env` | Пути к сервисам и имена unit |
| `config/warp-masque.env.example` | Необязательные WARP/MASQUE overrides |
| `config/routing/profiles/*.yaml` | Версионируемые политики маршрутизации, независимые от install profiles |
| `config/routing/lists/` | Перенесённые исходные домены/CIDR и curated router list; DLC service list генерируется в runtime state, RU IP database ещё требует отдельного validated source stage |
| `config/routing/sources/*.yaml` | SHA-256 происхождения исходного VPN handoff, точные DLC tags/manual entries, RU rules и allow exceptions |

## Backup settings

- `BACKUP_DIR` — куда записываются новые project archives и pre-restore safety copies.
- `BACKUP_SOURCE_DIR` — каталог, из которого команда list получает архивы; по умолчанию равен `BACKUP_DIR`.

Оба значения проверяются как абсолютные непустые пути вне корня файловой системы; прямые symlink и path traversal запрещены. Каталоги должны быть доступны root. `BACKUP_SOURCE_DIR` используется только для просмотра архивов верхнего уровня (`*.tar.gz`); архивы с ошибкой структурной проверки отображаются как `INVALID`. Документированный интерфейс относится к `.tar.gz` файловым архивам проекта, а не к PostgreSQL custom-format dump.

## Routing Core dependency

- Python-модули Routing Profile используют PyYAML. На Ubuntu пакет устанавливается как `python3-yaml`; CI устанавливает PyYAML для выбранного Python через pip.
- Отсутствующие или пустые обязательные routing lists являются ошибкой валидации, а не поводом пропустить часть политики.
- Client Whitelist DLC expansion использует закреплённый release/commit из `config/routing/sources/client-whitelist.yaml`; сгенерированный список хранится в runtime state, не в Git.

## Секреты

- Не коммитить реальные env-файлы.
- Не помещать API tokens, passwords, private keys, subscription UUIDs и MTProxy secrets в документацию.
- Примеры использовать только с фиктивными значениями.
