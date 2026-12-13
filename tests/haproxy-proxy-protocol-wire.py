#!/usr/bin/env python3
"""Exercise real HAProxy send-proxy/send-proxy-v2 against a strict test receiver.

This proves HAProxy's emitted wire preamble and the fixture parser only. It does
not prove that Xray, MTProxyL, or any production backend accepts the preamble.
"""
from __future__ import annotations

import pathlib
import shutil
import socket
import socketserver
import subprocess
import tempfile
import threading
import time


V2_SIGNATURE = b"\r\n\r\n\x00\r\nQUIT\n"


def recv_exact(sock: socket.socket, count: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < count:
        part = sock.recv(count - len(chunks))
        if not part:
            raise ConnectionError("peer closed before complete PROXY header/payload")
        chunks.extend(part)
    return bytes(chunks)


def recv_line(sock: socket.socket, limit: int = 108) -> bytes:
    value = bytearray()
    while len(value) < limit:
        value.extend(recv_exact(sock, 1))
        if value.endswith(b"\r\n"):
            return bytes(value)
    raise ValueError("PROXY v1 line exceeds 108 bytes")


def parse_proxy_v1(sock: socket.socket) -> dict[str, object]:
    parts = recv_line(sock).decode("ascii").strip().split()
    if len(parts) != 6 or parts[0] != "PROXY" or parts[1] not in {"TCP4", "TCP6"}:
        raise ValueError(f"invalid PROXY v1 header: {parts!r}")
    return {
        "version": 1,
        "family": parts[1],
        "source": parts[2],
        "destination": parts[3],
        "source_port": int(parts[4]),
        "destination_port": int(parts[5]),
    }


def parse_proxy_v2(sock: socket.socket) -> dict[str, object]:
    fixed = recv_exact(sock, 16)
    if fixed[:12] != V2_SIGNATURE:
        raise ValueError("invalid PROXY v2 signature")
    if fixed[12] != 0x21 or fixed[13] != 0x11 or int.from_bytes(fixed[14:16], "big") != 12:
        raise ValueError("expected PROXY v2 PROXY command / INET STREAM address block")
    addresses = recv_exact(sock, 12)
    return {
        "version": 2,
        "family": "TCP4",
        "source": socket.inet_ntop(socket.AF_INET, addresses[0:4]),
        "destination": socket.inet_ntop(socket.AF_INET, addresses[4:8]),
        "source_port": int.from_bytes(addresses[8:10], "big"),
        "destination_port": int.from_bytes(addresses[10:12], "big"),
    }


class Receiver(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, mode: str):
        self.mode = mode
        self.records: list[dict[str, object]] = []
        self.errors: list[str] = []
        self.lock = threading.Lock()
        super().__init__(("127.0.0.1", 0), Handler)


class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        self.request.settimeout(3)
        receiver: Receiver = self.server  # type: ignore[assignment]
        try:
            if receiver.mode == "v1":
                metadata = parse_proxy_v1(self.request)
            elif receiver.mode == "v2":
                metadata = parse_proxy_v2(self.request)
            else:
                metadata = {"version": 0}
            payload = recv_exact(self.request, 4)
            metadata["payload"] = payload.decode("ascii")
            with receiver.lock:
                receiver.records.append(metadata)
            self.request.sendall(b"PONG")
        except Exception as exc:
            with receiver.lock:
                receiver.errors.append(repr(exc))


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_listener(process: subprocess.Popen, port: int, timeout: float = 5.0):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        if process.poll() is not None:
            output = process.stdout.read() if process.stdout else ""
            raise RuntimeError(f"HAProxy exited early ({process.returncode}): {output}")
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError as exc:
            last_error = exc
            time.sleep(0.05)
    raise TimeoutError(f"HAProxy did not listen on 127.0.0.1:{port}: {last_error}")


def exercise(front_port: int, receiver: Receiver):
    with socket.create_connection(("127.0.0.1", front_port), timeout=3) as client:
        client.settimeout(3)
        source = client.getsockname()
        client.sendall(b"PING")
        response = recv_exact(client, 4)
        assert response == b"PONG", response
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and not receiver.records and not receiver.errors:
        time.sleep(0.01)
    assert not receiver.errors, receiver.errors
    assert len(receiver.records) == 1, receiver.records
    record = receiver.records[0]
    assert record["payload"] == "PING", record
    if receiver.mode != "plain":
        assert record["source"] == source[0], record
        assert record["source_port"] == source[1], (record, source)
        assert record["destination"] == "127.0.0.1", record
        assert record["destination_port"] == front_port, (record, front_port)
    return record


def main():
    haproxy = shutil.which("haproxy")
    if not haproxy:
        raise SystemExit("FAIL: HAProxy binary is required; CI must install it before this test")

    receivers = {mode: Receiver(mode) for mode in ("v1", "v2", "plain")}
    threads = []
    for receiver in receivers.values():
        thread = threading.Thread(target=receiver.serve_forever, daemon=True)
        thread.start()
        threads.append(thread)

    front_ports = {mode: free_port() for mode in receivers}
    config = "\n".join([
        "global",
        "    maxconn 64",
        "defaults",
        "    mode tcp",
        "    timeout connect 2s",
        "    timeout client 5s",
        "    timeout server 5s",
        "frontend test_proxy_v1",
        f"    bind 127.0.0.1:{front_ports['v1']}",
        "    default_backend test_backend_v1",
        "backend test_backend_v1",
        f"    server receiver 127.0.0.1:{receivers['v1'].server_address[1]} send-proxy",
        "frontend test_proxy_v2",
        f"    bind 127.0.0.1:{front_ports['v2']}",
        "    default_backend test_backend_v2",
        "backend test_backend_v2",
        f"    server receiver 127.0.0.1:{receivers['v2'].server_address[1]} send-proxy-v2",
        "frontend test_plain",
        f"    bind 127.0.0.1:{front_ports['plain']}",
        "    default_backend test_backend_plain",
        "backend test_backend_plain",
        f"    server receiver 127.0.0.1:{receivers['plain'].server_address[1]}",
        "",
    ])
    process = None
    try:
        with tempfile.TemporaryDirectory(prefix="haproxy-proxy-wire-") as directory:
            config_path = pathlib.Path(directory) / "haproxy.cfg"
            pid_path = pathlib.Path(directory) / "haproxy.pid"
            config_path.write_text(config, encoding="utf-8")
            check = subprocess.run(
                [haproxy, "-c", "-f", str(config_path)],
                capture_output=True, text=True, timeout=10, check=False,
            )
            assert check.returncode == 0, check.stdout + check.stderr
            process = subprocess.Popen(
                [haproxy, "-db", "-f", str(config_path), "-p", str(pid_path)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            )
            for port in front_ports.values():
                wait_for_listener(process, port)
            v1 = exercise(front_ports["v1"], receivers["v1"])
            v2 = exercise(front_ports["v2"], receivers["v2"])
            plain = exercise(front_ports["plain"], receivers["plain"])
            assert v1["version"] == 1, v1
            assert v2["version"] == 2, v2
            assert plain["version"] == 0, plain
            print("PASS: real HAProxy emitted valid PROXY v1 and v2 headers.")
            print("PASS: strict fixture receiver recovered original source/destination tuples.")
            print("PASS: backend without send-proxy received application bytes without a preamble.")
            print("LIMIT: this does not prove Xray/MTProxyL production receiver compatibility or client traffic acceptance.")
    finally:
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
        for receiver in receivers.values():
            receiver.shutdown()
            receiver.server_close()
        for thread in threads:
            thread.join(timeout=1)


if __name__ == "__main__":
    main()
