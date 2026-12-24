# Extended+ Runtime Rollback Runbook

## Purpose and safety boundary

This runbook applies to an already installed single-server Extended+ deployment.
It defines rollback gates; it does not execute rollback. Every rollback is a
state mutation and requires separate owner approval. Do not run a generic
"restore all" operation.

Do not rerun installation. Preserve the existing public Xray listener on
`*:443`. Do not delete `/etc/nftables.d/ru.zone`. Do not run
`nft flush ruleset`, `docker compose down`, volume cleanup, broad filesystem
restore, UFW changes, SSH changes or reboot as an ad-hoc rollback.

## Mandatory gates before any rollback

1. Preserve the pre-Apply read-only evidence bundle and verify its
   `SHA256SUMS`.
2. Read the current component state and exact transaction journal.
3. Record the current live target fingerprints.
4. Identify the exact journaled before-image and after-image.
5. Verify the manager still owns the target resource.
6. Verify all required backups are regular non-symlink files and hash correctly.
7. For nftables/host networking, verify an independent provider console or
   out-of-band recovery path.
8. Obtain separate owner approval for the specific component and target state.

If live bytes or state differ from all accepted journaled before/after images,
stop and mark `RECOVERY_REQUIRED`. Do not overwrite operator or third-party
changes.

## Client Whitelist

The artifact and provenance sidecar are one logical resource pair.

Before recovery, capture both live SHA-256 values, transaction phase, and
backup fingerprints. The pair may be compensated only when both current
members equal journal-permitted before/after images and both required
before-images are verified before the first write. If either member has a
third-party digest, stop before changing either member.

Use only the Client Whitelist lifecycle's transaction-owned CAS recovery
entrypoint. Do not manually copy, move, unlink or rewrite the artifact or
sidecar, and do not PATCH Panel templates ad hoc.

The public operator interface is centered on prepare/preview/apply and
lifecycle reconciliation. There is no generic operator-selected
`client-rollback` command for arbitrary historical versions. If an already
committed apply requires later rollback and the current code does not expose a
tested, explicit manager-owned recovery action for that state, mark it
`BLOCKED`; do not invent a CLI action.

After approved compensation, read back all five managed Subscription
Templates, artifact and sidecar, verify the exact before-image fingerprints,
confirm the journal is terminal, and repeat controlled client/subscription
traffic tests.

## Xray Server Guard

Identify the Config Profile by UUID, not just display name, and verify it is
still the profile used by the local Node. Compare the live profile fingerprint
against the transaction's journaled before/after images. Verify the exact
backup before any compensation.

Use only a Server Guard-owned recovery/CAS path supported for the current
journal phase. Do not PATCH the whole profile from a copied backup or reselect
by profile name. The public interface is centered on Preview and Apply; where
a supported later operator rollback action is not exposed for the current
state, mark the operation `BLOCKED` pending a reviewed manager-owned recovery
procedure.

After any approved recovery, read the same UUID back from Panel, compare
inbound/outbound structure to the before-image, and prove that public
`*:443`, Panel, Subscription, SSH, local Xray/RemnaNode and a real client
session remain healthy.

## nftables Guard

The Guard is host-wide and changes new IPv4 OUTPUT/FORWARD traffic. It is not
limited to Xray or MTProxyL; current Guard policy does not manage IPv6.

**Do not attempt remote rollback using the same SSH path that may be affected.**
If independent provider console/OOB access is unavailable, rollback is
`BLOCKED`.

From the independent console, capture the complete current ruleset and compare
the Guard table, persistent rules file and interface hook against their
journaled before/after fingerprints. Verify each backup before changing any
member. If any table/file/hook has unrecognized edits, stop and mark
`RECOVERY_REQUIRED`.

Use only the Guard's tested ownership-aware rollback path for the current
journal phase. Never flush the entire nftables ruleset or remove Docker and
unrelated tables. If a tested rollback action is not exposed for the observed
state, mark `BLOCKED` and preserve console access; do not construct an ad-hoc
command from a backup path.

After approved recovery, verify the Guard-owned resources, unrelated firewall
tables and Docker chains, SSH through a new approved session, DNS, Panel,
Subscription, Node, container networking, public Xray `*:443`, IPv4 and IPv6
behavior independently.

## Partial failure across multiple components

The three Extended+ Apply operations are not a cross-system atomic
transaction. If Client Whitelist succeeds and a later Server Guard or nftables
operation fails:

1. Preserve the journal and exact per-component outcomes.
2. Do not assume the earlier component was rolled back.
3. Keep its actual state while diagnosis proceeds.
4. Decide component by component whether to retain or compensate it.
5. Obtain separate approval for each compensation.
6. Use each component's own CAS/ownership recovery.
7. Re-run all affected runtime and traffic acceptance.

Do not rerun the full `modules/12-routing-protection.sh` orchestration until
the previous journal is terminal and all component states are reconciled.

## Reboot and catastrophic recovery

A reboot is not a rollback. Do not reboot while any component is
`IN_PROGRESS` or `RECOVERY_REQUIRED`. For loss of SSH or host networking,
use the independent provider console, preserve current console/ruleset
evidence, and recover only the owned Guard state after validating journal and
backup fingerprints.

Reboot/recovery acceptance requires separate explicit approval and a
post-reboot Phase 0 plus real-client and traffic tests.

## Final status

Report each component rollback as one of:

- `PASS`: manager-owned compensation completed, read-back matched the exact
  before-image, and dependent runtime/traffic tests passed;
- `FAIL`: rollback ran but did not restore expected state or behavior;
- `BLOCKED`: required ownership, backup, rollback action or OOB access is
  missing;
- `RECOVERY_REQUIRED`: live drift prevents safe automatic compensation;
- `NOT_RUN`: no rollback was attempted.

A CI result or an `APPLIED`/`ROLLED_BACK` journal label alone is not rollback
acceptance. Read-back and runtime behavior are mandatory.
