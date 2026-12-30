# Extended+ — Foreign Single

Extended+ is the single-host **foreign / non-Russian exit** install profile. It is not the A-side Russian Entry or B-side Cascade Exit profile.

Its routing role is declared in `config/routing/profiles/foreign-single.yaml`, which lists `remnawave-extended-plus` as a compatible install profile and enables:

- Client Whitelist, default route `direct`;
- Xray Server RU Guard;
- nftables RU Guard.

## Installer sequence

The pre-install backup is attempted before system and eGamesAPI setup. On a clean host with no configured application paths, it reports `SKIPPED` (exit 10) and the profile continues; once an application/config path exists, backup creation still requires the operator's explicit plan confirmation. This skip never means a full VPS/database/volume backup exists.

The profile runs the normal Extended base sequence, then the required `routing-protection` stage, then the optional WARP/MASQUE stage. The shared Config Profile API token stage is mandatory for Extended+; MTProxyL, HAProxy and WARP/MASQUE remain optional.

During Routing & Protection the installer:

1. Downloads the IPdeny IPv4 `ru.zone` snapshot to a temporary file, validates it, backs up an existing snapshot and installs the validated file.
2. Prepares the exact DLC commit from the tracked manifest. A stale local DLC checkout may be advanced only when its origin is correct, its working tree is clean, and the new pin is a fast-forward.
3. Runs Client Whitelist source preview and builds the local generated artifact plus provenance sidecar.
4. Uses the shared Server Deployment API token for Client Whitelist, Host management and Config Profile operations. The eGamesAPI Subscription Page token remains separate. Host writes require the exact `hosts:update` scope; wildcard scopes are never substituted. If an existing managed token predates this scope, rerun the Server Deployment API token setup to rotate it; the installer must not silently widen an old token.
5. Selects the Config Profile from read-only Panel data: a Node whose address is assigned to this server, and that Node's `configProfile.activeConfigProfileUuid`. A name such as `Default` or the list position is never evidence. One proven candidate is selected automatically; several require a numbered choice; none stops the stage with the reason. Behind NAT, set `SD_LOCAL_NODE_UUID` to the exact local Node UUID. The UUID is used for preview and apply, and name, format, assignment and candidate set are checked again before apply.
6. Discovers exactly one eligible Host by matching `Host.inbound.configProfileUuid` to the selected server Config Profile UUID. Disabled/hidden Hosts, missing inbound UUIDs, unknown subscription exclusions, XRAY_JSON exclusions and zero/multiple matches fail closed.
7. Runs a read-only Xray Host binding preview, then asks for a separate `APPLY` confirmation. It enables only root-level `templateJson.remnawave.addVirtualHostAsOutbound` (preserving other directives) and sets the Host's `xrayJsonTemplateUuid` to the selected Xray Subscription Template. A private before-image backup is written first; both PATCH operations are read back. If a later write fails, compensation restores only resources that still match this operation's exact after-image. The backup is retained for recovery. If a static outbound already supplies the selected proxy tag, binding is reported as `NOT_REQUIRED` and no Panel write occurs. Conflicting static/dynamic/injected proxy-tag sources fail closed. The workflow does not prove that the selected Host inbound is included in every user's squads or that the generated subscription contains the expected outbound; those remain runtime acceptance checks.
8. Previews Client Whitelist after the dynamic proxy outbound is available, alongside the Xray Server Guard and nftables Guard previews.
9. Runs the three guarded apply CLIs in order. Each independently requires typing `APPLY` and performs its own backup/read-back/rollback handling.

If a process interruption or a later stage failure leaves the Host/template binding in place, the saved before-image can be restored explicitly:
```bash
python3 lib/routing/whitelist/host_binding_cli.py rollback --backup /path/to/xray-host-binding-backup.json
```
The command requires an interactive `ROLLBACK` confirmation, verifies the private backup and restores only when live managed fields still match the recorded before/after images. Concurrent edits are preserved and reported rather than overwritten.

If a later component fails, earlier successful components are not rolled back as one cross-system transaction. The stage reports which earlier steps completed; review the live state before retrying.

## Scope and operational cautions

**Client Whitelist** updates the five supported Remnawave Subscription Templates (Xray JSON, sing-box, Mihomo, Stash and Clash). It changes templates on the Panel, not one individual user.

**Xray Server RU Guard** changes root routing rules in the selected Config Profile. The generated rules are not scoped to a particular inbound; all traffic using that profile is affected. The profile is the one proven to be active on this VPS's local Node.

**ALLOW DNS preflight** is an overlap diagnostic. It queries A and AAAA separately through up to three system upstream resolvers plus `1.1.1.1` and `8.8.8.8` (override: `SD_DNS_RESOLVERS`, comma separated IPs; an explicit override must contain at least two distinct valid IP addresses, and any invalid entry rejects the whole override). Upstreams come from `/etc/resolv.conf`; if it names only local stubs such as `127.0.0.53`, they come from `/run/systemd/resolve/resolv.conf`. Loopback addresses are never picked automatically, and if no upstream is found only the two public resolvers are used. The upstream list is flat: per-link routing domains (split DNS, VPN) are not applied, and an unreachable listed server makes the check `UNVERIFIED`; set `SD_DNS_RESOLVERS` in those cases. Because the resolvers are queried directly, the listed ALLOW names are sent to those resolvers. SERVFAIL, REFUSED, TIMEOUT, NETWORK_ERROR, conflicting answers, negative answers without an SOA, CNAME-only responses and unrelated answer data are reported as `UNVERIFIED`, never as a pass or a missing name. Unspecified and multicast addresses are rejected; IPv4-mapped AAAA addresses are normalized and checked against the IPv4 RU-zone. `UNVERIFIED` blocks the Server Guard apply. Authoritative NXDOMAIN/NODATA responses with an SOA remain warnings, but the entire ALLOW set cannot pass if no domain produces at least one usable A/AAAA address. Every selected resolver must agree on the status and, for a positive answer, on the whole RRset: a timeout or network error from one resolver, or different addresses from GeoDNS or CDN names, also give `UNVERIFIED`. `APPLY` confirms one plan, identified by `plan_fingerprint` (profile, generated rules, ALLOW list, both RU zones, DNS addresses and statuses). The apply step builds the plan again and, if anything differs, changes nothing and asks again (up to three times); addresses that rotate between lookups can therefore stop the apply. DNS is not atomic with the Panel update: answers can still change between that last check and the PATCH, and the Panel offers no server-side compare-and-swap. It needs the `python3-dnspython` package. The stage also prepares `/etc/nftables.d/ru6.zone` for the AAAA check; if AAAA answers exist without that file, Server Guard stops. This does not add IPv6 firewall enforcement.

**nftables RU Guard** is host-wide. It affects new IPv4 connections in the host OUTPUT and FORWARD paths; it is not limited to Xray or MTProxyL. IPv6 is not managed by this guard. Review the impact on every service on the VPS before applying it.

After a successful Xray Guard update, restart/redeploy the local RemnaNode so it loads the updated Config Profile. Verify actual client egress and RU blocking. Verify nftables persistence after reboot and test IPv4 and IPv6 behavior independently.

## Server-side source auto-update

Extended+ can optionally enable a dedicated systemd timer after Routing & Protection is applied. The default is disabled; the installer offers weekly (recommended) or daily refresh. The same controls are available under Manage → Routing.

The updater follows the active provider: v2fly tracks the upstream default branch, while RoscomVPN and Custom GitHub follow the selected ref. Every run resolves an immutable commit SHA, downloads an IPdeny IPv4 ru.zone snapshot, validates source parsing and completeness, regenerates Client Whitelist, and checks proxy-CIDR overlap with the candidate RU-zone data. Hand-maintained domains and CIDRs are retained.

Normal-sized changes are backed up and promoted to local runtime source state. An unusually large change or missing valid baseline is staged for explicit PROMOTE approval. Failed validation or promotion leaves/restores the previous local files. The updater never writes to Remnawave, Xray or nftables. Review the normal Whitelist, Xray Server Guard and nftables previews before any separate APPLY.

Weekly runs are scheduled for Monday 04:23 UTC with a 30-minute randomized delay; daily runs use 04:23 UTC. Auto-update remains disabled unless explicitly enabled.

Every successful promotion also stores a versioned rollback point. Use Manage → Routing → **Roll back the latest local source update** (option 19), then type `ROLLBACK` to confirm. Rollback restores the previous provider pin, ru.zone, generated Client Whitelist/provenance and the prior DLC checkout. It refuses to run while a candidate awaits review, when active files no longer match the recorded promotion, or when the backup is incomplete. Rollback never changes Panel templates, Config Profiles, Xray runtime or nftables. A failed rollback attempt restores the state that was active when the attempt began.

## Cascade roles are deliberately separate

Do not use Extended+ on VPS A or VPS B in the A → B cascade:

- VPS A / RU Entry: Client Whitelist, Xray Server Guard and nftables Guard are disabled.
- VPS B / Cascade Exit: Xray and nftables Guards are enabled; Client Whitelist remains disabled by default to avoid a default-direct bypass of A → B.
- Extended+ applies all three protections together only for the Foreign Single role.

Use the Cascade installer menu for those two server roles.

## Acceptance status

CI covers profile selection/stage order, Xray Host binding discovery and mocked Host/Subscription Template PATCH/read-back/compensation, source validation, five-template rendering and mocked Panel/nftables apply/rollback behavior. The Panel does not provide a multi-resource transaction or server-side compare-and-swap; compensation is conditional and may report recovery-required if an operator changes either resource concurrently. This is not a substitute for live acceptance against a disposable Remnawave Panel and a disposable Ubuntu VPS. Before treating Extended+ as production-ready, verify the exact `hosts:update` scope and PATCH DTO against the deployed Panel version, real Template/Host/Profile updates, local Node reload, real IPv4 traffic, nftables persistence after reboot, and the host's IPv6 policy.

## Подготовка DLC в поэтапной установке

`sudo bash install.sh --run --stage routing-protection` готовит закреплённый
источник DLC командой `protection_manager.py prepare-dlc-stage`; открывать TUI
не нужно. Это меняет только локальные checkout/snapshot источников и ничего не
применяет к Panel, Xray или nftables. При ошибке этап завершается с ненулевым
кодом; после исправления повтори только этот этап. TUI-действие
`routing.dlc.prepare` работает как раньше.
