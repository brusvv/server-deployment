# MTProxyL release discovery

This helper discovers stable MTProxyL releases from GitHub without a fixed
release-version allowlist. It does not download, extract, or execute release
assets.

A release is selectable only when all of the following hold:

- its tag is a stable three-part SemVer;
- exactly one asset named `mtproxyl-X.Y.Z.tar.gz` exists in that release;
- GitHub publishes a valid SHA-256 digest and positive asset size;
- the asset URL exactly matches the release tag and asset name;
- the tag resolves (including annotated tags) to an immutable commit;
- the root `install.sh` at that commit has the reviewed bootstrap blob
  `c91373ffcebefdc5938233bd2fe7e0fb6ce926f1`.

The reviewed bootstrap installer blob is currently identical across upstream
releases 1.8.21 through 1.8.24. This is an installer-implementation constraint,
not a fixed release-version pin: newer stable releases can be selected as long
as they retain the reviewed bootstrap installer. If upstream changes
`install.sh`, the release is blocked until that installer implementation is
reviewed and the local bootstrap is updated.

At install time the wrapper resolves the selected release's immutable commit
and SHA-256 from GitHub metadata, exports the commit to the upstream installer,
and injects an additional check that compares the downloaded archive bytes to
the resolved SHA-256 before extraction. This closes the download-time TOCTOU
gap. Because the expected digest is obtained dynamically from GitHub Release
metadata rather than an independently maintained local allowlist, this design
does not protect against a compromised upstream GitHub release or compromised
GitHub metadata; it protects against mismatched or substituted bytes between
metadata resolution and installation.

The interactive selector shows only the five newest verified stable releases.
Older versions can be entered manually, but they must still appear in the discovered
stable release metadata and pass the same immutable tag, asset, digest and installer
verification. Unverified releases are never selectable and are not listed as
blocked entries in the menu.

The compatibility registry remains in use for the separate WEB topology/source
preflight. It no longer gates which stable release versions appear as
installable in the release selector.

Run tests with:

```sh
python3 -m unittest discover -s tests -p 'test_mtproxyl_release_discovery.py' -v
```

The `--check` wrapper mode remains offline and read-only; it does not resolve
release metadata or contact GitHub.
