# Dependency lock contract (AUD-06)

## Status

**Contract and read-only validator implemented; end-to-end dependency resolution and installer integration remain OPEN/PENDING.**

This contract defines one immutable, platform-scoped lock format for the dependency types currently used by Server Deployment:

- OCI container images;
- Git sources;
- release archives;
- APT packages and repository snapshots.

It deliberately does not contain fabricated hashes or a checked-in "example lock" that could be mistaken for real deployment evidence. No lock for a live host has been generated.

## Selection policy

Every dependency records one of three operator-facing selection policies:

| Policy | Meaning | Required resolved evidence |
|---|---|---|
| `latest` | Follow the selected stable channel (or component channel such as major version 3) | Resolve that channel to an exact version and immutable digest/commit/snapshot |
| `pinned` | Install the exact requested version | Requested value must equal the resolved version |
| `custom` | Use an operator-supplied reference/source | Preserve the requested value and bind it to an immutable digest/commit/snapshot |

**Latest is a selection policy, not a mutable install reference.** The lock must never record an OCI image as `repository:latest` or `repository:3`; its install reference is always `repository@sha256:...`. A Git source is bound to commit and tree IDs. An archive is bound to its source commit and SHA-256. An APT package is bound to its exact version, architecture, repository snapshot ID and signed-index content hash.

## Files and API

- `config/dependency-lock.schema.json` — JSON Schema 2020-12 shape.
- `lib/dependency_lock.py` — strict standard-library validator, safe bounded file reader and canonical JSON hash.
- `tests/dependency-lock.py` — local adversarial contract tests.
- `python3 lib/dependency_lock.py <lock.json>` — validate and print entry count.
- `python3 lib/dependency_lock.py <lock.json> --sha256` — print SHA-256 of canonical JSON bytes.

The Python validator adds cross-field checks that are not expressible in JSON Schema alone: dependency IDs must be unique and sorted; pinned requests must match resolved versions; OCI references must equal the recorded repository plus digest; and mutable tags cannot appear in the resolved reference. It rejects duplicate JSON keys, unknown fields, invalid digests, credential-bearing/non-HTTPS source URLs, non-regular files, final-component symlinks, FIFOs and files larger than 1 MiB.

The validator is read-only. It does not call Docker, Git, APT, registries, GitHub, or the network. The schema is a contract for future resolver/producer stages, not proof that those stages exist.

## Current source inventory and remaining gaps

### Remnawave / eGamesAPI

The in-repository eGamesAPI hand-off is pinned to version `3.8.4`, commit `93e6631aae5f7bff28eadfc45faab43150cc22c6` and Git tree `1d489eea6bbcc9744896c0f40436302b7c829ab8`. The temporary checkout verifies both `HEAD` and `HEAD^{tree}` before the installer is launched. That is useful source provenance, but not a full dependency lock.

The pinned upstream installer still declares `SOURCE_BRANCH=main`, but the Server Deployment temporary installer patch now verifies bundled `src/lang/en.sh` and `src/lang/ru.sh` and injects fail-closed guards into `set_language()` and `load_module()` whenever `LOCAL_SRC_DIR` points at the pinned checkout. A missing local file returns failure before mirrors, curl or wget are attempted; adversarial tests execute the actual patched loader functions with a downloader sentinel. This secures the initial pinned eGamesAPI hand-off against a silent fallback to mutable `main`. The upstream self-update path after the temporary installer has been installed is a separate lifecycle and is not included in this guarantee.

The generated Compose references include mutable image tags (currently reported by the pinned installer as `remnawave/backend:3`, `remnawave/subscription-page:latest` and `remnawave/node:latest`). The hand-off reports observed image IDs/RepoDigests for audit, but does not yet resolve every Compose image to a digest and write a pre-install lock.

APT uses moving repositories and unversioned package requests. The Docker install fallback can use live distro repositories or the external `get.docker.com` script. Those inputs need an explicit repository/snapshot and package-version policy.

### MTProxyL / Telemt

MTProxyL release discovery already resolves a stable release tag to an immutable commit and archive SHA-256, then verifies the downloaded archive before extraction. That can populate a `release-archive` entry.

The nested Telemt `binengine_latest_version` path has a latest-tag resolver, but it does not yet produce the same lock entry with an immutable source commit and verified binary/archive digest. It must not be described as fully pinned.

### Required integration sequence

1. **Resolve** every dependency under the selected Latest/Pinned/Custom policy, without mutating the host.
2. **Verify** OCI tag-to-digest, Git tag-to-commit/tree, release asset-to-SHA-256 and APT package-to-snapshot/index hash.
3. **Write** the immutable lock atomically before installation.
4. **Install** only from lock references. For Compose, rewrite or render every image as `repository@sha256:...` before `docker compose pull/up`; reject unlisted images.
5. **Verify after install** that every running container image ID resolves to the locked RepoDigest and every installed package/source matches the lock.
6. **Retain** the lock with install provenance and backups; a later upgrade creates a new lock and an explicit diff.

Until the resolver, pre-install gate, atomic writer, Compose digest binding, APT snapshot policy and post-install read-back exist, AUD-06 remains OPEN. This implementation only establishes the schema and rejects malformed/non-immutable locks.

## Safety boundary

No Compose file, Docker image, APT source, installed package, service or running container was changed. The new validator is read-only and has no network or install operation.



## Read-only OCI image resolution (Docker Hub)

`lib/oci_image_resolver.py` resolves an explicit Docker Hub `image:tag` to one immutable lock entry. It requests a scoped pull token, reads the manifest/index and selected platform manifest, validates the manifest digest against the response bytes and Docker-Content-Digest header, and validates the image config OS/architecture. The initial implementation supports public Docker Hub repositories and linux/amd64 or linux/arm64 only. It rejects implicit tags, unsupported registries, failed auth, malformed digests and missing/duplicate platform descriptors.

The Docker Registry blob endpoint may redirect config-blob downloads to a CDN. The resolver follows at most one HTTPS redirect and only to `cdn.docker.io` or `production.cloudflare.docker.com`. It does not forward the registry bearer token to that host; the downloaded config bytes must still match the SHA-256 descriptor. Every other redirect target fails closed.

Example (read-only; it prints a single entry and does not create or install a lock):

```bash
python3 lib/oci_image_resolver.py \
  --id remnawave/backend \
  --reference remnawave/backend:3 \
  --policy latest \
  --architecture amd64
```

The tests use only a mocked registry; they do not contact Docker Hub. The resolver does not run `docker pull`, `docker compose`, rewrite Compose files, or mutate the host. A separate lock producer and pre-install gate must aggregate all entries, atomically write the complete lock, render Compose using `repository@sha256:...` references, and verify the resulting running containers against the lock.

Pinned eGamesAPI Nginx workflow image-reference inventory from upstream commit `93e6631aae5f7bff28eadfc45faab43150cc22c6` includes `postgres:18.6`, `remnawave/backend:3`, `valkey/valkey:9.1.2-alpine`, `nginx:1.30`, `remnawave/subscription-page:latest`, and `remnawave/node:latest`. These are source-observed references only. No live digests have been resolved in this task, and no fabricated image pins have been added to the lock.


## eGamesAPI self-update source pin

The initial managed install verifies the immutable eGamesAPI commit `93e6631aae5f7bff28eadfc45faab43150cc22c6` and Git tree `1d489eea6bbcc9744896c0f40436302b7c829ab8`. The prefill patcher now receives that same verified commit and replaces the exact upstream `SOURCE_BRANCH="main"` / `refs/heads/${SOURCE_BRANCH}` configuration with the immutable commit ref. Consequently `SCRIPT_URL`, `LANG_BASE_URL`, mirror URLs, the interactive self-update check, subsequent script updates, and language/module reloads all resolve against that same commit rather than mutable `main`.

A future eGamesAPI update must therefore be an explicit Server Deployment source-pin change: update the expected commit and Git tree together, review the upstream diff, update patch anchors/fixtures, and run exact-head CI before release. The patcher refuses an unexpected upstream source configuration or a malformed pin.

This closes the eGamesAPI repository's mutable-`main` self-update path only. The pinned upstream script also downloads a separate backup/restore helper from `distillium/remnawave-backup-restore` on its own `main` branch; that transitive source still needs its own immutable commit/content pin. It must not be mistaken for part of the eGamesAPI repository pin. Docker digests across Compose variants, APT snapshots/package pins, Telemt artifacts, Git/archive dependency resolution, installer gate wiring, post-install RepoDigest/package read-back, and provenance/backup persistence also remain outstanding. AUD-06 stays OPEN/P1.
