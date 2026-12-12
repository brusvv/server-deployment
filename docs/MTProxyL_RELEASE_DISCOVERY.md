# MTProxyL release discovery

This is a read-only release discovery helper. It does not download, extract, or
execute upstream release assets.

A GitHub Release is installable only when all of the following are true:

- its tag is a stable three-part SemVer;
- exactly one asset named `mtproxyl-X.Y.Z.tar.gz` exists in that release;
- GitHub provides a SHA-256 digest matching the local reviewed registry;
- the release tag resolves (including annotated tags) to the reviewed immutable upstream commit;\n- the version has a reviewed installer blob pin.

The initial registry intentionally contains only MTProxyL 1.8.21. Releases such
as 1.8.24 are discoverable but remain blocked until source, topology, and
regression review is completed. A missing/unavailable API is an error, never an
empty list and never permission to fall back to latest.

Run tests with:

```sh
python3 -m unittest discover -s tests -p 'test_mtproxyl_release_discovery.py' -v
```

GitHub tag references are resolved through the Git database API and compared with the pinned commit; `target_commitish` is not treated as an immutable commit identifier.\n\nThis helper is not yet wired into the production installer wrapper. That
integration is a separate change and must preserve the wrapper's existing
one-shot pinned bootstrap behavior.
