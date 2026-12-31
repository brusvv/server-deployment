#!/usr/bin/env python3
"""Run the real routing-protection module the way install.sh does: with a
controlling TTY while stage output goes through a pipe to the log."""
from __future__ import annotations

import json
import os
import pathlib
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]

COMMON = '''require_root(){ :; }
die(){ printf 'ERROR: %s\\n' "$*" >&2; exit 1; }
info(){ printf 'INFO: %s\\n' "$*" >&2; }
warn(){ printf 'WARN: %s\\n' "$*" >&2; }
confirm(){
  if [[ "${CONFIRM_DECLINE:-0}" == "1" ]]; then return 1; fi
  if [[ "${CONFIRM_SIGNAL:-0}" == "1" ]]; then kill -INT "$BASHPID"; fi
  return 0
}
_ui_prompt_text(){ printf '%s' "$1"; }
'''
STUB = '''import json, os, signal, sys, time
with open(os.environ["CALLS"], "a") as log:
    log.write(" ".join([os.path.basename(__file__)] + sys.argv[1:2]) + "\\n")
with open(os.environ["CALLS"] + ".argv", "a") as log:
    log.write(json.dumps([os.path.basename(__file__)] + sys.argv[1:]) + "\\n")
with open(os.environ["CALLS"] + ".ppid", "a") as log:
    log.write("%s %d\\n" % (" ".join(sys.argv[1:]), os.getppid()))
name, action = os.path.basename(__file__), (sys.argv[1:2] or [""])[0]
if os.environ.get("HANDLED_SIGNAL_AT") == f"{name}:{action}":
    os.kill(os.getppid(), signal.SIGINT)
    time.sleep(0.1)
if name == "extended_plus_journal.py" and "begin" in sys.argv:
    print("run-1")
if name == "profile_selector.py":
    code = int(os.environ.get("SELECT_EXIT" if action == "select" else "VERIFY_EXIT", "0"))
    if action == "select" and code == 0:
        target = sys.argv[sys.argv.index("--result-file") + 1]
        with open(target, "w") as out:
            out.write("11111111-1111-4111-8111-111111111111\\nDefault\\nXRAY_JSON\\n11111111-1111-4111-8111-111111111111\\n")
    sys.exit(code)
if name == "source_auto_update.py" and action == "prepare-ipv6-zone":
    sys.exit(int(os.environ.get("IPV6_EXIT", "0")))
if action == os.environ.get("FAIL_ACTION") and name == os.environ.get("FAIL_NAME"):
    sys.exit(int(os.environ.get("FAIL_EXIT", "1")))
if name == "host_binding_cli.py" and action == "apply":
    target = sys.argv[sys.argv.index("--result-file") + 1]
    outcome = os.environ.get("HOST_BINDING_OUTCOME", "APPLIED")
    with open(target, "w", encoding="utf-8") as out:
        out.write("outcome=%s\\nbackup=/tmp/host-binding-fixture-backup.json\\n" % outcome)
    sys.exit(int(os.environ.get("HOST_BINDING_EXIT", "0")))
if sys.argv[1:2] == ["prepare-dlc-stage"]:
    print("stdout_is_tty=%s" % sys.stdout.isatty())
    sys.exit(int(os.environ.get("DLC_EXIT", "0")))
'''


def build(base: pathlib.Path) -> None:
    lib, routing, bin_dir = base / "lib", base / "lib" / "routing", base / "bin"
    for path in (routing, bin_dir, base / "modules", base / "state" / "routing"):
        path.mkdir(parents=True)
    shutil.copy(ROOT / "modules" / "12-routing-protection.sh", base / "modules")
    (lib / "common.sh").write_text(COMMON)
    for name in ("protection_manager.py", "client_protection.py", "nft_guard.py", "extended_plus_journal.py",
                 "profile_selector.py", "source_auto_update.py"):
        (routing / name).write_text(STUB)
    whitelist_dir = routing / "whitelist"
    whitelist_dir.mkdir()
    (whitelist_dir / "host_binding_cli.py").write_text(STUB)
    (lib / "remnawave_api.py").write_text(STUB)
    (lib / "installer_execution_journal_cli.py").write_text(STUB)
    (routing / "__init__.py").write_text("")
    (routing / "server_guard.py").write_text(
        "class Z: raw_record_count = unique_network_count = 1; sha256 = 'x'\n"
        "def load_ru_zone(path): return Z()\n"
        "if __name__ == '__main__':\n" + "".join("    " + line + "\n" for line in STUB.splitlines()))
    # curl serves a fixed zone; install ignores ownership so the test needs no root.
    (bin_dir / "curl").write_text(
        "#!/usr/bin/env bash\nwhile (($#)); do [[ $1 == -o ]] && { echo 192.0.2.0/24 > \"$2\"; exit 0; }; shift; done\nexit 1\n")
    (bin_dir / "install").write_text(
        "#!/usr/bin/env bash\na=(); while (($#)); do case $1 in -o|-g) shift 2;; *) a+=(\"$1\"); shift;; esac; done\n"
        f"exec {shutil.which('install')} \"${{a[@]}}\"\n")
    (bin_dir / "chown").write_text(
        "#!/usr/bin/env bash\nprintf 'chown %s\\n' \"$*\" >> \"$CALLS\"\n")
    for tool in bin_dir.iterdir():
        tool.chmod(0o755)


def run_stage(base: pathlib.Path, dlc_exit: int, *, tty_input: bytes = b"n\n", **extra: str) -> tuple[int, str, list[str]]:
    calls = base / "calls"
    calls.write_text("")
    (base / "calls.argv").write_text("")
    (base / "calls.ppid").write_text("")
    env = dict(os.environ, SD_ROOT=str(base), STATE_DIR=str(base / "state"), CALLS=str(calls),
               SD_RU_ZONE_FILE=str(base / "etc" / "ru.zone"), SD_LANGUAGE="ru", DLC_EXIT=str(dlc_exit),
               SD_MODE="run", SD_DRY_RUN="0", SD_RU_IPV6_ZONE_FILE=str(base / "etc" / "ru6.zone"),
               PYTHONDONTWRITEBYTECODE="1",
               SD_INSTALL_RUN_ID="11111111-1111-4111-8111-111111111111",
               PATH=f"{base / 'bin'}:{os.environ['PATH']}")
    env.update(extra)
    script = 'set -o pipefail; bash "$SD_ROOT/modules/12-routing-protection.sh" 2>&1 | tee "$SD_ROOT/run.log"'
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("bash", ["bash", "-c", script], env)
    os.write(fd, tty_input)  # answer the final auto-update question on success
    output, status, deadline = bytearray(), None, time.monotonic() + 30
    while time.monotonic() < deadline and status is None:
        if select.select([fd], [], [], 0.1)[0]:
            try:
                output.extend(os.read(fd, 4096))
            except OSError:
                pass
        waited, child = os.waitpid(pid, os.WNOHANG)
        if waited == pid:
            status = child
    if status is None:
        os.kill(pid, 9)
        os.waitpid(pid, 0)
        raise AssertionError("stage timed out: " + output.decode(errors="replace"))
    os.close(fd)
    log = (base / "run.log").read_text(encoding="utf-8", errors="replace")
    return os.waitstatus_to_exitcode(status), log, calls.read_text().splitlines()


UUID = "11111111-1111-4111-8111-111111111111"


def argv_calls(base: pathlib.Path) -> list[list[str]]:
    return [json.loads(line) for line in (base / "calls.argv").read_text().splitlines()]


def steps(calls: list[list[str]]) -> list[str]:
    wanted = {"preview", "install-preview", "apply", "install-enable", "select", "verify", "prepare-ipv6-zone"}
    return [f"{c[0][:-3]}:{a}" for c in calls for a in c[1:] if a in wanted]


def check_profile_flow(base: pathlib.Path) -> None:
    previews = ["profile_selector:select", "profile_selector:verify",
                "source_auto_update:prepare-ipv6-zone", "host_binding_cli:preview",
                "server_guard:preview", "nft_guard:preview", "profile_selector:verify",
                "host_binding_cli:apply", "client_protection:install-preview"]
    applies = ["client_protection:install-enable", "server_guard:apply", "nft_guard:apply"]

    code, log, _ = run_stage(base, 0)
    calls = argv_calls(base)
    assert code == 0, log
    # Extended+ consumers share api.json by default; the legacy per-feature
    # client-whitelist-api.json must not be required for a fresh installation.
    token_call = next(
        c for c in calls
        if c[0] == "remnawave_api.py" and c[1] == "status-client-whitelist"
    )
    assert token_call[token_call.index("--state-file") + 1] == str(
        base / "state" / "remnawave" / "api.json"
    ), token_call
    assert steps(calls) == previews + applies, steps(calls)
    for action in ("preview", "apply"):
        call = next(c for c in calls if c[:2] == ["server_guard.py", action])
        assert call[call.index("--profile-name") + 1] == UUID, call
        assert "Default" not in call[:call.index("--profile-name") + 2], call
        assert call[call.index("--ru-zone-ipv6") + 1] == str(base / "etc" / "ru6.zone")
    preview_call = next(c for c in calls if c[:2] == ["server_guard.py", "preview"])
    assert "--require-verified-dns" in preview_call, preview_call
    apply_call = next(c for c in calls if c[:2] == ["server_guard.py", "apply"])
    assert apply_call[apply_call.index("--expected-profile-name") + 1] == "Default"
    assert apply_call[apply_call.index("--expected-candidates") + 1] == UUID
    begin = next(c for c in calls if "begin" in c)
    assert begin[begin.index("--profile") + 1] == UUID
    journal = [c[3:] for c in calls if c[0] == "extended_plus_journal.py"]
    binding_start = next(c for c in journal if c[:2] == ["component-start", "run-1"]
                         and c[c.index("--component") + 1] == "Xray Host Binding")
    capture_path = binding_start[binding_start.index("--capture-path") + 1]
    assert pathlib.Path(capture_path).parent == base / "state" / "routing", capture_path
    expected = [["begin", "--profile", UUID, "--owner-pid", begin[-1]]]
    expected += [
        binding_start,
        ["component-success", "run-1", "--component", "Xray Host Binding",
         "--backup-path", "/tmp/host-binding-fixture-backup.json", "--backup-role", "pre_apply"],
    ]
    for component in ("Client Whitelist", "Xray Server Guard", "nftables Guard"):
        expected += [[verb, "run-1", "--component", component]
                     for verb in ("component-start", "component-success")]
    assert journal == expected + [["finish", "run-1"]], journal
    assert not pathlib.Path(capture_path).exists(), capture_path
    links = [c for c in calls if c[0] == "installer_execution_journal_cli.py"]
    assert links == [[
        "installer_execution_journal_cli.py", "link", "11111111-1111-4111-8111-111111111111",
        "routing-protection", "--kind", "extended-plus", "--operation-id", "run-1",
        "--journal-ref", "routing/extended-plus-journal.json",
    ]], links
    link_index = calls.index(links[0])
    prepare_index = next(i for i, call in enumerate(calls)
                         if call[:2] == ["protection_manager.py", "prepare-dlc-stage"])
    ipv6_index = next(i for i, call in enumerate(calls)
                      if call[:2] == ["source_auto_update.py", "prepare-ipv6-zone"])
    assert link_index < ipv6_index < prepare_index, (link_index, ipv6_index, prepare_index)
    # The journal owner must be the stage shell itself, or a live run looks dead.
    parents = (base / "calls.ppid").read_text().splitlines()
    stage_pid = next(line.rsplit(" ", 1)[1] for line in parents if " component-start " in line)
    assert begin[-1] == stage_pid, (begin, stage_pid)

    # Selection/initial verification failures occur before journal creation.
    for extra in ({"SELECT_EXIT": "1"}, {"SELECT_EXIT": "10"}, {"VERIFY_EXIT": "1"}):
        code, log, _ = run_stage(base, 0, **extra)
        calls = argv_calls(base)
        assert code != 0, (extra, log)
        assert not set(steps(calls)) & set(applies), (extra, steps(calls))
        assert not any("begin" in c for c in calls), calls

    # A later preview failure occurs after journal begin/link and local
    # preparation. The journal must exist, while no component apply may start.
    code, log, _ = run_stage(
        base, 0, FAIL_NAME="nft_guard.py", FAIL_ACTION="preview"
    )
    calls = argv_calls(base)
    assert code != 0, log
    assert any(c[0] == "extended_plus_journal.py" and "begin" in c for c in calls), calls
    assert any(c[0] == "installer_execution_journal_cli.py" and c[1] == "link"
               for c in calls), calls
    assert not set(steps(calls)) & set(applies), (steps(calls), calls)

    # A Host Binding cancellation after routing preparation cannot be reported
    # to the outer installer as NO_CHANGE: earlier preparation already mutated state.
    for outcome, inner_exit in (("CANCELLED", "10"), ("ROLLED_BACK", "130")):
        code, log, _ = run_stage(
            base, 0, HOST_BINDING_OUTCOME=outcome, HOST_BINDING_EXIT=inner_exit
        )
        calls = argv_calls(base)
        assert code == 11, (outcome, inner_exit, log)
        assert any(c[0] == "extended_plus_journal.py" and "component-fail" in c for c in calls), calls
        assert not any(c[0] == "extended_plus_journal.py" and c[3:5] == ["finish", "run-1"]
                       for c in calls), calls

    # A Host Binding process failure leaves its pre-written UNKNOWN result in place.
    code, log, _ = run_stage(base, 0, FAIL_NAME="host_binding_cli.py", FAIL_ACTION="apply")
    calls = argv_calls(base)
    assert code != 0, log
    failed_binding = next(c for c in calls if c[0] == "extended_plus_journal.py" and "component-fail" in c)
    assert failed_binding[failed_binding.index("--component") + 1] == "Xray Host Binding", failed_binding
    assert "--recovery-required" in failed_binding and not any("finish" in c for c in calls), failed_binding
    binding_start = next(c for c in calls if c[0] == "extended_plus_journal.py"
                         and c[3:5] == ["component-start", "run-1"])
    capture_path = pathlib.Path(binding_start[binding_start.index("--capture-path") + 1])
    assert capture_path.is_file() and "outcome=UNKNOWN" in capture_path.read_text(encoding="utf-8"), capture_path
    assert not any(c[0] == "extended_plus_journal.py" and c[3:5] == ["component-start", "run-1"]
                   and c[c.index("--component") + 1] != "Xray Host Binding" for c in calls), calls

    # Any failure after Host Binding has applied is not a harmless stage skip.
    # Even an inner exit 10 must become outer exit 11, otherwise install.sh
    # would record routing-protection as FAILED/NO_CHANGE despite prior changes.
    for inner_exit in ("10", "130"):
        code, log, _ = run_stage(
            base, 0, FAIL_NAME="server_guard.py", FAIL_ACTION="apply", FAIL_EXIT=inner_exit
        )
        calls = argv_calls(base)
        assert code == 11, (inner_exit, log)
        assert steps(calls) == previews + applies[:2], steps(calls)
        failed = next(c for c in calls if "component-fail" in c)
        assert "--recovery-required" in failed and not any("finish" in c for c in calls), failed
        assert "resolve-recovery run-1" in log, log

    # A failed scheduler configure must fail the outer routing stage after
    # the three already-applied components; it must never return success.
    for answer, extra in (
        (b"y\n1\n", {"FAIL_NAME": "source_auto_update.py", "FAIL_ACTION": "configure", "FAIL_EXIT": "1"}),
        (b"n\n", {"FAIL_NAME": "source_auto_update.py", "FAIL_ACTION": "configure", "FAIL_EXIT": "1"}),
    ):
        code, log, _ = run_stage(base, 0, tty_input=answer, **extra)
        calls = argv_calls(base)
        assert code == 11, (answer, log)
        configure = next(c for c in calls if c[0] == "source_auto_update.py" and c[1] == "configure")
        assert ("--enable" in configure) == answer.startswith(b"y"), configure
        journal_calls = [c for c in calls if c[0] == "extended_plus_journal.py"]
        assert any(c[3:5] == ["finish", "run-1"] for c in journal_calls), journal_calls

    # A missing IPv6 snapshot is stated, never presented as checked.
    code, log, _ = run_stage(base, 0, IPV6_EXIT="1")
    assert code == 0 and "пересечения IPv6 НЕ проверяются" in log, log



def check_exit_codes(base: pathlib.Path) -> None:
    # Before the first mutation, an operator cancellation keeps its original code.
    code, log, _ = run_stage(base, 0, CONFIRM_DECLINE="1")
    assert code == 10, (code, log)
    code, log, _ = run_stage(base, 0, CONFIRM_SIGNAL="1")
    assert code == 130, (code, log)

    # After the first mutation, neither cancellation code may look like NO_CHANGE.
    for inner_exit in ("10", "130"):
        code, log, _ = run_stage(
            base, 0, FAIL_NAME="protection_manager.py",
            FAIL_ACTION="client-source-preview", FAIL_EXIT=inner_exit
        )
        assert code == 11, (inner_exit, code, log)

    # A handled SIGINT after preparation starts is also fail-closed.
    code, log, _ = run_stage(
        base, 0, HANDLED_SIGNAL_AT="protection_manager.py:prepare-dlc-stage"
    )
    assert code == 11, (code, log)

    # A verified rollback remains distinct from an unknown component outcome.
    for outcome, recovery_required in (("ROLLED_BACK", False), ("UNKNOWN", True)):
        code, log, calls = run_stage(
            base, 0, HOST_BINDING_OUTCOME=outcome, HOST_BINDING_EXIT="130"
        )
        assert code == 11, (outcome, code, log)
        failed = next(
            c for c in argv_calls(base)
            if c[0] == "extended_plus_journal.py" and "component-fail" in c
        )
        assert ("--recovery-required" in failed) is recovery_required, (outcome, failed)


def check_unresolved_journal_blocks(base: pathlib.Path) -> None:
    """J-03: unresolved Extended+ state blocks before the first routing mutation."""
    build(base)
    journal_module = base / "lib" / "routing" / "extended_plus_journal.py"
    shutil.copy(ROOT / "lib" / "routing" / "extended_plus_journal.py", journal_module)
    shutil.copy(ROOT / "lib" / "journal_redaction.py", base / "lib" / "journal_redaction.py")

    state_root = base / "state"
    (state_root / "routing").chmod(0o700)
    state_root.chmod(0o700)
    etc = base / "etc"
    etc.mkdir()
    zone = etc / "ru.zone"
    ipv6 = etc / "ru6.zone"
    zone_bytes = b"198.51.100.0/24\\n"
    ipv6_bytes = b"2001:db8::/32\\n"
    zone.write_bytes(zone_bytes)
    ipv6.write_bytes(ipv6_bytes)

    # Seed a journal whose owner PID is known to be absent. Its next begin()
    # must classify it as RECOVERY_REQUIRED and reject a new run.
    seeded = subprocess.run(
        [sys.executable, str(journal_module), "--journal",
         str(state_root / "routing" / "extended-plus-journal.json"),
         "begin", "--profile", UUID, "--owner-pid", "2147483000"],
        text=True, capture_output=True, check=True
    )
    assert seeded.stdout.strip(), seeded
    code, log, calls = run_stage(base, 0)
    assert code == 1, (code, log)
    assert "manual reconciliation" in log.lower(), log
    assert zone.read_bytes() == zone_bytes, "RU-zone changed before unresolved journal was rejected"
    assert ipv6.read_bytes() == ipv6_bytes, "IPv6 RU-zone changed before unresolved journal was rejected"
    assert not any(
        c.startswith(("protection_manager.py ", "source_auto_update.py "))
        for c in calls
    ), calls
    assert not any(
        any(token in c for token in ("preview", "apply", "install-enable", "prepare-dlc-stage"))
        for c in calls
    ), calls
    # A blocked run is a hard failure, never the outer installer's harmless exit 10.
    assert code not in (10, 130), code


def main() -> None:
    with tempfile.TemporaryDirectory() as temp:
        base = pathlib.Path(temp)
        build(base)
        code, log, calls = run_stage(base, 0, SELECT_EXIT="1")
        assert any(c.startswith("profile_selector.py select") for c in calls), (calls, log)
        steps = [c.split()[1] for c in calls if c.startswith("protection_manager.py")]
        assert steps == [], (calls, log)
        # Profile selection is a read-only preflight and must fail before any
        # routing preparation or journal initialization.
        assert code != 0, log
        assert not any(word in c for c in calls for word in ("apply", "install-enable", "prepare-dlc-stage")), calls
        assert not any(c.startswith("chown root:root -- ") for c in calls), calls
        backups = base / "state" / "routing" / "backups"

        for dlc_exit in (1, 2, 3):
            code, log, calls = run_stage(base, dlc_exit)
            assert code != 0, log
            assert "Не удалось подготовить закреплённый источник" in log, log
            manager_calls = [c for c in calls if c.startswith("protection_manager.py")]
            assert manager_calls == ["protection_manager.py prepare-dlc-stage"], calls
            # The first preparation installs the initial snapshot with
            # install -o root; later runs may take the unchanged-snapshot
            # branch and invoke chown. Assert the durable artifact, not one
            # implementation-specific ownership command.
            assert (base / "etc" / "ru.zone").is_file(), calls
        check_profile_flow(base)
        check_exit_codes(base)
    with tempfile.TemporaryDirectory() as temp:
        check_unresolved_journal_blocks(pathlib.Path(temp))
    print("routing-protection staged DLC preparation tests passed.")


if __name__ == "__main__":
    main()
