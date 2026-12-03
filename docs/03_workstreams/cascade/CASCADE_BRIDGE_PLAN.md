# Remnawave cascade bridge

Полная историческая/техническая спецификация находится в [документе базовой ветки](../../../../docs/remnawave-cascade-bridge-plan.md).

## Ключевые решения

- VPS A — российский Entry; VPS B — зарубежная Panel + local Exit.
- Client-facing VLESS + XHTTP и inter-node Shadowsocks — разные transport layers.
- При включённом Geo Bridge выбран режим `direct`: российские назначения остаются на A, остальной выбранный трафик выходит через B.
- MTProto на B — отдельный Telemt path.
- Bridge disabled по умолчанию.
- VLESS Route отложен.
- Не останавливать B listener до eGamesAPI Teardown на Entry.

## Реализационная граница

Локальные patch adapters обеспечивают ограничения режима/порта и same-box совместимость. Они не создают live inbounds/outbounds, сервисного пользователя, routing или firewall policy сами по себе. Оператор выполняет live workflow в eGamesAPI с проверкой и подтверждением.
