# Resource Ownership Contract

Status: target contract; implementation is not complete.

This document defines when Server Deployment may mutate or delete a host resource. It is intentionally stricter than resource discovery. A resource being present, configured in `services.env`, named `mtproxyl*`, or located under a familiar directory is not proof of ownership.

## 1. Security invariant

**Discovery is not authorization.** Inspection may classify any compatible installation, including installations not created by a pinned or verified installer. Mutation and deletion require independently established ownership and capability evidence.

If ownership is missing, malformed, stale, ambiguous, or inconsistent with the live resource, the operation must preserve the resource and report why. There is no implicit takeover and no automatic adoption.

## 2. Ownership states

| State | Meaning | Allowed behavior |
|---|---|---|
| `DISCOVERED` | Resource was observed; ownership is not established | Inspect and report |
| `OWNED` | A valid ledger record and matching live evidence establish project ownership | Mutate within the recorded scope |
| `ADOPTED` | Operator explicitly adopted an existing resource through a separate workflow | Mutate within the adopted scope |
| `UNMANAGED` | Ownership is absent or not established | Preserve |
| `CONFLICT` | Ledger and live evidence disagree, or identity is ambiguous | Preserve; require operator review |
| `MISSING` | A ledger resource no longer exists | Report; do not recreate or delete anything |

These are ownership classifications, not runtime health states. A resource may be `OWNED` and still be unhealthy.

## 3. Ledger location and protection

The canonical ledger is a root-owned runtime artifact under:

```text
/var/lib/server-deployment/ownership/ledger.json
```

Requirements:

- Parent directories are root-owned and not group/world writable.
- Ledger file is a regular file, root-owned, mode `0600`; symlinks and hard links are rejected.
- Updates use a same-filesystem temporary file, fsync, atomic replace, and parent-directory fsync.
- A corrupt, unsupported, or partially written ledger is not repaired implicitly. Destructive workflows fail closed.
- The ledger is runtime state, not user-editable settings and not a backup source of authority.
- Every mutation records an operation ID and a journal entry before the side effect.

A future implementation may choose a different persistence backend only after crash-consistency tests. This contract does not mandate SQLite or JSONL.

## 4. Record model

The logical record shape is:

```json
{
  "schema_version": 1,
  "installation_id": "stable-random-installation-id",
  "resource_id": "stable-random-resource-id",
  "resource_type": "systemd_unit",
  "component": "mtproxyl_haproxy",
  "provider": "MTPROXYL_MANAGED",
  "identity": {
    "unit_name": "mtproxyl-haproxy.service",
    "fragment_path": "/etc/systemd/system/mtproxyl-haproxy.service",
    "fragment_sha256": "sha256:..."
  },
  "created_by": {
    "operation_id": "operation-id",
    "workflow": "install_ingress",
    "timestamp": "RFC3339 UTC timestamp"
  },
  "evidence": [
    {
      "kind": "unit_fragment_hash",
      "value": "sha256:...",
      "observed_at": "RFC3339 UTC timestamp"
    }
  ],
  "lifecycle": "ACTIVE"
}
```

The example is illustrative, not a released schema. Implementations must validate types, required fields, duplicate IDs, path canonicalization, and supported schema versions.

Required semantics:

- `installation_id` identifies one Server Deployment installation and remains stable across its component operations.
- `resource_id` identifies one managed resource record.
- `resource_type` is a closed enum, not an arbitrary shell command or path.
- `component` and `provider` identify the responsible subsystem and ownership boundary.
- `identity` contains the exact stable identity for that resource type.
- `created_by` or an explicit adoption record explains how ownership was established.
- `evidence` stores observations needed to revalidate identity. Evidence is not an authorization substitute without a valid ledger record.
- `lifecycle` distinguishes planned, active, decommissioning, removed, and recovery-required records.

Never store secrets, API tokens, private keys, or full secret-bearing configuration in the ledger. Hashes and non-secret identifiers are sufficient.

## 5. Resource-specific identity

### systemd units

A unit name or matching prefix is insufficient. Verify the exact unit name, resolved FragmentPath, canonical file identity, expected ExecStart/config references, and a project-owned marker or matching ledger fingerprint. Recheck immediately before stop and before deleting the unit file.

Do not stop a unit merely because `systemctl list-unit-files` returned a matching name. Do not remove vendor-owned units outside the exact recorded path. A changed fragment is a conflict, not permission to overwrite or delete it.

### Docker Compose projects

A Compose file path or directory is insufficient. Record the canonical project directory, explicit project name, exact Compose file set and fingerprints, and project-specific container/network labels. Before `down`, enumerate the project resources and verify that every resource in scope carries the expected project and installation identity.

Invoke Compose with explicit `--project-name` and `--file` arguments. Never rely on the current directory's implicit project name. Do not remove volumes, images, or orphan containers as part of ordinary component uninstall. Unexpected resources or labels produce `CONFLICT` and preserve the project.

### Filesystem paths

A configured path existing on disk is insufficient. Record the canonical path and resource marker/identity. Before deletion, reject symlink components, mount-point boundaries, unexpected ownership/permissions, path overlap with unrelated managed resources, and any identity drift.

A parent path and its nested child must not be independently scheduled for recursive deletion unless the plan explicitly collapses them into one safe deletion root. Canonicalization must not follow symlinks.

### External APIs and remote objects

Use provider object IDs and provider-returned ownership metadata where available. Names, hostnames, labels entered by the operator, and matching configuration values alone are not sufficient. Remote mutation requires a separate capability and ownership check.

## 6. Adoption workflow

Adoption is an explicit, separate workflow:

1. Inspect the resource read-only and collect identity/evidence.
2. Show the exact resource, scope, current state, and consequences.
3. Validate compatibility and prove there is no conflicting ledger owner.
4. Require an explicit confirmation naming the resource or scope.
5. Write an adoption record and durable operation journal.
6. Read back the ledger and re-inspect the live resource.

No install, provider switch, update, or uninstall flow may silently adopt a discovered resource. A failed or interrupted adoption must not leave the resource treated as owned.

## 7. Operation authorization

Every mutating workflow follows:

`Inspect → Plan → Confirm → Revalidate → Journal → Apply → Verify → Commit`

For each target resource:

- A valid `OWNED` or `ADOPTED` record is mandatory.
- Live identity and required capabilities must still match the record.
- The planned scope must be no broader than the recorded scope.
- Revalidation happens immediately before the first destructive side effect.
- Any unknown, changed, or ambiguous resource aborts the affected operation before mutation.
- Multi-resource workflows must not claim atomicity unless rollback is proven. Journal partial progress and preserve untouched resources.

For Uninstall specifically, an unknown resource is never stopped as a preliminary convenience. Stop is itself a mutation and requires ownership authorization.

## 8. Current implementation status

The first side-effect-free ownership schema slice is now implemented:

- `lib/ownership/schema.py` validates ledger schema v1, canonical installation/resource/operation IDs, closed resource types, resource-specific identity fields, creation/adoption provenance, UTC timestamps, evidence shape, lifecycle values, duplicate IDs/identities and secret-like field names.
- `lib/ownership/store.py` provides root-owner-by-default persistence: component-by-component no-follow directory traversal, protected parent/final directory checks, no-follow regular-file and lock handling, hard-link rejection, strict JSON parsing, an 8 MiB ceiling, exclusive flock, create-only initialization, SHA-256 compare-and-swap updates, temporary-file fsync, atomic replace and directory fsync.
- The store never creates or repairs its directory and never initializes a missing ledger implicitly. Its explicit create-only `initialize()` method generates a fresh installation UUID and refuses to replace an existing ledger; it must only be called by a clean-install bootstrap, never as recovery for a missing ledger. Corrupt or unsupported existing data is preserved and rejected. The test-only owner UID seam is not exposed by the CLI.
- `tests/ownership-schema.py` and `tests/ownership-store.py` cover schema and filesystem persistence behavior. Both are included in fast CI and the test manifest.
- Schema and storage validation are deliberately not treated as ownership proof. They do not inspect systemd, Docker, filesystem resource identities or remote APIs.
- `modules/09-uninstall-components.sh` performs read-only discovery and exits before confirmation or mutation. Its former destructive implementation has been removed. Component removal remains unavailable.

Next implementation sequence: secure root-only ledger persistence with no-follow directory/file handling and atomic writes; read-only resource inspectors; creation/adoption recording; then a plan-only uninstall workflow. Destructive removal must remain disabled until those pieces and fault-injection tests are complete.

Until that work is complete, preserve resources whose ownership cannot be proven. Do not add a blanket compatibility restriction that prevents inspection of unverified MTProxyL installations; compatibility and ownership remain separate dimensions.
