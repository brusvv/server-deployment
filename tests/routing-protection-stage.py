#!/usr/bin/env python3
"""Run the real routing-protection module the way install.sh does: with a
controlling TTY while stage output goes through a pipe to the log."""
from __future__ import annotations

import os
import pathlib
import pty
import select
import shutil
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]

COMMON = '''require_root(){ :; }
die(){ printf 'ERROR: %s\\n' "$*" >&2; exit 1; }
info(){ printf 'INFO: %s\\n' "$*" >&2; }
warn(){ printf 'WARN: %s\\n' "$*" >&2; }
confirm(){ return 0; }
_ui_prompt_text(){ printf '%s' "$1"; }
'''
STUB = '''import os, sys
with open(os.environ["CALLS"], "a") as log:
    log.write(" ".join([os.path.basename(__file__)] + sys.argv[1:2]) + "\\n")
if sys.argv[1:2] == ["prepare-dlc-stage"]:
    print("stdout_is_tty=%s" % sys.stdout.isatty())
    sys.exit(int(os.environ.get("DLC_EXIT", "0")))
'''


def build(base: pathlib.Path) -> None:
    lib, routing, bin_dir = base / "lib", base / "lib" / "routing", base / "bin"
    for path in (routing, bin_dir, base / "modules"):
        path.mkdir(parents=True)
    shutil.copy(ROOT / "modules" / "12-routing-protection.sh", base / "modules")
    (lib / "common.sh").write_text(COMMON)
    for name in ("protection_manager.py", "client_protection.py", "nft_guard.py", "extended_plus_journal.py"):
        (routing / name).write_text(STUB)
    (lib / "remnawave_api.py").write_text(STUB)
    (routing / "__init__.py").write_text("")
    (routing / "server_guard.py").write_text(
        "class Z: raw_record_count = unique_network_count = 1; sha256 = 'x'\n"
        "def load_ru_zone(path): return Z()\n")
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


def run_stage(base: pathlib.Path, dlc_exit: int) -> tuple[int, str, list[str]]:
    calls = base / "calls"
    calls.write_text("")
    env = dict(os.environ, SD_ROOT=str(base), STATE_DIR=str(base / "state"), CALLS=str(calls),
               SD_RU_ZONE_FILE=str(base / "etc" / "ru.zone"), SD_LANGUAGE="ru", DLC_EXIT=str(dlc_exit),
               SD_MODE="run", SD_DRY_RUN="0", PATH=f"{base / 'bin'}:{os.environ['PATH']}")
    script = 'set -o pipefail; bash "$SD_ROOT/modules/12-routing-protection.sh" 2>&1 | tee "$SD_ROOT/run.log"'
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("bash", ["bash", "-c", script], env)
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


def main() -> None:
    with tempfile.TemporaryDirectory() as temp:
        base = pathlib.Path(temp)
        build(base)
        code, log, calls = run_stage(base, 0)
        assert "stdout_is_tty=False" in log, log
        steps = [c.split()[1] for c in calls if c.startswith("protection_manager.py")]
        assert steps == ["prepare-dlc-stage", "client-source-preview", "client-build"], (calls, log)
        # The stubbed Panel returns no profiles: the stage must fail, not succeed.
        assert code != 0, log
        assert not any(word in c for c in calls for word in ("apply", "install-enable")), calls
        backups = base / "state" / "routing" / "backups"

        code, log, calls = run_stage(base, 0)
        assert "уже актуальна" in log and not backups.exists(), log
        assert any(c.startswith("chown root:root -- ") for c in calls), calls

        for dlc_exit in (1, 2, 3):
            code, log, calls = run_stage(base, dlc_exit)
            assert code != 0, log
            assert "Не удалось подготовить закреплённый источник" in log, log
            manager_calls = [c for c in calls if c.startswith("protection_manager.py")]
            assert manager_calls == ["protection_manager.py prepare-dlc-stage"], calls
            assert any(c.startswith("chown root:root -- ") for c in calls), calls
    print("routing-protection staged DLC preparation tests passed.")


if __name__ == "__main__":
    main()
