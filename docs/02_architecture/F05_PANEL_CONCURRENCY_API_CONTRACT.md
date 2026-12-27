# F-05 — Remnawave Panel concurrency capability and required upstream contract

**Status: DESIGN COMPLETE — BLOCKED BY PANEL API CONTRACT VERIFICATION**

**Audit isolation:** this document is maintained only on `work/f05-panel-concurrency-remediation`. The F-02 audit branch is not changed.

## Executive finding

The repository's production transport currently sends authenticated JSON requests with the ordinary method/path/body. For Subscription Templates, the configured API permissions and client calls are GET /api/subscription-templates, GET /api/subscription-templates/{uuid}, and PATCH /api/subscription-templates.

The checked-in client does not collect ETag or revision response metadata and does not send If-Match or another documented update precondition. The public Remnawave API reference and Python SDK source inspected for this work likewise expose ordinary GET/PATCH controller operations; neither source documents a template revision CAS or conditional PATCH contract. This is a bounded finding about accessible documentation/SDK and this repository's configured Panel API contract, not proof that every deployed Panel version lacks undocumented behavior.

**Conclusion:** F-05 is not solved by the F-02 local filesystem lease. The lease serializes cooperating processes which share the same local resource identity only. It cannot serialize a browser administrator, another API client, a different host, or a second deployment that does not share the lease.

No unsupported headers, fields or endpoint parameters are sent by this workstream.

## 1. Writer inventory

| Writer path | Panel read | Panel write | Notes / race surface |
|---|---|---|---|
| Discovery / preview | GET list; GET each selected template | none | A preview is an observation, not a reservation. |
| Generic Client Whitelist APPLY | GET current template immediately before each operation | PATCH list endpoint with UUID + selected payload fields; GET read-back | Each template update is a separate request. A third party can update between GET and PATCH. |
| Client Whitelist UPDATE | Same path as APPLY after rebuilding current plan | Same PATCH | Multiple templates are not one server transaction. |
| Generic rollback | GET current, compare with before/after image | Conditional-at-client-level compensating PATCH; GET read-back | An operator can still modify after compare and before PATCH. |
| Lifecycle APPLY | discovery/GET payload for all targets, plus read-backs | repeated PATCH calls, one per changed target | Local lease protects only same-state cooperating writers. |
| Lifecycle UPDATE | re-read/prepare full target set, subscription settings read | repeated template PATCH calls | Existing local transaction/journal is not a Panel-side transaction. |
| DISABLE | GET before-images and live state | repeated restore PATCH calls; GET verification | Compensation has the same remote race between comparison and PATCH. |
| Recovery | GET all target states and compare journal before/after | repeated compensation PATCH calls; GET verification | Must retain unknown/conflicting state; cannot prevent a competing remote write after GET. |
| Recovery compensation | GET current value and verify recorded image | PATCH recorded before-image; GET read-back | Client-side image comparison is not atomic CAS. |
| Reconcile | GET current template and Sidecar snapshot | no template PATCH in reconciliation commit path | Updates local lifecycle checkpoint/backup only; the next writer still has a remote race. |
| Action Registry | lifecycle preview and apply/recovery functions | indirect via lifecycle functions | No independent Panel endpoint or transaction. |
| Compatibility API | discovery/preview/action dispatch | indirect via Action Registry/lifecycle | Must not bypass the same writer path. |
| CLI | calls preview/apply/disable/recovery | indirect via above paths | CLI process-local confirmation does not reserve a Panel revision. |
| Scheduled/non-interactive operations | same action/lifecycle entry points when invoked | indirect via same PATCH path | A different host/runner does not share the local filesystem lease. |
| Subscription Settings guard | GET subscription settings | PATCH subscription settings | Separate resource and endpoint; not a template CAS. |

Primary call sites:
- lib/routing/whitelist/api.py: _template_inventory, _get_template, _apply_operations, _rollback
- lib/routing/client_whitelist_lifecycle.py: enable_or_update, disable, recover_interrupted_lifecycle, _recovery_inventory, reconcile_managed_state
- lib/routing/client_whitelist_actions.py action registrations and dispatchers
- lib/remnawave_api.py: api_call / http_json

## 2. What is verified and what is not

Verified from checked-in implementation:
- API method/path allowlist lists GET and PATCH for Subscription Templates.
- Transport constructs a standard request from URL, method, bearer Authorization and ordinary content headers.
- There is no captured response ETag/revision exposed to the caller.
- There is no conditional request header or revision field in the current template PATCH payload.
- Existing mocks model ordinary GET/PATCH and post-write GET/read-back only.

Not verified:
- Whether a specific deployed Panel build emits ETag or a revision value not described in the accessible docs.
- Whether undocumented conditional headers/fields exist in a particular Panel release.
- Whether the server performs hidden compare-and-swap or serializable transactions.
- Whether other endpoints have independent server-side conditions.

Public references inspected:
- https://docs.rw/api/ — Subscription Template Controller lists GET list, GET by UUID and PATCH update.
- https://github.com/remnawave/python-sdk/blob/production/remnawave/controllers/subscriptions_template.py — controller methods expose ordinary GET/PATCH operations.

These sources do not document conditional update support. They are not a guarantee about all server releases.

## 3. Current defensive behavior and residual race

The current client already has valuable conflict detection:
1. Read the current template.
2. Compare relevant fields against the operation's saved before-image or after-image.
3. Refuse compensation when a third-party value is observed.
4. Read back after PATCH and check the written fields.
5. Keep Recovery Required when state is ambiguous.

This does not make the sequence atomic. Interleaving remains possible:

- Client A GETs revision/content V1.
- Client B GETs V1.
- Client A PATCHes A(V1) and receives success.
- Client B PATCHes B(V1) and the server accepts it because no server precondition is known.
- Both clients may have successful HTTP responses; the later full/field update can overwrite the earlier change.
- A subsequent GET only observes the last committed state; it cannot retroactively reject B's stale PATCH.

A second race exists in compensation:
- the compensator GETs and sees the operation after-image;
- an administrator commits a new value;
- the compensator PATCHes the old before-image and overwrites that administrator value.

Read-back detects some interleavings but cannot close the GET/PATCH gap.

## 4. Required upstream API contract

F-05 can be closed only after the Panel team exposes and documents a genuine server-side compare-and-swap primitive. Preferred contract:

### Option A — ETag / If-Match

GET response for one template:

```http
GET /api/subscription-templates/{uuid}
Authorization: Bearer <token>
```

```http
HTTP/1.1 200 OK
ETag: "template-revision-42"
Content-Type: application/json
```

Conditional update:

```http
PATCH /api/subscription-templates
Authorization: Bearer <token>
If-Match: "template-revision-42"
Content-Type: application/json
```

A stale precondition must return a documented conflict response (preferably 412 Precondition Failed; 409 Conflict is acceptable only if precisely documented) and must not mutate the template.

Successful mutation must atomically compare the current server revision to If-Match, apply the payload, advance revision and return the new ETag.

### Option B — explicit revision CAS

If ETag is unsuitable, GET returns a documented opaque revision token. PATCH requires that exact token in a schema-defined field/header and atomically compares it before applying the update. Stale revision must return a documented conflict and must make zero changes.

### Multi-resource consistency

Client Whitelist changes multiple template UUIDs. Per-resource CAS prevents stale writes per template but does not make the entire five-resource transaction atomic. The Panel must additionally offer one of:
1. a batch endpoint with an all-or-nothing transaction and a revision for every resource; or
2. a transaction API: begin with a stable snapshot, submit multiple writes against that snapshot, commit atomically, or abort with no partial changes.

Without a multi-resource primitive, the client can safely detect partial/conflicted progress and enter Recovery Required, but it cannot honestly promise an atomic all-template update against concurrent external writers.

### Required response semantics

- A stale revision must be rejected before any mutation.
- No silent last-write-wins behavior for a conditional request.
- A timeout after commit must be reconcilable using transaction/request ID or returned revision.
- Retries must be idempotent and must re-read after 409/412; never replay a stale PATCH blindly.
- Compensation must also be conditional on the revision produced by the operation, not merely a content GET.
- Bulk commit must be all-or-nothing or return a durable transaction state and per-resource outcomes.
- The API must state whether GET returns a strongly consistent revision or a potentially stale replica value.

### Compatibility / migration

- Additive response revision metadata can be introduced first.
- Conditional PATCH must be opt-in only after the Panel server advertises support (versioned capability document or endpoint capability response).
- Clients must not send precondition headers to older Panel versions.
- Server must retain normal PATCH semantics for explicitly legacy clients during migration, but the F-05 client must remain fail-closed when protection is required and the server lacks CAS.
- A feature capability should identify exact support for template-level CAS and optional batch transaction semantics.
- Existing Panel installations without the capability remain in legacy best-effort mode only when an operator explicitly allows it.

## 5. Client behavior once server support exists

After an upstream contract and live integration test are available:
1. GET captures both content and opaque server revision.
2. Journal records the before revision and after revision.
3. PATCH transmits the exact before revision.
4. 409/412 becomes a first-class conflict, never a generic retry.
5. Retry re-reads current state, re-plans and requires a fresh confirmation/fingerprint.
6. Compensation sends CAS against the operation's after revision.
7. Recovery never overwrites a revision different from the journal's known revision.
8. For multiple templates, use a server transaction or explicitly record partial per-template outcomes and remain RECOVERY_REQUIRED on conflict.

## 6. Test requirements

A contract-accurate mock may validate client behavior but is not evidence that the actual Panel supports the contract.

Required model tests:
- Two independent clients read the same initial revision.
- Client A conditional PATCH with revision R1 succeeds and returns R2.
- Client B conditional PATCH with stale R1 receives 409/412 and its payload is not applied.
- Retry performs a fresh GET and creates a new plan; it never replays B's stale body.
- Recovery sees an independent administrator revision and refuses to overwrite it.
- Compensation with a stale after-revision is rejected.
- A multi-template batch either commits every resource atomically or leaves no changes; if only per-resource CAS is supported, partial success must be represented explicitly and Recovery Required preserved.
- Timeout after a successful server commit is reconciled by transaction ID/revision without duplicate mutation.

## 7. Decision

Current status: **DESIGN COMPLETE — BLOCKED BY PANEL API**.

No speculative If-Match, ETag, revision body field or endpoint was added to the running client. The next implementation step depends on the Panel team publishing and verifying a capability/contract.
