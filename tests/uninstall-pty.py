#!/usr/bin/env python3
"""Isolated PTY acceptance for destructive component and self-removal flows.

All component paths live inside TemporaryDirectory fixtures. The self-removal
success path uses /opt/server-deployment only when that path is absent, points
it at a temporary fixture, and places a recording rm shim first in PATH. No
real project, service, Docker volume, log or state directory is deleted.
"""
from __future__ import annotations

import os
import pathlib
import pty
import select
import shlex
import shutil
import subprocess
import stat
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
COMPONENT_SCRIPT = ROOT / "modules" / "09-uninstall-components.sh"
SELF_SCRIPT = ROOT / "modules" / "10-uninstall-self.sh"
CANONICAL_PROJECT = pathlib.Path("/opt/server-deployment")


def privileged(command: list[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    args = command if os.geteuid() == 0 else ["sudo", "-n", *command]
    return subprocess.run(args, check=check, capture_output=True, text=True)


def write_executable(path: pathlib.Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def run_pty(
    script: pathlib.Path,
    payload: bytes,
    overrides: dict[str, str],
    *,
    timeout: float = 12.0,
) -> tuple[str, int]:
    env = os.environ.copy()
    env.update(overrides)
    env["TERM"] = "xterm-256color"
    env.pop("NO_COLOR", None)

    pid, fd = pty.fork()
    if pid == 0:
        command = ["bash", str(script)]
        if os.geteuid() == 0:
            os.execvpe("bash", command, env)
        explicit_env = [f"{key}={value}" for key, value in overrides.items()]
        explicit_env.extend(["TERM=xterm-256color"])
        explicit_env.append("PATH=" + env["PATH"])
        os.execvpe("sudo", ["sudo", "-n", "env", *explicit_env, *command], env)

    try:
        os.write(fd, payload)
    except OSError:
        pass

    output = bytearray()
    status: int | None = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            readable, _, _ = select.select([fd], [], [], 0.1)
            if readable:
                chunk = os.read(fd, 8192)
                if chunk:
                    output.extend(chunk)
        except OSError:
            pass

        waited, child_status = os.waitpid(pid, os.WNOHANG)
        if waited == pid:
            status = child_status
            # Drain anything already buffered after the child exits.
            while True:
                try:
                    readable, _, _ = select.select([fd], [], [], 0)
                    if not readable:
                        break
                    chunk = os.read(fd, 8192)
                    if not chunk:
                        break
                    output.extend(chunk)
                except OSError:
                    break
            break

    if status is None:
        os.kill(pid, 9)
        os.waitpid(pid, 0)
        raise AssertionError(
            f"{script.name} PTY flow timed out:\n{output.decode(errors='replace')}"
        )

    rendered = output.decode(errors="replace")
    return rendered, os.waitstatus_to_exitcode(status)


def make_shims(directory: pathlib.Path, log: pathlib.Path) -> None:
    write_executable(
        directory / "systemctl",
        """#!/bin/sh
case "$1" in
  list-unit-files)
    printf '%s\n' 'mtproxyl-haproxy.service enabled'
    ;;
  disable)
    printf 'systemctl %s\n' "$*" >> "$TEST_COMMAND_LOG"
    exit "${TEST_SYSTEMCTL_DISABLE_EXIT:-0}"
    ;;
  is-active)
    printf 'systemctl %s\n' "$*" >> "$TEST_COMMAND_LOG"
    exit "${TEST_SYSTEMCTL_ACTIVE_EXIT:-1}"
    ;;
  show)
    printf '\n'
    ;;
  daemon-reload)
    printf 'systemctl daemon-reload\n' >> "$TEST_COMMAND_LOG"
    ;;
  *)
    printf 'unexpected systemctl call: %s\n' "$*" >> "$TEST_COMMAND_LOG"
    exit 64
    ;;
esac
""",
    )
    write_executable(
        directory / "docker",
        """#!/bin/sh
if [ "$1" = compose ] && [ "$2" = version ]; then
  exit 0
fi
if [ "$1" = compose ] && [ "$2" = down ]; then
  printf 'docker %s\n' "$*" >> "$TEST_COMMAND_LOG"
  exit "${TEST_DOCKER_DOWN_EXIT:-0}"
fi
printf 'unexpected docker call: %s\n' "$*" >> "$TEST_COMMAND_LOG"
exit 64
""",
    )
    write_executable(
        directory / "rm",
        """#!/bin/sh
printf '%s\n' "$*" >> "$TEST_RM_LOG"
if [ "$TEST_RM_DELETE" = "1" ]; then
  after_separator=0
  for path in "$@"; do
    if [ "$path" = "--" ]; then
      after_separator=1
      continue
    fi
    if [ "$after_separator" = "1" ]; then
      case "$path" in
        "$TEST_SAFE_ROOT"/*) ;;
        *) printf 'refusing non-fixture rm target: %s\n' "$path" >&2; exit 64 ;;
      esac
    fi
  done
  exec /bin/rm "$@"
fi
exit 0
""",
    )


def make_component_fixture(base: pathlib.Path) -> tuple[dict[str, str], list[pathlib.Path], pathlib.Path]:
    root = base / "project"
    shims = base / "shims"
    shims.mkdir()
    log = base / "commands.log"
    log.touch()

    for item in ("lib", "config", "modules"):
        (root / item).mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "lib" / "common.sh", root / "lib" / "common.sh")
    shutil.copy2(ROOT / "lib" / "config.sh", root / "lib" / "config.sh")

    remnawave = base / "remnawave"
    mtproxyl = base / "mtproxyl"
    haproxy = base / "mtproxyl-haproxy"
    state = base / "state"
    warp_state = state / "warp-masque"
    outside = base / "must-survive"
    for directory in (remnawave, mtproxyl, haproxy, warp_state, outside):
        directory.mkdir(parents=True, exist_ok=True)

    (remnawave / "compose.yml").write_text("services: {}\n", encoding="utf-8")
    for directory in (mtproxyl, haproxy, warp_state, outside):
        (directory / "sentinel.txt").write_text("fixture\n", encoding="utf-8")

    (root / "config" / "ports.env").write_text(
        'SS_BRIDGE_ENABLED="0"\nSS_BRIDGE_PORT="9999"\n',
        encoding="utf-8",
    )
    services = {
        "REMNAWAVE_DIR": str(remnawave),
        "STATE_DIR": str(state),
        "MTProxyL_DIR": str(mtproxyl),
        "MTPROXYL_HAPROXY_DIR": str(haproxy),
        "WARP_STATE_DIR": str(warp_state),
        "HAPROXY_SERVICE": "mtproxyl-haproxy.service",
    }
    (root / "config" / "services.env").write_text(
        "".join(f"{key}={shlex.quote(value)}\n" for key, value in services.items()),
        encoding="utf-8",
    )
    make_shims(shims, log)
    env = {
        "SD_ROOT": str(root),
        "SD_LANGUAGE": "ru",
        "SD_MODE": "run",
        "SD_DRY_RUN": "0",
        "SD_ASSUME_YES": "0",
        "PATH": str(shims) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
        "TEST_COMMAND_LOG": str(log),
        "TEST_RM_LOG": str(base / "rm.log"),
        "TEST_SAFE_ROOT": str(base),
        "TEST_RM_DELETE": "1",
    }
    return env, [remnawave, mtproxyl, haproxy, warp_state, state], outside


def test_compose_failure_preserves_project_files() -> None:
    with tempfile.TemporaryDirectory(prefix="uninstall-compose-failure-") as tmp:
        base = pathlib.Path(tmp)
        env, targets, outside = make_component_fixture(base)
        env["TEST_DOCKER_DOWN_EXIT"] = "23"
        rendered, code = run_pty(
            COMPONENT_SCRIPT,
            b"y\nREMOVE\n",
            env,
        )
        command_log = pathlib.Path(env["TEST_COMMAND_LOG"]).read_text(encoding="utf-8")

        assert code != 0, (code, rendered)
        assert "docker compose down" in command_log, command_log
        assert all(path.exists() for path in targets), (targets, rendered)
        assert outside.exists(), "unrelated fixture path was removed"
        assert "systemctl disable --now mtproxyl-haproxy.service" in command_log, command_log
        assert "systemctl daemon-reload" not in command_log, command_log



def test_service_stop_failure_preserves_everything() -> None:
    for label, overrides in (
        ("disable-failed", {"TEST_SYSTEMCTL_DISABLE_EXIT": "17"}),
        ("still-active", {"TEST_SYSTEMCTL_ACTIVE_EXIT": "0"}),
        ("state-unknown", {"TEST_SYSTEMCTL_ACTIVE_EXIT": "2"}),
    ):
        with tempfile.TemporaryDirectory(prefix=f"uninstall-service-{label}-") as tmp:
            base = pathlib.Path(tmp)
            env, targets, outside = make_component_fixture(base)
            env.update(overrides)
            rendered, code = run_pty(COMPONENT_SCRIPT, b"y\nREMOVE\n", env)
            log = pathlib.Path(env["TEST_COMMAND_LOG"]).read_text(encoding="utf-8")
            assert code != 0, (label, code, rendered)
            assert all(path.exists() for path in targets), (label, targets)
            assert outside.exists(), label
            assert "docker compose down" not in log, (label, log)
            assert "systemctl daemon-reload" not in log, (label, log)

def test_component_removal() -> None:
    cases = (
        ("decline-n", b"n\n", "ru", False),
        ("decline-enter", b"\n", "ru", False),
        ("invalid-confirm", b"maybe\n", "ru", False),
        ("wrong-remove-phrase", b"y\nremove\n", "ru", False),
        ("accept-ru", b"y\nREMOVE\n", "ru", True),
        ("accept-ru-regional", b"y\nREMOVE\n", "ru_RU", True),
        ("accept-en", b"y\nREMOVE\n", "en", True),
    )
    for name, payload, language, should_delete in cases:
        with tempfile.TemporaryDirectory(prefix=f"uninstall-components-{name}-") as tmp:
            base = pathlib.Path(tmp)
            env, targets, outside = make_component_fixture(base)
            env["SD_LANGUAGE"] = language
            rendered, code = run_pty(COMPONENT_SCRIPT, payload, env)

            assert code == 0, (name, code, rendered)
            assert "[y/N]" in rendered, (name, rendered)
            assert ("УДАЛЕНИЕ КОМПОНЕНТОВ" in rendered) == language.lower().startswith("ru"), (name, rendered)
            is_russian = language.lower().startswith("ru")
            expected_prompt = (
                "Проверь список ресурсов. Продолжить удаление?"
                if is_russian else "Review the detected resources and continue?"
            )
            assert expected_prompt in rendered, (name, rendered)
            alternate_prompt = (
                "Review the detected resources and continue?"
                if is_russian else "Проверь список ресурсов. Продолжить удаление?"
            )
            assert alternate_prompt not in rendered, (name, rendered)
            command_log = pathlib.Path(env["TEST_COMMAND_LOG"]).read_text(encoding="utf-8")
            rm_log_path = pathlib.Path(env["TEST_RM_LOG"])
            rm_log = rm_log_path.read_text(encoding="utf-8") if rm_log_path.exists() else ""

            if should_delete:
                assert all(not path.exists() for path in targets), (name, targets)
                assert outside.exists(), f"{name}: unrelated fixture path was removed"
                assert "docker compose down" in command_log, (name, command_log)
                assert "--volumes" not in command_log and "--rmi" not in command_log, (name, command_log)
                assert "systemctl is-active --quiet mtproxyl-haproxy.service" in command_log, (name, command_log)
                assert "--volumes" not in command_log and "--rmi" not in command_log, (name, command_log)
                assert "systemctl is-active --quiet mtproxyl-haproxy.service" in command_log, (name, command_log)
                assert "systemctl disable --now mtproxyl-haproxy.service" in command_log, (name, command_log)
                assert "systemctl daemon-reload" in command_log, (name, command_log)
                assert "Removal cancelled" not in rendered and "Удаление отменено" not in rendered, (name, rendered)
            else:
                assert all(path.exists() for path in targets), (name, targets)
                assert outside.exists(), f"{name}: unrelated fixture path was removed"
                assert command_log == "", (name, command_log)
                assert rm_log == "", (name, rm_log)
                if language == "ru":
                    assert "Удаление отменено" in rendered, (name, rendered)
                    assert "Removal cancelled" not in rendered, (name, rendered)
                else:
                    assert "Removal cancelled" in rendered, (name, rendered)
                    assert "Удаление отменено" not in rendered, (name, rendered)


def make_self_fixture(base: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
    project = base / "project"
    (project / ".git").mkdir(parents=True)
    (project / "config").mkdir()
    (project / "lib").mkdir()
    (project / "install.sh").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    shutil.copy2(ROOT / "lib" / "common.sh", project / "lib" / "common.sh")
    state = base / "state"
    state.mkdir()
    (state / "secret-state-fixture.txt").write_text("fixture\n", encoding="utf-8")
    (project / "config" / "services.env").write_text(
        "STATE_DIR=/var/lib/server-deployment\n",
        encoding="utf-8",
    )
    rm_log = base / "rm.log"
    shims = base / "shims"
    shims.mkdir()
    write_executable(
        shims / "rm",
        """#!/bin/sh
printf '%s\n' "$*" >> "$TEST_RM_LOG"
exit 0
""",
    )
    write_executable(
        shims / "mountpoint",
        """#!/bin/sh
[ "$1" = "-q" ] || exit 2
shift
[ "$1" = "--" ] && shift
[ -n "${TEST_MOUNTPOINT_TARGET:-}" ] && [ "$1" = "$TEST_MOUNTPOINT_TARGET" ]
""",
    )
    write_executable(
        shims / "findmnt",
        """#!/bin/sh
if [ "${TEST_FINDMNT_FAIL:-0}" = "1" ]; then
  exit 1
fi
if [ "$TEST_FINDMNT_EMPTY" = "1" ]; then
  exit 0
fi
target=""
while [ "$#" -gt 0 ]; do
  if [ "$1" = "--target" ]; then
    shift
    target="${1:-}"
  fi
  shift
done
printf '/\n'
if [ -n "${TEST_FINDMNT_NESTED_TARGET:-}" ] && [ "$target" = "${TEST_FINDMNT_ROOT:-}" ]; then
  printf '%s\n' "$TEST_FINDMNT_NESTED_TARGET"
fi
""",
    )
    return project, shims, rm_log


def run_self_case(
    root: pathlib.Path,
    shims: pathlib.Path,
    rm_log: pathlib.Path,
    state: pathlib.Path,
    language: str,
    payload: bytes,
    mountpoint_target: str = "",
    findmnt_root: str = "",
    nested_mount_target: str = "",
    findmnt_fail: bool = False,
    findmnt_empty: bool = False,
) -> tuple[str, int]:
    env = {
        "SD_ROOT": str(root),
        "SD_LANGUAGE": language,
        "PATH": str(shims) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
        "TEST_RM_LOG": str(rm_log),
        "TEST_MOUNTPOINT_TARGET": mountpoint_target,
        "TEST_FINDMNT_ROOT": findmnt_root,
        "TEST_FINDMNT_NESTED_TARGET": nested_mount_target,
        "TEST_FINDMNT_FAIL": "1" if findmnt_fail else "0",
        "TEST_FINDMNT_EMPTY": "1" if findmnt_empty else "0",
    }
    script_text = SELF_SCRIPT.read_text(encoding="utf-8")
    for command in ("mountpoint", "findmnt", "rm"):
        script_text = script_text.replace(
            f"/usr/bin/{command}",
            str(shims / command),
        )
    test_script = shims.parent / "uninstall-self-test.sh"
    test_script.write_text(script_text, encoding="utf-8")
    test_script.chmod(0o755)
    return run_pty(test_script, payload, env)


def has_trusted_opt_parent() -> bool:
    try:
        info = os.lstat("/opt")
    except OSError:
        return False
    return (
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == 0
        and (info.st_mode & 0o022) == 0
    )


def test_untrusted_sd_root_is_rejected_before_source() -> None:
    with tempfile.TemporaryDirectory(prefix="uninstall-untrusted-root-") as tmp:
        base = pathlib.Path(tmp)
        evil_root = base / "evil-project"
        (evil_root / "lib").mkdir(parents=True)
        marker = base / "sourced-marker"
        (evil_root / "lib" / "common.sh").write_text(
            'printf "sourced\\n" >> "$TEST_EVIL_COMMON_SOURCE_MARKER"\n',
            encoding="utf-8",
        )
        shims = base / "shims"
        shims.mkdir()
        rm_log = base / "rm.log"
        env = {
            "SD_ROOT": str(evil_root),
            "SD_LANGUAGE": "en",
            "PATH": str(shims) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
            "TEST_RM_LOG": str(rm_log),
            "TEST_EVIL_COMMON_SOURCE_MARKER": str(marker),
        }
        rendered, code = run_pty(SELF_SCRIPT, b"", env)
        assert code != 0, (code, rendered)
        assert "non-default project path before loading project code" in rendered, rendered
        assert not marker.exists(), "attacker-controlled common.sh executed before the path gate"
        assert not rm_log.exists(), "untrusted SD_ROOT reached an rm side effect"

        # A symlink at the textual canonical path must also be rejected before
        # the helper beneath that symlink can execute.
        if pathlib.Path("/opt").is_dir() and not os.path.lexists(CANONICAL_PROJECT):
            privileged(["/bin/ln", "-s", str(evil_root), str(CANONICAL_PROJECT)])
            try:
                symlink_env = dict(env)
                symlink_env["SD_ROOT"] = str(CANONICAL_PROJECT)
                rendered, code = run_pty(SELF_SCRIPT, b"", symlink_env)
                assert code != 0, (code, rendered)
                assert "symlinked bootstrap path" in rendered, rendered
                assert not marker.exists(), "common.sh beneath canonical symlink executed"
                assert not rm_log.exists(), "canonical symlink reached an rm side effect"
            finally:
                if os.path.islink(CANONICAL_PROJECT):
                    privileged(["/bin/rm", "-f", str(CANONICAL_PROJECT)])


def test_unsafe_bootstrap_permissions_rejected_before_source() -> None:
    # Never replace or inspect an existing project installation.
    if not has_trusted_opt_parent() or os.path.lexists(CANONICAL_PROJECT):
        return

    with tempfile.TemporaryDirectory(prefix="uninstall-unsafe-bootstrap-") as tmp:
        base = pathlib.Path(tmp)
        evil_root = base / "evil-project"
        (evil_root / "lib").mkdir(parents=True)
        marker = base / "sourced-marker"
        common = evil_root / "lib" / "common.sh"
        common.write_text(
            'printf "sourced\\n" >> "$TEST_EVIL_COMMON_SOURCE_MARKER"\n',
            encoding="utf-8",
        )
        shims = base / "shims"
        shims.mkdir()
        rm_log = base / "rm.log"
        env = {
            "SD_ROOT": str(CANONICAL_PROJECT),
            "SD_LANGUAGE": "en",
            "PATH": str(shims) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
            "TEST_RM_LOG": str(rm_log),
            "TEST_EVIL_COMMON_SOURCE_MARKER": str(marker),
        }

        privileged(["/bin/mkdir", "-p", str(CANONICAL_PROJECT / "lib"), str(CANONICAL_PROJECT / "config")])
        try:
            privileged(["/bin/cp", str(common), str(CANONICAL_PROJECT / "lib" / "common.sh")])
            privileged(["/bin/chmod", "0777", str(CANONICAL_PROJECT)])
            rendered, code = run_pty(SELF_SCRIPT, b"", env)
            assert code != 0, (code, rendered)
            assert "untrusted owner/permissions" in rendered, rendered
            assert not marker.exists(), "world-writable project root allowed common.sh to execute"
            assert not rm_log.exists(), "unsafe bootstrap root reached rm"

            privileged(["/bin/chmod", "0755", str(CANONICAL_PROJECT)])
            privileged(["/bin/chmod", "0777", str(CANONICAL_PROJECT / "lib")])
            rendered, code = run_pty(SELF_SCRIPT, b"", env)
            assert code != 0, (code, rendered)
            assert "untrusted owner/permissions" in rendered, rendered
            assert not marker.exists(), "group/world-writable lib directory allowed common.sh to execute"

            privileged(["/bin/chmod", "0755", str(CANONICAL_PROJECT / "lib")])
            privileged(["/bin/chmod", "0666", str(CANONICAL_PROJECT / "lib" / "common.sh")])
            rendered, code = run_pty(SELF_SCRIPT, b"", env)
            assert code != 0, (code, rendered)
            assert "untrusted owner/permissions" in rendered, rendered
            assert not marker.exists(), "writable common.sh was sourced"

            # A symlinked services.env is rejected before common.sh is sourced.
            privileged(["/bin/chmod", "0644", str(CANONICAL_PROJECT / "lib" / "common.sh")])
            services_target = base / "services.env"
            services_target.write_text(
                'printf "services sourced\\n" >> "$TEST_EVIL_COMMON_SOURCE_MARKER"\n',
                encoding="utf-8",
            )
            privileged(["/bin/ln", "-s", str(services_target), str(CANONICAL_PROJECT / "config" / "services.env")])
            rendered, code = run_pty(SELF_SCRIPT, b"", env)
            assert code != 0, (code, rendered)
            assert "symlinked bootstrap path" in rendered, rendered
            assert not marker.exists(), "services.env symlink or common.sh was sourced"
            assert not rm_log.exists(), "symlinked services.env reached rm"
        finally:
            privileged(["/bin/rm", "-rf", str(CANONICAL_PROJECT)])


def test_self_removal() -> None:
    with tempfile.TemporaryDirectory(prefix="uninstall-self-") as tmp:
        base = pathlib.Path(tmp)
        project, shims, rm_log = make_self_fixture(base)
        state = base / "state"
        owns_canonical_path = has_trusted_opt_parent() and not os.path.lexists(CANONICAL_PROJECT)

        if owns_canonical_path:
            privileged(["/bin/mkdir", "-p", str(CANONICAL_PROJECT)])
            privileged(["/bin/cp", "-r", str(project) + "/.", str(CANONICAL_PROJECT)])
            project = CANONICAL_PROJECT
            test_root = CANONICAL_PROJECT
        else:
            # Never create or mutate the canonical root if its parent is not
            # root-owned and protected, or if an installation already exists.
            test_root = project

        try:
            if not owns_canonical_path:
                if os.path.lexists(CANONICAL_PROJECT):
                    # An existing installation is never touched. Only exercise
                    # the non-canonical SD_ROOT early refusal.
                    rendered, code = run_self_case(test_root, shims, rm_log, state, "en", b"DELETE\n")
                    assert code == 1, (code, rendered)
                    assert "non-default project path before loading project code" in rendered, rendered
                else:
                    # On hosted runners /opt can be owned by the runner account.
                    # The privileged entrypoint must refuse that parent before
                    # reading any project-controlled helper.
                    env = {
                        "SD_ROOT": str(CANONICAL_PROJECT),
                        "SD_LANGUAGE": "en",
                        "PATH": str(shims) + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin"),
                        "TEST_RM_LOG": str(rm_log),
                    }
                    rendered, code = run_pty(SELF_SCRIPT, b"DELETE\n", env)
                    assert code == 1, (code, rendered)
                    assert "untrusted owner/permissions: /opt" in rendered, rendered
                assert not rm_log.exists() or rm_log.read_text(encoding="utf-8") == "", rendered
                assert project.exists() and state.exists(), rendered
                return

            # Custom state paths must fail closed before prompting or deletion.
            custom_config = test_root / "config" / "services.env"
            custom_override = base / "services-custom.env"
            custom_override.write_text(f"STATE_DIR={shlex.quote(str(state))}\n", encoding="utf-8")
            privileged(["/bin/cp", str(custom_override), str(custom_config)])
            rendered, code = run_self_case(test_root, shims, rm_log, state, "en", b"DELETE\n")
            assert code == 1, (code, rendered)
            assert "non-canonical STATE_DIR" in rendered, rendered
            assert not rm_log.exists() or rm_log.read_text(encoding="utf-8") == "", rendered
            assert state.exists() and project.exists(), rendered
            default_override = base / "services-default.env"
            default_override.write_text("STATE_DIR=/var/lib/server-deployment\n", encoding="utf-8")
            privileged(["/bin/cp", str(default_override), str(custom_config)])

            # Simulate a mount point without touching the host mount table.
            rm_log.unlink(missing_ok=True)
            rendered, code = run_self_case(
                test_root, shims, rm_log, state, "en", b"DELETE\n",
                mountpoint_target="/var",
            )
            assert code == 1, (code, rendered)
            assert "refusing to remove a mount point" in rendered, rendered
            assert not rm_log.exists() or rm_log.read_text(encoding="utf-8") == "", rendered
            assert state.exists() and project.exists(), rendered

            # Same-filesystem bind mount nested below the project root must be
            # rejected; rm --one-file-system alone is not sufficient.
            rm_log.unlink(missing_ok=True)
            rendered, code = run_self_case(
                test_root, shims, rm_log, state, "en", b"DELETE\n",
                findmnt_root="/opt/server-deployment",
                nested_mount_target="/opt/server-deployment/mounted-state",
            )
            assert code == 1, (code, rendered)
            assert "nested mount point detected" in rendered, rendered
            assert not rm_log.exists() or rm_log.read_text(encoding="utf-8") == "", rendered
            assert state.exists() and project.exists(), rendered

            # Unknown mount inventory is not interpreted as an empty mount tree.
            rm_log.unlink(missing_ok=True)
            rendered, code = run_self_case(
                test_root, shims, rm_log, state, "en", b"DELETE\n",
                findmnt_fail=True,
            )
            assert code == 1, (code, rendered)
            assert "unable to enumerate nested mounts" in rendered, rendered
            assert not rm_log.exists() or rm_log.read_text(encoding="utf-8") == "", rendered
            assert state.exists() and project.exists(), rendered

            # An empty successful query is still an incomplete inventory.
            rm_log.unlink(missing_ok=True)
            rendered, code = run_self_case(
                test_root, shims, rm_log, state, "en", b"DELETE\n",
                findmnt_empty=True,
            )
            assert code == 1, (code, rendered)
            assert "mount inventory returned no targets" in rendered, rendered
            assert not rm_log.exists() or rm_log.read_text(encoding="utf-8") == "", rendered
            assert state.exists() and project.exists(), rendered

            for language in ("ru", "ru_RU", "en"):
                for label, payload in (("enter", b"\n"), ("wrong-case", b"delete\n"), ("wrong-word", b"REMOVE\n")):
                    rm_log.unlink(missing_ok=True)
                    rendered, code = run_self_case(test_root, shims, rm_log, state, language, payload)
                    assert code == 0, (language, label, code, rendered)
                    assert "DELETE" in rendered, (language, label, rendered)
                    assert not rm_log.exists() or rm_log.read_text(encoding="utf-8") == "", (language, label)
                    assert state.exists(), (language, label)
                    assert project.exists(), (language, label)

                rm_log.unlink(missing_ok=True)
                rendered, code = run_self_case(test_root, shims, rm_log, state, language, b"DELETE\n")
                assert code == 0, (language, code, rendered)
                calls = rm_log.read_text(encoding="utf-8").splitlines()
                assert len(calls) == 2, calls
                assert calls[0] == f"-rf --one-file-system -- {CANONICAL_PROJECT}", calls
                assert "/var/log/server-deployment" in calls[1], calls
                assert "/var/lib/server-deployment" not in "\n".join(calls), calls
                assert "/var/backups/server-deployment" not in "\n".join(calls), calls
                assert (
                    "STATE_DIR and backups were preserved" in rendered
                    or "STATE_DIR и резервные копии сохранены" in rendered
                ), rendered
                assert project.exists() and state.exists(), "rm shim must prevent real deletion"
        finally:
            if owns_canonical_path and os.path.isdir(CANONICAL_PROJECT) and not os.path.islink(CANONICAL_PROJECT):
                privileged(["/bin/rm", "-rf", str(CANONICAL_PROJECT)])


def test_component_removal_fails_closed_without_ownership() -> None:
    with tempfile.TemporaryDirectory(prefix="uninstall-no-ownership-") as tmp:
        base = pathlib.Path(tmp)
        env, targets, outside = make_component_fixture(base)
        rendered, code = run_pty(COMPONENT_SCRIPT, b"", env)
        log = pathlib.Path(env["TEST_COMMAND_LOG"]).read_text(encoding="utf-8")
        assert code != 0, (code, rendered)
        assert "владение ресурсами пока нельзя подтвердить" in rendered, rendered
        assert all(path.exists() for path in targets), (targets, rendered)
        assert outside.exists(), "unrelated fixture path was removed"
        assert log == "", f"uninstall performed a side effect before ownership proof: {log}"


def main() -> None:
    test_component_removal_fails_closed_without_ownership()
    test_untrusted_sd_root_is_rejected_before_source()
    test_unsafe_bootstrap_permissions_rejected_before_source()
    test_self_removal()
    print("Destructive uninstall PTY safety tests passed.")


if __name__ == "__main__":
    main()
