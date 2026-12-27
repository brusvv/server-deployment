#!/usr/bin/env python3
"""Exercise the real install.sh bridge CLI in a PTY with saved RU/EN language."""
from __future__ import annotations

import os
import pathlib
import pty
import shutil
import select
import subprocess
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]


def run(language: str, env_language: str | None = None) -> tuple[str, str]:
    with tempfile.TemporaryDirectory(prefix="install-cli-i18n-") as raw:
        temp = pathlib.Path(raw)
        project = temp / "project"
        home = temp / "home"
        (project / "lib").mkdir(parents=True)
        (project / "config").mkdir()
        (home / ".config" / "server-deployment").mkdir(parents=True)

        shutil.copy2(ROOT / "install.sh", project / "install.sh")
        shutil.copy2(ROOT / "lib" / "common.sh", project / "lib" / "common.sh")
        shutil.copy2(ROOT / "lib" / "config.sh", project / "lib" / "config.sh")

        original = 'SS_BRIDGE_ENABLED="0"\nSS_BRIDGE_PORT="9999"\n'
        (project / "config" / "ports.env").write_text(original, encoding="utf-8")
        (project / "config" / "services.env").write_text("", encoding="utf-8")
        (home / ".config" / "server-deployment" / "selected_language").write_text(
            language + "\n", encoding="utf-8"
        )

        env = os.environ.copy()
        env.pop("SD_LANGUAGE", None)
        if env_language is not None:
            env["SD_LANGUAGE"] = env_language
        env.pop("SUDO_USER", None)
        env["HOME"] = str(home)
        env.pop("XDG_CONFIG_HOME", None)
        env["TERM"] = "xterm"

        master, slave = pty.openpty()
        process = subprocess.Popen(
            ["bash", str(project / "install.sh"), "--configure-bridge"],
            cwd=project,
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            close_fds=True,
        )
        os.close(slave)
        output = bytearray()
        try:
            deadline = time.monotonic() + 10
            sent = False
            while time.monotonic() < deadline:
                remaining = max(0.0, deadline - time.monotonic())
                exited = process.poll() is not None
                readable, _, _ = select.select([master], [], [], min(0.1, remaining))
                if readable:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output.extend(chunk)
                    if not sent and (
                        b"Enable the bridge?" in output
                        or "Включить мост?".encode("utf-8") in output
                    ):
                        os.write(master, b"\r")
                        sent = True
                    continue
                # A child may exit without producing another byte; stop only
                # after the PTY has been drained, but never block past deadline.
                if exited:
                    break
            try:
                process.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                rendered_so_far = output.decode("utf-8", errors="replace")
                process.kill()
                process.wait()
                raise AssertionError(
                    f"{language}: install.sh timed out (prompt_reached={sent}); "
                    f"PTY output so far:\\n{rendered_so_far}"
                )
            status = process.wait()
        finally:
            os.close(master)
            if process.poll() is None:
                process.kill()
                process.wait()

        rendered = output.decode("utf-8", errors="replace")
        if not sent:
            raise AssertionError(f"{language}: bridge confirmation prompt was not reached: {rendered}")
        if status != 0:
            raise AssertionError(f"{language}: install.sh exited {status}: {rendered}")
        if (project / "config" / "ports.env").read_text(encoding="utf-8") != original:
            raise AssertionError(f"{language}: empty confirmation changed bridge settings")
        return rendered, original


def run_bootstrap_error(language: str) -> str:
    with tempfile.TemporaryDirectory(prefix="install-bootstrap-i18n-") as raw:
        temp = pathlib.Path(raw)
        project = temp / "bootstrap"
        home = temp / "home"
        install_dir = temp / "existing-not-a-checkout"
        project.mkdir()
        install_dir.mkdir()
        (home / ".config" / "server-deployment").mkdir(parents=True)
        shutil.copy2(ROOT / "install.sh", project / "install.sh")
        (home / ".config" / "server-deployment" / "selected_language").write_text(
            language + "\n", encoding="utf-8"
        )
        env = os.environ.copy()
        env.pop("SD_LANGUAGE", None)
        env.pop("SUDO_USER", None)
        env["HOME"] = str(home)
        env.pop("XDG_CONFIG_HOME", None)
        env["SD_INSTALL_DIR"] = str(install_dir)
        result = subprocess.run(
            ["bash", str(project / "install.sh")],
            cwd=project,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        rendered = result.stdout + result.stderr
        if result.returncode == 0:
            raise AssertionError(f"{language}: invalid bootstrap checkout unexpectedly passed")
        return rendered


def main() -> None:
    ru, _ = run("ru", env_language="ru_RU")
    en, _ = run("en")
    for fragment in ("Настройка Shadowsocks Bridge", "Включить мост?", "Настройки Shadowsocks Bridge не изменились"):
        if fragment not in ru:
            raise AssertionError(f"Russian CLI output is missing {fragment!r}")
    for fragment in ("Shadowsocks bridge setup", "Enable the bridge?", "settings are unchanged"):
        if fragment not in en:
            raise AssertionError(f"English CLI output is missing {fragment!r}")
    if "Enable the bridge?" in ru or "Включить мост?" in en:
        raise AssertionError("CLI did not use the saved interface language consistently")
    bootstrap_ru = run_bootstrap_error("ru")
    bootstrap_en = run_bootstrap_error("en")
    bootstrap_ru_regional = run_bootstrap_error("ru_RU")
    if "ОШИБКА:" not in bootstrap_ru or "не является копией server-deployment" not in bootstrap_ru:
        raise AssertionError(f"Russian bootstrap error was not localized: {bootstrap_ru}")
    if "ERROR:" not in bootstrap_en or "exists but is not a server-deployment checkout" not in bootstrap_en:
        raise AssertionError(f"English bootstrap error was not preserved: {bootstrap_en}")
    if "ОШИБКА:" not in bootstrap_ru_regional or "не является копией server-deployment" not in bootstrap_ru_regional:
        raise AssertionError(f"Regional Russian bootstrap error was not localized: {bootstrap_ru_regional}")

    print("install.sh RU/EN saved-language PTY and bootstrap checks passed.")


if __name__ == "__main__":
    main()
