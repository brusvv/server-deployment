#!/usr/bin/env python3
"""PTY acceptance for the interactive domains and HTTP redirect wizard."""
from __future__ import annotations

import os
import pathlib
import pty
import re
import select
import shutil
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
WIZARD = ROOT / "installer" / "domain-wizard.sh"

def read_root_file(path: pathlib.Path) -> str:
    if os.geteuid() == 0:
        return path.read_text(encoding="utf-8")
    result = subprocess.run(
        ["sudo", "-n", "cat", str(path)],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def run_wizard(directory: pathlib.Path, inputs: str, language: str = "ru") -> tuple[str, int]:
    domains = directory / "domains.env"
    env = os.environ.copy()
    env["SD_LANGUAGE"] = language
    env["TERM"] = "xterm-256color"
    env.pop("NO_COLOR", None)
    command = (
        f'source "{WIZARD}"; '
        f'installer_domain_wizard "{domains}"'
    )

    pid, fd = pty.fork()
    if pid == 0:
        if os.geteuid() == 0:
            os.execvpe("bash", ["bash", "-c", command], env)
        os.execvpe(
            "sudo",
            ["sudo", "-n", "env", f"SD_LANGUAGE={language}", "bash", "-c", command],
            env,
        )

    os.write(fd, inputs.encode())
    output = bytearray()
    status = None
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            readable, _, _ = select.select([fd], [], [], 0.1)
            if readable:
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
        os.waitpid(pid, 0)
        raise AssertionError("domain wizard timed out: " + output.decode(errors="replace"))

    rendered = output.decode(errors="replace")
    return rendered, os.waitstatus_to_exitcode(status)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="installer-domain-wizard-") as tmp:
        directory = pathlib.Path(tmp)
        rendered, code = run_wizard(
            directory,
            "bad-domain\n"
            "PANEL-LAB.example.com\n"
            "sub-lab.example.com\n"
            "node-lab.example.com\n"
            "mask-lab.example.com\n"
            "web-lab.example.com\n"
            "extra1.example.com, extra2.example.com\n"
            "n\n"
            "panel-lab.example.com,sub-lab.example.com\n"
            "\n",
            language="ru_RU",
        )
        assert code == 0, rendered
        assert "ОШИБКА" in rendered and "bad-domain" in rendered, rendered
        assert "[д/н]" not in rendered and "[Д/н]" not in rendered, rendered
        assert "\x1b[1;36m" in rendered, "field labels should use cyan highlighting"
        assert "\x1b[1;33m" in rendered, "saved/default choices should use a distinct yellow color"
        assert "\x1b[37m" in rendered, "operator input and explanatory text should use neutral white"
        plain = re.sub(r"\x1b\[[0-9;?]*[ -/]*[@-~]", "", rendered)
        assert "Перенаправлять все HTTP-домены на HTTPS? [y/N]" in plain, rendered
        assert "Панель:" in rendered and "Подписки:" in rendered, rendered
        assert "Panel:" not in rendered and "HTTP redirect:" not in rendered, rendered
        domains_file = directory / "domains.env"
        content = read_root_file(domains_file)
        assert 'PANEL_DOMAIN="panel-lab.example.com"' in content
        assert 'REMNAWAVE_SNI_DOMAINS="panel-lab.example.com,sub-lab.example.com,node-lab.example.com,extra1.example.com,extra2.example.com"' in content
        assert 'HTTP_REDIRECT_DOMAINS="panel-lab.example.com,sub-lab.example.com"' in content
        assert domains_file.stat().st_mode & 0o777 == 0o600

        # Existing values are offered as defaults; "none" clears optional SNI,
        # while answering yes to the redirect question stores the all-host token.
        rendered, code = run_wizard(
            directory,
            "\n\n\n\n\n"
            "none\n"
            "y\n"
            "y\n",
        )
        assert code == 0, rendered
        content = read_root_file(domains_file)
        assert 'REMNAWAVE_SNI_DOMAINS="panel-lab.example.com,sub-lab.example.com,node-lab.example.com"' in content
        assert 'HTTP_REDIRECT_DOMAINS="all"' in content
        backups = list(directory.glob("domains.env.before-server-deployment.*"))
        assert len(backups) == 1, backups

        # Declining "all" and submitting an empty allowlist disables redirects.
        rendered, code = run_wizard(
            directory,
            "\n\n\n\n\n"
            "\n"
            "n\n"
            "\n"
            "y\n",
        )
        assert code == 0, rendered
        content = read_root_file(domains_file)
        assert 'HTTP_REDIRECT_DOMAINS=""' in content
        backups = list(directory.glob("domains.env.before-server-deployment.*"))
        assert len(backups) == 2, backups

    print("Installer domain wizard PTY tests passed.")


if __name__ == "__main__":
    main()
