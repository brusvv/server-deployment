#!/usr/bin/env python3
"""Fixture tests for read-only HAProxy runtime discovery."""
from __future__ import annotations
import tempfile
import unittest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.haproxy_runtime import DiscoveryError, _argv_from_execstart, _config_paths, _listeners, discover_haproxy_runtime


class Runner:
    def __init__(self, values):
        self.values, self.calls = values, []
    def __call__(self, command):
        self.calls.append(command)
        if command[0] == "ss":
            return self.values["ss"]
        unit = command[-1]
        if unit not in self.values:
            raise DiscoveryError("unit unavailable")
        return self.values[unit]


class HaproxyRuntimeTests(unittest.TestCase):
    def test_config_argument_forms(self):
        self.assertEqual(_config_paths(["haproxy", "-f", "/a.cfg", "-f/b.cfg", "--config=/c.cfg"]),
                         ["/a.cfg", "/b.cfg", "/c.cfg"])

    def test_systemd_execstart_config_is_read_when_process_is_not_running(self):
        argv = _argv_from_execstart(
            "{ path=/usr/sbin/haproxy ; argv[]=/usr/sbin/haproxy -Ws -f /etc/haproxy/haproxy.cfg ; "
            "ignore_errors=no ; start_time=[n/a] ; }"
        )
        self.assertEqual(_config_paths(argv), ["/etc/haproxy/haproxy.cfg"])

    def test_listener_parser_keeps_address_family_and_pid(self):
        rows = _listeners(
            'LISTEN 0 4096 0.0.0.0:443 0.0.0.0:* users:(("haproxy",pid=123,fd=7))\n'
            'LISTEN 0 4096 [::]:8443 [::]:* users:(("haproxy",pid=124,fd=8))\n')
        self.assertEqual([(x["family"], x["address"], x["port"]) for x in rows],
                         [("ipv4", "0.0.0.0", 443), ("ipv6", "::", 8443)])
        self.assertEqual(rows[0]["pids"], [123])

    def test_not_found_unit_is_not_an_error(self):
        result = discover_haproxy_runtime(units=["haproxy.service"],
            runner=Runner({"ss": "", "haproxy.service": "LoadState=not-found\n"}))
        self.assertEqual(result["units"][0]["status"], "NOT_FOUND")

    def test_active_unit_binds_process_config_and_listener(self):
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp) / "321"
            proc.mkdir()
            (proc / "cmdline").write_bytes(b"/opt/haproxy\0-Ws\0-f\0/opt/custom.cfg\0")
            (proc / "cgroup").write_text("0::/system.slice/mtproxyl-haproxy.service\n")
            (proc / "exe").symlink_to("/usr/sbin/haproxy")
            runner = Runner({
                "ss": 'LISTEN 0 4096 *:443 *:* users:(("haproxy",pid=321,fd=6))\n',
                "mtproxyl-haproxy.service": (
                    "LoadState=loaded\nActiveState=active\nSubState=running\nMainPID=321\n"
                    "FragmentPath=/etc/systemd/system/mtproxyl-haproxy.service\n"
                    "ExecStart={ path=/opt/haproxy ; argv[]=/opt/haproxy -Ws -f /opt/custom.cfg ; ignore_errors=no ; }\n"
                )})
            unit = discover_haproxy_runtime(units=["mtproxyl-haproxy.service"],
                runner=runner, proc_root=temp)["units"][0]
        self.assertEqual(unit["status"], "ACTIVE")
        self.assertEqual(unit["config_binding"], "PROCESS")
        self.assertEqual(unit["effective_config_paths"], ["/opt/custom.cfg"])
        self.assertEqual(unit["process"]["executable"], "/usr/sbin/haproxy")
        self.assertEqual(unit["binary_binding"], "UNIT_PROCESS_MISMATCH")
        self.assertEqual(unit["listeners"][0]["processes"][0]["pid"], 321)
        self.assertEqual([x["port"] for x in unit["listeners"]], [443])

    def test_unit_process_config_mismatch_is_visible(self):
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp) / "321"
            proc.mkdir()
            (proc / "cmdline").write_bytes(b"haproxy\0-f\0/run/actual.cfg\0")
            (proc / "cgroup").write_text("0::/system.slice/haproxy.service\n")
            (proc / "exe").symlink_to("/usr/sbin/haproxy")
            runner = Runner({"ss": "", "haproxy.service":
                "LoadState=loaded\nActiveState=active\nMainPID=321\n"
                "ExecStart={ path=/usr/sbin/haproxy ; argv[]=/usr/sbin/haproxy -f /etc/haproxy/haproxy.cfg ; }\n"})
            unit = discover_haproxy_runtime(units=["haproxy.service"],
                runner=runner, proc_root=temp)["units"][0]
        self.assertEqual(unit["config_binding"], "UNIT_PROCESS_MISMATCH")
        self.assertEqual(unit["binary_binding"], "MATCH")
        self.assertEqual(unit["effective_config_paths"], ["/run/actual.cfg"])

    def test_inactive_unit_is_not_active(self):
        unit = discover_haproxy_runtime(units=["haproxy.service"],
            runner=Runner({"ss": "", "haproxy.service":
                "LoadState=loaded\nActiveState=inactive\nMainPID=0\n"}))["units"][0]
        self.assertEqual(unit["status"], "INACTIVE")

    def test_unit_query_failure_is_unknown(self):
        unit = discover_haproxy_runtime(units=["haproxy.service"],
            runner=Runner({"ss": ""}))["units"][0]
        self.assertEqual(unit["status"], "UNKNOWN")

    def test_listener_inventory_failure_fails_closed(self):
        def fail(_command):
            raise DiscoveryError("ss unavailable")
        with self.assertRaises(DiscoveryError):
            discover_haproxy_runtime(runner=fail)

    def test_only_read_commands_are_invoked(self):
        runner = Runner({"ss": "", "haproxy.service": "LoadState=not-found\n"})
        discover_haproxy_runtime(units=["haproxy.service"], runner=runner)
        self.assertEqual(runner.calls[0], ["ss", "-H", "-lntp"])
        self.assertTrue(all(call[0] in {"ss", "systemctl"} for call in runner.calls))


if __name__ == "__main__":
    unittest.main()
