# Extended+ — Foreign Single

Extended+ is the single-host **foreign / non-Russian exit** install profile. It is not the A-side Russian Entry or B-side Cascade Exit profile.

Its routing role is declared in `config/routing/profiles/foreign-single.yaml`, which lists `remnawave-extended-plus` as a compatible install profile and enables:

- Client Whitelist, default route `direct`;
- Xray Server RU Guard;
- nftables RU Guard.

## Installer sequence

The profile runs the normal Extended base sequence, then the required `routing-protection` stage, then the optional WARP/MASQUE stage. The shared Config Profile API token stage is mandatory for Extended+; MTProxyL, HAProxy and WARP/MASQUE remain optional.

During Routing & Protection the installer:

1. Downloads the IPdeny IPv4 `ru.zone` snapshot to a temporary file, validates it, backs up an existing snapshot and installs the validated file.
2. Prepares the exact DLC commit from the tracked manifest. A stale local DLC checkout may be advanced only when its origin is correct, its working tree is clean, and the new pin is a fast-forward.
3. Runs Client Whitelist source preview and builds the local generated artifact plus provenance sidecar.
4. Configures a dedicated Client Whitelist API token. This token is separate from the shared Config Profile token and from eGamesAPI's Subscription Page token.
5. Collects the exact Config Profile name and requires explicit confirmation that it is active on the local Node.
6. Previews Client Whitelist, Xray Server Guard and nftables Guard before any of the three apply steps.
7. Runs the three guarded apply CLIs in order. Each independently requires typing `APPLY` and performs its own backup/read-back/rollback handling.

If a later component fails, earlier successful components are not rolled back as one cross-system transaction. The stage reports which earlier steps completed; review the live state before retrying.

## Scope and operational cautions

**Client Whitelist** updates the five supported Remnawave Subscription Templates (Xray JSON, sing-box, Mihomo, Stash and Clash). It changes templates on the Panel, not one individual user.

**Xray Server RU Guard** changes root routing rules in the selected Config Profile. The generated rules are not scoped to a particular inbound; all traffic using that profile is affected. The operator must select the profile actually active on this VPS's local Node.

**nftables RU Guard** is host-wide. It affects new IPv4 connections in the host OUTPUT and FORWARD paths; it is not limited to Xray or MTProxyL. IPv6 is not managed by this guard. Review the impact on every service on the VPS before applying it.

After a successful Xray Guard update, restart/redeploy the local RemnaNode so it loads the updated Config Profile. Verify actual client egress and RU blocking. Verify nftables persistence after reboot and test IPv4 and IPv6 behavior independently.

## Cascade roles are deliberately separate

Do not use Extended+ on VPS A or VPS B in the A → B cascade:

- VPS A / RU Entry: Client Whitelist, Xray Server Guard and nftables Guard are disabled.
- VPS B / Cascade Exit: Xray and nftables Guards are enabled; Client Whitelist remains disabled by default to avoid a default-direct bypass of A → B.
- Extended+ applies all three protections together only for the Foreign Single role.

Use the Cascade installer menu for those two server roles.

## Acceptance status

CI covers profile selection/stage order, source validation, five-template rendering and mocked Panel/nftables apply/rollback behavior. This is not a substitute for live acceptance against a disposable Remnawave Panel and a disposable Ubuntu VPS. Before treating Extended+ as production-ready, verify token scopes against the deployed Panel version, real Template/Profile updates, local Node reload, real IPv4 traffic, nftables persistence after reboot, and the host's IPv6 policy.
