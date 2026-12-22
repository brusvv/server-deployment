#!/usr/bin/env bash
set -Eeuo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
cd "$ROOT"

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
  lib/haproxy_bootstrap_config.py \
  tests/haproxy-config-i18n.py \
  lib/haproxy_bootstrap_manager.py \
  lib/warp_masque.py \
  lib/remnawave_api.py \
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
  lib/routing/whitelist/renderers.py \
  lib/routing/whitelist/api.py \
  lib/routing/subscription_settings.py \
  lib/routing/client_protection.py \
  lib/routing/client_whitelist_lifecycle.py \
  lib/routing/server_guard.py \
  lib/routing/nft_guard.py \
  lib/routing/protection_manager.py \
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
  scripts/mtproxyl_compatibility.py \
  checks/mtproxyl-runtime-inspect.py \
  checks/ingress-provider-discover.py \
  lib/ingress/provider_contract.py \
  lib/ingress/runtime_evidence.py \
  tests/test_ingress_provider_discovery.py \
  tests/test_ingress_provider_contract.py \
  tests/test_ingress_runtime_evidence.py \
  checks/mtproxyl-web-preflight.py \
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
  tests/geoip-provider.py \
  tests/routing-core.py \
  tests/routing-source-data.py \
  tests/whitelist-renderers.py \
  tests/whitelist-api.py \
  tests/server-guard.py \
  tests/nft-guard.py \
  tests/routing-protection-manager.py \
  tests/domain-sources.py \
  tests/uninstall-contracts.py

python3 -m py_compile lib/routing/dlc_prepare.py tests/routing-dlc-prepare-resolver.py lib/dependency_lock.py tests/dependency-lock.py lib/oci_image_resolver.py tests/oci-image-resolver.py lib/dependency_lock_producer.py tests/dependency-lock-producer.py lib/dependency_lock_gate.py tests/dependency-lock-gate.py
python3 tests/routing-dlc-prepare-resolver.py

echo "== Test manifest integrity =="
python3 tests/validate-test-manifest.py
python3 tests/dependency-lock.py
python3 tests/oci-image-resolver.py
python3 tests/dependency-lock-producer.py
python3 tests/dependency-lock-gate.py

echo "== Fast unit and configuration regressions =="
python3 -m unittest discover -s tests -p 'test_mtproxyl_release_discovery.py' -v
python3 -m unittest discover -s tests -p 'test_ingress_provider_discovery.py' -v
python3 -m unittest discover -s tests -p 'test_ingress_provider_contract.py' -v
python3 -m unittest discover -s tests -p 'test_ingress_runtime_evidence.py' -v
bash tests/cascade-audit-i18n.sh
bash tests/remnawave-users-i18n.sh
python3 tests/backup-archive-validation.py
python3 tests/configuration-contract.py
python3 tests/ownership-schema.py
python3 tests/ownership-store.py
# Compile all runner/collector/test entrypoints without executing live commands.
python3 -m py_compile \
  tests/ownership_vm_acceptance_support.py \
  tests/ownership-vm-preflight.py \
  tests/ownership-vm-acceptance.py \
  tests/ownership-vm-launcher.py \
  tests/ownership-vm-runner-tests.py
# Runner-only safety tests use fake command adapters and temporary filesystem fixtures.
# They must not execute live systemd or disposable-VM acceptance.
python3 tests/ownership-vm-runner-tests.py

# The read-only CLI still imports the pinned support module, so CI must bind
# every invocation to the exact checkout being tested. Normalize this ephemeral
# checkout's remote to the canonical credential-free origin required by runner
# verification; no repository files or user remotes outside CI are modified.
HARNESS_COMMIT="$(git rev-parse --verify HEAD)"
HARNESS_TREE="$(git rev-parse --verify 'HEAD^{tree}')"

# Preserve all configured fetch URLs and restore them even if a later check
# fails. Some local developer checkouts intentionally have no origin (or point
# at a fork); the canonical URL is needed only during pinned-source validation.
ORIGINAL_ORIGIN_URLS=()
if git config --local --get-all remote.origin.url >/dev/null 2>&1; then
  while IFS= read -r original_url; do
    ORIGINAL_ORIGIN_URLS+=("$original_url")
  done < <(git config --local --get-all remote.origin.url)
fi
restore_origin_urls() {
  git config --local --unset-all remote.origin.url >/dev/null 2>&1 || true
  local original_url
  for original_url in "${ORIGINAL_ORIGIN_URLS[@]}"; do
    git config --local --add remote.origin.url "$original_url"
  done
}
trap restore_origin_urls EXIT
git config --local --unset-all remote.origin.url >/dev/null 2>&1 || true
git config --local --add remote.origin.url https://github.com/brusvv/server-deployment.git

LAUNCHER=/usr/local/libexec/server-deployment/ownership-vm-launcher.py
sudo install -D -o root -g root -m 0755 "$ROOT/tests/ownership-vm-launcher.py" "$LAUNCHER"
HARNESS_LAUNCHER_ARGS=(
  --harness-repo "$ROOT"
  --expected-harness-commit "$HARNESS_COMMIT"
  --expected-harness-tree "$HARNESS_TREE"
)
/usr/bin/python3 -I -S -B "$LAUNCHER" --entrypoint ownership-vm-acceptance.py "${HARNESS_LAUNCHER_ARGS[@]}" -- list >/dev/null
/usr/bin/python3 -I -S -B "$LAUNCHER" --entrypoint ownership-vm-acceptance.py "${HARNESS_LAUNCHER_ARGS[@]}" -- validate --source-repo "$ROOT"
/usr/bin/python3 -I -S -B "$LAUNCHER" --entrypoint ownership-vm-acceptance.py "${HARNESS_LAUNCHER_ARGS[@]}" -- plan --case VM-01 >/dev/null
bash tests/port-discovery.sh
bash tests/ports-validation.sh
bash tests/services-acceptance.sh
bash tests/domain-validation.sh
bash tests/entry-preflight.sh
bash tests/cascade-config.sh
bash tests/installer-profiles.sh
bash tests/management-cli.sh
python3 tests/management-overview.py
python3 tests/management-actions-contract.py
python3 tests/management-action-contracts.py
python3 tests/management-menu-catalog.py
python3 tests/installer-contracts.py
python3 tests/egamesapi-prefill.py
python3 tests/backup-restore-source-pin.py
bash tests/egamesapi-install-state.sh
python3 tests/remnanode-secret.py
python3 tests/haproxy-optional-sni.py
python3 tests/haproxy-bootstrap-sni.py
python3 tests/haproxy-config-i18n.py
python3 tests/haproxy-bootstrap-manager-ux.py
python3 tests/mtproxyl-readiness.py
python3 tests/installer-confirmation-ux.py
python3 tests/uninstall-contracts.py
python3 tests/warp-masque.py
python3 tests/remnawave-user-migration-api.py
python3 tests/remnawave-api.py
python3 tests/haproxy-xray-inbound.py
python3 tests/domain-route-inspector.py
python3 tests/routing-inspector-catalog.py
# This test exercises the root-owned Ownership/systemd fixture prepared by CI.
# Keep that fixture at root:root 0700 and elevate only this test; the rest of
# the fast/static suite continues to run as the ordinary runner user.
if [[ -n "${OWNERSHIP_TEST_ROOT:-}" && "$(id -u)" -ne 0 ]]; then
  sudo env "OWNERSHIP_TEST_ROOT=$OWNERSHIP_TEST_ROOT" \
    "$(command -v python3)" tests/source-provider.py
else
  python3 tests/source-provider.py
fi

# This subprocess suite uses only its own temporary state, but needs root
# to exercise real flock behavior across distinct file descriptors. Never
# silently accept a non-root skip in required CI.
if [[ "$(id -u)" -eq 0 ]]; then
  python3 tests/source-update-recovery-lock.py
else
  sudo -n "$(command -v python3)" tests/source-update-recovery-lock.py
fi
python3 tests/source-intelligence.py
python3 tests/geoip-provider.py
python3 tests/source-auto-update-i18n.py
# Public updater entrypoint regressions exercise root-only APIs against temporary state;
# their systemd collaborators are fake, so no host units or services are touched.
if [[ -n "${OWNERSHIP_TEST_ROOT:-}" && "$(id -u)" -ne 0 ]]; then
  sudo env "OWNERSHIP_TEST_ROOT=$OWNERSHIP_TEST_ROOT" \
    "$(command -v python3)" tests/updater-admission-lock.py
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
python3 tests/subscription-settings.py
python3 tests/routing-source-data.py
python3 tests/server-guard.py
python3 tests/nft-guard.py
python3 tests/routing-protection-manager.py
python3 tests/dlc-update-pin.py

echo "Fast/static suite passed."
