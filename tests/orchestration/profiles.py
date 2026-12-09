#!/usr/bin/env python3
"""Shared paths and imports for installer orchestration tests."""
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

ROOT = pathlib.Path(__file__).resolve().parents[2]

def run_profile(inputs: str, fail_stage: str = "", optional_stages: str = "", optional_fail_stages: str = "", language: str = "ru", manual_stages: str = ""):
    with tempfile.TemporaryDirectory(prefix="installer-profile-test-") as tmp:
        fixture = pathlib.Path(tmp)
        (fixture / "installer").mkdir()
        (fixture / "installer" / "lang").mkdir()
        (fixture / "profiles" / "remnawave-standard").mkdir(parents=True)
        (fixture / "profiles" / "remnawave-extended").mkdir(parents=True)
        (fixture / "profiles" / "remnawave-extended-plus").mkdir(parents=True)
        (fixture / "profiles" / "remnawave-cascade").mkdir(parents=True)
        shutil.copy(ROOT / "installer" / "main.sh", fixture / "installer" / "main.sh")
        shutil.copy(ROOT / "installer" / "menu.sh", fixture / "installer" / "menu.sh")
        for lang in ("ru.sh", "en.sh"):
            shutil.copy(ROOT / "installer" / "lang" / lang, fixture / "installer" / "lang" / lang)
        for rel in (
            "profiles/remnawave-standard/profile.sh",
            "profiles/remnawave-extended/profile.sh",
            "profiles/remnawave-extended-plus/profile.sh",
            "profiles/remnawave-cascade/entry.sh",
            "profiles/remnawave-cascade/exit-panel.sh",
        ):
            shutil.copy(ROOT / rel, fixture / rel)

        log = fixture / "stages.log"
        profile_log = fixture / "profiles.log"
        runner = fixture / "install.sh"
        runner.write_text(
            """#!/usr/bin/env bash
set -Eeuo pipefail
stage=''
while (($#)); do
  case "$1" in
    --stage) shift; stage="$1" ;;
  esac
  shift
done
printf '%s\\n' "$stage" >> "$TEST_STAGE_LOG"
printf '%s\\n' "${SD_INSTALL_PROFILE:-}" >> "$TEST_PROFILE_LOG"
if [[ "$stage" == "$TEST_FAIL_STAGE" && -n "$TEST_FAIL_STAGE" ]]; then exit 42; fi
case " $TEST_OPTIONAL_FAIL_STAGES " in
  *" $stage "*) exit 11 ;;
esac
case " $TEST_OPTIONAL_STAGES " in
  *" $stage "*) exit 10 ;;
esac
case " $TEST_MANUAL_STAGES " in
  *" $stage "*) exit 12 ;;
esac
exit 0
""",
            encoding="utf-8",
        )
        runner.chmod(0o755)

        env = os.environ.copy()
        env.update(
            TEST_STAGE_LOG=str(log),
            TEST_PROFILE_LOG=str(profile_log),
            TEST_FAIL_STAGE=fail_stage,
            TEST_OPTIONAL_STAGES=optional_stages,
            TEST_OPTIONAL_FAIL_STAGES=optional_fail_stages,
            TEST_MANUAL_STAGES=manual_stages,
            SD_LANGUAGE=language,
        )
        pid, fd = pty.fork()
        if pid == 0:
            if os.geteuid() != 0:
                os.execvpe("sudo", ["sudo", "-n", "env", f"TEST_STAGE_LOG={log}", f"TEST_PROFILE_LOG={profile_log}", f"TEST_FAIL_STAGE={fail_stage}", f"TEST_OPTIONAL_STAGES={optional_stages}", f"TEST_OPTIONAL_FAIL_STAGES={optional_fail_stages}", f"TEST_MANUAL_STAGES={manual_stages}", f"SD_LANGUAGE={language}", "bash", str(fixture / "installer" / "main.sh")], env)
            os.execvpe("bash", ["bash", str(fixture / "installer" / "main.sh")], env)

        os.write(fd, inputs.encode())
        output = bytearray()
        status = None
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                readable, _, _ = select.select([fd], [], [], 0.1)
                if not readable:
                    continue
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                output.extend(chunk)
            except OSError:
                break
            waited, status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                break
        else:
            os.kill(pid, 9)
            raise AssertionError("installer menu timed out")

        # The loop may already have reaped the child. A second waitpid()
        # then raises ChildProcessError; if it returns (0, 0), the child is
        # still running and we must wait for its real exit status. Never
        # overwrite a previously captured non-zero status with the WNOHANG
        # placeholder status 0.
        try:
            waited, final_status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                status = final_status
            elif waited == 0:
                _, status = os.waitpid(pid, 0)
        except ChildProcessError:
            pass

        if status is None:
            raise AssertionError("installer child exit status was not collected")

        stages = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        profile_ids = profile_log.read_text(encoding="utf-8").splitlines() if profile_log.exists() else []
        return bytes(output).decode(errors="replace"), stages, profile_ids, os.waitstatus_to_exitcode(status)

def assert_case(name, inputs, expected, *, profile="", fail="", optional="", optional_fail="", manual="", expected_code=0, output_contains=()):
    output, stages, profile_ids, code = run_profile(inputs, fail, optional, optional_fail, manual_stages=manual)
    assert stages == expected, f"{name}: stages {stages!r} != {expected!r}\n{output}"
    if expected:
        expected_profiles = [profile] * len(expected)
        assert profile_ids == expected_profiles, f"{name}: profile context {profile_ids!r} != {expected_profiles!r}\n{output}"
    assert code == expected_code, f"{name}: exit {code} != {expected_code}\n{output}"
    for phrase in output_contains:
        assert phrase in output, f"{name}: missing output {phrase!r}\n{output}"


def run_routing_protection_module(auto_answer: str, schedule: str = "", *, fail_auto_update: bool = False):
    """Run the real Extended+ Routing & Protection module with fake external commands."""
    with tempfile.TemporaryDirectory(prefix="extended-plus-routing-test-") as tmp:
        fixture = pathlib.Path(tmp)
        (fixture / "lib").mkdir()
        (fixture / "modules").mkdir()
        (fixture / "fakebin").mkdir()
        (fixture / "lib" / "routing").mkdir()
        shutil.copy(ROOT / "lib" / "routing" / "extended_plus_journal.py", fixture / "lib" / "routing" / "extended_plus_journal.py")
        shutil.copy(ROOT / "modules" / "12-routing-protection.sh", fixture / "modules" / "12-routing-protection.sh")
        common = fixture / "lib" / "common.sh"
        common.write_text(
            """#!/usr/bin/env bash
require_root() { return 0; }
die() { printf 'DIE: %s\\n' "$*" >&2; exit 1; }
confirm() { return 0; }
info() { printf 'INFO: %s\\n' "$*"; }
warn() { printf 'WARN: %s\\n' "$*"; }
""",
            encoding="utf-8",
        )
        fake_python = fixture / "fakebin" / "python3"
        fake_python.write_text(
            """#!/usr/bin/env bash
if [[ "${1:-}" == "$SD_ROOT/lib/routing/extended_plus_journal.py" ]]; then
  exec "$REAL_PYTHON" "$@"
fi
printf '%s\\n' "$*" >> "$FAKE_PY_LOG"
case "$*" in
  *"list-config-profiles"*)
    printf 'CONFIG PROFILES\\n  1. Production\\n  2. StealConfig\\n'
    ;;
  *"source_auto_update.py configure --enable"*)
    if [[ "$FAIL_AUTO_UPDATE" == "1" ]]; then exit 9; fi
    ;;
esac
exit 0
""",
            encoding="utf-8",
        )
        fake_install = fixture / "fakebin" / "install"
        fake_install.write_text(
            """#!/usr/bin/env bash
set -Eeuo pipefail
mode=755
if [[ "${1:-}" == "-d" ]]; then
  shift
  while [[ "${1:-}" == -* ]]; do
    case "$1" in
      -m) shift; mode="$1" ;;
    esac
    shift
  done
  mkdir -p "$1"
  chmod "$mode" "$1"
else
  while [[ "${1:-}" == -* ]]; do
    case "$1" in
      -o|-g) shift ;;
      -m) shift; mode="$1" ;;
    esac
    shift
  done
  cp "$1" "$2"
  chmod "$mode" "$2"
fi
""",
            encoding="utf-8",
        )
        fake_curl = fixture / "fakebin" / "curl"
        fake_curl.write_text(
            """#!/usr/bin/env bash
while (($#)); do
  if [[ "$1" == "-o" ]]; then
    shift
    printf '# fake validated ru.zone fixture\\n' > "$1"
    exit 0
  fi
  shift
done
exit 2
""",
            encoding="utf-8",
        )
        fake_python.chmod(0o755)
        fake_curl.chmod(0o755)
        fake_install.chmod(0o755)
        zone = fixture / "etc" / "nftables.d" / "ru.zone"
        state = fixture / "state"
        log = fixture / "python-commands.log"
        env = os.environ.copy()
        env.update({
            "SD_ROOT": str(fixture),
            "STATE_DIR": str(state),
            "SD_RU_ZONE_FILE": str(zone),
            "FAKE_PY_LOG": str(log),
            "REAL_PYTHON": sys.executable,
            "FAIL_AUTO_UPDATE": "1" if fail_auto_update else "0",
            "PATH": str(fixture / "fakebin") + os.pathsep + env.get("PATH", ""),
        })
        pid, fd = pty.fork()
        if pid == 0:
            os.execvpe(
                "bash",
                ["bash", str(fixture / "modules" / "12-routing-protection.sh")],
                env,
            )

        output = bytearray()
        status = None
        deadline = time.time() + 15

        def read_until(marker: str) -> None:
            nonlocal status
            while marker not in output.decode(errors="replace"):
                if time.time() >= deadline:
                    raise AssertionError(
                        f"Timed out waiting for {marker!r}: " + output.decode(errors="replace")
                    )
                readable, _, _ = select.select([fd], [], [], 0.1)
                if readable:
                    try:
                        chunk = os.read(fd, 4096)
                    except OSError:
                        chunk = b""
                    if chunk:
                        output.extend(chunk)
                waited, child_status = os.waitpid(pid, os.WNOHANG)
                if waited == pid:
                    status = child_status
                    raise AssertionError(
                        f"Module exited before prompt {marker!r}: " + output.decode(errors="replace")
                    )

        def answer(marker: str, value: str) -> None:
            read_until(marker)
            os.write(fd, (value + "\n").encode())

        answer("Config Profile number [1-2]:", "2")
        answer("Confirm 'StealConfig' is active", "YES")
        answer("Enable automatic routing source refresh?", auto_answer)
        if auto_answer.lower() in {"y", "yes"}:
            answer("Schedule [1/2]:", schedule)

        while status is None and time.time() < deadline:
            try:
                readable, _, _ = select.select([fd], [], [], 0.1)
                if readable:
                    chunk = os.read(fd, 4096)
                    if chunk:
                        output.extend(chunk)
            except OSError:
                pass
            waited, child_status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                status = child_status
                break
        if status is None:
            os.kill(pid, 9)
            raise AssertionError(
                "Extended+ Routing & Protection module timed out: " + output.decode(errors="replace")
            )
        try:
            waited, final_status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                status = final_status
            elif waited == 0:
                _, status = os.waitpid(pid, 0)
        except ChildProcessError:
            pass
        rendered = bytes(output).decode(errors="replace")
        assert status is not None and os.waitstatus_to_exitcode(status) == 0, rendered
        commands = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        journal_path = state / "routing" / "extended-plus-journal.json"
        journal = json.loads(journal_path.read_text(encoding="utf-8")) if journal_path.exists() else None
        return rendered, commands, journal


def run():
    assert_case(
        "standard",
        "1\n1\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "validate"],
        profile="remnawave-standard",
        optional="api",
        output_contains=("Результат этапа api: пропущен", "SERVER DEPLOYMENT", "ГЛАВНОЕ МЕНЮ", "Установка", "СОСТОЯНИЕ СЕРВЕРА", "Одиночный сервер", "ПОДТВЕРЖДЕНИЕ УСТАНОВКИ", "До подтверждения изменения системы не выполняются"),
    )
    assert_case(
        "extended with optional skips",
        "1\n2\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "adapter", "mtproxyl", "haproxy", "validate", "warp-masque"],
        profile="remnawave-extended",
        optional="api mtproxyl haproxy warp-masque",
        output_contains=("Расширенная установка", "Результат этапа api: пропущен", "Результат этапа mtproxyl: пропущен", "Результат этапа haproxy: пропущен", "Результат этапа warp-masque: пропущен"),
    )
    assert_case(
        "Extended+ includes mandatory Routing & Protection",
        "1\n3\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "adapter", "mtproxyl", "haproxy", "validate", "routing-protection", "warp-masque"],
        profile="remnawave-extended-plus",
        optional="backup mtproxyl haproxy warp-masque",
        output_contains=("Extended+ — защита и whitelist", "╭─ 04/11", "Установка Remnawave", "routing-protection", "Результат этапа mtproxyl: пропущен", "Результат этапа haproxy: пропущен", "Результат этапа warp-masque: пропущен"),
    )
    assert_case(
        "adapter manual hand-off is reported without stopping Extended",
        "1\\n2\\n1\\n",
        ["preflight", "backup", "system", "remnawave", "api", "adapter", "mtproxyl", "haproxy", "validate", "warp-masque"],
        profile="remnawave-extended",
        optional="api mtproxyl haproxy warp-masque",
        manual="adapter",
        output_contains=("ручная настройка", "Требуют ручной настройки и проверки: adapter", "Результат этапа warp-masque: пропущен"),
    )
    assert_case(
        "optional API setup failure does not abort profile",
        "1\n1\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "validate"],
        profile="remnawave-standard",
        optional="api",
        optional_fail="api",
        output_contains=("необязательный этап api не выполнен", "Не удалось выполнить необязательные этапы: api", "Профиль не следует считать полностью развёрнутым"),
    )
    assert_case(
        "cascade Entry",
        "1\n4\n1\n1\n",
        ["preflight", "backup", "system", "validate"],
        profile="remnawave-cascade-entry",
        output_contains=("КАСКАДНАЯ УСТАНОВКА", "VPS A — Entry", "VPS B — Panel + Exit"),
    )
    assert_case(
        "cascade Panel + Exit",
        "1\n4\n2\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "adapter", "mtproxyl", "haproxy", "validate", "warp-masque"],
        profile="remnawave-cascade-exit-panel",
        optional="api mtproxyl haproxy warp-masque",
        output_contains=("Результат этапа api: пропущен", "Профиль не следует считать полностью развёрнутым",),
    )
    assert_case(
        "mandatory stage failure stops profile",
        "1\n1\n1\n",
        ["preflight", "backup", "system", "remnawave"],
        profile="remnawave-standard",
        fail="remnawave",
        expected_code=42,
        output_contains=("профиль остановлен",),
    )
    assert_case(
        "Extended+ Config Profile API is mandatory",
        "1\n3\n1\n",
        ["preflight", "backup", "system", "remnawave", "api"],
        profile="remnawave-extended-plus",
        optional="mtproxyl haproxy warp-masque",
        optional_fail="api",
        expected_code=11,
        output_contains=("профиль остановлен",),
    )
    assert_case(
        "Extended+ API cannot be skipped when no TTY is available",
        "1\n3\n1\n",
        ["preflight", "backup", "system", "remnawave", "api"],
        profile="remnawave-extended-plus",
        optional="api",
        expected_code=10,
        output_contains=("профиль остановлен",),
    )
    assert_case(
        "Extended+ Routing & Protection is mandatory",
        "1\n3\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "adapter", "mtproxyl", "haproxy", "validate", "routing-protection"],
        profile="remnawave-extended-plus",
        optional="mtproxyl haproxy warp-masque",
        fail="routing-protection",
        expected_code=42,
        output_contains=("профиль остановлен",),
    )
    assert_case(
        "decline profile confirmation",
        "1\n1\n2\n0\n0\n",
        [],
        output_contains=("Установщик закрыт",),
    )
    disabled_output, disabled_commands, disabled_journal = run_routing_protection_module("n")
    assert disabled_journal["runs"][-1]["status"] == "APPLIED"
    assert all(item["status"] == "APPLIED" for item in disabled_journal["runs"][-1]["components"].values())
    assert not any("source_auto_update.py configure --enable" in item for item in disabled_commands)
    assert "auto-update remains disabled" in disabled_output

    weekly_output, weekly_commands, weekly_journal = run_routing_protection_module("y", "1")
    assert weekly_journal["runs"][-1]["status"] == "APPLIED"
    assert any("source_auto_update.py configure --enable --schedule weekly" in item for item in weekly_commands)
    assert "auto-update enabled (weekly)" in weekly_output

    daily_output, daily_commands, daily_journal = run_routing_protection_module("y", "2")
    assert daily_journal["runs"][-1]["status"] == "APPLIED"
    assert any("source_auto_update.py configure --enable --schedule daily" in item for item in daily_commands)
    assert "auto-update enabled (daily)" in daily_output

    failed_output, failed_commands, failed_journal = run_routing_protection_module("y", "1", fail_auto_update=True)
    assert failed_journal["runs"][-1]["status"] == "APPLIED"
    assert any("source_auto_update.py configure --enable --schedule weekly" in item for item in failed_commands)
    assert "Could not enable the source auto-update timer" in failed_output

    english_output, _stages, _profiles, english_code = run_profile(
        "1\n1\n1\n", optional_stages="api", language="en"
    )
    assert english_code == 0, english_output
    for phrase in ("Starting profile:", "System preparation", "Stage api: skipped (optional).", "completed its required stages"):
        assert phrase in english_output, (phrase, english_output)
    print("Installer profile and Extended+ Routing & Protection tests passed.")


if __name__ == "__main__":
    run()
