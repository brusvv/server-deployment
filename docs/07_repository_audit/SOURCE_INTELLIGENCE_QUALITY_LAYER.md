# Source Intelligence & Quality Layer

## Purpose

This is an isolated, read-only foundation for inspecting externally supplied routing-source snapshots. It does not change Client Whitelist, DLC, GeoIP, Server Guard, nftables Guard, or source-update lifecycle behavior.

## Current scope

- Strict YAML source-catalog validation with duplicate-key and unknown-key rejection.
- Separate parsers for individual IP addresses, strict CIDRs, and explicit IP ranges.
- Per-source SHA-256, byte count, record counts, duplicate counts, malformed-row counts, and normalized network counts.
- Hard byte, record, line-length, and normalized-network ceilings. Limit violations fail closed rather than returning a truncated inventory.
- Per-source quality states: HEALTHY, STALE, DEGRADED, FAILED, and UNKNOWN.
- Baseline-aware growth/drop checks use unique accepted source records (not post-collapse network counts), alongside freshness checks and deterministic JSON provenance snapshots.

## Safety and semantic boundaries

The package accepts bytes supplied by a caller. It does not download feeds, resolve DNS, execute Git, write state, publish artifacts, edit templates, or alter firewall rules.

Each source is evaluated independently and retains its own policy (deny, allow, or observe). There is no cross-source merge operation. A deny feed can never be combined with an allow feed by this package.

UNKNOWN is not a synonym for healthy: a source without an accepted baseline remains unknown even when parsing succeeds. Empty inputs, future-dated snapshots, and failed fetches fail closed. Parser diagnostics retain line numbers and stable reason codes, never the rejected source line itself.

## Supported input formats

- ip: one IPv4 or IPv6 address per data line.
- cidr: one canonical IPv4 or IPv6 CIDR per data line. Host bits are rejected rather than silently masked.
- ip_range: one inclusive start-end IPv4 or IPv6 range per data line; mixed families and reversed ranges are rejected.

Blank lines and lines beginning with # or ! are ignored. Format-specific adapters (for example DShield layouts), bounded HTTPS/GitHub retrieval, source scheduling, and integration into existing routing lifecycles are deliberately deferred.

## Integration contract

A future provider adapter may retrieve a bounded payload and pass the exact bytes plus a trusted fetch timestamp and upstream revision to parse_source_content. The caller must enforce provider-specific URL/redirect policy and any upstream signature/checksum requirements before treating the payload as trusted.

The resulting inventory may be assessed against an explicitly accepted SourceBaseline; the deterministic snapshot records the exact source catalog digest and per-source payload digest. Snapshot output is evidence only and must not be interpreted as approval to activate or publish a source.

## Local validation

Install PyYAML, then run Python compilation for lib/routing/source_intelligence and tests/source-intelligence.py, followed by tests/source-intelligence.py itself.

The dedicated GitHub Actions workflow runs only offline fixtures and does not contact upstream feeds.
