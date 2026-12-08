# Git branch workflow

## Rules
1. Record base branch and exact base SHA before creating a working branch.
2. Compare ancestry and per-file changes before importing work from another feature branch.
3. Prefer selective migration when branches diverged.
4. Never merge a full feature branch merely because one file or document is needed.
5. Preserve source branch and commit provenance.
6. Separate documentation-only changes from source-code changes.
7. Verify branch HEAD after writes.

## Current documentation task
- Source baseline: `feature/backup-restore-integration`.
- Base SHA: `8701b8c0fdc3278863834f1184bf4d8b8bd9c215`.
- Working branch: `docs/structured-documentation`.
- Reference docs: `brusvv/dots_inventory-`, `feature/supply-correction-dev-port`, tree `dc75ff12a5c3235f524116211be69291b116b92d`.
- Scope: structured navigation, status, architecture, workstreams, platform, quality and history docs; no functional code edits.

## Cross-branch warning
`feature/remnawave-user-migration` diverges from this branch. Its source migration should be ported only after focused code review, tests and ancestry audit.
