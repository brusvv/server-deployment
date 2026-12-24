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
| Extended | Standard Remnawave checks plus optional proxy-stack evidence. If MTProxyL/HAProxy is absent, the optional adapter is `SKIPPED` only after the HAProxy systemd unit, configured proxy processes and bootstrap listeners are independently verified absent; any installed unit, active process or occupied port is `NOT_READY`. If installed, SNI must be `ACTIVE`, both PROXY flags confirmed, the HAProxy listener owned by its systemd unit, and the live `127.0.0.1` Xray listener verified. |
| Extended+ | Extended requirements plus RU-zone, pinned DLC checkout, generated Client Whitelist artifact, dedicated Subscription Template API token, Config Profile API token, owned nftables table and an applied Extended+ journal. The proxy stack remains optional and follows the same SNI evidence gate. |
| Cascade Entry | Host preparation tools (`ss`, `nft`, `curl`, `git`, `python3`) available; this role intentionally has no Panel/Node runtime. |
| Cascade Exit / Panel | Same Remnawave runtime/domain checks as Extended. Proxy extras remain optional and, when installed, require the same SNI + live Xray evidence as Extended. |

## Important limitations

1. Extended, Extended+ and Cascade Exit do not require proxy extras when the optional proxy stack is not installed (`SKIPPED`). On a clean proxy-stack run the Network Adapter returns `12` (`MANUAL_REQUIRED`), but this is a deferred SNI hand-off: the reviewed MTProxyL installer may start its separate MTProto bootstrap engine on temporary TCP/24443 with WEB disabled. That bootstrap listener is not the Remnawave SNI/HAProxy ingress and does not prove the Xray path is ready. The SNI ingress remains `OFF` until the operator adds the dedicated loopback inbound, redeploys Node, completes the SNI manager's typed `READY` confirmation and passes its live HAProxy preflight/apply. The installer never changes the selected Remnawave Config Profile. A numbered GET-only profile inspection is configuration evidence only; it does not prove that the live Node loaded the profile. Read-only acceptance then requires persisted SNI `ACTIVE`, both PROXY flags, an HAProxy listener owned by its systemd unit, and the live `127.0.0.1` Xray listener. A stored-profile PASS alone is insufficient.
2. Extended+ protection status verifies local prerequisites and the durable journal state. It does not prove that every current client subscription contains the intended routing rules, that the remote Panel is reachable, or that client traffic follows the expected route.
3. No profile receives a live-traffic or reboot-persistence PASS from this command. Those require the disposable-VM acceptance plan and packet-level tests.
4. Optional components are not treated as failures when the profile declares them optional.
5. `SKIPPED` is accepted only when the optional MTProxyL/HAProxy files are absent, the configured systemd unit is not found (or is safely masked and inactive), known proxy processes are absent, configured bootstrap TCP/UDP listeners are absent, and both Xray PROXY flags are OFF. A present unit, process, listener or partial file footprint is `NOT_READY`. A successful result is scoped to the checks listed in the JSON; it must not be represented as a complete production certification.

This command is intentionally conservative: missing evidence produces `NOT_READY`, not a warning that can be mistaken for success.
