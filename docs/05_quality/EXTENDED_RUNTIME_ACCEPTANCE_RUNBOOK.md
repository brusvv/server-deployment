# Extended Runtime Acceptance — Ubuntu Server 24.04

**Current status: NOT_RUN.** No genuine disposable Ubuntu 24.04 VM, SSH connection or provider control plane was available. This runbook is an execution contract, not evidence that installation has occurred.

**Repository:** brusvv/server-deployment  
**Acceptance SHA:** c196b6119fec66c3295feeba8dcdd7b561e0d660  
**Product code SHA (Canonical base):** 7d7437e125b1a4237ce8324de2dbc156eaa5c531  
**PR #73:** merged at 8c9319acabff7b618c28b774bd93c25a170fbcd8; this merge commit is an ancestor of the acceptance SHA.  
**Scope:** first install of remnawave-extended and temporary MTProxyL/HAProxy SNI bootstrap. Final public TCP/443 cutover and shared-WEB release are out of scope.

## 1. Target topology and safety boundary

Expected bootstrap path:

    Test VLESS/REALITY client
      -> temporary HAProxy SNI frontend, TCP/24444
      -> matching Remnawave SNI -> 127.0.0.1:1443 -> dedicated Xray inbound in remnanode
      -> non-matching SNI/default -> 127.0.0.1:24443 -> Telemt

Do not conflate the ports:
- 24443 is the direct MTProto/Telemt bootstrap listener.
- 24444 is the temporary SNI/HAProxy frontend.
- 1443 is a loopback-only Xray backend and must never be published externally.
- Public 443 remains owned by the original Xray inbound throughout this acceptance.
- WEB remains disabled. There is no public 443 handover or Host migration in this test.

A running systemd unit, open port, valid JSON, successful HAProxy syntax check or PROXY preamble smoke test is not end-to-end traffic evidence.

### VM prerequisites

Provision a real disposable VM; this runner does not create cloud instances.

- Fresh Ubuntu Server 24.04 LTS; record image ID, VM ID and /etc/os-release.
- Use amd64/x86_64 for the first run unless every exact dependency is verified for another architecture.
- Dedicated temporary public IPv4 and test-only DNS. Use IPv6 only when explicitly included in the test.
- Separate test Panel/Node context, test user and test client. No production credentials, Panel, Node, Host, subscription, UUID, token, key, IP or DNS names.
- Provider console independent of SSH and a pre-install snapshot. Verify that restoration works before starting.
- SSH ingress restricted to the test operator IP. Keep the provider console open during service/firewall tests.
- Confirm VM resources against the selected Panel/Node/container releases; do not assume an unverified minimum.

Do not start if image, isolation, snapshot restore, console, SSH recovery or separation from production cannot be demonstrated.

## 2. Pin the code

Do not install from floating main or a convenience command that follows main. Fetch and detach at exactly:

    c196b6119fec66c3295feeba8dcdd7b561e0d660

Example:

    sudo install -d -m 0755 /opt
    sudo git clone --filter=blob:none https://github.com/brusvv/server-deployment.git /opt/server-deployment
    sudo git -C /opt/server-deployment fetch origin c196b6119fec66c3295feeba8dcdd7b561e0d660
    sudo git -C /opt/server-deployment checkout --detach c196b6119fec66c3295feeba8dcdd7b561e0d660
    test "$(sudo git -C /opt/server-deployment rev-parse HEAD)" = "c196b6119fec66c3295feeba8dcdd7b561e0d660"
    test -z "$(sudo git -C /opt/server-deployment status --porcelain)"

Record the exact commit and checkout path. Do not pull or switch branches during a run. A code fix requires a new SHA and a new clean-snapshot run.

## 3. Evidence runner

The companion script scripts/extended-runtime-evidence.sh is read-only with respect to the deployment. It collects OS/kernel/architecture, resources, routes/DNS, TCP/UDP/Unix sockets, package versions, Git identity/status, systemd units, container states/images/network/mount metadata, dependency-lock filenames, profile acceptance output, UFW/nftables state, Xray/HAProxy version and syntax, plus selected config-file metadata and hashes.

Run before mutation and after each meaningful stage:

    sudo bash /opt/server-deployment/scripts/extended-runtime-evidence.sh --phase baseline --project-dir /opt/server-deployment

Use phases baseline, post-install, post-node, post-sni, post-reboot, post-repeat, post-fault and rollback. The tool refuses to overwrite an existing output directory. It writes a new root-owned directory (0700) and evidence files (0600). It never collects secret file contents, Compose .env values, Docker environment variables, API tokens, passwords, user UUIDs or private keys.

Evidence may still reveal hostnames, IPs, listener owners, mount paths and firewall rules. Keep the original bundle private; redact before sharing and verify SHA256SUMS after transfer.

## 4. Stages A–J

Every stage requires its own timestamp, command/UI scenario, exit code, expected/observed result, evidence directory, SSH/console result, rollback outcome and SHA256SUMS verification. Use only PASS, FAIL, BLOCKED, NOT_RUN or DEFERRED.

### A — Clean Install

1. Record VM/image/architecture/snapshot IDs and verify provider restore.
2. Run the baseline evidence collector. Verify the VM is clean: no prior Panel/Node directories, relevant Docker containers/volumes, matching units or unrelated listeners other than known base services and SSH.
3. Prepare five distinct operator-owned test names via the supported domain wizard: Panel, subscription page, Node Selfsteal, Selfmask and WEB. Point each required test A record to this Droplet's public IPv4 and verify it resolves to that exact address. Do not hand-edit domains.env to bypass the wizard.
4. Choose the eGamesAPI certificate method deliberately. Prefer DNS-01 using a narrowly scoped test-zone API token (Cloudflare/Gcore/Bunny) and never reuse a production token. If HTTP-01 is selected, first verify snapshot, provider console and SSH, then temporarily allow Cloud Firewall TCP/80 from 0.0.0.0/0 for issuance only; remove the rule immediately when the eGamesAPI certificate step completes. The provisioner never opens port 80.
5. Launch the interactive installer: sudo bash installer/main.sh. Choose the Extended profile; do not select Extended+ or Cascade.
6. Confirm the displayed profile/stage list and complete the domain wizard. Acknowledge the combined Panel + Node limitation when eGamesAPI asks.
7. Use only disposable test credentials. Do not wrap the eGamesAPI interactive output in tee or shell tracing: the upstream completion screen can display admin credentials, and the installer deliberately keeps that output on the controlling TTY.
8. Record safe stage milestones/exit codes, without copying credentials. Run post-install evidence collection.
9. Verify SSH and provider-console access, public 443 ownership, firewall state and absence of unexpected public listeners. The pinned eGamesAPI installer enables host UFW, adds the detected SSH port and local TCP/443, then enables UFW; verify those rules/read-back. The outer Cloud Firewall remains SSH-only and blocks public :443 until a separate operator-only rule is added. Do not disable UFW blindly or bypass the provider firewall.

A PASS requires the exact pinned SHA, a genuinely clean Ubuntu 24.04 host, the expected install flow without manual file edits, evidence for installed components and dependency read-back, and verified recovery. A “mandatory stages complete” banner does not make an outstanding manual handoff PASS.

### B — Network Adapter hand-off

The adapter deliberately does not mutate Config Profile, Node, Host or subscription objects. It prints a manual hand-off and returns MANUAL_REQUIRED when required. The Panel UI for the combined topology is served through the existing Xray/Nginx path on TCP/443. After Stage A, re-verify provider console and SSH, then grant the operator browser access only from the operator IPv4 /32:

    export OPERATOR_CIDR="YOUR_PUBLIC_IPV4/32"
    doctl compute firewall add-rules "$FIREWALL_ID" --inbound-rules "protocol:tcp,ports:443,address:$OPERATOR_CIDR"
    doctl compute firewall get "$FIREWALL_ID"

This is an operator-only temporary exception; it does not transfer or reload the :443 listener. Validate the following in the test Panel:

- Add a dedicated VLESS/TCP/REALITY inbound bound to 127.0.0.1:1443.
- Set acceptProxyProtocol=true only on that inbound; keep the existing public 443 inbound unchanged and without PROXY acceptance.
- Enable the inbound on the intended test Node, include it in the intended test Internal Squad(s), apply/redeploy the Node through the Panel and confirm Node Online.
- Do not expose 1443 in a public Host or subscription.
- Keep XRAY_SEND_PROXY=0 and XRAY_ACCEPT_PROXY_PROTOCOL_CONFIRMED=0 until the SNI lifecycle manager performs its typed READY transaction.
- Confirm the manual hand-off is not represented as a runtime PASS. MTProxyL may proceed independently while SNI remains OFF.

After Panel/Node UI changes and independent read-back in Stage D, close the operator-only :443 rule:

    doctl compute firewall remove-rules "$FIREWALL_ID" --inbound-rules "protocol:tcp,ports:443,address:$OPERATOR_CIDR"
    doctl compute firewall get "$FIREWALL_ID"

If read-only Panel inspection is unavailable, perform the UI check and retain redacted evidence. A live process/listener read-back is still mandatory.

### C — MTProxyL bootstrap

1. Accept only the reviewed repository wrapper scripts/mtproxyl-bootstrap-wrapper.sh. Verify Bash syntax.
2. During release selection, record the chosen version/tag, immutable upstream commit, installer blob identity and archive SHA-256. Stop if release/checksum/source admission fails; do not execute an unreviewed upstream script.
3. Confirm the local TCP/80 and selected MTProto bootstrap port (default 24443) are free. Do not stop a process that already owns them. Verify the SELFMask A record resolves to this VM's exact public IPv4.
4. The reviewed wrapper installs Selfmask with a Let's Encrypt certificate path. If the selected release uses HTTP-01, first verify the baseline snapshot, provider console and SSH from the operator /32. Then add only a temporary Cloud Firewall TCP/80 rule for the certificate validation window:
   
       doctl compute firewall add-rules "$FIREWALL_ID" --inbound-rules "protocol:tcp,ports:80,address:0.0.0.0/0"
   
   Do not add TCP/443, 24443 or 24444 at this stage. If certificate validation uses another challenge mode, follow the exact pinned release output and do not open port 80 speculatively.
5. Keep WEB disabled and run the reviewed interactive installation. Record UFW/nftables before and after. The wrapper warns that the upstream Selfmask Let's Encrypt path may add local UFW ALLOW rules for TCP/80 and TCP/443 when UFW is active; the wrapper itself states it does not change UFW. The provider Cloud Firewall remains the external gate and must continue to deny :443. If UFW becomes active unexpectedly, SSH is no longer allowed, or unreviewed rules appear, stop and use the provider console/snapshot recovery.
6. Remove the temporary provider TCP/80 rule immediately after certificate issuance, and verify it is absent:

       doctl compute firewall remove-rules "$FIREWALL_ID" --inbound-rules "protocol:tcp,ports:80,address:0.0.0.0/0"
       doctl compute firewall get "$FIREWALL_ID"
   
7. Verify the MTProxyL CLI/settings, bundled HAProxy binary/config, exact systemd unit, process and listener owner. Verify Telemt owns the direct 24443 listener (expected process hint is logwatchd; record the actual process identity).
8. Verify mtproxyl-haproxy.service uses the configured binary and active config. Public :443, :24443 and :24444 must still be denied by the Cloud Firewall.

A Telemt listener on 24443 is not proof that the SNI frontend on 24444 is active.

### D — Xray and Node

1. In the Config Profile actually assigned to the test Node, add/enable the dedicated loopback inbound as described in Stage B. Keep the existing public inbound in place during bootstrap.
2. Apply/redeploy the test Node through the supported Panel workflow. Confirm Node Online.
3. Verify with ss that 127.0.0.1:1443 is listening and record exact PID/process ownership. For the current eGamesAPI host-network Node layout, the Xray process hint is rw-core; correlate it with the remnanode container.
4. Verify public 443 remains owned by the original Xray inbound and 1443 is not externally reachable.
5. Record the version of the running Xray binary, not just a downloaded archive or config file.

remnanode being running is insufficient. Xray is supervised inside that container; do not assume a host xray.service exists.

### E — HAProxy preflight and candidate

- Verify the live paths: /opt/mtproxyl/haproxy-custom.cfg, /opt/mtproxyl-haproxy/sbin/haproxy and mtproxyl-haproxy.service.
- Inspect the intended routing: allowlisted Remnawave SNI to 127.0.0.1:1443; default/fallback to 127.0.0.1:24443.
- Validate the exact installed HAProxy binary against the active config: sudo /opt/mtproxyl-haproxy/sbin/haproxy -c -f /opt/mtproxyl/haproxy-custom.cfg.
- Read back systemd unit identity, ExecStart, config path, bind address and listener ownership.
- Confirm 24444 is not activated early, does not overlap another listener and is restricted to the test client at the provider/host firewall.
- Preserve the config diff and hashes.

Do not invoke --check --stage haproxy-bootstrap as an independent workaround before Stage F. That stage requires paired PROXY flags that must be set by the lifecycle manager. The SNI candidate preflight belongs to the manager transaction after typed READY; do not pre-set flags to make a standalone stage pass.

### F — SNI READY and activation

1. Confirm the dedicated Xray listener is live, loopback-only and owned by the expected process; confirm the test Node has loaded the Config Profile.
2. Confirm both PROXY guard flags are still 0 before the manager transaction. Do not edit them manually.
3. Resume through Manage server → Network Services → Remnawave SNI ingress, or the supported resume command sudo ./install.sh --run --stage proxy-stack.
4. Read-only manager status may be inspected with:

    sudo python3 lib/haproxy_bootstrap_manager.py --services-env config/services.env --config /opt/mtproxyl/haproxy-custom.cfg --service mtproxyl-haproxy.service status --json

5. Type READY only after independently reading back Panel/profile/listener facts. Let the manager exclusively back up/change flags, preflight the candidate, apply the managed block, reload HAProxy, post-verify and roll back on failure.
6. Read status again. ACTIVE is acceptable only with a valid managed block, service/unit identity, correct listener ownership, both PROXY flags and live Xray loopback evidence.
7. Keep WEB disabled and public 443 untouched; source-restrict 24444.

READY is an operator attestation, not automatic Panel API verification. Do not edit marker files, force ACTIVE, bypass preflight or set PROXY flags by hand. Without required Panel/Node proof, leave SNI OFF and report BLOCKED.

### G — Real client traffic

Use a dedicated disposable test user/client and test-only Host/Config Profile. Do not place client secrets in evidence. Set TEST_CLIENT_CIDR to the test client's single IPv4 address with /32. After provider console, snapshot restore and SSH have been re-verified, open only the two test client ports:

    export TEST_CLIENT_CIDR="TEST_CLIENT_IPV4/32"
    doctl compute firewall add-rules "$FIREWALL_ID" --inbound-rules "protocol:tcp,ports:24443,address:$TEST_CLIENT_CIDR protocol:tcp,ports:24444,address:$TEST_CLIENT_CIDR"
    doctl compute firewall get "$FIREWALL_ID"

1. VLESS/REALITY through SNI/HAProxy: connect to test VM TCP/24444 with a configured Remnawave SNI name; make an actual application-layer request to a controlled destination. Correlate client success with receiver-side logs/counters and destination response. TCP connect, TLS hello or PROXY preamble alone is not PASS.
2. Direct MTProto: connect to Telemt TCP/24443 and complete a real test-client session.
3. MTProto fallback through SNI: use a non-Remnawave SNI on TCP/24444; verify HAProxy forwards to 127.0.0.1:24443 and complete a real test-client session.
4. Confirm no client bypass to 1443, no internal port exposure and public 443 remains Xray.
5. Immediately close the temporary rules and verify read-back:

       doctl compute firewall remove-rules "$FIREWALL_ID" --inbound-rules "protocol:tcp,ports:24443,address:$TEST_CLIENT_CIDR protocol:tcp,ports:24444,address:$TEST_CLIENT_CIDR"
       doctl compute firewall get "$FIREWALL_ID"

6. Preserve client-side success and server-side correlation (time window, receiver evidence and destination response), with UUIDs, passwords, keys, tokens and subscription URLs redacted.

### H — Restart and reboot

Before this stage, Stage G has removed its client ingress rules and Stage D has removed the operator-only Panel rule. Re-open only the rules needed for this stage after verifying provider console access, snapshot availability and SSH:

    doctl compute firewall add-rules "$FIREWALL_ID" --inbound-rules "protocol:tcp,ports:443,address:$OPERATOR_CIDR protocol:tcp,ports:24443,address:$TEST_CLIENT_CIDR protocol:tcp,ports:24444,address:$TEST_CLIENT_CIDR"
    doctl compute firewall get "$FIREWALL_ID"

- Restart MTProxyL only through its supported CLI/lifecycle action; verify process, unit, 24443 and actual test traffic.
- Restart HAProxy through mtproxyl-haproxy.service; verify config, PID ownership, 24444 and real traffic.
- Restart/redeploy Node/Xray through the supported Remnawave workflow. Verify 1443, public 443, process identity, manager status and client traffic.
- Reboot the VM. Verify SSH/console, containers, Node Online, Xray, Telemt, HAProxy, listener ownership, SNI state and VLESS/REALITY, direct MTProto and SNI fallback client traffic.
- Restore an ACTIVE checkpoint while making the Xray listener unavailable through a supported test-Panel/Node stop path. Verify resume refuses to trust stale ACTIVE and does not restart MTProxyL against a missing/wrong listener. Recover through the Panel/Node workflow, not a marker edit.
- After all post-reboot client and Panel checks, remove all temporary ingress and confirm SSH is the only inbound rule:

      doctl compute firewall remove-rules "$FIREWALL_ID" --inbound-rules "protocol:tcp,ports:443,address:$OPERATOR_CIDR protocol:tcp,ports:24443,address:$TEST_CLIENT_CIDR protocol:tcp,ports:24444,address:$TEST_CLIENT_CIDR"
      doctl compute firewall get "$FIREWALL_ID"

### I — Repeat install / recovery

The current source treats eGamesAPI as fresh-install-only. lib/egamesapi-install-state.sh checks existing Panel/Node paths, containers and volumes, then returns RECOVERY_REQUIRED (exit 20); automatic resume is not implemented.

Use a separate clone restored from a verified completed snapshot:
1. Capture pre-rerun state/hashes/containers/listeners/SSH.
2. Run the full Extended TUI rerun once on that disposable clone. Record which earlier stages run before the eGamesAPI guard, exit code and every resulting change.
3. On a second restored clone, run sudo ./install.sh --run --stage remnawave and verify the guard returns RECOVERY_REQUIRED without mutation.
4. Restore the original snapshot and compare with the baseline.

Do not choose upstream destructive Reinstall. Do not claim repeat installation is supported merely because the eGamesAPI stage fails closed: the TUI runs preflight/backup/system stages before remnawave, so their effects need runtime observation. Until tested and recovery documented, repeat-install behavior remains an MUP blocker.

### J — Controlled failure and recovery

Run one fault per fresh clone/snapshot; record expected/observed status, exit code, persistent state, SSH/console, rollback and retest.

| Fault | Safe boundary | Required result |
|---|---|---|
| Xray listener absent | Test-only Node profile stop/redeploy or snapshot without inbound | MANUAL_REQUIRED / NOT_READY; no SNI apply/resume |
| Xray process dies | Stop only test Xray/Node through owning supervisor/Panel action | Stale ACTIVE rejected; no MTProxyL resume; SSH unaffected |
| HAProxy preflight fails | Invalid candidate in isolated clone | Active config/service unchanged; SNI not active |
| HAProxy apply fails | Controlled manager apply failure on snapshot clone | Prior config/flags restored; explicit rollback-required state if rollback fails |
| Unexpected owner of 127.0.0.1:1443 | Stop test Node; bind a temporary loopback-only test process | Owner mismatch blocks READY/apply; no public bind |
| Stale marker | Restore old marker/state from snapshot while live evidence is newer; do not edit marker manually | Read-back mismatch blocks ACTIVE |
| Orphaned PROXY flag | Only via a purpose-built interruption hook preserving manager transaction semantics | Inconsistent flags block activation/resume |
| Listener changes after reboot | Reboot clone with test Node/inbound absent or changed | Exact live owner/listener revalidated; manager fails closed |

If no safe supported injection exists (especially orphan-flag and post-write/pre-rollback windows), report DEFERRED and name the missing injector. Never manufacture PASS by editing flags or markers manually. Prove snapshot rollback after each fault; confirm SSH and provider console remain reachable.

## 5. Rollback boundary

- Keep 1443 loopback-only.
- Keep 24444 restricted to the test client; never open to Anywhere.
- Do not modify global UFW/nftables policy. Any narrow temporary source rule must have before/after evidence and an explicit rollback.
- Keep public 443 on Xray; no Host reassignment or WEB enable in this run.
- Use the lifecycle manager's supported disable/rollback. Do not hand-edit active HAProxy config, markers or flags.
- Validate restored HAProxy config before reload. Verify 24444 released, 24443 Telemt and 443 Xray still work, and both test paths recover.
- Restore provider snapshot and repeat a baseline smoke test. Snapshot ID alone is not recovery proof.

Stop and restore the last known-good snapshot if SSH, console, expected listener ownership, rollback or test traffic cannot be verified.

## 6. Remnawave topology decision

The current remnawave-extended profile invokes pinned eGamesAPI commit 93e6631aae5f7bff28eadfc45faab43150cc22c6 and selects combined Panel + local Node. The pinned eGamesAPI README labels the repository an educational example and explicitly says it is not for production. The Server Deployment installer also warns that combined Panel + Node is not recommended for production. Current Remnawave Quick Start permits Node on the same host (not recommended) or on a separate host; eGamesAPI documents panel-only and node-only modes. But the current Extended profile does not orchestrate a separated Panel-only + Node-only pair, test their API/Node connectivity, or prove split topology end-to-end.

A successful disposable combined-mode test would prove only that test topology, not production support. Production MUP remains blocked until a supported separated Panel/Node layout is implemented or expressly accepted, then verified with Panel API, Node secret/connection, assigned Config Profile, inbound read-back, restart/heartbeat and real client traffic. Do not substitute topologies silently.

## 7. Stage evidence template

For each A–J stage, retain this record privately:

    Stage: A–J
    Status: PASS | FAIL | BLOCKED | NOT_RUN | DEFERRED
    Repository SHA: c196b6119fec66c3295feeba8dcdd7b561e0d660
    VM image / instance ID:
    Architecture:
    Snapshot ID:
    UTC start / end:
    Command or exact UI scenario:
    Exit code:
    Expected / observed result:
    SSH / provider console:
    Evidence directory:
    SHA256SUMS verified:
    Rollback result:
    Redactions completed:
    Notes / blocker:

Only actual VM evidence can move a stage out of NOT_RUN. CI/source inspection remains separate.

## 8. Current result — 2026-12-24

| Stage | Status | Evidence / blocker |
|---|---|---|
| A — Clean Install | NOT_RUN | No Ubuntu 24.04 disposable VM; installer not invoked. |
| B — Network Adapter | NOT_RUN | Source defines MANUAL_REQUIRED and no Panel mutation; no runtime Panel/Node/listener read-back. |
| C — MTProxyL | NOT_RUN | Wrapper/release admission inspected; no release selected or runtime listener observed. |
| D — Xray | NOT_RUN | No test Panel/Node, Xray process or loopback listener observed. |
| E — HAProxy | NOT_RUN | No live binary/config/unit or syntax/listener check on Ubuntu 24.04. |
| F — SNI activation | NOT_RUN | Typed READY, managed apply/read-back and rollback not performed. |
| G — Client traffic | NOT_RUN | No live endpoint, test client or receiver-side correlation. |
| H — Restart/reboot | NOT_RUN | No VM/services under test. |
| I — Repeat install | NOT_RUN | Guard behavior reviewed in source; complete TUI rerun and earlier-stage effects untested. |
| J — Fault/recovery | NOT_RUN | No VM, snapshot, fault injection or recovery run. Unsupported injection rows must remain DEFERRED. |

The evidence collector passed bash syntax check, help output and invalid-phase rejection in a Debian 13 execution sandbox. This does not constitute Ubuntu 24.04 runtime evidence.

## 9. MUP verdict

**MUP_NOT_READY.** No clean Ubuntu 24.04 install or real client traffic has been demonstrated. Restart/reboot, repeat-install behavior, controlled failure and recovery remain untested. The only implemented Extended path selects combined Panel + local Node from an upstream that explicitly warns it is not for production. The eGamesAPI guard is fresh-install-only and automatic resume is not implemented.

**Single next action:** provision one genuinely disposable Ubuntu Server 24.04 VM with provider console, verified snapshot restore, test-only domains and isolated test credentials; execute Stage A on the exact SHA above and preserve baseline/post-install evidence.

## 10. Resource profile and provisioning

The exact code checkout used for this acceptance is c196b6119fec66c3295feeba8dcdd7b561e0d660. It contains the read-only evidence collector and provisioning script.

- Provisioning procedure: docs/05_quality/DIGITALOCEAN_RUNTIME_VM_PROVISIONING.md
- DigitalOcean provisioner: scripts/provision-runtime-acceptance-do.sh
- Plan-only check: bash scripts/provision-runtime-acceptance-do.sh --plan
- Execution is a separate, explicit action: --execute, dedicated public/private ed25519 test key, operator IPv4 /32, provider console confirmation, and typed CREATE confirmation.

Minimum test floor: 2 vCPU / 4 GB RAM / 40 GB SSD. Recommended combined-mode test host: 4 vCPU / 8 GB RAM / 160 GB SSD. The recommendation leaves headroom for Panel, Node/Xray, PostgreSQL, Valkey, subscription page, Docker, MTProxyL/Telemt and HAProxy. A 4 GB machine is not a robust full-stack test profile.

The provisioner creates a Cloud Firewall before the Droplet and attaches it by tag. Only TCP/22 from one operator /32 is inbound. It does not open 80, 443, 24443 or 24444, does not install project packages, and does not apply UFW/nftables rules. It creates a baseline snapshot before the Server Deployment installer runs.

## 11. Stage execution reference — exact project commands

All commands below are run from the pinned project checkout as root (usually via sudo). Capture evidence before and after each meaningful step with scripts/extended-runtime-evidence.sh. Record the command's real exit code. The exit code is not a PASS unless the stated runtime evidence is also present.

| Stage | Prerequisites and exact command / action | Expected result and exit | Evidence and rollback |
|---|---|---|---|
| A — Clean Install | Fresh snapshot restored to a clean Ubuntu 24.04 amd64 host. Run sudo bash scripts/extended-runtime-evidence.sh --phase baseline --project-dir /opt/server-deployment; then sudo bash installer/main.sh, choose Extended, complete the domain wizard and confirm the combined eGamesAPI setup. | TUI completes mandatory stages; optional Proxy Stack can return MANUAL_REQUIRED while SNI remains OFF. A 0 from the TUI alone is not acceptance PASS. | Save baseline/post-install evidence, child-stage results, install log without TTY secrets, SSH/console, container health, RepoDigest read-back and all listeners. Roll back to the baseline snapshot if install fails or SSH/console is lost. |
| B — Network Adapter | Run sudo bash ./install.sh --run --stage adapter. This module may open read-only Config Profile inspection if its API token is configured; it never mutates the profile or Node. | Before the dedicated inbound is created, exit 12 is the intended MANUAL_REQUIRED hand-off. Do not convert it to PASS. | Save the hand-off text and redacted Panel evidence. Add only the dedicated 127.0.0.1:1443 inbound, enable it for the intended Node/squad, apply via Panel, then verify the real listener and process. Never publish 1443. |
| C — MTProxyL bootstrap | On the disposable VM only, run sudo bash ./install.sh --run --stage proxy-stack. This invokes the manual adapter hand-off first, then the reviewed local MTProxyL wrapper. Confirm the installer and select an admitted stable release. Keep WEB disabled. | Exit 12 can be the expected result when MTProxyL bootstrap is installed but Xray loopback is not yet live; SNI must stay OFF. Exit 0 means the managed state completed its own gates; 10 is optional skip; 11 is failure/not-ready. | Record selected version/tag, immutable upstream commit, installer blob identity, archive SHA-256, MTProxyL CLI/settings, HAProxy binary/config/unit, Telemt process and TCP/24443 owner. Restore snapshot if partial installation or unknown listener ownership remains. |
| D — Xray / Node | There is no project command that edits the Config Profile. Use the test Panel UI to add the dedicated loopback inbound with acceptProxyProtocol=true on that inbound only, enable it for the test Node, apply/redeploy the Node. Verify with sudo ss -H -lntp '( sport = :1443 )' and sudo docker exec remnanode xray version. | No shell exit code for the Panel operation. Panel must show Node Online; 127.0.0.1:1443 must be owned by the expected Xray process (rw-core). | Save redacted before/after profile evidence, Node status, process/PID, listener output and Xray version. Keep public :443 on the original Xray inbound. Use Panel rollback or restore snapshot if listener ownership/config is wrong. |
| E — HAProxy preflight | After C created the MTProxyL files, run sudo /opt/mtproxyl-haproxy/sbin/haproxy -c -f /opt/mtproxyl/haproxy-custom.cfg; inspect sudo systemctl show mtproxyl-haproxy.service -p LoadState -p ActiveState -p SubState -p MainPID and sudo ss -H -lntp '( sport = :24444 )'. | Syntax check exit 0 means the active file parses; it is not an end-to-end pass. A non-zero exit is FAIL for the syntax check and SNI must remain OFF. | Save exact binary version, config SHA-256/diff, unit state, bind/listener ownership. Do not call standalone --stage haproxy-bootstrap to bypass the manager. Do not reload or change public :443 here. |
| F — SNI READY / activation | Confirm the live 127.0.0.1:1443 owner and the exact Panel inbound read-back. Then run sudo bash ./install.sh --run --stage proxy-stack and answer READY only after reviewing the attestation. Read state with sudo python3 lib/haproxy_bootstrap_manager.py --services-env config/services.env --config /opt/mtproxyl/haproxy-custom.cfg --service mtproxyl-haproxy.service status --json. | Exit 0 plus manager state ACTIVE and all status booleans/read-backs is required for activation PASS. Exit 12 means missing/wrong Xray listener or manual hand-off; exit 11 means failed preflight/apply/read-back. | Save before/after services.env hashes, backup path, manager JSON, HAProxy config/read-back, service identity and listener owner. Use manager disable/rollback or restore the known-good snapshot. Never set flags/markers manually. |
| G — Real client traffic | Use a separate test client and test user. First add a time-bounded Cloud Firewall TCP/24443 rule from the test client IP for direct MTProto; then TCP/24444 from the test client IP for the SNI path. These rules are manual and out of scope of the initial provisioner. Test VLESS/REALITY with Remnawave SNI through :24444, direct MTProto through :24443 and non-matching SNI fallback through :24444. | No generic project shell command exists for application traffic. PASS requires an actual successful client session, application-layer request/response, and matching server-side receiver evidence. TCP connect or PROXY preamble alone is not PASS. | Record client result/time window, server-side logs/counters and destination response with client IDs/UUIDs/keys/subscription URLs redacted. Remove the temporary ingress rules afterward. Restore snapshot if paths or SSH become unreliable. |
| H — Restart / reboot | HAProxy: sudo systemctl restart mtproxyl-haproxy.service, then sudo systemctl is-active mtproxyl-haproxy.service. Node/Xray: restart/redeploy through the test Panel UI. Reboot: sudo systemctl reboot; reconnect using SSH and re-run the evidence collector. | HAProxy restart command should exit 0 and service should be active. Reboot disconnect is expected; success is determined after SSH returns and services/listeners/traffic are rechecked. | Verify Telemt, HAProxy, Xray process and exact listener owners; manager state; real client traffic before and after reboot. The project manager invokes MTProxyL mtproxyl.sh start; it does not define a universal restart subcommand. Do not invent one—verify the installed MTProxyL release's own supported stop/start action before testing it. |
| I — Repeat install / recovery | On a separate clone restored from the completed snapshot, run sudo bash ./install.sh --run --stage remnawave; for the full interactive TUI rerun use sudo bash installer/main.sh only on another restored clone. | Existing Panel/Node paths/containers/volumes should make the Remnawave stage return exit 20 RECOVERY_REQUIRED without replaying eGamesAPI. This is safe refusal, not supported automatic repeat install. | Compare pre/post hashes, containers, volumes, listeners, system services and SSH. Earlier TUI preflight/backup/system stages run before the eGamesAPI guard and must be observed. Restore the original snapshot; do not select destructive upstream Reinstall. |
| J — Controlled failure / recovery | Use a fresh clone per fault. For missing Xray listener, disable only the test inbound in Panel/redeploy Node, then run sudo bash ./install.sh --run --stage proxy-stack and inspect manager status. Candidate syntax failures can be tested against a separate candidate file with the exact HAProxy binary. | Missing/wrong Xray loopback should remain MANUAL_REQUIRED/NOT_READY (normally exit 12) and must not resume stale ACTIVE. HAProxy apply-failure, orphan-flag and interruption-window injections are DEFERRED unless a supported deterministic injector exists. | For each fault save expected/actual status, exit, service/listener owners, SSH, rollback and retest. Never hand-edit markers or PROXY flags to manufacture a fault. Restore the clone's snapshot after each case. |

## 12. Topology decision and limits

The current Extended profile invokes the pinned eGamesAPI combined Panel + Node flow. That flow is not production-supported by the upstream project: its README labels itself educational/not for production and warns against relying on it in production. Remnawave documents Panel and Node as separate components; its Node installation page says Panel does not include Xray-core and the Node is installed on a separate server. The minimum split deployment sequence is:

1. Panel host: select the upstream Panel-only installation mode; do not install a local Node there.
2. Node host: select Node-only installation mode, provide the Node secret exported from Panel, and verify Panel↔Node connection/heartbeat.
3. In the Panel UI, assign the intended Config Profile and enable the dedicated loopback inbound on the separate Node.
4. Run the Server Deployment proxy bootstrap/lifecycle on the Node host, not on the Panel host, and verify real traffic end-to-end.

The current remnawave-extended profile does not orchestrate this two-host flow. Do not call a successful combined-mode runtime rehearsal production MUP. A split topology acceptance requires a separately scoped two-host run and role-aware installer orchestration; this is a concrete release gate, not a reason for broad unrelated refactoring.

## 13. Runtime and topology sources

- Remnawave hardware requirements: https://docs.rw/install/requirements/
- Remnawave Node install (separate Node host): https://docs.rw/install/remnawave-node/
- eGamesAPI source and deployment modes: https://github.com/eGamesAPI/remnawave-reverse-proxy
- DigitalOcean Droplet pricing: https://www.digitalocean.com/pricing/droplets
- DigitalOcean Ubuntu 24.04 image and Droplet create: https://docs.digitalocean.com/reference/doctl/reference/compute/droplet/create/
- DigitalOcean Cloud Firewall: https://docs.digitalocean.com/products/networking/firewalls/getting-started/quickstart/
- DigitalOcean snapshot guidance: https://docs.digitalocean.com/products/snapshots/how-to/snapshot-droplets/
