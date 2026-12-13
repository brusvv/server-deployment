#!/usr/bin/env python3
"""Source-contract checks for the destructive uninstall menu workflows."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
manage = (ROOT / "installer/manage.sh").read_text()
components = (ROOT / "modules/09-uninstall-components.sh").read_text()
self_remove = (ROOT / "modules/10-uninstall-self.sh").read_text()

assert "_menu_option '8.' \"$(_menu_t manage_uninstall)\"" in manage
assert manage.index("_menu_option '4.' \"$(_menu_t manage_network_services)\"") < manage.index("_menu_option '8.' \"$(_menu_t manage_uninstall)\"")
assert "manage_uninstall_menu()" in manage
assert "_menu_option '1.' \"$(_menu_t manage_uninstall_components)\"" in manage
assert "_menu_option '2.' \"$(_menu_t manage_uninstall_self)\"" in manage
assert "Component removal is temporarily disabled: resource ownership cannot yet be proven." in components
assert components.index("resource ownership cannot yet be proven") < components.index("systemctl disable --now")
assert 'docker compose down)' in components
assert 'docker-compose down)' in components
assert '--volumes' not in components and '--rmi' not in components
assert '--remove-orphans' not in components
assert 'if ! systemctl disable --now "$unit"; then' in components
assert 'systemctl is-active --quiet "$unit"' in components
assert 'Could not stop/disable $unit; no files or Docker resources were removed.' in components
assert 'docker system prune' not in components
assert 'docker image prune' not in components
assert 'Named/anonymous volumes and images are preserved.' in components
assert 'Именованные/анонимные тома и образы' in components
assert 'Type the exact word REMOVE to permanently destroy' in components
assert 'if [[ -e "$path" || -L "$path" ]]; then' in components
assert '  return 0' in components.split('add_path() {', 1)[1].split('\n}', 1)[0]
assert 'Type the exact word DELETE to remove only Server Deployment files:' in self_remove
assert '/var/backups/server-deployment' in self_remove
assert 'Installed services and Docker data will NOT be touched.' in self_remove
assert '/var/backups/server-deployment' not in components.split('rm -rf', 1)[-1]
print("Uninstall source contracts passed.")
