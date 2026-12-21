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


## Common dependency lock producer and atomic publication — source milestone

A further cross-field hardening binds each OCI dependency record's
resolved architecture to the lock's target platform architecture. APT package
records are constrained to the target architecture or `all` for
architecture-independent packages. Foreign-architecture APT packages are
deliberately rejected until the lock schema can explicitly describe a
multi-architecture installation target. This prevents a caller from combining
a resolver result for one platform with a lock for another.

A common producer now accepts a bounded resolution bundle with exactly three
fields: `created_at`, `platform`, and `dependencies`. Each dependency entry
must already have a fully resolved immutable record conforming to the lock
schema. Entries are sorted by ID, duplicate IDs and duplicate JSON object keys
are rejected, all four dependency kinds (OCI, Git source, release archive and
APT package) are validated together, and canonical lock bytes are produced
with a SHA-256 fingerprint.

Publication is intentionally create-only by default. Updating an existing
lock requires the exact SHA-256 of the current canonical file. Writers
serialize through a persistent private lock file and kernel `flock`, write a
0600 unique temporary file in the same directory, fsync it, atomically rename
it over the destination, fsync the parent directory, and read the published
bytes back through a no-follow descriptor. Path components are opened
directory-relative without following symlinks. Parent directory ownership and
write permissions, file ownership, link count, regular-file type, canonical
encoding, and bounded size are checked.

A failure before rename leaves the previous destination untouched and only
removes the exact temporary inode created by this invocation. If rename has
completed but parent-directory fsync or read-back cannot be proven, the
producer reports `PUBLICATION_UNCERTAIN` (CLI exit 3) and deliberately
preserves the published path for explicit reconciliation; it does not pretend
to roll back an outcome whose durability is unknown.

Producer entrypoint:

```bash
python3 lib/dependency_lock_producer.py \
  --bundle /secure/path/resolution-bundle.json \
  --output /var/lib/server-deployment/dependency-lock.json
```

The optional `--expect-current-sha256` enables compare-and-swap updates. The
existing validator can then verify the published file and calculate its
canonical digest:

```bash
python3 lib/dependency_lock.py /var/lib/server-deployment/dependency-lock.json --sha256
```

**Scope boundary:** this producer aggregates already-resolved records; it does
not fetch mutable references or invent missing digests. OCI resolution remains
Docker Hub public-only/read-only. Dedicated Git/ref/archive/APT resolvers,
APT snapshot acquisition, Telemt pinning, eGamesAPI self-update policy,
generation of complete bundles from every Compose variant, installer
pre-install enforcement, digest-bound Compose rendering, post-install image
RepoDigest/package read-back, and persistence with install provenance/backup
remain open. No production Compose file or VPS was modified by this milestone.


## Read-only Compose pre-install digest gate

The new lib/dependency_lock_gate.py module validates the JSON model produced by the exact Docker Compose config rendering invocation that precedes installation. The rendered JSON is supplied on stdin; the gate takes a canonical dependency-lock file and explicit host distribution, release and architecture values.

Example invocation (run separately for every selected Compose file/profile combination, with the same Compose environment as the installer):

    docker compose -f compose.yml config --format json |
      python3 lib/dependency_lock_gate.py \
        --lock /var/lib/server-deployment/dependency-lock.json

Every rendered service must declare an image in exact repository@sha256:digest form, and that exact reference must occur in the lock's OCI entries. The gate independently reads the host distribution and release from /etc/os-release and maps the running machine architecture (x86_64 to amd64, aarch64 to arm64); that observed platform must exactly match the lock platform. It does not accept CLI overrides for the production host identity. Build contexts, mutable tags, unlisted digest references, duplicate JSON keys, missing image declarations and mismatched explicit service platforms are rejected. Additional locked OCI entries are allowed because one lock may cover multiple Compose variants.

This gate is read-only: it does not resolve tags, rewrite Compose files, invoke Docker, pull images or start services. It is not yet wired into the installer and does not render digest-bound Compose files, resolve APT snapshots or Telemt artifacts, or verify installed container RepoDigest values. Existing mutable upstream Compose references intentionally fail until a separately reviewed resolver/renderer supplies digest references. AUD-06 remains OPEN/P1.


## eGamesAPI and transitive Backup/Restore helper source pins

The managed eGamesAPI installer uses verified commit `93e6631aae5f7bff28eadfc45faab43150cc22c6` and Git tree `1d489eea6bbcc9744896c0f40436302b7c829ab8`. The prefill patcher binds its post-install self-update, module and language URLs to that commit.

That immutable eGamesAPI revision embeds a separate Backup/Restore launcher. The launcher now fetches `distillium/remnawave-backup-restore` at verified signed commit `68cb909eb74da1c98f0a74578ea48724441a58b2` (v4.5.2, tree `ffa1ce5b30276325c93686583c69c011f2a7ac8e`). After the verified download, the staged helper's single `SCRIPT_REPO_URL=.../main/backup-restore.sh` updater anchor is atomically rewritten to the same immutable commit before execution. The stage lives in a private mode-0700 temporary directory and is removed after the helper exits. A missing helper patcher or any anchor, metadata or read-back failure aborts before `bash` is invoked.

This pins the helper code and its own self-update/translation base to an immutable commit. It does not claim that every external tool, package or image used by the helper has a complete independent dependency lock. Restore Apply remains disabled pending its separate transaction, rollback and disposable-VM acceptance gates. AUD-06 remains OPEN/P1.


## Integration status — 2026-12-21

- PR #43 duplicate JSON key rejection, PR #50 common lock producer, PR #52 read-only Compose digest gate and PR #53 eGamesAPI/transitive Backup/Restore helper source pin are merged into canonical integration and passed exact-head Fast/static + Integration/filesystem CI and canonical post-merge CI.
- PR #51 Source Intelligence is a read-only quality layer; it does not fetch, publish or activate routing sources.
- The common producer accepts already-resolved immutable dependency records. It does not resolve arbitrary Git/archive/APT sources, render all Compose variants, acquire APT snapshots, pin Telemt artifacts or wire a mutating installer path.
- The Compose gate validates the existing lock against Compose JSON but remains read-only and not yet wired into installer apply.
- eGamesAPI upstream is pinned to 93e6631aae5f7bff28eadfc45faab43150cc22c6; its separate Backup/Restore helper is pinned to verified signed commit 68cb909eb74da1c98f0a74578ea48724441a58b2. The helper's own main-based updater URL is rewritten atomically to the same immutable commit before helper execution.
- AUD-06 remains OPEN/P1. No image digest, APT snapshot, Telemt artifact or post-install RepoDigest is claimed unless its concrete digest/provenance is collected and independently verified.
