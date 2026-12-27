#!/usr/bin/env python3
"""routing.whitelist keeps its public names while loading them on demand."""
import importlib
import subprocess
import sys
import unittest
from pathlib import Path

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))


class ExportTests(unittest.TestCase):
    def test_every_public_name_is_the_submodule_object(self):
        package = importlib.import_module("routing.whitelist")
        self.assertEqual(set(package.__all__), set(package._EXPORTS))
        for name, submodule in package._EXPORTS.items():
            module = importlib.import_module(f"routing.whitelist.{submodule}")
            self.assertIs(getattr(package, name), getattr(module, name), name)
        with self.assertRaises(AttributeError):
            package.no_such_name

    def test_each_access_style_works_in_a_fresh_interpreter(self):
        for code in (
            "from routing.whitelist import preview_client_whitelist, expand_dlc_tags",
            "import routing.whitelist as w; w.api.preview_client_whitelist; w.renderers",
            "from routing.whitelist import *; RendererError; WhitelistAPIError",
        ):
            self._run(code)

    def test_importing_dlc_does_not_load_panel_code(self):
        self._run(
            "import sys, routing.whitelist.dlc; "
            "assert not {'routing.whitelist.api', 'remnawave_api'} & set(sys.modules)"
        )

    def _run(self, code):
        prelude = f"import sys; sys.path.insert(0, {str(LIB)!r})\n"
        subprocess.run([sys.executable, "-B", "-c", prelude + code], check=True)


if __name__ == "__main__":
    unittest.main()
