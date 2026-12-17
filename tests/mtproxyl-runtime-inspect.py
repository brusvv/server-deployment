#!/usr/bin/env python3
"""Mocked acceptance tests for the read-only MTProxyL runtime inspector."""
from __future__ import annotations

import json
import os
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


def run(command, language=None):
    env = os.environ.copy()
    if language is not None:
        env["SD_LANGUAGE"] = language
    return subprocess.run(command, capture_output=True, text=True, check=False, env=env)


def main():
    with tempfile.TemporaryDirectory(prefix="mtproxyl-runtime-") as temp:
        root = pathlib.Path(temp)
        bindir = root / "bin"
        bindir.mkdir()
        settings, config = root / "settings.conf", root / "haproxy.cfg"
        haproxy, systemctl, ss = bindir / "haproxy", bindir / "systemctl", bindir / "ss"
        proc_root = root / "proc"
        (proc_root / "501").mkdir(parents=True)
        (proc_root / "501" / "cgroup").write_text(
            "0::/system.slice/mtproxyl-haproxy.service\n", encoding="utf-8"
        )
        sockets, ports = [], {}
        for name in ("mtproto", "web_tls", "web_http", "site", "xray"):
            sock, port = listener()
            sockets.append(sock)
            ports[name] = port
        # Pinned MTProxyL uses one static-file listener for both site/static backends.
        ports["static"] = ports["site"]

        settings.write_text(
            "FRONT_SERVER='haproxy'\nNGINX_CUSTOM_ENABLED='true'\n"
            "SELFMASK_ENABLED='true'\nSELFMASK_CERT_MODE='letsencrypt'\n"
            "SELFMASK_DOMAIN='mask.example.org'\nSELFMASK_NGINX_BACKEND_PORT='18444'\n"
            "WEB_ENABLED='true'\nWEB_LAYOUT='shared'\nWEB_DOMAIN='cdn.example.org'\n"
            "PROXY_PORT='24443'\n"
            f"WEB_TLS_PORT='{ports['web_tls']}'\n"
            f"WEB_MTPROXY_PORT='{ports['mtproto']}'\n"
            f"WEB_LISTEN_ADDR='127.0.0.1'\nWEB_LISTEN_PORT='{ports['web_http']}'\n",
            encoding="utf-8",
        )
        config.write_text(
            "global\n    daemon\n"
            "frontend mtproxyl_http\n    bind *:18080\n"
            "    default_backend mtproxyl_static\n"
            "frontend mtproxyl_public\n    mode tcp\n    bind *:24443\n"
            "    tcp-request inspect-delay 5s\n"
            "    tcp-request content accept if { req.ssl_hello_type 1 }\n"
            "    acl remnawave_sni req.ssl_sni -i api.example.org sync.example.org storage.example.org\n"
            "    use_backend remnawave_xray if remnawave_sni\n"
            "    use_backend mtproxyl_web_tls if { req.ssl_sni -i cdn.example.org }\n"
            "    default_backend mtproxyl_mtproto\n"
            "frontend mtproxyl_web\n"
            f"    bind 127.0.0.1:{ports['web_tls']} accept-proxy ssl crt /tmp/web.pem\n"
            "    default_backend mtproxyl_web\n"
            "frontend mtproxyl_selfmask\n"
            "    bind 127.0.0.1:18444 ssl crt /tmp/site.pem\n"
            "    default_backend mtproxyl_site\n"
            "backend mtproxyl_mtproto\n"
            f"    server mtproto 127.0.0.1:{ports['mtproto']} send-proxy\n"
            "backend mtproxyl_web_tls\n"
            f"    server web_tls 127.0.0.1:{ports['web_tls']} send-proxy\n"
            "backend mtproxyl_site\n"
            f"    server site 127.0.0.1:{ports['site']}\n"
            "backend mtproxyl_static\n"
            f"    server static 127.0.0.1:{ports['static']}\n"
            "backend mtproxyl_web\n"
            f"    server web 127.0.0.1:{ports['web_http']}\n"
            "backend remnawave_xray\n"
            f"    server remnawave 127.0.0.1:{ports['xray']} send-proxy\n",
            encoding="utf-8",
        )
        haproxy.write_text(
            "#!/bin/sh\nprintf '%s\\n' 'Configuration file is valid'\nexit 0\n",
            encoding="utf-8",
        )
        haproxy.chmod(0o755)
        systemctl.write_text(
            "#!/bin/sh\ncat <<'EOF'\n"
            "LoadState=loaded\nActiveState=active\nSubState=running\n"
            "UnitFileState=enabled\nMainPID=234\n"
            f"ExecStart={{ path={haproxy} ; argv[]={haproxy} -Ws -f {config} ; pid=234 }}\n"
            "ControlGroup=/system.slice/mtproxyl-haproxy.service\n"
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
        for name in ("mtproto", "web_http", "site", "xray"):
            owner = "xray" if name == "xray" else "telemt"
            port = ports[name]
            lines.append(
                f'LISTEN 0 128 127.0.0.1:{port} 0.0.0.0:* users:(("{owner}",pid=502,fd=11))'
            )
        ss.write_text(
            "#!/bin/sh\ncat <<'EOF'\n" + "\n".join(lines) + "\nEOF\nexit 0\n",
            encoding="utf-8",
        )
        ss.chmod(0o755)

        command = [
            sys.executable, str(INSPECTOR), "--settings", str(settings), "--config", str(config),
            "--service", "mtproxyl-haproxy.service", "--binary", str(haproxy),
            "--systemctl", str(systemctl), "--ss", str(ss), "--proc-root", str(proc_root),
            "--xray-host", "127.0.0.1", "--xray-port", str(ports["xray"]),
        ]
        before = {p: p.read_bytes() for p in (settings, config, haproxy, systemctl, ss)}
        original_settings = settings.read_text(encoding="utf-8")
        original_config = config.read_text(encoding="utf-8")

        linked_settings = root / "settings-link.conf"
        linked_settings.symlink_to(settings)
        linked_command = command.copy()
        linked_command[linked_command.index("--settings") + 1] = str(linked_settings)
        linked_result = run(linked_command, language="ru")
        assert linked_result.returncode == 1
        assert "файл отсутствует или является symlink" in linked_result.stdout
        assert "not a regular non-symlink file" not in linked_result.stdout

        good = run(command)
        assert good.returncode == 0, good.stdout + good.stderr
        assert "READY WITH WARNINGS" in good.stdout
        assert "cgroup PID 501" in good.stdout
        assert "shared endpoint already checked for mtproxyl_site" in good.stdout

        # A HAProxy-named listener outside the selected systemd unit is not
        # accepted as owned by MTProxyL, even when ExecStart matches.
        proc_cgroup = proc_root / "501" / "cgroup"
        proc_cgroup.write_text("0::/system.slice/foreign-haproxy.service\n", encoding="utf-8")
        foreign_cgroup = run(command)
        assert foreign_cgroup.returncode == 1
        assert "cgroup PID 501" in foreign_cgroup.stdout
        assert "outside /system.slice/mtproxyl-haproxy.service" in foreign_cgroup.stdout
        proc_cgroup.write_text(
            "0::/system.slice/mtproxyl-haproxy.service\n", encoding="utf-8"
        )

        # If ss cannot expose the listener PID, process-name evidence alone
        # must not pass the ownership gate.
        original_ss = ss.read_text(encoding="utf-8")
        ss.write_text(
            original_ss.replace('("haproxy",pid=501,fd=8)', '("haproxy",fd=8)'),
            encoding="utf-8",
        )
        no_listener_pid = run(command)
        assert no_listener_pid.returncode == 1
        assert "ss did not expose a PID" in no_listener_pid.stdout
        ss.write_text(original_ss, encoding="utf-8")

        structured = run(command + ["--json"])
        assert structured.returncode == 0, structured.stdout + structured.stderr
        structured_report = json.loads(structured.stdout)
        assert structured_report["schema_version"] == 2
        assert structured_report["config_binding"]["path"] == str(config.resolve())
        assert len(structured_report["config_binding"]["sha256"]) == 64
        assert structured_report["inspector"] == "mtproxyl.runtime.inspect"
        assert structured_report["status"] == "READY WITH WARNINGS"
        assert structured_report["counts"]["BLOCK"] == 0
        assert any(item["label"] == "Remnawave SNI route" for item in structured_report["checks"])
        proxy_evidence = [
            item for item in structured_report["checks"]
            if item["label"] == "PROXY Protocol negotiation"
        ]
        assert len(proxy_evidence) == 1
        assert proxy_evidence[0]["level"] == "WARN"
        assert "no PROXY preamble handshake" in proxy_evidence[0]["detail"]
        for label in (
            "HAProxy syntax", "Remnawave SNI route", "SNI route precedence",
            "Xray loopback target", "Xray PROXY sender", "WEB TLS PROXY receiver",
            "WEB TLS backend target", "MTProto backend target", "WEB HTTP backend target",
            "Selfmask frontend", "Selfmask site route", "PROXY_PORT agreement",
        ):
            assert label in good.stdout, f"missing {label}:\\n{good.stdout}"

        russian = run(command, language="ru")
        assert russian.returncode == 0, russian.stdout + russian.stderr
        assert "Проверка состояния MTProxyL" in russian.stdout
        assert "Активная конфигурация HAProxy" in russian.stdout
        assert "Маршрут Remnawave по SNI" in russian.stdout
        assert "ГОТОВО С ПРЕДУПРЕЖДЕНИЯМИ" in russian.stdout
        assert "[PASS]" in russian.stdout and "[BLOCK]" not in russian.stdout
        assert "Проверка синтаксиса HAProxy" in russian.stdout
        assert "Проверка готовности переключения HTTPS" in russian.stdout
        assert "Согласование PROXY Protocol" in russian.stdout
        assert "HAProxy использует" in russian.stdout
        assert "TCP-соединение установлено" in russian.stdout
        assert "READY WITH WARNINGS" not in russian.stdout

        invalid_range = run(command + ["--target-public-port", "70000"], language="ru")
        assert invalid_range.returncode == 1
        assert "[BLOCK] некорректный диапазон портов" in invalid_range.stdout

        invalid_range_json = run(command + ["--target-public-port", "70000", "--json"])
        assert invalid_range_json.returncode == 1
        invalid_report = json.loads(invalid_range_json.stdout)
        assert invalid_report["status"] == "BLOCKED"
        assert invalid_report["counts"]["BLOCK"] == 1

        # The inspector is strictly read-only.
        for path, value in before.items():
            assert path.read_bytes() == value, f"inspector modified {path}"

        settings.write_text(
            original_settings.replace("PROXY_PORT='24443'", "PROXY_PORT='24444'"),
            encoding="utf-8",
        )
        mismatch = run(command)
        assert mismatch.returncode == 1 and "PROXY_PORT agreement" in mismatch.stdout
        settings.write_text(original_settings, encoding="utf-8")

        config.write_text(
            original_config.replace(
                f"server remnawave 127.0.0.1:{ports['xray']} send-proxy",
                f"server remnawave 127.0.0.1:{ports['xray']}",
            ),
            encoding="utf-8",
        )
        no_xray_proxy = run(command)
        assert no_xray_proxy.returncode == 1 and "Xray PROXY sender" in no_xray_proxy.stdout

        config.write_text(
            original_config.replace(
                f"server web_tls 127.0.0.1:{ports['web_tls']} send-proxy",
                f"server web_tls 127.0.0.1:{ports['web_tls']}",
            ),
            encoding="utf-8",
        )
        no_web_proxy = run(command)
        assert no_web_proxy.returncode == 1 and "WEB TLS backend target" in no_web_proxy.stdout

        config.write_text(
            original_config.replace(
                f"bind 127.0.0.1:{ports['web_tls']} accept-proxy ssl",
                f"bind 127.0.0.1:{ports['web_tls']} ssl",
            ),
            encoding="utf-8",
        )
        no_web_receiver = run(command)
        assert no_web_receiver.returncode == 1 and "WEB TLS PROXY receiver" in no_web_receiver.stdout

        config.write_text(
            original_config.replace(
                f"server mtproto 127.0.0.1:{ports['mtproto']} send-proxy",
                f"server mtproto 127.0.0.1:{ports['mtproto']}",
            ),
            encoding="utf-8",
        )
        no_mtproto_proxy = run(command)
        assert no_mtproto_proxy.returncode == 1 and "MTProto backend target" in no_mtproto_proxy.stdout

        config.write_text(
            original_config.replace(
                "    use_backend remnawave_xray if remnawave_sni\n"
                "    use_backend mtproxyl_web_tls if { req.ssl_sni -i cdn.example.org }",
                "    use_backend mtproxyl_web_tls if { req.ssl_sni -i cdn.example.org }\n"
                "    use_backend remnawave_xray if remnawave_sni",
            ),
            encoding="utf-8",
        )
        wrong_route_order = run(command)
        assert wrong_route_order.returncode == 1 and "SNI route precedence" in wrong_route_order.stdout

        config.write_text(original_config, encoding="utf-8")
        systemctl.write_text(
            systemctl.read_text(encoding="utf-8").replace(
                "ActiveState=active", "ActiveState=inactive"
            ),
            encoding="utf-8",
        )
        bad_unit = run(command)
        assert bad_unit.returncode == 1 and "systemd ActiveState" in bad_unit.stdout

        systemctl.write_text(
            systemctl.read_text(encoding="utf-8").replace(
                "ActiveState=inactive", "ActiveState=active"
            ),
            encoding="utf-8",
        )
        ss.write_text(
            ss.read_text(encoding="utf-8").replace(
                '("haproxy",pid=501,fd=8)', '("rw-core",pid=501,fd=8)'
            ),
            encoding="utf-8",
        )
        foreign = run(command)
        assert foreign.returncode == 1 and "not HAProxy" in foreign.stdout

        ss.write_text(
            ss.read_text(encoding="utf-8").replace(
                '("rw-core",pid=501,fd=8)', '("haproxy",pid=501,fd=8)'
            ),
            encoding="utf-8",
        )
        config.write_text(
            original_config.replace(
                f"server static 127.0.0.1:{ports['static']}",
                "server static 127.0.0.1:1",
            ),
            encoding="utf-8",
        )
        broken_backend = run(command)
        assert broken_backend.returncode == 1
        assert "Selfmask static backend" in broken_backend.stdout
        assert "backend TCP mtproxyl_static" in broken_backend.stdout

        for sock in sockets:
            sock.close()

    print("MTProxyL runtime inspector mocked acceptance tests passed.")


if __name__ == "__main__":
    main()
