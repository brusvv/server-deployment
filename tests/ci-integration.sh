#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT"

echo "== Extended+ shell-to-Python CLI contract =="
python3 tests/validate-test-manifest.py
python3 tests/extended-plus-cli-contract.py

echo "== Installer orchestration =="
python3 tests/routing-source-updates-menu.py
python3 tests/uninstall-pty.py
python3 tests/installer-orchestration.py
python3 tests/install-check-only.py
python3 tests/install-run-policy.py
python3 tests/installer-stage-worker-runtime.py
python3 tests/installer-domain-wizard.py
python3 tests/installer-system-guard.py
python3 tests/remnawave-api-stage-skip.py
python3 tests/install-cli-i18n.py
bash tests/proxy-stack-orchestration.sh

echo "== HAProxy backend readiness =="
bash tests/haproxy-backend-readiness.sh
python3 tests/haproxy-proxy-protocol-wire.py
python3 tests/haproxy-xray-proxy-protocol-wire.py
python3 tests/haproxy-stage-readiness.py
python3 tests/haproxy-confirmation-ux.py
python3 tests/haproxy-bootstrap-stage.py

echo "== eGamesAPI integration adapters =="
bash tests/egamesapi-local-exit-compat.sh
bash tests/egamesapi-bridge-integration.sh
bash tests/egamesapi-bridge-adapters.sh

echo "== Remnawave container and Nginx checks =="
bash tests/remnawave-nginx-hardening.sh
bash tests/remnawave-container-audit.sh

echo "== Logging and installer hand-off =="
bash tests/common-logging.sh
bash tests/stage-logging.sh
bash tests/mtproxyl-installer-guard.sh
bash tests/mtproxyl-pinned-wrapper.sh
python3 tests/mtproxyl-tty-handoff.py
python3 tests/mtproxyl-runtime-inspect.py
python3 tests/mtproxyl-web-preflight.py
python3 tests/mtproxyl-offline-render.py
python3 tests/egamesapi-tty-handoff.py

echo "== Backup/Restore and bootstrap =="
bash tests/backup-dry-run.sh
timeout 120s bash tests/backup-restore-safety.sh
timeout 120s python3 tests/backup-restore-plan.py
timeout 120s python3 tests/backup-restore-staging.py
timeout 120s python3 tests/backup-restore-snapshot.py
timeout 120s python3 tests/backup-restore-prepare.py
timeout 120s python3 tests/backup-restore-publication.py
timeout 120s python3 tests/backup-restore-recovery.py
if [[ "${EUID}" -eq 0 ]]; then
    if ! command -v runuser >/dev/null 2>&1; then
        echo "BLOCKED: runuser is required to execute Restore Executor tests as non-root." >&2
        exit 1
    fi

    if ! getent passwd nobody >/dev/null 2>&1; then
        echo "BLOCKED: nobody account is required to execute Restore Executor tests as non-root." >&2
        exit 1
    fi

    echo "Running Restore Executor tests as nobody (root execution is prohibited)."
    runuser -u nobody -- timeout 240s python3 tests/backup-restore-executor.py
else
    timeout 240s python3 tests/backup-restore-executor.py
fi
python3 tests/backup-operation-journal.py
bash tests/backup-create-fault-injection.sh
timeout 120s bash tests/bootstrap-refresh.sh

echo "Integration/local regression suite passed."
