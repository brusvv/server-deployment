# Optimization plan

## 1. Principle

Optimize for correctness, maintainability, operational safety and measured runtime cost. Do not optimize source line count or introduce abstractions without a demonstrated benefit.

No before/after performance claims are available yet. The initial work is profiling and static duplication analysis.

## 2. Priority order

### P0 — Safety before speed

- Make uninstall stop/disable failures abort deletion.
- Establish exclusive resource ownership before Docker volume/image/path removal.
- Require verified backup before destructive restore/update/migration.
- Ensure all subprocess and Docker command failures propagate.
- Add locks and crash-safe operation records for high-risk lifecycle changes.

### P1 — Reduce duplicated policy and state interpretation

- Inventory duplicated env/config parsing across shell and Python.
- Inventory repeated systemd/socket/Docker probes.
- Compare HAProxy parser implementations and define shared tested primitives.
- Consolidate state vocabulary and evidence structures.
- Replace ad-hoc per-menu status logic with one inspector snapshot per screen/action.
- Establish one source of truth for MTProxyL release compatibility and pinned renderer baselines.
- Centralize path, ownership and safe-file-replacement primitives where semantics truly match.

### P2 — Runtime and CI efficiency

- Measure command counts and elapsed time for install check, management menu refresh and selected workflows.
- Avoid repeated Docker/systemd/API probes when a fresh immutable snapshot can be reused safely.
- Add explicit network timeouts and retry budgets to all external calls.
- Cache only immutable, content-addressed artifacts; never cache mutable runtime status without TTL/invalidation.
- Split CI jobs only when it reduces wall-clock time without weakening required gates.
- Use test selection/manifest to avoid accidental duplicate execution while preserving full required coverage.

### P3 — Maintainability and UX

- Remove dead code only after reference and compatibility checks.
- Generate source/module/test indexes where possible.
- Standardize Python CLI output and exit-code contracts.
- Standardize shell logging, prompts, and confirmation handling.
- Simplify menu navigation after the action registry and state model exist.

## 3. Specific candidate areas

| Area | Candidate | Expected benefit | Risk / proof required |
|---|---|---|---|
| Config | Parse env files once into normalized immutable config | Less repeated parsing and fewer precedence bugs | Test exports, quoting, comments, overrides and shell/Python parity |
| Inspection | Reuse one per-operation snapshot | Fewer system calls and consistent decisions | Revalidate sockets/service state before mutation |
| HAProxy | Shared lexical/parser primitives with separate policies | Less parser drift | Corpus tests for comments, quoting, sections, multiline and unsupported directives |
| Remnawave API | Shared HTTP/error/redaction contract | Consistent timeouts and secret-safe errors | Token creation, 401/403, malformed JSON, retries and ambiguous POST outcome |
| Lifecycle | Reusable atomic file transaction | Consistent backup/replace/reload/rollback | Crash injection at every transaction boundary |
| Docker | One normalized Compose inventory | Avoid inconsistent service/volume discovery | Compose project names, multiple files, profiles, labels and shared images |
| Tests | One manifest as canonical test inventory | Easier CI coverage review | Detect missing, duplicate and unreferenced tests |
| Docs | Generate source/test index from repository metadata | Avoid stale maps | Stable ordering and manual ownership descriptions |

## 4. Measurement plan

Before optimization, record:
- `bash install.sh --check` elapsed time and subprocess count;
- management menu startup/status refresh elapsed time and per-adapter calls;
- representative MTProxyL/HAProxy inspect and preview elapsed time;
- routing preview/generation elapsed time and network bytes;
- backup create/list/restore time and archive size;
- CI fast and integration wall-clock duration, cache hit rate and per-test durations.

For Python, use `cProfile` or targeted timers around expensive pure operations. For shell workflows, wrap subprocess boundaries and record monotonic duration. Do not log secrets or full environment values.

Benchmark on a disposable environment with fixed CPU/network/storage and pinned dependency versions. Compare at least three runs where practical; report median and range.

## 5. Optimization acceptance criteria

- No behavior or safety regression.
- Every changed path has focused regression tests.
- Measured improvement is reproducible and relevant (runtime, subprocess count, API calls, memory or complexity).
- No stale status cache or race introduced.
- No loss of diagnostic detail.
- No weakening of CI/acceptance coverage.
- Any additional dependency has a clear maintenance/security justification.

## 6. Explicit non-goals

- No broad rewrite of Bash into Python solely for stylistic reasons.
- No generic framework for a handful of operations.
- No premature async/concurrency for short local commands.
- No cache for security-sensitive or volatile runtime facts without strict invalidation.
- No automatic deletion of legacy compatibility paths before migration tests prove they are unused.


## 7. Newly confirmed optimization/architecture targets

- **Configuration contract:** remove semantic drift between shell-sourced env files and Python's restricted `parse_env`; establish one grammar and shared contract tests before replacing parsers.
- **Backup restore:** move from validation-then-extract-to-root toward staged extraction and a path-safe apply layer. Do not optimize restore by parallel extraction; safety and recoverability take precedence.
- **HAProxy providers:** separate shared route intent from provider-specific rendering/lifecycle. Preserve MTProxyL-managed behavior first; do not build external mode until standalone Telemt backend capability is proven.
- **Ingress discovery:** inspect all HAProxy instances and actual :80/:443 owners rather than trusting configured service paths alone. Reuse an immutable per-operation snapshot, but revalidate immediately before cutover.

- **Restore symlink policy:** lexical path containment is insufficient when a restored symlink can resolve through an existing in-root symlink to an outside location. Prefer rejecting archive symlinks in the first hardening iteration; if compatibility requires them, implement a no-follow target walk and regression tests for nested/dangling links.
