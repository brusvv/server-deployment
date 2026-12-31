#!/usr/bin/env python3
"""Shared paths and imports for installer orchestration tests."""
from __future__ import annotations

import atexit
import os
import pathlib
import pty
import select
import shutil
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]

def _cleanup_profile_state(path: pathlib.Path) -> None:
    if os.geteuid() == 0:
        shutil.rmtree(path, ignore_errors=True)
    else:
        subprocess.run(["sudo", "-n", "rm", "-rf", "--", str(path)],
                       check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

def run_profile(inputs: str, fail_stage: str = "", optional_stages: str = "", optional_fail_stages: str = "", manual_stages: str = "", language: str = "ru"):
    with tempfile.TemporaryDirectory(prefix="installer-profile-test-") as tmp:
        fixture = pathlib.Path(tmp)
        state_dir = pathlib.Path("/tmp") / f"sd-installer-profile-journal-{os.getpid()}-{fixture.name}"
        atexit.register(_cleanup_profile_state, state_dir)
        (fixture / "installer").mkdir()
        (fixture / "installer" / "lang").mkdir()
        (fixture / "config").mkdir()
        # The real interactive runner now performs the same read-only
        # fresh-install admission check as production. This profile-orchestration
        # fixture exercises menu/stage policy, so provide an isolated no-op guard
        # rather than querying the CI host's Docker daemon or component paths.
        (fixture / "lib").mkdir()
        for name in ("common.sh", "config.sh", "durable_fs.py",
                     "journal_redaction.py", "installer_execution_journal.py",
                     "installer_execution_journal_cli.py"):
            shutil.copy(ROOT / "lib" / name, fixture / "lib" / name)
        (fixture / "config" / "ports.env").write_text(
            'PUBLIC_HTTP_PORT="80"\nPUBLIC_HTTPS_PORT="443"\n'
            'SS_BRIDGE_ENABLED="0"\nSS_BRIDGE_PORT="9999"\n', encoding="utf-8"
        )
        (fixture / "config" / "services.env").write_text(
            f'BACKUP_DIR="/tmp/unused-backups"\nSTATE_DIR="{state_dir}"\n', encoding="utf-8"
        )
        (fixture / "lib" / "egamesapi-install-state.sh").write_text(
            "#!/usr/bin/env bash\negamesapi_install_state_check() { return 0; }\n",
            encoding="utf-8",
        )
        (fixture / "profiles" / "remnawave-standard").mkdir(parents=True)
        (fixture / "profiles" / "remnawave-extended").mkdir(parents=True)
        (fixture / "profiles" / "remnawave-extended-plus").mkdir(parents=True)
        (fixture / "profiles" / "remnawave-cascade").mkdir(parents=True)
        shutil.copy(ROOT / "installer" / "main.sh", fixture / "installer" / "main.sh")
        shutil.copy(ROOT / "installer" / "menu.sh", fixture / "installer" / "menu.sh")
        shutil.copy(ROOT / "installer" / "domain-wizard.sh", fixture / "installer" / "domain-wizard.sh")
        for lang in ("ru.sh", "en.sh"):
            shutil.copy(ROOT / "installer" / "lang" / lang, fixture / "installer" / "lang" / lang)
        (fixture / "config" / "domains.env").write_text(
            'PANEL_DOMAIN="panel.example.com"\n'
            'SUBSCRIPTION_DOMAIN="sub.example.com"\n'
            'SELFSTEAL_DOMAIN="node.example.com"\n'
            'SELFMASK_DOMAIN="mask.example.com"\n'
            'WEB_DOMAIN="web.example.com"\n'
            'REMNAWAVE_SNI_DOMAINS="panel.example.com,sub.example.com,node.example.com"\n'
            'HTTP_REDIRECT_DOMAINS=""\n',
            encoding="utf-8",
        )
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
case " $TEST_MANUAL_STAGES " in
  *" $stage "*) exit 12 ;;
esac
case " $TEST_OPTIONAL_STAGES " in
  *" $stage "*) exit 10 ;;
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
            STATE_DIR=str(state_dir),
            PYTHONDONTWRITEBYTECODE="1",
        )
        pid, fd = pty.fork()
        if pid == 0:
            if os.geteuid() != 0:
                os.execvpe("sudo", ["sudo", "-n", "env", f"TEST_STAGE_LOG={log}", f"TEST_PROFILE_LOG={profile_log}", f"TEST_FAIL_STAGE={fail_stage}", f"TEST_OPTIONAL_STAGES={optional_stages}", f"TEST_OPTIONAL_FAIL_STAGES={optional_fail_stages}", f"TEST_MANUAL_STAGES={manual_stages}", f"SD_LANGUAGE={language}", f"STATE_DIR={state_dir}", "PYTHONDONTWRITEBYTECODE=1", "bash", str(fixture / "installer" / "main.sh")], env)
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
    if profile and profile != "remnawave-cascade-entry":
        # Keep pre-populated domains, decline all-host redirects, and accept the summary.
        inputs += "\n" * 6 + "n\n\ny\n"
    output, stages, profile_ids, code = run_profile(inputs, fail, optional, optional_fail, manual)
    assert stages == expected, f"{name}: stages {stages!r} != {expected!r}\n{output}"
    if expected:
        expected_profiles = [profile] * len(expected)
        assert profile_ids == expected_profiles, f"{name}: profile context {profile_ids!r} != {expected_profiles!r}\n{output}"
    assert code == expected_code, f"{name}: exit {code} != {expected_code}\n{output}"
    for phrase in output_contains:
        assert phrase in output, f"{name}: missing output {phrase!r}\n{output}"


def run_routing_protection_module(auto_answer: str, schedule: str = "", *, fail_auto_update: bool = False, expected_exit: int = 0):
    """Run the real Extended+ Routing & Protection module with fake external commands."""
    with tempfile.TemporaryDirectory(prefix="extended-plus-routing-test-") as tmp:
        fixture = pathlib.Path(tmp)
        (fixture / "lib").mkdir()
        (fixture / "modules").mkdir()
        (fixture / "fakebin").mkdir()
        shutil.copy(ROOT / "modules" / "12-routing-protection.sh", fixture / "modules" / "12-routing-protection.sh")
        common = fixture / "lib" / "common.sh"
        common.write_text(
            """#!/usr/bin/env bash
_ui_prompt_text() { printf '%s' "$1"; }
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
printf '%s\\n' "$*" >> "$FAKE_PY_LOG"
case "$*" in
  *"profile_selector.py select"*)
    while (($#)); do
      if [[ "$1" == "--result-file" ]]; then
        printf '22222222-2222-4222-8222-222222222222\\nStealConfig\\nXRAY_JSON\\n22222222-2222-4222-8222-222222222222\\n' > "$2"
      fi
      shift
    done
    ;;
  *"extended_plus_journal.py"*)
    if [[ "$*" == *" begin "* ]]; then
      printf 'fixture-extended-plus-run\\n'
    fi
    ;;
  *"host_binding_cli.py apply"*)
    while (($#)); do
      if [[ "$1" == "--result-file" ]]; then
        printf 'outcome=APPLIED\\nbackup=/tmp/host-binding-fixture-backup.json\\n' > "$2"
      fi
      shift
    done
    ;;
  *"source_auto_update.py configure"*)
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
        (state / "routing").mkdir(parents=True)
        log = fixture / "python-commands.log"
        env = os.environ.copy()
        env.update({
            "SD_ROOT": str(fixture),
            "STATE_DIR": str(state),
            "SD_RU_ZONE_FILE": str(zone),
            "FAKE_PY_LOG": str(log),
            "FAIL_AUTO_UPDATE": "1" if fail_auto_update else "0",
            # This PTY fixture asserts Russian prompt text; do not inherit host locale.
            "SD_LANGUAGE": "ru",
            "SD_INSTALL_RUN_ID": "11111111-1111-4111-8111-111111111111",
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

        answer("не изменяются. [y/N]:", auto_answer)
        if auto_answer.lower() in {"y", "yes"}:
            answer("Периодичность [1/2]:", "1" if schedule == "1" else "2")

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
        assert status is not None and os.waitstatus_to_exitcode(status) == expected_exit, rendered
        commands = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        return rendered, commands


def assert_extended_plus_journal_sequence(commands):
    """The journals must be linked before the first routing preparation mutation."""
    expected = [
        "profile_selector.py select",
        "profile_selector.py verify",
        "begin --profile 22222222-2222-4222-8222-222222222222",
        "installer_execution_journal_cli.py link",
        "source_auto_update.py prepare-ipv6-zone",
        "prepare-dlc-stage",
        "host_binding_cli.py preview",
        "server_guard.py preview",
        "nft_guard.py preview",
        "profile_selector.py verify",
        "component-start fixture-extended-plus-run --component Xray Host Binding",
        "host_binding_cli.py apply",
        "component-success fixture-extended-plus-run --component Xray Host Binding",
        "install-preview",
        "component-start fixture-extended-plus-run --component Client Whitelist",
        "client_protection.py install-enable",
        "component-success fixture-extended-plus-run --component Client Whitelist",
        "component-start fixture-extended-plus-run --component Xray Server Guard",
        "server_guard.py apply",
        "component-success fixture-extended-plus-run --component Xray Server Guard",
        "component-start fixture-extended-plus-run --component nftables Guard",
        "nft_guard.py apply",
        "component-success fixture-extended-plus-run --component nftables Guard",
        "finish fixture-extended-plus-run",
    ]
    positions = []
    cursor = 0
    for token in expected:
        match = next(
            (index for index in range(cursor, len(commands)) if token in commands[index]),
            None,
        )
        assert match is not None, (token, cursor, commands)
        positions.append(match)
        cursor = match + 1
    assert positions == sorted(positions), (expected, positions, commands)


def run():
    # The explicit profile-stage entrypoint must preserve exit 10 from
    # modules/15-proxy-stack.sh so installer/main.sh can report a real skip.
    install_source = (ROOT / "install.sh").read_text(encoding="utf-8")
    assert 'proxy-stack) run_stage "$STAGE" 15-proxy-stack.sh;;' in install_source
    assert 'proxy-stack) run_optional_stage "$STAGE" 15-proxy-stack.sh;;' not in install_source
    assert_case(
        "standard",
        "1\n1\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "validate"],
        profile="remnawave-standard",
        optional="api",
        output_contains=("Этап «Авторизация Remnawave API» пропущен (необязательный).", "SERVER DEPLOYMENT", "ГЛАВНОЕ МЕНЮ", "Установка", "СОСТОЯНИЕ СЕРВЕРА", "Одиночный сервер", "ПОДТВЕРЖДЕНИЕ УСТАНОВКИ", "До подтверждения изменения системы не выполняются"),
    )
    assert_case(
        "extended with optional skips",
        "1\n2\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "proxy-stack", "validate", "warp-masque"],
        profile="remnawave-extended",
        optional="api proxy-stack warp-masque",
        output_contains=("Расширенная установка", "Этап «Авторизация Remnawave API» пропущен (необязательный).", "Этап «Входящий прокси MTProxyL + HAProxy» пропущен (необязательный).", "Этап «Cloudflare WARP / MASQUE» пропущен (необязательный)."),
    )
    assert_case(
        "adapter MANUAL_REQUIRED propagates through proxy-stack without false success",
        "1\n2\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "proxy-stack", "validate", "warp-masque"],
        profile="remnawave-extended",
        optional="api proxy-stack warp-masque",
        manual="proxy-stack",
        output_contains=(
            "Этап «Входящий прокси MTProxyL + HAProxy» требует ручной проверки",
            "Требуют ручной настройки и проверки: Входящий прокси MTProxyL + HAProxy",
            "Профиль не следует считать полностью развёрнутым",
        ),
    )
    assert_case(
        "Extended+ includes mandatory Routing & Protection",
        "1\n3\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "proxy-stack", "validate", "routing-protection", "warp-masque"],
        profile="remnawave-extended-plus",
        optional="backup proxy-stack warp-masque",
        output_contains=("Extended+ — защита сервера и клиентов", "╭─ 04/09", "Установка Remnawave", "Маршрутизация и защита", "Этап «Резервное копирование» пропущен (необязательный).", "Этап «Входящий прокси MTProxyL + HAProxy» пропущен (необязательный).", "Этап «Cloudflare WARP / MASQUE» пропущен (необязательный)."),
    )
    assert_case(
        "optional API failure with uncertain effects stops for reconciliation",
        "1\n1\n1\n",
        ["preflight", "backup", "system", "remnawave", "api"],
        profile="remnawave-standard",
        optional="api",
        optional_fail="api",
        expected_code=11,
        output_contains=("установка остановлена",),
    )
    assert_case(
        "cascade Entry",
        "1\n4\n1\n1\n",
        ["preflight", "backup", "system", "validate"],
        profile="remnawave-cascade-entry",
        output_contains=("КАСКАДНАЯ УСТАНОВКА", "VPS A — входной узел", "Входной сервер", "VPS B — панель + выходной узел", "Панель Remnawave и зарубежный выходной сервер"),
    )
    assert_case(
        "cascade Panel + Exit",
        "1\n4\n2\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "proxy-stack", "validate", "warp-masque"],
        profile="remnawave-cascade-exit-panel",
        optional="api proxy-stack warp-masque",
        output_contains=("Этап «Авторизация Remnawave API» пропущен (необязательный).", "Профиль не следует считать полностью развёрнутым",),
    )
    assert_case(
        "mandatory stage failure stops profile",
        "1\n1\n1\n",
        ["preflight", "backup", "system", "remnawave"],
        profile="remnawave-standard",
        fail="remnawave",
        expected_code=42,
        output_contains=("установка остановлена",),
    )
    assert_case(
        "Extended+ Config Profile API is mandatory",
        "1\n3\n1\n",
        ["preflight", "backup", "system", "remnawave", "api"],
        profile="remnawave-extended-plus",
        optional="proxy-stack warp-masque",
        optional_fail="api",
        expected_code=11,
        output_contains=("установка остановлена",),
    )
    assert_case(
        "Extended+ API cannot be skipped when no TTY is available",
        "1\n3\n1\n",
        ["preflight", "backup", "system", "remnawave", "api"],
        profile="remnawave-extended-plus",
        optional="api",
        expected_code=10,
        output_contains=("установка остановлена",),
    )
    assert_case(
        "Extended+ Routing & Protection is mandatory",
        "1\n3\n1\n",
        ["preflight", "backup", "system", "remnawave", "api", "proxy-stack", "validate", "routing-protection"],
        profile="remnawave-extended-plus",
        optional="proxy-stack warp-masque",
        fail="routing-protection",
        expected_code=42,
        output_contains=("установка остановлена",),
    )
    assert_case(
        "decline profile confirmation",
        "1\n1\n2\n0\n0\n",
        [],
        output_contains=("Установщик закрыт",),
    )
    disabled_output, disabled_commands = run_routing_protection_module("n")
    assert_extended_plus_journal_sequence(disabled_commands)
    assert not any("source_auto_update.py configure --enable" in item for item in disabled_commands)
    assert "Автоматическое обновление источников оставлено выключенным" in disabled_output

    cyrillic_output, cyrillic_commands = run_routing_protection_module("д")
    assert not any("source_auto_update.py configure --enable" in item for item in cyrillic_commands)
    assert "Ответ не распознан. Используй y или n." in cyrillic_output
    assert "Автоматическое обновление источников оставлено выключенным" in cyrillic_output

    weekly_output, weekly_commands = run_routing_protection_module("y", "1")
    assert any("source_auto_update.py configure --enable --schedule weekly" in item for item in weekly_commands)
    assert "Автоматическое обновление источников включено (weekly)" in weekly_output

    daily_output, daily_commands = run_routing_protection_module("y", "2")
    assert any("source_auto_update.py configure --enable --schedule daily" in item for item in daily_commands)
    assert "Автоматическое обновление источников включено (daily)" in daily_output

    failed_output, failed_commands = run_routing_protection_module("y", "1", fail_auto_update=True, expected_exit=11)
    assert any("source_auto_update.py configure --enable --schedule weekly" in item for item in failed_commands)
    assert "Не удалось включить таймер автообновления источников" in failed_output
    assert "состояние таймера автообновления не подтверждено" in failed_output

    failed_disable_output, failed_disable_commands = run_routing_protection_module("n", fail_auto_update=True, expected_exit=11)
    assert any("source_auto_update.py configure --disable" in item for item in failed_disable_commands)
    assert "Не удалось подтвердить отключение таймера" in failed_disable_output

    english_output, _stages, _profiles, english_code = run_profile(
        "1\n1\n1\n" + "\n" * 6 + "n\n\ny\n",
        optional_stages="api",
        language="en",
    )
    assert english_code == 0, english_output
    for phrase in ("Starting profile:", "System preparation", "Stage Remnawave API authorization: skipped (optional).", "completed its required stages"):
        assert phrase in english_output, (phrase, english_output)
    print("Installer profile and Extended+ Routing & Protection tests passed.")


if __name__ == "__main__":
    run()
