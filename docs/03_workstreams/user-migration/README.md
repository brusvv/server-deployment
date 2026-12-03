# Remnawave user migration

Текущая реализация переноса пользователей и read-only audit живёт в отдельной ветке:

`feature/remnawave-user-migration` — HEAD `ef586b1afbb64c78a2085c9c330c125f65849e51` на момент документационного аудита.

Ветка не является ancestor текущей `feature/backup-restore-integration`. Функциональность не переносилась в этот baseline. См. [статус реализации и ограничения](USER_MIGRATION_STATUS.md).

Не использовать команды или интерфейсы этой ветки, пока реализация не будет выборочно интегрирована и протестирована в целевой ветке.
