# Архитектура

- [TARGET_ARCHITECTURE.md](../07_repository_audit/TARGET_ARCHITECTURE.md) — целевая архитектура репозитория, границы слоёв, state/evidence, ownership, workflows и порядок перестройки. Это план, не описание текущей реализации.\n- [INSTALLER_ARCHITECTURE.md](INSTALLER_ARCHITECTURE.md) — компоненты, поток управления, профили и контракты стадий.
- [DEPENDENCY_AND_PERSISTENCE_RULES.md](DEPENDENCY_AND_PERSISTENCE_RULES.md) — действующие правила зависимостей и контракт атомарной записи.
- [SOURCE_MODULE_INDEX.md](SOURCE_MODULE_INDEX.md) — карта исходных модулей и тестовых entry points.
- [CONFIGURATION_CONTRACT.md](CONFIGURATION_CONTRACT.md) — конфигурационные файлы, значения по умолчанию и чувствительные данные.
- [REMNAWAVE_API_AUTH.md](REMNAWAVE_API_AUTH.md) — общий API token Remnawave, безопасное хранение, жизненный цикл, интеграция WARP и отличие от Subscription Page token.
- [ROUTING_PROTECTION_ARCHITECTURE.md](ROUTING_PROTECTION_ARCHITECTURE.md) — Client Whitelist, Server RU Guard, nftables RU Guard, Router Export, Routing Profiles и вариант Extended+.
- [ROUTING_CONTROL_PLANE_TARGET.md](ROUTING_CONTROL_PLANE_TARGET.md) — proposed target architecture for unified routing sources, policies, target compilers, deployment lifecycle and runtime verification.

Архитектурные документы описывают фактическое устройство ветки-основания. Предложения по будущей архитектуре должны быть явно помечены как план.

- [Resource Ownership Contract](RESOURCE_OWNERSHIP_CONTRACT.md) — ownership evidence, adoption, and fail-closed mutation rules.
- [CLI and Management UX Architecture](CLI_AND_MANAGEMENT_UX.md) — installer/management split, shared actions, TUI/CLI contracts and safety gates.
- [Management UI Inventory](MANAGEMENT_UI_INVENTORY.md) — current management menu map and target action/CLI mapping.
