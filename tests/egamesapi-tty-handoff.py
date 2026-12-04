#!/usr/bin/env python3
"""Behavioral PTY regression for the pinned eGamesAPI installer hand-off."""
from __future__ import annotations
import os, pathlib, pty, select, subprocess, tempfile, time

ROOT = pathlib.Path(__file__).resolve().parents[1]
PIN = "93e6631aae5f7bff28eadfc45faab43150cc22c6"

def prepare(tmp):
    root = tmp / "repo"
    (root / "lib").mkdir(parents=True)
    (root / "checks").mkdir()
    (root / "modules").mkdir()
    (root / "bin").mkdir()
    (root / "lib" / "common.sh").write_text("""#!/usr/bin/env bash
set -Eeuo pipefail
require_root() { :; }
die() { printf 'ERROR: %s\\n' "$*" >&2; exit 1; }
warn() { printf 'WARN: %s\\n' "$*" >&2; }
info() { printf 'INFO: %s\\n' "$*" >&2; }
err() { printf 'ERROR: %s\\n' "$*" >&2; }
have() { command -v "$1" >/dev/null 2>&1; }
confirm() { return 0; }
""", encoding="utf-8")
    (root / "checks" / "remnawave-container-audit.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
    (root / "checks" / "remnawave-nginx-hardening.sh").write_text("#!/usr/bin/env bash\nexit 0\n")
    module = root / "modules" / "02-remnawave.sh"
    module.write_bytes((ROOT / "modules" / "02-remnawave.sh").read_bytes())
    fake_git = root / "bin" / "git"
    fake_git.write_text("""#!/usr/bin/env bash
set -Eeuo pipefail
[[ "$1" == "-C" ]] || exit 2
work="$2"; shift 2
case "$1" in
 init)
  mkdir -p "$work/src"
  cat > "$work/install_remnawave.sh" <<'INSTALLER'
#!/bin/bash
SCRIPT_VERSION="3.8.4"
printf 'EGAMESAPI_HANDOFF_TTY_MARKER\\n'
if [[ -t 1 ]]; then printf 'tty' > "$HANDOFF_RESULT"; else printf 'not-tty' > "$HANDOFF_RESULT"; fi
INSTALLER
  ;;
 rev-parse) printf '%s\\n' "93e6631aae5f7bff28eadfc45faab43150cc22c6" ;;
 remote|checkout) : ;;\n fetch) [[ "$*" == *"93e6631aae5f7bff28eadfc45faab43150cc22c6"* ]] || exit 3 ;;
 *) exit 2 ;;
esac
""", encoding="utf-8")
    fake_git.chmod(0o755)
    fake_docker = root / "bin" / "docker"
    fake_docker.write_text("#!/usr/bin/env bash\nexit 0\n")
    fake_docker.chmod(0o755)
    return root, module

def run_pty(module, env):
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("bash", ["bash", str(module)], env)
    output = bytearray()
    deadline = time.monotonic() + 12
    status = None
    while time.monotonic() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.1)
        if ready:
            try:
                chunk = os.read(fd, 4096)
                if chunk: output.extend(chunk)
            except OSError:
                pass
        waited, child_status = os.waitpid(pid, os.WNOHANG)
        if waited == pid:
            status = child_status
            break
    if status is None:
        os.kill(pid, 9); _, status = os.waitpid(pid, 0)
        raise AssertionError("eGamesAPI PTY hand-off timed out")
    return os.waitstatus_to_exitcode(status), output.decode(errors="replace")

def main():
    with tempfile.TemporaryDirectory(prefix="egamesapi-tty-handoff-") as directory:
        tmp = pathlib.Path(directory)
        root, module = prepare(tmp)
        result_file = tmp / "handoff-result"
        env = os.environ.copy()
        env.update(SD_ROOT=str(root), SD_MODE="run", SD_DRY_RUN="0",
                   SD_ASSUME_YES="1", HANDOFF_RESULT=str(result_file),
                   PATH=str(root / "bin") + os.pathsep + env.get("PATH", ""))
        status, output = run_pty(module, env)
        assert status == 0, output
        assert "EGAMESAPI_HANDOFF_TTY_MARKER" in output, output
        assert result_file.read_text(encoding="utf-8") == "tty"
        result_file.unlink()
        no_tty = subprocess.run(["bash", str(module)], env=env, text=True,
                                capture_output=True, check=False)
        assert no_tty.returncode != 0, no_tty.stdout + no_tty.stderr
        assert "requires a controlling TTY" in no_tty.stderr, no_tty.stderr
        assert not result_file.exists(), "eGamesAPI installer ran without a controlling TTY"
    print("eGamesAPI TTY hand-off behavioral tests passed.")

if __name__ == "__main__":
    main()
