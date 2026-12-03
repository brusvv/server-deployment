# Installer validation plan

## 1. Scope and evidence classes
This plan covers the code in the documentation baseline. Separate static review, local regression tests, pseudo-terminal simulation, disposable VM installation, two-VPS routing acceptance and manual Panel/subscription acceptance. CI is not live installation evidence.

## 2. Profiles and stage order

| Path | Stage sequence | Optional stages | Expected result |
|---|---|---|---|
| Standard | preflight → backup → system → remnawave → validate | — | Panel + local Node; Nginx hardening |
| Extended | preflight → backup → system → remnawave → adapter → mtproxyl → haproxy → validate → warp-masque | mtproxyl, haproxy, warp-masque | Standard + guided adapter and optional integrations |
| Cascade A / Entry | preflight → backup → system → validate | — | Host preparation only |
| Cascade B / Panel + Exit | preflight → backup → system → remnawave → adapter → mtproxyl → haproxy → validate → warp-masque | mtproxyl, haproxy, warp-masque | Panel + local Exit; no live SS bridge provision |

## 3. Automated checks
```bash
bash tests/shellcheck.sh
bash tests/installer-profiles.sh
bash tests/backup-dry-run.sh
bash tests/backup-restore-safety.sh
bash tests/remnawave-container-audit.sh
bash tests/remnawave-nginx-hardening.sh
bash tests/egamesapi-local-exit-compat.sh
bash tests/egamesapi-bridge-adapters.sh
python3 tests/backup-archive-validation.py
python3 tests/installer-orchestration.py
```
Use [source index](../02_architecture/SOURCE_MODULE_INDEX.md) for exact test inventory.

## 4. Disposable-host integration

### Standard
Fresh supported Debian/Ubuntu VM; check-only first; consent gates; pinned eGamesAPI; verify containers/health; Nginx backup, nginx -t, reload; public Server header; reboot persistence.

### Extended
Standard path first; adapter prerequisites; reviewed local MTProxyL installer; HAProxy ownership/backend/candidate checks; skipped optional stages; WARP/MASQUE consent, read-back and routing.

### Cascade A
Only Entry stages; no Panel/Node install; no inbound/outbound/firewall mutation; verify preparation and backup.

### Cascade B
Panel, DB, cache, Nginx, subscription page and local Node healthy; Nginx hardening; no duplicate Node; no automatic SS bridge; adapter and optional-stage behavior.

## 5. Backup acceptance
- Dry-run creates no directory or archive.
- Output and browse directories are independently configurable.
- Archive names are unique; old archives are not overwritten/deleted.
- List shows metadata and structural-validation result.
- Validation rejects traversal, out-of-scope paths, duplicate entries, unsafe links, special files and privileged bits.
- Restore requires confirmation and creates a pre-restore archive.
- Restore is tested only on disposable filesystems/VMs.
- Selecting/listing an archive without restore must not change files.
- PostgreSQL/Valkey volume data is not reported as restored.

## 6. CLI/menu/failure tests
Check invalid input, EOF, cancel, required-stage refusal, optional skip, non-mutating check/dry-run, bootstrap states, unavailable HAProxy backend, Nginx rollback, unknown eGamesAPI source context and safe bridge teardown.

## 7. Stop conditions
Stop on unexpected listener ownership, failed health checks, unknown config context, archive validation error, partial restore, source drift or unexpected profile stage.

## 8. Current status
No new live VPS acceptance is implied by this documentation change. Check workflow status for the exact target SHA before marking CI PASS.
