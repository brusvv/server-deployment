# Server Guard ALLOW DNS audit

## Purpose

The ALLOW audit checks the apex domains listed in
`config/routing/sources/server-guard.yaml` using the existing independent,
rcode-aware DNS preflight. It is an operator review tool, not an HTTP uptime
monitor. A successful DNS result proves only that A and/or AAAA records can be
resolved; it does not prove that a website responds over HTTP or HTTPS.

## Commands

Run an interactive review:

```bash
sudo ./install.sh --audit-allowlist
```

Print a machine-readable, read-only DNS report:

```bash
sudo ./install.sh --audit-allowlist --json
```

Show active and locally excluded entries without network access:

```bash
sudo ./install.sh --allowlist-status
```

For every domain, the report includes A/AAAA status, returned addresses and
per-resolver outcomes. A missing AAAA record does not make a domain unhealthy
when A resolves. Only a domain with no usable family, NXDOMAIN, or incomplete
DNS evidence is presented for operator review.

## Decisions and persistence

The operator may keep a domain in ALLOW, exclude it, restore a previously
excluded domain, retry the DNS lookup, or skip it. Exclusion requires typing
`REMOVE`. Decisions are staged in memory and published only after the review
finishes; Ctrl+C before publication leaves the previous decision file intact.

Local exclusions are stored at:

`$STATE_DIR/routing/allowlist-decisions.json`

The state directory is private (0700), the decision file and lock are 0600,
and publication uses `durable_fs.replace_bytes` under an exclusive lock.
The decision file is bound to the exact SHA-256 of the source manifest. If the
manifest changes, Server Guard fails closed until the operator reviews/resets
the stale local decisions; it does not silently apply exclusions to a changed
source. At least one ALLOW domain must remain active.

The source manifest remains the canonical list. Operator exclusions are local
state and are not overwritten by a normal repository update. The effective
ALLOW set is used by Server Guard preview/apply and its plan fingerprint.

## Scope and safety

- The audit is DNS-only. It does not send HTTP requests, check website content,
  test client routing, or prove that a destination is reachable from a client.
- DNS states remain distinct: RESOLVED, NXDOMAIN, NODATA, SERVFAIL, REFUSED,
  TIMEOUT, NETWORK_ERROR and UNVERIFIED.
- One-family NODATA is normal if the other family resolves.
- DNS failures never cause automatic exclusion.
- The command does not contact Remnawave Panel and does not change Xray,
  nftables, services, firewall or live routing.
- Saving a local decision does not publish it to the Panel. Run the existing
  Server Guard preview/apply separately after reviewing the resulting policy.
