# Target configuration architecture

**Status:** implementation target proposed from source audit  
**Applies to:** installer settings currently stored in `config/*.env`  
**Does not apply to:** routing policies/source manifests, MTProxyL compatibility registry, runtime state, credentials or program code.

## 1. Decision

Use one strict JSON document at `config/settings.json` as the only source of truth for installer and runtime settings.

Reasons:
- Python's standard-library `json` parser gives one unambiguous grammar without adding a dependency.
- JSON preserves strings, booleans, integers, arrays and objects as typed values; ports must not be silently coerced from malformed strings.
- A single document avoids cross-file precedence and partial-update ambiguity between ports, services, domains and WARP/MASQUE settings.
- A single writer can perform validated, atomic replacement.
- Bash will consume values through a data adapter. It will never `source`, `eval` or execute generated configuration.

No legacy format, migration reader, dual-write mode or backward-compatibility shim will be implemented. The operator will reinstall cleanly and create a fresh `settings.json`.

## 2. Scope boundaries

| Existing input | Target treatment |
|---|---|
| `config/ports.env` | Move all installer/network/bridge settings into `settings.json` |
| `config/services.env` | Move paths, service/unit names, process hints and backup directories into `settings.json` |
| `config/domains.env` | Move domains, SNI lists and redirect policy into `settings.json` |
| `config/warp-masque.env` | Move optional WARP/MASQUE overrides into `settings.json` |
| `config/routing/**/*.yaml` | Keep as routing subsystem policy/source data; retain its own schema validation |
| `config/mtproxyl-compatibility.json` | Keep as compatibility/certification registry; not installer settings |
| Runtime state under `STATE_DIR` | Keep outside version-controlled configuration |
| API tokens, passwords, private keys, MTProxy secrets | Keep in dedicated protected credential stores; never put them in `settings.json` |

The exact key inventory and types must be finalized from every reader, writer, default and test before implementation. The current example files establish the initial inventory, not the complete schema.

## 3. Document shape

Use named sections to make ownership explicit:

```json
{
  "schema_version": 1,
  "ingress": {
    "provider": "MTPROXYL_MANAGED",
    "external_haproxy": {
      "package": "haproxy",
      "binary_path": "/usr/sbin/haproxy",
      "config_path": "/etc/haproxy/haproxy.cfg",
      "service_unit": "haproxy.service"
    }
  },
  "network": {},
  "services": {},
  "domains": {},
  "backup": {},
  "cascade": {},
  "warp_masque": {}
}
```

The example above is structural only; it is not a complete deployable configuration. Each section will have an explicit allowlist, required/optional status, type, default and validator. The new `ingress.provider` is a required explicit choice: `MTPROXYL_MANAGED` or `EXTERNAL_HAPROXY`. Do not add `AUTO`; silently transferring port/service ownership is unsafe. Provider-specific settings must be validated only by the selected provider. Unknown keys and missing required keys are errors. Optional features may have explicit disabled defaults.

Use JSON values with native types:
- ports: integers in the valid range;
- feature toggles: booleans, not `"0"`/`"1"` strings;
- domain lists: arrays of normalized hostnames;
- network names: constrained string or array according to the consumer contract;
- ingress provider: enum `MTPROXYL_MANAGED` or `EXTERNAL_HAPROXY`, with no implicit fallback;
- paths and hostnames: strings with field-specific validation.

Do not store derived values that can be computed deterministically. Do not silently replace invalid/missing values with defaults when that could change a listener, route or service owner.

## 4. Shared Python interface

Create a small configuration package with separate responsibilities:

- `lib/configuration/schema.py`: canonical keys, types, defaults, required/optional policy and validators.
- `lib/configuration/loader.py`: safe file open, JSON parse, schema validation and immutable normalized settings object.
- `lib/configuration/writer.py`: validated update and atomic replace (temporary file in same directory, fsync, restrictive permissions, os.replace, parent-directory fsync).
- `lib/configuration/cli.py`: narrow read/validate/write interface for Bash and interactive shell workflows.

Avoid a generic framework or plugin system. No configuration module should import menu code or perform service/API side effects.

## 5. Safe Bash boundary

Bash must not evaluate configuration text. It will call the CLI in a fixed, documented mode.

Preferred adapter contract:
- `validate`: validate the complete file and return nonzero on any error.
- `export`: emit only schema-allowlisted keys in a transport-safe encoding (base64 per value or NUL-delimited key/value records); never emit shell syntax.
- Bash assigns values using `printf -v` only after checking key names against the schema allowlist. It must not pass data to `eval`, `source`, arithmetic expansion or command construction.
- Preserve Python exit status. Do not hide a failed producer behind process substitution whose exit status is lost.
- Do not print secret values in diagnostics. Settings schema should reject secret-bearing keys; secrets use their dedicated stores.

The adapter must preserve spaces, quotes, dollar signs, backticks, semicolons, newlines where a field permits them, and Unicode without executing them. NUL is not a valid JSON string character and is the only excluded transport byte.

## 6. Consumer migration inventory

The detailed source-of-truth inventory is maintained in [CONFIGURATION_INVENTORY.md](CONFIGURATION_INVENTORY.md). It records all 61 legacy keys from the current four env-file families (57 referenced fields plus four orphaned fields explicitly excluded from schema v1), sample values and code defaults, semantic target types, runtime overrides, reader/writer paths and test fixtures.

The repository-wide Bash/Python source scan found additional bypasses and consumers beyond the initial list:
- `modules/09-remnawave-user-migration.sh` and `modules/10-uninstall-self.sh` directly source `services.env`, bypassing the common loader.
- `checks/egamesapi-bridge-integration.py` has a separate parser for the two Shadowsocks bridge settings and generates a safe shell adapter.
- `install.sh::persist_bridge_settings` writes bridge values in `ports.env`.
- `lib/haproxy_bootstrap_manager.py` writes the two coupled Xray PROXY flags in `services.env`.
- `installer/domain-wizard.sh` is the domains writer and reads existing values with a first-match grep.
- `SD_DOMAINS_FILE` and `SD_REMNAWAVE_API_STATE_FILE` are runtime path overrides, not persisted settings keys.

All project-settings readers and writers must use the shared loader/writer after the JSON cutover. MTProxyL's own `settings.conf`, HAProxy config, routing YAML and compatibility registry retain their separate domain-specific parsers. Do not treat those formats as installer settings.

No legacy reader, env parser, dual-format support or generated shell config may remain after the clean-install cutover. The complete file-by-file mapping and current test fixture list are in the inventory document.

## 7. Schema v1 decisions to carry into implementation

The following decisions are now the baseline for the clean-install schema:

1. **Sections:** `ingress`, `network`, `services`, `domains`, `backup`, `cascade`, and `warp_masque`, plus `schema_version`. Provider-specific HAProxy paths/settings belong under `ingress`; listener addresses and ports belong under `network`; backup destinations belong under `backup`.
2. **Ingress provider:** required explicit enum `MTPROXYL_MANAGED` or `EXTERNAL_HAPROXY`. The clean-install wizard defaults to the currently supported `MTPROXYL_MANAGED` choice but must display both choices. No `AUTO`, implicit ownership transfer or silent fallback. External mode remains blocked until its provider implementation and disposable-VM acceptance are complete.
3. **Domains:** no fake/example hostname defaults. Domain values are required by the selected profile/features. The `remnawave-cascade-entry` profile may omit the domains section; WEB/Selfmask activation requires its corresponding domains and SNI set.
4. **Typed defaults:** ports are JSON integers; toggles are booleans; process hints and optional listener targets are nullable; empty example hostnames are not operational defaults. `XRAY_LISTENER_REQUIRED` defaults to true in the new schema (the current shell fallback of false is unsafe and differs from the committed example). `SS_BRIDGE_ENABLED` defaults false. WARP/MASQUE remains opt-in and its current non-secret code defaults are retained unless explicitly overridden.
5. **Backup:** `BACKUP_SOURCE_DIR` defaults to `BACKUP_DIR` when omitted; keep the two values independently configurable.
6. **Lists and policies:** `REMNAWAVE_SNI_DOMAINS` becomes an ordered unique array. `SS_BRIDGE_NETWORK` becomes a normalized array of supported transport enums. HTTP redirect becomes a tagged policy: `disabled`, `all`, or `allowlist` with a non-empty hostname array.
7. **Port conflicts:** validate collisions by protocol + bind address + port and by active profile. Do not globally reject the same numeric port across TCP and UDP; the Shadowsocks bridge intentionally uses one port for both protocols. Explicit same-socket sharing must be modeled, not inferred.
8. **Xray PROXY contract:** expose one managed lifecycle setting, not two independent menu toggles. Internally retain both sender intent and receiver-confirmation evidence; enabling sender behavior is invalid unless the dedicated Xray inbound acceptance has been confirmed.
9. **Environment overrides:** remove `SD_DOMAINS_FILE` from the clean-install contract so it cannot redirect a subsystem to a second settings document. Keep `SD_REMNAWAVE_API_STATE_FILE` as a narrow path override to the separate credential/state store, not as a settings key. Execution context variables such as `SD_LANGUAGE` and `SD_DRY_RUN` remain process controls.
10. **Secrets:** reject token/password/private-key/MTProxy-secret fields from the main document. Keep them in their dedicated stores with independent permission checks.
11. **Provider-specific values:** the current MTProxyL paths remain under the managed provider. External HAProxy uses a distinct optional object with candidate distro defaults (package `haproxy`, binary `/usr/sbin/haproxy`, config `/etc/haproxy/haproxy.cfg`, unit `haproxy.service`). The provider must inspect the actual unit ExecStart and config path before apply; non-default/pre-existing config blocks automatic takeover and requires explicit adoption. Do not reuse MTProxyL-managed paths.

Source review has established a candidate external provider contract: package `haproxy`, binary `/usr/sbin/haproxy`, config `/etc/haproxy/haproxy.cfg`, unit `haproxy.service`. Runtime discovery must verify the installed package, actual unit ExecStart and config path before every apply; non-default/pre-existing config blocks automatic takeover and requires explicit adoption. External ingress remains disabled until disposable-VM acceptance. The legacy Shadowsocks bind/network/method keys have no production consumer and are excluded from schema v1.

## 8. Validation and failure policy

- Reject malformed JSON, duplicate object keys, unknown keys, missing required values and wrong JSON types.
- Reject symlinked settings file and unsafe file ownership/permissions according to installer execution policy.
- Validate all settings before any service, firewall, filesystem, Remnawave API or MTProxyL mutation.
- Report filename, JSON path/key and concise reason; never echo secret-like values.
- Validate domains, ports, IPs, paths, service names, process hints, URL schemes and enum values with field-specific validators.
- A bad setting is an error, not a reason to silently fall back to a default listener or port.
- Writer must preserve unrelated settings, validate the full resulting document and use atomic replacement.
- Concurrent writes must be serialized (lock) or fail with a clear conflict; no last-writer-wins races.

## 9. Required tests

1. Schema tests for every key: default, required/optional, valid boundary, invalid type and invalid value.
2. Strict JSON tests including duplicate keys, unknown keys, malformed input, Unicode and escaped characters.
3. Symlink, permissions, ownership and non-regular-file rejection.
4. Writer tests: atomic replace, interruption before replace, permission preservation, parent fsync, concurrent update conflict.
5. Bash adapter tests proving hostile-looking values are assigned literally and never executed; producer failures must propagate.
6. Parity tests proving Bash, Python checks, installer, management menu and WARP/MASQUE see the same normalized values.
7. Domain wizard tests for read, update, cancellation and no write on validation failure.
8. Clean-install end-to-end fixture from absent config through generated settings and first management invocation.
9. Negative tests proving invalid configuration blocks every mutation path.

## 10. Implementation order

1. Resolve the remaining schema decisions in CONFIGURATION_INVENTORY.md, including per-profile requiredness and environment override policy.
2. Freeze the typed key inventory, section ownership, defaults and validators.
3. Implement loader, schema, writer and CLI with unit tests only.
4. Add Bash adapter and prove literal-value safety.
5. Convert Python readers and checks.
6. Convert domain wizard and all writers.
7. Convert wrappers, modules, management paths and tests.
8. Remove old env files/readers and update docs/install fixtures in the same final cut.
9. Run fast/static and integration suites; then clean-install on a disposable Ubuntu VM.
10. Perform runtime acceptance for each supported profile. No production VPS changes during this work.

## 11. Explicit non-goals

- No migration from existing `.env` installations.
- No backward-compatible parser or dual-format support.
- No automatic import of old settings.
- No secrets in the main settings document.
- No generic configuration templating language.
- No change to routing policy formats or MTProxyL certification semantics.
