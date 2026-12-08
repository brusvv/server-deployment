#!/usr/bin/env python3
"""Behavioral PTY test for the MTProxyL interactive installer hand-off."""
from __future__ import annotations
import os
import pathlib
import pty
import select
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def fixture(tmp: pathlib.Path):
    root = tmp / "repo"
    (root / "lib").mkdir(parents=True)
    (root / "modules").mkdir()
    (root / "bin").mkdir()
    (root / "lib" / "common.sh").write_text(
        """#!/usr/bin/env bash
set -Eeuo pipefail
require_root() { :; }
die() { printf 'ERROR: %s\\n' "$*" >&2; exit 1; }
warn() { printf 'WARN: %s\\n' "$*" >&2; }
info() { printf 'INFO: %s\\n' "$*" >&2; }
err() { printf 'ERROR: %s\\n' "$*" >&2; }
confirm() { return 0; }
""", encoding="utf-8")
    module = root / "modules" / "04-mtproxyl.sh"
    module.write_bytes((ROOT / "modules" / "04-mtproxyl.sh").read_bytes())
    (root / "bin" / "ss").write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    (root / "bin" / "ss").chmod(0o700)
    installer = tmp / "fake-mtproxyl-installer.sh"
    installer.write_text(
        """#!/usr/bin/env bash
set -Eeuo pipefail
printf 'MTProxyL_HANDOFF_TTY_MARKER\\n'
if [[ -t 1 ]]; then printf 'tty' > "$HANDOFF_RESULT"; else printf 'not-tty' > "$HANDOFF_RESULT"; fi
status="${HANDOFF_EXIT_CODE:-0}"
if (( status != 0 )); then exit "$status"; fi
mkdir -p "$MTProxyL_DIR/engine" "$(dirname -- "$MTPROXYL_BIN")"
printf '1.8.19\\n' > "$MTProxyL_DIR/version"
printf "ENGINE_BACKEND='binary'\\n" > "$MTProxyL_DIR/settings.conf"
printf '3.5.15\\n' > "$MTProxyL_DIR/engine/.version"
printf '#!/usr/bin/env bash\\nexit 0\\n' > "$MTPROXYL_BIN"
chmod 0700 "$MTPROXYL_BIN"
exit 0
""", encoding="utf-8")
    installer.chmod(0o700)
    return root, module, installer


def run_in_pty(module: pathlib.Path, env: dict[str, str]):
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("bash", ["bash", str(module)], env)
    output = bytearray()
    deadline = time.monotonic() + 10
    status = None
    while time.monotonic() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.1)
        if ready:
            try:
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
        _, status = os.waitpid(pid, 0)
        raise AssertionError("MTProxyL PTY hand-off timed out")
    return os.waitstatus_to_exitcode(status), output.decode(errors="replace")


def main():
    with tempfile.TemporaryDirectory(prefix="mtproxyl-tty-handoff-") as directory:
        tmp = pathlib.Path(directory)
        root, module, installer = fixture(tmp)
        result_file = tmp / "handoff-result"
        env = os.environ.copy()
        mtproxyl_dir = tmp / "mtproxyl"
        mtproxyl_bin = tmp / "bin" / "mtproxyl"
        state_dir = tmp / "state"
        env.update(SD_ROOT=str(root), SD_MODE="run", SD_DRY_RUN="0",
                   PATH=str(root / "bin") + os.pathsep + env.get("PATH", ""),
                   MTProxyL_DIR=str(mtproxyl_dir), MTPROXYL_BIN=str(mtproxyl_bin),
                   STATE_DIR=str(state_dir), MTPROXYL_INSTALLER_LOCAL=str(installer),
                   HANDOFF_RESULT=str(result_file), HANDOFF_EXIT_CODE="0")
        status, output = run_in_pty(module, env)
        assert status == 0, output
        assert "MTProxyL_HANDOFF_TTY_MARKER" in output, output
        assert result_file.read_text(encoding="utf-8") == "tty"
        import json
        manifest = json.loads((state_dir / "components" / "mtproxyl.json").read_text(encoding="utf-8"))
        assert manifest["installed_version"] == "1.8.19", manifest
        assert manifest["telemt_engine_backend"] == "binary", manifest
        assert manifest["telemt_engine_version"] == "3.5.15", manifest
        assert manifest["source_kind"] == "local-operator-supplied", manifest
        assert manifest["stage_status"] == "installed", manifest

        # Exit 10 is reserved for an intentional optional-stage skip by the parent
        # installer. An external installer returning 10 is a failure, not a decline.
        result_file.unlink()
        (mtproxyl_dir / "version").unlink()
        mtproxyl_bin.unlink()
        (state_dir / "components" / "mtproxyl.json").unlink()
        env["HANDOFF_EXIT_CODE"] = "10"
        failed_status, failed_output = run_in_pty(module, env)
        assert failed_status == 11, failed_output
        assert "failed with exit code 10" in failed_output, failed_output
        assert "completed; interactive output was not persisted" not in failed_output

        # Other external installer failures retain their original exit code.
        result_file.unlink()
        (mtproxyl_dir / "version").unlink(missing_ok=True)
        mtproxyl_bin.unlink(missing_ok=True)
        (state_dir / "components" / "mtproxyl.json").unlink(missing_ok=True)
        env["HANDOFF_EXIT_CODE"] = "37"
        failed_status, failed_output = run_in_pty(module, env)
        assert failed_status == 37, failed_output
        assert "failed with exit code 37" in failed_output, failed_output
        assert "completed; interactive output was not persisted" not in failed_output
        result_file.unlink()
        (mtproxyl_dir / "version").unlink(missing_ok=True)
        mtproxyl_bin.unlink(missing_ok=True)
        (state_dir / "components" / "mtproxyl.json").unlink(missing_ok=True)
        env["HANDOFF_EXIT_CODE"] = "0"

        # Captured pipes do not detach the child from an interactive SSH
        # session. Start a new session so /dev/tty is genuinely unavailable.
        no_tty = subprocess.run(["bash", str(module)], env=env, text=True,
                                capture_output=True, check=False, start_new_session=True)
        assert no_tty.returncode != 0, no_tty.stdout + no_tty.stderr
        assert "requires a controlling TTY" in no_tty.stderr, no_tty.stderr
        assert not result_file.exists(), "installer ran without a controlling TTY"
    print("MTProxyL TTY hand-off behavioral tests passed.")


if __name__ == "__main__":
    main()
