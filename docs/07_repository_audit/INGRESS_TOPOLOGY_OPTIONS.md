# Ingress topology selection: external HAProxy vs MTProxyL-managed HAProxy

**Status:** architecture proposal; read-only provider discovery and provider assessment contract implemented; provider selection/lifecycle not implemented.  
**Initial architecture review baseline:** `249d628afe212fdde4baa3b181b9f1c0c35c5ae3`  
**Scope:** same VPS ingress for Remnawave/Xray, Telemt/MTProxyL, WEB/Selfmask and optional ACME.

## 1. Decision to support

The installer/management UI should eventually let the operator choose one ingress ownership mode:

- `MTPROXYL_MANAGED` — use the HAProxy instance installed and managed by MTProxyL. This is the topology the current feature path assumes.
- `EXTERNAL_HAPROXY` — use a separately installed host-level HAProxy service, with Server Deployment owning its configuration and lifecycle while MTProxyL/Telemt supplies only its proxy engine/backend.
- `AUTO` is explicitly not recommended: automatic selection based on which binary or service happens to exist can silently transfer public-port ownership.

This is a choice of **resource ownership and lifecycle**, not merely a config template toggle.

## 2. What the current code actually supports

The current branch is coupled to the MTProxyL-managed instance:

- `config/services.env` points `HAPROXY_CONFIG` to `/opt/mtproxyl/haproxy-custom.cfg`, `HAPROXY_BIN` to `/opt/mtproxyl-haproxy/sbin/haproxy`, and `HAPROXY_SERVICE` to `mtproxyl-haproxy.service`.
- `modules/05-haproxy.sh` reads MTProxyL settings and requires `FRONT_SERVER='haproxy'` and `NGINX_CUSTOM_ENABLED='true'`. It verifies that the MTProxyL service unit references the configured binary and active config, then patches that active config.
- The readiness/offline/runtime inspectors are built around MTProxyL's generated configuration and its frontend/backend names.
- `modules/04-mtproxyl.sh` hands off to the pinned MTProxyL installer. Its bootstrap flow describes MTProxyL installing Telemt and the embedded HAProxy/Selfmask stack.
- The current SNI bootstrap manager hardcodes the MTProxyL HAProxy config and service paths. It is not a generic external-HAProxy manager.

Therefore **EXTERNAL_HAPROXY is not currently an available or tested deployment mode**. Do not expose it in the menu as if it already works.

### Source-level constraint from the pinned bootstrap path

The reviewed wrapper's hand-off is not provider-neutral: it invokes the pinned installer with `--engine binary --proxy-mode mtproto --web no --front haproxy`, and its operator-facing output explicitly describes the embedded HAProxy/Selfmask stack. That is the current project's chosen topology, not proof that Telemt intrinsically requires HAProxy. The MTProxyL stage also requires public TCP/80 to be free and deliberately checks/retains the existing :443 owner during bootstrap. The vendored upstream snapshot in this branch is `vendor/mtproxyl/1.8.21/install.sh`; it is a bootstrap installer that loads a set of upstream modules, not a complete offline copy of every runtime module.

### Important distinction: upstream's partial WEB HAProxy modes are not a full external ingress provider

The pinned MTProxyL 1.8.24 upstream source was inspected at commit `0a236e5ad68688972b5c752cd8ba736ffd065dfd`:

- `FRONT_SERVER=haproxy` selects MTProxyL's own HAProxy holder. Upstream writes `/etc/systemd/system/mtproxyl-haproxy.service`, uses its own `/opt/mtproxyl-haproxy` binary/config paths and controls the unit lifecycle. Even when it reuses a system HAProxy binary, the service/config ownership remains MTProxyL-managed.
- `WEB_FRONTEND=haproxy` and `WEB_FRONTEND=haproxy-nginx` are separate WEB integration modes. They generate a HAProxy config fragment for WEB and optionally MTProto. The generated fragment explicitly tells the operator to merge ACL/backend sections into an existing :443 frontend. The project does not install, inspect, validate, reload, back up or roll back that external HAProxy service/config.
- `WEB_FRONTEND=haproxy-nginx` forwards traffic to MTProxyL's private nginx TLS listener with PROXY protocol. It does not provide the requested central routing contract for Xray VLESS/REALITY/XHTTP, WEB, Selfmask, ACME and Telemt as one managed ingress.
- In the external WEB branch, disabling WEB leaves the HAProxy route unchanged and tells the operator to remove it manually.

Therefore these upstream modes are useful implementation references, but they do not satisfy the proposed `EXTERNAL_HAPROXY` provider. They must not be surfaced as an equivalent managed provider or treated as proof that the full external topology is accepted.

## 3. Topology comparison

| Concern | MTProxyL-managed | External HAProxy |
|---|---|---|
| HAProxy binary/config/service | MTProxyL installation owns them; Server Deployment applies a constrained custom-config patch | Separate host HAProxy installation and unit; Server Deployment must own or explicitly adopt its config |
| Telemt/MTProxy engine | Installed through MTProxyL | Must be proven to run as a backend independently of MTProxyL's embedded HAProxy |
| WEB/Selfmask | Uses the MTProxyL-generated frontend/backend layout | Must be recreated as explicit external HAProxy routes/backends or supplied by another owned web server |
| :80 / ACME HTTP-01 | Current MTProxyL bootstrap expects its HTTP frontend and checks port 80 | External mode must define who owns :80 and how ACME challenge reaches the certificate client |
| Public :443 | One MTProxyL HAProxy service after staged cutover | One external HAProxy service after staged cutover |
| Config update | Narrow patch to MTProxyL active custom config | Render complete candidate config, validate, atomically install, reload and verify |
| Upgrade compatibility | Coupled to MTProxyL release compatibility | HAProxy version/config contract is independent of MTProxyL release |
| Uninstall | Must not remove shared/external HAProxy resources | Must not remove MTProxyL or Telemt backend resources |
| Operational complexity | Lower initial integration cost, higher coupling to MTProxyL internals | Cleaner independent ingress boundary, more ownership and compatibility work |

## 4. Proposed configuration contract

Replace hardcoded assumptions with an explicit topology contract. Suggested keys (names are provisional):

```dotenv
INGRESS_PROVIDER="MTPROXYL_MANAGED" # or EXTERNAL_HAPROXY

# Used only by MTPROXYL_MANAGED
MTPROXYL_HAPROXY_CONFIG="/opt/mtproxyl/haproxy-custom.cfg"
MTPROXYL_HAPROXY_BIN="/opt/mtproxyl-haproxy/sbin/haproxy"
MTPROXYL_HAPROXY_SERVICE="mtproxyl-haproxy.service"

# Used only by EXTERNAL_HAPROXY
EXTERNAL_HAPROXY_CONFIG="/etc/haproxy/haproxy.cfg"
EXTERNAL_HAPROXY_BIN="/usr/sbin/haproxy"
EXTERNAL_HAPROXY_SERVICE="haproxy.service"
EXTERNAL_HAPROXY_PACKAGE="haproxy"
```

Do not preserve ambiguous generic keys if their meaning changes by mode. A normalized internal object may expose `config_path`, `binary_path`, `service_unit`, `owner`, and `capabilities`, but it must retain the selected provider identity.

For a clean install, the external provider may install the distro HAProxy package and own the complete `/etc/haproxy/haproxy.cfg` file. If an active service or non-default config already exists, read-only inspect and block; explicit adoption is a separate workflow and must not overwrite operator config implicitly. Verify the actual unit ExecStart/config path before every apply. The selected mode must be persisted and included in backup/operation manifests. Changing modes is a dedicated migration/cutover workflow, never a side effect of install/update.

## 5. Required external-mode proof before implementation

External mode remains **BLOCKED / NOT SUPPORTED** until all of these are proven on a disposable VM:

1. Install Telemt with `FRONT_SERVER=nginx` (not `haproxy`) and prove that no `mtproxyl-haproxy.service` is created/started; verify Telemt remains healthy while external HAProxy owns public :80/:443 and MTProxyL Nginx remains a private Selfmask/WEB backend.
2. The exact supported Telemt listener address/port and protocol are discovered from the installed version, not guessed from a default.
3. WEB and Selfmask can be served without relying on MTProxyL's generated HAProxy frontend. Decide whether external HAProxy owns these routes or a separate web server does.
4. ACME HTTP-01 has one explicit :80 owner and a tested challenge route.
5. The external HAProxy package/version is pinned or constrained, and the candidate config passes that exact binary's `-c` validation.
6. Remnawave/Xray backend, PROXY protocol sender/receiver, source-IP preservation and REALITY traffic pass end-to-end.
7. MTProto, WEB, Selfmask, ACME renewal and restart/reboot behavior pass.
8. No second process attempts to bind :80 or :443. Port ownership is checked before and after each transition.
9. Rollback restores the previous listener/config/service state without relying on an interactive shell.
10. Uninstall/update affects only resources owned by the selected ingress provider.

If MTProxyL cannot operate without its bundled HAProxy, external mode must be implemented as a supported MTProxyL upstream configuration or rejected; do not fight the upstream installer by killing/disabling services behind its back.

## 6. Shared architecture and provider boundary

Use one common ingress contract with two provider adapters, not two copies of the entire application:

- `IngressProvider.inspect()`: read-only binary, unit, config, listeners, owner, version and capabilities.
- `IngressProvider.render(plan)`: produce candidate config without activation.
- `IngressProvider.validate(candidate)`: validate with the exact selected binary/version.
- `IngressProvider.apply(candidate)`: backup, atomic replace, reload/restart as supported, verify and rollback.
- `IngressProvider.disable()/uninstall()`: act only on resources with verified ownership.

Provider implementations:

- `MtproxylManagedIngressProvider`: knows MTProxyL config structure and constrained managed blocks.
- `ExternalHaproxyProvider`: owns a standalone HAProxy service and a complete Server Deployment-managed config (or an explicitly adopted config with managed include boundary).

Keep domain routing policy shared where possible: Remnawave SNI routes, Xray backend, Telemt backend, WEB/Selfmask and ACME route intent. Keep provider-specific rendering and lifecycle separate. Never make one parser pretend that MTProxyL-generated config and a standalone HAProxy config have identical ownership semantics.

## 7. State and conflict rules

The inspector must report at least:

- selected mode and persisted source;
- detected HAProxy instances (binary, unit, config, version);
- listener owners for TCP :80 and :443;
- Telemt process/listener and backend protocol;
- WEB/Selfmask/ACME backend readiness;
- Xray listener and PROXY Protocol contract;
- config checksum and last successful transaction;
- conflicts, untracked instances and unknown evidence.

Block apply/cutover when:
- both providers claim the same public bind;
- selected provider does not match the detected active owner;
- an untracked HAProxy is already active;
- backend protocol/port is unknown;
- config or service ownership cannot be established;
- prior transaction is in `RECOVERY_REQUIRED`.

Never stop an existing :443 owner just to make installation proceed.

## 8. Menu and migration UX

The install flow should ask for ingress mode only after read-only preflight and explain the ownership difference in plain language. The default may remain `MTPROXYL_MANAGED` for existing supported installs; do not silently change existing installations.

For an existing deployment, show:

1. current detected mode/owner;
2. target mode;
3. exact ports, services, config files and backends that will change;
4. expected downtime and certificate implications;
5. verified backup and rollback plan;
6. a separate explicit confirmation for public :443 cutover.

A mode switch must be staged: prepare the new provider on a temporary high port, test all traffic classes, then transfer :443, verify, and only afterwards disable the old provider. Do not run both providers on the same public port.

## 9. Implementation sequence and acceptance gates

- [ ] **I0 — Current-mode contract:** replace hardcoded paths with a typed selected-provider config while preserving existing behavior.
- [ ] **I1 — Provider interface:** move current MTProxyL-specific operations behind `MtproxylManagedIngressProvider`; no behavior change.
- [ ] **I2 — Capability discovery:** inspect MTProxyL installer/settings/upstream version to determine whether standalone Telemt backend mode is supported.
- [ ] **I3 — External provider:** implement only after I2 proves a viable backend-only MTProxyL topology.
- [ ] **I4 — Isolated bootstrap:** external HAProxy on a temporary port, full route and protocol tests.
- [ ] **I5 — Cutover/rollback:** transactional public :443 transfer with failure injection.
- [ ] **I6 — Lifecycle/menu:** mode-aware install, inspect, update, disable, backup/restore and component-scoped uninstall.

Required automated tests: provider selection, wrong-mode config rejection, untracked listener conflict, duplicate :80/:443 ownership, missing backend, wrong PROXY protocol state, candidate validation failure, reload failure, health-check failure, rollback failure, reboot persistence, mode migration and uninstall ownership.

Required disposable-VM acceptance: full fresh install and migration in both modes, real VLESS/REALITY, MTProto, WEB, Selfmask, ACME issuance/renewal, source-IP preservation, reboot, upgrade, restore and uninstall. No live VPS test substitutes for a repeatable disposable environment.

## 10. Current recommendation

Keep `MTPROXYL_MANAGED` as the only supported mode today. Design the provider boundary now, but do not advertise `EXTERNAL_HAPROXY` until the MTProxyL/Telemt backend-only capability and WEB/ACME ownership are proven. This avoids turning a desirable architecture option into a fragile unsupported installation path.


## Implementation update — 2026-12-13

A discovery-only first slice now exists at `checks/ingress-provider-discover.py`, exposed as `manage.sh ingress providers inspect [--json]`. It enumerates HAProxy-named systemd units and also resolves custom-named service units from the cgroup of an observed HAProxy listener PID. It reports provider candidates, listener PID/cgroup ownership evidence, non-loopback port conflicts, and explicit provider selection if `INGRESS_PROVIDER` is later configured. It does not modify the current `config/services.env`, select a provider, adopt an external service, or enable external mode.

The current output labels are intentionally candidate labels. `EXTERNAL_HAPROXY_CANDIDATE` is not a statement that Server Deployment owns that unit or may rewrite its config. Provider selection remains `UNKNOWN` when no explicit operator setting exists. This slice is covered by mocked systemctl/ss/procfs unit tests and the fast CI suite. Follow-up work is to harden discovery against cgroup/process visibility gaps, add an explicit persisted selection schema and mismatch checks, and implement provider-specific capability probes before introducing any render/apply lifecycle.


## Follow-up verification — 2026-12-13

Provider selection evaluation now distinguishes three materially different conditions instead of collapsing them into `UNCONFIGURED`:

- `UNCONFIGURED`: no explicit `INGRESS_PROVIDER` has been supplied.
- `INVALID_SELECTION`: the setting exists but contains an unsupported provider value.
- `CONFIG_UNREADABLE`: the settings file cannot be read safely.

All three remain non-adopting states. No provider is selected by inference, and no service/configuration is modified. Unit coverage exercises the invalid and unreadable cases. This is still a discovery/evaluation contract only; it does not implement provider lifecycle or make external HAProxy a supported install mode.


## Provider contract implementation — 2026-12-13

The discovery report now includes a provider-neutral `providers` collection built by `lib/ingress/provider_contract.py`. It exposes two read-only adapters:

- `MtproxylManagedIngressProvider`
- `ExternalHaproxyProvider`

Each assessment keeps separate `configured`, `detected`, and `ownership` fields, plus explicit `capabilities`, supporting `evidence`, `status`, candidate unit IDs and `adoption=NOT_PERFORMED`.

The capability vocabulary is deliberately conservative. Process/listener discovery and systemd cgroup ownership can be marked from the corresponding probe evidence. Configuration validity, backend readiness, PROXY Protocol compatibility and traffic acceptance remain `UNKNOWN`; finding an active HAProxy process or listener is not sufficient proof of those properties.

The contract and its regression tests are included in fast CI and the test manifest. This is still an assessment interface, not a render/validate/apply lifecycle. External HAProxy remains an unsupported deployment mode pending the backend-only MTProxyL/Telemt and WEB/ACME acceptance gates above.

### Follow-up verification — 2026-12-13 (systemd probe failure semantics)

Provider capability reporting now treats a failed per-unit `systemctl show` as incomplete process/unit discovery, not just a failed `systemctl list-units` call. The exact `systemd_unit_show_*` warning is retained in provider evidence, and `process_discovery` remains `UNKNOWN` when any candidate-unit inspection fails. This closes a false-PASS path where enumeration succeeded but the properties needed to identify the HAProxy executable, unit state and cgroup could not be read. Regression coverage is part of `test_ingress_provider_contract.py` and the existing fast CI invocation.

### Follow-up verification — 2026-12-13 (invalid provider selection)

The provider assessment contract now distinguishes an absent provider choice from a malformed or unreadable `INGRESS_PROVIDER` setting. A detected provider is reported as `INVALID_SELECTION` or `CONFIG_UNREADABLE` when the selection source is invalid/unreadable; it is no longer misleadingly labelled `DETECTED_NOT_SELECTED`. The contract exposes `selection_state` independently from `configured`, detection, ownership and adoption. Regression tests cover both invalid and unreadable sources. This remains assessment-only: no provider is adopted and no service is changed.


### Follow-up verification — 2026-12-13 (runtime evidence adapter)

A strict evidence adapter now accepts only schema-v2 reports whose identity is exactly `mtproxyl.runtime.inspect`. It validates check levels, required text fields, recomputed PASS/WARN/BLOCK counts and the aggregate status before exposing any capability result. Invalid, incomplete, mismatched or internally inconsistent reports leave runtime-derived capabilities `UNKNOWN`.

The provider contract accepts an optional runtime report. Only `MTPROXYL_MANAGED` consumes it; the external HAProxy assessment is never populated from an MTProxyL-specific inspector. The adapter maps a unique `HAProxy syntax` check to configuration validity and maps the inspector's `backend TCP ...` checks conservatively: any failed probe is BLOCK, any unprobed/non-loopback backend leaves readiness UNKNOWN, and PASS requires at least one backend probe with all probes passing.

This evidence does **not** prove PROXY Protocol negotiation or client traffic acceptance; both capabilities remain `UNKNOWN`. The adapter is currently an explicit optional input to the provider contract and is not automatically executed by provider discovery. It performs no service, config, listener or firewall mutation. Unit regressions are registered in the test manifest and fast CI.


### Current-source verification — 2026-12-14 (source baseline `f61fa08107d8d865b66ab2ea0a8abd8fa034ab2d`)

The current implementation uses `EXPECTED_SCHEMA_VERSION = 2` in
`lib/ingress/runtime_evidence.py`; the previous schema-v1 wording above has
been corrected. The runtime evidence adapter validates the inspector
identity, schema version, required fields, recomputed PASS/WARN/BLOCK counts,
aggregate status, timestamp freshness and the active HAProxy configuration
binding (absolute path plus SHA-256). Reports older than 15 minutes, reports
with an invalid/future timestamp, or reports whose config binding does not
match are not applicable; capabilities remain `UNKNOWN`.

Only the MTProxyL-managed provider consumes this runtime report. A passing
syntax check and loopback backend probe do not prove PROXY Protocol
negotiation or real client traffic acceptance. Those capabilities remain
`UNKNOWN` until separate end-to-end evidence exists.

At this source checkpoint, provider discovery and assessment are implemented
and tested, but provider adoption, standalone External HAProxy installation,
configuration rendering, apply, public-port cutover and rollback are not
implemented as a supported workflow. Nginx is not a selectable ingress
provider. Do not expose either External HAProxy or Nginx as an installable
provider on the strength of discovery alone.
