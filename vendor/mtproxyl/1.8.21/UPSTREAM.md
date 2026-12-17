# MTProxyL bootstrap installer snapshot

- Upstream repository: https://github.com/Liafanx/MTProxyL
- Snapshot source commit: `10b789b29a079be295a3bf850660832716a8bb83`
- Snapshot version marker: `1.8.21`
- Vendored file: `install.sh` (entrypoint only; it downloads the remaining project files from the commit supplied through `MTPROXYL_BRANCH`).
- Installer Git blob: `c91373ffcebefdc5938233bd2fe7e0fb6ce926f1`
- The same root `install.sh` blob is present in upstream releases 1.8.21, 1.8.22, 1.8.23 and 1.8.24.
- License: MIT; see `LICENSE`.

The generic wrapper in `scripts/mtproxyl-bootstrap-wrapper.sh` resolves the
selected stable release's immutable commit and archive SHA-256 from GitHub
metadata. It exports that commit as `MTPROXYL_BRANCH` and passes the selected
archive digest to the install-time byte check. This snapshot pins the bootstrap
implementation, not the MTProxyL release version. If upstream changes the
root `install.sh` blob, discovery blocks that release until the new bootstrap
implementation is reviewed and vendored.
