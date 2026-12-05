# Quality and validation

- [INSTALLER_VALIDATION_PLAN.md](INSTALLER_VALIDATION_PLAN.md) — test matrix for the four installation paths, CLI, backup and safety cases.
- [TEST_LIFECYCLE_AND_STATUS.md](TEST_LIFECYCLE_AND_STATUS.md) — canonical lifecycle, result and evidence labels.
- [TEST_CATALOG.md](TEST_CATALOG.md) — inventory of existing tests, CI grouping, gaps and update plan.
- [DEFECT_BACKLOG.md](DEFECT_BACKLOG.md) — centralized register of defects found during testing; fixes are grouped into batches and closed only after regression verification.\n- [INSTALLER_AUDIT_FINDINGS.md](INSTALLER_AUDIT_FINDINGS.md) — source-review findings AUD-01–AUD-14 and proposed Latest/Pinned/Custom dependency version policy.

Machine-readable test inventory: `tests/test-manifest.json`; it is checked against CI suite membership by `tests/validate-test-manifest.py`.
- [ACCEPTANCE_EVIDENCE_TEMPLATE.md](ACCEPTANCE_EVIDENCE_TEMPLATE.md) — template for recording a test run against an exact commit.

A green CI run proves only its automated scope. It does not prove live VPS installation, two-node routing or restore success.
