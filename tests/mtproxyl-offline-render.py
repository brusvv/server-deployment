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
        self.baseline_settings = self.config_dir / "settings-before-web.conf"
        self.baseline_config = self.root / "haproxy-before-web.cfg"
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
            'PANEL_DOMAIN="panel.example.com"\n'
            'SUBSCRIPTION_DOMAIN="sub.example.com"\n'
            'SELFSTEAL_DOMAIN="node.example.com"\n'
            'REMNAWAVE_SNI_DOMAINS="panel.example.com sub.example.com node.example.com"\n',
            encoding="utf-8",
        )
        self.ports.write_text(
            'MTPROXYL_BOOTSTRAP_PORT="24443"\n'
            'MTPROTO_BACKEND_PORT="15443"\n'
            'WEB_TLS_PORT="15444"\n'
            'WEB_HTTP_PORT="15080"\n', encoding="utf-8"
        )
        self.services.write_text(
            'HAPROXY_SNI_BOOTSTRAP_PORT="24444"\n'
            'XRAY_SEND_PROXY="1"\n'
            'XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED="1"\n'
            'XRAY_LISTENER_PROCESS_HINT="rw-core"\n'
            'MTPROXYL_LISTENER_PROCESS_HINT="logwatchd"\n', encoding="utf-8"
        )

        (self.mtproxyl / "mtproxyl.sh").write_text('VERSION="1.8.21"\n', encoding="utf-8")
        (self.mtproxyl / ".branch").write_text(
            "10b789b29a079be295a3bf850660832716a8bb83\n", encoding="utf-8"
        )
        for rel in SOURCE_BLOBS:
            path = self.mtproxyl / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.write_text("# pinned upstream fixture placeholder\n", encoding="utf-8")
        (self.mtproxyl / "lib" / "selfmask.sh").write_text(
            '_selfmask_cert_dir(){ echo "$LETSENCRYPT_LIVE_DIR/$SELFMASK_DOMAIN"; }\n', encoding="utf-8"
        )
        (self.mtproxyl / "lib" / "web.sh").write_text(WEB_SH, encoding="utf-8")
        (self.mtproxyl / "lib" / "web_hosts.sh").write_text("", encoding="utf-8")
        (self.mtproxyl / "lib" / "front.sh").write_text(FRONT_SH, encoding="utf-8")

        cert_dir = self.le / "mask.example.com"
        cert_dir.mkdir(parents=True)
        (cert_dir / "fullchain.pem").write_text("certificate fixture\n", encoding="utf-8")
        key = cert_dir / "privkey.pem"
        key.write_text("private key fixture\n", encoding="utf-8")
        key.chmod(0o600)

        self.write_tool("git", r'''case "$*" in
  *mtproxyl.sh) echo a254dd5c74080972840b55e6b8b17e6f707eeadb ;;
  *lib/front.sh) if [ "${TEST_SOURCE_DRIFT:-0}" = "1" ]; then echo drifted; else echo b38e88033fb096d0230354077f1f186b35459709; fi ;;
  *lib/web.sh) echo f83f0ceb9cc0f8cbae4845500e14734bca28dd5c ;;
  *lib/web_hosts.sh) echo 2523df418e48af32a7d13f139b3d3d1eecc7cb75 ;;
  *lib/selfmask.sh) echo c342d49508b2f3ae74f3b5eaf52eafe6c62d638b ;;
  *lib/settings.sh) echo 8b132745ca22ab325662f0ba953d00169057853e ;;
  *) exit 1 ;;
esac
''')
        self.write_tool("ss", r'''echo "ss $*" >> "$TOOL_LOG"
cat <<'EOF'
LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("rw-core",pid=1,fd=1))
LISTEN 0 4096 0.0.0.0:80 0.0.0.0:* users:(("haproxy",pid=3,fd=3))
LISTEN 0 4096 127.0.0.1:1443 0.0.0.0:* users:(("rw-core",pid=1,fd=2))
LISTEN 0 4096 127.0.0.1:15443 0.0.0.0:* users:(("logwatchd",pid=2,fd=1))
LISTEN 0 4096 127.0.0.1:15080 0.0.0.0:* users:(("logwatchd",pid=2,fd=2))
LISTEN 0 4096 0.0.0.0:24444 0.0.0.0:* users:(("haproxy",pid=3,fd=1))
LISTEN 0 4096 127.0.0.1:8444 0.0.0.0:* users:(("haproxy",pid=3,fd=2))
EOF
if [ "${TEST_STATIC_DOWN:-0}" != "1" ]; then
 echo 'LISTEN 0 4096 127.0.0.1:15481 0.0.0.0:* users:(("mtproxyl-static",pid=4,fd=1))'
fi
if [ "${TEST_BOOTSTRAP_LOOPBACK:-0}" = "1" ]; then
 echo 'LISTEN 0 4096 127.0.0.1:24444 0.0.0.0:* users:(("haproxy",pid=3,fd=6))'
fi
if [ "${TEST_WEB_TLS_BUSY:-0}" = "1" ]; then
 echo 'LISTEN 0 4096 127.0.0.1:15444 0.0.0.0:* users:(("haproxy",pid=3,fd=5))'
fi
if [ "${TEST_OLD_TELEMT_BUSY:-0}" = "1" ]; then
 echo 'LISTEN 0 4096 0.0.0.0:24443 0.0.0.0:* users:(("logwatchd",pid=2,fd=6))'
fi
if [ "${TEST_WRONG_XRAY_OWNER:-0}" = "1" ]; then
 echo 'LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("other",pid=1,fd=1))'
fi
exit 0
''')
        self.write_tool("systemctl", f'''cat <<'EOF'
LoadState=loaded
ActiveState=active
SubState=running
ExecStart={{ path={self.haproxy} ; argv[]={self.haproxy} -W -f {self.active} ; pid=3 }}
EOF
''')
        self.write_tool("openssl", r'''case "$*" in
  *-checkend*) exit 0 ;;
  *-text*)
    if [ "${TEST_BAD_SAN:-0}" = "1" ]; then
      echo 'X509v3 Subject Alternative Name: DNS:mask.example.com'
    else
      echo 'X509v3 Subject Alternative Name: DNS:mask.example.com, DNS:cdn.example.com'
    fi
    exit 0 ;;
  *-pubkey*) echo PUBKEY; exit 0 ;;
  *pkey*) echo PUBKEY; exit 0 ;;
esac
exit 1
''')
        self.write_tool("haproxy", r'''echo "haproxy $*" >> "$TOOL_LOG"
if [ "${TEST_HAPROXY_FAIL:-0}" = "1" ]; then echo 'synthetic syntax failure' >&2; exit 1; fi
exit 0
''')

        old_env = os.environ.copy()
        old_env.update({
            "INSTALL_DIR": str(self.mtproxyl), "MTPROXYL_DIR": str(self.mtproxyl),
            "LETSENCRYPT_LIVE_DIR": str(self.le),
            "SELFMASK_DOMAIN": "mask.example.com", "SELFMASK_ENABLED": "true",
            "SELFMASK_CERT_MODE": "letsencrypt", "NGINX_CUSTOM_ENABLED": "true",
            "FRONT_SERVER": "haproxy", "WEB_ENABLED": "false", "WEB_LAYOUT": "shared",
            "PROXY_MODE": "mtproto", "PROXY_PORT": "24443",
            "WEB_DOMAIN": "cdn.example.com", "WEB_LISTEN_ADDR": "127.0.0.1",
            "WEB_TLS_PORT": "15444", "WEB_MTPROXY_PORT": "15443",
            "WEB_LISTEN_PORT": "15080", "SELFMASK_NGINX_BACKEND_PORT": "8444",
            "WEB_FP_SEED": "fixture-seed", "LC_ALL": "C", "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
        })
        old = subprocess.run(
            ["bash", "--noprofile", "--norc", "-c", OLD_BASE_RENDER],
            text=True, capture_output=True, check=True, env=old_env, cwd=self.mtproxyl,
        ).stdout
        self.active.write_text(old + BOOTSTRAP, encoding="utf-8")
        baseline = self.settings.read_text(encoding="utf-8")
        baseline = baseline.replace("WEB_ENABLED='true'", "WEB_ENABLED='false'")
        baseline = baseline.replace("PROXY_MODE='combined'", "PROXY_MODE='mtproto'")
        baseline = baseline.replace("PROXY_PORT='443'", "PROXY_PORT='24443'")
        self.baseline_settings.write_text(baseline, encoding="utf-8")
        self.baseline_config.write_bytes(self.active.read_bytes())
        self.base_env = {
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "TOOL_LOG": str(self.tool_log),
            "SD_LANGUAGE": "en",
        }

    def write_tool(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text("#!/bin/sh\nset -eu\n" + body, encoding="utf-8")
        path.chmod(0o700)

    def command(self) -> list[str]:
        return [
            sys.executable, str(RENDERER),
            "--mtproxyl-dir", str(self.mtproxyl),
            "--settings", str(self.settings),
            "--domains", str(self.domains),
            "--ports", str(self.ports),
            "--services", str(self.services),
            "--active-config", str(self.active),
            "--baseline-config", str(self.baseline_config),
            "--baseline-settings", str(self.baseline_settings),
            "--output", str(self.output),
            "--haproxy-binary", str(self.haproxy),
            "--lets-encrypt-dir", str(self.le),
            "--git-command", str(self.bin / "git"),
            "--ss-command", str(self.bin / "ss"),
            "--openssl-command", str(self.bin / "openssl"),
            "--systemctl-command", str(self.bin / "systemctl"),
        ]

    def run(self, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.update(self.base_env)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(self.command(), text=True, capture_output=True, check=False, env=env)

    def close(self) -> None:
        self.temp.cleanup()


def expect_blocked(fixture: Fixture, env: dict[str, str] | None = None,
                   expected: str | None = None) -> None:
    before = {p: p.read_bytes() for p in (
        fixture.settings, fixture.baseline_settings, fixture.baseline_config,
        fixture.domains, fixture.ports, fixture.services, fixture.active,
    )}
    result = fixture.run(env)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "MTProxyL offline renderer: BLOCKED" in result.stdout, result.stdout
    if expected:
        assert expected in result.stderr, result.stderr
    assert not fixture.output.exists(), "blocked render must not publish a candidate"
    for path, data in before.items():
        assert path.read_bytes() == data, f"renderer changed {path} despite blocking"
    log = fixture.tool_log.read_text(encoding="utf-8") if fixture.tool_log.exists() else ""
    assert all("systemctl show" in line for line in log.splitlines() if line.startswith("systemctl ")), log


def happy_path() -> None:
    fixture = Fixture()
    try:
        before = {p: p.read_bytes() for p in (
            fixture.settings, fixture.baseline_settings, fixture.baseline_config,
            fixture.domains, fixture.ports, fixture.services, fixture.active,
            fixture.le / "mask.example.com" / "fullchain.pem",
            fixture.le / "mask.example.com" / "privkey.pem",
            fixture.mtproxyl / "mtproxyl.sh",
            fixture.mtproxyl / "lib" / "front.sh",
        )}
        result = fixture.run()
        assert result.returncode == 0, result.stdout + result.stderr
        assert "CANDIDATE READY" in result.stdout
        candidate = fixture.output.read_text(encoding="utf-8")
        public = candidate.split("frontend mtproxyl_public", 1)[1].split("\nbackend ", 1)[0]
        assert public.index("acl remnawave_sni") < public.index("use_backend remnawave_xray")
        assert public.index("use_backend remnawave_xray") < public.index("use_backend mtproxyl_web_tls")
        assert "default_backend mtproxyl_mtproto" in public
        assert "server remnawave 127.0.0.1:1443 send-proxy" in candidate
        assert "server mtproto 127.0.0.1:15443 send-proxy" in candidate
        assert "server web_tls 127.0.0.1:15444 send-proxy" in candidate
        assert "bind 127.0.0.1:15444 accept-proxy ssl" in candidate
        assert "server web 127.0.0.1:15080" in candidate
        assert "server web 127.0.0.1:15080 send-proxy" not in candidate
        assert "server telemt 127.0.0.1:15443 send-proxy" in candidate
        assert fixture.active.read_bytes() == before[fixture.active]
        for path, data in before.items():
            assert path.read_bytes() == data, f"happy-path render modified {path}"
        assert fixture.output.stat().st_mode & 0o777 == 0o600
        log = fixture.tool_log.read_text(encoding="utf-8")
        assert all("systemctl show" in line for line in log.splitlines() if line.startswith("systemctl ")), log
        assert not any("reload" in line or "restart" in line for line in log.splitlines()), log
    finally:
        fixture.close()


def localized_output() -> None:
    fixture = Fixture()
    try:
        result = fixture.run({"SD_LANGUAGE": "ru"})
        assert result.returncode == 0, result.stdout + result.stderr
        for expected in (
            "Исходный файл MTProxyL",
            "Проверка синтаксиса HAProxy",
            "Проверка отсутствия изменений",
            "КАНДИДАТ ГОТОВ",
            "Карта портов кандидата",
        ):
            assert expected in result.stdout, (expected, result.stdout)
        assert "CANDIDATE READY" not in result.stdout
        assert "Active config SHA-256" not in result.stdout
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        fixture.output.write_text("preserve-existing\n", encoding="utf-8")
        original = fixture.output.read_bytes()
        result = fixture.run({"SD_LANGUAGE": "ru"})
        assert result.returncode == 1, result.stdout + result.stderr
        assert "ОШИБКА:" in result.stderr
        assert "Предпросмотр WEB не пройден" in result.stdout
        assert fixture.output.read_bytes() == original
    finally:
        fixture.close()


def localized_error_context() -> None:
    fixture = Fixture()
    try:
        # A missing pinned source is a safe, deterministic preflight failure.
        missing = fixture.mtproxyl / "lib" / "web.sh"
        missing.unlink()
        result = fixture.run({"SD_LANGUAGE": "ru"})
        assert result.returncode == 1, result.stdout + result.stderr
        assert "ОШИБКА: Не удалось подготовить кандидатную конфигурацию HAProxy:" in result.stderr
        assert "pinned MTProxyL source is missing or symlinked" in result.stderr
        assert "Предпросмотр WEB не пройден" in result.stdout
        assert not fixture.output.exists()
    finally:
        fixture.close()


def main() -> None:
    happy_path()
    localized_output()

    cases = [
        ({"TEST_SOURCE_DRIFT": "1"}, None, "source drift"),
        ({"TEST_WEB_TLS_BUSY": "1"}, None, "WEB TLS receiver"),
        ({"TEST_OLD_TELEMT_BUSY": "1"}, None, "Old direct Telemt listener"),
        ({"TEST_WRONG_XRAY_OWNER": "1"}, None, "Public Xray :443"),
        ({"TEST_STATIC_DOWN": "1"}, None, "Selfmask static content listener"),
        ({"TEST_BOOTSTRAP_LOOPBACK": "1"}, None, "public/non-loopback"),
        ({"TEST_BAD_SAN": "1"}, None, "certificate lacks SAN"),
        ({"TEST_HAPROXY_FAIL": "1"}, None, "HAProxy rejected offline candidate"),
    ]
    for env, mutation, expected in cases:
        fixture = Fixture()
        try:
            if mutation:
                mutation(fixture)
            expect_blocked(fixture, env, expected)
        finally:
            fixture.close()

    fixture = Fixture()
    try:
        changed = fixture.active.read_text(encoding="utf-8").replace(
            "server static 127.0.0.1:15481", "server static 127.0.0.1:15482", 1
        )
        fixture.active.write_text(changed, encoding="utf-8")
        fixture.baseline_config.write_text(changed, encoding="utf-8")
        expect_blocked(fixture, expected="unowned edits")
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        changed = fixture.active.read_text(encoding="utf-8").replace(
            "backend sd_bootstrap_telemt\n    mode tcp",
            "backend sd_bootstrap_telemt\n    mode http",
            1,
        )
        fixture.active.write_text(changed, encoding="utf-8")
        fixture.baseline_config.write_text(changed, encoding="utf-8")
        expect_blocked(fixture, expected="sd_bootstrap_telemt must declare mode tcp")
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        changed = fixture.active.read_text(encoding="utf-8").replace(
            "    use_backend sd_bootstrap_xray if sd_remnawave_sni\n"
            "    default_backend sd_bootstrap_telemt",
            "    default_backend sd_bootstrap_telemt\n"
            "    use_backend sd_bootstrap_xray if sd_remnawave_sni",
            1,
        )
        fixture.active.write_text(changed, encoding="utf-8")
        fixture.baseline_config.write_text(changed, encoding="utf-8")
        expect_blocked(fixture, expected="bootstrap SNI ACL, Xray route and Telemt default are out of order")
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        changed = fixture.active.read_text(encoding="utf-8").replace(
            "server telemt 127.0.0.1:24443", "server telemt 127.0.0.1:24443 send-proxy", 1
        )
        fixture.active.write_text(changed, encoding="utf-8")
        fixture.baseline_config.write_text(changed, encoding="utf-8")
        expect_blocked(fixture, expected="old direct Telemt backend unexpectedly already sends PROXY")
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        for path in (fixture.settings, fixture.baseline_settings):
            path.write_text(path.read_text(encoding="utf-8") + "WEB_HOSTS='*.example.com'\n", encoding="utf-8")
        expect_blocked(fixture, expected="WEB_HOSTS wildcard")
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        for path in (fixture.settings, fixture.baseline_settings):
            path.write_text(path.read_text(encoding="utf-8") + "PROXY_BIND_IP='127.0.0.1'\n", encoding="utf-8")
        expect_blocked(fixture, expected="PROXY_BIND_IP must be a unicast")
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        duplicate = fixture.active.read_text(encoding="utf-8") + BOOTSTRAP
        fixture.active.write_text(duplicate, encoding="utf-8")
        fixture.baseline_config.write_text(duplicate, encoding="utf-8")
        expect_blocked(fixture, expected="exactly one complete managed bootstrap marker pair")
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        changed = fixture.active.read_text(encoding="utf-8").replace(
            "server telemt 127.0.0.1:24443", "server telemt 127.0.0.1:24444", 1
        )
        fixture.active.write_text(changed, encoding="utf-8")
        fixture.baseline_config.write_text(changed, encoding="utf-8")
        expect_blocked(fixture, expected="bootstrap Telemt backend must still target")
    finally:
        fixture.close()

    fixture = Fixture()
    try:
        fixture.output.write_text("preserve-existing\n", encoding="utf-8")
        existing = fixture.output.read_bytes()
        result = fixture.run()
        assert result.returncode == 1, result.stdout + result.stderr
        assert "candidate output already exists" in result.stderr
        assert fixture.output.read_bytes() == existing
    finally:
        fixture.close()

    print("MTProxyL offline WEB renderer acceptance tests passed.")


if __name__ == "__main__":
    main()
