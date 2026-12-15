# Routing Control Plane — Target Architecture

> Status: proposed target architecture, informed by a review of public Remnawave/Xray routing projects and the current `feature/mtproxyl-haproxy-nginx-inspector` branch.
> This document is a design proposal. It does not claim that the described components are implemented.
> Scope: routing sources, policies, client/server/host routing targets, Remnawave integration, deployment lifecycle and runtime verification.

## 1. Executive decision

Do not replace the existing routing implementation with a new standalone framework. Evolve the current `lib/routing/` subsystem into a Routing Control Plane (RCP) by introducing shared domain contracts and a common deployment lifecycle around the existing providers and workflows.

The RCP must be the single orchestration boundary for routing-related intent. It must not become a second installer, a second operation journal, a second ownership registry, or a parallel configuration store.

The operator describes desired routing intent. The system resolves sources, compiles target-specific artifacts, validates the deployment, presents a plan, applies changes through existing execution/provider boundaries, verifies actual state, and records the result.

## 2. Research findings

The following public projects were reviewed as architectural references. They are references, not dependencies and not endorsements of production readiness.

| Project | Useful ideas | Boundary / limitation |
|---|---|---|
| [xdeptu5/geo-routing-server](https://github.com/xdeptu5/geo-routing-server) | Provider fallback, ETag-aware fetching, atomic artifact publication, last-known-good data, multi-presets, Remnawave squad sync | Primarily a client-routing data publisher for Happ/Incy, not a general server/host routing orchestrator |
| [3APA3A-3AHO3A/remnawave-routing-updater](https://github.com/3APA3A-3AHO3A/remnawave-routing-updater) | Official Remnawave API, Response Rules lifecycle, client-specific output, GeoIP/GeoSite validation and trimming | Focused updater; it does not own all server routing and host protection |
| [Rowolfs/routing-node-agent](https://github.com/Rowolfs/routing-node-agent) | Desired-state reconciliation, native Xray gRPC, runtime inventory, agent reporting, mTLS / checked HTTPS pull | Coupled to a specific Remnawave Node/Xray integration and version contract |
| [Alaxay8/routeflux](https://github.com/Alaxay8/routeflux) | Transactional config rendering, preflight Xray test, last-known-good rollback, health probes, anti-flap failover | OpenWrt gateway manager, not a Remnawave server deployment tool |
| [MeafQ/sidegate](https://github.com/MeafQ/sidegate) | Reusable rulesets, route explanation, server groups, latency/jitter and failover UX | UniFi OS gateway product; not directly portable |
| [Xcode24/remnawave-profile-editor-ui](https://github.com/Xcode24/remnawave-profile-editor-ui) | Visual route editing, JSON validation and visualization | README-level feature claims require code and runtime validation before reuse |
| [YuanDevTeam/OneXray](https://github.com/YuanDevTeam/OneXray) | Smart/custom routing, extensible GeoIP/GeoSite sources, multi-platform model | End-user client, not server-side control plane |
| [nehamoff/IndieVPN-GEO](https://github.com/nehamoff/IndieVPN-GEO) | Regional GeoIP/GeoSite data and example policy profiles | Data source/reference set, not a routing manager |

### 2.1 Conclusions

1. The strongest opportunity is composition, not copying one project.
2. Source freshness, policy correctness, target compilation, deployment and runtime verification are separate lifecycle phases.
3. Client routing, Xray server routing, cascade/node routing and host firewall routing must remain separate target domains.
4. A syntactically valid Xray JSON file does not prove that the intended traffic uses the intended egress.
5. The current repository already contains meaningful routing foundations. Build on them.

## 3. Product and domain boundaries

### 3.1 Four routing domains

- **Client routing:** rules delivered to client runtimes (Xray JSON, Happ, Incy, v2rayN URL rules or other supported clients).
- **Server routing:** Xray server-side inbounds, outbounds, routing rules and balancers.
- **Node / topology routing:** relationships across Entry, Bridge and Exit nodes, including cascade-specific policy.
- **Host routing / protection:** host firewall, nftables, DNS and kernel-level routing.

These domains may share source data and policy concepts, but must have distinct semantics, compilers, validators, adapters and runtime evidence. A client-side `direct` action is not automatically equivalent to a server-side `freedom` outbound or a host-level ACCEPT rule.

### 3.2 Remnawave subscription semantics

Subscription Response Rules select the response format/template using request metadata and order. They are not a general client route delivery mechanism.

Client routing may be embedded in supported Xray JSON templates or delivered through a client-specific routing channel. Base64 subscription responses containing share URIs cannot silently carry an Xray JSON routing object. Any separate URL-delivered ruleset must be explicitly configured by the client.

Keep Response Rules and client routing conceptually distinct, while exposing their integration relationship in the UI.

## 4. Target architecture

```text
 Installer / Management TUI / CLI
              |
       Action Registry
              |
       Routing Workflows
              |
       Routing Domain Model
              |
       Source Resolution ---- Source Providers
              |
       Policy Normalization
              |
       Target-specific Compiler
              |
       Validation + Dependency Graph
              |
       Deployment Plan / Diff
              |
       Existing Operation Lifecycle / Journal
              |
       Target Adapters
       /       |       \
  Remnawave  Node/Xray  Host
       \       |       /
         Runtime Evidence
              |
        Desired/Actual State
```

Rules:

- UI and CLI are adapters only; they do not contain routing business logic.
- Domain inspectors remain read-only.
- External mutations happen only through explicit provider/workflow adapters.
- Every mutation is represented by a stable action ID and existing operation lifecycle.
- Ownership checks and fail-closed mutation policy remain authoritative.
- The RCP must reuse configuration contracts, resource ownership, operation journal, backup service and localization infrastructure.

## 5. Domain model and policy format

Introduce a canonical, versioned policy model before adding more target adapters.

Suggested concepts:

- `RoutingProfile`: named, versioned policy package and topology binding.
- `PolicyRule`: ordered match expression and typed action.
- `Selector`: domain, exact host, suffix, regexp (only where safe), IP, CIDR, GeoIP, GeoSite, protocol, inbound or source metadata.
- `Action`: semantic intent scoped to a target domain (client direct/proxy/block; server outbound/balancer; host accept/drop/route).
- `SourceRef`: immutable source identity, revision and provenance.
- `TargetBinding`: target engine, node/profile/template and compatibility contract.
- `Dependency`: required inbound, outbound tag, geo category, source artifact, node, listener or provider.
- `PolicyRevision`: immutable input revision and generated artifact fingerprints.

A YAML DSL may be used for human-authored profiles, but the canonical in-memory model must be typed and schema-versioned. Never treat arbitrary YAML as executable configuration. Parse, normalize, validate and compile it through explicit code paths.

### 5.1 Rule semantics

- Rule order must be explicit and deterministic.
- Default/catch-all behavior must be explicit.
- Overlap and shadowing diagnostics must be available.
- Exact host and suffix selectors must preserve their distinct semantics.
- Domain and IP selectors must be validated independently.
- IPv4 and IPv6 support must be declared per target; unsupported selectors must fail clearly rather than disappear silently.
- Every generated rule must preserve source provenance and policy rule identity.

## 6. Sources and artifacts

Generalize existing source logic rather than replacing it.

Provider contracts should expose:

- stable provider ID and schema version;
- source URL/path and pinned ref/release where applicable;
- fetch result, timestamps, ETag and content hash;
- trust/checksum policy;
- fallback chain;
- normalization adapter;
- freshness and expiry metadata;
- last-known-good artifact reference.

A failed fetch or invalid update must never overwrite the last-known-good artifact. Publication must be atomic. Source update and policy deployment are separate actions unless an explicitly approved workflow combines them.

Artifacts should be immutable and content-addressed where practical. Persist source revision, policy revision, compiler version, target adapter version and SHA-256 hashes.

## 7. Compiler and target adapters

Use a typed intermediate representation (IR) between the policy model and target engines.

Initial adapters:

1. Client Xray JSON / Remnawave templates.
2. Happ routing output.
3. Incy autorouting JSON.
4. v2rayN custom routing URL format, only where client setup explicitly supports it.
5. Xray Server Guard / Config Profile mutations.
6. nftables host guard.

Do not promise universal cross-engine semantic equivalence. Each adapter declares capabilities and unsupported features. Compilation must produce diagnostics when intent cannot be represented faithfully.

A target adapter owns serialization and target-specific validation, not policy decisions.

## 7.1 Client ecosystem and format compatibility

Do not model a client application as a compiler target. Model the runtime/core and its configuration/subscription format separately. A GUI client may embed a core, bundle a pinned core version, or let the user replace it; the same application name can therefore have version-dependent capabilities.

### Canonical client targets

| Target adapter | Output format | Typical client ecosystem | Priority | Notes |
|---|---|---|---|---|
| `mihomo` | Mihomo YAML | Clash Verge Rev, FlClash, FlClashX, Clash Meta for Android, Clash Mi, Koala Clash, Flowvy, Prizrak-Box, Rabbit Hole | P0 | Separate Remnawave target: SRR `MIHOMO`, template type `MIHOMO`; modern maintained Clash-family core. |
| `sing-box` | sing-box JSON | sing-box, NekoBox, Karing, Throne, Husi, DeskBox and other sing-box-based clients | P0 | Independent schema and runtime semantics; requires its own compiler and validator. |
| `xray-json` | Xray JSON | Happ, INCY, V2rayTun, V2rayN and other Xray-based clients that accept full JSON | P0 | Full config delivery is distinct from a list of share links. |
| `xray-base64` | Base64-encoded share URIs | Shadowrocket, V2Box, Streisand and broad URI-subscription clients, plus fallback for many Xray clients | P0 | Server list only. It does not carry a complete routing policy unless the client imports routing separately. |
| `stash` | Stash YAML | Stash (Apple platforms) | P1 | Dedicated target, not merely "Mihomo YAML"; validate Stash-specific features and syntax. |
| `clash-legacy` | Legacy Clash YAML | Only applications/cores explicitly identified as expecting legacy Clash response | P2 | Separate Remnawave target: SRR `CLASH`, template type `CLASH`, with its own Default Clash template. Keep for compatibility; do not silently map it to Mihomo. |
| `v2rayn-rules` | v2rayN custom routing JSON | v2rayN advanced custom routing URL | P1 | Separate rule-subscription channel; not the same as XRAY_BASE64 and not automatically injected by the subscription response. |
| `v2ray-json` | V2Ray-style JSON | Only clients that explicitly accept this legacy format | P2 | Optional compatibility adapter; avoid making it a primary format without a verified consumer. |
| `surge`, `loon`, `quantumult-x`, `shadowrocket-native` | App-specific configuration / rule-set formats | Advanced iOS clients | P3 / evaluate | Separate adapters only after their import, remote ruleset and policy semantics are verified. Base64 URI import is not proof of native routing-format support. |

The app examples above are discovery aids, not an exhaustive compatibility guarantee. Maintain a versioned client capability registry with verified core/version, supported protocols, subscription format, rule import channel, remote ruleset capability, DNS semantics, and known limitations. Prefer core-based classification over User-Agent name alone.

### Important naming distinction

- **Mihomo and Clash are separate Remnawave targets**, even though Mihomo is the de facto successor to the original unmaintained Clash core.
- Remnawave's current [Response Rules schema](https://docs.rw/learn-en/routing-rules/) exposes distinct `MIHOMO` and `CLASH` response types. The official [template catalog](https://github.com/remnawave/templates/blob/main/subscription-templates-list.json) contains separate `Default Mihomo` (`type: MIHOMO`) and `Default Clash` (`type: CLASH`) templates; the official [default SRR configuration](https://github.com/remnawave/templates/blob/main/remnawave-default/response-rules/srr-default-config.json) has separate Mihomo-client and Clash-core match rules.
- The Templates overview describes Mihomo as the successor to Clash. That does not make the two Remnawave response types interchangeable. Preserve `CLASH` as a separate legacy-compatibility target and only select it for clients whose actual core/format requires it.
- Do not classify a client as legacy Clash merely because its application name contains “Clash”. Remnawave's client catalog classifies Clash Verge Rev, FlClash, FlClashX, Clash Meta for Android and Clash Mi under Mihomo.
- **sing-box** is an independent core and configuration model, not a Mihomo dialect.
- **Stash** has its own output format and must not be silently treated as identical to Mihomo.
- **Xray JSON** and **Base64 share links** are different outputs. Base64 transports nodes, not a full routing policy.

### What the compiler should produce

The canonical policy compiler must not promise a byte-for-byte or feature-for-feature translation between engines. It should compile an explicit semantic subset and emit diagnostics for unsupported or lossy behavior.

For Mihomo, the adapter may need to render:
- proxy/server definitions;
- proxy groups and selection/fallback/load-balance strategies;
- ordered rules;
- rule providers and remote/local rule sets;
- DNS and fake-IP/routing interactions where in scope;
- provider health checks and update behavior only when explicitly modeled.

For sing-box, the adapter may need to render:
- outbounds and selector/urltest groups;
- route rules and rule sets;
- DNS rules and resolver dependencies;
- rule-set download metadata and update behavior;
- route final/default behavior.

The exact supported fields must be pinned to declared target versions and tested against the corresponding core binary. Do not infer semantic equivalence from similar field names.

### Remnawave delivery integration

The Remnawave subscription delivery layer should be treated as a separate adapter from the routing compiler:

1. Select the correct template/output type for the detected or explicitly configured client.
2. Keep response-rule ordering and fallback behavior correct.
3. Validate that the selected template exists and is bound to the intended Host/Squad.
4. Verify the actual response content type and body schema using representative client User-Agents.
5. Keep client routing delivery distinct from server-side routing and from Subscription Response Rules.

Current Remnawave Templates documentation describes Mihomo, Xray JSON, sing-box and Base64 as the four principal subscription format families, while Response Rules and the official template catalog additionally expose distinct `CLASH` and `STASH` targets (and sing-box legacy template variants). Model the actual Remnawave enums and template types explicitly: `MIHOMO`, `CLASH`, `STASH`, `SINGBOX`, `XRAY_JSON`, `XRAY_BASE64`. Do not collapse `CLASH` into `MIHOMO` because both have YAML syntax.

### User-managed Client Registry (custom client names)

The operator must be able to add, rename, disable, clone and remove client identities without a code change. The list of client application names is user data, not a hard-coded enum.

Keep three distinct registries/concepts:

1. **Client identity registry** — free-form application names and the rules used to recognize subscription requests.
2. **Core / compiler registry** — known engines and the formats that can be generated (Mihomo, sing-box, Xray JSON, Base64, Stash, etc.).
3. **Capability registry** — versioned, evidence-backed features supported by a specific application/core/version combination.

Adding an unknown application name must not require adding a new compiler when it consumes an already supported format. For example, an administrator can register `MyCustomClash`, identify it as a Mihomo-based client and map it to the existing Mihomo compiler. A genuinely new proprietary format still requires a dedicated compiler/adapter and tests; a custom name alone cannot create format support.

#### Required client record

Each client identity should support:

- immutable machine `id` (slug/UUID), freely editable `display_name`, optional vendor, notes and enabled state;
- one or more **variants** (for example Android, iOS, desktop, legacy app version), each independently detectable and mappable to a target;
- one or more request matchers over subscription request headers;
- explicit target compiler and output format;
- optional Remnawave response type and selected Subscription Template;
- target capability profile and tested app/core version;
- sample User-Agent/header values, test evidence, last verification time and operator-provided notes;
- stable ordering/priority and explicit fallback behavior.

A suggested human-editable representation:

```yaml
clients:
  - id: my-custom-vpn
    display_name: "My Custom VPN"
    vendor: "Example"
    enabled: true
    variants:
      - id: android
        label: "Android"
        enabled: true
        match:
          operator: AND
          conditions:
            - header: user-agent
              operator: CONTAINS
              value: "mycustomvpn/"
              case_sensitive: false
            - header: x-device-os
              operator: EQUALS
              value: android
              case_sensitive: false
        target:
          compiler: sing-box
          format: sing-box-json
        delivery:
          method: remnawave-subscription
          response_type: SINGBOX
          template_type: SINGBOX
          template_id: "<resolved-template-id>"
        routing_rules:
          method: embedded-config
        verification:
          status: operator-tested
          sample_user_agents:
            - "MyCustomVPN/2.4.0 Android"
          tested_app_version: "2.4.0"
          tested_core_version: "1.12.x"
```

This is an illustrative target schema, not a currently accepted configuration file. The actual contract must be versioned and validated before implementation.

#### Detection and Remnawave Response Rules

Remnawave Response Rules are ordered from top to bottom; processing stops at the first matching rule. Conditions can inspect request headers such as `user-agent` and `x-device-os`, use AND/OR logic and supported comparison operators, and then select a response type and optional Subscription Template.

Therefore:

- Generate a distinct response rule for each enabled client variant that requires a different format/template.
- Generate rule names from the user-defined display name and variant label, but use stable internal IDs for identity and updates.
- Keep specific signatures above generic signatures and the catch-all fallback last.
- Detect overlapping or shadowed matchers before apply; require an explicit operator decision when ambiguity remains.
- Provide a **Test Client Match** function: paste sample headers, show every matching variant, the winning rule, selected response type/template and any fallback.
- Provide a read-only import workflow where an operator can paste observed request headers from Remnawave's subscription-request inspector and save them as test fixtures.
- Do not silently infer an engine from a friendly app name. The operator chooses or confirms the core/format mapping.
- Treat User-Agent and other client-supplied headers as untrusted identification hints, never as authentication or authorization.

Regex matchers should be an advanced option with input validation and bounded/safe matching. Prefer exact, prefix or substring matching for ordinary cases. Header names must be validated; missing headers must not accidentally match.

#### Unknown clients and fallback

Support a configurable default policy for requests that match no custom client variant:

- use a chosen safe default response profile;
- return a configured block/error response where appropriate; or
- preserve the existing Remnawave fallback behavior.

There must be exactly one clearly identified catch-all/fallback behavior per response-routing scope. Never silently send an unknown client a template whose format is unverified. Show fallback selection and its impact in the preview.

#### Where the interface lives

This feature belongs to the existing **server-deployment Management TUI/CLI**, not to a new web dashboard.

- **Current transitional location:** `manage.sh` → `Routing & Protection` → `Client subscriptions`. The current TUI already has this submenu for client routing configuration and Remnawave template inspection. Add the Client Registry as a child screen there only if implementing before the broader navigation refactor.
- **Target location after the agreed navigation refactor:** `manage.sh` → `Remnawave` → `Subscriptions & Templates` → `Client applications & formats`. Client identification and Response Rule/template mapping belong with subscription delivery.
- Keep generated client routing policies, routing sources and Explain Route under `Routing & Protection` → `Client routing`. The two screens link to each other but remain separate domains.
- **CLI:** expose non-interactive counterparts through `manage.sh` command routes and the same stable action IDs. Example future grammar: `manage.sh remnawave clients list --json`, `... clients add --from-file <path>`, `... clients test-match --headers <path> --json`, `... clients preview`, `... clients apply --plan`. These are target examples, not currently implemented commands.
- There is no separate browser UI in this design. Do not introduce a web server, frontend framework, database or new management plane for this feature.

The TUI is a text wizard over the existing SSH terminal. It should ask for one field at a time, show valid choices for known compilers and formats, and accept arbitrary client display names and matcher strings. Advanced users may import/export a versioned YAML or JSON record; hand-editing the file should not be required for ordinary use.

#### Registry UI / operator flow

1. **List clients** — show name, variant count, detected signature, compiler/format, template, status and last verification.
2. **Add client** — enter any display name and optional vendor.
3. **Add variant** — e.g. Android / iOS / desktop / legacy; allow multiple variants.
4. **Detect client** — choose header, operator, value and case sensitivity; paste sample headers or import a captured request.
5. **Select runtime and format** — choose an existing compiler target; mark the mapping unverified until tested.
6. **Select delivery** — choose Remnawave response type/template, or a separately supported URL/ruleset delivery channel.
7. **Test match** — paste sample request headers and show every matching entry, the winning variant, rule order, collisions and fallback.
8. **Preview** — show the generated Response Rule, selected template, delivery format and representative output validation.
9. **Save as disabled draft** — creating or editing a client never mutates live Panel rules automatically.
10. **Apply / verify** — use the shared operation lifecycle, private backup, plan/confirmation, API write, read-back and delivery checks.

CRUD actions must have stable action IDs and identical domain workflows behind TUI and CLI. The menu must not make user-defined client names into executable identifiers.

#### Capability and compatibility states

Do not confuse "registered" with "supported". Track at least:

- `REGISTERED` — name and matchers saved;
- `MAPPED` — mapped to a known compiler/output format;
- `UNVERIFIED` — mapping exists but has no test evidence;
- `VERIFIED` — sample delivery and target validation passed for a declared version;
- `INCOMPATIBLE` — target or requested policy features cannot be represented;
- `DISABLED` — excluded from generated Response Rules.

The registry should distinguish operator-provided evidence from automated verification. A successful response-format test does not prove that the client correctly applies every routing feature.

## 8. Deployment lifecycle

The default deployment workflow is:

1. **Resolve** — load pinned source and policy revisions.
2. **Normalize** — produce deterministic canonical inputs.
3. **Compile** — generate target-specific candidate artifacts.
4. **Validate** — schemas, selectors, references, outbound tags, categories, target capabilities, conflicts and policy coverage.
5. **Plan** — calculate exact read/write scope, dependencies, affected nodes and expected effects.
6. **Stage** — store candidate artifacts and backups without changing the live target.
7. **Apply** — invoke target adapters through existing execution/action contracts.
8. **Verify** — read back state and run target-specific runtime probes.
9. **Commit** — mark the revision active only after required verification succeeds.
10. **Rollback / Reconcile** — restore last-known-good where safe, otherwise report partial state and stop for operator intervention.

### 8.1 Cross-target application

A Panel API, Xray runtime and nftables host cannot be treated as one atomic database transaction.

The orchestrator must therefore implement a saga-like workflow with per-target checkpoints:

- persist pre-state and backup evidence;
- apply one target at a time in dependency order;
- record each target result;
- verify read-back and runtime state;
- compensate successful earlier steps when a later step fails, where compensation is safe and supported;
- otherwise report an explicit PARTIAL state and offer a scoped recovery plan.

Never report global success if only a subset of targets was applied.

### 8.2 Required operation states

At minimum:

`DRAFT → RESOLVED → COMPILED → VALIDATED → PLANNED → STAGED → APPLYING → VERIFYING → ACTIVE`

Failure states:

- `REJECTED` — validation or policy failure; no live mutation.
- `FAILED` — operation failed with no known partial mutation.
- `PARTIAL` — some targets changed; compensation incomplete or unsafe.
- `ROLLING_BACK` / `ROLLED_BACK` — compensation in progress / completed.
- `DRIFTED` — actual runtime differs from desired revision.
- `UNKNOWN` — target state could not be established.

## 9. Runtime verification and inspector

The inspector must distinguish:

- configuration syntax;
- configuration semantics;
- API read-back;
- process/service health;
- listener reachability;
- end-to-end route behavior.

Minimum checks per target:

- **Client:** generated profile contains expected selectors/actions, target client format is valid, delivery channel is configured, and the correct template/Response Rule is selected.
- **Server Xray:** required inbound/outbound tags exist, candidate config passes native validation where available, runtime loaded the expected revision, and controlled egress probes match the policy.
- **Node / cascade:** expected Entry → Bridge → Exit path exists, both ends are configured, source-restricted connectivity is verified, and egress identity is checked from the final Exit.
- **Host:** nftables syntax and ownership are validated, expected rules are read back, IPv4/IPv6 scope is explicit, and essential control-plane/management paths remain reachable.

A process restart or `xray -test` alone is not end-to-end proof.

### 9.1 Explain Route

Provide an inspector query for a domain/IP and target context. The result should show:

- matching rules in evaluation order;
- winning rule and why it wins;
- source and revision of each selector;
- generated target rule;
- selected outbound/action;
- relevant dependencies;
- shadowed or conflicting rules;
- whether actual runtime matches desired state.

## 10. UI and CLI information architecture

Preserve the current agreed Management navigation. Do not create a giant flat menu or a new installer menu.

Under **Management → Routing & Protection**, organize screens around operator tasks:

1. Overview — health, active policy revision, source freshness and drift.
2. Profiles — profiles, topology bindings and revisions.
3. Sources — provider registry, pinning, preview, refresh and provenance.
4. Policy Studio — human-readable rules and target-specific capability feedback.
5. Inspector — Explain Route, conflicts, dependency checks and runtime evidence.
6. Deployment Center — plan, diff, approvals, apply and rollback.
7. Nodes / Runtime — desired vs actual state and reconciliation.
8. History — operations and per-target evidence, reusing the existing operation journal.

Existing actions remain accessible through stable action IDs. Navigation IDs, labels and menu positions are presentation, not action contracts.

Non-interactive command surface should follow the current management grammar, for example:

```bash
manage.sh routing status --json
manage.sh routing sources list --json
manage.sh routing sources refresh --plan
manage.sh routing profile show foreign-single
manage.sh routing inspect youtube.com --target client
manage.sh routing deploy --profile foreign-single --plan
manage.sh routing deploy --profile foreign-single --apply
manage.sh routing rollback --deployment <id> --plan
```

These are target command examples, not claims that the commands exist today.

## 11. Security and safety

- Use scoped Remnawave tokens per mutation/read purpose.
- Never put credentials into generated artifacts, logs, plans or provenance.
- Node agent transport, if introduced, must use per-node identity, mTLS or a rigorously verified pull protocol, replay protection and bounded desired-state scope.
- Validate source integrity, pin revisions and make trust policy visible.
- Keep host-wide firewall impact explicit and separate from Xray-only behavior.
- Require explicit operator approval for destructive or broad-scope changes.
- Ensure non-TTY runs never block waiting for input.
- Ownership evidence must be verified before touching resources not created by this project.
- Preserve last-known-good backups and provide recovery commands.

## 12. Phased implementation plan

### Phase 0 — Baseline and contracts

- Inventory current `lib/routing`, source/provider adapters, existing inspectors, management action registry and operation journal.
- Map existing code to the target architecture.
- Identify duplicate responsibilities and configuration sources of truth.
- Record actual behavior separately from target design.
- No broad file moves or rewrites.

### Phase 1 — Shared domain model

- Add typed policy/source/target models and schema version.
- Define deterministic normalization and stable fingerprints.
- Add source provenance and artifact manifest contracts.
- Add capability descriptors per compiler target.
- Keep current Client Whitelist and Guards as compatibility adapters.

### Phase 2 — Common validation and plan

- Normalize existing previews into a typed validation report.
- Build dependency graph and target-scoped plan/diff.
- Detect unknown outbound tags, missing categories, unsupported selectors, shadowing and unsafe catch-all order.
- Add JSON output for all relevant plan/validation workflows.

### Phase 3 — Deployment lifecycle

- Reuse the current operation lifecycle/journal and backup service.
- Add per-target stage/apply/read-back/verify checkpoints.
- Add explicit PARTIAL and DRIFTED states.
- Add safe compensation and rollback where supported.
- Test failure injection at every boundary.

### Phase 4 — Client routing targets

- Unify source data and generation for Xray JSON, Happ, Incy and explicitly supported external rule formats.
- Preserve separate delivery mechanisms and per-client capability constraints.
- Add route explanation against the exact generated artifact.

### Phase 5 — Server and host targets

- Integrate Xray Server Guard and nftables Guard through the same plan/deploy contract.
- Validate dependencies and impact scope before mutation.
- Add controlled egress and host-path probes.
- Keep host guard opt-in and separately approved.

### Phase 6 — Topology and node orchestration

- Model single-host and A → B cascade topologies.
- Represent bridge/exit dependencies and source-restricted connectivity.
- Evaluate a dedicated node agent only after confirming native Remnawave/Xray compatibility and the repository's operational need.
- Never introduce a second management plane when existing Remnawave APIs suffice.

### Phase 7 — UI / UX

- Add Overview, Profiles, Sources, Studio, Inspector and Deployment Center as task-oriented screens.
- Share workflows and action IDs between TUI and CLI.
- Add richer visual route graph only after the domain model and Explain Route are stable.

## 13. Acceptance criteria

The RCP is considered operationally mature only when:

- a policy revision compiles deterministically for every declared target;
- target capability mismatches are explicit and fail closed;
- all source and generated artifact revisions are traceable;
- preview and apply use identical resolved inputs;
- unchanged targets are not rewritten;
- a failed source update cannot replace last-known-good data;
- a failed target apply cannot be reported as global success;
- read-back verifies the applied revision;
- runtime probes verify representative real routes and egress;
- rollback and partial-state recovery are tested with fault injection;
- non-interactive CLI and interactive TUI invoke the same workflows;
- existing Extended+ behavior and current safety gates remain covered by regression tests.

## 14. Non-goals

- Replacing Remnawave as the VPN control panel.
- Building a general-purpose end-user VPN client.
- Rewriting every existing routing module before shared contracts exist.
- Treating all routing engines as if they have identical semantics.
- Automatic firewall mutation merely because a source list changed.
- Deploying a custom node agent before the desired-state and compatibility contract is proven.
