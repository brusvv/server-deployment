#!/usr/bin/env python3
"""Source-contract checks for the destructive uninstall menu workflows."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
manage = (ROOT / "installer/manage.sh").read_text()
management_ui = "\n".join([manage, *[path.read_text() for path in sorted((ROOT / "installer/management/menus").glob("*.sh"))]])
components = (ROOT / "modules/09-uninstall-components.sh").read_text()
self_remove = (ROOT / "modules/10-uninstall-self.sh").read_text()

assert "_menu_option '8.' \"$(_menu_t manage_uninstall)\"" in manage
assert manage.index("_menu_option '4.' \"$(_menu_t manage_network_services)\"") < manage.index("_menu_option '8.' \"$(_menu_t manage_uninstall)\"")
assert "manage_uninstall_menu()" in management_ui
assert "_menu_option '1.' \"$(_menu_t manage_uninstall_components)\"" in management_ui
assert "_menu_option '2.' \"$(_menu_t manage_uninstall_self)\"" in management_ui
assert "Component removal is temporarily disabled: resource ownership cannot yet be proven." in components
assert components.index("resource ownership cannot yet be proven") < len(components)
# The disabled component-removal entrypoint must contain no dormant mutation
# implementation: re-enabling it must require a deliberate new implementation.
for forbidden in ("systemctl disable", "systemctl stop", "docker compose down", "docker-compose down", "rm -rf", "rm -f", "daemon-reload"):
    assert forbidden not in components, forbidden
assert "Detected paths (not authorized for removal)" in components
assert "Обнаруженные пути (удаление не разрешено)" in components
assert 'if [[ -e "$path" || -L "$path" ]]; then' in components
assert '  return 0' in components.split('add_path() {', 1)[1].split('\n}', 1)[0]
assert 'Type the exact word DELETE to remove only Server Deployment files:' in self_remove
assert '/var/backups/server-deployment' in self_remove
assert 'State data and transaction journals will be PRESERVED.' in self_remove
assert 'Installed services and Docker data will NOT be touched.' in self_remove
assert '/var/backups/server-deployment' not in components.split('rm -rf', 1)[-1]
assert '[[ "$STATE_DIR" == "/var/lib/server-deployment" ]]' in self_remove
assert 'refusing automatic removal of non-canonical STATE_DIR' in self_remove
assert '[[ ! -L "$protected_path" ]]' in self_remove
assert 'mountpoint -q -- "$protected_path"' in self_remove
assert 'findmnt --kernel=mountinfo --submounts --noheadings --raw --output TARGET --target "$removal_root"' in self_remove
assert self_remove.count('verify_removal_paths || exit 1') == 2
assert '/usr/bin/rm -rf --one-file-system -- "$STATE_DIR"' not in self_remove
assert '/var/log/server-deployment "$STATE_DIR"' not in self_remove
assert 'nested mount point detected below removal root' in self_remove
assert 'unable to enumerate nested mounts below' in self_remove
assert 'mount inventory returned no targets below' in self_remove
assert 'for protected_path in /var /var/lib /var/log /var/log/server-deployment /opt /opt/server-deployment;' in self_remove
print("Uninstall source contracts passed.")
