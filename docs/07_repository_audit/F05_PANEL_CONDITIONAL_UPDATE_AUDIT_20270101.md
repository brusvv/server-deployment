# F-05 — Remnawave Panel Conditional Update Capability Audit

- Date: 2027-01-01
- Repository: `brusvv/server-deployment`
- Audited branch: `work/vps2-extendedplus-final-audit-20261229`
- Source HEAD: `88902477a7cb2bd4a901804aa2cead2bbcbe6aa1`
- Finding: **OPEN — no verified server-side conditional update / CAS contract**
- Production mutation: **NOT PERFORMED**
- Live Panel concurrency probe: **NOT_RUN**

## 1. Executive conclusion

F-05 remains OPEN. The current Client Whitelist implementation has strong local
serialization and durable compensation, but its Remnawave Subscription Template
write remains an ordinary `PATCH /api/subscription-templates` followed by a
GET/read-back. The repository's API transport has no request-header extension
for passing an ETag precondition, and the checked public Remnawave API material
does not document an ETag, `If-Match`, revision token or equivalent conditional
update contract for Subscription Templates.

This audit does **not** prove that no private/undocumented server mechanism
exists. It establishes that Server Deployment cannot safely claim or use a
server-side CAS contract from the public, versioned evidence checked here.
Do not implement speculative headers, body fields or retry logic.

## 2. Repository evidence

### 2.1 Client Whitelist write path

At source HEAD `88902477a7cb2bd4a901804aa2cead2bbcbe6aa1`:

- `lib/routing/whitelist/api.py` documents in its module docstring that Panel
  PATCH is not a server-side transaction or compare-and-swap.
- In `_apply_plan`, each template operation persists `PATCH_INTENT`, sends
  `PATCH` to `TEMPLATE_LIST_PATH` with `{uuid, ...after_payload}`, then
  performs `GET` read-back and compares the managed fields.
- This is detection/compensation after the write, not a precondition enforced
  atomically by the Panel.

### 2.2 Shared API transport

- `lib/remnawave_api.py:309-326`: `api_call(panel, method, path, body)`
  builds the standard auth/content headers internally. Its public call shape
  has no request-header argument.
- `dispatch_api_call` forwards only panel, method, path and optional body.
- Therefore the current supported transport cannot pass `If-Match` or another
  per-request concurrency precondition without an explicit transport change.

This is a client implementation fact. Adding a custom header locally would
still not establish that the Panel validates it or rejects stale updates.

### 2.3 Local lock scope

The Client Whitelist lifecycle directory-inode lease serializes supported
local writers that use the canonical lifecycle API and service identity. It
does not serialize:
- Panel UI edits;
- other API clients or integrations;
- another Server Deployment instance using a separate host;
- legacy binaries or scripts bypassing the lifecycle API.

A local lease cannot close a remote GET/PATCH race against those actors.

## 3. Public upstream evidence checked

1. Remnawave API reference lists `GET /api/subscription-templates`,
   `PATCH /api/subscription-templates`, `GET /api/subscription-templates/{uuid}`
   and related CRUD operations. The checked reference does not document
   conditional request headers or revision preconditions:
   https://docs.rw/api/
2. Remnawave Python SDK controller declares the Subscription Template update
   as a PATCH with an `UpdateTemplateRequestDto` body. The checked controller
   interface does not expose a conditional-update parameter:
   https://github.com/remnawave/python-sdk/blob/production/remnawave/controllers/subscriptions_template.py
3. The SDK repository is archived/read-only, so it is supporting evidence for
   the published client contract, not proof of the behavior of every current
   Panel release.

No live production Panel request was made. No production object was read or
modified for this audit.

## 4. Correct safety claim today

The implementation may claim:

- local supported-writer serialization within one canonical lifecycle state
  path and service UID;
- durable intent/backup before remote mutation;
- post-PATCH read-back;
- explicit recovery when the result is ambiguous;
- compensation only when the observed state matches the exact expected
  transaction image;
- refusal to overwrite third-party values observed during recovery.

It must not claim:

- atomic compare-and-swap at the Panel;
- prevention of a concurrent Panel UI/API writer changing a template between
  the final GET and PATCH;
- protection against remote third-party updates by the local directory lease.

F-05 is a separate residual risk from the closed local Sidecar terminal-state
race (F-02).

## 5. Required closure evidence

F-05 can close only through one of these paths:

### Path A — upstream conditional update contract

Obtain version-specific official evidence that the supported Panel version
implements a server-enforced conditional update for Subscription Templates.
The contract must define:
- how a version/ETag is obtained;
- which exact header/body field carries the precondition;
- atomic server comparison and update semantics;
- the stale-write response (for example 412/409);
- behavior for missing/invalid preconditions;
- compatibility across every Panel version the installer supports.

Then add an isolated contract test and a live disposable-Panel test that:
1. reads template version V1;
2. changes the template through an independent actor to V2;
3. submits an update conditioned on V1;
4. proves the Panel rejects it without changing V2;
5. repeats with current V2 and proves the intended update succeeds.

Do not infer this from a successful PATCH or a GET/read-back.

### Path B — upstream confirms no conditional update

If the supported Panel API has no server-side CAS, retain F-05 OPEN and
document the residual remote-writer race. Define the supported operational
trust model (single writer / maintenance window / external change freeze),
and ensure the installer/UI communicates that Panel-side concurrent edits are
not protected. Do not disguise GET/PATCH as CAS.

## 6. Next bounded action

Request or inspect the OpenAPI schema and implementation for the exact
disposable Panel version used by Extended+ acceptance. Do not use production
credentials or perform a production mutation. If no server-enforced
precondition exists, stop feature work on speculative CAS and carry the
limitation as an explicit MUP risk/operational requirement.

## 7. Verdict

| Item | Status |
|---|---|
| Local supported-writer serialization | PASS within declared trust model |
| Durable transaction journal and compensation | PASS in source/CI scope |
| Panel GET/PATCH sequence | Implemented |
| Server-enforced conditional update | NOT_VERIFIED |
| Live race test against disposable Panel | NOT_RUN |
| F-05 | **OPEN** |
| Production mutation | NOT_PERFORMED |
