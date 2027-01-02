#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT"

# Client Whitelist resource-identity registry is shared by every test process
# in this run, but isolated from the host/service state directory.
SD_CLIENT_WHITELIST_RESOURCE_LOCK_ROOT="$(mktemp -d "${TMPDIR:-/tmp}/server-deployment-client-whitelist-locks.XXXXXXXX")"
chmod 0700 "$SD_CLIENT_WHITELIST_RESOURCE_LOCK_ROOT"
export SD_CLIENT_WHITELIST_RESOURCE_LOCK_ROOT
cleanup_client_whitelist_lock_root() {
  rm -rf -- "$SD_CLIENT_WHITELIST_RESOURCE_LOCK_ROOT"
}
trap cleanup_client_whitelist_lock_root EXIT

echo "== Static checks =="
if command -v shellcheck >/dev/null 2>&1; then
  # Third-party source snapshots are kept byte-for-byte pinned to upstream;
  # syntax-check them below, but do not impose this repository's ShellCheck
  # policy on code we do not maintain.
  find . -type f -name '*.sh' ! -path './vendor/*' -print0 | xargs -0 shellcheck
else
  echo "ShellCheck is required for CI-fast" >&2
  exit 1
fi

find . -type f -name '*.sh' -print0 | while IFS= read -r -d '' file; do
  bash -n "$file"
done

python3 -m py_compile \
  lib/system_overview.py \
  lib/management/__init__.py \
  lib/management/action_contracts.py \
  tests/management-action-contracts.py \
  tests/management-overview.py \
  lib/configuration/__init__.py \
  lib/configuration/schema.py \
  lib/configuration/loader.py \
  lib/configuration/writer.py \
  lib/configuration/cli.py \
  lib/ownership/__init__.py \
  lib/ownership/schema.py \
  lib/ownership/store.py \
  lib/ownership/systemd_lifecycle.py \
  tests/configuration-contract.py \
  lib/backup_archive.py \
  lib/haproxy_config.py \
  lib/haproxy_runtime.py \
  lib/haproxy_mode.py \
  lib/ingress/port_ownership.py \
  lib/haproxy_bootstrap_config.py \
  tests/haproxy-config-i18n.py \
  lib/haproxy_bootstrap_manager.py \
  lib/warp_masque.py \
  lib/durable_fs.py \
  lib/installer_execution_journal.py \
  lib/installer_execution_journal_cli.py \
  lib/remnawave_api.py \
  lib/remnawave_config_inspector.py \
  checks/profile_acceptance.py \
  tests/config-profile-inspector.py \
  tests/profile-acceptance.py \
  lib/remnanode-secret.py \
  lib/domain_route_inspector.py \
  lib/routing/inspector_catalog.py \
  lib/routing/source_provider.py \
  lib/routing/geoip_provider.py \
  lib/routing/geoip_cache.py \
  lib/routing/geoip_fs.py \
  lib/routing/source_provider_transaction.py \
  lib/routing/generation_source.py \
  lib/management/action_contracts.py \
  lib/routing/common/models.py \
  lib/routing/profiles/__init__.py \
  lib/routing/whitelist/dlc.py \
  lib/routing/whitelist/dlc_cli.py \
  lib/routing/whitelist/renderers.py \
  lib/routing/whitelist/api.py \
  lib/routing/whitelist/host_binding.py \
  lib/routing/whitelist/host_binding_cli.py \
  lib/routing/subscription_settings.py \
  lib/routing/client_protection.py \
  lib/routing/client_whitelist_lifecycle.py \
  lib/routing/server_guard.py \\
  lib/routing/allowlist_decisions.py \\
  lib/routing/allowlist_audit.py \
  lib/routing/dns_preflight.py \
  lib/routing/profile_selector.py \
  lib/routing/nft_guard.py \
  lib/routing/protection_manager.py \
  lib/routing/extended_plus_journal.py \
  tests/extended-plus-journal.py \
  lib/routing/domain_sources.py \
  lib/routing/source_auto_update.py \
  lib/routing/source_intelligence/__init__.py \
  lib/routing/source_intelligence/contracts.py \
  lib/routing/source_intelligence/manifest.py \
  lib/routing/source_intelligence/inventory.py \
  lib/routing/source_intelligence/quality.py \
  lib/routing/source_intelligence/snapshot.py \
  tests/source-intelligence.py \
  scripts/update-dlc-pin.py \
  scripts/mtproxyl_release_discovery.py \
  scripts/telemt_release_discovery.py \
  tests/test_telemt_release_discovery.py \
  scripts/mtproxyl_compatibility.py \
  checks/mtproxyl-runtime-inspect.py \
  checks/ingress-provider-discover.py \
  lib/ingress/provider_contract.py \
  lib/ingress/runtime_evidence.py \
  tests/test_ingress_provider_discovery.py \
  tests/test_ingress_provider_contract.py \
  tests/test_ingress_runtime_evidence.py \
  checks/mtproxyl-web-preflight.py \
  checks/mtproxyl_external_nginx_preflight.py \
  checks/egamesapi-local-exit-compat.py \
  checks/egamesapi-bridge-integration.py \
  checks/mtproxyl-readiness.py \
  checks/mtproxyl-offline-render.py \
  checks/backup-archive-tests.py \
  tests/backup-archive-validation.py \
  tests/validate-test-manifest.py \
  tests/management-actions-contract.py \
  tests/management-menu-catalog.py \
  tests/installer-contracts.py \
  tests/installer-system-guard.py \
  tests/egamesapi-prefill.py \
  lib/backup-restore-source-pin.py \
  tests/backup-restore-source-pin.py \
  tests/haproxy-optional-sni.py \
  tests/haproxy-bootstrap-sni.py \
  tests/haproxy-bootstrap-manager-ux.py \
  tests/installer-confirmation-ux.py \
  tests/installer-domain-wizard.py \
  tests/installer-orchestration.py \
  tests/orchestration/profiles.py \
  tests/orchestration/language_selector.py \
  tests/orchestration/management_menu.py \
  tests/orchestration/bridge_wizard.py \
  tests/warp-masque.py \
  tests/remnawave-api.py \
  tests/domain-route-inspector.py \
  tests/routing-inspector-catalog.py \
  tests/source-provider.py \
  tests/source-update-recovery-lock.py \
  tests/client-whitelist-candidate.py \
  tests/client-whitelist-transaction.py \
  tests/updater-admission-lock.py \
  tests/updater-config-admission-race.py \
  tests/geoip-provider.py \
  tests/routing-core.py \
  tests/routing-source-data.py \
  tests/whitelist-renderers.py \
  tests/whitelist-api.py \
  tests/client-whitelist-crash-recovery.py \
  tests/server-guard.py \
  tests/dns-preflight.py \
  tests/profile-selector.py \
  tests/ipv6-zone-prepare.py \
  tests/nft-guard.py \
  tests/routing-protection-manager.py \
  tests/domain-sources.py \
  tests/uninstall-contracts.py

python3 -m py_compile lib/routing/dlc_prepare.py tests/routing-dlc-prepare-resolver.py lib/dependency_lock.py tests/dependency-lock.py lib/oci_image_resolver.py tests/oci-image-resolver.py tests/oci-image-resolver-ghcr.py lib/egamesapi-digest-admission.py tests/egamesapi-digest-admission.py lib/dependency_lock_producer.py tests/dependency-lock-producer.py lib/dependency_lock_gate.py tests/dependency-lock-gate.py checks/remnawave-dependency-lock-readback.py tests/remnawave-dependency-lock-readback.py
python3 tests/routing-dlc-prepare-resolver.py

echo "== Test manifest integrity =="
python3 tests/validate-test-manifest.py
python3 tests/installer-execution-journal-cli.py -v
python3 tests/dependency-lock.py
python3 tests/oci-image-resolver.py
python3 tests/oci-image-resolver-ghcr.py
python3 tests/dependency-lock-producer.py
python3 tests/dependency-lock-gate.py

echo "== Fast unit and configuration regressions =="
python3 -m unittest discover -s tests -p 'test_mtproxyl_release_discovery.py' -v
python3 -m unittest discover -s tests -p 'test_telemt_release_discovery.py' -v
python3 -m unittest discover -s tests -p 'test_ingress_provider_discovery.py' -v
python3 -m unittest discover -s tests -p 'test_ingress_provider_contract.py' -v
python3 -m unittest discover -s tests -p 'test_ingress_runtime_evidence.py' -v
bash tests/cascade-audit-i18n.sh
bash tests/remnawave-users-i18n.sh
bash tests/backup-dry-run.sh
python3 tests/backup-archive-validation.py
python3 tests/configuration-contract.py
python3 tests/ownership-schema.py
python3 tests/ownership-store.py

# Ownership VM runner/source pinning tests use fixtures only; live run --case stays disabled.
python3 -m py_compile \
  tests/ownership_vm_acceptance_support.py \
  tests/ownership-vm-preflight.py \
  tests/ownership-vm-acceptance.py \
  tests/ownership-vm-launcher.py \
  tests/ownership-vm-runner-tests.py
python3 tests/ownership-vm-runner-tests.py
bash tests/port-discovery.sh
bash tests/ports-validation.sh
bash tests/services-acceptance.sh
bash tests/domain-validation.sh
bash tests/entry-preflight.sh
bash tests/cascade-config.sh
bash tests/installer-profiles.sh
python3 tests/installer-fresh-install-guard.py
echo "[ci-fast] management-cli begin"
if bash -x tests/management-cli.sh >"${TMPDIR:-/tmp}/management-cli.log" 2>&1; then
  cat "${TMPDIR:-/tmp}/management-cli.log"
  echo "[ci-fast] management-cli passed"
else
  status=$?
  echo "[ci-fast] management-cli failed with exit $status; last 160 lines follow" >&2
  tail -n 160 "${TMPDIR:-/tmp}/management-cli.log" >&2 || true
  exit "$status"
fi
python3 tests/management-overview.py
python3 tests/management-actions-contract.py
python3 tests/management-action-contracts.py
python3 tests/management-menu-catalog.py
python3 tests/installer-contracts.py
python3 tests/installer-system-guard.py
python3 tests/egamesapi-prefill.py
python3 tests/egamesapi-digest-admission.py
python3 tests/remnawave-dependency-lock-readback.py
python3 tests/backup-restore-source-pin.py
bash tests/egamesapi-install-state.sh
python3 tests/remnanode-secret.py
python3 tests/haproxy-optional-sni.py
python3 tests/haproxy-bootstrap-sni.py
python3 tests/haproxy-runtime-discovery.py
python3 tests/haproxy-mode-policy.py
bash tests/haproxy-provider-stage-guard.sh
python3 tests/haproxy-port-ownership.py
python3 tests/external-haproxy-config.py
python3 tests/mtproxyl-external-nginx-preflight.py
python3 tests/haproxy-config-i18n.py
python3 tests/haproxy-bootstrap-manager-ux.py
python3 tests/mtproxyl-readiness.py
python3 tests/installer-confirmation-ux.py
python3 tests/uninstall-contracts.py
python3 tests/warp-masque.py
python3 tests/remnawave-user-migration-api.py
python3 tests/remnawave-api.py
python3 tests/config-profile-inspector.py
python3 tests/remnawave-api-dispatch.py
python3 tests/architecture-dependencies.py
python3 tests/whitelist-package-exports.py
python3 tests/install-resume.py
python3 tests/installer-execution-journal.py
python3 tests/client-whitelist-import-graph.py
python3 tests/architecture-rules.py
python3 tests/durable-publication.py
python3 tests/profile-acceptance.py
bash tests/network-adapter-manual.sh
python3 tests/haproxy-xray-inbound.py
python3 tests/domain-route-inspector.py
python3 tests/routing-inspector-catalog.py
# Root-owned Ownership fixture stays isolated to this one test.
if [[ -n "${OWNERSHIP_TEST_ROOT:-}" && "$(id -u)" -ne 0 ]]; then
  sudo env "OWNERSHIP_TEST_ROOT=$OWNERSHIP_TEST_ROOT" "$(command -v python3)" tests/source-provider.py
else
  python3 tests/source-provider.py
fi
# Recovery subprocess suite exercises real flock locks only under temp state.
if [[ "$(id -u)" -eq 0 ]]; then
  python3 tests/source-update-recovery-lock.py
else
  sudo -n "$(command -v python3)" tests/source-update-recovery-lock.py
fi
if [[ "$(id -u)" -eq 0 ]]; then
  python3 tests/updater-config-admission-race.py
else
  sudo -n "$(command -v python3)" tests/updater-config-admission-race.py
fi
python3 tests/source-intelligence.py
python3 tests/geoip-provider.py
python3 tests/source-auto-update-i18n.py
# Public updater entrypoints require root but use private temporary state and fake collaborators.
if [[ -n "${OWNERSHIP_TEST_ROOT:-}" && "$(id -u)" -ne 0 ]]; then
  sudo env "OWNERSHIP_TEST_ROOT=$OWNERSHIP_TEST_ROOT" "$(command -v python3)" tests/updater-admission-lock.py
else
  python3 tests/updater-admission-lock.py
fi
python3 tests/routing-core.py
# Run domain-source regressions before the known legacy ordering assertion in
# routing-source-data.py so failures in that older test cannot mask this suite.
python3 tests/domain-sources.py
# Run lifecycle/protection regressions before the legacy curated-list checksum gate.
python3 tests/client-protection.py
python3 tests/whitelist-renderers.py
python3 tests/whitelist-api.py
python3 tests/xray-host-binding.py
python3 tests/host-binding-journal-result.py
python3 tests/f05-panel-concurrency.py
python3 tests/client-whitelist-crash-recovery.py
python3 tests/client-whitelist-candidate.py
python3 tests/client-whitelist-transaction.py
python3 tests/subscription-settings.py
python3 tests/routing-source-data.py
python3 tests/server-guard.py
python3 tests/allowlist-audit.py
python3 tests/dns-preflight.py
python3 tests/profile-selector.py
python3 tests/ipv6-zone-prepare.py
python3 tests/nft-guard.py
python3 tests/extended-plus-journal.py
python3 tests/routing-protection-manager.py
python3 tests/extended-plus-cli-contract.py
python3 tests/routing-protection-stage.py
python3 tests/dlc-update-pin.py

python3 -m py_compile scripts/extended_plus_runtime_evidence.py tests/test_extended_plus_runtime_evidence.py
python3 -m unittest discover -s tests -p 'test_extended_plus_runtime_evidence.py' -v

echo "Fast/static suite passed."
