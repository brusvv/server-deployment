> **Current checkpoint — 2027-01-01.** The authoritative execution and acceptance status is now maintained in [VPS2_CURRENT_EXECUTION_PLAN.md](../01_project/VPS2_CURRENT_EXECUTION_PLAN.md). Working branch: `work/vps2-extendedplus-final-audit-20261229`; code/test baseline: `0bc3e87660fb2a17579d9faa22bfe424cae4d3da`; GitHub Actions #9594: Fast/static PASS and Integration/filesystem PASS. Subsequent checkpoint commits are documentation-only; verify the live branch ref before further work. Runtime acceptance remains NOT_RUN. The historical checkpoints below are not current branch or release-policy statements.

---

# Состояние проекта — 2026-12-03

> Это baseline документационного аудита ветки `docs/structured-documentation`. Он описывает кодовую базу-основание `feature/backup-restore-integration`, а не объединённый результат всех feature-веток.

## Базовая ветка и происхождение

- **Документационная ветка:** `docs/structured-documentation`.
- **Кодовая база-основание:** `feature/backup-restore-integration`.
- **Исходный HEAD при создании:** `8701b8c0fdc3278863834f1184bf4d8b8bd9c215`.
- Ветка создана от указанного HEAD; функциональные файлы в рамках этой работы не меняются.
- Миграция пользователей существует отдельно в `feature/remnawave-user-migration` (HEAD на момент сверки: `ef586b1afbb64c78a2085c9c330c125f65849e51`). Она не входит в baseline этой ветки и не считается интегрированной.
- Никакие feature-ветки не сливаются автоматически вследствие сходства документации.

## Текущие возможности baseline

| Область | Состояние по исходникам baseline | Граница |
|---|---|---|
| Три установочных профиля | Реализованы | Профиль описывает порядок стадий, а не завершённую production-топологию |
| eGamesAPI Panel + local Node | Реализован guarded запуск закреплённого источника | Комбинированный режим upstream не рекомендует для production |
| Container audit | Реализован | Проверяет ожидаемые контейнеры и health checks; не заменяет end-to-end проверку |
| Nginx fingerprint hardening | Реализован отдельным helper | Subscription custom headers и branding требуют ручной настройки Panel |
| Сетевой адаптер | Guided/manual hand-off | Не редактирует Config Profile автоматически |
| MTProxyL | Только локальный reviewed installer | Не скачивает произвольный upstream installer автоматически |
| HAProxy | Guarded adapter к существующей конфигурации MTProxyL | Не самостоятельный установщик HAProxy |
| WARP/MASQUE | Опциональная интеграция | Сам outbound не гарантирует перенаправление пользовательского трафика |
| Shadowsocks A→B bridge | Подготовка настроек и eGamesAPI patch adapters | Живой inbound/outbound, firewall и routing выполняются через eGamesAPI вручную |
| Файловые архивы проекта | Создание, список, структурная проверка, восстановление | Не включают PostgreSQL/Valkey Docker volumes |
| Миграция пользователей Remnawave | Отдельная feature-ветка | Не входит в текущий baseline; API перенос и read-only audit см. [документ миграции](../03_workstreams/user-migration/USER_MIGRATION_STATUS.md) |

## Приоритеты документационной синхронизации

1. Держать единый статус реализации и тестирования.
2. Сохранить различие между архивом файлов проекта и резервной копией PostgreSQL.
3. Не обещать автоматическое развёртывание A→B bridge.
4. Отдельно фиксировать автоматизацию и ручные действия оператора.
5. При переносе миграции пользователей сначала проверить ancestry и diff исходников, затем выборочно переносить реализацию.
6. Не объявлять live VPS acceptance пройденной на основании CI или source review.

## Текущая тестовая граница

Документ [план проверки установщика](../05_quality/INSTALLER_VALIDATION_PLAN.md) описывает матрицу стандартного, расширенного и каскадного сценариев. В нём отдельно отмечено, какие тесты локальные/автоматические, а какие требуют disposable VM или двух VPS.

Точный актуальный результат CI нужно получать для HEAD, который проверяется. Исторические workflow runs и результаты из других веток не являются свидетельством для этого baseline.
