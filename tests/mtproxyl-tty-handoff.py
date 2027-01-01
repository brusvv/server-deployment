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
    (root / "bin" / "ss").write_text(
        "#!/usr/bin/env bash\nexit 0\n", encoding="utf-8"
    )
    (root / "bin" / "ss").chmod(0o700)
    # The fixture uses the exact pinned-wrapper path required by the module,
    # but substitutes a harmless fake installer so no upstream code runs.
    (root / "scripts").mkdir()
    installer = root / "scripts" / "mtproxyl-bootstrap-wrapper.sh"
    installer.write_text(
        """#!/usr/bin/env bash
set -Eeuo pipefail
printf 'MTProxyL_HANDOFF_TTY_MARKER\\n'
if [[ -t 1 ]]; then printf 'tty' > "$HANDOFF_RESULT"; else printf 'not-tty' > "$HANDOFF_RESULT"; fi
exit "${HANDOFF_EXIT_CODE:-0}"
""", encoding="utf-8")
    installer.chmod(0o700)
    discovery = root / "scripts" / "mtproxyl_release_discovery.py"
    discovery.write_text(
        "print('1.8.21')" + chr(10), encoding="utf-8"
    )
    (root / "lib" / "config.sh").write_bytes((ROOT / "lib" / "config.sh").read_bytes())
    (root / "config").mkdir()
    (root / "config" / "ports.env").write_text(
        'PUBLIC_HTTP_PORT="80"\nPUBLIC_HTTPS_PORT="443"\n', encoding="utf-8"
    )
    (root / "config" / "services.env").write_text(
        'MTPROXYL_BOOTSTRAP_PORT="24443"\n', encoding="utf-8"
    )
    (root / "config" / "ingress.env").write_text(
        'INGRESS_PROVIDER="MTPROXYL_MANAGED"\n', encoding="utf-8"
    )
    (root / "lib" / "ingress").mkdir()
    (root / "lib" / "ingress" / "provider-stage-guard.sh").write_bytes(
        (ROOT / "lib" / "ingress" / "provider-stage-guard.sh").read_bytes()
    )
    (root / "lib" / "common.sh").write_text(
        """#!/usr/bin/env bash
set -Eeuo pipefail
require_root() { :; }
die() { printf 'ERROR: %s\\n' "$*" >&2; exit 1; }
warn() { printf 'WARN: %s\\n' "$*" >&2; }
info() { printf 'INFO: %s\\n' "$*" >&2; }
err() { printf 'ERROR: %s\\n' "$*" >&2; }
sd_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}
confirm() { return 0; }
""", encoding="utf-8")
    module = root / "modules" / "04-mtproxyl.sh"
    module.write_bytes((ROOT / "modules" / "04-mtproxyl.sh").read_bytes())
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
        env.update(SD_ROOT=str(root), SD_MODE="run", SD_DRY_RUN="0",
                   MTPROXYL_BOOTSTRAP_PORT="24443", PUBLIC_HTTP_PORT="80",
                   MTPROXYL_INSTALLER_LOCAL=str(installer), HANDOFF_RESULT=str(result_file), HANDOFF_EXIT_CODE="0",
                   PATH=str(root / "bin") + os.pathsep + env.get("PATH", ""))
        status, output = run_in_pty(module, env)
        assert status == 0, output
        assert "MTProxyL_HANDOFF_TTY_MARKER" in output, output
        assert result_file.read_text(encoding="utf-8") == "tty"

        # Exit 10 is reserved for an intentional optional-stage skip by the parent
        # installer. An external installer returning 10 is a failure, not a decline.
        result_file.unlink()
        env["HANDOFF_EXIT_CODE"] = "10"
        failed_status, failed_output = run_in_pty(module, env)
        assert failed_status == 11, failed_output
        assert "failed with exit code 10" in failed_output, failed_output
        assert "completed; interactive output was not persisted" not in failed_output

        # Other external installer failures retain their original exit code.
        result_file.unlink()
        env["HANDOFF_EXIT_CODE"] = "37"
        failed_status, failed_output = run_in_pty(module, env)
        assert failed_status == 37, failed_output
        assert "failed with exit code 37" in failed_output, failed_output
        assert "completed; interactive output was not persisted" not in failed_output
        result_file.unlink()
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
