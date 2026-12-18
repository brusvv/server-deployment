# Ownership disposable-VM acceptance runbook

Status: PREPARED — VM execution NOT_RUN (2026-12-18)

Repository: brusvv/server-deployment  
Implementation under test: b9daa2200de627156c88521b6cf329cbd4706f60  
Branch: feature/ownership-provenance-lifecycle  
Scope: the exact Routing Sources systemd service/timer pilot only

## 1. Purpose and acceptance boundary

This runbook exercises the actual systemd manager in a disposable Linux VM. It complements, but does not replace, the existing schema, ledger and local fault-injection tests.

The only managed resources in scope are:

- server-deployment-routing-sources.service
- server-deployment-routing-sources.timer

The run must establish independent filesystem and systemd read-back, activation and disable semantics, compensation after an uncertain enable result, process-crash recovery, drift rejection, explicit-only adoption and preservation of unmanaged resources.

A completed CI run is not live-systemd evidence. Ownership is not fully accepted until this runbook is executed against a real systemd PID 1 in a disposable VM and its evidence is reviewed.

## 2. Mandatory safety rules

1. Use a disposable VM created specifically for this test. Never run this procedure on a production VPS, a personal workstation deployment, or a host that contains resources that must be preserved.
2. Take a powered-off clean snapshot before starting. Restore that snapshot before every scenario marked as requiring a clean baseline.
3. Use a host-only or isolated NAT network. Do not provide production Panel credentials, API tokens, private keys, client subscriptions, or production source state.
4. Do not attach production disks, host system directories, Docker sockets, or production shared folders to the guest.
5. Do not run uninstall, purge, recursive cleanup, or any command that removes systemd resources. The expected cleanup is to discard/revert the VM, not to delete units from a host.
6. If either pilot unit, its drop-in directory, an alias, or an ownership ledger already exists in the guest, stop and restore the clean snapshot. Do not attempt to repair, overwrite, disable, or automatically adopt an unknown starting state.
7. Keep a second unrelated sentinel unit in the VM and verify its bytes remain unchanged. This provides explicit evidence that the pilot does not remove or rewrite an unmanaged resource.

## 3. VM requirements and baseline

Use an Ubuntu Server 24.04 x86_64 guest with systemd running as PID 1, at least 2 vCPU, 4 GiB RAM and 20 GiB disk. The guest must support reboot and power-off snapshots in its hypervisor. Install only the tools needed for the test:

~~~bash
sudo apt-get update
sudo apt-get install -y git python3 python3-yaml util-linux
test "$(ps -p 1 -o comm= | tr -d ' ')" = systemd
systemd-detect-virt --vm
systemctl --version
systemctl is-system-running
command -v systemctl
~~~

If PID 1 is not systemd, virtualization is not detected, or systemd is not operational, do not proceed. Investigate the VM image rather than weakening checks.

Create a visible opt-in marker and record the hypervisor VM ID in the evidence log:

~~~bash
printf '%s\n' 'DISPOSABLE OWNERSHIP ACCEPTANCE VM — DO NOT USE ON PRODUCTION' | sudo tee /etc/server-deployment-ownership-disposable-vm >/dev/null
sudo chmod 0600 /etc/server-deployment-ownership-disposable-vm
~~~

The marker is only an operator guard; it is not proof of isolation. Verify the hypervisor console and snapshot target independently.

Record the initial VM identity and systemd version:

~~~bash
date -u --iso-8601=seconds
hostnamectl
uname -a
systemd-detect-virt --vm
systemctl --version
ps -p 1 -o pid=,comm=,args=
~~~

## 4. Checkout and pristine-state preflight

Check out the exact implementation SHA used by the source audit. Documentation-only commits after this SHA do not change the source under test.

~~~bash
sudo git clone https://github.com/brusvv/server-deployment.git /opt/server-deployment
cd /opt/server-deployment
sudo git fetch origin b9daa2200de627156c88521b6cf329cbd4706f60
sudo git checkout --detach b9daa2200de627156c88521b6cf329cbd4706f60
test "$(git rev-parse HEAD)" = b9daa2200de627156c88521b6cf329cbd4706f60
test -z "$(git status --porcelain)"
~~~

Confirm that the exact pilot resources and ownership state are absent. Any hit is a hard stop:

~~~bash
for unit in server-deployment-routing-sources.service server-deployment-routing-sources.timer; do
  state="$(systemctl show "$unit" --property=LoadState --value 2>/dev/null || true)"
  printf '%s LoadState=%s\n' "$unit" "$state"
  test "$state" = not-found
  for root in /etc/systemd/system /run/systemd/system /usr/lib/systemd/system; do
    test ! -e "$root/$unit"
    test ! -L "$root/$unit"
  done
done
test ! -e /var/lib/server-deployment/ownership
test ! -e /var/lib/server-deployment/routing/auto-update.yaml
~~~

The service and timer names must also be absent from systemd wants directories and drop-in directories. Do not remove any conflict discovered during this preflight.

Prepare the trusted state root and an unrelated sentinel:

~~~bash
sudo install -d -o root -g root -m 0700 /var/lib/server-deployment
sudo sh -c 'printf "[Unit]\nDescription=Unmanaged Ownership VM sentinel\n" > /etc/systemd/system/ownership-vm-unmanaged-sentinel.service'
sudo chown root:root /etc/systemd/system/ownership-vm-unmanaged-sentinel.service
sudo chmod 0644 /etc/systemd/system/ownership-vm-unmanaged-sentinel.service
sudo sha256sum /etc/systemd/system/ownership-vm-unmanaged-sentinel.service | sudo tee /root/ownership-vm-sentinel.before.sha256
sudo systemctl daemon-reload
~~~

The sentinel is deliberately not enabled or started. Record its hash and verify it remains present and byte-identical after every scenario.

Create a powered-off snapshot named ownership-pristine. Restore it before each independent failure, drift, adoption or crash-boundary scenario.

## 5. Local regression suite (not live-daemon evidence)

Run the already-existing tests on the checked-out source before the daemon scenarios:

~~~bash
cd /opt/server-deployment
sudo python3 tests/ownership-schema.py
sudo python3 tests/ownership-store.py
~~~

These tests exercise schema and ledger safety plus the existing injected systemctl/fault-hook matrix. They do not prove that the real systemd manager behaves correctly. Do not change the test manifest or skip tests if one fails.

## 6. VM-01 — create, independent read-back and ACTIVE

On a pristine snapshot, configure the exact pilot:

~~~bash
cd /opt/server-deployment
sudo env STATE_DIR=/var/lib/server-deployment python3 lib/routing/source_auto_update.py configure --enable --schedule weekly
~~~

Expected result: AUTO_UPDATE_ENABLED, ownership lifecycle ACTIVE, scheduler state ENABLED, and exactly the service/timer pair listed as resources.

Collect independent systemd observations. Do not infer success from the CLI result alone:

~~~bash
sudo systemctl show server-deployment-routing-sources.service --no-pager \
  --property=Id --property=LoadState --property=FragmentPath --property=NeedDaemonReload \
  --property=ActiveState --property=UnitFileState --property=ExecStart --property=DropInPaths

sudo systemctl show server-deployment-routing-sources.timer --no-pager \
  --property=Id --property=LoadState --property=FragmentPath --property=NeedDaemonReload \
  --property=ActiveState --property=UnitFileState --property=TimersCalendar --property=Unit --property=DropInPaths

sudo systemctl list-timers --all server-deployment-routing-sources.timer
~~~

Expected properties:

| Resource | Required read-back |
|---|---|
| Service | Exact Id; LoadState=loaded; FragmentPath=/etc/systemd/system/server-deployment-routing-sources.service; NeedDaemonReload=no; expected ExecStart; empty DropInPaths |
| Timer | Exact Id; LoadState=loaded; FragmentPath=/etc/systemd/system/server-deployment-routing-sources.timer; NeedDaemonReload=no; ActiveState=active; UnitFileState=enabled; exactly the expected OnCalendar expression; Unit=server-deployment-routing-sources.service; empty DropInPaths |

Verify the files independently:

~~~bash
sudo stat -c '%U:%G %a %h %F %n' \
  /etc/systemd/system/server-deployment-routing-sources.service \
  /etc/systemd/system/server-deployment-routing-sources.timer

sudo sha256sum \
  /etc/systemd/system/server-deployment-routing-sources.service \
  /etc/systemd/system/server-deployment-routing-sources.timer
~~~

Both fragments must be root:root, mode 0644, single-link regular files. Compare their bytes against the exact generated specs from _systemd_unit_specs("weekly"); compare service ExecStart, timer OnCalendar and timer Unit binding. Confirm the ledger directory is root-owned 0700, ledger.json is root-owned 0600, both resource records share one operation ID, and both lifecycle values are ACTIVE.

A valid ACTIVE result requires both the file and systemd observations. A successful daemon-reload or enable command alone is insufficient.

## 7. VM-02 — disable without deleting owned resources

Capture SHA-256 values of the two unit fragments, then disable scheduling:

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 lib/routing/source_auto_update.py configure --disable
~~~

Expected output: AUTO_UPDATE_DISABLED, ownership lifecycle ACTIVE, scheduler state DISABLED.

Verify:

~~~bash
sudo systemctl show server-deployment-routing-sources.timer \
  --property=ActiveState --property=UnitFileState
sudo systemctl is-active server-deployment-routing-sources.timer || true
sudo systemctl is-enabled server-deployment-routing-sources.timer || true
sudo test -f /etc/systemd/system/server-deployment-routing-sources.service
sudo test -f /etc/systemd/system/server-deployment-routing-sources.timer
sudo sha256sum /etc/systemd/system/server-deployment-routing-sources.service /etc/systemd/system/server-deployment-routing-sources.timer
~~~

Required: ActiveState=inactive and UnitFileState=disabled; both unit fragments remain present with identical hashes; the ownership records remain ACTIVE because the resources are still owned even though the scheduler is disabled; the scheduler config reads enabled=false. The unrelated sentinel hash must also remain unchanged.

## 8. VM-03 — uncertain enable result and compensation

Restore ownership-pristine. This scenario uses a temporary systemctl wrapper that executes the real systemctl enable --now against the real daemon, then deliberately returns an error to the caller. It simulates a lost/ambiguous command response after systemd has applied the enable operation. The wrapper is confined to this disposable VM.

~~~bash
sudo install -d -o root -g root -m 0755 /run/ownership-vm-bin
sudo tee /run/ownership-vm-bin/systemctl >/dev/null <<'SH'
#!/bin/sh
REAL=/usr/bin/systemctl
MARKER=/run/ownership-vm-enable-failure-consumed
if [ "$1" = "enable" ] && [ "$2" = "--now" ] \
   && [ "$3" = "server-deployment-routing-sources.timer" ] && [ ! -e "$MARKER" ]; then
  : > "$MARKER"
  "$REAL" "$@"
  result=$?
  if [ "$result" -eq 0 ]; then
    exit 75
  fi
  exit "$result"
fi
exec "$REAL" "$@"
SH
sudo chmod 0755 /run/ownership-vm-bin/systemctl
~~~

Run activation with the wrapper first in PATH:

~~~bash
set +e
sudo env PATH="/run/ownership-vm-bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin" \
  STATE_DIR=/var/lib/server-deployment \
  python3 /opt/server-deployment/lib/routing/source_auto_update.py configure --enable --schedule weekly
rc=$?
set -e
test "$rc" -ne 0
~~~

Required assertions after the expected failure:

- systemd was actually enabled by the real binary before the wrapper returned 75;
- the lifecycle entered its compensation branch because timer_enable_attempted was set before enable --now;
- config is independently readable as enabled=false;
- timer reads back inactive and disabled;
- both exact fragment files remain present and unchanged;
- ledger resources are RECOVERY_REQUIRED;
- the error reports the original enable failure and whether compensation was confirmed;
- no unmanaged resource was changed.

Then run explicit DISABLE recovery in an interactive terminal:

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 /opt/server-deployment/lib/routing/source_auto_update.py recover-existing-units --disable
~~~

Type exactly: RECOVER server-deployment-routing-sources.timer DISABLE

Expected: recovery proves inactive + disabled, config remains false, records return to ACTIVE ownership, and both unit files remain. This scenario is not a request to delete or reinstall them.

## 9. VM-04 — real-daemon process interruption at transaction boundaries

The lifecycle already exposes fault_hook boundaries and the local suite already exercises them with a fake systemctl adapter. Do not create a second lifecycle implementation. The following temporary harness instantiates the same _systemd_lifecycle factory used by source_auto_update, so all systemctl calls go to the real daemon. It changes only the in-memory fault_hook for this test process and exits without Python cleanup at the selected boundary.

Restore ownership-pristine before each stage. Run the following helper from the repository root, setting OWNERSHIP_VM_CRASH_AT to one stage from the matrix:

~~~bash
cd /opt/server-deployment
sudo env STATE_DIR=/var/lib/server-deployment OWNERSHIP_VM_CRASH_AT=after_enable python3 - <<'PY'
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "lib"))
from routing import source_auto_update as auto

target = os.environ["OWNERSHIP_VM_CRASH_AT"]
schedule = "weekly"
disabled = {
    "schema_version": 1,
    "enabled": False,
    "schedule": schedule,
    "updated_at": datetime.now(timezone.utc).isoformat(),
}
enabled = {**disabled, "enabled": True}
specs = auto._systemd_unit_specs(schedule)
auto.atomic(auto.CONFIG, auto.yaml.safe_dump(disabled, sort_keys=False).encode())
lifecycle = auto._systemd_lifecycle(specs)

def crash(stage):
    if stage == target:
        os._exit(86)

lifecycle.fault_hook = crash
lifecycle.activate(
    specs,
    persist_enabled=lambda: auto.atomic(
        auto.CONFIG, auto.yaml.safe_dump(enabled, sort_keys=False).encode()
    ),
    persist_disabled=lambda: auto.atomic(
        auto.CONFIG, auto.yaml.safe_dump(disabled, sort_keys=False).encode()
    ),
    verify_disabled=lambda: (
        auto.read_config()["enabled"] is False
        and auto.read_config()["schedule"] == schedule
    ),
)
raise SystemExit("fault hook was not reached")
PY
~~~

The expected process exit code is 86. An exit code of 0 means the selected hook was not reached and the case is NOT a pass.

Run each stage from a clean snapshot:

| Stage | Transaction boundary |
|---|---|
| after_planned | Durable PLANNED ledger written before unit side effects |
| after_unit_create_0 | First unit fragment published |
| after_unit_create_1 | Second unit fragment published |
| after_daemon_reload | Real manager reload returned |
| after_pre_enable_readback | Both file/systemd observations persisted while PLANNED |
| after_enable | Real timer enable --now returned, before enabled config publication |
| after_config_persisted | enabled config callback completed |
| after_readback | Post-enable file/systemd read-back completed |
| after_active_commit | ACTIVE ledger commit completed |

After each crash, reboot the VM before recovery. Record the ledger, config and systemd state after restart. For every stage except after_active_commit, use explicit ENABLE recovery:

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 /opt/server-deployment/lib/routing/source_auto_update.py recover-existing-units --enable
~~~

Type exactly: RECOVER server-deployment-routing-sources.timer ENABLE

For after_active_commit, the ledger has already reached ACTIVE; run the normal idempotent configure --enable --schedule weekly operation instead of explicit recovery.

Every case must end with two exact ACTIVE records, enabled=true, timer ActiveState=active and UnitFileState=enabled, fresh exact fragment/systemd read-back, and an unchanged unmanaged sentinel. No case may silently retry through ordinary activation while the ledger is PLANNED or RECOVERY_REQUIRED.

## 10. VM-05 — interruption inside compensation and DISABLE recovery

The local suite also covers process death during compensation. Exercise those same hooks against the real daemon using a second temporary harness. Restore ownership-pristine for each stage.

The helper deliberately raises at after_config_persisted to enter the normal compensation path, then exits at the selected compensation boundary:

~~~bash
cd /opt/server-deployment
sudo env STATE_DIR=/var/lib/server-deployment OWNERSHIP_VM_COMPENSATION_CRASH_AT=after_compensation_disable python3 - <<'PY'
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path.cwd() / "lib"))
from routing import source_auto_update as auto

target = os.environ["OWNERSHIP_VM_COMPENSATION_CRASH_AT"]
schedule = "weekly"
disabled = {
    "schema_version": 1,
    "enabled": False,
    "schedule": schedule,
    "updated_at": datetime.now(timezone.utc).isoformat(),
}
enabled = {**disabled, "enabled": True}
specs = auto._systemd_unit_specs(schedule)
auto.atomic(auto.CONFIG, auto.yaml.safe_dump(disabled, sort_keys=False).encode())
lifecycle = auto._systemd_lifecycle(specs)

def crash(stage):
    if stage == "after_config_persisted":
        raise RuntimeError("VM acceptance: force compensation")
    if stage == target:
        os._exit(87)

lifecycle.fault_hook = crash
lifecycle.activate(
    specs,
    persist_enabled=lambda: auto.atomic(
        auto.CONFIG, auto.yaml.safe_dump(enabled, sort_keys=False).encode()
    ),
    persist_disabled=lambda: auto.atomic(
        auto.CONFIG, auto.yaml.safe_dump(disabled, sort_keys=False).encode()
    ),
    verify_disabled=lambda: (
        auto.read_config()["enabled"] is False
        and auto.read_config()["schedule"] == schedule
    ),
)
raise SystemExit("compensation fault hook was not reached")
PY
~~~

Expected process exit code: 87. Exercise every stage:

- after_compensation_disable
- after_compensation_config_persisted
- after_compensation_config_readback
- after_compensation_readback
- after_compensation_recovery_commit

Reboot after each crash. For early compensation boundaries the ledger may remain PLANNED; invoke configure --disable once to persist enabled=false and have the ordinary lifecycle path mark the interrupted operation RECOVERY_REQUIRED. Its non-zero result is expected and must be recorded. If the ledger is already RECOVERY_REQUIRED, do not repeat that conversion step.

Then invoke explicit DISABLE recovery in an interactive terminal and type exactly: RECOVER server-deployment-routing-sources.timer DISABLE

Expected final state: enabled=false, timer inactive and disabled, exact files preserved, durable RECOVERY_REQUIRED evidence reconciled, ownership still recorded as ACTIVE, and sentinel unchanged. A compensation crash must never be treated as proof of successful disable.

## 11. VM-06 — drift rejection

Restore a snapshot with the pilot successfully ACTIVE. Save the original unit hashes, then introduce a deliberate content drift in one pilot fragment:

~~~bash
printf '\n# intentional disposable-VM drift\n' | sudo tee -a /etc/systemd/system/server-deployment-routing-sources.service >/dev/null
~~~

Call the live ownership admission gate directly, without invoking the updater or Panel:

~~~bash
cd /opt/server-deployment
sudo env STATE_DIR=/var/lib/server-deployment python3 - <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "lib"))
from routing import source_auto_update as auto
specs = auto._systemd_unit_specs("weekly")
auto._systemd_lifecycle(specs).verify_active(specs)
PY
~~~

The call must fail closed, persist RECOVERY_REQUIRED and leave the drifted fragment present. It must not rewrite the unit, reload over the change, remove the file, delete the ledger record, run a source promotion, or call the Panel. Record the before/after SHA-256, ledger state and complete exception. Do not attempt automatic repair or reactivation in this drift case; discard the VM after collecting evidence.

## 12. VM-07 — refusal of automatic adoption and explicit adoption

Restore ownership-pristine. Create the exact expected service/timer fragment pair as pre-existing unmanaged files, using the current source spec generator. This is a deliberate simulation of an operator-created installation:

~~~bash
cd /opt/server-deployment
sudo env STATE_DIR=/var/lib/server-deployment python3 - <<'PY'
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd() / "lib"))
from routing import source_auto_update as auto
for spec in auto._systemd_unit_specs("weekly"):
    path = auto.SYSTEMD / spec["name"]
    path.write_text(spec["content"], encoding="utf-8")
    os.chown(path, 0, 0)
    os.chmod(path, 0o644)
PY
sudo systemctl daemon-reload
sudo systemctl enable --now server-deployment-routing-sources.timer
~~~

Record both hashes and systemd state. Attempt ordinary configuration:

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 lib/routing/source_auto_update.py configure --enable --schedule weekly
~~~

Expected: non-zero result stating that pre-existing units require explicit initialization/adoption. The ownership ledger directory must not be auto-created; both files and their systemd state must remain unchanged.

Only after recording that refusal, execute the two separate typed operator operations:

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 lib/routing/source_auto_update.py initialize-ownership-ledger
~~~

Type exactly: INITIALIZE SERVER DEPLOYMENT OWNERSHIP LEDGER

~~~bash
sudo env STATE_DIR=/var/lib/server-deployment python3 lib/routing/source_auto_update.py adopt-existing-units
~~~

Type exactly: ADOPT server-deployment-routing-sources.timer

Expected: records use ownership method ADOPTED and a canonical attestation UUID; the existing files are byte-identical; systemd active/enabled state is unchanged from the pre-adoption observation. Adoption records ownership only; it must not create, replace, enable, disable, stop or delete the units.

## 13. VM-08 — unmanaged-resource preservation

At the end of each non-drift scenario, verify the unrelated sentinel unit:

~~~bash
sudo sha256sum -c /root/ownership-vm-sentinel.before.sha256
sudo test -f /etc/systemd/system/ownership-vm-unmanaged-sentinel.service
sudo stat -c '%U:%G %a %h %F %n' /etc/systemd/system/ownership-vm-unmanaged-sentinel.service
~~~

Also verify that the two pilot unit files remain after disable and recovery. No test should invoke uninstall or remove a unit fragment. The pilot has no resource deletion path; the VM is discarded or reverted at the end.

## 14. Evidence package and pass criteria

Store a separate evidence directory for this VM run. Include:

- UTC start/end time, hypervisor VM ID, snapshot names and guest identity;
- exact source/test HEAD and clean checkout status;
- kernel, systemd version and PID 1 evidence;
- complete command transcripts and exit codes for each scenario;
- systemctl show output for both pilot units before and after each transition;
- stat metadata and SHA-256 for both fragments, ledger and unmanaged sentinel;
- a sanitized ledger snapshot showing operation ID, resource identity, ownership method and lifecycle;
- reboot/recovery observations;
- explicit PASS / FAIL / NOT_RUN per scenario;
- deviations and any recovery state left behind.

Use the repository's generic ACCEPTANCE_EVIDENCE_TEMPLATE.md for each scenario. Do not include production secrets or credentials.

The live-systemd acceptance passes only if all required scenarios pass on a disposable VM, exact independent file/systemd observations agree, all recovery transitions behave as recorded, and the unmanaged sentinel remains unchanged. A successful VM-01 happy path alone is insufficient.

## 15. Current execution status

All procedures above are prepared but NOT_RUN as of 2026-12-18. No disposable VM was available or started in this task. No production VPS, live systemd daemon, Panel, firewall, Docker or network state was changed. Do not mark Ownership fully accepted until the evidence package is reviewed and attached to PR #35.
