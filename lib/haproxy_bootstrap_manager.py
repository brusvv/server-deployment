#!/usr/bin/env python3
"""Interactive lifecycle manager for the temporary Remnawave → Telemt SNI ingress.

This helper owns only the two PROXY-protocol guard flags in services.env and
orchestrates the existing read-only/apply HAProxy bootstrap stages. It never
edits a Remnawave Config Profile, changes firewall rules, or moves public :443.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import stat
import subprocess
import sys
from typing import Callable

_LIB = str(pathlib.Path(__file__).resolve().parent)
if _LIB not in sys.path:
    sys.path.insert(0, _LIB)

import durable_fs  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVICES_ENV = ROOT / "config" / "services.env"
CONFIG = "/opt/mtproxyl/haproxy-custom.cfg"
SERVICE = "mtproxyl-haproxy.service"
MANAGED_BEGIN = "# BEGIN SERVER-DEPLOYMENT SNI BOOTSTRAP"
MANAGED_END = "# END SERVER-DEPLOYMENT SNI BOOTSTRAP"
FLAG_KEYS = ("XRAY_SEND_PROXY", "XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED")


def _operator_text(english: str, russian: str) -> str:
    """Resolve operator-facing strings without translating config keys or protocol names."""
    return russian if os.environ.get("SD_LANGUAGE", "ru").lower().startswith("ru") else english


def parse_env(text: str) -> dict[str, str]:
    """Read simple KEY=value lines without executing the file as shell code."""
    result: dict[str, str] = {}
    pattern = re.compile(r"""^\s*([A-Z][A-Z0-9_]*)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s#]+))\s*(?:#.*)?$""")
    for number, line in enumerate(text.splitlines(), 1):
        match = pattern.match(line)
        if not match:
            continue
        key = match.group(1)
        value = next((item for item in match.groups()[1:] if item is not None), "")
        if key in result:
            raise ValueError(_operator_text(
                f"duplicate setting {key} at or before line {number}",
                f"параметр {key} повторяется в строке {number} или выше"
            ))
        result[key] = value
    return result


def read_regular(path: pathlib.Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError(_operator_text(
            f"expected a regular non-symlink file: {path}",
            f"ожидался обычный файл без symlink: {path}"
        ))
    return path.read_text(encoding="utf-8")


def run_capture(command: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, check=False, text=True, capture_output=True)
    except OSError as exc:
        return subprocess.CompletedProcess(command, 127, "", str(exc))


def get_status(
    services_env: pathlib.Path = SERVICES_ENV,
    config: pathlib.Path = pathlib.Path(CONFIG),
    service: str = SERVICE,
    runner: Callable[[list[str]], subprocess.CompletedProcess[str]] = run_capture,
    proc_root: pathlib.Path = pathlib.Path("/proc"),
) -> dict[str, object]:
    details: list[str] = []
    values: dict[str, str] = {}
    marker_present = False
    marker_valid = False
    listener_output = ""
    service_active = False
    port = 24444
    inspection_ok = True
    try:
        values = parse_env(read_regular(services_env))
        port = int(values.get("HAPROXY_SNI_BOOTSTRAP_PORT", "24444"))
        if not 1 <= port <= 65535:
            raise ValueError("HAPROXY_SNI_BOOTSTRAP_PORT is outside 1..65535")
        config_text = read_regular(config)
        begin_count = config_text.count(MANAGED_BEGIN)
        end_count = config_text.count(MANAGED_END)
        marker_present = begin_count > 0 or end_count > 0
        marker_valid = begin_count == 1 and end_count == 1 and config_text.index(MANAGED_BEGIN) < config_text.index(MANAGED_END)
        if marker_present and not marker_valid:
            details.append(_operator_text("Managed HAProxy markers are incomplete or duplicated.", "Маркеры управляемого блока HAProxy отсутствуют, дублируются или расположены неверно."))
        unit = runner([
            "systemctl", "show", service, "--no-page",
            "-p", "ActiveState", "-p", "MainPID", "-p", "ExecStart", "-p", "ControlGroup",
        ])
        if unit.returncode != 0:
            details.append(_operator_text("Could not inspect the configured HAProxy systemd unit.",
                                          "Не удалось проверить настроенный systemd unit HAProxy."))
            inspection_ok = False
            unit_properties = {}
        else:
            unit_properties = {}
            for line in (unit.stdout or "").splitlines():
                if "=" in line:
                    key, value = line.split("=", 1)
                    unit_properties[key] = value
        service_active = unit_properties.get("ActiveState") == "active"
        main_pid = unit_properties.get("MainPID", "")
        unit_exec_start = unit_properties.get("ExecStart", "")
        unit_identity_verified = (
            main_pid.isdigit() and int(main_pid) > 1
            and str(config) in unit_exec_start
        )
        if not unit_identity_verified:
            details.append(_operator_text(
                "The selected systemd unit does not prove a running HAProxy process using the configured file.",
                "Выбранный systemd unit не подтверждает работающий процесс HAProxy с указанным конфигом."
            ))
        unit_cgroup = unit_properties.get("ControlGroup", "")
        ss = runner(["ss", "-H", "-lntp", f"( sport = :{port} )"])
        if ss.returncode not in (0, 1):
            details.append(_operator_text("Could not inspect the bootstrap listener with ss.", "Не удалось проверить bootstrap listener с помощью ss."))
            inspection_ok = False
        listener_output = (ss.stdout or "").strip()
    except (OSError, UnicodeError, ValueError) as exc:
        details.append(_operator_text(f"Could not inspect SNI bootstrap state: {exc}", f"Не удалось определить состояние SNI bootstrap: {exc}"))
        inspection_ok = False

    send_proxy = values.get("XRAY_SEND_PROXY", "0")
    accept_confirmed = values.get("XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED", "0")
    listener_present = bool(listener_output)
    listener_is_haproxy = "haproxy" in listener_output.lower()
    listener_pids = sorted({int(pid) for pid in re.findall(r"\bpid=(\d+)\b", listener_output)})
    listener_unit_verified = False
    if listener_present and listener_is_haproxy and unit_cgroup.startswith("/") and unit_cgroup != "/" and listener_pids:
        membership_ok = True
        for listener_pid in listener_pids:
            try:
                memberships = {
                    fields[2].rstrip("/") or "/"
                    for line in (proc_root / str(listener_pid) / "cgroup").read_text(encoding="utf-8").splitlines()
                    if len(fields := line.split(":", 2)) == 3 and fields[2].startswith("/")
                }
            except (OSError, UnicodeError):
                memberships = set()
            pid_matches = any(
                path == unit_cgroup.rstrip("/") or path.startswith(unit_cgroup.rstrip("/") + "/")
                for path in memberships
            )
            if not pid_matches:
                membership_ok = False
                details.append(_operator_text(
                    f"Listener PID {listener_pid} is not proven to belong to systemd ControlGroup {unit_cgroup}.",
                    f"Не подтверждена принадлежность PID listener {listener_pid} к systemd ControlGroup {unit_cgroup}."
                ))
        listener_unit_verified = membership_ok
    elif listener_present:
        details.append(_operator_text(
            "Listener PID and systemd ControlGroup evidence is incomplete.",
            "Недостаточно данных PID listener и systemd ControlGroup."
        ))
    if not inspection_ok:
        state = "UNKNOWN"
    elif not marker_valid and marker_present:
        state = "UNKNOWN"
    elif marker_present and marker_valid:
        if listener_present and listener_is_haproxy and service_active and unit_identity_verified and listener_unit_verified and send_proxy == "1" and accept_confirmed == "1":
            state = "ACTIVE"
        else:
            state = "DEGRADED"
    elif listener_present:
        state = "CONFLICT"
        details.append(_operator_text("Bootstrap port is occupied but no managed SNI block exists in the configured HAProxy file.", "Bootstrap-порт занят, но в указанном файле HAProxy нет управляемого SNI-блока."))
    elif send_proxy == "1" or accept_confirmed == "1":
        state = "DEGRADED"
        details.append(_operator_text("PROXY-protocol guard flags are set, but the managed SNI listener is absent.", "Защитные флаги PROXY protocol включены, но управляемый SNI listener отсутствует."))
    else:
        state = "OFF"

    if marker_present and not marker_valid:
        details.append(_operator_text("Refusing automatic changes until the managed HAProxy block is inspected.", "Автоматические изменения запрещены до проверки управляемого блока HAProxy."))
    if marker_present and marker_valid and listener_present and not listener_is_haproxy:
        details.append(_operator_text("The configured bootstrap port is occupied by a process other than HAProxy.", "Указанный bootstrap-порт занят процессом, отличным от HAProxy."))
    return {
        "state": state,
        "bootstrap_port": port,
        "managed_block": marker_present and marker_valid,
        "marker_valid": marker_valid,
        "listener_present": listener_present,
        "listener_is_haproxy": listener_is_haproxy,
        "service_active": service_active,
        "unit_identity_verified": locals().get("unit_identity_verified", False),
        "listener_unit_verified": listener_unit_verified,
        "xray_send_proxy": send_proxy,
        "xray_accept_proxy_protocol_confirmed": accept_confirmed,
        "listener": listener_output,
        "details": details,
    }


def atomic_write(path: pathlib.Path, content: str, reference: pathlib.Path | None = None) -> None:
    metadata = reference.stat() if reference else path.stat()
    durable_fs.replace_bytes(
        path, content.encode("utf-8"),
        mode=stat.S_IMODE(metadata.st_mode),
        owner=(metadata.st_uid, metadata.st_gid),
    )


def make_backup(path: pathlib.Path) -> pathlib.Path:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = path.with_name(f"{path.name}.before-haproxy-bootstrap.{stamp}.{os.getpid()}")
    shutil.copy2(path, backup)
    try:
        backup.chmod(stat.S_IMODE(backup.stat().st_mode) & ~0o077)
    except OSError:
        pass
    # The backup must reach disk before the original is replaced.
    durable_fs.sync_file(backup)
    durable_fs.sync_directory(backup.parent)
    return backup


def update_flags(path: pathlib.Path, enabled: bool) -> pathlib.Path:
    original = read_regular(path)
    backup = make_backup(path)
    wanted = "1" if enabled else "0"
    lines = original.splitlines(keepends=True)
    counts = {key: 0 for key in FLAG_KEYS}
    output: list[str] = []
    for line in lines:
        replaced = False
        for key in FLAG_KEYS:
            match = re.match(rf"^(\s*){key}\s*=.*$", line.rstrip("\r\n"))
            if match:
                counts[key] += 1
                output.append(f'{match.group(1)}{key}="{wanted}"\n')
                replaced = True
                break
        if not replaced:
            output.append(line)
    missing = [key for key, count in counts.items() if count != 1]
    if missing:
        backup.unlink(missing_ok=True)
        raise ValueError(_operator_text(
            "services.env must contain exactly one line for: " + ", ".join(missing),
            "в services.env должна быть ровно одна строка для параметров: " + ", ".join(missing)
        ))
    try:
        atomic_write(path, "".join(output), reference=path)
    except OSError as exc:
        # The new flags may already be visible and the caller gets no backup
        # path. Only an enable is undone: putting "1" back after a disable
        # would report protection that is no longer there.
        if enabled:
            try:
                restore_backup(path, backup)
            except OSError as restore_error:
                try:
                    unchanged = path.read_text(encoding="utf-8") == original
                except OSError:
                    unchanged = False
                if not unchanged:
                    raise restore_error from exc
        raise
    return backup


def restore_backup(path: pathlib.Path, backup: pathlib.Path) -> None:
    try:
        # The backup is private; keep the live file's own mode and owner.
        reference = path if path.is_file() else backup
        atomic_write(path, backup.read_text(encoding="utf-8"), reference=reference)
    except OSError as exc:
        raise OSError(_operator_text(
            f"could not durably restore {path}; check the guard flags and restore it from {backup}: {exc}",
            f"не удалось надёжно восстановить {path}; проверьте защитные флаги и восстановите файл из {backup}: {exc}"
        )) from exc


def ask_profile_confirmation() -> bool:
    message = _operator_text(
        "\nBefore enabling, verify in the Remnawave Config Profile:\n"
        "  • the dedicated inbound 127.0.0.1:1443 (Steal-Haproxy) has "
        "sockopt.acceptProxyProtocol=true;\n"
        "  • the profile is assigned to the intended local Node;\n"
        "  • the Node has been restarted with this profile.\n\n"
        "This attestation is not checked through the Panel API. Public Xray :443 "
        "must remain without acceptProxyProtocol.\n"
        "Type READY to continue: ",
        "\nПеред включением проверь в Remnawave Config Profile:\n"
        "  • у выделенного inbound 127.0.0.1:1443 (Steal-Haproxy) установлено "
        "sockopt.acceptProxyProtocol=true;\n"
        "  • профиль назначен нужной локальной Node;\n"
        "  • Node перезапущена с этим профилем.\n\n"
        "Это подтверждение не проверяется через Panel API. Публичный Xray :443 "
        "должен остаться без acceptProxyProtocol.\n"
        "Введи READY, чтобы продолжить: "
    )
    try:
        with open("/dev/tty", "r+", encoding="utf-8", errors="replace") as tty:
            tty.write(message)
            tty.flush()
            return tty.readline().strip() == "READY"
    except OSError:
        print(_operator_text("ERROR: enable requires an interactive terminal.", "ОШИБКА: для включения требуется интерактивный терминал."), file=sys.stderr)
        return False



def start_upstream_cli(path: pathlib.Path) -> int:
    """Start the local MTProxyL engine only after operator profile attestation."""
    try:
        if not path.is_absolute():
            raise ValueError("upstream CLI path must be absolute")
        for component in (path, *path.parents):
            if component.is_symlink():
                raise ValueError(f"upstream CLI path contains a symlink: {component}")
        for parent in path.parents:
            parent_info = parent.stat(follow_symlinks=False)
            parent_mode = stat.S_IMODE(parent_info.st_mode)
            if (
                not stat.S_ISDIR(parent_info.st_mode)
                or parent_info.st_uid not in {0, os.geteuid()}
                or (
                    parent_mode & 0o022
                    and not (parent_mode & stat.S_ISVTX and parent_info.st_uid == 0)
                )
            ):
                raise ValueError(
                    f"upstream CLI parent must be root/operator-owned and protected from untrusted writes: {parent}"
                )
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid not in {0, os.geteuid()}
            or info.st_nlink != 1
            or stat.S_IMODE(info.st_mode) & 0o022
            or not os.access(path, os.X_OK)
        ):
            raise ValueError(
                "upstream CLI must be an operator-owned, non-writable, single-linked executable regular file"
            )
        result = subprocess.run(
            [str(path), "start"],
            cwd=ROOT,
            check=False,
            text=True,
            capture_output=True,
            timeout=30,
        )
    except (OSError, ValueError) as exc:
        print(
            _operator_text(
                f"ERROR: could not safely start the configured MTProxyL upstream: {exc}",
                f"ОШИБКА: не удалось безопасно запустить настроенный upstream MTProxyL: {exc}",
            ),
            file=sys.stderr,
        )
        return 11
    if result.returncode != 0:
        details = (result.stderr or result.stdout or "").strip()
        print(
            _operator_text(
                f"ERROR: MTProxyL upstream start failed (exit {result.returncode}). {details}",
                f"ОШИБКА: не удалось запустить upstream MTProxyL (код {result.returncode}). {details}",
            ),
            file=sys.stderr,
        )
        return 11
    return 0


def run_stage(mode: str, stage: str) -> int:
    command = ["bash", str(ROOT / "install.sh"), f"--{mode}", "--stage", stage]
    print(f"\n$ {' '.join(command)}", flush=True)
    try:
        env = os.environ.copy()
        # The manager itself has already required the operator's typed READY
        # attestation before it reaches the enable apply step. Avoid a second,
        # redundant yes/no prompt inside module 13; direct stage invocations
        # remain independently confirmed.
        if mode == "run" and stage == "haproxy-bootstrap":
            env["SD_ASSUME_YES"] = "1"
        return subprocess.run(command, cwd=ROOT, env=env, check=False).returncode
    except OSError as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {_operator_text('Could not start installer stage', 'Не удалось запустить этап установщика')}: {exc}", file=sys.stderr)
        return 127


def print_status(status: dict[str, object]) -> None:
    present = _operator_text("present", "есть")
    absent = _operator_text("absent", "нет")
    active = _operator_text("active", "активна")
    inactive = _operator_text("inactive", "неактивна")
    print(f"{_operator_text('SNI bootstrap', 'SNI bootstrap')}: {status['state']}")
    print(f"{_operator_text('HAProxy listener', 'Listener HAProxy')}: {present if status['listener_present'] else absent} (TCP/{status['bootstrap_port']})")
    print(f"{_operator_text('Managed config block', 'Управляемый блок конфигурации')}: {present if status['managed_block'] else _operator_text('absent/invalid', 'отсутствует/некорректен')}")
    print(f"{_operator_text('HAProxy service', 'Служба HAProxy')}: {active if status['service_active'] else inactive}")
    print(f"XRAY_SEND_PROXY: {status['xray_send_proxy']}")
    print(f"XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED: {status['xray_accept_proxy_protocol_confirmed']}")
    if status["listener"]:
        print(f"{_operator_text('Listener owner', 'Владелец listener')}: {status['listener']}")
    for detail in status["details"]:  # type: ignore[union-attr]
        print(f"{_operator_text('NOTE', 'ПРИМЕЧАНИЕ')}: {detail}")


def enable(args: argparse.Namespace) -> int:
    before = get_status(args.services_env, args.config, args.service)
    if before["state"] != "OFF":
        print_status(before)
        print(_operator_text("ERROR: automatic enable is allowed only when the SNI bootstrap is fully OFF.", "ОШИБКА: автоматическое включение разрешено только при полностью выключенном SNI bootstrap."), file=sys.stderr)
        return 1
    if not ask_profile_confirmation():
        print(_operator_text("Enable cancelled; no files or services were changed.", "Включение отменено; файлы и службы не изменялись."))
        return 10

    # A clean-install wrapper supplies this optional command so the backend is
    # started only after the operator has confirmed Config Profile assignment,
    # acceptProxyProtocol=true and the live Node restart.
    upstream_cli = getattr(args, "start_upstream", None)
    if upstream_cli is not None:
        upstream_result = start_upstream_cli(upstream_cli)
        if upstream_result != 0:
            return upstream_result

    try:
        backup = update_flags(args.services_env, True)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"{_operator_text('ERROR: could not enable PROXY-protocol guard flags', 'ОШИБКА: не удалось включить защитные флаги PROXY protocol')}: {exc}", file=sys.stderr)
        return 1

    code = run_stage("check", "haproxy-bootstrap")
    if code != 0:
        restore_backup(args.services_env, backup)
        print(_operator_text(f"Preflight failed (exit {code}); services.env was restored from {backup}.", f"Предварительная проверка завершилась с кодом {code}; services.env восстановлен из {backup}."), file=sys.stderr)
        return code
    code = run_stage("run", "haproxy-bootstrap")
    if code != 0:
        restore_backup(args.services_env, backup)
        print(_operator_text(f"Enable did not complete (exit {code}); services.env was restored from {backup}.", f"Включение не завершилось (код {code}); services.env восстановлен из {backup}."), file=sys.stderr)
        return code

    after = get_status(args.services_env, args.config, args.service)
    if after["state"] != "ACTIVE":
        restore_backup(args.services_env, backup)
        print_status(after)
        print(_operator_text(f"ERROR: post-apply verification failed. Guard flags restored from {backup}.", f"ОШИБКА: проверка после применения не пройдена. Защитные флаги восстановлены из {backup}."), file=sys.stderr)
        return 1
    print(_operator_text(f"Enable complete. services.env backup: {backup}", f"Включение завершено. Резервная копия services.env: {backup}"))
    return 0


def disable(args: argparse.Namespace) -> int:
    before = get_status(args.services_env, args.config, args.service)
    if before["state"] == "OFF":
        print(_operator_text("SNI bootstrap is already OFF; no HAProxy reload is needed.", "SNI bootstrap уже выключен; перезагрузка HAProxy не требуется."))
        return 0
    if before["state"] in ("UNKNOWN", "CONFLICT"):
        print_status(before)
        print(_operator_text("ERROR: refusing automatic disable while the managed state is ambiguous.", "ОШИБКА: автоматическое отключение запрещено, пока состояние управляемого блока неоднозначно."), file=sys.stderr)
        return 1
    if not before["managed_block"] and not before["listener_present"]:
        try:
            backup = update_flags(args.services_env, False)
        except (OSError, UnicodeError, ValueError) as exc:
            print(f"{_operator_text('ERROR: could not reset stale guard flags', 'ОШИБКА: не удалось сбросить устаревшие защитные флаги')}: {exc}", file=sys.stderr)
            return 1
        print(_operator_text(f"No managed HAProxy listener was present. Stale guard flags reset; backup: {backup}", f"Управляемый listener HAProxy отсутствовал. Устаревшие защитные флаги сброшены; резервная копия: {backup}"))
        return 0

    code = run_stage("check", "haproxy-bootstrap-disable")
    if code != 0:
        print(_operator_text(f"Disable preflight failed (exit {code}); no live change was made.", f"Предварительная проверка отключения завершилась с кодом {code}; работающие службы не изменялись."), file=sys.stderr)
        return code
    code = run_stage("run", "haproxy-bootstrap-disable")
    if code != 0:
        print(_operator_text(f"Disable did not complete (exit {code}); guard flags were left unchanged.", f"Отключение не завершилось (код {code}); защитные флаги не изменены."), file=sys.stderr)
        return code
    try:
        backup = update_flags(args.services_env, False)
    except (OSError, UnicodeError, ValueError) as exc:
        print(_operator_text(f"WARNING: HAProxy listener is disabled, but services.env flags could not be reset: {exc}", f"ВНИМАНИЕ: listener HAProxy отключён, но защитные флаги в services.env не удалось сбросить: {exc}"), file=sys.stderr)
        return 1
    after = get_status(args.services_env, args.config, args.service)
    if after["state"] != "OFF":
        print_status(after)
        print(_operator_text(f"WARNING: disable completed, but status is not OFF. services.env backup: {backup}", f"ВНИМАНИЕ: отключение завершено, но итоговый статус не OFF. Резервная копия services.env: {backup}"), file=sys.stderr)
        return 1
    print(_operator_text(f"Disable complete. services.env backup: {backup}", f"Отключение завершено. Резервная копия services.env: {backup}"))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=_operator_text("Manage the temporary SNI bootstrap lifecycle.", "Управление жизненным циклом временного SNI bootstrap."))
    parser.add_argument("--services-env", type=pathlib.Path, default=SERVICES_ENV)
    parser.add_argument("--config", type=pathlib.Path, default=pathlib.Path(CONFIG))
    parser.add_argument("--service", default=SERVICE)
    sub = parser.add_subparsers(dest="command", required=True)
    status_parser = sub.add_parser("status", help=_operator_text("show lifecycle status", "показать состояние"))
    status_parser.add_argument("--json", action="store_true")
    enable_parser = sub.add_parser("enable", help=_operator_text("confirm the Xray profile and enable the SNI ingress", "подтвердить профиль Xray и включить SNI-вход"))
    enable_parser.add_argument(
        "--start-upstream",
        type=pathlib.Path,
        metavar="ABSOLUTE_PATH",
        help=_operator_text(
            "start the configured upstream after READY and before HAProxy preflight",
            "запустить настроенный upstream после READY и до проверки HAProxy",
        ),
    )
    sub.add_parser("disable", help=_operator_text("remove the managed SNI ingress and reset guard flags", "удалить управляемый SNI-вход и сбросить защитные флаги"))
    args = parser.parse_args()

    try:
        if args.command == "status":
            status = get_status(args.services_env, args.config, args.service)
            if args.json:
                print(json.dumps(status, ensure_ascii=False))
            else:
                print_status(status)
            return 0
        if args.command == "enable":
            return enable(args)
        if args.command == "disable":
            return disable(args)
        return 2
    except (OSError, UnicodeError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"{_operator_text('ERROR', 'ОШИБКА')}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
