#!/usr/bin/env python3
"""PTY integration regression: an unready HAProxy backend must not alter config."""
from __future__ import annotations
import os
import pathlib
import pty
import select
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def prepare(tmp: pathlib.Path):
    root = tmp / "repo"
    for directory in ("lib", "lib/ingress", "modules", "config", "bin", "checks"):
        (root / directory).mkdir(parents=True, exist_ok=True)
    (root / "lib" / "common.sh").write_text("""#!/usr/bin/env bash
set -Eeuo pipefail
die() { printf 'ERROR: %s\\n' "$*" >&2; exit 1; }
warn() { printf 'WARN: %s\\n' "$*" >&2; }
info() { printf 'INFO: %s\\n' "$*" >&2; }
err() { printf 'ERROR: %s\\n' "$*" >&2; }
sd_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}
have() { command -v "$1" >/dev/null 2>&1; }
require_root() { :; }
""", encoding="utf-8")
    (root / "lib" / "config.sh").write_bytes((ROOT / "lib" / "config.sh").read_bytes())
    (root / "lib" / "ingress" / "provider-stage-guard.sh").write_bytes(
        (ROOT / "lib" / "ingress" / "provider-stage-guard.sh").read_bytes()
    )
    (root / "lib" / "port-discovery.sh").write_bytes((ROOT / "lib" / "port-discovery.sh").read_bytes())
    (root / "checks" / "mtproxyl-readiness.py").write_bytes((ROOT / "checks" / "mtproxyl-readiness.py").read_bytes())
    module = root / "modules" / "05-haproxy.sh"
    module.write_bytes((ROOT / "modules" / "05-haproxy.sh").read_bytes())

    haproxy_config = tmp / "haproxy.cfg"
    haproxy_config.write_text("""frontend mtproxyl_http
 bind *:80
frontend mtproxyl_public
 bind *:443
 use_backend mtproxyl_web_tls if { req.ssl_sni -i cdn.example.com }
 default_backend mtproxyl_mtproto
frontend mtproxyl_web
 bind 127.0.0.1:8443 accept-proxy
frontend mtproxyl_selfmask
 bind 127.0.0.1:8444
backend mtproxyl_web_tls
 server web_tls 127.0.0.1:8443 send-proxy
backend mtproxyl_site
 server site 127.0.0.1:8081
backend mtproxyl_static
 server static 127.0.0.1:8082
backend mtproxyl_mtproto
 server mtproto 127.0.0.1:8083
backend mtproxyl_web_backend
 server web 127.0.0.1:8084
""", encoding="utf-8")
    original = haproxy_config.read_bytes()

    settings = tmp / "settings.conf"
    settings.write_text(
        "FRONT_SERVER='haproxy'\n"
        "NGINX_CUSTOM_ENABLED='true'\n"
        "SELFMASK_ENABLED='true'\n"
        "SELFMASK_DOMAIN='mask.example.com'\n"
        "WEB_ENABLED='true'\n"
        "WEB_LAYOUT='shared'\n"
        "WEB_DOMAIN='cdn.example.com'\n",
        encoding="utf-8",
    )
    binary = root / "bin" / "haproxy"
    binary.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
    binary.chmod(0o755)
    (root / "bin" / "ss").write_text("""#!/usr/bin/env bash
case "$*" in
  *"sport = :443"*)
    printf 'LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("rw-core",pid=123,fd=3))\\n'
    ;;
esac
""", encoding="utf-8")
    (root / "bin" / "ss").chmod(0o755)
    systemctl = root / "bin" / "systemctl"
    systemctl.write_text("""#!/usr/bin/env bash
set -Eeuo pipefail
case "$1" in
  cat) printf 'ExecStart=%s -f %s\\n' "$HAPROXY_BIN" "$HAPROXY_CONFIG" ;;
  is-active) exit 0 ;;
  reload) printf 'reload\\n' >> "$SYSTEMCTL_LOG" ;;
  *) exit 0 ;;
esac
""", encoding="utf-8")
    systemctl.chmod(0o755)

    (root / "config" / "ports.env").write_text("", encoding="utf-8")
    (root / "config" / "domains.env").write_text(
        'PANEL_DOMAIN="panel.example.com"\n'
        'SUBSCRIPTION_DOMAIN="sub.example.com"\n'
        'SELFSTEAL_DOMAIN="node.example.com"\n'
        'SELFMASK_DOMAIN="mask.example.com"\n'
        'REMNAWAVE_SNI_DOMAINS="panel.example.com sub.example.com node.example.com"\n'
        'WEB_DOMAIN="cdn.example.com"\n',
        encoding="utf-8",
    )
    (root / "config" / "services.env").write_text(
        f'REMNAWAVE_DIR="{tmp}/remnawave"\n'
        f'MTProxyL_DIR="{tmp}/mtproxyl"\n'
        f'HAPROXY_CONFIG="{haproxy_config}"\n'
        f'HAPROXY_BIN="{binary}"\n'
        'HAPROXY_SERVICE="haproxy-test"\n'
        f'MTPROXYL_SETTINGS="{settings}"\n'
        f'SD_PORT_PLAN_FILE="{tmp}/ports.pending"\n'
        'XRAY_LISTENER_REQUIRED="1"\n'
        'XRAY_LOOPBACK_HOST="127.0.0.1"\n'
        'XRAY_LOOPBACK_PORT="1443"\n'
        'XRAY_LISTENER_PROCESS_HINT="rw-core"\n',
        encoding="utf-8",
    )
    env = os.environ.copy()
    env.update(
        SD_ROOT=str(root),
        INGRESS_PROVIDER="MTPROXYL_MANAGED",
        SD_MODE="run",
        SD_DRY_RUN="0",
        SD_ASSUME_YES="0",
        SYSTEMCTL_LOG=str(tmp / "systemctl.log"),
        PATH=str(root / "bin") + os.pathsep + env.get("PATH", ""),
    )
    return module, haproxy_config, original, tmp / "ports.pending", tmp / "systemctl.log", env


def run_pty(module: pathlib.Path, env: dict[str, str]):
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("bash", ["bash", str(module)], env)
    os.write(fd, b"1\n")
    output = bytearray()
    deadline = time.monotonic() + 20
    status = None
    while time.monotonic() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.1)
        if ready:
            try:
                chunk = os.read(fd, 8192)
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
        raise AssertionError("HAProxy readiness PTY test timed out")
    return os.waitstatus_to_exitcode(status), output.decode(errors="replace")


def main():
    with tempfile.TemporaryDirectory(prefix="haproxy-readiness-") as directory:
        tmp = pathlib.Path(directory)
        module, config, original, plan, reload_log, env = prepare(tmp)
        status, output = run_pty(module, env)
        assert status == 10, output
        assert "Services are not ready for the selected ports" in output, output
        assert "active HAProxy config was NOT changed" in output, output
        assert config.read_bytes() == original, "active HAProxy config changed despite an unready backend"
        assert plan.is_file(), "pending port plan was not saved"
        assert (plan.stat().st_mode & 0o777) == 0o600, "pending port plan is not mode 0600"
        assert not reload_log.exists(), "HAProxy service was reloaded while a backend was unready"

        # Explicit public-port cutover must fail closed while Xray still owns :443.
        plan.unlink()
        bootstrap_config = original.replace(b"bind *:443", b"bind *:24443")
        config.write_bytes(bootstrap_config)
        (pathlib.Path(env["SD_ROOT"]) / "config" / "ports.env").write_text(
            'HAPROXY_TARGET_PUBLIC_HTTPS_PORT="443"\n', encoding="utf-8"
        )
        before_cutover = config.read_bytes()
        status, output = run_pty(module, env)
        assert status == 10, output
        assert "Requested public HTTPS port 443 is already occupied" in output, output
        assert config.read_bytes() == before_cutover, "busy public target was applied"
        assert plan.is_file(), "busy public cutover did not save a pending plan"
        assert "PUBLIC_HTTPS_PORT=443" in plan.read_text(encoding="utf-8")
        assert not reload_log.exists(), "HAProxy reloaded while Xray still owned :443"

        # Headless invocation must fail before prompting or writing a plan.
        headless_baseline = config.read_bytes()
        plan.unlink()
        # Detach the child from the caller's controlling terminal. Captured
        # stdout/stderr alone do not remove /dev/tty access when this test is
        # launched interactively over SSH, so without a new session this
        # "headless" invocation can block on the HAProxy menu.
        no_tty = subprocess.run(["bash", str(module)], env=env, text=True,
                                capture_output=True, check=False, start_new_session=True)
        assert no_tty.returncode != 0, no_tty.stdout + no_tty.stderr
        assert "requires a terminal" in no_tty.stderr, no_tty.stderr
        assert not plan.exists(), "headless HAProxy stage wrote a pending plan"
        assert config.read_bytes() == headless_baseline
        assert not reload_log.exists()

    print("HAProxy stage readiness/rollback guard tests passed.")


if __name__ == "__main__":
    main()
