# Audit plan

Target branch: `feature/mtproxyl-haproxy-nginx-inspector`

This document tracks the full audit and refactoring plan. Preliminary findings must be validated against the current branch before implementation.

## P0 — Safety and correctness
- [ ] Audit every destructive operation and owned resource: paths, systemd units, Docker containers/projects/volumes/images, firewall rules, users, and credentials.
- [ ] Split uninstall into isolated operations for Server Deployment, MTProxyL/Telemt, HAProxy integration, WARP, and Remnawave.
- [ ] Canonicalize and allowlist deletion paths; reject root/system/parent/overlapping paths, unsafe symlinks, and unexpected mount points.
- [ ] Abort deletion if a managed service cannot be stopped.
- [ ] Detect shared Docker resources before deleting images, volumes, or containers.
- [ ] Verify PROXY Protocol across HAProxy sender, Xray receiver, and observed source-IP preservation; operator flags alone are not proof.
- [ ] Add regression tests for all above failure modes and preservation of unrelated Remnawave resources.

## P1 — Architecture
- [ ] Map every module, dependency, subprocess, config read/write, and privileged side effect.
- [ ] Define shared inspector result contracts and desired/observed/verified state.
- [ ] Keep inspectors read-only and renderers side-effect-free.
- [ ] Implement transactional config apply: backup, render, validate, permission/ownership checks, atomic replace, reload, health verification, rollback.
- [ ] Separate MTProxyL release discovery, verification, and installation.
- [ ] Consolidate duplicated system/port/service probes without creating a god object.
- [ ] Complete ingress cutover orchestration with preconditions, confirmation, health checks, and rollback.

## P2 — Maintainability and optimization
- [ ] Identify duplicated Bash/Python logic; move complex parsing, validation, path handling, and transaction logic into tested Python where appropriate.
- [ ] Keep Bash as thin system orchestration and CLI entrypoints.
- [ ] Model supported scenarios and prerequisites explicitly instead of accumulating independent flags.
- [ ] Reuse a runtime snapshot during each diagnostic operation.
- [ ] Cache release metadata with bounded freshness while retaining install-time integrity checks.
- [ ] Measure installer/inspector timings and profile before optimizing CPU, memory, or I/O.

## P3 — Real-world acceptance
- [ ] Test on a disposable VPS matching supported OS/runtime.
- [ ] Verify TLS, SNI, VLESS/REALITY, XHTTP where applicable, MTProto, WEB/Selfmask, and ACME.
- [ ] Verify PROXY Protocol source-IP preservation end-to-end.
- [ ] Test port conflicts and interactions with existing Nginx, Xray, Docker, and systemd services.
- [ ] Inject failures at every cutover stage and prove rollback.
- [ ] Test fresh install, rerun/idempotency, upgrade, partial recovery, enable/disable, and uninstall.
- [ ] Publish a compatibility matrix for MTProxyL releases and topology variants.

## Target responsibility boundaries
- **Core:** config, state, structured results, logging, errors, transactions.
- **Providers:** Remnawave, MTProxyL, Telemt, eGamesAPI.
- **Inspectors:** read-only systemd, Docker, ports, HAProxy, Xray, network, filesystem observations.
- **Renderers:** deterministic candidate configs; no activation.
- **Lifecycle:** install/enable/disable/uninstall/upgrade/rollback for owned resources.
- **Orchestration:** ordered workflows, bootstrap, ingress cutover.

Invariant: inspectors do not mutate; renderers do not activate; lifecycle only changes resources it owns; orchestrators coordinate and verify.

## Required deliverables
- [ ] Repository inventory and dependency graph.
- [ ] Side-effect/resource-ownership matrix.
- [ ] Config/state source-of-truth map.
- [ ] Findings register with severity, file/function/test evidence, impact, and remediation.
- [ ] Duplication/complexity review and measured performance hotspots.
- [ ] Test coverage map: unit, static, PTY, filesystem, mocked acceptance, real VPS.
- [ ] File/function-level refactoring backlog with acceptance criteria.
- [ ] Final scorecard for architecture, security, reliability, maintainability, performance, testability, and production readiness.

## Definition of done
High/critical findings have documented dispositions; destructive operations are ownership-scoped; failures do not leave unsafe partial state; rollback is verified; inspector output distinguishes facts from assertions; supported topologies pass automated and real-VPS acceptance; performance claims are measured.

## Execution rules
1. Audit before broad refactoring.
2. Use small reviewable commits on this branch.
3. Preserve behavior unless a finding justifies a deliberate change.
4. Add regression tests with correctness/security fixes.
5. Never run destructive tests against production or a live user VPS.
6. CI is necessary but not sufficient for production readiness.
7. Record assumptions and unresolved questions explicitly.
