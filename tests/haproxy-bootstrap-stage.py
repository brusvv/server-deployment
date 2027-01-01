#!/usr/bin/env python3
"""Read-only integration checks for the WEB-disabled HAProxy SNI bootstrap stage."""
from __future__ import annotations

import os
import pathlib
import pty
import select
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
MODULE = ROOT / "modules" / "13-haproxy-bootstrap.sh"
DISABLE_MODULE = ROOT / "modules" / "14-haproxy-bootstrap-disable.sh"
HELPER = ROOT / "lib" / "haproxy_bootstrap_config.py"

BASE_SETTINGS = """FRONT_SERVER='haproxy'
NGINX_CUSTOM_ENABLED='true'
SELFMASK_ENABLED='true'
SELFMASK_DOMAIN='mask.example.com'
SELFMASK_NGINX_BACKEND_PORT='8444'
WEB_ENABLED='false'
WEB_DOMAIN='cdn.example.com'
PROXY_PORT='24443'
PROXY_BIND_IP=''
PROXY_PROTOCOL='false'
"""

BASE_CONFIG = """global
    daemon
defaults
    mode tcp
frontend mtproxyl_http
    bind *:80
    default_backend mtproxyl_static
frontend mtproxyl_selfmask
    bind 127.0.0.1:8444
    default_backend mtproxyl_site
backend mtproxyl_site
    server site 127.0.0.1:15481
backend mtproxyl_static
    server static 127.0.0.1:15481
"""


def fixture(root: pathlib.Path):
    repo = root / "repo"
    for directory in ("lib", "lib/ingress", "modules", "checks", "config"):
        (repo / directory).mkdir(parents=True, exist_ok=True)
    (repo / "lib" / "common.sh").write_text(
        """#!/usr/bin/env bash
set -Eeuo pipefail
die() { printf 'ERROR: %s\\n' "$*" >&2; exit 1; }
warn() { printf 'WARN: %s\\n' "$*" >&2; }
info() { printf 'INFO: %s\\n' "$*" >&2; }
sd_msg() {
  local en="$1" ru="$2"
  if [[ "${SD_LANGUAGE:-en}" == "ru" ]]; then printf '%s' "$ru"; else printf '%s' "$en"; fi
}
require_root() { :; }
confirm() {
  if [[ -n "${EDIT_DURING_CONFIRM:-}" ]]; then
    printf '%s\\n' '# operator edit' >> "$HAPROXY_CONFIG"
  fi
  [[ "${SD_MODE:-check}" == "run" && "${SD_ASSUME_YES:-0}" == "1" ]]
}
""",
        encoding="utf-8",
    )
    (repo / "lib" / "config.sh").write_bytes((ROOT / "lib" / "config.sh").read_bytes())
    (repo / "lib" / "ingress" / "provider-stage-guard.sh").write_bytes(
        (ROOT / "lib" / "ingress" / "provider-stage-guard.sh").read_bytes()
    )
    (repo / "lib" / "haproxy_bootstrap_config.py").write_bytes(HELPER.read_bytes())
    module = repo / "modules" / "13-haproxy-bootstrap.sh"
    module.write_bytes(MODULE.read_bytes())
    disable_module = repo / "modules" / "14-haproxy-bootstrap-disable.sh"
    disable_module.write_bytes(DISABLE_MODULE.read_bytes())

    bindir = root / "bin"
    bindir.mkdir()
    settings = root / "settings.conf"
    config = root / "haproxy-custom.cfg"
    binary = bindir / "haproxy"
    systemctl = bindir / "systemctl"
    ss = bindir / "ss"
    syntax_log = root / "haproxy-check.log"

    settings.write_text(BASE_SETTINGS, encoding="utf-8")
    config.write_text(BASE_CONFIG, encoding="utf-8")
    binary.write_text(
        """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "$HAPROXY_SYNTAX_LOG"
exit 0
""",
        encoding="utf-8",
    )
    binary.chmod(0o755)
    systemctl.write_text(
        """#!/usr/bin/env bash
set -Eeuo pipefail
case "${1:-}" in
  cat)
    printf 'ExecStart=%s -W -f %s\\n' "$HAPROXY_BIN" "$HAPROXY_CONFIG"
    ;;
  is-active) exit 0 ;;
  reload) exit 0 ;;
  *) printf 'unexpected systemctl call: %s\\n' "$*" >&2; exit 90 ;;
esac
""",
        encoding="utf-8",
    )
    systemctl.chmod(0o755)
    ss.write_text(
        """#!/usr/bin/env bash
set -Eeuo pipefail
case "$*" in
  *"sport = :24443"*)
    printf 'LISTEN 0 1024 0.0.0.0:24443 0.0.0.0:* users:(("logwatchd",pid=101,fd=3))\\n'
    ;;
  *"sport = :1443"*)
    printf 'LISTEN 0 128 127.0.0.1:1443 0.0.0.0:* users:(("rw-core",pid=202,fd=4))\\n'
    ;;
  *"sport = :443"*)
    printf 'LISTEN 0 128 0.0.0.0:443 0.0.0.0:* users:(("rw-core",pid=202,fd=5))\\n'
    ;;
  *"sport = :24444"*) : ;;
  *) printf 'unexpected ss query: %s\\n' "$*" >&2; exit 91 ;;
esac
""",
        encoding="utf-8",
    )
    for path in (systemctl, ss):
        path.chmod(0o755)

    (repo / "config" / "ports.env").write_text(
        'XRAY_LOOPBACK_HOST="127.0.0.1"\n'
        'XRAY_LOOPBACK_PORT="1443"\n',
        encoding="utf-8",
    )
    (repo / "config" / "services.env").write_text(
        f'MTPROXYL_SETTINGS="{settings}"\n'
        f'HAPROXY_CONFIG="{config}"\n'
        f'HAPROXY_BIN="{binary}"\n'
        'HAPROXY_SERVICE="mtproxyl-haproxy.service"\n'
        'HAPROXY_SNI_BOOTSTRAP_PORT="24444"\n'
        'MTPROXYL_DIRECT_BACKEND_HOST="127.0.0.1"\n'
        'MTPROXYL_LISTENER_PROCESS_HINT="logwatchd"\n'
        'XRAY_LISTENER_REQUIRED="1"\n'
        'XRAY_LISTENER_PROCESS_HINT="rw-core"\n'
        'XRAY_SEND_PROXY="1"\n'
        'XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="1"\n',
        encoding="utf-8",
    )
    (repo / "config" / "domains.env").write_text(
        'PANEL_DOMAIN="panel.example.com"\n'
        'SUBSCRIPTION_DOMAIN="sub.example.com"\n'
        'SELFSTEAL_DOMAIN="node.example.com"\n'
        'SELFMASK_DOMAIN="mask.example.com"\n'
        'WEB_DOMAIN="cdn.example.com"\n'
        'REMNAWAVE_SNI_DOMAINS="panel.example.com sub.example.com node.example.com"\n',
        encoding="utf-8",
    )
    env = os.environ.copy()
    env.update(
        SD_ROOT=str(repo),
        INGRESS_PROVIDER="MTPROXYL_MANAGED",
        SD_MODE="check",
        SD_DRY_RUN="0",
        HAPROXY_BIN=str(binary),
        HAPROXY_CONFIG=str(config),
        HAPROXY_SYNTAX_LOG=str(syntax_log),
        PATH=str(bindir) + os.pathsep + env.get("PATH", ""),
    )
    return module, disable_module, settings, config, syntax_log, env


def run(module: pathlib.Path, env: dict[str, str]):
    return subprocess.run(
        ["bash", str(module)], env=env, text=True, capture_output=True, check=False
    )




def run_interactive(module: pathlib.Path, env: dict[str, str]) -> tuple[int, str]:
    """Run an apply-stage fixture with a controlling TTY, without prompting."""
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("bash", ["bash", str(module)], env)
    output = bytearray()
    status = None
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        remaining = max(0.0, deadline - time.monotonic())
        if select.select([fd], [], [], min(0.1, remaining))[0]:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                chunk = b""
            if chunk:
                output.extend(chunk)
        waited, child_status = os.waitpid(pid, os.WNOHANG)
        if waited == pid:
            status = child_status
            while time.monotonic() < deadline and select.select(
                [fd], [], [], min(0.1, max(0.0, deadline - time.monotonic()))
            )[0]:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                output.extend(chunk)
            break
    if status is None:
        os.kill(pid, 9)
        os.waitpid(pid, 0)
        raise AssertionError("interactive HAProxy fixture timed out")
    return os.waitstatus_to_exitcode(status), output.decode("utf-8", errors="replace")


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="haproxy-bootstrap-stage-") as directory:
        root = pathlib.Path(directory)
        module, disable_module, settings, config, syntax_log, env = fixture(root)
        original_settings = settings.read_bytes()
        original_config = config.read_bytes()

        ready = run(module, env)
        assert ready.returncode == 0, ready.stdout + ready.stderr
        output = ready.stdout + ready.stderr
        assert "Bootstrap SNI candidate passed HAProxy syntax validation" in output
        assert "Read-only bootstrap SNI check complete" in output
        assert "SNI -> 127.0.0.1:1443" in output
        assert "default -> 127.0.0.1:24443" in output
        assert config.read_bytes() == original_config, "read-only check modified the active config"
        assert settings.read_bytes() == original_settings, "read-only check modified MTProxyL settings"
        assert syntax_log.is_file(), "read-only check did not validate the candidate"
        assert "-c -q -f" in syntax_log.read_text(encoding="utf-8")
        assert not any(root.glob("haproxy-custom.cfg.bootstrap.*")), "candidate temp file leaked"

        # Missing PROXY_PORT is reported once, through the selected locale.
        saved_settings = settings.read_bytes()
        settings.write_text(
            BASE_SETTINGS.replace("PROXY_PORT='24443'\n", ""),
            encoding="utf-8",
        )
        try:
            expected_errors = {
                "ru": "Не удалось прочитать PROXY_PORT из настроек MTProxyL.",
                "en": "Could not read MTProxyL PROXY_PORT.",
            }
            for language, expected in expected_errors.items():
                localized_env = env.copy()
                localized_env["SD_LANGUAGE"] = language
                for candidate_module in (module, disable_module):
                    missing_port = run(candidate_module, localized_env)
                    output = missing_port.stdout + missing_port.stderr
                    assert missing_port.returncode != 0, output
                    assert expected in output, output
                    assert "PROXY_PORT is missing from MTProxyL settings" not in output
        finally:
            settings.write_bytes(saved_settings)

        # Required Xray confirmation is fail-closed.
        services = settings.parent / "repo" / "config" / "services.env"
        changed = services.read_text(encoding="utf-8").replace(
            'XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="1"',
            'XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="0"',
        )
        services.write_text(changed, encoding="utf-8")
        unconfirmed = run(module, env)
        assert unconfirmed.returncode != 0
        assert "acceptProxyProtocol=true" in (unconfirmed.stdout + unconfirmed.stderr)
        services.write_text(changed.replace(
            'XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="0"',
            'XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="1"',
        ), encoding="utf-8")

        # A busy bootstrap port is blocked before candidate generation.
        ss = root / "bin" / "ss"
        ss.write_text(ss.read_text(encoding="utf-8").replace(
            '*"sport = :24444"*) : ;;',
            '*"sport = :24444"*) printf \'LISTEN 0 128 0.0.0.0:24444 0.0.0.0:* users:(("haproxy",pid=303,fd=6))\\\\n\' ;;',
        ), encoding="utf-8")
        busy = run(module, env)
        assert busy.returncode != 0
        assert "already occupied" in (busy.stdout + busy.stderr)
        assert config.read_bytes() == original_config
        assert settings.read_bytes() == original_settings
        assert not any(root.glob("haproxy-custom.cfg.bootstrap.*"))

        # The previous busy-port case changed the fake ss response. Reset it
        # to model a listener that has already disappeared during disable.
        ss.write_text(
            """#!/usr/bin/env bash
set -Eeuo pipefail
case "$*" in
  *"sport = :24443"*) printf 'LISTEN 0 1024 0.0.0.0:24443 0.0.0.0:* users:(("logwatchd",pid=101,fd=3))\\n' ;;
  *"sport = :1443"*) printf 'LISTEN 0 128 127.0.0.1:1443 0.0.0.0:* users:(("rw-core",pid=202,fd=4))\\n' ;;
  *"sport = :443"*) printf 'LISTEN 0 128 0.0.0.0:443 0.0.0.0:* users:(("rw-core",pid=202,fd=5))\\n' ;;
  *"sport = :24444"*) : ;;
  *) exit 91 ;;
esac
""",
            encoding="utf-8",
        )
        ss.chmod(0o755)

        # The disable stage removes only the marked SNI block and preserves
        # the existing public Xray, dedicated loopback Xray and Telemt listeners.
        enabled = root / "enabled.cfg"
        build = subprocess.run(
            [
                "python3", str(HELPER), str(config), str(enabled),
                "--settings", str(settings),
                "--port", "24444",
                "--xray-host", "127.0.0.1",
                "--xray-port", "1443",
                "--telemt-host", "127.0.0.1",
                "--telemt-port", "24443",
                "--domains", "panel.example.com sub.example.com node.example.com",
                "--panel-domain", "panel.example.com",
                "--subscription-domain", "sub.example.com",
                "--selfsteal-domain", "node.example.com",
                "--xray-send-proxy", "1",
            ],
            text=True, capture_output=True, check=False,
        )
        assert build.returncode == 0, build.stdout + build.stderr
        config.write_bytes(enabled.read_bytes())
        active_bytes = config.read_bytes()

        check_env = env.copy()
        check_env["SD_MODE"] = "check"
        checked_disable = subprocess.run(
            ["bash", str(disable_module)], env=check_env, text=True,
            capture_output=True, check=False,
        )
        assert checked_disable.returncode == 0, checked_disable.stdout + checked_disable.stderr
        assert config.read_bytes() == active_bytes, "read-only disable preflight changed the active config"

        apply_env = env.copy()
        apply_env.update(SD_MODE="run", SD_ASSUME_YES="1")
        # Enabling must refuse a config edited while the confirmation is open.
        config.write_bytes(original_config)
        enable_code, enable_output = run_interactive(
            module, {**apply_env, "EDIT_DURING_CONFIRM": "1"}
        )
        assert enable_code != 0, enable_output
        assert config.read_bytes() == original_config + b"# operator edit\n", "enable overwrote a concurrent operator edit"
        assert not list(root.glob("haproxy-custom.cfg.before-sni-bootstrap.*"))
        config.write_bytes(active_bytes)

        disable_code, disable_output = run_interactive(
            disable_module, {**apply_env, "EDIT_DURING_CONFIRM": "1"}
        )
        assert disable_code != 0, disable_output
        assert config.read_bytes() == active_bytes + b"# operator edit\n", "disable overwrote a concurrent operator edit"
        assert not list(root.glob("haproxy-custom.cfg.before-sni-bootstrap-disable.*"))
        config.write_bytes(active_bytes)

        disabled = subprocess.run(
            ["bash", str(disable_module)], env=apply_env, text=True,
            capture_output=True, check=False,
        )
        assert disabled.returncode == 0, disabled.stdout + disabled.stderr
        assert config.read_bytes() == original_config, "disable did not restore the original custom config"
        assert "Managed SNI bootstrap listener removed" in (disabled.stdout + disabled.stderr)
        backups = list(root.glob("haproxy-custom.cfg.before-sni-bootstrap-disable.*"))
        assert len(backups) == 1, backups

    print("HAProxy bootstrap enable-preflight and disable-stage tests passed.")


if __name__ == "__main__":
    main()
