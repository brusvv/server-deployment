# Extended+ — Foreign Single

Extended+ is the single-host **foreign / non-Russian exit** install profile. It is not the A-side Russian Entry or B-side Cascade Exit profile.

Its routing role is declared in `config/routing/profiles/foreign-single.yaml`, which lists `remnawave-extended-plus` as a compatible install profile and enables:

- Client Whitelist, default route `direct`;
- Xray Server RU Guard;
- nftables RU Guard.

## Installer sequence

The profile runs the normal Extended base sequence, then the required `routing-protection` stage, then the optional WARP/MASQUE stage. The shared Config Profile API token stage is mandatory for Extended+; pre-install backup is attempted first and skipped only when no existing application paths are present; MTProxyL, HAProxy and WARP/MASQUE remain optional.

During Routing & Protection the installer:

1. Downloads the IPdeny IPv4 `ru.zone` snapshot to a temporary file, validates it, backs up an existing snapshot and installs the validated file.
2. Prepares the exact DLC commit from the tracked manifest. A stale local DLC checkout may be advanced only when its origin is correct, its working tree is clean, and the new pin is a fast-forward.
3. Runs Client Whitelist source preview and builds the local generated artifact plus provenance sidecar.
4. Configures separate Client Whitelist and read-only Client Host Inspector API tokens. Both are separate from the shared Config Profile token and eGamesAPI's Subscription Page token.
5. Collects the exact Config Profile name and requires explicit confirmation that it is active on the local Node.
6. Previews Client Whitelist, Xray Server Guard and nftables Guard before any of the three apply steps.
7. Runs the three guarded apply CLIs in order. Each independently requires typing `APPLY` and performs its own backup/read-back/rollback handling.

If a later component fails, earlier successful components are not rolled back as one cross-system transaction. The stage reports which earlier steps completed; review the live state before retrying.

## Durable execution journal and interrupted runs

Before the first live apply, Extended+ creates a durable journal at
`/var/lib/server-deployment/routing/extended-plus-journal.json`. It records a
run ID, selected Config Profile, timestamps and the state of each component.
Writes are atomic and locked; the journal and its directory are restricted to
root. The journal stores no API tokens.

The routing status report exposes the latest run. A normal run is
`IN_PROGRESS` until all three components have passed their apply/read-back
steps; it then becomes `APPLIED`. A component failure is recorded as
`FAILED` or `PARTIALLY_APPLIED`, depending on whether an earlier component
was already applied.

If the orchestrator process exits unexpectedly or the host reboots before the
run is finalized, status reports `RECOVERY_REQUIRED`. A new Extended+ run is
blocked until the interrupted run has been manually reconciled. This prevents
a blind retry over partially changed Panel templates, a Config Profile or the
host firewall.

Recovery is an operator action, not an automatic rollback. First inspect the
latest run in the routing status report, then independently inspect the actual
Panel templates, selected Config Profile, nftables table and persistence files,
and the component backups. Only after that inspection, record the reconciliation
with the exact run ID:

```bash
sudo python3 /opt/server-deployment/lib/routing/extended_plus_journal.py \
  --journal /var/lib/server-deployment/routing/extended-plus-journal.json \
  resolve-recovery RUN_ID \
  --note "Describe what was inspected and what remains uncertain"
```

Components interrupted while applying are retained as `UNKNOWN`; the run is
not upgraded to `APPLIED` merely because the journal was reconciled. The note
is retained for audit. Do not use this command as a substitute for inspecting
the live state, and do not rerun Extended+ while any component remains
unverified.

### nftables kernel preflight and backup references

The nftables RU Guard preview and apply now attempt a second, kernel-level
preflight inspired by MTProxyL's `lib/nft.sh` implementation. When
`unshare --net` is available, the generated candidate table is applied with
`nft -f` inside a disposable network namespace. This exercises the real
kernel nftables parser and table/set creation without touching the host
ruleset. If network namespaces are unavailable, the result is explicitly
reported as `SKIPPED`; the mandatory `nft -c` check of the complete live
transactional batch still runs before host mutation. A failure inside an
available test namespace blocks the apply.

The source reviewed was MTProxyL upstream commit
`e497304729727b0f31c1e542c30ab4b2a0de3711`, in particular
`lib/nft.sh:apply_nft_rules()`. MTProxyL generates a temporary script and
tries it in `unshare -n` before replacing its limiter tables. Its live script
then deletes and recreates tables using separate nft commands, so that
replacement pattern is not copied: Server Deployment retains ownership checks,
a single checked batch, pre-apply backup, read-back and compensating rollback.

Each successful Extended+ component journal entry now retains the exact
pre-apply backup path returned by its component. If an apply fails after
creating a recovery backup, the journal records that path with role
`recovery`. The temporary captured CLI output is created with private
permissions and its path is written to the component journal before the
operation starts. It is shown to the operator in the terminal, parsed for the
backup reference and deleted after the journal update. If the process is
interrupted while a component is `IN_PROGRESS`, inspect the recorded
`capture_path` before reconciling the run; the file may contain the component's
final result and recovery-backup reference.

## Scope and operational cautions

**Client Whitelist** updates the five supported Remnawave Subscription Templates (Xray JSON, sing-box, Mihomo, Stash and Clash). It changes templates on the Panel, not one individual user.

**Xray Server RU Guard** changes root routing rules in the selected Config Profile. The generated rules are not scoped to a particular inbound; all traffic using that profile is affected. The operator must select the profile actually active on this VPS's local Node.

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

CI covers profile selection/stage order, source validation, five-template rendering and mocked Panel/nftables apply/rollback behavior. This is not a substitute for live acceptance against a disposable Remnawave Panel and a disposable Ubuntu VPS. Before treating Extended+ as production-ready, verify token scopes against the deployed Panel version, real Template/Profile updates, local Node reload, real IPv4 traffic, nftables persistence after reboot, and the host's IPv6 policy.
