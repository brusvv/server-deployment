#!/usr/bin/env python3
"""Mocked acceptance tests for the read-only MTProxyL runtime inspector."""
from __future__ import annotations

import pathlib
import socket
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
INSPECTOR = ROOT / "checks" / "mtproxyl-runtime-inspect.py"


def listener():
    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("127.0.0.1", 0))
    sock.listen(8)
    return sock, sock.getsockname()[1]


def main():
    with tempfile.TemporaryDirectory(prefix="mtproxyl-runtime-") as temp:
        root = pathlib.Path(temp)
        bindir = root / "bin"
        bindir.mkdir()
        settings, config = root / "settings.conf", root / "haproxy.cfg"
        haproxy, systemctl, ss = bindir / "haproxy", bindir / "systemctl", bindir / "ss"
        sockets, ports = [], {}
        for name in ("mtproto", "web_tls", "web_http", "site", "static", "xray"):
            sock, port = listener()
            sockets.append(sock)
            ports[name] = port

        settings.write_text(
            "FRONT_SERVER='haproxy'\nNGINX_CUSTOM_ENABLED='true'\n"
            "WEB_ENABLED='true'\nWEB_LAYOUT='shared'\nSELFMASK_ENABLED='true'\n"
            "SELFMASK_DOMAIN='mask.example.org'\nSELFMASK_NGINX_BACKEND_PORT='18444'\n"
            "WEB_DOMAIN='cdn.example.org'\nPROXY_PORT='24443'\n",
            encoding="utf-8",
        )
        config.write_text(
            "global\n    daemon\n"
            "frontend mtproxyl_http\n    bind *:18080\n"
            "frontend mtproxyl_public\n    bind *:24443\n"
            "    acl remnawave_sni req.ssl_sni -i api.example.org sync.example.org storage.example.org\n"
            "    use_backend remnawave_xray if remnawave_sni\n"
            "    use_backend mtproxyl_web_tls if { req.ssl_sni -i cdn.example.org }\n"
            "    default_backend mtproxyl_mtproto\n"
            "frontend mtproxyl_web\n"
            f"    bind 127.0.0.1:{ports['web_tls']} accept-proxy\n"
            "    default_backend mtproxyl_web_backend\n"
            "frontend mtproxyl_selfmask\n    bind 127.0.0.1:18444\n"
            "    default_backend mtproxyl_site\n"
            "backend mtproxyl_mtproto\n"
            f"    server mtproto 127.0.0.1:{ports['mtproto']} send-proxy\n"
            "backend mtproxyl_web_tls\n"
            f"    server web_tls 127.0.0.1:{ports['web_tls']} send-proxy\n"
            "backend mtproxyl_site\n"
            f"    server site 127.0.0.1:{ports['site']}\n"
            "backend mtproxyl_static\n"
            f"    server static 127.0.0.1:{ports['static']}\n"
            "backend mtproxyl_web_backend\n"
            f"    server web 127.0.0.1:{ports['web_http']}\n"
            "backend remnawave_xray\n"
            f"    server remnawave 127.0.0.1:{ports['xray']}\n",
            encoding="utf-8",
        )
        haproxy.write_text(
            "#!/bin/sh\nprintf '%s\n' 'Configuration file is valid'\nexit 0\n",
            encoding="utf-8",
        )
        haproxy.chmod(0o755)
        systemctl.write_text(
            "#!/bin/sh\ncat <<'EOF'\n"
            "LoadState=loaded\nActiveState=active\nSubState=running\n"
            "UnitFileState=enabled\nMainPID=234\n"
            f"ExecStart={{ path={haproxy} ; argv[]={haproxy} -Ws -f {config} ; pid=234 }}\n"
            "EOF\nexit 0\n",
            encoding="utf-8",
        )
        systemctl.chmod(0o755)

        lines = [
            'LISTEN 0 128 0.0.0.0:18080 0.0.0.0:* users:(("haproxy",pid=501,fd=7))',
            'LISTEN 0 128 0.0.0.0:24443 0.0.0.0:* users:(("haproxy",pid=501,fd=8))',
            f'LISTEN 0 128 127.0.0.1:{ports["web_tls"]} 0.0.0.0:* users:(("haproxy",pid=501,fd=9))',
            'LISTEN 0 128 127.0.0.1:18444 0.0.0.0:* users:(("haproxy",pid=501,fd=10))',
        ]
        for name, port in ports.items():
            owner = "xray" if name == "xray" else "mtproxyl"
            lines.append(f'LISTEN 0 128 127.0.0.1:{port} 0.0.0.0:* users:(("{owner}",pid=502,fd=11))')
        ss.write_text("#!/bin/sh\ncat <<'EOF'\n" + "\n".join(lines) + "\nEOF\nexit 0\n", encoding="utf-8")
        ss.chmod(0o755)

        command = [
            sys.executable, str(INSPECTOR), "--settings", str(settings), "--config", str(config),
            "--service", "mtproxyl-haproxy.service", "--binary", str(haproxy),
            "--systemctl", str(systemctl), "--ss", str(ss),
            "--xray-host", "127.0.0.1", "--xray-port", str(ports["xray"]),
        ]
        before = {p: p.read_bytes() for p in (settings, config, haproxy, systemctl, ss)}
        good = subprocess.run(command, capture_output=True, text=True, check=False)
        assert good.returncode == 0, good.stdout + good.stderr
        assert "READY WITH WARNINGS" in good.stdout
        assert "HAProxy syntax" in good.stdout
        assert "Remnawave SNI route" in good.stdout
        assert "Xray loopback target" in good.stdout
        assert "backend TCP remnawave_xray" in good.stdout
        assert "PROXY_PORT agreement" in good.stdout

        original_settings = settings.read_text(encoding="utf-8")
        settings.write_text(original_settings.replace("PROXY_PORT='24443'", "PROXY_PORT='24444'"), encoding="utf-8")
        mismatched_port = subprocess.run(command, capture_output=True, text=True, check=False)
        assert mismatched_port.returncode == 1 and "PROXY_PORT agreement" in mismatched_port.stdout
        settings.write_text(original_settings, encoding="utf-8")

        for path, value in before.items():
            assert path.read_bytes() == value, f"inspector modified {path}"

        systemctl.write_text(systemctl.read_text().replace("ActiveState=active", "ActiveState=inactive"))
        bad_unit = subprocess.run(command, capture_output=True, text=True, check=False)
        assert bad_unit.returncode == 1 and "systemd ActiveState" in bad_unit.stdout

        systemctl.write_text(systemctl.read_text().replace("ActiveState=inactive", "ActiveState=active"))
        ss.write_text(ss.read_text().replace('("haproxy",pid=501,fd=8)', '("rw-core",pid=501,fd=8)'))
        foreign = subprocess.run(command, capture_output=True, text=True, check=False)
        assert foreign.returncode == 1 and "not HAProxy" in foreign.stdout

        systemctl.write_text(systemctl.read_text().replace("ActiveState=inactive", "ActiveState=active"))
        ss.write_text(ss.read_text().replace('("rw-core",pid=501,fd=8)', '("haproxy",pid=501,fd=8)'))
        config.write_text(config.read_text().replace(
            f"server static 127.0.0.1:{ports['static']}", "server static 127.0.0.1:1"
        ))
        broken = subprocess.run(command, capture_output=True, text=True, check=False)
        assert broken.returncode == 1 and "backend TCP mtproxyl_static" in broken.stdout

        for sock in sockets:
            sock.close()

    print("MTProxyL runtime inspector mocked acceptance tests passed.")


if __name__ == "__main__":
    main()
