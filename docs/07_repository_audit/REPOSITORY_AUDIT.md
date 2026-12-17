# Repository audit

## 1. Audit metadata

| Field | Value |
|---|---|
| Repository | `brusvv/server-deployment` |
| Branch | `feature/mtproxyl-haproxy-nginx-inspector` |
| Baseline commit | `dd1562b0e3a4a4121ee07144455f4f0c6aac407f` |
| Snapshot date | 2026-12-13 |
| Tracked paths | 262 |
| Audit status | Initial inventory + critical-path source review; not yet exhaustive |
| Production changes | None |

This document intentionally separates verified source findings from areas still awaiting deeper inspection. The repository is too broad to claim a complete line-by-line audit from a directory inventory alone.

## 2. Scope and inventory

The recursive Git tree contained 262 tracked paths. Major areas:

- `.github/workflows/`: CI and scheduled workflows.
- `install.sh`, `installer/`: bootstrap, CLI, menu, profile selection and stage orchestration.
- `profiles/`: Standard, Extended, Extended+, and Cascade role compositions.
- `modules/`: host/system, Remnawave, MTProxyL, HAProxy, backup, routing, migration and uninstall stages.
- `lib/`: common shell/configuration helpers, Python lifecycle managers, Remnawave API, HAProxy adapters, routing core and backup archive logic.
- `checks/`: read-only audits and guarded integration checks.
- `scripts/`: pinned MTProxyL wrapper, release discovery/compatibility and DLC pinning.
- `config/`: environment contracts, service paths, ports, routing policies and source manifests.
- `tests/`: shell/Python unit, integration, PTY, fixture and backup/restore tests.
- `docs/`: architecture, platform runbooks, workstreams, acceptance plans and history.
- `vendor/`: pinned third-party MTProxyL source snapshot.
- `web/`: static web assets.

The source inventory is broad and test-rich, but the existence of tests does not establish that all production paths are exercised. See the acceptance gaps in `docs/05_quality/TEST_CATALOG.md`.

## 3. Evidence baseline

### CI design

`.github/workflows/ci.yml` defines two jobs:
- `fast-static`: ShellCheck, Bash syntax, Python compilation, manifest validation and fast/local regressions.
- `integration-regression`: PTY orchestration, mock integration, logging, hand-off, backup/restore and bootstrap tests.

The scripts are explicit:
- `tests/ci-fast.sh`
- `tests/ci-integration.sh`

Baseline run [49103113405](https://github.com/brusvv/server-deployment/actions/runs/49103113405) completed successfully. Both `Integration and filesystem regressions` and `Fast and static regressions` jobs concluded `success`. This is a valid CI baseline for commit `dd1562b` only; documentation commits made afterward have not been independently tested by a new workflow, and this result does not prove live VPS acceptance.

### Existing architecture documentation

The repository already has substantial design material:
- `docs/02_architecture/INSTALLER_ARCHITECTURE.md`
- `docs/02_architecture/CONFIGURATION_CONTRACT.md`
- `docs/02_architecture/SOURCE_MODULE_INDEX.md`
- `docs/05_quality/TEST_CATALOG.md`
- `docs/05_quality/DEFECT_BACKLOG.md`

The new audit must reconcile these documents rather than create competing definitions. In particular, `SOURCE_MODULE_INDEX.md` and the test catalog should become generated or mechanically checked where feasible.

## 4. Confirmed findings

### AUD-001 — Component uninstall continues after service stop/disable failure

**Severity:** P0 / destructive lifecycle safety  
**File:** `modules/09-uninstall-components.sh`  
**Baseline:** `dd1562b0e3a4a4121ee07144455f4f0c6aac407f`

The uninstall loop currently runs:

```bash
systemctl disable --now "$unit" || warn "Could not stop/disable $unit"
...
rm -f -- "$unit_path"
...
rm -rf -- "$p"
```

A failed stop/disable is downgraded to a warning, after which the unit file and configured component paths can still be removed. This can leave a running process whose executable/configuration has been deleted, or remove files while the service remains active.

**Required behavior:** abort removal of the affected component if stop/disable fails; verify the unit is inactive; only then remove the unit file and owned paths. If a service cannot be inspected or stopped, preserve files and report a blocked state. Add a test where systemctl stop/disable fails and assert that no unit file or component path is deleted.

### AUD-002 — Uninstall removes Docker volumes and all project images without proving exclusive ownership

**Severity:** P0 / data-loss risk  
**File:** `modules/09-uninstall-components.sh`

The current path invokes `docker compose down --rmi all --volumes --remove-orphans`. It also removes multiple configured application directories and Server Deployment state. The warning text acknowledges that named volumes/database contents are destroyed and that image tags may be shared.

The code does not establish an ownership manifest proving that every selected volume/image/resource is exclusively owned by this application before deleting it. A Compose project boundary is not sufficient proof that an image tag is not shared with another project.

**Required behavior:** split uninstall into component-scoped operations; default to preserving data volumes; require explicit separately confirmed data destruction; inspect Docker labels/project ownership and image references before removing any shared object. Never use global Docker prune as an uninstall shortcut.

### AUD-003 — Repository state is not represented by one authoritative lifecycle model

**Severity:** P1 / architecture risk; requires wider validation  
**Evidence:** `lib/haproxy_bootstrap_manager.py`, `config/services.env`, active HAProxy config and menu state handling in `installer/manage.sh`.

The SNI bootstrap manager infers ACTIVE from a combination of listener presence, process identity, systemd active state and two operator-managed flags. Its status code itself documents a constrained set of evidence. Other menu areas have their own status logic and state vocabularies.

This is not yet proof that every subsystem has inconsistent state. It is sufficient evidence that lifecycle/state modeling is distributed and must be audited for duplication and conflicting interpretations.

**Required behavior:** define shared inspection evidence types and component state contracts. A state must distinguish observed facts from operator attestations and inferred state. Unknown/conflicting states must block destructive actions.

### AUD-004 — Multiple HAProxy parsers/inspectors exist and need a shared contract review

**Severity:** P1 / maintainability and correctness risk  
**Evidence:** `lib/haproxy_config.py`, `lib/haproxy_bootstrap_config.py`, `checks/mtproxyl-offline-render.py`, `checks/mtproxyl-readiness.py`, `checks/mtproxyl-runtime-inspect.py`.

The same domain (HAProxy configuration and runtime readiness) is represented by several modules. Some separation may be justified by different trust boundaries and execution contexts; this is not an instruction to collapse everything into one module. Audit parser behavior, tokenization, supported syntax, and test fixtures before deciding which primitives can safely be shared.

### AUD-005 — Current CI suites are broad but do not establish live deployment acceptance

**Severity:** P1 / validation gap  
**Evidence:** `tests/ci-fast.sh`, `tests/ci-integration.sh`, `docs/05_quality/TEST_CATALOG.md`.

The CI suites include many mocked/fixture/PTY checks. The test catalog itself lists missing disposable-VM, real MTProxyL/HAProxy, ACME, two-node cascade and live WARP acceptance scenarios. Therefore, CI success must not be presented as proof of production readiness.

### AUD-006 — The repository has an existing defect backlog with fixes that are not necessarily closed

**Severity:** P2 / process and traceability  
**Evidence:** `docs/05_quality/DEFECT_BACKLOG.md`.

The backlog contains items marked `FIX IMPLEMENTED — REGRESSION PENDING`. Such entries are not closed defects. Audit must reconcile their current status against current HEAD and test evidence, rather than assuming old status labels remain valid.

**Reconciliation at source-review baseline `da1d01b25ab4436426a207c76f63b2efe4dba089`:**

| Backlog item | Current test evidence | Assessment |
|---|---|---|
| UI-003 — eGamesAPI language/domain prefill | `tests/egamesapi-prefill.py` exercises the narrow patch against synthetic upstream fixtures and both Caddy/Nginx module variants; it also checks changed anchors fail closed. | The regression test exists, but it does not run the pinned upstream installer end-to-end or prove the interactive flow on a disposable VPS. Keep `FIX IMPLEMENTED — REGRESSION PENDING`. |
| UI-001 — server-status menu alignment | No dedicated alignment/snapshot/PTY regression was found in the current test tree. | The implementation note exists, but the stated automated regression criterion is not met. Keep pending; add a test that measures the value-column positions across labels and long values. |
| UI-002 — confirmation input editing | `tests/installer-confirmation-ux.py` covers a typed character followed by Backspace and a positive response. It does not reproduce the reported keyboard-layout switch between deletion and re-entry, nor the documented Ctrl+U sequence. | Partial regression only. The original issue was not fully reproduced; do not close it or claim the exact sequence is covered. |

The three backlog entries therefore remain open/pending; none should be silently promoted to closed. The UI-003 test is meaningful local fixture evidence, not live upstream acceptance.

**Backup/restore regression coverage rechecked at the same source baseline:** `tests/backup-archive-validation.py` covers traversal/absolute paths, hardlinks, duplicate/empty archives, archive symlinks, special permission bits, writes through archive-created symlink parents, and existing destination file/parent symlinks. It does not cover a symlink member whose target traverses an already-existing in-root symlink to an outside path (AUD-011), nor a destination symlink race between validation and extraction (AUD-009). `tests/backup-restore-safety.sh` verifies normal create/list/restore, pre-restore backup creation, directory permissions and configured-path rejection; it does not inject a mid-extraction failure or prove rollback. These gaps are consistent with AUD-007, AUD-009 and AUD-011 and should remain open.


## 5. High-risk areas requiring full source review

1. Bootstrap and branch refresh: `install.sh`.
2. Profile orchestration and failure propagation: `installer/main.sh`, `profiles/*`.
3. Configuration parsing and precedence: `lib/config.sh`, `config/*.env*`.
4. Backup archive create/list/restore and path safety: `lib/backup_archive.py`, `modules/07-backup.sh`.
5. Remnawave API credentials, token creation, state storage and API side effects: `lib/remnawave_api.py`, `modules/11-remnawave-api.sh`.
6. Remnawave/eGamesAPI install and patching: `modules/02-remnawave.sh`, checks and pinned upstream contract.
7. MTProxyL external hand-off and release compatibility: `modules/04-mtproxyl.sh`, `scripts/*mtproxyl*`, `config/mtproxyl-compatibility.json`.
8. HAProxy active config transaction, reload and rollback: `modules/05-haproxy.sh`, `lib/haproxy_config.py`, bootstrap manager.
9. Routing policy, generation source and firewall changes: `lib/routing/*`, `modules/12-routing-protection.sh`.
10. User migration, WARP/MASQUE, cascade bridge and uninstall.
11. All menu paths and RU/EN parity.
12. All test fixtures versus actual production contracts.

## 6. Audit checklist

For every executable file/function inspect:
- inputs, validation, defaults and precedence;
- root privilege assumptions;
- filesystem ownership, symlink and path traversal behavior;
- command construction and quoting;
- exit status and exception propagation;
- retries, timeouts and idempotency;
- temporary files, traps and cleanup;
- backup/rollback behavior;
- concurrency/locking;
- secret redaction and logging;
- external version/API assumptions;
- unit/integration/acceptance evidence.

## 7. Current conclusion

The repository has a substantial modular structure and an established regression suite, but it has accumulated lifecycle logic across Bash, Python, environment files, service managers, Docker Compose and active configuration files. The immediate priority is not cosmetic cleanup: it is destructive-operation safety, state/evidence consistency, backup/restore guarantees, and complete runtime acceptance.

This is an initial audit snapshot, not a declaration that all 262 tracked paths have been reviewed. The next audit pass should inspect each high-risk area and update this document with exact findings and line ranges.


### AUD-007 — File restore is validated but not transactional

**Severity:** P1 / recovery reliability gap  
**Files:** `modules/07-backup.sh`, `lib/backup_archive.py`

The restore workflow validates archive structure and destination paths, creates a pre-restore file backup, then extracts directly into `/`. If extraction fails, the script explicitly reports that the live filesystem may be partially restored and requires manual recovery. The current backup is file-only and does not restore PostgreSQL/Docker volumes or restart/health-check services.

This is a documented limitation rather than an undisclosed behavior, but it means restore is not an atomic recovery transaction.

**Required behavior:** stage files in a controlled temporary root, build a per-file apply plan, verify the pre-restore backup, and use atomic replacement where possible. For multi-file restore, journal applied entries and provide deterministic recovery/rollback. If full transactional semantics cannot be guaranteed for a path class, label the operation accordingly and require a stronger confirmation. Keep DB/volume restore as a separate, explicitly supported workflow.

**Additional audit item:** inspect archive/destination race windows between validation and privileged extraction; ensure the implementation cannot follow a symlink introduced or changed after validation.



### AUD-008 — Shell and Python readers do not share one configuration grammar

**Severity:** P1 / configuration correctness and security boundary  
**Evidence:** `lib/config.sh::load_config`, `lib/haproxy_bootstrap_manager.py::parse_env`, `scripts/mtproxyl-bootstrap-wrapper.sh`, `config/services.env`.

The primary shell loader sources `ports.env`, `services.env`, and `domains.env` as Bash programs. The MTProxyL bootstrap wrapper independently sources the same files. In contrast, the Python bootstrap manager parses `services.env` with a restricted KEY=value regular expression, rejects duplicate keys, and silently skips lines that do not match its grammar.

These are materially different contracts: shell sourcing supports shell expansions/commands and later assignments override earlier ones; the Python parser supports only a subset and treats duplicates as errors. A file can therefore be accepted with one meaning by Bash and another meaning (or be partially ignored) by Python. The current config is trusted operator input, so this is not by itself proof of an exploitable remote-input vulnerability; it is a real source-of-truth and correctness risk.

**Required behavior:** define one documented env grammar and precedence contract. Either constrain config files to a strict data-only format and parse them consistently, or explicitly separate trusted shell config from machine-readable state/config. Reject malformed and duplicate keys consistently; do not silently skip malformed non-comment lines. Add cross-parser contract tests for quoting, whitespace, comments, duplicate keys, empty values, variable expansion, malformed lines and precedence. Do not remove shell sourcing until migration compatibility is tested.

### AUD-009 — Archive destination validation has a time-of-check/time-of-use window

**Severity:** P1 / privileged restore path safety  
**Files:** `lib/backup_archive.py::validate_archive`, `modules/07-backup.sh::restore_backup`.

The validator checks destination parent components and existing destination symlinks before extraction. Restore then invokes a separate privileged `tar -xzf ... -C /` process. The validation and extraction do not hold directory file descriptors or otherwise pin the checked path components, so a privileged/local actor able to replace a destination directory with a symlink between the check and extraction may change where extraction writes. The archive is copied to a root-owned temporary file before validation, which reduces archive-substitution risk, but it does not close the destination-path race.

This is a TOCTOU hardening gap, not evidence that an unprivileged remote attacker can currently trigger it under the expected single-operator model.

**Required behavior:** extract into a private staging root; validate the staged tree; apply through a path-safe helper that pins directory descriptors and refuses symlink traversal (or use an equivalent carefully reviewed mechanism). Add a race-oriented test/harness where feasible. Keep direct extraction into `/` blocked until the hardened apply path is implemented.

### AUD-010 — HAProxy integration currently assumes MTProxyL owns the HAProxy instance

**Severity:** P1 / feature-scope and architecture constraint  
**Evidence:** `config/services.env`, `modules/05-haproxy.sh`, `modules/04-mtproxyl.sh`, `lib/haproxy_bootstrap_manager.py`, MTProxyL readiness/runtime inspectors.

The active configuration path, binary, service unit, settings checks and SNI lifecycle manager are all tied to the MTProxyL installation (`/opt/mtproxyl/haproxy-custom.cfg`, `/opt/mtproxyl-haproxy/sbin/haproxy`, `mtproxyl-haproxy.service`). The HAProxy stage requires MTProxyL's `FRONT_SERVER=haproxy` and custom-config mode. This is a valid current topology, but there is no provider abstraction or evidence that a standalone HAProxy can operate with MTProxyL/Telemt as an independent backend.

**Required behavior:** keep the existing MTProxyL-managed mode as the only supported mode until a disposable-VM study proves Telemt can run without the bundled HAProxy and defines WEB/Selfmask/ACME ownership. Design explicit provider ownership and a staged migration contract before exposing an external-HAProxy option. See `INGRESS_TOPOLOGY_OPTIONS.md`.


### AUD-011 — Restored symlink targets can resolve through an existing symlink outside allowed roots

**Severity:** P1 / restore integrity and filesystem boundary  
**File:** `lib/backup_archive.py::validate_archive`  
**Evidence:** symlink validation normalizes `dirname(member.name) + member.linkname` lexically and checks that normalized string is inside an allowed root. It rejects absolute targets, traversal outside roots, archive writes through archive-created symlink parents, and existing symlinks in destination parent components. However, it does not resolve/check the target against the existing filesystem's symlink chain.

Example: if `/opt/remnawave/safe` already points to `/etc`, an archive symlink `opt/remnawave/link -> safe` passes the lexical allowed-root test, but the restored link resolves outside the configured backup root. This is a restored-link boundary escape; it is distinct from the extraction TOCTOU finding in AUD-009.

**Required behavior:** resolve the prospective symlink target using a path-safe, no-follow walk against the destination filesystem, and reject any target whose resolution traverses an existing symlink or escapes the allowed root. If preserving symlinks is not essential, the safest initial policy is to reject symlink archive members entirely. Add a regression fixture with an existing in-root symlink that points outside and an archive link that targets it. Test dangling links and nested symlink chains explicitly.


### AUD-012 — MTProxyL release certification is also used as an admission allowlist

**Severity:** P1 / extensibility and adoption workflow  
**Files:** `scripts/mtproxyl_compatibility.py`, `scripts/mtproxyl_release_discovery.py`, `scripts/mtproxyl-bootstrap-wrapper.sh`, `modules/04-mtproxyl.sh`.

The interactive selector is populated by `_reviewed_releases()`, which returns only entries marked `verified` in `config/mtproxyl-compatibility.json`. Manual version entry is also resolved through the same verified-only list. `--resolve-version` uses `verified_version()` and therefore rejects versions absent from the registry. Separately, the bootstrap wrapper refuses to run when it detects an existing MTProxyL installation and is designed only for a clean first install. The module also accepts only the repository wrapper, not arbitrary local installers.

This conflates artifact integrity, source review, topology compatibility, installation provenance and runtime health. It prevents read-only adoption/inspection of existing installations that are not in the registry, even when their actual capabilities could be inspected independently. At the same time, a registry entry marked verified does not by itself prove that the installed runtime is healthy or that its live topology matches the expected one.

**Required behavior:** make the compatibility registry a certification signal, not the admission gate for discovery and read-only adoption. Introduce installation provenance (`MANAGED_PINNED`, `EXTERNAL_DETECTED`, `CUSTOM_OR_FORK`, `UNKNOWN`) separately from capability confidence (`CERTIFIED`, `OBSERVED_COMPATIBLE`, `PARTIAL`, `UNVERIFIED`, `INCOMPATIBLE`, `CONFLICT`). Allow unknown/custom/existing installations into read-only inventory and backup/report workflows. Keep privileged execution integrity checks mandatory: no installer execution without a trusted expected digest, no public listener cutover without capability acceptance, and no update/uninstall without verified ownership. See `MTPROXYL_INSTALLATION_ADMISSION.md`.



### AUD-013 — MTProxyL release status names overstate what each verification stage proves

**Severity:** P1 / release admission semantics and operator trust  
**Reviewed HEAD:** `da1d01b25ab4436426a207c76f63b2efe4dba089`  
**Evidence:** `scripts/mtproxyl_release_discovery.py::discover`, `_reviewed_releases`, `_resolve_reviewed_version`; `scripts/mtproxyl_compatibility.py::load_registry`, `verified_version`; `config/mtproxyl-compatibility.json`; `tests/test_mtproxyl_release_discovery.py`.

There are three distinct levels of evidence, but the code currently uses the same `verified` label for more than one:

1. Live release discovery marks a release `verified` when the stable tag resolves to a commit, the exact asset metadata and SHA-256 digest metadata are present, and the root `install.sh` blob matches the pinned bootstrap installer. This does **not** inspect or pin every runtime module, prove the running installation's health, or establish topology compatibility.
2. The local compatibility registry's `verified` entries additionally require a pinned commit, installer blob, archive digest, a fixed set of WEB-related source blob hashes, and a non-empty topology description. The registry loader validates the shape and hashes, but does not itself prove that the declared topology has passed disposable-VM/runtime acceptance.
3. The actual selector does not consume live discovery results: `--choose` calls `_reviewed_releases()`, which reads only registry entries marked `verified`. The test proving a new release can be discovered without a registry entry tests `discover()` only; it does not prove that the release is selectable or installable. `--resolve-version` also resolves only from the registry.

The operator-facing word `VERIFIED` therefore hides whether the evidence is release-metadata integrity, source review, or runtime acceptance. It also makes the current admission gate harder to remove safely because the UI has no distinct state for discovered-but-uncertified releases.

**Required behavior:** use explicit evidence labels, for example `METADATA_VALID`, `SOURCE_REVIEWED`, `RUNTIME_ACCEPTED`, and `BLOCKED`. Keep provenance and compatibility confidence as separate dimensions (AUD-012). Make the selector show certified/source-reviewed and discovered-but-uncertified releases as separate groups; discovery alone must never grant production install/cutover permission. Bind any install execution to an immutable commit and a trusted expected archive digest. If runtime acceptance has not been recorded for the exact release/topology/OS matrix, label it accordingly.

**Required regression tests:**
- A stable release absent from the registry appears in the discovered-but-uncertified group, not the certified group.
- The same release cannot pass production install/cutover gates without required source and runtime evidence.
- Registry source pins do not implicitly set runtime acceptance to PASS.
- `--resolve-version` behavior is explicitly tested for metadata-valid-but-uncertified versions and cannot silently fall back to a floating tag.
- UI labels accurately distinguish metadata integrity, source review and runtime acceptance.


### AUD-014 — Python services.env parser silently ignores lines that Bash source may execute

**Severity:** P1 / configuration correctness and fail-closed behavior  
**Reviewed source HEAD:** `33bcaa4f36c6b296b17486e9335e7179052088ac`  
**Files:** `lib/config.sh::load_config`, `lib/haproxy_bootstrap_manager.py::parse_env`, `tests/haproxy-bootstrap-sni.py`, `tests/cascade-config.sh`.

The main installer loads `ports.env`, `services.env` and `domains.env` with Bash `source` (in that order, with later assignments taking precedence). The Python SNI lifecycle manager separately reads `services.env` using a regex intended to accept simple assignments. This is a deliberately narrower and safer parser than executing shell, but its current error handling is unsafe for configuration diagnosis: every non-matching line is silently skipped.

Consequences include:
- A malformed or unsupported assignment for `HAPROXY_SNI_BOOTSTRAP_PORT` can be ignored and silently replaced by the manager's default `24444`, even though Bash may fail on the same line or evaluate it differently.
- Shell-valid forms such as `export KEY=value`, variable expansion, escaped quotes, or command substitution are not represented by the Python parser. The parser does not execute them, but it currently gives no indication that it ignored them.
- Duplicate detection only applies to lines that matched the regex; a malformed duplicate can be skipped while an earlier valid value is retained.
- Existing tests cover duplicate domain values in the HAProxy config builder and exercise ordinary quoted `services.env` assignments, but no direct unit contract tests for `parse_env` malformed-line behavior, supported grammar, comments, empty values, or parity with the shell loader were found.

This finding does **not** recommend making Python execute `services.env`. Shell `source` is a trusted-code boundary and must remain distinct from a data parser unless the configuration format is migrated deliberately.

**Required behavior:** choose and document one supported grammar for files consumed as data. For the Python manager, reject any non-empty/non-comment line that is not a supported assignment rather than silently skipping it; reject shell operators, expansions and `export` explicitly with a line-numbered diagnostic. Alternatively migrate the relevant file to a strictly data-only format and update all consumers together. Do not silently fall back to default ports after malformed input.

**Required tests:** valid quoted/unquoted values; empty quoted values; comments and whitespace; duplicate keys; malformed assignments; unsupported `export`/expansion/command-substitution syntax; invalid bootstrap port; and a cross-consumer fixture proving the documented grammar has identical intended meaning. Add a test that malformed `HAPROXY_SNI_BOOTSTRAP_PORT` yields `UNKNOWN`/error rather than `24444`/OFF.


### AUD-015 — Python configuration readers silently discard malformed lines and disagree on duplicate handling

**Severity:** P1 / configuration correctness and preflight reliability  
**Reviewed HEAD:** `0ef7e95a8755c6fc1f4bb626f96685a3353f2861`  
**Evidence:** `checks/mtproxyl-offline-render.py::read_values`, `checks/mtproxyl-web-preflight.py::read_assignments`, `checks/mtproxyl-readiness.py::read_settings`, `lib/haproxy_bootstrap_config.py::read_settings`, and `lib/haproxy_bootstrap_manager.py::parse_env`.

The parser divergence is not limited to Bash versus the SNI manager. Several independent Python readers consume the same `domains.env`, `ports.env`, and `services.env` inputs:

| Reader | Unsupported/malformed non-comment line | Duplicate key |
|---|---|---|
| `checks/mtproxyl-offline-render.py::read_values` | silently skipped | rejected |
| `checks/mtproxyl-web-preflight.py::read_assignments` | silently skipped | last matching assignment wins |
| `checks/mtproxyl-readiness.py::read_settings` | silently skipped | last matching assignment wins |
| `lib/haproxy_bootstrap_config.py::read_settings` | silently skipped | last matching assignment wins |
| `lib/haproxy_bootstrap_manager.py::parse_env` | silently skipped | rejected |

The readers also differ in accepted syntax. For example, the offline renderer and bootstrap manager accept unquoted simple values and inline comments, while the WEB preflight/readiness/bootstrap-config readers require quoted values and do not implement the same comment/whitespace grammar. All of these functions are used by executable preflight or lifecycle paths, not merely by unused helpers.

This means the same saved configuration can produce different effective dictionaries depending on which preflight or manager reads it. A malformed override can be ignored while an earlier value or a default is used; duplicate values can either fail or silently resolve to the last assignment. A successful preflight from one reader therefore does not guarantee that another stage will interpret the files identically.

This finding is related to AUD-008 and AUD-014 but is distinct: AUD-008 records the shell/Python grammar split, AUD-014 records the SNI manager's silent-skip/default-port failure mode, while AUD-015 records the additional disagreement among multiple Python consumers of the shared configuration files.

**Required behavior:** introduce one shared, tested parser for data-only configuration files and make all Python consumers use it. Define comments, blank lines, whitespace, quoting, empty values, duplicate-key policy, and malformed-line behavior explicitly. Reject unsupported non-empty lines with file and line number; never silently skip them. Add parity tests that feed identical fixtures to every consumer and assert identical parsed values or identical rejection. Keep trusted shell sourcing isolated until a compatibility-safe migration to the shared data format is complete.

### AUD-016 — Domain wizard reads the first assignment while runtime configuration uses the last assignment

**Severity:** P2 / configuration editing correctness  
**Reviewed HEAD:** `d480c80ad88b0414a2dfba1109ba53f70a651acf`  
**Evidence:** `installer/domain-wizard.sh::_domain_wizard_read_value`, `lib/config.sh::load_config`, `scripts/mtproxyl-bootstrap-wrapper.sh`.

The domain wizard reads an existing value with:

```bash
grep -m1 "^$key=" "$file"
```

It therefore takes the **first** matching assignment. The main loader and MTProxyL bootstrap wrapper source the file as Bash, where a later assignment to the same variable takes effect. No duplicate-key validation is performed by the shell loader before sourcing.

If a manually edited or migrated `domains.env` contains duplicate keys, the value shown as the wizard's current/default value can differ from the effective runtime value. Saving the wizard can then rewrite the file based on the first value, changing the effective configuration even if the operator intended to retain the active value. This is separate from the Python duplicate-policy disagreement in AUD-015: it is a writer/editor versus runtime-reader mismatch.

The normal wizard-generated file writes one assignment per managed key, so this finding concerns pre-existing, manually edited, or legacy configuration files rather than the standard clean output.

**Required behavior:** validate the existing file before presenting defaults; reject duplicate managed keys with filename and line numbers, or use one shared parser with an explicit duplicate policy. The wizard must never silently choose a different assignment than the runtime loader. Add a regression fixture with duplicate `PANEL_DOMAIN` and `REMNAWAVE_SNI_DOMAINS` assignments and assert that the wizard blocks without rewriting the file.



### AUD-017 — WARP/MASQUE settings use a separate permissive parser

**Severity:** P2 / configuration correctness and file-boundary consistency  
**File:** `lib/warp_masque.py::load_settings`  
**Evidence:** the loader reads `config/warp-masque.env` line by line, skips blank/comment lines and lines without `=`, splits on the first equals sign, accepts only keys already present in `DEFAULTS`, and strips quote characters from both ends of the value.

This is a sixth independent Python-style configuration reader in addition to the five readers listed in AUD-015, although it consumes the separate optional `warp-masque.env` file rather than the shared `ports.env`, `services.env`, and `domains.env` files.

The current behavior has several consequences:
- malformed non-comment lines are silently ignored;
- duplicate keys are resolved by last assignment wins without a diagnostic;
- unknown keys are silently ignored;
- quote stripping is not a real quoted-string parser and can alter values containing quote characters at their boundaries;
- the loader follows a symlink if `config/warp-masque.env` is a symlink, unlike the regular-file checks used by some other configuration consumers.

This is not evidence of remote exploitability; it is a separate consistency and operator-diagnostics gap. The WARP/MASQUE configuration should be brought under the same strict settings contract as the rest of the installer, or deliberately documented as a separate format with equivalent validation guarantees.

**Required behavior:** use the shared configuration loader and schema for WARP/MASQUE settings; reject malformed lines, duplicate keys and unknown keys with file/line diagnostics; reject symlinked configuration files; validate all values before any state or API operation. Add tests for malformed lines, duplicate/unknown keys, quoted values containing quote characters, symlink rejection and invalid transport/tag values.

### AUD-018 — Project settings have additional direct-source and feature-specific parser/writer paths

**Severity:** P1 / configuration consistency and cutover completeness  
**Reviewed HEAD:** `d748221193ad55c40faf9d33edab370e89dc33ac`  
**Evidence:** `modules/09-remnawave-user-migration.sh`, `modules/10-uninstall-self.sh`, `checks/egamesapi-bridge-integration.py`, `install.sh::persist_bridge_settings`, `lib/haproxy_bootstrap_manager.py`, `installer/domain-wizard.sh`, and the repository-wide Bash/Python source scan.

The initial configuration consumer list was not exhaustive. Two modules directly source `services.env` rather than using the common `load_config` path. The eGamesAPI bridge integration has a dedicated parser for `SS_BRIDGE_ENABLED` and `SS_BRIDGE_PORT`, plus a generated shell adapter. Configuration writes are also distributed: the bridge wizard rewrites `ports.env`, the domain wizard replaces `domains.env`, and the HAProxy lifecycle manager updates the two Xray PROXY flags in `services.env`.

The MTProxyL bootstrap wrapper additionally supports `SD_DOMAINS_FILE` as a path override. WARP/MASQUE uses its own optional file and has a separate `SD_REMNAWAVE_API_STATE_FILE` process-environment override. These are distinct from the main persisted settings keys and must be explicitly retained or removed in the clean-install contract.

Consequences:
- Replacing only `lib/config.sh` would leave direct-source modules executing legacy config and bypassing validation.
- Converting the common reader without converting all three writers would create competing configuration authorities.
- Converting the bridge parser but not its generated shell adapter would leave a second parser at runtime.
- An undocumented path override could make one subsystem read a different document from the canonical settings file.

**Required behavior:** use the detailed [configuration source inventory](CONFIGURATION_INVENTORY.md) as the migration checklist. Every project-settings reader and writer must move to the shared validated loader/writer in the same cutover. Keep MTProxyL `settings.conf`, HAProxy config, routing YAML and the compatibility registry as separate domain-specific formats. Resolve the two path overrides explicitly; do not allow them to silently redirect the canonical configuration source.

**Required tests:** static checks must fail if any production module sources project settings or reintroduces an independent project-settings parser. Exercise all writers through the shared atomic writer, verify clean-install creation and management reads, and prove that every subsystem sees the same canonical settings document.

### AUD-019 — Three Shadowsocks bridge settings are dead configuration

**Severity:** P2 / configuration surface and operator clarity  
**Reviewed HEAD:** `6eae405b9748bd207943bf53ab74bff68f28b136`  
**Evidence:** `config/ports.env`, `lib/config.sh::load_config`, `checks/egamesapi-bridge-integration.py`; exact-key scan of tracked production Bash/Python files under `modules/`, `installer/`, `scripts/`, `checks/` and `lib/`.

`SS_BRIDGE_BIND`, `SS_BRIDGE_NETWORK` and `SS_BRIDGE_METHOD` are present in `config/ports.env` and receive fallback values in `lib/config.sh`, but no production consumer of these three keys was found. The active bridge adapter reads only `SS_BRIDGE_ENABLED` and `SS_BRIDGE_PORT`; those are also the only bridge settings updated by the installer wizard.

These values currently imply that bind address, transport selection and cipher are configurable even though the project does not use them to configure or validate the bridge. This is misleading configuration surface and makes the schema look more complete than the implementation.

**Required behavior:** do not carry the three unused keys into JSON schema v1 unless a concrete feature consumes them end-to-end. If bridge ownership is expanded later, add typed fields and validators together with the actual configuration writer, runtime consumer and tests. Retain only the currently active bridge settings in the initial schema.

**Required tests:** assert the canonical schema contains no orphaned bridge fields and that bridge enable/port updates are reflected by every supported bridge consumer.

### AUD-020 — SELFSTEAL_HOST is an unused configuration key

**Severity:** P2 / configuration surface and operator clarity  
**Reviewed HEAD:** `034cec8e639f576bc4ccf5da2cdaec9c2f920f83`  
**Evidence:** `config/ports.env` and exact-key scan of tracked production Bash/Python sources under `modules/`, `installer/`, `scripts/`, `checks/` and `lib/`.

`SELFSTEAL_HOST` is present in `config/ports.env` with the value `127.0.0.1`, but no production reader references it. The corresponding `SELFSTEAL_PORT` is used by port discovery/readiness paths, while the host value is not passed into those consumers. This creates a false impression that the Selfsteal bind address is configurable.

**Required behavior:** omit `SELFSTEAL_HOST` from JSON schema v1 unless a real consumer is added. If the host is intentionally fixed to loopback, encode that invariant in the relevant component validation rather than exposing a dead setting.

**Required tests:** schema inventory must contain no unconsumed Selfsteal host field; tests must assert the actual Selfsteal bind target is loopback where required.

### AUD-021 — Upstream WEB HAProxy fragments are not a managed external ingress provider

**Severity:** P1 / topology capability and lifecycle ownership  
**Evidence:** pinned MTProxyL 1.8.24 upstream commit `0a236e5ad68688972b5c752cd8ba736ffd065dfd`, files `lib/front.sh`, `lib/web.sh`, `lib/settings.sh`, and the branch's `INGRESS_TOPOLOGY_OPTIONS.md`.

The pinned upstream source exposes three concepts that must not be conflated:

1. `FRONT_SERVER=haproxy` is MTProxyL-managed HAProxy. Upstream writes its own `mtproxyl-haproxy.service`, manages the binary/config under MTProxyL paths, and controls that service even when it happens to reuse a system HAProxy binary.
2. `WEB_FRONTEND=haproxy` and `WEB_FRONTEND=haproxy-nginx` generate partial WEB/MTProto HAProxy configuration. The generated output asks the operator to merge ACL/backend sections into an existing public frontend. It does not own or transact the external HAProxy service/config.
3. The `haproxy-nginx` mode forwards to MTProxyL's private nginx TLS listener with PROXY protocol. It does not implement a unified Xray VLESS/REALITY/XHTTP + WEB/Selfmask + ACME + Telemt ingress provider.

The external WEB path also leaves its HAProxy route in place when WEB is disabled and tells the operator to remove it manually. Therefore upstream support for these fragments is not equivalent to the requested external provider with inspect/render/validate/apply/rollback/uninstall ownership.

**Required behavior:** keep `EXTERNAL_HAPROXY` unavailable until Server Deployment implements its own provider boundary and the complete route matrix is accepted. Reuse upstream fragments only as inputs to a normalized full config plan; never treat a generated fragment or the use of a system HAProxy binary as proof of provider ownership.

**Required tests:** prove that provider inspection identifies the exact systemd unit/config/binary; ensure disable/uninstall removes only project-owned routes; test Xray, WEB, Selfmask, ACME and Telemt together; verify PROXY protocol and source-IP behavior; and verify rollback after validation/reload/health failures.


## Repeat audit — exact remote branch HEAD `56688df78ac17b814e9a9fca946c73e5e56bb4f5` (2026-12-16)

This refresh rechecks current source rather than treating earlier checkpoints as implementation evidence. The working branch is `feature/mtproxyl-haproxy-nginx-inspector`; PR #18 remains open, Draft and mergeable. On the audit baseline, Push shell checks, PR Fast/static, PR Integration/filesystem and Migration/API fixtures all completed successfully (workflow runs [49687302908](https://github.com/brusvv/server-deployment/actions/runs/49687302908), [49687312870](https://github.com/brusvv/server-deployment/actions/runs/49687312870), [49687313059](https://github.com/brusvv/server-deployment/actions/runs/49687313059)). These are source/fixture CI results, not live VPS acceptance. GitHub API cannot establish whether a separate local checkout contains uncommitted changes.

### Current architecture and execution boundaries

- `install.sh` remains the bootstrap/check entry point. Bash still owns host-facing orchestration, TUI navigation, service/process integration and shell-stage execution. Python holds substantial domain logic for routing, Remnawave, archive validation, provider discovery, compatibility and filesystem transactions. This division is directionally appropriate, but the boundary is not consistently enforced because screen files still call Python managers and legacy shell scripts directly.
- `installer/manage.sh` contains the TUI entry point and home menu; `installer/management-cli.sh` is a separate handwritten CLI argument router; `installer/management-actions.sh` is a handwritten Bash `case` dispatcher. The JSON registry and menu catalog are validation/documentation metadata, not an executable runtime registry. Dispatcher cases, CLI parsing and registry definitions can still drift.
- The implemented top-level TUI is still the older nine-choice arrangement: backups, diagnostics, routing, network services, data transfer/migration, API configuration, external panels, uninstall and overview. The target task-oriented hierarchy (Overview, Remnawave, Ingress, Routing/Protection, Tunnels, Backups, System/Maintenance) is not implemented. User migration remains under Data Transfer rather than Remnawave → Users. This is a confirmed architecture/UX gap, not a claim that the current menu is nonfunctional.
- The 60-row menu catalog is a callsite inventory, not a complete navigation graph. It does not enumerate every status probe, every spawned helper, external-tool handoff or all branches/visibility rules. Screen code still computes state locally; for example, `manage_xray_server_guard_state()`, `manage_nftables_guard_menu()` and `manage_source_updates_menu()` derive UI states from multiple backend calls.
- `ActionPlan`, `ActionPlanV2/V3` and `ActionResult` are typed data contracts. Their module explicitly does not execute operations, persist state, prompt operators or authorize changes. They are used by selected source-selection/provider/DLC/backup workflows, but they do not form a general execution engine for every mutating action.

### Recounted UI and action metadata

| Metric | Current on audit baseline |
|---|---:|
| Registered actions | 30 |
| Registered read-only actions | 25 |
| Registered mutating actions | 5 |
| Menu catalog rows | 60 |
| Distinct menu action IDs | 56 |
| Shared-dispatcher rows | 32 |
| Legacy-direct rows | 28 |
| Read-only menu rows | 24 |
| Mutating menu rows | 35 |
| Destructive menu rows | 1 |

All 24 catalogued read-only rows use the shared dispatcher. Eight mutating callsites are migrated (backup creation, four generation-source selector callsites, source-override editing, DLC preparation and provider selection). The remaining 27 mutating and one destructive callsites remain legacy-direct. All five registered mutating actions are TUI-only; no mutating CLI route is exposed. These counts are menu rows/callsites, not 60 unique backend workflows.

### Lifecycle and safety checks

**Mutations.** The five registered mutating actions have plan/confirmation and operation-specific revalidation. The provider selection workflow has a durable two-file journal and recovery path; DLC preparation has per-resource locks and typed per-resource outcomes but no durable journal; generation-source and source-override changes have lock/CAS and read-back checks, with manual recovery when post-publication verification is uncertain. These are individual workflows, not a shared transaction engine. Twenty-seven mutating menu callsites and one destructive callsite still bypass the shared action boundary; see [Mutating Action Inventory](MUTATING_ACTION_INVENTORY.md).

**Backup.** Creation now has an exclusive lock, operation journal, staged archive validation, no-overwrite publication, final-path SHA-256 verification and final-path archive validation. The configured archive is explicitly not a full VPS backup: it excludes Docker volumes, database data, `/etc/letsencrypt`, firewall state and the full disk. Restore validates the archive and then deliberately exits before extraction because staged no-follow apply, durable restore journaling, rollback and recovery are not implemented. Restore must remain unavailable in the user workflow.

**Uninstall.** Component removal currently discovers candidate services/paths and then fails closed before confirmation or side effects because discovery is not ownership proof; the ownership ledger/adoption mechanism is still missing. This mitigates the historical dangerous removal path but does not implement component uninstall. Self-uninstall is different and remains available: it requires the exact word `DELETE`, refuses automatic removal outside `/opt/server-deployment`, removes the project directory plus its configured state and log directory, and preserves `/var/backups/server-deployment`; its UI warns that installed services and Docker data are not touched. It is still a destructive operation because project state, including WARP/shared API-token state, is removed.

**Ingress.** Provider discovery is read-only. It distinguishes candidate presence, selected provider, unit/process/listener evidence and ownership uncertainty; it does not adopt a provider or change a service. The provider contract explicitly leaves adoption unperformed. MTProxyL runtime evidence is applicable only when the report is structurally valid, fresh (15 minutes maximum) and bound to the current HAProxy configuration fingerprint. Even then, PROXY Protocol negotiation and client traffic acceptance remain UNKNOWN. Candidate discovery is not proof of installed ownership, backend readiness or live traffic.

**GeoIP.** The latest descriptor-relative GeoIP filesystem work is preparatory infrastructure. The transaction context and bounded file I/O helpers are not yet integrated throughout `geoip_cache.py` apply/recovery/publication; pathname-based transaction operations remain. Do not claim transaction-wide TOCTOU closure or runtime activation.

### AUD-022 — TUI hides recovery-required status for two registered mutating actions

**Severity:** P2 / operation reporting and safe retry guidance  
**Audit baseline:** `56688df78ac17b814e9a9fca946c73e5e56bb4f5`  
**Files/functions:** `installer/manage.sh::manage_run()`; `lib/routing/generation_source.py::apply_source_selection()`; `lib/routing/protection_manager.py::main()` and `edit_domain_source_overrides()`; `lib/management/action_contracts.py::ActionResult`.

**Observed behavior.** `ActionStatus.RECOVERY_REQUIRED` is contractually exit code 2. Generation-source selection returns this result if a replacement may already have occurred but read-back/permission/directory-sync verification fails. Source override editing returns it when the override may have been replaced but final verification fails. On the audit baseline, `manage_run()` classified exit 2 as recovery-required only for `routing.dlc.prepare`, `routing.sources.provider.select` and the legacy `client-update` path. The two other registered actions fell through to the generic failed banner. The source registry also incorrectly listed only `[1]` as failure codes for generation-source selection, despite its recovery-required result using 2.

**Why it matters.** The backend's structured JSON still contains recovery details, but the TUI's final human-facing status does not tell the operator that the file may already have changed and must be inspected before retry. This is a misleading result classification at a potentially post-publication failure boundary.

**Fix in this audit increment.** `manage_run()` now classifies exit 2 as recovery-required for `routing.generation.source.select` and `routing.sources.edit`. The registry metadata now includes exit 2 for generation-source recovery. `tests/management-actions-contract.py` checks the metadata and executes the actual extracted `manage_run()` function with a stub backend: all four plan-based recovery actions must show the recovery banner, while an unrelated read-only action returning 2 remains a generic failure. Exact source/test HEAD `8511c2ad966bd4523313a33074e53446bd9d3cee` passed Push Fast/static + Integration/filesystem (run [49689710866](https://github.com/brusvv/server-deployment/actions/runs/49689710866)), PR Fast/static + Integration/filesystem (run [49689722510](https://github.com/brusvv/server-deployment/actions/runs/49689722510)) and PR Migration/API fixtures (run [49689722616](https://github.com/brusvv/server-deployment/actions/runs/49689722616)). The final Fast/static log confirms the 30-action registry contract and 60-row/56-ID menu catalog checks. The intermediate runs on earlier test-only commits failed because duplicated source-level assertions still expected the old two-action recovery condition; both assertions and the behavioral harness were corrected before the accepted HEAD.

**Regression test:** `python3 tests/management-actions-contract.py` (also part of `tests/ci-fast.sh`).

### Remaining audit and implementation gates

This is a repeated source audit of the highest-risk management, routing, backup, uninstall and ingress paths; it is not a completed line-by-line audit of every tracked executable. Still required: full call/dependency maps for install/profile orchestration, all TUI branches and external handoffs; full mutating-operation inventory from every screen and module; backup restore design/VM acceptance; resource ownership/adoption; configuration parser consolidation; Remnawave/eGamesAPI live contract acceptance; HAProxy/Xray/MTProxyL lifecycle fault injection; two-node cascade and WARP/MASQUE traffic acceptance. No production service, VPS, firewall or Panel was changed during this audit.


### Metric delta against the earlier 27-action snapshot

The earlier checkpoint listed 27 actions (25 read-only, two mutating). The current registry has **30 actions (25 read-only, five mutating)**: read-only coverage is unchanged, and three mutating workflows were added to the registry during the intervening branch work — `routing.sources.edit` (the existing editor migrated to the shared contract), `routing.dlc.prepare` (TUI-only snapshot/DLC preparation), and `routing.sources.provider.select` (the journaled two-file provider transaction). This is registry growth, not three additional read-only commands.

The menu catalog remains **60 callsites / 56 unique IDs**. Its current implementation split is **32 shared-dispatcher / 28 legacy-direct**. The 28 direct rows comprise 27 mutating and one destructive row. Eight mutating callsites are migrated; all 24 read-only catalog rows use the dispatcher. These are callsite counts, not counts of unique backend operations.

### Final code/test acceptance and scope limits

The accepted source/test checkpoint is `8511c2ad966bd4523313a33074e53446bd9d3cee`. The GitHub CI workflows executed `bash tests/ci-fast.sh` and `bash tests/ci-integration.sh` on hosted runners, in both Push and PR contexts, plus the Remnawave Migration/API fixture workflow. All three groups passed on that SHA.

The requested local commands prefixed with `sudo` were not executed in a local checkout in this session. In particular, `sudo ./install.sh --check` was not run as a separate host check. GitHub API also cannot establish whether a separate local clone has uncommitted changes; this audit verifies the remote branch only. The documentation-only follow-up commit does not change any source or test files. No VPS, Panel, Docker host, systemd service, firewall or production configuration was accessed or changed.


## Current audit refresh — exact implementation HEAD `2ca41cc3addb35bbd9dc5502fbb79154839df163` (2026-12-16)

This section supersedes prior "current" snapshots in this document. The original 2026-12-13 findings remain historical evidence; current status must be read from this section and the [branch checkpoint](BRANCH_CHECKPOINT_2026-12-14.md).

### GitHub state and exact-HEAD CI

- Repository: `brusvv/server-deployment`.
- Branch: `feature/mtproxyl-haproxy-nginx-inspector`.
- Source/test HEAD: `2ca41cc3addb35bbd9dc5502fbb79154839df163`.
- PR [#18](https://github.com/brusvv/server-deployment/pull/18): open, Draft, mergeable; base branch `feature/sni-cutover-manager-design`.
- Push shell checks, including Fast/static and Integration/filesystem: **PASS**, [49711150721](https://github.com/brusvv/server-deployment/actions/runs/49711150721).
- PR shell checks, including Fast/static and Integration/filesystem: **PASS**, [49711155857](https://github.com/brusvv/server-deployment/actions/runs/49711155857).
- Remnawave user migration fixtures: **PASS**, [49711155881](https://github.com/brusvv/server-deployment/actions/runs/49711155881).

These exact-HEAD runs validate repository CI only. They are not live VPS, live Panel/API, disposable-VM, public ingress, firewall, restore or two-node cascade evidence.

### Current source findings

- Registry/dispatcher: 30 registered IDs (25 read-only, five mutating), and 30 unique allow-listed Bash dispatcher cases. The CLI exposes 25 unique read-only IDs and no mutating route.
- Menu catalog: 60 logical rows / 56 action IDs, 32 shared-dispatcher and 28 legacy-direct; 24 read-only, 35 mutating and one destructive. All 24 read-only rows use the dispatcher; eight mutating rows (five action IDs) are migrated; 27 mutating and one destructive row remain legacy-direct.
- Architecture: the JSON registry/catalog is not an executable source of truth. Bash dispatcher, CLI parser and screen handlers remain separately maintained. The legacy nine-choice home menu remains; the task-oriented navigation target is not implemented.
- Mutations: accepted workflow-specific pilots cover backup creation, Generation source selection, source override editing, pinned Generation/DLC preparation and GeoSite provider selection. They do not form a universal lifecycle engine. The Client Whitelist build/update remains legacy-direct because all inputs, lock lease and separate Panel sync result are not yet bound to one complete plan.
- GeoIP: typed Xray GeoIP provider and private cache transaction exist with journal, rollback/recovery and substantial fault tests. New `GeoIPTransactionFS` primitives and stage/journal writer helpers are tested, but active `apply_geoip_preview_plan()` / `recover_geoip_cache_transaction()` still use pathname operations. The parent-directory TOCTOU boundary is not closed; GeoIP remains isolated with `runtime_active: false`, no action/menu/CLI, no live Resource Directory update.
- Ingress: inspectors, provider contracts, WEB preflight/offline render and isolated real HAProxy/Xray PROXY wire tests exist. No live public :443 SNI/WEB/ACME lifecycle, production Nginx source-IP proof or end-to-end VLESS/REALITY user traffic is accepted.
- Ownership: ledger schema/store supports no-follow/identity checks, flock, CAS and atomic fsync publication; creation/adoption workflows do not yet provide a complete ownership trail. Component removal currently fails closed before confirmation or side effects.
- Backup: archive creation is journaled and validated, but its scope is configured files, not a whole-host backup. Restore explicitly stops before extraction and remains disabled.

### Test boundary

`tests/test-manifest.json` contains 80 entries (50 fast, 30 integration), and a path check confirms every listed test is referenced by `tests/ci-fast.sh` or `tests/ci-integration.sh`. Evidence ranges from unit/static and local config/filesystem/Git fixtures through PTY, mocked command/Docker and fault-injection tests. The integration runner also exercises isolated real HAProxy and Xray PROXY Protocol wire behavior. Manifest-listed disposable VM, live Panel/API, full restore, WARP egress, live firewall/routing, two-node cascade and real client traffic are not run by the current CI workflows.

The initial AUD-001/AUD-002 uninstall findings describe the historical implementation at the original 2026-12-13 baseline. They are not the current uninstall execution path: the present component-removal script only inventories resources and fails closed before confirmation or destructive side effects because ownership is not proven. Keep the historical findings for traceability; track completion as "safe fail-closed, not feature-complete", not as a completed uninstall implementation.

### Current readiness

The weighted repository refactor estimate is **51% (uncertainty 47–55%)**, approximately 49% remaining. The prior current estimate was about 50%; this checkpoint adds only a one-point increase for the TUI recovery-result correction and tested descriptor-relative GeoIP primitives. No broad runtime workflow was newly accepted. The full direction-by-direction scoring and prioritized dependencies are in [Refactoring Roadmap](REFACTORING_ROADMAP.md).

No production VPS, Remnawave Panel, node, service, firewall or runtime configuration was accessed or changed for this audit. PR #18 was not merged.


## Current audit refresh — exact implementation HEAD 762ad4eff77e848574586807f0e0071542355ddf (2026-12-17)

This refresh supersedes the prior current audit at 2ca41cc3addb35bbd9dc5502fbb79154839df163.

### GitHub and CI state

- Branch: feature/mtproxyl-haproxy-nginx-inspector.
- Exact HEAD: 762ad4eff77e848574586807f0e0071542355ddf.
- PR #18: open, Draft, mergeable; base feature/sni-cutover-manager-design.
- PR #30 GeoIP transaction lifecycle: closed/merged into the working branch on 2026-12-16.
- Push Fast/static + Integration/filesystem: PASS, run [49945099104](https://github.com/brusvv/server-deployment/actions/runs/49945099104).
- PR Fast/static + Integration/filesystem: PASS, run [49935150529](https://github.com/brusvv/server-deployment/actions/runs/49935150529).
- Migration/API fixtures: PASS, run [49935150484](https://github.com/brusvv/server-deployment/actions/runs/49935150484).

### Current action and menu counts

- 30 registered actions: 25 read-only and five mutating.
- 30 allow-listed Bash dispatcher cases.
- 60 menu rows / 56 distinct action IDs.
- 32 shared-dispatcher and 28 legacy-direct rows.
- 24 read-only rows, all dispatched; 35 mutating rows (eight dispatched, 27 direct); one destructive direct row.
- CLI: 25 unique read-only action IDs; zero mutating IDs.
- All five registered mutations remain TUI-only. GeoIP is not registered and does not change these counts.

### GeoIP finding — previous critical gap closed

At 2ca41cc, helper primitives existed but public apply/recovery remained pathname-based. That finding is superseded.

At current HEAD, apply_geoip_preview_plan() and recover_geoip_cache_transaction() use one pinned GeoIPTransactionFS context and descriptor-relative lock for the complete transaction. Active operations include plan-state reads, target validation, backup/stage, journal, publication, fsync, read-back, rollback/recovery and bounded orphan cleanup. Old pathname transaction helpers have been removed. Tests cover root/child directory substitution, FD closure, lock contention, bounded directory enumeration and crash/fault recovery across journal and target publication boundaries.

The current bound is explicit: this protects against pathname/parent-directory substitution after descriptor pinning, not a hostile same-effective-UID process. GeoIP remains a private cache transaction and reports runtime_active=false; no action/menu/CLI, Xray Resource Directory update, Config Profile mutation or service reload exists.

### Other architecture status

- Client Whitelist artifact + sidecar local transaction is present, but the complete all-input source plan and retained lock lease are not implemented; Panel template sync needs separate resource outcomes and PARTIAL/retry handling.
- 27 mutating menu rows and one destructive row remain legacy-direct.
- Registry/dispatcher/CLI convergence and the task-oriented navigation target are unfinished.
- Configuration source-of-truth migration and ownership registration/adoption remain incomplete.
- Backup restore and component uninstall remain fail-closed.
- Ingress runtime, external HAProxy lifecycle, WEB/ACME/public :443, WARP egress, live Panel and two-node/client traffic acceptance remain outstanding.

### Test boundary

tests/test-manifest.json contains 80 entries (50 fast, 30 integration). tests/geoip-provider.py is executed from the Fast/static runner and now covers the full local descriptor-relative transaction lifecycle and injected recovery failures. The manifest evidence label is updated in this refresh to reflect local filesystem/fault-injection evidence. CI still does not prove disposable VM, live Panel/API, active Xray resource delivery, restore on a real VM, production ingress or two-node cascade.

### Updated weighted readiness

Estimated repository refactor readiness: 52% (48–56% uncertainty range), around 48% remaining. The increase from 51% recognizes completion of the active GeoIP descriptor-relative apply/recovery lifecycle. It does not count GeoIP as a user-facing action or runtime-ready feature.

No production VPS, Panel, node, service, firewall, Xray/HAProxy runtime or production configuration was accessed or changed.
