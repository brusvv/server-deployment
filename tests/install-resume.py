#!/usr/bin/env python3
"""Extended+ entrypoint, resume instructions and strict validation."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROFILE = "remnawave-extended-plus"


def resume_hint(failed, language="en"):
    script = f'''
set -Eeuo pipefail
ROOT_DIR="/opt/server deployment"
source "{ROOT}/profiles/{PROFILE}/profile.sh"
eval "$(sed -n '/^_installer_resume_hint() {{/,/^}}/p' "{ROOT}/installer/main.sh")"
_installer_resume_hint "$1"
'''
    return subprocess.run(
        ["bash", "-c", script, "bash", failed], check=True, text=True,
        capture_output=True, env={**os.environ, "SD_LANGUAGE": language},
    ).stdout


class InstallResumeTests(unittest.TestCase):
    def test_documented_entrypoint_is_executable(self):
        self.assertTrue(os.access(ROOT / "install.sh", os.X_OK))

    def test_failure_after_remnawave_lists_remaining_stages_with_profile(self):
        for language in ("en", "ru"):
            lines = [l.strip() for l in resume_hint("api", language).splitlines()
                     if l.strip().startswith("sudo ")]
            self.assertEqual(
                [l.rsplit(" ", 1)[1] for l in lines],
                ["api", "proxy-stack", "validate", "routing-protection", "warp-masque"],
            )
            self.assertTrue(all(f"SD_INSTALL_PROFILE={PROFILE} " in l for l in lines))
            self.assertIn("server\\ deployment/install.sh", lines[0])

    def test_no_resume_advice_before_remnawave_is_complete(self):
        for stage in ("preflight", "system", "remnawave"):
            self.assertEqual(resume_hint(stage), "")

    def test_every_profile_stage_can_be_run_directly(self):
        installer = (ROOT / "install.sh").read_text(encoding="utf-8")
        output = subprocess.run(
            ["bash", "-c", f'source "{ROOT}/profiles/{PROFILE}/profile.sh"; '
             'printf "%s\\n" "${PROFILE_STAGES[@]}"'],
            check=True, text=True, capture_output=True,
        ).stdout.split()
        for stage in output:
            self.assertRegex(installer, rf"(?m)(^|;;)\s*{stage}\) run_stage", stage)

    def validate(self, audit_status, **env):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("lib", "checks", "modules"):
                (root / name).mkdir()
            shutil.copy(ROOT / "lib/common.sh", root / "lib/common.sh")
            shutil.copy(ROOT / "modules/06-validation.sh", root / "modules")
            for name in ("domains.sh", "ports.sh", "services.sh"):
                (root / "checks" / name).write_text("exit 0\\n")
            (root / "checks/remnawave-container-audit.sh").write_text(
                f"echo AUDIT-RAN\\nexit {audit_status}\\n")
            clean = {k: v for k, v in os.environ.items() if not k.startswith("SD_")}
            return subprocess.run(
                ["bash", str(root / "modules/06-validation.sh")], text=True,
                capture_output=True, env={**clean, "SD_ROOT": str(root), **env},
            )

    def test_extended_plus_run_fails_when_containers_are_not_healthy(self):
        result = self.validate(1, SD_INSTALL_PROFILE=PROFILE, SD_MODE="run")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("AUDIT-RAN", result.stdout)
        self.assertEqual(
            self.validate(0, SD_INSTALL_PROFILE=PROFILE, SD_MODE="run").returncode, 0)

    def test_check_mode_and_other_profiles_stay_diagnostic(self):
        for env in (
            {"SD_INSTALL_PROFILE": PROFILE, "SD_MODE": "check"},
            {"SD_INSTALL_PROFILE": PROFILE, "SD_MODE": "run", "SD_DRY_RUN": "1"},
            {"SD_INSTALL_PROFILE": "remnawave-standard", "SD_MODE": "run"},
            {"SD_MODE": "run"},
        ):
            result = self.validate(1, **env)
            self.assertEqual(result.returncode, 0, env)
            self.assertNotIn("AUDIT-RAN", result.stdout)


if __name__ == "__main__":
    unittest.main()
