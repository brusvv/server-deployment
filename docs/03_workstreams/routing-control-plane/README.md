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
