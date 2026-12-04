#!/usr/bin/env python3
"""Compatibility entry point for the installer orchestration test suites."""
from orchestration import bridge_wizard, language_selector, management_menu, profiles


def main():
    profiles.run()
    language_selector.run()
    management_menu.run()
    bridge_wizard.run()
    print("Installer menu, profile orchestration and bridge wizard tests passed.")


if __name__ == "__main__":
    main()
