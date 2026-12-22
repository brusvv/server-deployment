# Quality and validation

- [INSTALLER_VALIDATION_PLAN.md](INSTALLER_VALIDATION_PLAN.md) — current profile matrix, automated checks, disposable-host scenarios and stop conditions.
- [INSTALLER_INTEGRATION_ACCEPTANCE_BACKLOG.md](INSTALLER_INTEGRATION_ACCEPTANCE_BACKLOG.md) — branch-specific acceptance gaps for fresh install, API authentication, Routing Protection, eGamesAPI, HAProxy, recovery and two-node routing.
- [TEST_LIFECYCLE_AND_STATUS.md](TEST_LIFECYCLE_AND_STATUS.md) — canonical lifecycle, result and evidence labels.
- [TEST_CATALOG.md](TEST_CATALOG.md) — inventory of existing tests, CI grouping, gaps and update plan.
- [DEFECT_BACKLOG.md](DEFECT_BACKLOG.md) — centralized register of defects found during testing; fixes are grouped into batches and closed only after regression verification.
- [INSTALLER_AUDIT_FINDINGS.md](INSTALLER_AUDIT_FINDINGS.md) — source-review findings and dependency version policy.
- [PR15_SOURCE_AUDIT.md](PR15_SOURCE_AUDIT.md) — disposition of the legacy PR #15 source files and overlapping feature clusters.
- The PR #15 source audit also records the UUID-bound Server Guard picker integration from PR #66 into the #67–#69 stack.
- [DISPOSABLE_VM_REHEARSAL.md](DISPOSABLE_VM_REHEARSAL.md) — isolated MTProxyL/HAProxy WEB rehearsal, fault injection, protocol acceptance and rollback procedure.
- [HAPROXY_MTPROXYL_ACCEPTANCE_PLAN.md](HAPROXY_MTPROXYL_ACCEPTANCE_PLAN.md) — detailed HAProxy/MTProxyL runtime and rollback acceptance.
- [SNI_CUTOVER_MANAGER_DESIGN.md](SNI_CUTOVER_MANAGER_DESIGN.md) — staged SNI :443 handover design, pinned MTProxyL shared-WEB topology, hard gates and rollback contract.
- [ACCEPTANCE_EVIDENCE_TEMPLATE.md](ACCEPTANCE_EVIDENCE_TEMPLATE.md) — template for recording a test run against an exact commit.

Machine-readable test inventory: `tests/test-manifest.json`; it is checked against CI suite membership by `tests/validate-test-manifest.py`.

A green CI run proves only its automated scope. It does not prove live VPS installation, two-node routing or application-level restore success.
