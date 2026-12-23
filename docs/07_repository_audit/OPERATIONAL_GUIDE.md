# Server Deployment — Operational Guide

**Status:** evaluation/development guide for the Integration candidate.  
**Audited code:** feature/mtproxyl-haproxy-nginx-inspector at b64b89dbf2c6aef7646f98dc8784cd0ed06887d9.  
**Production release:** NOT PUBLISHED / NOT APPROVED.  
**Restore Apply:** DISABLED. Component uninstall: DISABLED.

This guide documents commands and flows that exist in the current repository. It does not convert an unverified feature into a supported production procedure.

## 1. Read this before installing

The GitHub default branch is main. The audited Integration candidate is a different branch and the two refs are significantly diverged. The bootstrap defaults to main unless SD_GIT_REF is set. Do not assume that a normal bootstrap installs the Integration candidate described in this guide.

The current candidate is explicitly an unmerged integration candidate, not a tagged release. No clean-host end-to-end VM acceptance has been completed for this exact Integration SHA. The profiles that actually install Remnawave services (Standard, Extended, Extended+ and Cascade Exit/Panel) use the eGamesAPI combined Panel + local Node path; the upstream path warns that this combined topology is not recommended for production. Cascade Entry/A is host preparation only and does not install Panel or Node.

**Recommendation:** use this branch only for development or a disposable-host evaluation. Do not deploy it to a production VPS until a reviewed release ref, supported Panel/Node topology and fresh-VM acceptance are published.

## 2. Supported environment and prerequisites

The installer preflight supports Debian/Ubuntu families. Installation stages require root. The interactive installer and management TUI require a controlling terminal.

Expect to need:

- A clean Debian/Ubuntu host, with a tested supported OS release selected by the release runbook.
- Root/sudo access.
- Internet access for the selected upstream installation and source downloads.
- Git before remote bootstrap can run.
- Docker Engine and the Docker Compose plugin for the eGamesAPI Panel + Node path.
- DNS records and a reviewed port plan for the selected topology.
- An independent provider snapshot and database/volume backup before any existing host is changed.

The System stage installs base packages such as curl, git, jq, openssl, Python 3 and Python YAML support. A read-only check can report missing packages; it does not install them.

The project configuration archive is not a full VPS backup. It does not include Docker volumes, PostgreSQL/Valkey database contents, /etc/letsencrypt, firewall state or the complete VPS disk.

## 3. Obtain and inspect the candidate

The following example is for a disposable evaluation host only. It pins the audited Integration commit after cloning the branch; the branch name itself is mutable.

~~~bash
git clone --filter=blob:none --single-branch \
  --branch feature/mtproxyl-haproxy-nginx-inspector \
  https://github.com/brusvv/server-deployment.git \
  "$HOME/server-deployment"

git -C "$HOME/server-deployment" checkout --detach \
  b64b89dbf2c6aef7646f98dc8784cd0ed06887d9

cd "$HOME/server-deployment"
git rev-parse HEAD
~~~

The final command must print the exact audited SHA above. Do not continue if it prints another commit.

Bootstrap behavior:
- Remote bootstrap uses SD_GIT_REF; default is main.
- An existing checkout must be on the requested branch/ref and clean. Bootstrap refuses to switch a dirty or diverged checkout.
- Updates are fast-forward-only. Bootstrap does not rebase or overwrite local changes.
- For a fresh remote bootstrap, `SD_GIT_REF` may name a branch or tag because the initial path uses `git clone --branch`. For an existing checkout, the bootstrap requires the current local branch name to equal `SD_GIT_REF` and fetches only `refs/heads/$REPO_REF`; tag-based updates therefore are not supported. A raw commit SHA is not supported as `SD_GIT_REF` in either path.
- For an immutable evaluation pin, clone a named branch or release tag, verify the resolved commit, then detach to the reviewed SHA as shown in §3. After detaching, invoke the local checkout directly; do not run the remote-bootstrap update path again. A future release workflow should publish and protect release tags and document the supported update procedure.

## 4. Prepare local configuration

The normal installer loads these files through lib/config.sh:

| File | Purpose |
|---|---|
| config/ports.env | Ports and optional bridge settings |
| config/services.env | Service names, paths, process hints, state and backup directories |
| config/domains.env | Hostnames and routing/SNI names; create locally from the example |

Create the local domain file only if it does not already exist:

~~~bash
cd $HOME/server-deployment
# -n preserves host-specific values when this setup is repeated.
sudo cp -n config/domains.env.example config/domains.env
sudo chmod 0600 config/domains.env
sudoedit config/domains.env
~~~

Set real values for the selected host role. Do not copy VPS B's domain file unchanged to VPS A. Review ports.env and services.env before install. Do not commit .env files, API tokens, passwords, UUIDs, certificates or private keys.

There is also a strict JSON configuration package under lib/configuration/. The current installer path inspected for this audit does not use it as its primary settings source. Editing a JSON settings file is not a substitute for configuring the three shell files consumed by the installer.

## 5. Safe preflight

Run the read-only preflight first:

~~~bash
cd $HOME/server-deployment
sudo bash ./install.sh --check
~~~

The tracked `install.sh` currently has Git mode `100644` (not executable), so invoke it through Bash as shown; do not use `sudo ./install.sh` in a normal checkout.

This is a check-only path. It reads OS, configuration, DNS/domain and port conditions. It does not install packages, run the eGamesAPI installer, register WARP, edit a Remnawave Config Profile or apply nftables rules.

The validation stage is diagnostic by default. It explicitly warns that successful diagnostics are not strict service or runtime acceptance. A strict service check needs an explicit `SD_REQUIRED_SERVICES` list; the project does not infer a complete required service set automatically.

### Read-only post-install profile acceptance

After an installation stage completes, use the separate profile-aware checker:

```bash
sudo bash checks/profile-acceptance.sh --profile remnawave-standard
sudo bash checks/profile-acceptance.sh --profile remnawave-extended
sudo bash checks/profile-acceptance.sh --profile remnawave-extended-plus
sudo bash checks/profile-acceptance.sh --profile remnawave-cascade-entry
sudo bash checks/profile-acceptance.sh --profile remnawave-cascade-exit-panel
```

Run only the command matching the installed profile. It emits JSON with `mode=READ_ONLY_PROFILE_ACCEPTANCE`, per-check status and an overall `PASS` or `NOT_READY`. Exit code 0 means the automated checks implemented for that profile passed; exit code 2 means at least one check failed or remains unverified.

- **Standard** can return `PASS` when its six expected containers, required DB/Redis/Panel health states and configured Panel/Subscription/Node DNS checks all pass.
- **Extended, Extended+ and Cascade Exit/Panel always return `NOT_READY` / exit 2 from this checker.** `checks/profile_acceptance.py` unconditionally inserts `MANUAL_REQUIRED` for the Network Adapter; there is no CLI flag, saved attestation or external evidence input that can clear it after an operator completes the hand-off. Do not use this command's exit status as a way to certify a completed manual hand-off.
- Extended+ additionally checks read-only Routing & Protection prerequisites and the journal. These are local readiness/state evidence, not proof of enforcement or client traffic.
- Cascade Entry checks only the host preparation tools; it intentionally has no Panel/Node runtime.

This is the most useful built-in post-install read-only acceptance command, but it does not test external client traffic, reboot persistence, public ingress cutover, cross-VPS bridge routing or full service recovery.

Resolve all unexpected DNS/port/configuration warnings before proceeding. A clean preflight does not certify Docker, Panel, Node, Xray, HAProxy, firewall or client traffic.

## 6. Interactive installation

On a terminal, with no arguments, install.sh opens the profile menu:

~~~bash
cd $HOME/server-deployment
sudo bash ./install.sh
~~~

Review the selected profile, topology and stage list before confirming. The profile flows are:

| Profile | What the current code does | Important limitation |
|---|---|---|
| Standard | eGamesAPI Remnawave Panel + local Node, then optional API setup and validation | Combined Panel+Node topology; upstream warns against this arrangement for production. |
| Extended | Standard plus optional MTProxyL/HAProxy proxy stack and optional WARP/MASQUE | The Network Adapter stage always records `MANUAL_REQUIRED`. On a clean proxy-stack run, that exit is propagated before the MTProxyL bootstrap installer is invoked; profile summary remains incomplete. |
| Extended+ | Extended plus required API authorization and Routing & Protection | The adapter stage remains `MANUAL_REQUIRED`; the optional clean proxy-stack path is blocked before initial MTProxyL install. Profile acceptance is permanently `NOT_READY`; the three protection applies are separate. |
| Cascade Entry A | Preflight, backup, system preparation and validation | Host preparation only; it does not create the live A→B routing bridge. |
| Cascade Exit B | Combined Panel + local Node, optional API/proxy/WARP | Its adapter stage always records `MANUAL_REQUIRED`; a clean proxy-stack path is blocked before MTProxyL bootstrap. A→B bridge still requires the separate eGamesAPI Server Routing workflow. |

Important proxy-stack limitation: `modules/15-proxy-stack.sh` invokes the Network Adapter before the clean MTProxyL bootstrap. Because the adapter always exits 12, the profile dispatcher records `MANUAL_REQUIRED` and the proxy-stack module stops before running the MTProxyL installer. This is not a resumable “complete the manual step and rerun the same stage” flow: the adapter still exits 12 on the next run. The code only skips that adapter gate when a complete MTProxyL/HAProxy installation footprint already exists, in which case it can resume the later custom-config/SNI bootstrap. The current standard profile path does not provide a persisted manual-acceptance record or a first-time MTProxyL continuation command. Treat first-time Extended/Extended+/Cascade Exit proxy installation as a product limitation requiring separate operator procedure, not as a completed profile stage.

Exit status meanings are significant:
- 0: stage completed.
- 10: optional stage skipped or user declined.
- 11: stage failed.
- 12: manual runtime hand-off is required (MANUAL_REQUIRED).

A manual stage is not a PASS. For the Network Adapter, note that the current stage itself always returns 12, and the profile dispatcher has no persisted hand-off attestation to mark that stage complete. External completion of the Xray/Node changes does not change the recorded stage result; rerunning the same stage returns MANUAL_REQUIRED again. Do not assume that completing the manual instructions allows the profile's initial proxy-stack install to resume.

The supported evaluation path should start with the Standard profile on a disposable host. Add Extended/Extended+ only after the base Panel, Node and listeners are proven. The first-time MTProxyL/HAProxy flow remains a separate product blocker: in normal run mode `modules/15-proxy-stack.sh` defaults `MTPROXYL_INSTALLER_LOCAL` to the repository's reviewed wrapper, validates it, then runs the Network Adapter. That adapter always exits 12, so the clean profile path stops before the MTProxyL installer; leaving the environment variable unset does not skip this gate. A complete pre-existing MTProxyL/HAProxy footprint can bypass the first-install adapter gate and enter the later SNI bootstrap resume path, but that is not a supported first-install profile completion.

## 7. Management commands

With no arguments, manage.sh opens the interactive management TUI:

~~~bash
sudo ./manage.sh
~~~

With arguments, the CLI adapter is read-only. Its actual command set is:

~~~bash
sudo ./manage.sh --help
sudo ./manage.sh status --json
sudo ./manage.sh preflight config
sudo ./manage.sh diagnostics cascade-audit --role A
sudo ./manage.sh diagnostics cascade-audit --role B
sudo ./manage.sh backup list
sudo ./manage.sh remnawave users audit
sudo ./manage.sh routing inspect
sudo ./manage.sh routing inspect --all-inbounds
sudo ./manage.sh routing diagnostics
sudo ./manage.sh routing status --json
sudo ./manage.sh routing sources --json
sudo ./manage.sh routing sources client-whitelist-preview
sudo ./manage.sh routing updates status --json
sudo ./manage.sh routing updates report
sudo ./manage.sh routing protection xray-server-guard inspect --profile-name PROFILE_NAME
sudo ./manage.sh routing protection xray-server-guard preview --profile-name PROFILE_NAME
sudo ./manage.sh routing protection xray-server-guard rollback-preview --profile-name PROFILE_NAME
sudo ./manage.sh routing protection xray-server-guard backups --profile-name PROFILE_NAME
sudo ./manage.sh routing protection xray-server-guard allowlist-status
sudo ./manage.sh routing protection nftables-guard preview
sudo ./manage.sh routing protection client-whitelist status
sudo ./manage.sh routing protection client-whitelist disable-preview
sudo ./manage.sh routing protection client-protection preview
sudo ./manage.sh routing subscriptions inspect-xray-template
sudo ./manage.sh ingress haproxy-bootstrap status
sudo ./manage.sh ingress haproxy-bootstrap status --json
sudo ./manage.sh ingress mtproxyl inspect
sudo ./manage.sh ingress mtproxyl inspect --json
sudo ./manage.sh ingress providers inspect --json
~~~

Replace PROFILE_NAME with the actual Config Profile name. These CLI commands inspect, preview, report or list state. Mutating commands are intentionally not exposed through this initial non-interactive CLI adapter. Use the interactive management TUI for supported write workflows, and read every preview/confirmation before applying.

The status snapshot is partial v1. Its overall status is UNKNOWN by design and its protection section reports readiness, not proof of enforcement. Do not use status --json as a single deployment acceptance gate.

## 8. Remnawave API credentials

The shared API token helper stores the token outside the repository in a private state file under STATE_DIR/remnawave/api.json. The file/directory permissions are restricted. Token scopes are resolved against the installed Panel scope catalogue; the code refuses a wildcard fallback.

The standard profile can skip API setup. Extended+ requires the API stage to succeed before Routing & Protection can run. Configure/reconnect the token from the interactive management menu when prompted.

Live compatibility with the actual installed Panel version and its exact endpoint-scope catalogue has not been accepted on a disposable VM in this audit. If API setup fails, do not bypass the guard by creating a wildcard token.

## 9. Routing and Client Whitelist

The local routing toolchain supports:
- a pinned v2fly/domain-list-community checkout in the source manifest;
- selected DLC tags;
- operator-maintained domain and CIDR lists;
- RU-zone overlap checks;
- local whitelist artifact plus manifest generation;
- source providers and local override validation;
- preview and, from the interactive TUI, guarded Panel Client Whitelist operations;
- optional local source auto-update with pending review and rollback.

Important distinctions:
- A generated artifact is local data; it is not proof that a Panel template has been updated.
- Preview is not Apply.
- Panel Apply is not proof that the Node has loaded the profile or that a user subscription has changed.
- Source auto-update never implicitly enables Client Whitelist, Server Guard or nftables. If Whitelist is already ACTIVE, it may synchronize its Panel templates as a separate step.
- Scheduled RU-zone refresh downloads IPdeny IPv4 and IPVerse IPv6 data and validates format/count/hash; these sources do not currently have signed snapshot metadata in this workflow.

Use the routing menus to preview the resolved sources before enabling a mutation. Large source diffs require review. Keep auto-update disabled until the source provenance and local timer behavior have been accepted on a test host.

## 10. Server protection

Extended+ offers three separate protections:

1. Client Whitelist: Panel subscription template modifications.
2. Xray Server RU Guard: a Remnawave Config Profile update.
3. nftables RU Guard: host-wide IPv4 nftables rules.

Each has preview/apply/read-back and its own backup/recovery behavior. They are not one globally atomic transaction. If a later step fails, inspect the journal and the status of each earlier component before retrying.

nftables Guard is an IPv4 RU Guard. Do not assume it blocks IPv6. The code includes IPv6 source data for other routing/guard purposes, but the nftables Guard implementation is not a dual-stack host firewall.

Do not apply host-wide nftables rules to a remote production VPS without a separate acceptance plan proving SSH management access, intended output/forward policy, current provider firewall behavior, reboot persistence and rollback. Use a disposable VM first.

## 11. HAProxy, MTProxyL and Xray hand-off

The HAProxy stage is an adapter for MTProxyL-managed HAProxy. It is not a standalone HAProxy installation path.

Before enabling the SNI route, the operator must:
- create a dedicated Xray loopback inbound (example default is 127.0.0.1:1443);
- set acceptProxyProtocol on that dedicated inbound only;
- apply the Config Profile to the intended local Node;
- restart/redeploy the Node;
- verify the loopback listener is actually present and the Node remains Online.

The network adapter helper only provides guidance and optional read-only Config Profile inspection. It does not edit the profile or restart the Node. In normal run mode it **always exits with 12 (`MANUAL_REQUIRED`)**, even if the operator has already changed the Config Profile and verified the Node listener externally. A successful GET-only profile inspection does not change that result.

Temporary SNI bootstrap lifecycle has guarded enable/disable, config backup and HAProxy reload/read-back. It does not perform the final public :443 cutover automatically. The public cutover must be treated as a separate operational change with external client tests and rollback. Client-IP preservation is not proven by this guide.

Do not enable acceptProxyProtocol on the original public inbound while direct clients still connect to it. Do not treat the temporary bootstrap listener as the final production ingress.

## 12. Cascade A→B

The A→B bridge is opt-in. The bridge settings wizard:

~~~bash
sudo bash ./install.sh --configure-bridge
~~~

only writes the desired local configuration and saves a backup of config/ports.env. It does not create a live inbound/outbound, routing rule, service user/squad or firewall rule.

The actual live bridge is created through eGamesAPI Server Routing after the adapters and both hosts are prepared. The operator must select the correct Entry/Exit, establish the B-side listener, A-side outbound and routing, restrict the B listener to A's actual source address for TCP and UDP, then test cross-host traffic. Teardown must be coordinated; changing SS_BRIDGE_ENABLED to 0 is not a live teardown operation.

The cascade workflow has not passed a two-host acceptance in this audit. Do not use it as a production automated deployment yet.

## 13. WARP/MASQUE

WARP/MASQUE is optional. Its manager registers a Cloudflare device and changes the selected Remnawave Config Profile through the Panel API, with local journal/backup/read-back logic. The actual Xray routing policy must be selected explicitly; creating an outbound does not by itself direct user traffic through it.

The code checks the minimum Xray version and offers h2/h3 transport options. This audit did not perform Cloudflare registration, Node reload or external egress verification. Use a disposable Panel/Node and test public egress before enabling it for real users.

## 14. Backup, recovery and uninstall

### Project backup

Available operations:

~~~bash
sudo bash ./install.sh backup create
sudo bash ./install.sh backup list
sudo bash ./install.sh backup validate /path/to/archive.tar.gz
~~~

Creation requires interactive confirmation, builds an operation journal, validates the archive, publishes a unique file and verifies its SHA-256 at the final path.

The archive contains configured application/config paths only. It is not a database, Docker volume, certificate, firewall or full VPS backup. Maintain provider snapshots and separate DB/volume backups.

### Restore

~~~bash
sudo bash ./install.sh backup restore /path/to/archive.tar.gz
~~~

This command is intentionally DISABLED. It validates the archive and then exits without changing files. Do not use a manual tar extraction as a substitute for the disabled transactional Restore Apply unless you have a separate, application-specific recovery procedure and independent snapshot.

### Uninstall

- “Remove installed components” is DISABLED and fails closed because current ownership evidence is not sufficient to stop/delete discovered services and paths safely.
- “Remove Server Deployment files only” is a separate self-removal action. It does not stop/remove Remnawave, MTProxyL, HAProxy, Docker containers or volumes. It preserves project backup archives.
- Do not interpret self-removal as a complete server uninstall.

## 15. Updates and troubleshooting

Bootstrap updates only the explicitly selected ref and only by fast-forward. It refuses to overwrite a dirty checkout or automatically resolve a diverged branch. There is no approved production release channel at the time of this guide.

Useful read-only checks:
- sudo bash ./install.sh --check
- sudo ./manage.sh status --json
- sudo ./manage.sh ingress haproxy-bootstrap status
- sudo ./manage.sh ingress mtproxyl inspect
- sudo ./manage.sh routing status --json
- sudo ./manage.sh routing updates status --json
- sudo ./manage.sh diagnostics cascade-audit --role A or B

Interpret results carefully:
- “Diagnostic checks completed” is not service acceptance.
- “Config Profile settings passed” is a read-only settings check, not proof the Node loaded the profile.
- “Preview passed” is not Apply.
- “Apply returned success” requires a separate status/read-back of the target system.
- “Backup VALID” is structural archive validation, not restore compatibility.
- “UNKNOWN” in the overview means the inspector could not assert that component's health; do not treat it as healthy.

On failure, preserve logs and private state/journal files. Do not delete recovery markers or retry a mutation repeatedly when status is RECOVERY_REQUIRED, DRIFT or UNKNOWN. Inspect the component-specific backup and recovery report first.

## 16. Production-readiness gate

Do not deploy this Integration candidate to a new production VPS until:

- a tagged/immutable release ref exists and bootstrap uses it by default;
- the Panel/Node topology is settled and production-supported;
- a fresh Ubuntu Server 24.04 disposable VM passes the exact release path;
- expected containers, Panel API, Node, systemd services and listener ownership pass read-back;
- selected Client Whitelist, Xray, nftables, WARP and HAProxy operations pass their own live acceptance;
- public ingress cutover and client IP preservation are verified from an external client;
- provider snapshot and DB/volume backup exist;
- all P0/P1 findings and required independent security reviews are complete.

Until then, use the code for read-only inspection, development and controlled disposable-host evaluation only.
