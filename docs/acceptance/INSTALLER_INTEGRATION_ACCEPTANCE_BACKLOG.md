# Installer and integration acceptance backlog

Base branch: `feature/remnawave-fingerprint-hardening`
Audit branch: `audit/installer-acceptance-hardening`

## Scope and evidence policy

This document records gaps found by inspecting the repository at base HEAD
`45cd7923e46c250bcd3fb3a3fc26f1078ed8ef48`. It does not claim that disposable-VM
or two-VPS acceptance has been run. CI and mocked tests are evidence for the
code paths they execute only.

Do not modify production VPSs, `main`, existing Panel profiles, firewall rules,
or live routing as part of this backlog.

## Current repository contract

The repository is an integration scaffold for a Remnawave A/B cascade.

- Standard: `preflight → backup → system → remnawave → validate`.
- Extended: `preflight → backup → system → remnawave → adapter → mtproxyl → haproxy → validate → warp-masque`.
- Cascade A / Entry: `preflight → backup → system → validate` (host preparation only).
- Cascade B / Panel + Exit: same B-side stack as Extended; live SS bridge remains an eGamesAPI operator workflow.

No claim of a fully provisioned Entry or complete cascade is permitted until the corresponding Node registration, inbound/outbound, routing, firewall and end-to-end checks exist and pass.

## Findings and required work

### P0 — Make CI completion observable and reproducible

Observed on base HEAD: push run `47264544445` (#720) was cancelled after the
10-minute job timeout. Its log shows `tests/backup-archive-validation.py`
passed and the runner entered `tests/installer-orchestration.py`, after which
no further test output was produced. The PTY harness used blocking `os.read()`
inside loops whose deadline could not interrupt the blocking read. A test-only
fix now uses `select.select()` before reading in all four PTY loops, so the
existing 10–15 second deadlines can fire and report a useful timeout instead
of consuming the full CI limit. This fix is on the audit branch; it has not yet
been validated by a completed CI run.

Acceptance:
- A push run for the exact audited SHA completes successfully.
- Preserve the run URL and SHA in the acceptance record.
- Any cancellation/timeout is NOT TESTED, not PASS.

### P0 — Run the disposable-VM profile matrix

The tests currently simulate menu/dispatcher behavior and stub service
commands. They do not execute privileged install steps or eGamesAPI on a VM.

Run clean disposable Debian/Ubuntu VMs for:
- Standard;
- Extended with MTProxyL and HAProxy explicitly skipped;
- Extended with MTProxyL + HAProxy prerequisites present;
- Cascade A preparation-only;
- Cascade B Panel + local Exit;
- failure injection at required and optional stages;
- repeat execution on an already provisioned disposable VM;
- reboot persistence.

Record OS image, VM snapshot ID, exact repo SHA, command transcript, stage logs,
container image IDs/digests, active listeners and final service health.
Do not use production hosts for this matrix.

### P0 — Separate production Panel and Node path

Current `modules/02-remnawave.sh` invokes eGamesAPI combined Panel + Node mode
(1 → 1). The pinned upstream documentation warns this mode is not recommended
for production.

Before production:
- Investigate and implement explicit Panel-only and Node-only workflows, or
  document an operator-controlled production route with exact prerequisites.
- Preserve the current combined mode as a development/test option until the
  separate path is demonstrated.
- Test local Exit reuse on B without duplicate Node containers or profile loss.

### P0 — Implement the Entry Node stage (not merely host preparation)

Current `profiles/remnawave-cascade/entry.sh` ends after OS preparation.
A separate `entry-node` capability must be designed and gated behind explicit
operator confirmation.

It must not silently:
- register a new Node against the wrong Panel;
- replace a current Config Profile;
- create or expose inbound ports without a reviewed port contract;
- open Node control ports broadly;
- start user traffic before the Exit and bridge are accepted.

Acceptance:
- Node registration/heartbeat verified on B's Panel;
- VLESS + XHTTP inbound created and read back;
- control-plane access restricted to the required peer;
- Xray config validation and service health;
- idempotent rerun and rollback/failure behavior tested.

### P0 — Improve eGamesAPI adapter fixture realism

Current bridge adapter regression tests use reduced synthetic `server_routing.sh`
fixtures. This is useful for deterministic patch tests but not sufficient to
prove compatibility with the actual upstream module.

Add a checked-in, license-compatible/minimized fixture extracted from the exact
pinned upstream commit `93e6631aae5f7bff28eadfc45faab43150cc22c6`, with provenance
and SHA-256 recorded. Alternatively fetch that exact commit in CI and extract only
the required function contexts into a temporary test fixture.

Test:
- exact pinned source patch check/apply;
- repeated apply/idempotence;
- source drift refusal;
- missing local Node / disconnected Node refusal;
- enabled/disabled toggle;
- direct Geo Bridge policy;
- port mismatch on setup and attach;
- teardown remains available while disabled;
- rollback if second patch fails;
- preservation of unrelated upstream functions and comments.

### P0 — Strengthen HAProxy failure and ownership acceptance

The HAProxy module is an adapter for an active MTProxyL-managed custom config,
not a standalone installer. Existing regression tests should prove:
- systemd unit references the exact config and binary;
- only expected bind/server directives change;
- active config remains byte-for-byte unchanged on every precondition failure;
- backend listener identity is checked for each required service;
- config test failure restores the original file;
- service reload failure restores and re-applies the original config;
- public 80/443 ownership is not stolen from the currently active frontend;
- pending plans are not reported as completed;
- HTTP redirect and ACME HTTP-01 behavior are tested with a live local HTTP fixture.

No HAProxy integration PASS based solely on `haproxy -c`.

### P1 — Extend Nginx/Remnawave fingerprint acceptance

The helper applies `server_tokens off;` to the host-mounted config and validates
inside the container. That proves only the Nginx version directive.

Add independent checks for:
- public Panel response headers;
- subscription endpoint response headers using a disposable account;
- dummy `support-url` removal;
- expected `profile-title` key/value;
- subscription-page branding settings;
- error responses and alternate vhosts;
- persistence after eGamesAPI update and container recreation.

Do not store real subscription UUIDs or credentials in logs/artifacts.

### P1 — Backup/Restore as an application recovery test

Current tests validate archive safety and dry-run behavior. Add a disposable
environment test which:
- creates a project backup;
- corrupts/removes selected non-secret fixture files;
- restores the archive;
- verifies ownership/modes and expected file hashes;
- verifies post-restore services only where application-level backups include
  their state;
- documents explicitly what the project archive does not contain.

Do not imply a config-file archive is a PostgreSQL-consistent or provider-level
VPS snapshot.

### P1 — Full two-VM bridge acceptance

Only after B and A independently pass:
- create B's dedicated SS inbound;
- create A's outbound and eGamesAPI Geo Bridge `direct` policy;
- restrict B TCP and UDP port to A's observed source address;
- test TCP and UDP traffic independently;
- verify RU destinations exit A and non-RU destinations exit B;
- verify DNS, IPv4/IPv6, MTU and long-lived flows;
- stop B/bridge and prove non-RU traffic does not silently leak direct from A;
- reboot both VMs and verify persistence;
- teardown in documented order and verify unrelated B inbounds survive.

A single-host/loopback simulation is not evidence for this test.

## CI timeout investigation (audit branch)

- Root cause isolated from job logs: blocking PTY reads in
  `tests/installer-orchestration.py` made its advertised deadlines ineffective.
- Fix committed on the audit branch: `0cf84c83757e21ca52e4a6960075397b0b11b97f`,
  `e45d1ea79dc572103a836667d863472aaccaa254`, and
  `beb50bc9f4d60b3f89345c583a61d030e80f2b69`.
- The bridge-wizard PTY test also had an incorrect `waitpid(WNOHANG)` status
  check that could treat a still-running child as exit code 0. It now waits for
  the actual child status after a non-blocking poll.
- All four PTY read loops now wait with `select.select()` before calling
  `os.read()`. The test still needs an actual CI run to establish whether the
  installer interactions pass or reveal a real prompt/dispatcher failure.
- The workflow's `timeout-minutes: 10` remains unchanged; do not hide a slow or
  hanging test by merely increasing the timeout.

## Current acceptance status

| Area | Status | Evidence |
|---|---|---|
| Source inventory | PASS (static inventory only) | Tree at base SHA above |
| CI for base SHA | NOT TESTED | Run #720 cancelled; retry pending during audit |
| Installer menu/dispatcher tests | CI pending | Existing test suite |
| Four profile VM integration | NOT TESTED | No VM evidence in repository |
| eGamesAPI exact-upstream compatibility | PARTIAL | Synthetic fixtures + pinned commit references |
| HAProxy live integration | NOT TESTED | No live backend/VM evidence |
| Nginx hardening | PARTIAL | Helper and mocked tests; no public endpoint evidence |
| Entry Node automation | NOT IMPLEMENTED | Entry profile is host preparation only |
| Full A → B routing | NOT TESTED | Manual eGamesAPI workflow; no two-VM results |
| Application-consistent recovery | NOT TESTED | Archive validation is not app DB recovery |

## Execution order

1. Obtain completed CI for the exact base SHA.
2. Strengthen the eGamesAPI exact-upstream fixture and rollback coverage.
3. Close HAProxy rollback/ownership test gaps.
4. Perform disposable VM tests for Standard, Extended and B.
5. Design and implement Entry Node stage separately.
6. Run two-VM bridge acceptance.
7. Complete public fingerprint and application recovery acceptance.
8. Only then consider production readiness or branch consolidation.
