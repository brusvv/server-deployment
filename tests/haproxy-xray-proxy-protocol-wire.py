#!/usr/bin/env python3
"""Real HAProxy -> real Xray PROXY v1/v2 loopback acceptance.

Uses Xray dokodemo-door only as a transparent TCP relay to a local echo fixture.
This proves Xray's PROXY receiver/parser and forwarding path, not VLESS/REALITY,
REALITY fallback, client-IP visibility at Nginx, or production Node acceptance.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import signal
import socket
import socketserver
import subprocess
import tempfile
import threading
import time

XRAY = os.environ.get("XRAY_BIN", "xray")
HAPROXY = shutil.which("haproxy")
PING = b"SD-PROXY-PING\n"
PONG = b"SD-PROXY-PONG\n"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class EchoState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.payloads: list[bytes] = []


class EchoHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(2)
        try:
            data = self.request.recv(4096)
            if not data:
                return
            with self.server.state.lock:
                self.server.state.payloads.append(data)
            if data == PING:
                self.request.sendall(PONG)
        except (OSError, TimeoutError):
            return


class EchoServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, handler, state):
        self.state = state
        super().__init__(address, handler)


def wait_listening(port: int, process: subprocess.Popen, name: str) -> None:
    deadline = time.monotonic() + 10
    last_error = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"{name} exited early with status {process.returncode}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError as exc:
            last_error = exc
            time.sleep(0.05)
    raise RuntimeError(f"{name} did not listen on 127.0.0.1:{port}: {last_error}")


def roundtrip(port: int, label: str) -> None:
    with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
        client.settimeout(3)
        client.sendall(PING)
        chunks = bytearray()
        while len(chunks) < len(PONG):
            part = client.recv(len(PONG) - len(chunks))
            if not part:
                break
            chunks.extend(part)
        received = bytes(chunks)
        if received != PONG:
            raise AssertionError(f"{label}: expected {PONG!r}, received {received!r}")


def main() -> None:
    if not HAPROXY:
        raise SystemExit("haproxy binary is required")
    xray_path = shutil.which(XRAY) if not Path(XRAY).is_file() else XRAY
    if not xray_path:
        raise SystemExit(f"Xray binary not found: {XRAY}")

    echo_state = EchoState()
    echo = EchoServer(("127.0.0.1", free_port()), EchoHandler, echo_state)
    echo_thread = threading.Thread(target=echo.serve_forever, daemon=True)
    echo_thread.start()

    xray_port = free_port()
    v1_port = free_port()
    v2_port = free_port()
    while len({echo.server_address[1], xray_port, v1_port, v2_port}) != 4:
        xray_port, v1_port, v2_port = free_port(), free_port(), free_port()

    with tempfile.TemporaryDirectory(prefix="xray-proxy-wire-") as temp:
        root = Path(temp)
        xray_config = {
            "log": {"loglevel": "warning"},
            "inbounds": [{
                "tag": "proxy-wire-fixture",
                "listen": "127.0.0.1",
                "port": xray_port,
                "protocol": "dokodemo-door",
                "settings": {
                    "address": "127.0.0.1",
                    "port": echo.server_address[1],
                    "network": "tcp",
                },
                "streamSettings": {
                    "network": "tcp",
                    "sockopt": {"acceptProxyProtocol": True},
                },
            }],
            "outbounds": [{"tag": "direct", "protocol": "freedom"}],
        }
        config_path = root / "xray.json"
        config_path.write_text(json.dumps(xray_config), encoding="utf-8")
        haproxy_config = root / "haproxy.cfg"
        haproxy_config.write_text(
            "global\n  maxconn 64\n"
            "defaults\n  mode tcp\n  timeout connect 3s\n"
            "  timeout client 5s\n  timeout server 5s\n"
            f"frontend proxy_v1\n  bind 127.0.0.1:{v1_port}\n"
            "  default_backend xray_v1\n"
            "backend xray_v1\n"
            f"  server xray 127.0.0.1:{xray_port} send-proxy\n"
            f"frontend proxy_v2\n  bind 127.0.0.1:{v2_port}\n"
            "  default_backend xray_v2\n"
            "backend xray_v2\n"
            f"  server xray 127.0.0.1:{xray_port} send-proxy-v2\n",
            encoding="utf-8",
        )

        xray_log = (root / "xray.log").open("w", encoding="utf-8")
        haproxy_log = (root / "haproxy.log").open("w", encoding="utf-8")
        xray = subprocess.Popen(
            [str(xray_path), "run", "-c", str(config_path)],
            stdout=xray_log, stderr=subprocess.STDOUT,
        )
        haproxy = None
        try:
            wait_listening(xray_port, xray, "Xray")
            check = subprocess.run(
                [HAPROXY, "-c", "-f", str(haproxy_config)],
                text=True, capture_output=True, timeout=10,
            )
            if check.returncode:
                raise RuntimeError(f"HAProxy config invalid: {check.stdout}\n{check.stderr}")
            haproxy = subprocess.Popen(
                [HAPROXY, "-db", "-f", str(haproxy_config)],
                stdout=haproxy_log, stderr=subprocess.STDOUT,
            )
            wait_listening(v1_port, haproxy, "HAProxy")

            roundtrip(v1_port, "PROXY v1")
            roundtrip(v2_port, "PROXY v2")

            # The Xray listener requires a PROXY preamble. A direct application
            # payload must not reach the echo target.
            with socket.create_connection(("127.0.0.1", xray_port), timeout=3) as direct:
                direct.settimeout(2)
                direct.sendall(PING)
                try:
                    direct.recv(64)
                except (ConnectionResetError, OSError):
                    pass
            time.sleep(0.2)

            with echo_state.lock:
                payloads = list(echo_state.payloads)
            if payloads.count(PING) != 2:
                raise AssertionError(
                    f"expected exactly two forwarded PING payloads (v1/v2); got {payloads!r}"
                )

            print("PASS: real HAProxy send-proxy (v1) reached real Xray acceptProxyProtocol.")
            print("PASS: real HAProxy send-proxy-v2 reached real Xray acceptProxyProtocol.")
            print("PASS: Xray forwarded application bytes to the isolated TCP echo target.")
            print("PASS: direct application bytes without a PROXY preamble were not forwarded.")
            print("LIMIT: no VLESS/REALITY handshake, fallback, Nginx client-IP or production Node acceptance was tested.")
        finally:
            for process in (haproxy, xray):
                if process is not None and process.poll() is None:
                    process.send_signal(signal.SIGTERM)
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
            xray_log.close()
            haproxy_log.close()
            echo.shutdown()
            echo.server_close()
            echo_thread.join(timeout=2)


if __name__ == "__main__":
    main()
