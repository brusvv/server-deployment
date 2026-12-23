# server-deployment documentation

Стартовая точка для навигации по технической документации проекта. Документы разделены по роли: текущее состояние, архитектура, функциональные направления, эксплуатация, качество и история.

- [01 — Project](01_project/README.md) — roadmap, status, scope and acceptance criteria.
- [02 — Architecture](02_architecture/README.md) — installer architecture, source index and configuration contract.
- [03 — Workstreams](03_workstreams/README.md) — Remnawave profiles, cascade, MTProto, backups and user migration.
- [04 — Platform](04_platform/README.md) — branch workflow, installation/runtime and backup operations.
- [05 — Quality](05_quality/README.md) — validation plan, test catalog, lifecycle and evidence template.
- [06 — History](06_history/README.md) — branch audit, decisions and dated baseline.
- [07 — Repository audit](07_repository_audit/README.md) — repository-wide source audit, architecture review, optimization plan and refactoring roadmap.
- [Product Readiness Audit](07_repository_audit/PRODUCT_READINESS_AUDIT.md) — current end-to-end product state, user journeys, MUP, critical backlog and readiness scores.
- [Operational Guide](07_repository_audit/OPERATIONAL_GUIDE.md) — verified install, management, routing, protection, backup and recovery commands; explicitly labels disabled/unverified flows.

## Documentation conventions

1. Current status belongs in one roadmap; specs, architecture, validation plans and evidence have separate jobs.
2. A documented idea is not an implemented feature. Verify source and tests before changing status.
3. PASS must identify exact commit, environment, command/probe, date and log or workflow.
4. Keep static, local regression, mocked, disposable-VM, two-VPS and live acceptance evidence separate.
5. Preserve historical notes with a date and exact source SHA; do not promote old evidence to current status.
6. Use repository-relative links and update indexes when files move.
7. Never commit server secrets, API tokens, private keys, subscription UUIDs or real private configuration.
8. Do not claim project tar archives contain PostgreSQL or Docker volume data.
9. Feature-branch functionality must be labelled with its source branch until selectively integrated.
10. Documentation-only changes must not silently modify source, installer behavior or deployment configuration.
