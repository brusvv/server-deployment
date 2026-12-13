# Архитектура установщика

## Основные компоненты

| Путь | Ответственность |
|---|---|
| `install.sh` | Bootstrap, CLI entry point, запуск check/run и backup-команд |
| `installer/menu.sh` | Интерактивный выбор профиля и подтверждение |
| `installer/main.sh` | Диспетчеризация профилей и стадий |
| `profiles/` | Состав, порядок и optional stages профиля |
| `modules/` | Исполняемые стадии установки/настройки |
| `lib/` | Общие функции, конфигурация, backup и сетевые примитивы |
| `checks/` | Read-only аудиты и guarded adapters |
| `tests/` | Локальные регрессионные проверки |
| `docs/` | Спецификации, планы проверки и эксплуатационная документация |

## Варианты развёртывания

| Профиль | Стадии |
|---|---|
| Standard | `preflight → backup → system → remnawave → api? → validate` |
| Extended | `preflight → backup → system → remnawave → api? → adapter → mtproxyl? → haproxy? → validate → warp-masque?` |
| Extended+ (проектируется) | Та же одиночная топология, что Extended; действительный API и `routing-protection` обязательны, Client Whitelist + оба RU Guard включены |
| Cascade A / Entry | `preflight → backup → system → validate` |
| Cascade B / Panel + Exit | `preflight → backup → system → remnawave → api? → adapter → mtproxyl? → haproxy? → validate → warp-masque?` |

Cascade A выполняет подготовку хоста. Она не устанавливает и не регистрирует Remnawave Node, не создаёт VLESS inbound и не настраивает A→B routing.

Cascade B разворачивает Panel и локальный Exit Node; живой Shadowsocks bridge автоматически не создаётся.

Extended+ — проектируемая комплектация Extended, а не новая серверная топология. Она добавит обязательную стадию Routing & Protection после настройки общего API-доступа. Client Whitelist, Server Xray RU Guard и nftables RU Guard будут включены; базовый Extended сохранит прежнее поведение. До реализации stage и acceptance tests Extended+ не должен быть доступен как рабочий пункт меню. Выбор следует разместить как подпункт семейства Extended: `Extended` или `Extended+`; пункты Standard и Cascade не меняются.

## Контракт меню и диспетчера

- Выбор и отображение профиля — read-only.
- Запуск происходит только после явного подтверждения.
- Required stage failure прекращает профиль.
- Optional stage может вернуть специальный skipped status.
- Skipped не должен отображаться как installed/completed.
- Non-interactive запуск без команды сохраняет check-only поведение.
- Dry-run не должен создавать архивы или менять систему.

## eGamesAPI контракт

eGamesAPI запускается из закреплённого commit и проходит проверки source/script. После запуска проверяются контейнеры Panel, DB, cache, Nginx, subscription page и Node, включая доступные health checks. Затем вызывается Nginx hardening helper.

Закрепление git commit не фиксирует все runtime image tags и fallback downloads. Для строгой воспроизводимости потребуются immutable image digests и ревью fallback-артефактов.

## HAProxy контракт

HAProxy stage адаптирует существующую активную конфигурацию MTProxyL. Это не установка HAProxy. Перед заменой конфиг проверяется соответствующим binary; при ошибке reload выполняется восстановление предыдущего файла.

## Связанные документы

- [План приёмки установщика](../05_quality/INSTALLER_VALIDATION_PLAN.md)
- [Карта исходников](SOURCE_MODULE_INDEX.md)
- [Конфигурация](CONFIGURATION_CONTRACT.md)

## CLI, TUI и management UX

Целевой контракт разделения установщика и повседневного управления, общего action layer, CLI, инспекторов и UX подтверждений описан в [CLI_AND_MANAGEMENT_UX.md](CLI_AND_MANAGEMENT_UX.md). Фактические пункты текущего management меню и их целевые action IDs перечислены в [MANAGEMENT_UI_INVENTORY.md](MANAGEMENT_UI_INVENTORY.md). Эти документы задают целевое состояние; они не означают, что весь CLI уже реализован.
