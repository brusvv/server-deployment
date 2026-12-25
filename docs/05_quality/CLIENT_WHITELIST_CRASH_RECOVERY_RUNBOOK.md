# Client Whitelist Crash Recovery Runbook

## Purpose and safety

This runbook covers recovery of an interrupted Client Whitelist APPLYING or DISABLING transaction. It is not a production Apply authorization and does not permit Restore Apply, Xray Guard, nftables, SSH, Nginx or service changes.

Recovery is serialized against cooperating Server Deployment lifecycle writers using the Client Whitelist state lock. The Action Registry exposes `routing.clientwhitelist.recover` (alias `client-recover-interrupted`) and binds confirmation to the lifecycle state SHA plus transaction ID. The alias is not yet surfaced in the interactive shell management menu. This is not a server-side Panel CAS: independent Panel administrators can still race a GET/compare/PATCH window.

## States

- APPLYING: an APPLY transaction has durable intent and may have applied zero, some or all Panel templates and sidecar.
- DISABLING: a DISABLE transaction has durable intent and may have restored zero, some or all resources.
- RECOVERY_REQUIRED: a prior recovery could not prove an unambiguous safe classification or completed compensation.

## Operator flow

1. Stop other Server Deployment Client Whitelist lifecycle commands.
2. Invoke the read-only recovery preview through the Client Whitelist Action Registry. Confirm transaction ID, operation, lifecycle state SHA, every template UUID/name/format, before/after SHA-256 classifications, sidecar PRESENT/ABSENT state and any diagnostic errors. Do not bypass the preview-bound ActionPlan.
3. If any target is THIRD or UNKNOWN, do not approve automated compensation. Preserve the journal and evidence; use a separately reviewed manual remediation plan.
4. For PREPARED/APPLYING/COMPENSATING transactions, if every target is BEFORE, AFTER, or BOTH (BOTH is permitted only when the exact recorded before/after images are identical), run the explicitly confirmed recovery operation. It compensates only exact AFTER values back to their recorded BEFORE values; BEFORE and BOTH are no-ops. Before writing DISABLE COMMIT_INTENT, the implementation performs a final complete read-back of every restored Panel template and the sidecar after sidecar restoration. For COMMIT_INTENT (APPLY or DISABLE), every Panel template and sidecar must classify as AFTER or BOTH; BOTH proves that the exact after-image is also the before-image. Recovery finalizes ACTIVE or OFF respectively without issuing PATCH. Any THIRD/UNKNOWN or drift blocks finalization.
5. Verify the terminal lifecycle status and archive receipt. A repeated read-only preview must report NOT_REQUIRED after successful terminalization; repeating recovery must not issue another Panel PATCH.
6. Retain the recovery backup, diagnostic evidence and terminal journal archive for audit. Terminal journals are stored under `<state-file>.transactions/<transaction-id>.json`; lifecycle state stores the archive path and SHA-256. Do not delete the journal archive or sidecar manually.

## Classification and transaction journal

BEFORE/AFTER require exact canonical managed-field payload fingerprints. BOTH means the complete before/after identity and fingerprint are identical; it is a no-op during compensation and is accepted for COMMIT_INTENT only because the exact after-image is also present. Sidecar classification includes file existence and canonical JSON payload fingerprint, not byte-for-byte equality: whitespace-only rewrites of the same JSON object remain semantically equivalent. Raw-byte provenance, hardlink rejection, and complete owner/mode/fsync/atomic-replace fault-injection coverage are not yet proven and remain F-02 blockers. Every Panel PATCH/compensation and sidecar publish/restore boundary has a durable intent event, followed by a verified event only after read-back. The lifecycle state writer fsyncs the temporary file, atomically replaces the state and fsyncs the containing directory. Sidecar removal compensation now fsyncs its parent directory. Read errors, malformed journal/sidecar, missing resources, identity mismatch and any third-party payload are UNKNOWN/THIRD and block all automatic writes.

## Expected results

- Successful APPLY compensation from OFF returns to OFF only after full read-back of all before-images.
- Successful APPLY update compensation returns to its prior ACTIVE checkpoint only after full read-back of the prior managed images.
- Successful DISABLE compensation returns to prior ACTIVE state only after full read-back of every managed image.
- Any ambiguous result remains RECOVERY_REQUIRED with durable evidence. A late Panel edit discovered during the final DISABLE inventory blocks COMMIT_INTENT; compensation preserves the third-party value rather than writing OFF.
- Repeating successful recovery is a no-op and must not issue another Panel PATCH. Terminal COMMITTED/ROLLED_BACK journal content is archived and retained.

## F-05

Do not claim atomic Panel CAS. The current official API reference lists Subscription Template GET and PATCH operations, but the reviewed public contract does not establish an If-Match/ETag/revision precondition or server-side transaction lock. Independent external writers may race between the recovery preflight GET and compensating PATCH. F-05 remains OPEN until a pinned supported Panel build and server-side behavior prove a conditional update or server-enforced lock.
