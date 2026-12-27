#!/usr/bin/env python3
"""Every Panel writer module must dispatch API calls with identical arity."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

import remnawave_api  # noqa: E402
from routing import haproxy_xray_inbound, server_guard, subscription_settings  # noqa: E402
from routing.whitelist import api as whitelist_api  # noqa: E402

MODULES = (haproxy_xray_inbound, server_guard, subscription_settings, whitelist_api)


class DispatchTests(unittest.TestCase):
    def test_injected_transport_omits_absent_body(self):
        for module in MODULES:
            fake = mock.Mock(return_value="ok")
            with mock.patch.object(remnawave_api, "api_call") as real:
                self.assertEqual(module._api_call({}, "GET", "/x", api_call_fn=fake), "ok")
                module._api_call({}, "PATCH", "/x", {}, api_call_fn=fake)
            self.assertEqual(
                fake.call_args_list,
                [mock.call({}, "GET", "/x"), mock.call({}, "PATCH", "/x", {})],
            )
            real.assert_not_called()

    def test_default_transport_is_resolved_at_call_time(self):
        for module in MODULES:
            with mock.patch.object(remnawave_api, "api_call", return_value="ok") as real:
                self.assertEqual(module._api_call({}, "GET", "/x"), "ok")
                module._api_call({}, "POST", "/x", {"a": 1})
            self.assertEqual(
                real.call_args_list,
                [mock.call({}, "GET", "/x"), mock.call({}, "POST", "/x", {"a": 1})],
            )


if __name__ == "__main__":
    unittest.main()
