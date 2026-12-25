# Client Whitelist Crash Recovery Runbook

## Safety

Do not rerun enable/update/disable while lifecycle status is APPLYING, DISABLING or RECOVERY_REQUIRED. Do not edit lifecycle state, journal or sidecar manually. Do not delete recovery backups. No recovery command may be executed against production unless the operator has independently verified target Panel and exact installation state.

## Inspect

1. Read lifecycle status and operation UUID.
2. Preserve copies and SHA-256 of lifecycle state, referenced journal, backup and sidecar.
3. Run recovery preview (read-only) against the exact configured Panel.
4. Confirm that every selected template UUID/type/name was independently read and that each managed field fingerprint maps to journal before/after.
5. Confirm sidecar path, PRESENT/ABSENT state, raw-byte fingerprint, mode and owner.

## Classifications

- BEFORE: exact transaction before-image.
- AFTER: exact transaction after-image.
- THIRD: neither expected image; possible independent operator edit.
- UNKNOWN: Panel unavailable, malformed response, missing required evidence, corrupt journal, unreadable or symlink sidecar.

Any THIRD or UNKNOWN means stop. Preserve resources and evidence; status remains RECOVERY_REQUIRED. Do not manually force ACTIVE/OFF.

## Operator reconciliation

Only an explicit preview-bound recovery plan may select a direction. The confirmation must include operation UUID and evidence digest. Recovery may compensate only a resource whose live fingerprint still equals the transaction after-image. A before-image is already reconciled. A third/unknown image is never overwritten.

After each mutation, read back the exact target and durably record the step. At completion, read back all templates and sidecar again before allowing ACTIVE/OFF. Keep journal, backup and evidence until a separately reviewed retention policy permits archival.

## Legacy interrupted state

If APPLYING/DISABLING predates the durable journal, do not auto-recover. Collect read-only current-state evidence and use a separately reviewed operator decision. A backup alone is not proof of which PATCH calls committed.

## Concurrency limitation

Panel GET→compare→PATCH is not atomic unless the deployed Panel exposes a verified conditional update mechanism. Local locks protect cooperating Server Deployment processes only. Independent Panel edits can race; any detected drift blocks recovery. F-05 remains open until Panel-side CAS/lock is proven.
