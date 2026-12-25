# Client Whitelist Crash Recovery Runbook

## Purpose and safety

This runbook covers recovery of an interrupted Client Whitelist APPLYING or DISABLING transaction. It is not a production Apply authorization and does not permit Restore Apply, Xray Guard, nftables, SSH, Nginx or service changes.

Recovery is serialized against cooperating Server Deployment lifecycle writers using the Client Whitelist state lock. It is not a server-side Panel CAS: independent Panel administrators can still race a GET/compare/PATCH window.

## States

- APPLYING: an APPLY transaction has durable intent and may have applied zero, some or all Panel templates and sidecar.
- DISABLING: a DISABLE transaction has durable intent and may have restored zero, some or all resources.
- RECOVERY_REQUIRED: a prior recovery could not prove an unambiguous safe classification or completed compensation.

## Operator flow

1. Stop other Server Deployment Client Whitelist lifecycle commands.
2. Run the new read-only recovery preview command first (when provided by the release containing this contract). Confirm transaction ID, operation, every template UUID/name/format, before/after SHA-256 classifications, sidecar existence/hash and any diagnostic errors.
3. If any target is THIRD or UNKNOWN, do not approve automated compensation. Preserve the journal and evidence; use a separately reviewed manual remediation plan.
4. For PREPARED/COMPENSATING transactions, if every target is BEFORE or AFTER, run the explicitly confirmed recovery operation. It compensates only exact AFTER values back to their recorded BEFORE values. DISABLE in COMMIT_INTENT is a distinct terminal case: every Panel template and sidecar must still classify as AFTER (the fully restored baseline); recovery then finalizes OFF without issuing PATCH. Any drift blocks finalization.
5. Run recovery again. The second pass must be idempotent and report all resources BEFORE, with the previous lifecycle checkpoint restored.
6. Retain the recovery backup and evidence for audit. Do not delete the journal or sidecar manually.

## Classification

BEFORE/AFTER require exact canonical managed-field payload fingerprints. Sidecar classification includes both file-existence and payload fingerprint. Read errors, malformed journal/sidecar, missing resources, identity mismatch and any third-party payload are UNKNOWN/THIRD and block all automatic writes.

## Expected results

- Successful APPLY compensation from OFF returns to OFF only after full read-back of all before-images.
- Successful APPLY update compensation returns to its prior ACTIVE checkpoint only after full read-back of the prior managed images.
- Successful DISABLE compensation returns to prior ACTIVE state only after full read-back of every managed image.
- Any ambiguous result remains RECOVERY_REQUIRED with durable evidence.
- Repeating successful recovery is a no-op and must not issue another Panel PATCH.

## F-05

Do not claim atomic Panel CAS. The current public API contract documented for Subscription Templates uses GET and PATCH but no confirmed If-Match/ETag/revision precondition. Independent external writers may race between the recovery preflight GET and compensating PATCH. This risk remains open until the pinned Panel API provides a server-enforced conditional update or a server-side lock/transaction contract.
