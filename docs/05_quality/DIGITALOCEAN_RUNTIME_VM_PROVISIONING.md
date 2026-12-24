# Disposable Runtime Acceptance VM — DigitalOcean provisioning

**Purpose:** create an isolated, disposable Ubuntu Server 24.04 amd64 host for the Extended runtime acceptance.  
**Current execution status:** BLOCKED — the connected DigitalOcean account currently reports warning status and a max-Droplet status message. No Droplet was created in this task.  
**Provisioner:** scripts/provision-runtime-acceptance-do.sh  
**Product code SHA (Canonical base):** 7d7437e125b1a4237ce8324de2dbc156eaa5c531  
**Provisioner checkout SHA:** 70d5f55eb9490dafe16927deece6487dd0c802bc

## 1. Resource decision

Remnawave's official minimum for Panel is 2 CPU / 2 GB RAM / 20 GB storage; its recommendation is 4 CPU / 4 GB RAM. Node's own minimum is 1 CPU / 1 GB. These figures are for Panel and Node components, not the complete combined eGamesAPI deployment with database, Valkey, subscription page, Docker, Nginx, Xray, Telemt and HAProxy. See https://docs.rw/install/requirements/.

| Profile | Resources | Decision |
|---|---:|---|
| Bare minimum test floor | 2 vCPU / 4 GB RAM / 40 GB SSD | Can cover early installer checks, but combined Panel+Node plus proxy stack has little/no headroom. Do not use for the full acceptance unless a memory-pressure test is intended. |
| Recommended single-host runtime test | 4 vCPU / 8 GB RAM / 160 GB SSD | Use this for Extended combined-mode acceptance. |
| Split production topology | Separate Panel and Node hosts | Each host should meet its own component needs; the Node host also needs Xray/proxy headroom. This is not the current Extended installer path. |

DigitalOcean current Basic plan listings show 2 vCPU / 4 GiB / 80 GiB at USD 24/month and 4 vCPU / 8 GiB / 160 GiB at USD 48/month. Snapshot storage is separately billed at USD 0.06/GB-month. Confirm the price/region again in the provider control panel immediately before creation: https://www.digitalocean.com/pricing/droplets.

The connected account's live read-only snapshot (2026-12-24) returned:
- account status: warning;
- Droplet limit: 3;
- provider status message: maximum allowed Droplets reached;
- Droplet list response: empty;
- account balance: USD 0.00.

The empty list and the provider warning are inconsistent; do not assume the quota is actually free. The provisioner fails closed unless doctl account get returns active and the quota check passes. The account owner must resolve the warning/limit in the DigitalOcean control panel before retrying. No VM was created and no charge incurred by this task.

## 2. Security and network policy

The provisioner creates resources in this order:

1. Verify account status/quota, image slug, region and size before mutations.
2. Import the dedicated ed25519 test public key into the DigitalOcean account. Private key remains local.
3. Create a unique tag and Cloud Firewall before creating the Droplet.
4. Cloud Firewall inbound: TCP/22 from OPERATOR_CIDR/32 only.
5. Cloud Firewall outbound: TCP, UDP and ICMP to IPv4 destinations.
6. Create the Droplet with that tag, so the SSH-only firewall applies at launch.
7. Cloud-init creates a locked-password acceptance user with key-only SSH and sudo. Root SSH, password authentication and keyboard-interactive authentication are disabled.
8. Wait for SSH, verify Ubuntu 24.04 and amd64, capture the pre-install inventory.
9. Gracefully shut down, create a provider baseline snapshot, power the VM on, and verify SSH again.
10. Save non-secret metadata and evidence locally under ~/.local/state/server-deployment-runtime-acceptance/ with mode 0700 / 0600.

DigitalOcean Cloud Firewalls deny inbound traffic not explicitly permitted. The initial firewall deliberately does not permit TCP/80, 443, 24443 or 24444. See https://docs.digitalocean.com/products/networking/firewalls/getting-started/quickstart/.

The provisioner does not:
- save or print DigitalOcean API tokens;
- upload private SSH keys;
- store SSH private keys in the repository;
- open public proxy ports;
- install Docker, Panel, Node, MTProxyL, Xray or HAProxy;
- modify UFW/nftables inside the VM;
- run install.sh.

The repository modules/01-system.sh installs its own base project packages after the baseline snapshot. The pinned eGamesAPI stage then performs the managed Docker/Compose installation path and dependency digest admission. Do not pre-run arbitrary install scripts or install a second Docker version manually.

## 3. Owner prerequisites

On the operator workstation:

1. Install the official doctl CLI and authenticate interactively using doctl auth init. Keep the token in doctl's local credential store, never in the repo, GitHub Actions, a shell command pasted into a ticket, or runbook.
2. Generate a dedicated keypair (recommended ed25519 with passphrase), e.g. ssh-keygen -t ed25519 -a 64 -f ~/.ssh/sd-runtime-acceptance -C sd-runtime-acceptance. Keep the private key local; restrict it to mode 0600. Load it into ssh-agent before running the provisioner if it has a passphrase.
3. Determine the operator's current public IPv4 and express it as a /32; do not use 0.0.0.0/0.
4. Verify access to the DigitalOcean browser console and the Droplet restore workflow.
5. Resolve the provider account warning / Droplet limit. The current connected account preflight is blocked and must not be bypassed.

## 4. Run the provisioner

From the repository checkout containing this script:

Plan only (no account mutation):

    bash scripts/provision-runtime-acceptance-do.sh --plan

After the owner has met all prerequisites, execute explicitly:

    export SSH_PUBLIC_KEY_FILE="$HOME/.ssh/sd-runtime-acceptance.pub"
    export SSH_PRIVATE_KEY_FILE="$HOME/.ssh/sd-runtime-acceptance"
    export OPERATOR_CIDR="YOUR_PUBLIC_IPV4/32"
    bash scripts/provision-runtime-acceptance-do.sh  
      --execute  
      --name "sd-runtime-acceptance-YYYYMMDD"  
      --region fra1  
      --size s-4vcpu-8gb  
      --image ubuntu-24-04-x64

The script prompts for the exact text CREATE <name> before provider resources are created. A plan-only run never contacts the provider for writes. The current account warning will stop --execute during preflight before key import/tag/firewall/Droplet creation.

If provisioning stops after an account mutation, inspect the provider control panel for an unused SSH key, tag or firewall and remove only the resources created by that specific run. The script intentionally does not auto-delete resources after an ambiguous error.

## 5. Baseline snapshot and first SSH checks

The provisioner:
- records image slug, region, size, IP, Droplet ID and firewall ID;
- verifies /etc/os-release reports VERSION_ID=24.04 and dpkg --print-architecture reports amd64;
- checks at least 2 vCPU, 4 GB memory and 40 GB root disk;
- captures ip -brief address, routes and ss -H -lntup;
- shuts down gracefully before the snapshot (it does not use a hard power-off);
- waits for provider snapshot completion, records snapshot ID, powers on and rechecks SSH.

DigitalOcean recommends powering off a Droplet before snapshotting for disk consistency. See https://docs.digitalocean.com/products/snapshots/how-to/snapshot-droplets/.

The owner must manually verify the Droplet's provider web console and test a restore to a disposable clone before destructive/fault-injection stages. A snapshot ID alone is not proof of recovery.

## 6. Open test ingress only at the relevant stage

Initial policy is SSH-only. During Stage A, prefer DNS-01 with a dedicated test-zone token; if eGamesAPI HTTP-01 is selected, only TCP/80 may be opened temporarily after the pre-install snapshot, provider-console access and SSH are verified. Remove the rule immediately after certificate issuance. The pinned eGamesAPI setup enables host UFW and adds local SSH and TCP/443 ALLOW rules; Cloud Firewall remains SSH-only until the separately documented operator-only TCP/443 /32 exception is used for Panel administration. Do not open TCP/443 to Anywhere. During Stage C, the Selfmask Let's Encrypt path may require its own temporary TCP/80 validation window; again remove the rule immediately after issuance. For Stage G, only TCP/24443 and TCP/24444 may be opened temporarily to the single test-client IPv4 /32, then removed immediately after the traffic checks. These are manual operator actions; the provisioner itself never creates them.

For later tests, add only a narrow, temporary firewall rule after:
- provider console access is verified;
- snapshot restoration has been tested;
- SSH is rechecked;
- the relevant service's listener ownership and rollback procedure are understood.

Examples of stage-specific ports:
- TCP/24443 for direct Telemt/MTProto client traffic;
- TCP/24444 for the temporary SNI/HAProxy client path.

Do not open 1443 externally; it must remain bound to loopback. Keep public Xray :443 untouched in this acceptance. Do not enable WEB or cut over :443 as part of this initial MUP acceptance.

Remove the temporary ingress rule immediately after its test and record before/after firewall state. Do not broaden an existing rule to Anywhere.

## 7. After acceptance

Retain the snapshot until:
- evidence bundles have been copied and redacted;
- a restore clone has passed the baseline smoke test;
- the final runbook verdict is recorded.

Then destroy the disposable Droplet and remove its associated Cloud Firewall and unique tag. Do not leave a powered-off Droplet running indefinitely; DigitalOcean continues billing powered-off Droplets. Snapshot storage may incur separate charges.
