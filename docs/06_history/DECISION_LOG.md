# Decision log

| Date | Decision | Constraint | Status |
|---|---|---|---|
| 2026-12-03 | Use structured docs sections inspired by dots_inventory- | Navigation, single current-status owner, architecture/workstreams/quality/history separation | Adopted |
| 2026-12-03 | Keep user migration documented as an external branch capability | Its source branch diverges and is not integrated | Adopted |
| 2026-12-03 | Distinguish project tar archives from PostgreSQL dumps | Current archive module excludes DB volumes | Adopted |
| 2026-12-03 | Keep live cascade bridge operator-driven | Local adapters do not provision all routing/firewall objects | Adopted |
| 2026-12-04 | Use `docs/structured-documentation` as the provisional reviewed target after CI | It is 69 commits ahead of `feature/backup-restore-integration`, with 35 documentation files + README only | Pending CI / owner approval |
| 2026-12-04 | Do not merge any Backup/Restore bootstrap-fix branch wholesale | Current baseline has more complete backup browsing/validation and safer extraction flags | Adopted |
| 2026-12-04 | Port WARP changes selectively, not by branch merge | WARP branch is 88 commits behind baseline; local API requires live Panel acceptance | Adopted |
| 2026-12-04 | Keep user migration separate until tests and schema/API verification exist | No dedicated migration tests; partial Apply has no rollback | Adopted |
| 2026-12-04 | Do not merge `main` into feature line for its two unique commits | Bootstrap behavior is already represented in current baseline; README scope is branch-specific | Adopted |

| 2026-12-04 | Split CI into fast/static and integration/local jobs on an isolated candidate branch | Keep legacy local aggregator; no merge to main before exact-SHA CI and acceptance | In progress |
| 2026-12-04 | Keep test lifecycle separate from run result | Manifest lifecycle is not PASS; exact-SHA evidence remains NOT_RUN until CI/acceptance is observed | Adopted |
| 2026-12-04 | Preserve installer orchestration compatibility entrypoint while splitting PTY scenarios | `tests/installer-orchestration.py` remains the CI entrypoint; focused modules are structural decomposition only | Adopted |
| 2026-12-04 | Keep source-text installer contracts explicitly classified as needs_update | Static source assertions are not behavioral or VM acceptance evidence | Adopted |
| 2026-12-04 | Keep `test/ci-suite-separation` as a test-infrastructure candidate, not the final integration target | No merges/deletions; candidate has no observed successful workflow run or status checks yet | In progress |
| 2026-12-04 | Replace the mandatory system-stage decline source assertion with a PTY runtime regression | Fake apt-get/install commands prove that declining does not begin system modifications; successful install and VM acceptance remain out of scope | Adopted |

| 2026-12-04 | Record successful fast/integration CI for the candidate and its documentation update | PASS is scoped to exact SHA `c63ff3c95f2406ba8d2d544458315b3427866b90` and run #47248040304; no VM/two-node/live acceptance implied | Adopted |
| 2026-12-04 | Считать Backup/Restore PR #5 уже представленным в candidate ancestry; не переносить повторно | `feature/backup-restore-integration` — предок `test/ci-suite-separation`; PR #5 открыт, но его HEAD не добавляет уникальных коммитов относительно candidate | Adopted |
| 2026-12-04 | Не вливать PR #4 / `fix/backup-restore-bootstrap-clean-final` целиком | 12 unique commits на fix-ветке, но её snapshot уступает candidate по BACKUP_SOURCE_DIR, validation/inventory, extraction flags и полноте тестов | Adopted |
| 2026-12-04 | Разбирать WARP ветки по отдельным функциональным изменениям | `fix/warp-skip-and-redirect-all`: 3 unique commits; `fix/warp-local-panel-api`: 22 unique commits; переносить код только вместе с тестами и не merge-ить ветки целиком | In progress |
| 2026-12-04 | Сохранить User Migration отдельной веткой | 23 unique commits относительно общего предка candidate; нет доказательств безопасного partial-apply/recovery на live API | Adopted |
| 2026-12-04 | Зафиксировать повторный CI PASS на актуальном candidate | Exact SHA `ac417a8cabc1fe173b784907e6c0bc4e166c0f9`, run #47248760909, оба job success; не означает VM/two-node/live acceptance | Adopted |
| 2026-12-04 | Выборочно перенести `HTTP_REDIRECT_DOMAINS=all` из WARP branch | Sentinel разрешён только как единственное значение redirect list; SNI/WEB и ACME HTTP-01 защищены тестами; exact-HEAD CI ещё ожидается | In progress |
| 2026-12-04 | Не переносить WARP local Panel API и User Migration одним блоком | Local Panel API требует отдельной API/security review; migration имеет partial-apply без rollback и не имеет dedicated tests | Adopted |
| 2026-12-04 | Не вливать PR #4; PR #5 считать уже включённым в candidate ancestry | #5 branch is ancestor; #4 имеет 12 unique commits, но более старый и менее полный backup snapshot | Adopted |
