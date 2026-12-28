# MTProxyL release discovery and install trust policy

## 1. Release status is information, not permission

- `VERIFIED`: the release passed the project's verification checks, including
  a root `install.sh` that matches the reviewed bootstrap.
- `UNVERIFIED`: the release is available, but one or more verification checks
  are incomplete or have not been performed (today: its `install.sh` differs
  from the reviewed one or could not be read). It can be selected and
  installed. The label does **not** mean the release is safe.
- `BLOCKED`: an integrity or origin check failed (stable tag, immutable commit,
  exact asset or SHA-256). It is not offered and cannot be installed.

Topology compatibility is a separate field read from
`config/mtproxyl-compatibility.json`. Selecting a release never marks it
verified or compatible.

The wrapper never starts the `install.sh` shipped with the selected release. It
runs the vendored, reviewed bootstrap with the release's pinned commit and
archive SHA-256. The installed MTProxyL code is still the selected release's.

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

Therefore this release is `UNVERIFIED`: it can be installed, with a warning
that its bootstrap installer has not been reviewed.

## 5. Operator behavior

- The menu lists the five newest installable releases, plus the newest
  `VERIFIED` one if it is older.
- Enter a menu number or an exact version (`1.9.6` or `v1.9.6`), including
  older releases that are not listed. `0` or end of input cancels.
- Unknown or `BLOCKED` versions are rejected; nothing is substituted. URLs,
  branches and commit strings are not versions.
- The wrapper repeats discovery and re-checks the selection before installing.
- Discovery uses one GitHub REST request; tags are resolved with `git
  ls-remote` and `install.sh` is read from raw.githubusercontent.com.
- Limitation: if the REST API refuses that one request (anonymous limit is 60
  per hour), the Atom feed lists only recent releases, so an older version
  cannot be resolved until the limit resets. The install stops without changes.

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
