# Agent 13 — F-05 handoff and Runtime Acceptance preparation

**Workstream status: F-05 DESIGN COMPLETE — BLOCKED BY PANEL API.**  
**Runtime package: PREPARED — NOT RUN.**

## Branch and isolation

- Branch: `work/f05-panel-concurrency-remediation`
- Exact base: `f5050b581e42f21203e61eb5a40570ff156e379c` (Agent 11 final F-02 candidate audited independently by Agent 12)
- Current F-05 head at handoff: `11d81718f07d1d71dfc1b28e7626de6651d67556`
- F-02 audit branch was not modified; current F-02 head remained `f5050b581e42f21203e61eb5a40570ff156e379c`.
- Canonical Integration, main, PR #70 and PR #83 were not modified. No merge, force-push, reset, rebase or branch deletion was performed.
- No production VPS was accessed. No cloud VM/resource was provisioned.

## F-05 finding

Repository writer paths were inventoried in:
- `docs/07_repository_audit/F05_PANEL_WRITER_INVENTORY.md`
- `docs/02_architecture/F05_PANEL_CONCURRENCY_API_CONTRACT.md`

The configured Subscription Template API exposes ordinary GET list, GET by UUID and PATCH list operations. The checked-in transport does not capture an ETag/revision response value and does not send an update precondition. Available public Remnawave API documentation and Python SDK sources inspected for this work do not document CAS/conditional PATCH. This conclusion is bounded to accessible docs/SDK and checked-in client; exact deployed Panel version behavior is not live-verified.

Current client read-back and compensation compare saved before/after content but still have a GET-to-PATCH race. F-02 local filesystem locks coordinate only cooperating same-host callers sharing a lock root. They do not serialize browser administrators, other API clients or another host. Multi-template changes are separate PATCH requests; no all-or-nothing server transaction is documented.

No speculative `If-Match`, ETag, revision body field or endpoint parameters were added.

## Upstream API contract required

F-05 needs a server-side atomic conditional update:
1. GET returns an opaque strong revision or ETag.
2. PATCH requires that exact revision (documented If-Match or schema field).
3. Server atomically compares revision and applies update; stale request returns documented 412/409 with zero mutation.
4. Successful write returns a new revision.
5. Compensation is conditional on the operation after-revision.
6. Retry re-reads and replans after conflict; it never replays stale payload.
7. For multiple templates, Panel must provide an all-or-nothing batch/transaction API or return explicit durable partial outcomes. Per-resource CAS alone is not whole-operation atomicity.
8. Version/capability advertisement and legacy client migration rules must be documented.

Until that contract is published and verified against the exact Panel version, real F-05 remains blocked.

## Tests and CI evidence

Latest exact-head GitHub Actions Run #9089:
- Run ID: `51911084806`
- SHA: `11d81718f07d1d71dfc1b28e7626de6651d67556`
- Fast/static job `160496292024`: SUCCESS
- Integration/filesystem job `160496292226`: SUCCESS
- URL: https://github.com/brusvv/server-deployment/actions/runs/51911084806

Fast/static log explicitly showed:
- legacy mock two-client last-write-wins model executed;
- independent subprocess stale-read/last-write-wins race model executed;
- F-05 desired CAS contract mock ran 5 unittest cases and all passed: two-client stale revision rejection, fresh retry/replan, Recovery refusing an administrator revision, compensation requiring the operation after-revision, and per-resource CAS not implying multi-template atomicity;
- existing Client Whitelist API and lifecycle suites passed.

**These mocks are not proof that Remnawave Panel supports ETag, If-Match, revision CAS or atomic transactions.** No real Panel was contacted.

## Runtime Acceptance package

Files:
- `docs/05_quality/F05_PANEL_CONCURRENCY_AND_RUNTIME_ACCEPTANCE.md`
- `tests/runtime-acceptance/f05-ubuntu-24.04.sh`

Package requirements: disposable Ubuntu Server 24.04 amd64, Python 3.12, clean exact-SHA checkout, explicit temporary workspace under `/var/tmp/server-deployment-f05.*`, private evidence logs/checksums, Fast/static suite, Integration/filesystem suite, F-05 mock contract tests, Client Whitelist recovery/transaction tests, permission checks, explicit evidence retention and separately guarded `--cleanup`.

The harness refuses non-Ubuntu 24.04/Python 3.12/amd64 and any workspace outside the approved temporary prefix. It does not install services, mutate firewall rules or contact a live Panel. Cleanup is an explicit separate operation and checks resolved path/prefix/owner before removal.

`RUNTIME_ACCEPTANCE = NOT_RUN`. GitHub-hosted CI is not Runtime Acceptance. The user's VPS was not used and no VM was provisioned.

## Compatibility impact on F-02

No F-02 implementation code, tests, docs, manifest or branch refs were changed. The only shared-file edit on the F-05 branch is a clarifying docstring in `lib/routing/whitelist/api.py` stating that Panel PATCH is client-side compensation and not server-side CAS. F-02 branch still points to exact audited head.

## Agent 12 coordination

Agent 12 should continue the F-02 audit using its fixed target only. This F-05 handoff is a separate API/concurrency workstream and is not a request for Agent 12 to review or accept F-05. If Agent 12 rejects F-02, this F-05 branch remains based on the submitted candidate and must not be considered integration-ready until its base is reconciled under separate authorization.

## Outstanding work

- Obtain exact Panel version/build and official server contract from Panel maintainers.
- Confirm whether template ETag/revision CAS or a transactional batch endpoint exists for that exact version.
- If support is added upstream, implement capability negotiation, request/response revision plumbing, journal revision identity, 409/412 handling, CAS compensation/Recovery and real version-specific integration tests.
- If upstream does not support CAS, retain the explicit limitation or request an upstream implementation; do not disguise a local lease as server protection.
- Run the prepared package on a genuinely disposable Ubuntu Server 24.04 VM after explicit VM provisioning authorization.

**Final Agent 13 status: F-05 DESIGN COMPLETE — BLOCKED BY PANEL API. Runtime Acceptance: PREPARED — NOT RUN.**
