# MTProxyL 1.8.21 installer snapshot

- Upstream repository: https://github.com/Liafanx/MTProxyL
- Upstream commit: `10b789b29a079be295a3bf850660832716a8bb83`
- Upstream version file: `1.8.21`
- Vendored file: `install.sh` (entrypoint only; the entrypoint downloads the remaining project files from the pinned commit).
- License: MIT; see `LICENSE`.

The wrapper in `scripts/mtproxyl-1.8.21-pinned-wrapper.sh` exports the immutable commit as `MTPROXYL_BRANCH` and passes the fixed bootstrap topology. Do not replace the commit with `main` or `latest`.
