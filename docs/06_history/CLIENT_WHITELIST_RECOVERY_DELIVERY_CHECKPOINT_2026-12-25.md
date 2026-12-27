# Client Whitelist recovery delivery checkpoint — historical snapshot (2026-12-25)

> Historical record recovered from `feature/client-whitelist-crash-recovery-20261225`.
> Its GitHub refs, CI identifiers, blocker statements and acceptance scope describe
> the state on 2026-12-25 only. They are not current status and are superseded by
> the consolidated PR #84 source, tests and delivery-control records as of
> 2026-12-27. In particular, the raw-byte sidecar status below was later superseded
> by the schema-v2 raw-byte implementation in the PR #84 candidate.

## Current GitHub snapshot at 2026-12-25

- Default branch `main`: `1d32629310802c770547aa352c16e7908cff7378`.
- Canonical Integration `feature/mtproxyl-haproxy-nginx-inspector`: `d87d0604994d71f1f21bcc5ab03ce5015a40a248`.
- PR #83: OPEN / Draft / mergeable; head `27c70a1a71adfc961e5f8f02a79163c7557883c2`. Do not merge before independent review gates.
- PR #70: OPEN / Draft / mergeable=false; no merge.
- Self-review base: `audit/pr83-self-review-20261225` @ `c605f66a0985e8d0dc4f3e9799c97d7e3c9df5ba`.
- Agent 2 recovery branch: `feature/client-whitelist-crash-recovery-agent2-20261225` @ `19fd7d4c43628955a9ff9f920913155274706c35`.
- Authoritative recovery working branch: `feature/client-whitelist-crash-recovery-20261225`. The tested source/test baseline was `649eba5916b7878fc5a703fb9ac2860f63820aec`; subsequent commits on that branch were documentation/manifest checkpoints.

## Verified recovery-branch CI at that time

The source/test HEAD `649eba5916b7878fc5a703fb9ac2860f63820aec` passed Push workflow [51758025985](https://github.com/brusvv/server-deployment/actions/runs/51758025985):
- Fast/static: SUCCESS.
- Integration/filesystem: SUCCESS.
- Fast logs reported Client Whitelist API/lifecycle and crash-recovery contract tests passed.

This was fixture/CI evidence only, not live Panel or VM acceptance.

## F-02 status at the 2026-12-25 checkpoint

Implemented and fixture/CI-tested at that point:
- durable transaction journal and explicit recovery preview/action;
- APPLY/DISABLE compensation and COMMIT_INTENT handling;
- BEFORE/AFTER/BOTH/THIRD/UNKNOWN classification;
- malformed journal handling intended to preserve original bytes and write adjacent diagnostic evidence;
- DISABLE final all-resource read-back before COMMIT_INTENT;
- sidecar private-file owner/mode, symlink and hardlink checks;
- subprocess SIGKILL tests after recovery compensation PATCH and public DISABLE PATCH;
- regression preservation of prior F-01/F-03/F-04 rollback protections.

Open at that historical checkpoint:
1. Sidecar journal used canonical JSON fingerprints, not exact raw-byte fingerprints.
2. The full requested fault-injection matrix was incomplete.
3. Disposable Ubuntu 24.04 VM and live Panel acceptance were NOT_RUN.

## F-05 and release gates at the 2026-12-25 checkpoint

- F-05 was OPEN: no deployed-Panel server-side ETag/If-Match, revision predicate, conditional PATCH or server-enforced mutation lock had been proven.
- Disposable Ubuntu 24.04 VM acceptance: NOT_RUN.
- Live Panel acceptance: NOT_RUN.
- Independent Code Review: NOT_RUN / unavailable in the previous review-service attempt.
- Separate Security Review: NOT_RUN.
- No production VPS, Docker, Xray, Nginx, Remnawave, HAProxy, firewall, SSH, nftables, routes or `config/domains.env` was changed.

## Historical decision

Keep the recovery branch isolated and authoritative for the next implementation pass. Do not close F-02/F-05, do not integrate into PR #83 or Canonical, and do not claim Runtime Acceptance or MUP. The planned next work was exact raw-byte sidecar provenance, remaining fault-injection matrix and exact-head CI.
