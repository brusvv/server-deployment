#!/usr/bin/python3
"""Root-owned launcher for the Ownership disposable-VM acceptance tools.

Install at /usr/local/libexec/server-deployment/ownership-vm-launcher.py
with owner root:root and mode 0755, from a clean reviewed harness commit.
Invoke only with /usr/bin/python3 -I -S -B so sitecustomize, PYTHONPATH and
bytecode caches cannot run before this launcher authenticates pinned sources.
"""
from __future__ import annotations

import argparse
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

TRUSTED_LAUNCHER = Path("/usr/local/libexec/server-deployment/ownership-vm-launcher.py")
ENTRYPOINTS = {"ownership-vm-preflight.py", "ownership-vm-acceptance.py"}
MAX_TOOL_BYTES = 2 * 1024 * 1024


def _blocked(message: str):
    raise SystemExit(f"BLOCKED: {message}")


def _require_isolated_interpreter() -> None:
    if (
        getattr(sys.flags, "isolated", 0) != 1
        or getattr(sys.flags, "no_site", 0) != 1
        or not sys.dont_write_bytecode
    ):
        _blocked("invoke with /usr/bin/python3 -I -S -B; ambient Python startup is forbidden")


def _require_trusted_install() -> None:
    current = Path(__file__).absolute()
    if current != TRUSTED_LAUNCHER:
        _blocked(f"launcher must run from the root-owned installed path {TRUSTED_LAUNCHER}")
    for path in (Path("/usr"), Path("/usr/local"), Path("/usr/local/libexec"),
                 Path("/usr/local/libexec/server-deployment")):
        try:
            info = path.stat(follow_symlinks=False)
        except OSError:
            _blocked("trusted launcher directory chain cannot be inspected")
        if (
            not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
            or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        ):
            _blocked("trusted launcher directory chain has unsafe ownership or permissions")
    try:
        info = current.stat(follow_symlinks=False)
    except OSError:
        _blocked("installed launcher cannot be inspected")
    if (
        not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_nlink != 1
        or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        or not info.st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    ):
        _blocked("installed launcher must be a root-owned, non-writable regular executable")


def _trusted_git() -> str:
    path = Path("/usr/bin/git")
    try:
        info = path.stat(follow_symlinks=False)
    except OSError:
        _blocked("trusted /usr/bin/git is unavailable")
    if (
        not stat.S_ISREG(info.st_mode) or info.st_uid != 0
        or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        or not info.st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    ):
        _blocked("/usr/bin/git is not a trusted root-owned executable")
    return str(path)


def _git(repo: Path, *args: str) -> bytes:
    env = {
        "PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_TERMINAL_PROMPT": "0",
    }
    try:
        result = subprocess.run(
            [_trusted_git(), "-C", str(repo), *args],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, timeout=15, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        _blocked("pinned harness Git identity verification failed")
    if result.returncode != 0:
        _blocked("pinned harness Git object/identity lookup failed")
    return result.stdout


def _open_regular_nofollow(path: Path) -> bytes:
    path = Path(path)
    if not path.is_absolute():
        _blocked("harness tool path must be absolute")
    fd = os.open("/", os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_CLOEXEC", 0))
    file_fd = -1
    try:
        for component in path.parts[1:-1]:
            if component in ("", ".", ".."):
                _blocked("unsafe harness tool path component")
            next_fd = os.open(
                component,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
                dir_fd=fd,
            )
            info = os.fstat(next_fd)
            sticky_tmp = info.st_uid == 0 and bool(info.st_mode & stat.S_ISVTX)
            if (
                not stat.S_ISDIR(info.st_mode) or info.st_uid not in {0, os.geteuid()}
                or (info.st_mode & (stat.S_IWGRP | stat.S_IWOTH) and not sticky_tmp)
            ):
                os.close(next_fd)
                _blocked("harness tool directory is not root-owned and protected")
            os.close(fd)
            fd = next_fd
        file_fd = os.open(
            path.name,
            os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
            dir_fd=fd,
        )
        before = os.fstat(file_fd)
        if (
            not stat.S_ISREG(before.st_mode) or before.st_uid not in {0, os.geteuid()}
            or before.st_nlink != 1 or before.st_size > MAX_TOOL_BYTES
        ):
            _blocked("harness tool has unsafe file metadata")
        chunks = []
        total = 0
        while True:
            chunk = os.read(file_fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_TOOL_BYTES:
                _blocked("harness tool exceeds the size limit")
            chunks.append(chunk)
        after = os.fstat(file_fd)
        path_after = os.stat(path.name, dir_fd=fd, follow_symlinks=False)
        def identity(value):
            return (
                value.st_dev, value.st_ino, value.st_mode, value.st_uid,
                value.st_nlink, value.st_size, value.st_mtime_ns, value.st_ctime_ns,
            )
        if identity(before) != identity(after) or identity(after) != identity(path_after):
            _blocked("harness tool changed while it was being read")
        return b"".join(chunks)
    except OSError:
        _blocked("harness tool could not be opened without following links")
    finally:
        if file_fd >= 0:
            os.close(file_fd)
        os.close(fd)


def load_pinned_harness_tools(
    repo_input: Path, *, expected_commit: str, expected_tree: str, entrypoint_name: str,
):
    if entrypoint_name not in ENTRYPOINTS:
        _blocked("unsupported Ownership VM entrypoint")
    if not re.fullmatch(r"[0-9a-f]{40}", expected_commit):
        _blocked("expected harness commit must be a full lowercase Git SHA")
    if not re.fullmatch(r"[0-9a-f]{40}", expected_tree):
        _blocked("expected harness tree must be a full lowercase Git SHA")
    repo_input = Path(repo_input).expanduser()
    if not repo_input.is_absolute() or repo_input.is_symlink():
        _blocked("harness repository must be an absolute non-symlink path")
    try:
        repo = repo_input.resolve(strict=True)
        info = repo.stat(follow_symlinks=False)
    except OSError:
        _blocked("harness repository cannot be inspected")
    if (
        not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
        or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
    ):
        _blocked("harness repository must be owned by the current operator and not writable by group/others")
    root = Path(_git(repo, "rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve(strict=True)
    commit = _git(repo, "rev-parse", "--verify", "HEAD").decode("ascii").strip()
    tree = _git(repo, "rev-parse", "--verify", "HEAD^{tree}").decode("ascii").strip()
    dirty = _git(repo, "status", "--porcelain", "--untracked-files=all")
    origin = _git(repo, "config", "--local", "--get", "remote.origin.url").decode("utf-8").strip()
    if root != repo or commit != expected_commit or tree != expected_tree:
        _blocked("harness checkout HEAD/tree does not match the reviewed pin")
    if dirty:
        _blocked("harness checkout is not clean")
    if origin != "https://github.com/brusvv/server-deployment.git":
        _blocked("harness origin is not the exact canonical repository URL")

    tool_paths = {
        entrypoint_name: repo / "tests" / entrypoint_name,
        "ownership_vm_acceptance_support.py": repo / "tests" / "ownership_vm_acceptance_support.py",
    }
    sources = {}
    for name, path in tool_paths.items():
        relative = f"tests/{name}"
        actual = _open_regular_nofollow(path)
        tracked = _git(repo, "show", f"{expected_commit}:{relative}")
        if actual != tracked:
            _blocked(f"installed harness worktree bytes differ from the pinned commit: {relative}")
        sources[name] = actual
    return repo, tool_paths[entrypoint_name], sources[entrypoint_name], sources["ownership_vm_acceptance_support.py"]


def _parse_args(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--entrypoint", choices=sorted(ENTRYPOINTS), required=True)
    parser.add_argument("--harness-repo", type=Path, required=True)
    parser.add_argument("--expected-harness-commit", required=True)
    parser.add_argument("--expected-harness-tree", required=True)
    parser.add_argument("runner_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    runner_args = list(args.runner_args)
    if runner_args and runner_args[0] == "--":
        runner_args = runner_args[1:]
    if not runner_args:
        _blocked("runner command is required after --")
    forbidden = ("--harness-repo", "--expected-harness-commit", "--expected-harness-tree")
    if any(item == option or item.startswith(option + "=") for item in runner_args for option in forbidden):
        _blocked("harness identity arguments are supplied only to the trusted launcher")
    args.runner_args = runner_args
    return args


def main(argv: list[str] | None = None) -> int:
    _require_isolated_interpreter()
    _require_trusted_install()
    args = _parse_args(argv)
    repo, entrypoint_path, entrypoint_source, _support_source = load_pinned_harness_tools(
        args.harness_repo,
        expected_commit=args.expected_harness_commit,
        expected_tree=args.expected_harness_tree,
        entrypoint_name=args.entrypoint,
    )
    sys.argv = [
        str(entrypoint_path), *args.runner_args,
        "--harness-repo", str(repo),
        "--expected-harness-commit", args.expected_harness_commit,
        "--expected-harness-tree", args.expected_harness_tree,
    ]
    namespace = {
        "__name__": "__main__", "__file__": str(entrypoint_path),
        "__package__": None, "__cached__": None, "__spec__": None,
        "__builtins__": __builtins__, "__ownership_vm_launcher__": True,
    }
    exec(compile(entrypoint_source, str(entrypoint_path), "exec", dont_inherit=True), namespace, namespace)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
