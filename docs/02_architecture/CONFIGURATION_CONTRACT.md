# Контракт конфигурации

## Файлы

| Файл | Содержание |
|---|---|
| `config/domains.env.example` | Домены и SNI |
| `config/ports.env` | Bridge port/settings и сетевые порты |
| `config/services.env` | Пути к сервисам и имена unit |
| `config/warp-masque.env.example` | Необязательные WARP/MASQUE overrides |

## Backup settings

- `BACKUP_DIR` — куда записываются новые project archives и pre-restore safety copies.
- `BACKUP_SOURCE_DIR` — каталог, из которого команда list получает архивы; по умолчанию равен `BACKUP_DIR`.

Оба значения нормализуются и проверяются до операций записи/восстановления. Каталоги должны быть раздельно доступны root. Документированный интерфейс относится к `.tar.gz` файловым архивам проекта, а не к PostgreSQL custom-format dump.

## Секреты

- Не коммитить реальные env-файлы.
- Не помещать API tokens, passwords, private keys, subscription UUIDs и MTProxy secrets в документацию.
- Примеры использовать только с фиктивными значениями.
