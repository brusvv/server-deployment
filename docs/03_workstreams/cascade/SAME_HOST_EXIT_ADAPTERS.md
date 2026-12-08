# Same-host Exit compatibility and bridge adapters

В eGamesAPI Server Routing same-public-IP guard изначально блокировал сценарий, когда Panel и Exit Node находятся на одном VPS B. Локальный compatibility patch допускает этот сценарий только при наличии совпадающей, подключённой Node с активным профилем.

Managed bridge adapter:
- читает только `SS_BRIDGE_ENABLED` и `SS_BRIDGE_PORT` из выбранного config;
- при выключенном мосте блокирует setup/attach, но оставляет teardown доступным;
- принудительно использует сохранённый порт и `direct` mode;
- проверяет точный upstream source context и отказывается патчить неизвестную версию;
- делает backup и требует подтверждения `APPLY`.

Patch не вызывает API и не создаёт live routing/firewall. Перед отключением сначала выполнить eGamesAPI Teardown, затем вручную проверить остаточный SS inbound и лишь после этого сбрасывать локальный enable flag.

См. [полный plan](CASCADE_BRIDGE_PLAN.md).
