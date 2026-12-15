# Routing Control Plane Workstream

> Status: proposed workstream. See [target architecture](../../02_architecture/ROUTING_CONTROL_PLANE_TARGET.md).
> This document is a planning index, not an implementation status claim.

## Goal

Evolve the existing `lib/routing/` subsystem into one coherent Routing Control Plane for client routing, Xray server routing, node/cascade routing and host protection.

## Existing foundations to preserve

- Client Whitelist generation and lifecycle.
- DLC/source preparation and pinned source metadata.
- Domain source management and local overrides.
- Xray Server Guard.
- nftables RU Guard.
- Domain Route Inspector.
- Existing Remnawave API token boundaries.
- Management action catalog, execution path, operation journal, backup and ownership contracts.

Do not duplicate these systems. First map their responsibilities and contracts.

## External references

- [Geo Routing Server](https://github.com/xdeptu5/geo-routing-server) — sources, mirror, atomic publication and Remnawave integration.
- [Remnawave Routing Updater](https://github.com/3APA3A-3AHO3A/remnawave-routing-updater) — official API, Response Rules, client formats and geo validation.
- [Routing Node Agent](https://github.com/Rowolfs/routing-node-agent) — desired-state reconciliation and node runtime inventory.
- [RouteFlux](https://github.com/Alaxay8/routeflux) — transactional configuration generation, validation and rollback.
- [Sidegate](https://github.com/MeafQ/sidegate) — reusable rulesets, route explanation, monitoring and failover UX.
- [Remnawave Profile Editor UI](https://github.com/Xcode24/remnawave-profile-editor-ui) — visual editing ideas; validate implementation independently.

## Client ecosystem scope

Treat runtime/core, application, subscription format and routing-rule transport as separate dimensions.

Primary compiler targets (P0):

- **Mihomo YAML** — modern Clash-family clients: Clash Verge Rev, FlClash/FlClashX, Clash Meta for Android, Clash Mi, Koala Clash, Flowvy, Prizrak-Box, Rabbit Hole.
- **sing-box JSON** — sing-box, NekoBox, Karing, Throne, Husi, DeskBox and other clients based on sing-box.
- **Xray JSON** — Happ, INCY, V2rayTun, V2rayN and other Xray clients that accept a full JSON configuration.
- **Base64 share links** — broad URI-subscription compatibility, including clients such as Shadowrocket, V2Box and Streisand. This carries nodes, not a complete routing policy.

Additional explicit compatibility targets:

- **Stash YAML** — dedicated target, not silently mapped to Mihomo.
- **Legacy Clash YAML** — separate Remnawave response/template type `CLASH`; retain as a compatibility target for clients proven to require the old Clash format/core. Do not select based on the word “Clash” in an app name.
- **v2rayN custom routing JSON** — separate remote rules channel; not the Base64 subscription body.
- **V2Ray-style JSON** — optional legacy adapter only with a verified consumer.
- **Surge / Loon / Quantumult X / native Shadowrocket rules** — future app-specific adapters after verifying each syntax and remote-update mechanism.

The examples are not an exhaustive supported-client promise. Keep Remnawave `MIHOMO` and `CLASH` as separate response/template types: official Response Rules list both, and the official template catalog contains `Default Mihomo` and `Default Clash`. The default SRR config uses distinct Mihomo-client and Clash-core matchers. Add a versioned client capability registry: app, core, version, output format, Remnawave response type, template type, rule import channel, protocol support, remote ruleset support, DNS behavior and known limitations. App names and User-Agent strings are hints, not the canonical compiler target.

Official reference: [Remnawave client list](https://docs.rw/clients/), [Templates and core format families](https://docs.rw/learn-en/templates/).

## Where the interface will be implemented

This is a feature of the existing **Management TUI/CLI** in `server-deployment`, not a standalone web UI.

- Current transitional screen: `manage.sh` → `Routing & Protection` → `Client subscriptions` (already contains client rule configuration and Remnawave template inspection).
- Final navigation target: `manage.sh` → `Remnawave` → `Subscriptions & Templates` → `Client applications & formats`.
- Routing policies and generated domain/IP rules remain under `Routing & Protection` → `Client routing`.
- TUI is an interactive terminal wizard over SSH. CLI commands are non-interactive adapters over the same action/workflow contracts.
- No separate web frontend, web server, or second management plane is planned.

Client records should be persisted in an operator-managed registry under the configured state root (initial proposal: `$STATE_DIR/routing/clients/registry.yaml`), not mixed into generated artifacts or overwritten by project updates. The exact path and migration/backup ownership must be confirmed during Phase 0 before implementation. Built-in examples/defaults may live in the repository; operator-defined records remain host state.

## User-defined client names

Client application names must be administrator-managed data, not a closed enum in code.

The Client Registry must let an operator:

- enter any display name (including a private/custom app or fork);
- add separate Android/iOS/desktop/legacy variants;
- define request-header matchers such as User-Agent and x-device-os;
- map each variant to an existing compiler target and output format;
- select the corresponding Remnawave response type and template;
- test matching against sample headers, detect overlaps and preview rule ordering;
- keep a new client disabled until its mapping is verified;
- configure an explicit unknown-client fallback.

A new client that uses a known format (for example a custom app built on Mihomo or sing-box) must be registerable without writing code. A new proprietary output format still requires a compiler adapter and tests.

Keep compiler output and delivery channel separate: e.g. v2rayN custom routing JSON may be published as a remote rules URL while the subscription body remains XRAY_BASE64. A client may be registered as manual-only until its request signature is known; automatic per-client Response Rule selection requires a distinguishable request header or another verified delivery mechanism.

Important Remnawave behavior: Response Rules are ordered, stop at the first match, and support request-header conditions. Keep specific client variants above broad matchers and the catch-all fallback last. User-Agent is untrusted metadata, not authentication.

See the User-managed Client Registry section in the target architecture for the proposed record schema, states and workflow.

## Work phases

1. Baseline inventory and current/target mapping.
2. Typed domain model, source provenance and target capability contract.
3. Common validation, dependency graph, deployment plan and diff.
4. Unified target compilation for supported client formats.
5. Common staged apply/verify/rollback lifecycle for Panel, Xray and nftables.
6. Single-host and A → B topology modeling.
7. Task-oriented UI and Explain Route.
8. Optional node agent after a separate compatibility and security review.

## First implementation task

Perform a read-only audit of current code and tests. Produce:

- current routing component map;
- existing contracts and state files;
- ownership boundaries;
- API mutation points;
- source-of-truth map;
- current preview/apply/rollback behavior;
- gaps against Phase 0 and Phase 1;
- migration steps that retain current behavior.

No file moves, schema migrations, runtime changes or automatic deployment in this initial task.
