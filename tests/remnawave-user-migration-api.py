#!/usr/bin/env python3
"""Fixture-backed API regression for Remnawave user migration.

The test runs the real Bash migration function in a PTY. Docker and curl are
replaced with deterministic fixtures; jq/date/install are real system tools.
No live Panel, Docker daemon, or external network is used.
"""
from __future__ import annotations

import json
import os
import pathlib
import pty
import select
import shutil
import signal
import stat
import subprocess
import tempfile
import textwrap
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "lib" / "remnawave-users.sh"


def user(source_id: str, username: str, short_uuid: str, vless_uuid: str) -> dict:
    return {
        "id": source_id,
        "username": username,
        "status": "ACTIVE",
        "short_uuid": short_uuid,
        "vless_uuid": vless_uuid,
        "trojan_password": None,
        "ss_password": None,
        "traffic_limit_bytes": "1048576",
        "traffic_limit_strategy": "NO_RESET",
        "expire_at": "2027-01-01T00:00:00.000Z",
        "created_at": None,
        "last_traffic_reset_at": None,
        "description": "fixture account",
        "tag": "MIGRATION_TEST",
        "telegram_id": None,
        "email": f"{username}@example.test",
        "hwid_device_limit": "2",
        "active_squad_names": ["default"],
    }


def write_json(path: pathlib.Path, value: object) -> None:
    path.write_text(json.dumps(value, separators=(",", ":")) + "\n", encoding="utf-8")


def prepare(tmp: pathlib.Path) -> dict[str, pathlib.Path | dict[str, str]]:
    panel = tmp / "source-panel"
    panel.mkdir()
    (panel / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (panel / ".env").write_text(
        "POSTGRES_USER=postgres\nPOSTGRES_DB=remnawave\n", encoding="utf-8"
    )

    fixture_dir = tmp / "fixtures"
    fixture_dir.mkdir()
    source_json = fixture_dir / "source.json"
    squads_json = fixture_dir / "squads.json"
    state_json = fixture_dir / "target-state.json"
    post_log = fixture_dir / "post-log.jsonl"
    auth_log = fixture_dir / "auth-log.jsonl"
    fail_marker = fixture_dir / "fail-once.marker"
    lost_response_marker = fixture_dir / "lost-response-once.marker"
    malformed_response_marker = fixture_dir / "malformed-response-once.marker"
    block_marker = fixture_dir / "block-post.marker"
    release_marker = fixture_dir / "release-post.marker"
    sync_fail_marker = fixture_dir / "sync-fail-once.marker"
    journal_dir = tmp / "journal"
    write_json(
        source_json,
        {
            "users": [
                user("9007199254740993", "alice", "short-alice", "11111111-1111-4111-8111-111111111111"),
                user("9007199254740994", "bob", "short-bob", "22222222-2222-4222-8222-222222222222"),
            ]
        },
    )
    write_json(
        squads_json,
        {"response": {"internalSquads": [{"name": "default", "uuid": "squad-default"}]}},
    )
    write_json(state_json, {"users": {}})

    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(
        "#!/usr/bin/env bash\nset -Eeuo pipefail\ncat \"$MIGRATION_SOURCE_JSON\"\n",
        encoding="utf-8",
    )
    docker.chmod(0o755)

    curl = bin_dir / "curl"
    curl.write_text(
        textwrap.dedent(
            r'''            #!/usr/bin/env python3
            import json
            import os
            import pathlib
            import stat
            import sys
            import time
            import urllib.parse

            args = sys.argv[1:]

            def after(flag, default=None):
                try:
                    return args[args.index(flag) + 1]
                except (ValueError, IndexError):
                    return default

            def load(path, default):
                p = pathlib.Path(path)
                return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default

            def save(path, value):
                if path and path != "/dev/null":
                    pathlib.Path(path).write_text(json.dumps(value), encoding="utf-8")

            out_path = after("-o")
            auth_path = after("-K")
            write_format = after("-w")
            method = after("-X", "GET")
            data_arg = after("--data-binary")
            url = next((arg for arg in reversed(args) if arg.startswith("https://")), "")
            if auth_path:
                auth_file = pathlib.Path(auth_path)
                if not auth_file.is_file():
                    sys.exit(97)
                auth_mode = stat.S_IMODE(auth_file.stat().st_mode)
                auth_text = auth_file.read_text(encoding="utf-8")
                with open(os.environ["MIGRATION_AUTH_LOG"], "a", encoding="utf-8") as stream:
                    stream.write(json.dumps({
                        "path": str(auth_file),
                        "mode": auth_mode,
                        "fixture_token_present": "fixture-token" in auth_text,
                    }) + "\n")
                if auth_mode != 0o600 or "Authorization: Bearer fixture-token" not in auth_text:
                    sys.exit(98)

            state_path = pathlib.Path(os.environ["MIGRATION_STATE_JSON"])
            state = load(state_path, {"users": {}})
            parsed = urllib.parse.urlsplit(url)
            path = parsed.path
            code = 404
            response = {"message": "not found"}
            lose_response = False
            malformed_response_mode = ""

            if path.endswith("/api/internal-squads"):
                code = 200
                response = load(os.environ["MIGRATION_SQUADS_JSON"], {"response": {"internalSquads": []}})
            elif "/api/users/by-username/" in path:
                username = urllib.parse.unquote(path.rsplit("/", 1)[-1])
                record = state["users"].get(username)
                if record is not None:
                    code = 200
                    response = {"response": record}
            elif "/api/users/by-short-uuid/" in path:
                short_uuid = urllib.parse.unquote(path.rsplit("/", 1)[-1])
                record = next(
                    (item for item in state["users"].values() if item.get("shortUuid") == short_uuid),
                    None,
                )
                if record is not None:
                    code = 200
                    response = {"response": record}
            elif method == "POST" and path.endswith("/api/users"):
                if not data_arg or not data_arg.startswith("@"):
                    sys.exit(96)
                payload = json.loads(pathlib.Path(data_arg[1:]).read_text(encoding="utf-8"))
                username = payload["username"]
                block_username = os.environ.get("MIGRATION_BLOCK_POST_USERNAME", "")
                if username == block_username:
                    pathlib.Path(os.environ["MIGRATION_BLOCK_MARKER"]).write_text(
                        "POST paused while Apply lock is held", encoding="utf-8"
                    )
                    release_path = pathlib.Path(os.environ["MIGRATION_RELEASE_MARKER"])
                    deadline = time.monotonic() + 15
                    while not release_path.exists():
                        if time.monotonic() >= deadline:
                            sys.exit(95)
                        time.sleep(0.02)
                fail_username = os.environ.get("MIGRATION_FAIL_USERNAME", "")
                marker = pathlib.Path(os.environ["MIGRATION_FAIL_MARKER"])
                if username == fail_username and not marker.exists():
                    marker.write_text("failed once", encoding="utf-8")
                    code = 500
                    response = {"message": "injected fixture failure"}
                else:
                    numeric_ids = [int(item["id"]) for item in state["users"].values()]
                    new_id = max(numeric_ids, default=1000) + 1
                    record = dict(payload)
                    record["id"] = new_id
                    record["activeInternalSquads"] = [
                        {"uuid": value} for value in payload.get("activeInternalSquads", [])
                    ]
                    state["users"][username] = record
                    save(state_path, state)
                    code = 201
                    response = {"response": {"id": new_id}}
                    lost_username = os.environ.get("MIGRATION_LOST_RESPONSE_USERNAME", "")
                    lost_marker = pathlib.Path(os.environ["MIGRATION_LOST_RESPONSE_MARKER"])
                    if username == lost_username and not lost_marker.exists():
                        lost_marker.write_text("response lost after server-side create", encoding="utf-8")
                        lose_response = True
                    malformed_mode = os.environ.get("MIGRATION_MALFORMED_2XX_MODE", "")
                    malformed_marker = pathlib.Path(os.environ["MIGRATION_MALFORMED_RESPONSE_MARKER"])
                    if username == os.environ.get("MIGRATION_MALFORMED_2XX_USERNAME", "") and malformed_mode and not malformed_marker.exists():
                        malformed_marker.write_text(malformed_mode, encoding="utf-8")
                        malformed_response_mode = malformed_mode
                with open(os.environ["MIGRATION_POST_LOG"], "a", encoding="utf-8") as stream:
                    stream.write(json.dumps({
                        "username": username,
                        "status": code,
                        "payload": payload,
                    }) + "\n")

            # Simulate a transport reset after the server persisted the user.
            # curl exits non-zero and never writes an HTTP response to its output file.
            if lose_response:
                sys.exit(7)
            if malformed_response_mode == "invalid":
                pathlib.Path(out_path).write_text("{invalid-json", encoding="utf-8")
            elif malformed_response_mode == "empty":
                pathlib.Path(out_path).write_text("", encoding="utf-8")
            elif malformed_response_mode == "missing-id":
                save(out_path, {"response": {}})
            else:
                save(out_path, response)
            if write_format:
                sys.stdout.write(str(code))
            sys.exit(0)
            '''
        ).lstrip(),
        encoding="utf-8",
    )
    curl.chmod(0o755)

    wrapper = tmp / "run-migration.sh"
    wrapper.write_text(
        """#!/usr/bin/env bash
set -Eeuo pipefail
header() { printf '\\n%s\\n' "$1"; }
info() { printf 'INFO: %s\\n' "$*" >&2; }
warn() { printf 'WARN: %s\\n' "$*" >&2; }
err() { printf 'ERROR: %s\\n' "$*" >&2; }
ok() { printf 'OK: %s\\n' "$*" >&2; }
source "$MIGRATION_LIBRARY"
remnawave_users_migrate
""",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)

    env = os.environ.copy()
    env.update(
        REMNAWAVE_DIR=str(panel),
        REMNAWAVE_MIGRATION_JOURNAL_DIR=str(journal_dir),
        MIGRATION_LIBRARY=str(LIBRARY),
        MIGRATION_SOURCE_JSON=str(source_json),
        MIGRATION_SQUADS_JSON=str(squads_json),
        MIGRATION_STATE_JSON=str(state_json),
        MIGRATION_POST_LOG=str(post_log),
        MIGRATION_AUTH_LOG=str(auth_log),
        MIGRATION_FAIL_MARKER=str(fail_marker),
        MIGRATION_FAIL_USERNAME="bob",
        MIGRATION_LOST_RESPONSE_MARKER=str(lost_response_marker),
        MIGRATION_LOST_RESPONSE_USERNAME="",
        MIGRATION_MALFORMED_RESPONSE_MARKER=str(malformed_response_marker),
        MIGRATION_MALFORMED_2XX_USERNAME="",
        MIGRATION_MALFORMED_2XX_MODE="",
        MIGRATION_BLOCK_POST_USERNAME="",
        MIGRATION_BLOCK_MARKER=str(block_marker),
        MIGRATION_RELEASE_MARKER=str(release_marker),
        MIGRATION_SYNC_FAIL_MARKER=str(sync_fail_marker),
        PATH=str(bin_dir) + os.pathsep + env.get("PATH", ""),
    )
    return {
        "wrapper": wrapper,
        "source": source_json,
        "squads": squads_json,
        "state": state_json,
        "post_log": post_log,
        "auth_log": auth_log,
        "fail_marker": fail_marker,
        "journal_dir": journal_dir,
        "env": env,
        "tmp": tmp,
    }


def run_pty(
    wrapper: pathlib.Path,
    env: dict[str, str],
    input_steps: list[tuple[str, str]],
) -> tuple[int, str]:
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("bash", ["bash", str(wrapper)], env)
    output = bytearray()
    step_index = 0
    deadline = time.monotonic() + 20
    status = None
    while time.monotonic() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.1)
        if ready:
            try:
                chunk = os.read(fd, 8192)
                if chunk:
                    output.extend(chunk)
            except OSError:
                pass
        rendered = output.decode(errors="replace")
        if step_index < len(input_steps):
            prompt, response = input_steps[step_index]
            if prompt in rendered:
                os.write(fd, response.encode())
                step_index += 1
        waited, child_status = os.waitpid(pid, os.WNOHANG)
        if waited == pid:
            status = child_status
            break
    if status is None:
        os.kill(pid, 9)
        _, status = os.waitpid(pid, 0)
        raise AssertionError("migration PTY test timed out")
    return os.waitstatus_to_exitcode(status), output.decode(errors="replace")

def start_pty(wrapper: pathlib.Path, env: dict[str, str]) -> tuple[int, int, bytearray]:
    pid, fd = pty.fork()
    if pid == 0:
        os.execvpe("bash", ["bash", str(wrapper)], env)
    return pid, fd, bytearray()


def send_pty_step(
    pid: int,
    fd: int,
    output: bytearray,
    prompt: str,
    response: str,
    timeout: float = 20,
) -> None:
    deadline = time.monotonic() + timeout
    while prompt not in output.decode(errors="replace"):
        ready, _, _ = select.select([fd], [], [], 0.1)
        if ready:
            try:
                chunk = os.read(fd, 8192)
                if chunk:
                    output.extend(chunk)
            except OSError:
                pass
        waited, _ = os.waitpid(pid, os.WNOHANG)
        if waited == pid:
            raise AssertionError(
                f"migration exited before prompt {prompt!r}: "
                + output.decode(errors="replace")
            )
        if time.monotonic() >= deadline:
            raise AssertionError(
                f"timed out waiting for prompt {prompt!r}: "
                + output.decode(errors="replace")
            )
    os.write(fd, response.encode())


def finish_pty(
    pid: int,
    fd: int,
    output: bytearray,
    timeout: float = 20,
) -> tuple[int, str]:
    deadline = time.monotonic() + timeout
    status = None
    while time.monotonic() < deadline:
        ready, _, _ = select.select([fd], [], [], 0.1)
        if ready:
            try:
                chunk = os.read(fd, 8192)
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
        _, status = os.waitpid(pid, 0)
        raise AssertionError("concurrent migration PTY test timed out")
    return os.waitstatus_to_exitcode(status), output.decode(errors="replace")


def journal_records(path: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="remnawave-user-migration-api-") as directory:
        tmp = pathlib.Path(directory)
        fx = prepare(tmp)
        wrapper = fx["wrapper"]
        env = dict(fx["env"])

        # Dry-run must validate the fixtures but perform no POST and create no journal.
        dry_status, dry_output = run_pty(
            wrapper,
            env,
            [
                ("URL целевой панели", "https://panel.example.test\n"),
                ("API token", "fixture-token\n"),
                ("Выберите режим", "1\n"),
            ],
        )
        assert dry_status == 0, dry_output
        assert "Dry-run завершён" in dry_output, dry_output
        assert not fx["post_log"].exists(), "dry-run issued a user-creation POST"
        assert not fx["journal_dir"].exists(), "dry-run created the migration journal directory"
        assert "fixture-token" not in dry_output

        # First Apply: Alice is created, Bob fails once. The successful creation
        # remains on the target and both outcomes are journaled; no false rollback claim.
        apply_steps = [
            ("URL целевой панели", "https://panel.example.test\n"),
            ("API token", "fixture-token\n"),
            ("Выберите режим", "2\n"),
            ("Для запуска введите yes", "yes\n"),
        ]
        first_status, first_output = run_pty(wrapper, env, apply_steps)
        assert first_status == 1, first_output
        assert "Частичный перенос" in first_output, first_output
        state = json.loads(fx["state"].read_text(encoding="utf-8"))
        assert list(state["users"]) == ["alice"], {"state": state, "output": first_output, "post_log": fx["post_log"].read_text(encoding="utf-8") if fx["post_log"].exists() else ""}
        journal = fx["journal_dir"] / "remnawave-users-panel.example.test.jsonl"
        assert journal.is_file(), "Apply did not create its operation journal"
        assert stat.S_IMODE(fx["journal_dir"].stat().st_mode) == 0o700
        assert stat.S_IMODE(journal.stat().st_mode) == 0o600
        records = journal_records(journal)
        assert [record["status"] for record in records] == ["CREATED", "FAILED"], records
        assert records[0]["source_user_id"] == "9007199254740993", records
        journal_text = journal.read_text(encoding="utf-8")
        assert "fixture-token" not in journal_text
        assert "11111111-1111-4111-8111-111111111111" not in journal_text
        post_records = [json.loads(line) for line in fx["post_log"].read_text(encoding="utf-8").splitlines()]
        assert [record["username"] for record in post_records] == ["alice", "bob"], post_records
        assert all("sourceUserId" not in record["payload"] for record in post_records), post_records

        # Second Apply: exact reconciliation skips Alice; Bob is retried and created.
        second_status, second_output = run_pty(wrapper, env, apply_steps)
        assert second_status == 0, second_output
        state = json.loads(fx["state"].read_text(encoding="utf-8"))
        assert set(state["users"]) == {"alice", "bob"}, state
        records = journal_records(journal)
        assert [record["status"] for record in records] == [
            "CREATED", "FAILED", "RECONCILED", "CREATED"
        ], records
        post_records = [json.loads(line) for line in fx["post_log"].read_text(encoding="utf-8").splitlines()]
        assert [record["username"] for record in post_records] == ["alice", "bob", "bob"], post_records

        # A target-side conflict must fail closed before another POST.
        state["users"]["alice"]["status"] = "DISABLED"
        write_json(fx["state"], state)
        before_posts = len(post_records)
        conflict_status, conflict_output = run_pty(wrapper, env, apply_steps)
        assert conflict_status == 1, conflict_output
        assert "данные пользователя отличаются" in conflict_output, conflict_output
        after_posts = [json.loads(line) for line in fx["post_log"].read_text(encoding="utf-8").splitlines()]
        assert len(after_posts) == before_posts, "target conflict caused a new POST"

        # Restore exact target state, then hold the OS lock from an independent
        # process. A second Apply must fail closed before issuing any POST.
        state["users"]["alice"]["status"] = "ACTIVE"
        write_json(fx["state"], state)
        lock_file = pathlib.Path(str(journal) + ".lock")
        assert lock_file.is_file(), "Apply did not create its persistent lock file"
        assert stat.S_IMODE(lock_file.stat().st_mode) == 0o600
        lock_holder = subprocess.Popen(
            ["flock", "-n", str(lock_file), "sleep", "5"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            time.sleep(0.2)
            locked_posts_before = len(
                fx["post_log"].read_text(encoding="utf-8").splitlines()
            )
            locked_status, locked_output = run_pty(wrapper, env, apply_steps)
            assert locked_status == 1, locked_output
            assert "Другой процесс Apply уже выполняет перенос" in locked_output, locked_output
            locked_posts_after = len(
                fx["post_log"].read_text(encoding="utf-8").splitlines()
            )
            assert locked_posts_after == locked_posts_before, (
                "lock contention caused a new POST", locked_output
            )
        finally:
            lock_holder.terminate()
            lock_holder.wait(timeout=5)

        # Exercise two actual migration processes. Pause the first after it
        # has acquired flock but before the first POST reaches the fixture. The
        # second process completes its own preflight and must fail on the lock.
        concurrent_root = tmp / "two-process-concurrency"
        concurrent_root.mkdir()
        concurrent_fx = prepare(concurrent_root)
        concurrent_env = dict(concurrent_fx["env"])
        concurrent_env["MIGRATION_FAIL_USERNAME"] = ""
        concurrent_env["MIGRATION_BLOCK_POST_USERNAME"] = "alice"
        first_pid, first_fd, first_output = start_pty(
            concurrent_fx["wrapper"], concurrent_env
        )
        for prompt, response in apply_steps:
            send_pty_step(
                first_pid, first_fd, first_output, prompt, response
            )
        block_marker = pathlib.Path(concurrent_env["MIGRATION_BLOCK_MARKER"])
        release_marker = pathlib.Path(concurrent_env["MIGRATION_RELEASE_MARKER"])
        block_deadline = time.monotonic() + 10
        while not block_marker.exists() and time.monotonic() < block_deadline:
            time.sleep(0.02)
        assert block_marker.exists(), (
            "first migration did not reach the paused POST",
            first_output.decode(errors="replace"),
        )

        concurrent_second_status, concurrent_second_output = run_pty(
            concurrent_fx["wrapper"], concurrent_env, apply_steps
        )
        assert concurrent_second_status == 1, concurrent_second_output
        assert "Другой процесс Apply уже выполняет перенос" in concurrent_second_output, concurrent_second_output
        assert not concurrent_fx["post_log"].exists(), (
            "second migration issued a POST while the first was paused"
        )

        release_marker.write_text("continue", encoding="utf-8")
        concurrent_first_status, concurrent_first_output = finish_pty(
            first_pid, first_fd, first_output
        )
        assert concurrent_first_status == 0, concurrent_first_output
        concurrent_state = json.loads(
            concurrent_fx["state"].read_text(encoding="utf-8")
        )
        assert set(concurrent_state["users"]) == {"alice", "bob"}, concurrent_state
        concurrent_posts = [
            json.loads(line)
            for line in concurrent_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert [record["username"] for record in concurrent_posts] == [
            "alice", "bob"
        ], concurrent_posts
        concurrent_journal = (
            concurrent_fx["journal_dir"]
            / "remnawave-users-panel.example.test.jsonl"
        )
        assert [record["status"] for record in journal_records(concurrent_journal)] == [
            "CREATED", "CREATED"
        ]

        # Reproduce the stale-preflight race: both processes complete
        # their read-only target reconciliation before either confirms Apply.
        # The first process migrates and releases the lock; only then does the
        # second confirm. It must refresh target_matches under the lock and
        # reconcile both users instead of issuing duplicate POST requests.
        stale_root = tmp / "stale-preflight-after-lock-wait"
        stale_root.mkdir()
        stale_fx = prepare(stale_root)
        stale_env = dict(stale_fx["env"])
        stale_env["MIGRATION_FAIL_USERNAME"] = ""
        stale_steps = apply_steps[:3]
        stale_first_pid, stale_first_fd, stale_first_output = start_pty(
            stale_fx["wrapper"], stale_env
        )
        for prompt, response in stale_steps:
            send_pty_step(
                stale_first_pid, stale_first_fd, stale_first_output, prompt, response
            )
        send_pty_step(
            stale_first_pid, stale_first_fd, stale_first_output,
            "Для запуска введите yes", ""
        )

        stale_second_pid, stale_second_fd, stale_second_output = start_pty(
            stale_fx["wrapper"], stale_env
        )
        for prompt, response in stale_steps:
            send_pty_step(
                stale_second_pid, stale_second_fd, stale_second_output, prompt, response
            )
        send_pty_step(
            stale_second_pid, stale_second_fd, stale_second_output,
            "Для запуска введите yes", ""
        )

        os.write(stale_first_fd, b"yes\\n")
        stale_first_status, stale_first_result = finish_pty(
            stale_first_pid, stale_first_fd, stale_first_output
        )
        assert stale_first_status == 0, stale_first_result

        os.write(stale_second_fd, b"yes\\n")
        stale_second_status, stale_second_result = finish_pty(
            stale_second_pid, stale_second_fd, stale_second_output
        )
        os.close(stale_first_fd)
        os.close(stale_second_fd)
        assert stale_second_status == 0, stale_second_result
        stale_state = json.loads(stale_fx["state"].read_text(encoding="utf-8"))
        assert set(stale_state["users"]) == {"alice", "bob"}, stale_state
        stale_posts = [
            json.loads(line)
            for line in stale_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert [record["username"] for record in stale_posts] == [
            "alice", "bob"
        ], stale_posts
        stale_journal = (
            stale_fx["journal_dir"]
            / "remnawave-users-panel.example.test.jsonl"
        )
        assert [record["status"] for record in journal_records(stale_journal)] == [
            "CREATED", "CREATED", "RECONCILED", "RECONCILED"
        ]

        # Kill the lock owner and its child process group while the fake
        # POST is paused. The kernel must release flock; a fresh process must
        # continue without deleting or replacing the persistent lock file.
        killed_root = tmp / "killed-lock-owner"
        killed_root.mkdir()
        killed_fx = prepare(killed_root)
        killed_env = dict(killed_fx["env"])
        killed_env["MIGRATION_FAIL_USERNAME"] = ""
        killed_env["MIGRATION_BLOCK_POST_USERNAME"] = "alice"
        killed_pid, killed_fd, killed_output = start_pty(
            killed_fx["wrapper"], killed_env
        )
        for prompt, response in apply_steps:
            send_pty_step(
                killed_pid, killed_fd, killed_output, prompt, response
            )
        killed_block_marker = pathlib.Path(killed_env["MIGRATION_BLOCK_MARKER"])
        killed_deadline = time.monotonic() + 10
        while not killed_block_marker.exists() and time.monotonic() < killed_deadline:
            time.sleep(0.02)
        assert killed_block_marker.exists(), (
            "lock owner did not reach the paused POST",
            killed_output.decode(errors="replace"),
        )
        killed_lock_file = (
            killed_fx["journal_dir"]
            / "remnawave-users-panel.example.test.jsonl.lock"
        )
        assert killed_lock_file.is_file()
        os.killpg(killed_pid, signal.SIGKILL)
        os.waitpid(killed_pid, 0)
        os.close(killed_fd)

        killed_env["MIGRATION_BLOCK_POST_USERNAME"] = ""
        resumed_status, resumed_output = run_pty(
            killed_fx["wrapper"], killed_env, apply_steps
        )
        assert resumed_status == 0, resumed_output
        assert killed_lock_file.is_file(), "persistent lock file was deleted during recovery"
        assert stat.S_IMODE(killed_lock_file.stat().st_mode) == 0o600
        resumed_state = json.loads(killed_fx["state"].read_text(encoding="utf-8"))
        assert set(resumed_state["users"]) == {"alice", "bob"}, resumed_state
        resumed_posts = [
            json.loads(line)
            for line in killed_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert [record["username"] for record in resumed_posts] == [
            "alice", "bob"
        ], resumed_posts
        resumed_journal = (
            killed_fx["journal_dir"]
            / "remnawave-users-panel.example.test.jsonl"
        )
        assert [record["status"] for record in journal_records(resumed_journal)] == [
            "CREATED", "CREATED"
        ]

        # Missing target squad is a schema/mapping failure before any write.
        write_json(fx["squads"], {"response": {"internalSquads": []}})
        blocked_journal = tmp / "blocked-journal"
        env["REMNAWAVE_MIGRATION_JOURNAL_DIR"] = str(blocked_journal)
        blocked_status, blocked_output = run_pty(
            wrapper,
            env,
            [
                ("URL целевой панели", "https://panel.example.test\n"),
                ("API token", "fixture-token\n"),
            ]
        )
        assert blocked_status == 1, blocked_output
        assert "не все squad сопоставлены" in blocked_output, blocked_output
        assert len(after_posts) == len(
            [json.loads(line) for line in fx["post_log"].read_text(encoding="utf-8").splitlines()]
        )
        assert not blocked_journal.exists(), "preflight mapping failure created a journal directory"

        # A lost POST response is ambiguous: the fixture persists Alice first,
        # then simulates a connection reset. The migration must stop, journal the
        # ambiguity, and reconcile Alice on the next run without a second POST.
        lost_root = tmp / "lost-response-case"
        lost_root.mkdir()
        lost_fx = prepare(lost_root)
        lost_env = dict(lost_fx["env"])
        lost_env["MIGRATION_FAIL_USERNAME"] = ""
        lost_env["MIGRATION_LOST_RESPONSE_USERNAME"] = "alice"
        lost_apply_steps = [
            ("URL целевой панели", "https://panel.example.test\n"),
            ("API token", "fixture-token\n"),
            ("Выберите режим", "2\n"),
            ("Для запуска введите yes", "yes\n"),
        ]
        lost_status, lost_output = run_pty(lost_fx["wrapper"], lost_env, lost_apply_steps)
        assert lost_status == 1, lost_output
        assert "Не получен HTTP-ответ при создании alice" in lost_output, lost_output
        assert "Пользователь мог быть создан" in lost_output, lost_output
        lost_state = json.loads(lost_fx["state"].read_text(encoding="utf-8"))
        assert set(lost_state["users"]) == {"alice"}, lost_state
        lost_journal = lost_fx["journal_dir"] / "remnawave-users-panel.example.test.jsonl"
        assert [record["status"] for record in journal_records(lost_journal)] == ["AMBIGUOUS"]
        lost_posts = [
            json.loads(line)
            for line in lost_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert [record["username"] for record in lost_posts] == ["alice"], lost_posts

        recovered_status, recovered_output = run_pty(
            lost_fx["wrapper"], lost_env, lost_apply_steps
        )
        assert recovered_status == 0, recovered_output
        recovered_state = json.loads(lost_fx["state"].read_text(encoding="utf-8"))
        assert set(recovered_state["users"]) == {"alice", "bob"}, recovered_state
        recovered_records = journal_records(lost_journal)
        assert [record["status"] for record in recovered_records] == [
            "AMBIGUOUS", "RECONCILED", "CREATED"
        ], recovered_records
        recovered_posts = [
            json.loads(line)
            for line in lost_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert [record["username"] for record in recovered_posts] == [
            "alice", "bob"
        ], recovered_posts

        # If the response is lost but the subsequently visible target
        # record differs from the source payload, reconciliation must fail
        # closed rather than adopting the record or posting a replacement.
        mismatch_root = tmp / "ambiguous-reconciliation-mismatch"
        mismatch_root.mkdir()
        mismatch_fx = prepare(mismatch_root)
        mismatch_env = dict(mismatch_fx["env"])
        mismatch_env["MIGRATION_FAIL_USERNAME"] = ""
        mismatch_env["MIGRATION_LOST_RESPONSE_USERNAME"] = "alice"
        mismatch_status, mismatch_output = run_pty(
            mismatch_fx["wrapper"], mismatch_env, lost_apply_steps
        )
        assert mismatch_status == 1, mismatch_output
        assert "Не получен HTTP-ответ при создании alice" in mismatch_output, mismatch_output
        mismatch_state = json.loads(mismatch_fx["state"].read_text(encoding="utf-8"))
        mismatch_state["users"]["alice"]["status"] = "DISABLED"
        write_json(mismatch_fx["state"], mismatch_state)
        mismatch_posts_before = [
            json.loads(line)
            for line in mismatch_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        mismatch_retry_status, mismatch_retry_output = run_pty(
            mismatch_fx["wrapper"],
            mismatch_env,
            [
                ("URL целевой панели", "https://panel.example.test\n"),
                ("API token", "fixture-token\n"),
            ],
        )
        assert mismatch_retry_status == 1, mismatch_retry_output
        assert "данные пользователя отличаются" in mismatch_retry_output, mismatch_retry_output
        mismatch_posts_after = [
            json.loads(line)
            for line in mismatch_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert mismatch_posts_after == mismatch_posts_before, mismatch_posts_after

        # If the remote POST succeeds but the local journal append fails,
        # Apply must stop non-zero, explicitly warn that the remote user exists,
        # and let the next run reconcile without posting that user again.
        journal_failure_root = tmp / "journal-write-failure"
        journal_failure_root.mkdir()
        journal_failure_fx = prepare(journal_failure_root)
        journal_failure_env = dict(journal_failure_fx["env"])
        journal_failure_env["MIGRATION_FAIL_USERNAME"] = ""
        journal_failure_env["MIGRATION_FAIL_JOURNAL_STATUS"] = "CREATED"
        real_jq = shutil.which("jq")
        assert real_jq, "jq is required for the journal failure fixture"
        journal_failure_env["MIGRATION_REAL_JQ"] = real_jq
        jq_wrapper = pathlib.Path(journal_failure_fx["tmp"]) / "bin" / "jq"
        jq_wrapper.write_text(
            """#!/usr/bin/env python3
import os
import sys
args = sys.argv[1:]
if os.environ.get("MIGRATION_FAIL_JOURNAL_STATUS") == "CREATED":
    for index in range(len(args) - 2):
        if args[index:index + 3] == ["--arg", "status", "CREATED"]:
            sys.exit(74)
os.execv(os.environ["MIGRATION_REAL_JQ"], [os.environ["MIGRATION_REAL_JQ"], *args])
""",
            encoding="utf-8",
        )
        jq_wrapper.chmod(0o755)
        journal_failure_dir = pathlib.Path(
            journal_failure_env["REMNAWAVE_MIGRATION_JOURNAL_DIR"]
        )
        journal_failure_dir.mkdir(mode=0o700)
        journal_failure_journal = (
            journal_failure_dir / "remnawave-users-panel.example.test.jsonl"
        )
        preexisting_journal_bytes = b'{"timestamp":"preexisting","status":"PREEXISTING"}\n'
        journal_failure_journal.write_bytes(preexisting_journal_bytes)
        journal_failure_journal.chmod(0o600)
        journal_failure_status, journal_failure_output = run_pty(
            journal_failure_fx["wrapper"], journal_failure_env, lost_apply_steps
        )
        assert journal_failure_status == 1, journal_failure_output
        assert "создан на целевой панели, но локальная запись журнала не подтверждена" in journal_failure_output, journal_failure_output
        journal_failure_state = json.loads(
            journal_failure_fx["state"].read_text(encoding="utf-8")
        )
        assert set(journal_failure_state["users"]) == {"alice"}, journal_failure_state
        assert journal_failure_journal.read_bytes() == preexisting_journal_bytes
        assert [record["status"] for record in journal_records(journal_failure_journal)] == [
            "PREEXISTING"
        ]
        journal_failure_posts = [
            json.loads(line)
            for line in journal_failure_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert [record["username"] for record in journal_failure_posts] == [
            "alice"
        ], journal_failure_posts

        journal_failure_env["MIGRATION_FAIL_JOURNAL_STATUS"] = ""
        journal_recovery_status, journal_recovery_output = run_pty(
            journal_failure_fx["wrapper"], journal_failure_env, lost_apply_steps
        )
        assert journal_recovery_status == 0, journal_recovery_output
        journal_recovery_records = journal_records(journal_failure_journal)
        assert [record["status"] for record in journal_recovery_records] == [
            "PREEXISTING", "RECONCILED", "CREATED"
        ], journal_recovery_records
        journal_recovery_posts = [
            json.loads(line)
            for line in journal_failure_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert [record["username"] for record in journal_recovery_posts] == [
            "alice", "bob"
        ], journal_recovery_posts

        # A successful append followed by fsync failure is not reported
        # as durable success. The next run reconciles the already-created user
        # and can continue once the sync operation recovers.
        sync_failure_root = tmp / "journal-fsync-failure"
        sync_failure_root.mkdir()
        sync_failure_fx = prepare(sync_failure_root)
        sync_failure_env = dict(sync_failure_fx["env"])
        sync_failure_env["MIGRATION_FAIL_USERNAME"] = ""
        sync_failure_env["MIGRATION_SYNC_FAIL_ONCE"] = "1"
        real_sync = shutil.which("sync")
        assert real_sync, "sync is required for the journal fsync fixture"
        sync_failure_env["MIGRATION_REAL_SYNC"] = real_sync
        sync_wrapper = pathlib.Path(sync_failure_fx["tmp"]) / "bin" / "sync"
        sync_wrapper.write_text(
            """#!/usr/bin/env python3
import os
import pathlib
import sys
args = sys.argv[1:]
marker = pathlib.Path(os.environ["MIGRATION_SYNC_FAIL_MARKER"])
if os.environ.get("MIGRATION_SYNC_FAIL_ONCE") == "1" and "-d" in args and not marker.exists():
    marker.write_text("injected fsync failure", encoding="utf-8")
    sys.exit(74)
os.execv(os.environ["MIGRATION_REAL_SYNC"], [os.environ["MIGRATION_REAL_SYNC"], *args])
""",
            encoding="utf-8",
        )
        sync_wrapper.chmod(0o755)
        sync_failure_status, sync_failure_output = run_pty(
            sync_failure_fx["wrapper"], sync_failure_env, lost_apply_steps
        )
        assert sync_failure_status == 1, sync_failure_output
        assert "локальная запись журнала не подтверждена" in sync_failure_output, sync_failure_output
        sync_failure_journal = (
            sync_failure_fx["journal_dir"]
            / "remnawave-users-panel.example.test.jsonl"
        )
        assert [record["status"] for record in journal_records(sync_failure_journal)] == [
            "CREATED"
        ]
        sync_failure_posts = [
            json.loads(line)
            for line in sync_failure_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert [record["username"] for record in sync_failure_posts] == [
            "alice"
        ], sync_failure_posts

        sync_recovery_status, sync_recovery_output = run_pty(
            sync_failure_fx["wrapper"], sync_failure_env, lost_apply_steps
        )
        assert sync_recovery_status == 0, sync_recovery_output
        assert [record["status"] for record in journal_records(sync_failure_journal)] == [
            "CREATED", "RECONCILED", "CREATED"
        ]
        sync_recovery_posts = [
            json.loads(line)
            for line in sync_failure_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert [record["username"] for record in sync_recovery_posts] == [
            "alice", "bob"
        ], sync_recovery_posts

        # A short write leaves an incomplete tail. The first Apply must
        # report the unconfirmed local journal write; the next Apply must detect
        # the incomplete tail and refuse to append or POST again.
        short_write_root = tmp / "journal-short-write"
        short_write_root.mkdir()
        short_write_fx = prepare(short_write_root)
        short_write_env = dict(short_write_fx["env"])
        short_write_env["MIGRATION_FAIL_USERNAME"] = ""
        short_write_env["MIGRATION_SHORT_WRITE_STATUS"] = "CREATED"
        short_write_env["MIGRATION_REAL_JQ"] = real_jq
        short_write_jq = pathlib.Path(short_write_fx["tmp"]) / "bin" / "jq"
        short_write_jq.write_text(
            """#!/usr/bin/env python3
import os
import sys
args = sys.argv[1:]
if os.environ.get("MIGRATION_SHORT_WRITE_STATUS") == "CREATED":
    for index in range(len(args) - 2):
        if args[index:index + 3] == ["--arg", "status", "CREATED"]:
            sys.stdout.write('{"timestamp":"short-write"')
            sys.stdout.flush()
            sys.exit(74)
os.execv(os.environ["MIGRATION_REAL_JQ"], [os.environ["MIGRATION_REAL_JQ"], *args])
""",
            encoding="utf-8",
        )
        short_write_jq.chmod(0o755)
        short_write_status, short_write_output = run_pty(
            short_write_fx["wrapper"], short_write_env, lost_apply_steps
        )
        assert short_write_status == 1, short_write_output
        assert "локальная запись журнала не подтверждена" in short_write_output, short_write_output
        short_write_journal = (
            short_write_fx["journal_dir"]
            / "remnawave-users-panel.example.test.jsonl"
        )
        short_write_bytes = short_write_journal.read_bytes()
        assert short_write_bytes == b'{"timestamp":"short-write"', short_write_bytes
        short_write_posts_before = [
            json.loads(line)
            for line in short_write_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert [record["username"] for record in short_write_posts_before] == [
            "alice"
        ], short_write_posts_before

        short_write_env["MIGRATION_SHORT_WRITE_STATUS"] = ""
        short_retry_status, short_retry_output = run_pty(
            short_write_fx["wrapper"], short_write_env, lost_apply_steps
        )
        assert short_retry_status == 1, short_retry_output
        assert "последняя запись неполная" in short_retry_output, short_retry_output
        assert short_write_journal.read_bytes() == short_write_bytes
        short_write_posts_after = [
            json.loads(line)
            for line in short_write_fx["post_log"].read_text(encoding="utf-8").splitlines()
        ]
        assert short_write_posts_after == short_write_posts_before, short_write_posts_after

        # A syntactically invalid trailing JSONL record is also detected before
        # any POST and is never truncated or rewritten automatically.
        corrupt_root = tmp / "journal-corrupt-tail"
        corrupt_root.mkdir()
        corrupt_fx = prepare(corrupt_root)
        corrupt_env = dict(corrupt_fx["env"])
        corrupt_env["MIGRATION_FAIL_USERNAME"] = ""
        corrupt_journal_dir = pathlib.Path(corrupt_env["REMNAWAVE_MIGRATION_JOURNAL_DIR"])
        corrupt_journal_dir.mkdir(mode=0o700)
        corrupt_journal = corrupt_journal_dir / "remnawave-users-panel.example.test.jsonl"
        corrupt_bytes = b'{"status":"CREATED"}\n{"status":BROKEN}\n'
        corrupt_journal.write_bytes(corrupt_bytes)
        corrupt_journal.chmod(0o600)
        corrupt_status, corrupt_output = run_pty(
            corrupt_fx["wrapper"], corrupt_env, lost_apply_steps
        )
        assert corrupt_status == 1, corrupt_output
        assert "некорректная JSONL-запись" in corrupt_output, corrupt_output
        assert corrupt_journal.read_bytes() == corrupt_bytes
        assert not corrupt_fx["post_log"].exists(), "corrupt journal allowed a user-creation POST"

        # A 2xx response with invalid, empty, or ID-less JSON is not a
        # confirmed migration. The runtime must mark it CREATED_UNMAPPED,
        # stop the current batch, then reconcile the exact target user on retry.
        for malformed_mode in ("invalid", "empty", "missing-id"):
            malformed_root = tmp / ("malformed-" + malformed_mode)
            malformed_root.mkdir()
            malformed_fx = prepare(malformed_root)
            malformed_env = dict(malformed_fx["env"])
            malformed_env["MIGRATION_FAIL_USERNAME"] = ""
            malformed_env["MIGRATION_MALFORMED_2XX_USERNAME"] = "alice"
            malformed_env["MIGRATION_MALFORMED_2XX_MODE"] = malformed_mode
            malformed_status, malformed_output = run_pty(
                malformed_fx["wrapper"], malformed_env, lost_apply_steps
            )
            assert malformed_status == 1, (malformed_mode, malformed_output)
            assert "response.id отсутствует" in malformed_output, (malformed_mode, malformed_output)
            malformed_journal = (
                malformed_fx["journal_dir"]
                / "remnawave-users-panel.example.test.jsonl"
            )
            assert [record["status"] for record in journal_records(malformed_journal)] == [
                "CREATED_UNMAPPED"
            ], malformed_mode
            malformed_posts = [
                json.loads(line)
                for line in malformed_fx["post_log"].read_text(encoding="utf-8").splitlines()
            ]
            assert [record["username"] for record in malformed_posts] == [
                "alice"
            ], (malformed_mode, malformed_posts)

            malformed_recovery_status, malformed_recovery_output = run_pty(
                malformed_fx["wrapper"], malformed_env, lost_apply_steps
            )
            assert malformed_recovery_status == 0, (
                malformed_mode, malformed_recovery_output
            )
            malformed_recovered = journal_records(malformed_journal)
            assert [record["status"] for record in malformed_recovered] == [
                "CREATED_UNMAPPED", "RECONCILED", "CREATED"
            ], (malformed_mode, malformed_recovered)
            malformed_posts = [
                json.loads(line)
                for line in malformed_fx["post_log"].read_text(encoding="utf-8").splitlines()
            ]
            assert [record["username"] for record in malformed_posts] == [
                "alice", "bob"
            ], (malformed_mode, malformed_posts)

        # Curl auth config must be private and removed with the temporary workdir.
        auth_records = [json.loads(line) for line in fx["auth_log"].read_text(encoding="utf-8").splitlines()]
        assert auth_records, "no API calls were recorded"
        assert all(record["mode"] == 0o600 for record in auth_records), auth_records
        assert all(record["fixture_token_present"] for record in auth_records), auth_records
        assert all(not pathlib.Path(record["path"]).exists() for record in auth_records), auth_records

    print("Remnawave user-migration API fixture tests passed.")


if __name__ == "__main__":
    main()
