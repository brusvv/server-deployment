# Профили установки Remnawave

## Standard

Стадии: `preflight → backup → system → remnawave → validate`.

eGamesAPI combined mode устанавливает Panel + локальную Node, subscription page и reverse proxy. Upstream предупреждает, что комбинированный Panel + Node режим не рекомендуется для production.

## Extended

Стадии: `preflight → backup → system → remnawave → adapter → mtproxyl → haproxy → validate → warp-masque`.

MTProxyL, HAProxy и WARP/MASQUE — optional stages. HAProxy адаптирует уже существующую MTProxyL custom config и требует подходящий активный backend.

## Cascade A / Entry

Стадии: `preflight → backup → system → validate`.

Это подготовка VPS A. Профиль не устанавливает/регистрирует Node, не создаёт inbound и не конфигурирует routing.

## Cascade B / Panel + Exit

Стадии: `preflight → backup → system → remnawave → adapter → mtproxyl → haproxy → validate → warp-masque`.

Размещает Panel и локальную Exit Node на VPS B. Не создаёт автоматически live A→B Shadowsocks bridge.

## Общие правила

Профиль не должен объявлять компонент установленным, если соответствующая стадия была skipped. Не расширяйте обязанности профиля без кода, проверок предусловий, rollback и тестов.
