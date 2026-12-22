# Read-only profile acceptance

The diagnostic installer stage `validate` remains warning-oriented. It is useful during installation, when optional components may not exist yet, and is not a production acceptance gate.

Use the separate profile-aware command after installation:

```bash
sudo bash checks/profile-acceptance.sh --profile remnawave-standard
sudo bash checks/profile-acceptance.sh --profile remnawave-extended
sudo bash checks/profile-acceptance.sh --profile remnawave-extended-plus
sudo bash checks/profile-acceptance.sh --profile remnawave-cascade-entry
sudo bash checks/profile-acceptance.sh --profile remnawave-cascade-exit-panel
```

The command is read-only. It inspects local Docker state, configured domain resolution and (for Extended+) the existing Routing & Protection status report. It does not restart services, change firewall rules, write to the Panel, alter subscription templates, or repair state.

## Result contract

- `PASS` / exit code `0`: all checks implemented for the selected profile passed.
- `NOT_READY` / exit code `2`: at least one required check failed or remains unverified.
- Invalid profile / usage error: argparse exits non-zero.

The JSON report includes `mode=READ_ONLY_PROFILE_ACCEPTANCE`, the selected profile, each check's status and an overall result.

## Profile policy

| Profile | Automated requirements |
|---|---|
| Standard | All six eGamesAPI containers running; DB, Redis and Panel health checks healthy; Panel, subscription and Node domains resolve. API stage remains optional. |
| Extended | Standard Remnawave checks plus explicit Network Adapter manual hand-off status. MTProxyL, HAProxy and WARP remain optional. |
| Extended+ | Extended requirements plus RU-zone, pinned DLC checkout, generated Client Whitelist artifact, dedicated Subscription Template API token, Config Profile API token, owned nftables table and an applied Extended+ journal. |
| Cascade Entry | Host preparation tools (`ss`, `nft`, `curl`, `git`, `python3`) available; this role intentionally has no Panel/Node runtime. |
| Cascade Exit / Panel | Same Remnawave runtime/domain checks as Extended, plus Network Adapter manual hand-off status. Proxy extras remain optional. |

## Important limitations

1. Extended, Extended+ and Cascade Exit deliberately return `NOT_READY` while the Network Adapter remains a manual hand-off. The installer never changes the selected Remnawave Config Profile. When the Config Profile API token is already configured, the Network Adapter stage offers a numbered GET-only inspection of the stored profile's loopback inbound and PROXY-protocol settings. This is configuration evidence only; the live Node listener and loaded profile still require independent verification. The stage returns status `12` (`MANUAL_REQUIRED`). The proxy-stack wrapper preserves this status and blocks MTProxyL/HAProxy installation until the manual Config Profile and live-Node hand-off is complete. The profile wizard records the manual requirement, continues the remaining safe stages, and ends with an explicit incomplete-profile summary; a stored-profile PASS does not change this outcome.
2. Extended+ protection status verifies local prerequisites and the durable journal state. It does not prove that every current client subscription contains the intended routing rules, that the remote Panel is reachable, or that client traffic follows the expected route.
3. No profile receives a live-traffic or reboot-persistence PASS from this command. Those require the disposable-VM acceptance plan and packet-level tests.
4. Optional components are not treated as failures when the profile declares them optional.
5. A successful result is scoped to the checks listed in the JSON; it must not be represented as a complete production certification.

This command is intentionally conservative: missing evidence produces `NOT_READY`, not a warning that can be mistaken for success.
