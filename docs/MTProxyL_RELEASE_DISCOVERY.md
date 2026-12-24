# MTProxyL release discovery and install trust policy

## 1. Separate release availability from installation trust

Release discovery reports three distinct trust/availability states:

- `VERIFIED`: the stable release passed the project's immutable metadata and
  reviewed bootstrap checks.
- `AVAILABLE_UNVERIFIED`: the official stable release and exact archive are
  discoverable and pinned (tag, commit, asset URL and SHA-256), but one or more
  project trust/compatibility checks still require review. It is visible to the
  operator but **cannot be selected for installation**.
- `BLOCKED`: an integrity, origin, format or required metadata check failed.
  The menu shows the reason, but the release cannot be selected.

Topology compatibility is a separate field. It is read from
`config/mtproxyl-compatibility.json`; it is not collapsed into the release
trust state and is not used as a hard-coded list of version numbers.
An unknown topology is not silently treated as compatible.

The installation permission is stricter than availability: the resolver used
by the installer only returns a commit and archive digest for a
`VERIFIED` release. The wrapper never starts an upstream `install.sh` from
the selected release archive. It runs only the repository's reviewed,
vendored bootstrap wrapper and the locally pinned installer source.

## 2. Required checks

For a release to be `VERIFIED`, discovery requires:

- stable three-component SemVer tag; draft and prerelease releases are
  excluded;
- exact release tag identity, including annotated-tag object name;
- immutable commit SHA resolved from the official tag;
- exactly one expected archive asset name for the release version;
- exact official GitHub release URL for that asset;
- valid SHA-256 metadata or official checksum sidecar;
- positive archive size;
- the root upstream `install.sh` Git blob at the pinned commit must match the
  locally reviewed bootstrap blob;
- independent compatibility data is reported separately for the intended
  topology.

All metadata requests use HTTPS and an official GitHub host. Redirects are
checked against an explicit host allowlist. GitHub Releases REST API is the
primary discovery source; when rate limited, the public Releases Atom feed and
Git Smart HTTP are explicit fallbacks. Fallback results retain their source
identity and do not silently become API-verified results.

## 3. Install-time pinning

At install hand-off, the selected version is rediscovered and its immutable
commit and SHA-256 are resolved again. This narrows the discovery/download
time-of-check/time-of-use window.

The reviewed bootstrap installer is copied to a temporary path and patched at
a unique, expected archive-checksum anchor. Before extraction, it verifies
both the upstream checksum sidecar and the independently resolved SHA-256
against the downloaded archive bytes.

The installer also exports the immutable MTProxyL commit so upstream helper
files are fetched from that commit rather than a mutable branch. The wrapper
checks the reviewed vendored installer Git blob and Bash syntax before
execution. If any expected anchor or source pin differs, it fails closed.

A checksum published by the same upstream release is useful for detecting
mismatched or substituted bytes, but it does not independently protect against
a compromised upstream account or compromised GitHub release metadata.
The project therefore keeps the bootstrap installer review and compatibility
policy as separate trust gates.

## 4. Example: MTProxyL 1.9.0

The official stable `v1.9.0` release was confirmed to exist. Its tag resolves
to an immutable commit and the release publishes an archive and SHA-256
sidecar. However, the `install.sh` blob at that commit differs from the
project's reviewed vendored bootstrap blob. Its tag is also unsigned.

Therefore this release is represented as `AVAILABLE_UNVERIFIED`, not
`VERIFIED`. It may be inspected in the release menu, but the current reviewed
installer resolver denies installation until the changed bootstrap has been
reviewed and the relevant compatibility policy is updated. This does not
execute or replace the local reviewed installer.

## 5. Operator behavior

- The menu displays stable releases with their state and reason.
- A `VERIFIED` release is selectable only after the resolver's full
  install-time revalidation.
- An `AVAILABLE_UNVERIFIED` release is visible but rejected by both menu and
  manual version resolution.
- A `BLOCKED` release is visible with its integrity/origin reason but cannot
  be selected.
- Manual entry accepts only a discovered, stable, exactly matched release that
  is already `VERIFIED`; arbitrary shell arguments, URLs, branches and commit
  strings are not accepted as versions.
- The separate compatibility registry describes supported source/topology
  combinations. It must not be silently expanded or used to enable WEB/SNI or
  modify the public ingress.

## 6. Tests

Run the offline deterministic release-discovery and patcher suites with:

~~~bash
python3 -m unittest discover -s tests -p 'test_mtproxyl_release_discovery.py' -v
~~~

The tests cover stable/draft/prerelease filtering, tag/commit identity,
annotated tags, release assets/URLs, SHA-256 mismatch, changed bootstrap blob,
manual selection and install denial, discovery fallback, untrusted redirects,
shell-injection rejection, and the archive digest check at extraction time.

The wrapper `--check` mode remains read-only/offline; it does not resolve
release metadata, download assets, install MTProxyL or start services.
