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
4. For PREPARED/APPLYING/COMPENSATING transactions, if every target is BEFORE, AFTER or BOTH, run the explicitly confirmed recovery operation. It compensates only exact AFTER values back to their recorded BEFORE values. For COMMIT_INTENT (APPLY or DISABLE), every Panel template and sidecar must still classify as AFTER or BOTH; recovery finalizes ACTIVE or OFF respectively without issuing PATCH. Any drift blocks finalization.
5. Run recovery again. The second pass must be idempotent and report all resources BEFORE, with the previous lifecycle checkpoint restored.
6. Retain the recovery backup, diagnostic evidence and terminal journal archive for audit. Terminal journals are stored under `<state-file>.transactions/<transaction-id>.json`; lifecycle state stores the archive path and SHA-256. Do not delete the journal archive or sidecar manually.

## Classification and transaction journal

BEFORE/AFTER require exact canonical managed-field payload fingerprints. BOTH means the transaction before- and after-images are byte/semantically identical and is a no-op classification accepted for commit-intent checks. Sidecar classification includes file existence and canonical JSON payload fingerprint (not raw-byte equality; formatting-only changes are currently semantically equivalent, and exact raw-byte provenance remains a blocking F-02 item). Sidecar reads reject symlinks, hardlinks, non-regular files, wrong owner, wrong mode and non-private/non-operator-owned parent directories. Every Panel PATCH/compensation and sidecar publish/restore boundary has a durable intent event, followed by a verified event only after read-back. The lifecycle state writer fsyncs the temporary file, atomically replaces the state and fsyncs the containing directory. Sidecar removal compensation now fsyncs its parent directory. Read errors, malformed journal/sidecar, missing resources, identity mismatch and any third-party payload are UNKNOWN/THIRD and block all automatic writes. A corrupt journal is preserved byte-for-byte; recovery writes only an adjacent create-only diagnostic and does not rewrite the corrupted lifecycle state.

## Expected results

- Successful APPLY compensation from OFF returns to OFF only after full read-back of all before-images.
- Successful APPLY update compensation returns to its prior ACTIVE checkpoint only after full read-back of the prior managed images.
- Successful DISABLE compensation returns to prior ACTIVE state only after full read-back of every managed image.
- Any ambiguous result remains RECOVERY_REQUIRED with durable evidence.
- Repeating successful recovery is a no-op and must not issue another Panel PATCH. Terminal COMMITTED/ROLLED_BACK journal content is archived and retained.

## F-05

Do not claim atomic Panel CAS. The current public API contract documented for Subscription Templates uses GET and PATCH but no confirmed If-Match/ETag/revision precondition. Independent external writers may race between the recovery preflight GET and compensating PATCH. This risk remains open until the pinned Panel API provides a server-enforced conditional update or a server-side lock/transaction contract.
