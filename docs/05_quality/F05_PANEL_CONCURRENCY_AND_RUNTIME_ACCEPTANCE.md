# F-05 Runtime Acceptance preparation — disposable Ubuntu Server 24.04

**Status: PREPARED — NOT RUN.** A disposable VM was not provisioned. No paid cloud resource was created and no VPS was used.

## Safety boundary
- Use a newly provisioned disposable Ubuntu Server 24.04 VM, separate from all production Panel/Node/VPS resources.
- Do not use the user's existing VPS.
- Do not use a GitHub-hosted runner as Runtime Acceptance. GitHub Actions only runs the CI portions.
- No cloud resource is created by the scripts in this package.
- Use only a mock Panel API and temporary state for filesystem/runtime acceptance. Real Panel F-05 CAS acceptance is blocked until the Panel server exposes and documents CAS.

## Prerequisites
- Ubuntu Server 24.04 LTS, amd64.
- Python 3.12.x from the OS package manager; record python3 --version and python3 -VV.
- Git, Bash, coreutils, util-linux, iproute2, procps, curl, jq, ShellCheck and Python 3.12 venv support. PyYAML is the only third-party Python import required by the repository's current test suite.
- Access to a disposable VM console and a verified snapshot/rebuild procedure.
- Clean checkout pinned to the F-05 branch HEAD under test.
- At least 2 vCPU and 2 GiB RAM recommended for this test harness; not a product minimum.

## Entry checks

~~~bash
set -Eeuo pipefail
. /etc/os-release
test "$ID" = ubuntu
test "$VERSION_ID" = 24.04
test "$(dpkg --print-architecture)" = amd64
python3 -VV
python3 -c 'import sys; assert sys.version_info[:2] == (3, 12), sys.version'
git rev-parse HEAD
test -z "$(git status --porcelain)"
~~~

## Reproducible command sequence

~~~bash
git checkout --detach <F05_TEST_SHA>
python3 -m venv .venv-runtime-acceptance
. .venv-runtime-acceptance/bin/activate
python -m pip install PyYAML
python -m pip check
export PYTHONPATH="$PWD/lib"
export F05_RUNTIME_TMPDIR="$(mktemp -d /var/tmp/server-deployment-f05.XXXXXX)"
chmod 0700 "$F05_RUNTIME_TMPDIR"
bash tests/runtime-acceptance/f05-ubuntu-24.04.sh
~~~

The harness requires the workspace to be a real directory below /var/tmp/server-deployment-f05.* with mode 0700. It records exact OS/Python/Git identity, executes Fast/static and Integration suites plus F-05 mock/Recovery regressions, and captures command logs, exit codes and checksums. It deliberately does not delete the evidence workspace on normal completion. Cleanup is a separate explicit --cleanup invocation after evidence has been exported. It never installs services, changes firewall rules, contacts a live Panel or modifies production paths.

## Runtime scenarios

| ID | Scenario | Expected result |
|---|---|---|
| RA-01 | OS/Python preflight | Exact Ubuntu 24.04 amd64 and Python 3.12, else BLOCKED |
| RA-02 | Fast/static suite | Exit 0 |
| RA-03 | Integration/filesystem suite | Exit 0 |
| RA-04 | Two independent Panel mock clients / stale revision | Server mock rejects stale CAS; MOCK ONLY |
| RA-05 | Recovery observes unrelated administrator revision | Recovery refuses destructive overwrite; journal remains |
| RA-06 | Compensation after concurrent external update | No blind before-image PATCH |
| RA-07 | Multi-template partial progress | Per-template results visible; ambiguous state remains RECOVERY_REQUIRED |
| RA-08 | Process exception/cancellation | Locks close and temporary state remains classifiable |
| RA-09 | SIGKILL around journal/publication | Recovery deterministically reaches safe terminal state |
| RA-10 | Permissions/ownership | Existing directories unchanged; private outputs 0700/0600 |
| RA-11 | Cleanup | Temporary tree removed; no listeners, services or firewall changes created |

RA-04 demonstrates desired mock contract only. It is not proof of actual Panel server support and cannot change F-05 status.

## Evidence and redaction

Collect UTC timestamps, OS release, kernel, architecture, Python, pip check, Git HEAD/clean tree, dependency versions, command exit codes/logs, race outcomes, journal/archive hashes and directory owner/mode. Do not collect tokens, passwords, private keys, subscription URLs, user IDs or full client configs. Redact public IPs, hostnames, Panel URLs, user/template UUIDs and operator addresses before sharing. Verify SHA256SUMS after redaction.

## Cleanup
- Stop only fixture processes started by the harness.
- Delete only the unique /var/tmp/server-deployment-f05.* workspace after checking its resolved path and prefix.
- Remove only the test virtualenv/workspace created for this run.
- Verify no systemd service, firewall rule, user, package pin, Docker volume or production file was created or modified.
- Restore the disposable VM snapshot or destroy that disposable VM through its provider console after evidence is saved.

## Failure criteria

Mark BLOCKED/FAIL if the OS/Python version is wrong, worktree is dirty, dependencies do not verify, any Fast/Integration test fails, SIGKILL recovery diverges, permission changes occur outside fixtures, cleanup targets an unverified path, or production endpoints/secrets are discovered. Actual Panel CAS remains BLOCKED until tested against the exact supported Panel release.
