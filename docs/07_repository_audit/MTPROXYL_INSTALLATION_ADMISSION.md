# MTProxyL installation admission and compatibility policy

**Status:** architecture proposal; not implemented.  
**Source review baseline:** `da1d01b25ab4436426a207c76f63b2efe4dba089` (implementation files; later commits in this pass update audit documentation only).

## 1. Operator request

The operator wants to remove the rule that only pre-verified MTProxyL installations/releases are admitted by Server Deployment. The desired outcome is to allow existing, manually installed, forked, newer, or otherwise unregistered MTProxyL instances to be inspected and, where safe, integrated.

This must not be interpreted as removing artifact-integrity checks or treating every detected installation as compatible.

## 2. Current restrictions confirmed in source

1. `scripts/mtproxyl_compatibility.py::verified_version()` admits only registry entries with `status == verified`.
2. `scripts/mtproxyl_release_discovery.py::_reviewed_releases()` builds the interactive version menu only from verified registry entries.
3. `find_verified_version()` rejects a manually entered version unless it is in the discovered verified set.
4. `--resolve-version` resolves immutable commit and archive SHA-256 only from the reviewed registry.
5. The release discovery path can identify stable upstream releases and validate tag commit, exact asset metadata, archive digest metadata and installer blob, but this is not equivalent to reviewing all runtime modules or accepting a deployment topology.
6. `scripts/mtproxyl-bootstrap-wrapper.sh` rejects a pre-existing `/opt/mtproxyl` installation; it is a clean-first-install wrapper, not an adoption workflow.
7. `modules/04-mtproxyl.sh` accepts only the repository wrapper, not an arbitrary operator-supplied installer.

The current policy therefore conflates several separate questions: artifact provenance, release integrity, source compatibility, topology compatibility, runtime health, and whether Server Deployment owns the installation.

## 3. New policy: admission is not certification

Replace the single binary "verified / rejected" decision with separate dimensions.

### Installation provenance

- `MANAGED_PINNED`: installed by Server Deployment using a pinned release and recorded transaction.
- `EXTERNAL_DETECTED`: pre-existing installation found on disk; origin may be unknown.
- `CUSTOM_OR_FORK`: operator identifies a custom build/fork or supplies its source/release identity.
- `UNKNOWN`: insufficient evidence.

### Compatibility confidence

- `CERTIFIED`: exact release and relevant runtime modules have source pins and passed the project acceptance suite.
- `OBSERVED_COMPATIBLE`: runtime structure and capabilities match the supported contract; disposable-VM acceptance has passed, but source/release provenance is not certified.
- `PARTIAL`: read-only inspection passed only for a subset of capabilities.
- `UNVERIFIED`: no sufficient compatibility evidence.
- `INCOMPATIBLE`: a required contract is known to fail.
- `CONFLICT`: active resources or ownership conflict with the selected topology.

Do not infer compatibility from version string alone. Do not infer incompatibility merely because the installation was not created by this installer.

## 4. Capability-based admission matrix

| Operation | CERTIFIED | OBSERVED_COMPATIBLE | PARTIAL / UNVERIFIED | INCOMPATIBLE / CONFLICT |
|---|---:|---:|---:|---:|
| Read-only inventory and diagnostics | Allow | Allow | Allow with unknowns | Allow diagnostics |
| Export current config and backup | Allow | Allow | Allow with warning | Allow where read-only |
| Render candidate config without applying | Allow | Allow | Allow, label experimental | Allow only offline |
| Validate syntax using detected exact binary | Allow | Allow | Allow | Allow |
| Apply additive, isolated change on a temporary port | Allow | Allow after explicit opt-in | Block by default; optional expert override only if preconditions are independently proven | Block |
| Public :80/:443 cutover | Allow with transaction | Allow with explicit acceptance and full evidence | Block | Block |
| Update MTProxyL release | Allow | Allow only through explicit update workflow | Block automatic update; permit manual operator-managed update outside this feature | Block |
| Disable/uninstall | Only owned resources | Only owned resources | Never infer ownership; inspect and export first | Block destructive action |

A custom installation should be **admitted for inspection**, not silently upgraded or mutated.

## 5. Separate security controls that must remain mandatory

Removing the verified-only admission rule must not remove:

- HTTPS/TLS transport validation where used;
- immutable tag-to-commit resolution for upstream releases;
- archive SHA-256 verification against a trusted expected digest;
- exact asset name and URL validation;
- safe extraction and path traversal protections;
- local installer wrapper and syntax checks;
- port ownership checks before any listener change;
- exact binary `haproxy -c` validation for candidate HAProxy configuration;
- PROXY Protocol sender/receiver contract checks;
- backup, journal, health verification and rollback for mutations;
- explicit operator confirmation for public listener cutover;
- ownership checks before disable/uninstall.

For a custom artifact without a trusted digest, do not claim cryptographic authenticity. The safe choices are: accept a locally supplied expected digest from an independently trusted channel, or keep the artifact in a non-executable inspection-only state. An "I accept the risk" checkbox is not a substitute for integrity verification when the installer executes privileged code.

## 6. Adoption workflow for an existing MTProxyL installation

Create a dedicated read-only `Adopt existing MTProxyL` workflow. Do not reuse the first-install bootstrap wrapper.

1. Discover candidate paths, service units, binaries, processes, listeners, config files, versions and file ownership.
2. Do not stop or restart any service.
3. Record checksums and metadata; redact secrets from all reports.
4. Identify whether the detected stack is MTProxyL-managed HAProxy, external HAProxy, or an unknown topology.
5. Parse settings and active HAProxy configuration using the detected version's capabilities.
6. Run syntax checks with the exact installed HAProxy binary.
7. Probe backend listeners and PROXY Protocol contracts read-only.
8. Compare observed capabilities with requested feature requirements.
9. Produce an adoption report with each capability marked PASS / WARN / BLOCK / UNKNOWN.
10. Require a separate operator approval before writing any managed config or taking ownership of a service.

Adoption must not rewrite settings, replace templates, change systemd units, or transfer :80/:443 ownership as a side effect.

## 7. Release selector redesign

The selector should expose stable releases in distinct groups:

- **Certified for this topology** — exact source pins and runtime acceptance.
- **Discovered, integrity metadata valid, compatibility not certified** — can be selected for download/inspection, but not automatically installed into a production-like topology.
- **Custom version / fork** — adoption path; no assumption of upstream compatibility.
- **Blocked** — malformed tag/asset metadata, duplicate semantic version, missing or mismatched digest, invalid asset URL, or failed installer integrity check.

The release discovery code should retain immutable commit and digest checks. The compatibility registry becomes a source of certification metadata, not an allowlist that prevents read-only discovery or adoption.

## 8. Suggested implementation plan

- [ ] **A0 — Terminology:** rename "verified installation" concepts to explicit provenance and compatibility confidence.
- [ ] **A1 — Read-only discovery:** inventory existing installations independently of the registry.
- [ ] **A2 — Capability contract:** define capability checks for Telemt, HAProxy, WEB, Selfmask, ACME and PROXY Protocol.
- [ ] **A3 — Adoption report:** implement non-mutating inspection and redacted report.
- [ ] **A4 — Release selector:** separate certified releases from discovered-but-uncertified releases.
- [ ] **A5 — Safe experimental install:** permit isolated disposable-VM install of uncertified releases only with verified archive digest and a distinct test profile.
- [ ] **A6 — Controlled mutation:** allow specific features only when their required capabilities pass; keep public cutover blocked until full acceptance.
- [ ] **A7 — Lifecycle ownership:** update, disable and uninstall only resources whose ownership is proven.

## 9. Acceptance tests

- Existing manually installed MTProxyL is discovered without modification.
- A custom/forked installation is inspectable even when its version is absent from the registry.
- Unknown version is never mislabeled CERTIFIED.
- Missing or incorrect archive digest prevents privileged execution.
- A verified release with incompatible runtime layout is not automatically admitted for cutover.
- An unverified release with independently valid integrity metadata can be installed only in the isolated test profile.
- Read-only inspector does not alter settings, config, services, firewall or listeners.
- Adoption report redacts secrets and records unknown evidence honestly.
- Public :443 owner is never stopped by discovery or adoption.
- Disable/uninstall refuses resources whose ownership cannot be proven.

## 10. Recommendation

Remove the **verified-only gate for discovery and read-only adoption**. Keep the compatibility registry as a certification signal. Permit experimental installation only in an isolated test profile with mandatory artifact integrity checks. Permit production mutation feature-by-feature based on observed capabilities, with public cutover requiring full disposable-VM acceptance.

This provides the requested flexibility without turning "not in the registry" into "safe to execute and manage".



## 11. Source-level implementation map — reviewed at `da1d01b25ab4436426a207c76f63b2efe4dba089`

The proposal above is not yet implemented. The current source path is more restrictive than a casual reading of the discovery helper suggests:

| Concern | Current implementation | Consequence |
|---|---|---|
| Live upstream discovery | `discover()` enumerates stable releases and labels metadata-valid releases `verified` when tag/asset/digest metadata and the pinned root installer blob match | Discovery can report a release that is not in the local registry |
| Interactive selector | `main(--choose)` calls `_reviewed_releases()`; that function reads only `config/mtproxyl-compatibility.json` entries with `status=verified` | New releases found by `discover()` are not offered by the interactive selector |
| Manual selector entry | `find_verified_version()` validates against the selector's verified list | A version absent from the local registry remains unavailable in the actual install path |
| Install-time pin resolution | `--resolve-version` calls `_resolve_reviewed_version()`, which delegates to `verified_version()` | A release cannot be executed through this wrapper unless its commit and archive digest are in the registry |
| Archive integrity | `mtproxyl_pinned_installer.py` injects a mandatory SHA-256 comparison into the vendored installer before it extracts/installs the downloaded archive | This is an important execution-time control and must remain mandatory |
| Existing installation | The bootstrap wrapper checks three fixed paths and exits if any exists | It is a clean-install guard, not an inventory or adoption mechanism |
| Stage hand-off | `modules/04-mtproxyl.sh` accepts only the repository wrapper in both check and run modes | Existing/custom installs cannot enter through a read-only adoption path yet |

### Evidence semantics that must not be collapsed

- **Metadata valid:** immutable tag/commit resolution, exact release asset metadata and digest metadata, and the expected bootstrap installer blob.
- **Source reviewed:** the registry additionally records source blob pins and a topology note.
- **Runtime accepted:** a separate result for a concrete OS, MTProxyL/Telemt build, HAProxy mode and topology, including functional and lifecycle checks.

At this HEAD, the first two are represented by variants of `verified`; the third is not encoded as a per-release/per-topology acceptance record in the registry. Do not equate the current registry status with runtime acceptance.

### Existing tests and the gaps they leave

The existing `tests/test_mtproxyl_release_discovery.py` covers tag resolution, exact asset names/URLs, malformed sizes, duplicate tags/assets, installer blob mismatch, checksum metadata, registry schema/pins, verified-only manual selection and registry-only `--resolve-version`. The shell tests cover clean-bootstrap preflight, occupied ports, local wrapper integrity, and rejection of arbitrary installers.

The following behavior is not currently tested because it does not exist yet:

1. read-only inventory of a pre-existing `/opt/mtproxyl` tree, unit, process and listeners;
2. adoption report for an unregistered version or fork without stopping/restarting services;
3. selector presentation of discovered-but-uncertified releases;
4. a production gate that consumes capability and runtime-acceptance evidence separately from source pins;
5. secret redaction and proof that inventory/adoption does not mutate files, services, firewall or listeners.

### Implementation sequence refinement

1. Extract a pure read-only inventory model; test it against fixtures representing managed, external, forked, partial and conflicting installations.
2. Add a report-only CLI command before changing the installer selector. It must not source or execute detected third-party scripts.
3. Rename the release evidence states and split selector groups. Keep `--resolve-version` restricted to trusted immutable pins until a separate explicit experimental-install contract exists.
4. Add a separate experimental install profile only after trusted digest handling, isolation and disposable-VM acceptance are defined.
5. Keep update, public listener cutover and uninstall blocked unless ownership and required capabilities are proven.

No source code or VPS configuration was changed during this audit pass.
