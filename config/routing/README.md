# Routing & Protection configuration

`profiles/` contains versioned routing-policy templates. They are separate from
installation profiles and are loaded by `lib/routing/profiles/`.

`lists/` is the source-of-truth area for domain and CIDR inputs. A profile that
references a list is not ready to apply until every referenced file exists, is a
regular file inside `lists/`, contains valid entries of the expected family, and
is non-empty. Missing or incomplete inputs are a hard validation error; there is
no partial-configuration fallback.

The first Routing Core increment adds the typed list parser and profile loader.
DLC checkout/pinning, source-list migration, five subscription renderers, Xray
Config Profile changes, nftables generation/application and Router Export are
separate implementation increments. The shipped profile templates are therefore
design inputs, not an assertion that the corresponding routing policy is already
installed or safe to apply.

Do not reconstruct `router/curated.txt` from DLC tags or summary counts. Its
original contents and ordering must be imported from the source file and checked
against the documented SHA-256 before marking Router Export data complete.
