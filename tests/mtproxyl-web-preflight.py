#!/usr/bin/env python3
"""Mocked acceptance tests for the read-only MTProxyL WEB preflight."""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
PREFLIGHT = ROOT / "checks" / "mtproxyl-web-preflight.py"


def write_executable(path: pathlib.Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o700)


def run(command: list[str], extra_env: dict[str, str] | None = None):
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    return subprocess.run(command, text=True, capture_output=True, check=False, env=env)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="mtproxyl-web-preflight-") as temp:
        root = pathlib.Path(temp)
        mtproxyl = root / "opt" / "mtproxyl"
        lib = mtproxyl / "lib"
        letsencrypt = root / "letsencrypt" / "live"
        bin_dir = root / "bin"
        config_dir = root / "config"
        for directory in (lib, letsencrypt, bin_dir, config_dir):
            directory.mkdir(parents=True, exist_ok=True)

        settings = mtproxyl / "settings.conf"
        domains = config_dir / "domains.env"
        ports = config_dir / "ports.env"
        services = config_dir / "services.env"
        nft_settings = mtproxyl / "nft-rules.conf"
        config = mtproxyl / "haproxy-custom.cfg"
        binary = bin_dir / "haproxy"

        settings.write_text(
            "FRONT_SERVER='haproxy'\n"
            "NGINX_CUSTOM_ENABLED='true'\n"
            "SELFMASK_ENABLED='true'\n"
            "SELFMASK_CERT_MODE='letsencrypt'\n"
            "SELFMASK_DOMAIN='mask.example.com'\n"
            "WEB_DOMAIN='cdn.example.com'\n"
            "WEB_ENABLED='false'\n"
            "WEB_LAYOUT='shared'\n"
            "PROXY_MODE='mtproto'\n"
            "PROXY_PORT='443'\n"
            "WEB_MTPROXY_PORT='15443'\n"
            "WEB_TLS_PORT='15444'\n"
            "WEB_LISTEN_PORT='15080'\n"
            "WEB_DNS_CHECK='true'\n"
            "CUSTOM_IP='203.0.113.10'\n"
            "BLOCKLIST_COUNTRIES=''\n",
            encoding="utf-8",
        )
        domains.write_text(
            'PANEL_DOMAIN="panel.example.com"\n'
            'SUBSCRIPTION_DOMAIN="sub.example.com"\n'
            'SELFSTEAL_DOMAIN="node.example.com"\n'
            'SELFMASK_DOMAIN="mask.example.com"\n'
            'WEB_DOMAIN="cdn.example.com"\n'
            'REMNAWAVE_SNI_DOMAINS="panel.example.com sub.example.com node.example.com"\n',
            encoding="utf-8",
        )
        ports.write_text(
            'MTPROXYL_BOOTSTRAP_PORT="24443"\n'
            'MTPROTO_BACKEND_PORT="15443"\n'
            'WEB_TLS_PORT="15444"\n'
            'WEB_HTTP_PORT="15080"\n',
            encoding="utf-8",
        )
        services.write_text(
            'MTPROXYL_BOOTSTRAP_PORT="24443"\n'
            'HAPROXY_SNI_BOOTSTRAP_PORT="24444"\n'
            'MTPROXYL_LISTENER_PROCESS_HINT="logwatchd"\n'
            'XRAY_LISTENER_PROCESS_HINT="rw-core"\n',
            encoding="utf-8",
        )
        nft_settings.write_text(
            "NFT_ENABLED='false'\nZAPRET2_APPLIED='false'\n",
            encoding="utf-8",
        )

        (mtproxyl / "mtproxyl.sh").write_text(
            'VERSION="1.8.21"\n', encoding="utf-8"
        )
        (mtproxyl / ".branch").write_text(
            "10b789b29a079be295a3bf850660832716a8bb83\n", encoding="utf-8"
        )
        for name in ("front.sh", "web.sh", "web_hosts.sh", "selfmask.sh", "settings.sh"):
            (lib / name).write_text("# pinned fixture placeholder\n", encoding="utf-8")

        config.write_text(
            "global\n    daemon\n"
            "frontend mtproxyl_http\n    bind *:80\n"
            "frontend mtproxyl_sni_bootstrap\n    mode tcp\n    bind *:24444\n"
            "frontend mtproxyl_selfmask\n    bind 127.0.0.1:8444 ssl crt /tmp/site.pem\n",
            encoding="utf-8",
        )
        write_executable(
            binary,
            "#!/bin/sh\n"
            "if [ \"$1\" = \"-c\" ]; then exit 0; fi\n"
            "exit 1\n",
        )
        write_executable(
            bin_dir / "git",
            "#!/bin/sh\n"
            "case \"$*\" in\n"
            "  *mtproxyl.sh) echo a254dd5c74080972840b55e6b8b17e6f707eeadb ;;\n"
            "  *lib/front.sh) if [ \"$TEST_SOURCE_DRIFT\" = \"1\" ]; then echo drifted; else echo b38e88033fb096d0230354077f1f186b35459709; fi ;;\n"
            "  *lib/web.sh) echo f83f0ceb9cc0f8cbae4845500e14734bca28dd5c ;;\n"
            "  *lib/web_hosts.sh) echo 2523df418e48af32a7d13f139b3d3d1eecc7cb75 ;;\n"
            "  *lib/selfmask.sh) echo c342d49508b2f3ae74f3b5eaf52eafe6c62d638b ;;\n"
            "  *lib/settings.sh) echo 8b132745ca22ab325662f0ba953d00169057853e ;;\n"
            "  *) exit 1 ;;\n"
            "esac\n",
        )
        write_executable(
            bin_dir / "ss",
            "#!/bin/sh\n"
            "if [ \"$TEST_SS_FAIL\" = \"1\" ]; then echo 'netlink permission denied'; exit 1; fi\n"
            "cat <<'EOF'\n"
            'LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("rw-core",pid=100,fd=3))\n'
            'LISTEN 0 4096 0.0.0.0:80 0.0.0.0:* users:(("haproxy",pid=200,fd=4))\n'
            'LISTEN 0 4096 0.0.0.0:24444 0.0.0.0:* users:(("haproxy",pid=200,fd=5))\n'
            'LISTEN 0 4096 127.0.0.1:8444 0.0.0.0:* users:(("haproxy",pid=200,fd=6))\n'
            "EOF\n"
            "if [ \"$TEST_TELEMT_AT_BOOTSTRAP\" = \"1\" ]; then\n"
            " echo 'LISTEN 0 4096 0.0.0.0:24443 0.0.0.0:* users:((\"logwatchd\",pid=300,fd=7))'\n"
            "fi\n"
            "if [ \"$TEST_WEB_PORT_BUSY\" = \"1\" ]; then\n"
            " echo 'LISTEN 0 4096 127.0.0.1:15443 0.0.0.0:* users:((\"other\",pid=400,fd=8))'\n"
            "fi\n"
            "if [ \"$TEST_XRAY_MISSING\" = \"1\" ]; then\n"
            " echo 'LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:((\"other\",pid=100,fd=3))'\n"
            "fi\n"
            "exit 0\n",
        )
        write_executable(
            bin_dir / "getent",
            "#!/bin/sh\n"
            "echo '203.0.113.10 STREAM cdn.example.com'\n"
            "echo '203.0.113.10 DGRAM cdn.example.com'\n"
            "exit 0\n",
        )
        write_executable(
            bin_dir / "openssl",
            "#!/bin/sh\n"
            "case \"$*\" in\n"
            "  *-checkend*) exit 0 ;;\n"
            "  *-text*)\n"
            "    echo 'X509v3 Subject Alternative Name: DNS:mask.example.com, DNS:cdn.example.com'\n"
            "    exit 0 ;;\n"
            "  *-pubkey*) echo PUBKEY; exit 0 ;;\n"
            "  *pkey*) echo PUBKEY; exit 0 ;;\n"
            "esac\n"
            "exit 0\n",
        )
        write_executable(
            bin_dir / "systemctl",
            "#!/bin/sh\n"
            "cat <<'EOF'\n"
            "LoadState=loaded\nActiveState=active\nSubState=running\n"
            "UnitFileState=enabled\n"
            f"ExecStart={{ path={binary} ; argv[]={binary} -W -f {config} ; pid=200 }}\n"
            "EOF\n"
            "exit 0\n",
        )

        cert_dir = letsencrypt / "mask.example.com"
        cert_dir.mkdir(parents=True)
        cert = cert_dir / "fullchain.pem"
        key = cert_dir / "privkey.pem"
        cert.write_text("certificate fixture\n", encoding="utf-8")
        key.write_text("private key fixture\n", encoding="utf-8")
        cert.chmod(0o644)
        key.chmod(0o600)

        command = [
            sys.executable, str(PREFLIGHT),
            "--mtproxyl-dir", str(mtproxyl),
            "--settings", str(settings),
            "--domains", str(domains),
            "--ports", str(ports),
            "--services", str(services),
            "--nft-settings", str(nft_settings),
            "--haproxy-config", str(config),
            "--haproxy-binary", str(binary),
            "--ss-command", str(bin_dir / "ss"),
            "--systemctl-command", str(bin_dir / "systemctl"),
            "--getent-command", str(bin_dir / "getent"),
            "--openssl-command", str(bin_dir / "openssl"),
            "--git-command", str(bin_dir / "git"),
            "--letsencrypt-dir", str(letsencrypt),
            "--server-public-ip", "203.0.113.10",
        ]

        before = {
            path: path.read_bytes()
            for path in (settings, domains, ports, services, nft_settings, config, cert, key)
        }
        help_env = os.environ.copy()
        help_env["SD_LANGUAGE"] = "ru_RU"
        help_ru = subprocess.run(
            [sys.executable, str(PREFLIGHT), "--help"],
            text=True, capture_output=True, check=False, env=help_env,
        )
        assert help_ru.returncode == 0, help_ru.stderr
        assert "Предварительная проверка перехода на общий WEB-режим" in help_ru.stdout
        assert "Файл settings.conf MTProxyL" in help_ru.stdout

        help_env["SD_LANGUAGE"] = "en"
        help_en = subprocess.run(
            [sys.executable, str(PREFLIGHT), "--help"],
            text=True, capture_output=True, check=False, env=help_env,
        )
        assert help_en.returncode == 0, help_en.stderr
        assert "Read-only preflight for a registry-verified MTProxyL" in help_en.stdout
        assert "MTProxyL settings.conf" in help_en.stdout

        good = run(command, {"PATH": f"{bin_dir}:{os.environ['PATH']}"})
        assert good.returncode == 0, good.stdout + good.stderr

        russian = run(command, {"PATH": f"{bin_dir}:{os.environ['PATH']}", "SD_LANGUAGE": "ru"})
        assert russian.returncode == 0, russian.stdout + russian.stderr
        assert "Предварительная проверка MTProxyL WEB: ГОТОВО" in russian.stdout
        assert "Состояние активации WEB" in russian.stdout
        assert "Проверка конфликтов SNI" in russian.stdout
        assert "Состояние Telemt" in russian.stdout
        assert "Публичный порт Xray :443 сохранён" in russian.stdout
        assert "Количество TCP-сокетов:" in russian.stdout
        assert "Резервирование порта WEB_MTPROXY_PORT" in russian.stdout
        assert "Временный SNI listener" in russian.stdout
        assert "старый прямой listener Telemt" in russian.stdout
        assert "порт 15443 свободен" in russian.stdout
        assert "[PASS]" in russian.stdout

        # Unexpected external-tool diagnostics retain their cause behind a
        # localized operator-facing context.
        ss_failure = run(command, {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "SD_LANGUAGE": "ru",
            "TEST_SS_FAIL": "1",
        })
        assert ss_failure.returncode == 1
        assert "Список TCP-сокетов: исходное сообщение диагностики: netlink permission denied" in ss_failure.stdout
        for label in (
            "MTProxyL version", "MTProxyL commit marker",
            "MTProxyL source integrity lib/front.sh", "PROXY_PORT change side effects",
            "WEB DNS origin agreement", "WEB TLS certificate", "Public Xray :443 preserved",
            "Telemt listener handover state", "Temporary SNI listener",
            "WEB_MTPROXY_PORT reservation", "HAProxy syntax", "systemd ExecStart",
        ):
            assert label in good.stdout, f"missing {label}:\n{good.stdout}"

        for path, value in before.items():
            assert path.read_bytes() == value, f"preflight modified {path}"

        original_settings = settings.read_text(encoding="utf-8")
        settings.write_text(original_settings.replace("PROXY_PORT='443'", "PROXY_PORT='24443'"), encoding="utf-8")
        old_port = run(command, {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "TEST_TELEMT_AT_BOOTSTRAP": "1",
        })
        assert old_port.returncode == 1
        assert "native embedded-HAProxy shared WEB requires PROXY_PORT=443" in old_port.stdout
        old_port_ru = run(command, {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "TEST_TELEMT_AT_BOOTSTRAP": "1",
            "SD_LANGUAGE": "ru_RU",
        })
        assert old_port_ru.returncode == 1
        assert "для встроенной схемы shared WEB с HAProxy требуется PROXY_PORT=443" in old_port_ru.stdout
        assert "native embedded-HAProxy shared WEB requires PROXY_PORT=443" not in old_port_ru.stdout
        settings.write_text(original_settings, encoding="utf-8")

        # Unknown versions must fail closed even when their source marker and branch are internally consistent.
        cli_path = mtproxyl / "mtproxyl.sh"
        original_cli = cli_path.read_text(encoding="utf-8")
        cli_path.write_text(original_cli.replace('VERSION="1.8.21"', 'VERSION="1.8.25"'), encoding="utf-8")
        blocked_version = run(command, {"PATH": f"{bin_dir}:{os.environ['PATH']}"})
        assert blocked_version.returncode == 1
        assert "MTProxyL compatibility registry" in blocked_version.stdout
        assert "not Verified by the compatibility registry" in blocked_version.stdout
        cli_path.write_text(original_cli, encoding="utf-8")

        drifted_source = run(command, {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "TEST_SOURCE_DRIFT": "1",
        })
        assert drifted_source.returncode == 1
        assert "MTProxyL source integrity lib/front.sh" in drifted_source.stdout

        # Missing WEB_ENABLED/WEB_LAYOUT must not silently inherit safe defaults.
        missing_flags = original_settings.replace("WEB_ENABLED='false'\n", "").replace("WEB_LAYOUT='shared'\n", "")
        settings.write_text(missing_flags, encoding="utf-8")
        missing = run(command, {"PATH": f"{bin_dir}:{os.environ['PATH']}"})
        assert missing.returncode == 1
        assert "WEB activation state" in missing.stdout and "WEB_LAYOUT" in missing.stdout
        settings.write_text(original_settings, encoding="utf-8")

        # The Telemt WEB listener must never bind to a public interface.
        public_web_bind = original_settings + "WEB_LISTEN_ADDR='0.0.0.0'\n"
        settings.write_text(public_web_bind, encoding="utf-8")
        exposed = run(command, {"PATH": f"{bin_dir}:{os.environ['PATH']}"})
        assert exposed.returncode == 1 and "Telemt WEB bind scope" in exposed.stdout
        settings.write_text(original_settings, encoding="utf-8")

        stuck_telemt = run(command, {
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "TEST_TELEMT_AT_BOOTSTRAP": "1",
        })
        assert stuck_telemt.returncode == 1
        assert "old direct Telemt listener :24443 is still owned" in stuck_telemt.stdout

        nft_settings.write_text("NFT_ENABLED='true'\nZAPRET2_APPLIED='false'\n", encoding="utf-8")
        active_protection = run(command, {"PATH": f"{bin_dir}:{os.environ['PATH']}"})
        assert active_protection.returncode == 1 and "active protections would be migrated" in active_protection.stdout
        nft_settings.write_text("NFT_ENABLED='false'\nZAPRET2_APPLIED='false'\n", encoding="utf-8")

        busy = run(command, {"PATH": f"{bin_dir}:{os.environ['PATH']}", "TEST_WEB_PORT_BUSY": "1"})
        assert busy.returncode == 1 and "WEB_MTPROXY_PORT reservation" in busy.stdout

        wrong_owner = run(command, {"PATH": f"{bin_dir}:{os.environ['PATH']}", "TEST_XRAY_MISSING": "1"})
        assert wrong_owner.returncode == 1 and "Public Xray :443 preserved" in wrong_owner.stdout

        collision = domains.read_text(encoding="utf-8")
        domains.write_text(collision.replace(
            "REMNAWAVE_SNI_DOMAINS=\"panel.example.com sub.example.com node.example.com\"",
            "REMNAWAVE_SNI_DOMAINS=\"panel.example.com sub.example.com node.example.com cdn.example.com\"",
        ), encoding="utf-8")
        sni_collision = run(command, {"PATH": f"{bin_dir}:{os.environ['PATH']}"})
        assert sni_collision.returncode == 1 and "SNI collision check" in sni_collision.stdout
        domains.write_text(collision, encoding="utf-8")

        settings.write_text(original_settings.replace("WEB_DNS_CHECK='true'", "WEB_DNS_CHECK='false'"), encoding="utf-8")
        cdn = run(command, {"PATH": f"{bin_dir}:{os.environ['PATH']}"})
        assert cdn.returncode == 1 and "WEB_DNS_CHECK=false" in cdn.stdout

    print("MTProxyL WEB read-only preflight acceptance tests passed.")


if __name__ == "__main__":
    main()
