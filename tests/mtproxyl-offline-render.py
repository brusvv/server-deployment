#!/usr/bin/env python3
"""End-to-end fixture tests for the offline MTProxyL WEB candidate renderer."""
from __future__ import annotations

import hashlib
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
RENDERER = ROOT / "checks" / "mtproxyl-offline-render.py"
SOURCE_BLOBS = {
    "mtproxyl.sh": "a254dd5c74080972840b55e6b8b17e6f707eeadb",
    "lib/front.sh": "b38e88033fb096d0230354077f1f186b35459709",
    "lib/web.sh": "f83f0ceb9cc0f8cbae4845500e14734bca28dd5c",
    "lib/web_hosts.sh": "2523df418e48af32a7d13f139b3d3d1eecc7cb75",
    "lib/selfmask.sh": "c342d49508b2f3ae74f3b5eaf52eafe6c62d638b",
    "lib/settings.sh": "8b132745ca22ab325662f0ba953d00169057853e",
}

OLD_BASE_RENDER = r'''set -euo pipefail
source "$INSTALL_DIR/lib/selfmask.sh"
source "$INSTALL_DIR/lib/web.sh"
source "$INSTALL_DIR/lib/front.sh"
log_error() { :; }
web_fp_seed() { printf '%s' "$WEB_FP_SEED"; }
web_mtdd_native_tls() { return 1; }
_selfmask_cert_dir() { printf '%s/%s' "$LETSENCRYPT_LIVE_DIR" "$SELFMASK_DOMAIN"; }
web_own_cert_dir() { printf '%s/%s' "$LETSENCRYPT_LIVE_DIR" "$(web_domain)"; }
_front_context
_front_haproxy_conf
'''

FRONT_SH = r'''FRONT_STATIC_PORT=15481
_front_context() {
    _FC_SELFMASK=true
    _FC_WEB=false
    [ "${WEB_ENABLED:-false}" = true ] && _FC_WEB=true
    _FC_HTTP80=true
    _FC_CERT_DIR="$LETSENCRYPT_LIVE_DIR/$SELFMASK_DOMAIN"
    _FC_DOMAIN="$SELFMASK_DOMAIN"
    _FC_WEB_DOMAIN="$WEB_DOMAIN"
    _FC_WEB_DOMAINS="$WEB_DOMAIN"
    _FC_WEB_CERT_DIR="$_FC_CERT_DIR"
    _FC_WEB_CONNECT=127.0.0.1
    _FC_WEB_TLS_BACKEND_PORT="${WEB_TLS_PORT:-15444}"
    _FC_MTPROTO_BACKEND_PORT="${WEB_MTPROXY_PORT:-15443}"
    _FC_WEB_SEND_PROXY=send-proxy
    _FC_WEB_TLS_HOST=127.0.0.1
}
_front_haproxy_conf() {
cat <<EOF
# MTProxyL generated fixture
global
    uid 65534
defaults
    mode http
    timeout connect 5s
crt-store mtproxyl
    load crt "${_FC_CERT_DIR}/fullchain.pem" key "${_FC_CERT_DIR}/privkey.pem" alias "site"
EOF
if [ "$_FC_HTTP80" = true ]; then cat <<EOF
frontend mtproxyl_http
    bind :80
    default_backend mtproxyl_static
EOF
fi
if [ "$_FC_WEB" = true ]; then cat <<EOF
frontend mtproxyl_public
    mode tcp
    bind :443
    tcp-request inspect-delay 5s
    tcp-request content accept if { req.ssl_hello_type 1 }
    use_backend mtproxyl_web_tls if { req.ssl_sni -i ${_FC_WEB_DOMAIN} }
    default_backend mtproxyl_mtproto
backend mtproxyl_web_tls
    mode tcp
    server web_tls 127.0.0.1:${_FC_WEB_TLS_BACKEND_PORT} send-proxy
backend mtproxyl_mtproto
    mode tcp
    server mtproto ${_FC_WEB_CONNECT}:${_FC_MTPROTO_BACKEND_PORT} send-proxy
frontend mtproxyl_web
    bind 127.0.0.1:${WEB_TLS_PORT:-15444} accept-proxy ssl crt "@mtproxyl/site" alpn h2,http/1.1
    default_backend mtproxyl_web
backend mtproxyl_web
    server web ${_FC_WEB_CONNECT}:${WEB_LISTEN_PORT:-15080}
EOF
fi
cat <<EOF
frontend mtproxyl_selfmask
    bind 127.0.0.1:${SELFMASK_NGINX_BACKEND_PORT} ssl crt "@mtproxyl/site"
    default_backend mtproxyl_site
backend mtproxyl_site
    server site 127.0.0.1:${FRONT_STATIC_PORT}
backend mtproxyl_static
    server static 127.0.0.1:${FRONT_STATIC_PORT}
EOF
}
'''

WEB_SH = r'''source "${BASH_SOURCE[0]%/*}/web_hosts.sh"
web_is_enabled() { [ "${WEB_ENABLED:-false}" = true ]; }
web_domain() { printf '%s\n' "${WEB_DOMAIN:-web.${SELFMASK_DOMAIN,,}}"; }
web_hostnames_space() { printf '%s\n' "$(web_domain)"; }
web_cert_dir() { printf '%s/%s' "$LETSENCRYPT_LIVE_DIR" "$SELFMASK_DOMAIN"; }
web_listener_connect_addr() { printf '127.0.0.1'; }
web_nginx_ipv6_available() { return 1; }
web_csp_policy() { printf "default-src 'self'"; }
'''

BOOTSTRAP = '''# BEGIN SERVER-DEPLOYMENT SNI BOOTSTRAP
frontend sd_bootstrap_sni
    bind *:24444
    mode tcp
    tcp-request inspect-delay 5s
    tcp-request content accept if { req.ssl_hello_type 1 }
    acl sd_remnawave_sni req.ssl_sni -i panel.example.com sub.example.com node.example.com
    use_backend sd_bootstrap_xray if sd_remnawave_sni
    default_backend sd_bootstrap_telemt

backend sd_bootstrap_xray
    mode tcp
    server xray 127.0.0.1:1443 send-proxy

backend sd_bootstrap_telemt
    mode tcp
    server telemt 127.0.0.1:24443
# END SERVER-DEPLOYMENT SNI BOOTSTRAP
'''


class Fixture:
    def __init__(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="mtproxyl-offline-render-test-")
        self.root = pathlib.Path(self.temp.name)
        self.mtproxyl = self.root / "opt" / "mtproxyl"
        self.lib = self.mtproxyl / "lib"
        self.le = self.root / "letsencrypt" / "live"
        self.bin = self.root / "bin"
        self.config_dir = self.root / "config"
        self.config_dir.mkdir(parents=True)
        self.lib.mkdir(parents=True)
        self.le.mkdir(parents=True)
        self.bin.mkdir(parents=True)

        self.settings = self.config_dir / "settings.conf"
        self.domains = self.config_dir / "domains.env"
        self.ports = self.config_dir / "ports.env"
        self.services = self.config_dir / "services.env"
        self.active = self.mtproxyl / "haproxy-custom.cfg"
        self.output = self.root / "candidate.cfg"
        self.haproxy = self.bin / "haproxy"
        self.tool_log = self.root / "tool-calls.log"

        self.settings.write_text(
            "FRONT_SERVER='haproxy'\n"
            "NGINX_CUSTOM_ENABLED='true'\n"
            "SELFMASK_ENABLED='true'\n"
            "SELFMASK_CERT_MODE='letsencrypt'\n"
            "SELFMASK_DOMAIN='mask.example.com'\n"
            "WEB_DOMAIN='cdn.example.com'\n"
            "WEB_ENABLED='true'\n"
            "WEB_LAYOUT='shared'\n"
            "PROXY_MODE='combined'\n"
            "PROXY_PORT='443'\n"
            "PROXY_PROTOCOL='false'\n"
            "WEB_LISTEN_ADDR='127.0.0.1'\n"
            "WEB_MTPROXY_PORT='15443'\n"
            "WEB_TLS_PORT='15444'\n"
            "WEB_LISTEN_PORT='15080'\n"
            "SELFMASK_NGINX_BACKEND_PORT='8444'\n"
            "WEB_FP_SEED='fixture-seed'\n",
            encoding="utf-8",
        )
        self.domains.write_text(
            'WEB_DOMAIN="cdn.example.com"\n'
            'SELFMASK_DOMAIN="mask.example.com"\n'
            'REMNAWAVE_SNI_DOMAINS="panel.example.com sub.example.com node.example.com"\n'
            'PANEL_DOMAIN="panel.example.com"\n'
            'SUBSCRIPTION_DOMAIN="sub.example.com"\n'
            'SELFSTEAL_DOMAIN="node.example.com"\n',
            encoding="utf-8",
        )
        self.ports.write_text(
            'MTPROXYL_BOOTSTRAP_PORT="24443"\n'
            'MTPROTO_BACKEND_PORT="15443"\n'
            'WEB_TLS_PORT="15444"\n'
            'WEB_HTTP_PORT="15080"\n',
            encoding="utf-8",
        )
        self.services.write_text(
            'HAPROXY_SNI_BOOTSTRAP_PORT="24444"\n'
            'XRAY_SEND_PROXY="1"\n'
            'XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="1"\n'
            'XRAY_LISTENER_PROCESS_HINT="rw-core"\n'
            'MTPROXYL_LISTENER_PROCESS_HINT="telemt"\n',
            encoding="utf-8",
        )

        (self.mtproxyl / "mtproxyl.sh").write_text('VERSION="1.8.21"\n', encoding="utf-8")
        (self.mtproxyl / ".branch").write_text("10b789b29a079be295a3bf850660832716a8bb83\n", encoding="utf-8")
        for relative in SOURCE_BLOBS:
            p = self.mtproxyl / relative
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("pinned source fixture\n", encoding="utf-8")
        (self.lib / "selfmask.sh").write_text("# shell fixture\n", encoding="utf-8")
        (self.lib / "web.sh").write_text(WEB_SH, encoding="utf-8")
        (self.lib / "web_hosts.sh").write_text("# no extra hostnames\n", encoding="utf-8")
        (self.lib / "front.sh").write_text(FRONT_SH, encoding="utf-8")

        cert_dir = self.le / "mask.example.com"
        cert_dir.mkdir()
        (cert_dir / "fullchain.pem").write_text("certificate fixture\n", encoding="utf-8")
        (cert_dir / "privkey.pem").write_text("private key fixture\n", encoding="utf-8")
        (cert_dir / "privkey.pem").chmod(0o600)

        old_env = {
            **dict(self.read_assignments(self.settings)),
            "WEB_ENABLED": "false",
            "PROXY_MODE": "mtproto",
            "PROXY_PORT": "24443",
        }
        old = self.run_upstream(old_env)
        self.active.write_text(old + "\n" + BOOTSTRAP, encoding="utf-8")

        self.write_executable(self.bin / "git", self.git_script())
        self.write_executable(self.bin / "ss", self.ss_script())
        self.write_executable(self.bin / "systemctl", self.systemctl_script())
        self.write_executable(self.bin / "openssl", self.openssl_script())
        self.write_executable(self.haproxy, self.haproxy_script())

    @staticmethod
    def read_assignments(path: pathlib.Path):
        import re
        result = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            match = re.fullmatch(r"\s*([A-Z][A-Z0-9_]*)=(?:'([^']*)'|\"([^\"]*)\")\s*", line)
            if match:
                result[match.group(1)] = next(value for value in match.groups()[1:] if value is not None)
        return result

    def run_upstream(self, settings: dict[str, str]) -> str:
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.root),
            "INSTALL_DIR": str(self.mtproxyl),
            "MTPROXYL_DIR": str(self.mtproxyl),
            "LETSENCRYPT_LIVE_DIR": str(self.le),
            "PROXY_PORT": settings["PROXY_PORT"],
            "FRONT_SERVER": "haproxy",
            "NGINX_CUSTOM_ENABLED": "true",
            "SELFMASK_ENABLED": "true",
            "SELFMASK_CERT_MODE": "letsencrypt",
            "SELFMASK_DOMAIN": "mask.example.com",
            "WEB_DOMAIN": "cdn.example.com",
            "WEB_ENABLED": settings["WEB_ENABLED"],
            "WEB_LAYOUT": "shared",
            "PROXY_MODE": settings["PROXY_MODE"],
            "WEB_TLS_PORT": "15444",
            "WEB_MTPROXY_PORT": "15443",
            "WEB_LISTEN_PORT": "15080",
            "SELFMASK_NGINX_BACKEND_PORT": "8444",
            "WEB_FP_SEED": "fixture-seed",
            "MTPROXYL_MODE": "manager",
            "BASH_ENV": "",
        }
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-c", OLD_BASE_RENDER],
            cwd=self.mtproxyl, env=env, text=True, capture_output=True, check=False,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout

    @staticmethod
    def write_executable(path: pathlib.Path, body: str) -> None:
        path.write_text(body, encoding="utf-8")
        path.chmod(0o700)

    def git_script(self) -> str:
        cases = []
        for name, blob in SOURCE_BLOBS.items():
            cases.append(f'  *"{name}") echo {blob} ;;')
        return "#!/bin/sh\ncase \"$*\" in\n" + "\n".join(cases) + "\nesac\n"

    def ss_script(self) -> str:
        return "#!/bin/sh\n" + "cat <<'EOF'\n" + "\n".join([
            'LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("rw-core",pid=1,fd=3))',
            'LISTEN 0 4096 0.0.0.0:80 0.0.0.0:* users:(("haproxy",pid=2,fd=4))',
            'LISTEN 0 4096 127.0.0.1:1443 0.0.0.0:* users:(("rw-core",pid=1,fd=4))',
            'LISTEN 0 4096 127.0.0.1:15443 0.0.0.0:* users:(("telemt",pid=3,fd=5))',
            'LISTEN 0 4096 127.0.0.1:15080 0.0.0.0:* users:(("telemt",pid=3,fd=6))',
            'LISTEN 0 4096 0.0.0.0:24444 0.0.0.0:* users:(("haproxy",pid=2,fd=7))',
            'LISTEN 0 4096 127.0.0.1:8444 0.0.0.0:* users:(("haproxy",pid=2,fd=8))',
        ]) + "\nEOF\nexit 0\n"

    def systemctl_script(self) -> str:
        return (
            "#!/bin/sh\n"
            "cat <<'EOF'\n"
            "LoadState=loaded\nActiveState=active\nSubState=running\n"
            f"ExecStart={{ path={self.haproxy} ; argv[]={self.haproxy} -W -f {self.active} ; pid=2 }}\n"
            "EOF\nexit 0\n"
        )

    @staticmethod
    def openssl_script() -> str:
        return (
            "#!/bin/sh\n"
            "case \"$*\" in\n"
            "  *-checkend*) exit 0 ;;\n"
            "  *-text*) echo 'X509v3 Subject Alternative Name: DNS:mask.example.com, DNS:cdn.example.com'; exit 0 ;;\n"
            "  *-pubkey*) echo PUBKEY; exit 0 ;;\n"
            "  *pkey*) echo PUBKEY; exit 0 ;;\n"
            "esac\nexit 0\n"
        )

    def haproxy_script(self) -> str:
        return "#!/bin/sh\n" + f"echo \"$*\" >> '{self.tool_log}'\n" + "exit 0\n"

    def command(self) -> list[str]:
        return [
            sys.executable, str(RENDERER),
            "--mtproxyl-dir", str(self.mtproxyl),
            "--settings", str(self.settings),
            "--domains", str(self.domains),
            "--ports", str(self.ports),
            "--services", str(self.services),
            "--active-config", str(self.active),
            "--output", str(self.output),
            "--haproxy-binary", str(self.haproxy),
            "--lets-encrypt-dir", str(self.le),
            "--git-command", str(self.bin / "git"),
            "--ss-command", str(self.bin / "ss"),
            "--systemctl-command", str(self.bin / "systemctl"),
            "--openssl-command", str(self.bin / "openssl"),
            "--show-diff",
        ]

    def run(self, *extra: str):
        env = os.environ.copy()
        env["PATH"] = f"{self.bin}:{env['PATH']}"
        return subprocess.run(self.command() + list(extra), text=True, capture_output=True, check=False, env=env)

    def close(self):
        self.temp.cleanup()


def main() -> None:
    fixture = Fixture()
    try:
        tracked = [fixture.settings, fixture.domains, fixture.ports, fixture.services, fixture.active]
        before = {path: path.read_bytes() for path in tracked}
        result = fixture.run()
        assert result.returncode == 0, result.stdout + result.stderr
        output = fixture.output.read_text(encoding="utf-8")
        assert "acl remnawave_sni" in output
        assert output.index("use_backend remnawave_xray if remnawave_sni") < output.index("use_backend mtproxyl_web_tls")
        assert "server telemt 127.0.0.1:15443 send-proxy" in output
        assert "server xray 127.0.0.1:1443 send-proxy" in output
        assert "bind 127.0.0.1:15444 accept-proxy ssl" in output
        assert "server web 127.0.0.1:15080" in output
        assert "server web 127.0.0.1:15080 send-proxy" not in output
        assert "# END SERVER-DEPLOYMENT SNI BOOTSTRAP" in output
        assert all(path.read_bytes() == value for path, value in before.items())
        assert fixture.output.stat().st_mode & 0o777 == 0o600
        log = fixture.tool_log.read_text(encoding="utf-8")
        assert "-c -q -f" in log
        assert "restart" not in log and "reload" not in log
    finally:
        fixture.close()

    # Active custom config must be a pinned byte-for-byte MTProxyL baseline
    # plus our managed bootstrap marker. An extra unowned line is a hard block.
    fixture = Fixture()
    try:
        fixture.active.write_text(fixture.active.read_text(encoding="utf-8") + "# operator change\n", encoding="utf-8")
        result = fixture.run()
        assert result.returncode == 1
        assert "unowned edits" in result.stderr
        assert not fixture.output.exists()
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        fixture.settings.write_text(fixture.settings.read_text(encoding="utf-8") + "WEB_LISTEN_ADDR='0.0.0.0'\n", encoding="utf-8")
        result = fixture.run()
        assert result.returncode == 1
        assert "WEB_LISTEN_ADDR" in result.stderr
        assert not fixture.output.exists()
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        fixture.settings.write_text(fixture.settings.read_text(encoding="utf-8") + "WEB_HOSTS='*.example.com'\n", encoding="utf-8")
        result = fixture.run()
        assert result.returncode == 1
        assert "wildcard" in result.stderr
        assert not fixture.output.exists()
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        fixture.settings.write_text(fixture.settings.read_text(encoding="utf-8").replace("WEB_ENABLED='true'", "WEB_ENABLED='false'"), encoding="utf-8")
        result = fixture.run()
        assert result.returncode == 1
        assert "WEB_ENABLED=true" in result.stderr
        assert not fixture.output.exists()
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        fixture.active.write_text(fixture.active.read_text(encoding="utf-8").replace("127.0.0.1:24443", "127.0.0.1:15443"), encoding="utf-8")
        result = fixture.run()
        assert result.returncode == 1
        assert "bootstrap Telemt backend" in result.stderr
        assert not fixture.output.exists()
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        fixture.output.write_text("preserve-existing\n", encoding="utf-8")
        existing = fixture.output.read_bytes()
        result = fixture.run()
        assert result.returncode == 1
        assert "candidate output already exists" in result.stderr
        assert fixture.output.read_bytes() == existing
    finally:
        fixture.close()

    print("MTProxyL offline WEB renderer acceptance tests passed.")


if __name__ == "__main__":
    main()
