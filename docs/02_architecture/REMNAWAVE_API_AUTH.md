# Remnawave Panel API authentication

## Purpose

Server Deployment has multiple integrations that need an authenticated Remnawave Panel API connection. The API token lifecycle belongs in one shared library, not inside an individual feature such as WARP/MASQUE.

The shared entry point is `lib/remnawave_api.py`. The current runtime consumer of the shared Config Profile token is WARP/MASQUE. The API setup/manage stage creates and validates the credential; it is not a separate feature consumer. Routing Protection, migration and reconciliation are future consumers only: do not assume they currently use this token or require additional scopes.

The eGamesAPI Subscription Page token is a separate credential for the subscription-page service. It is created during the eGamesAPI install flow and stored in its Compose configuration. Server Deployment does not extract, reuse or overwrite it.

## Lifecycle

1. After eGamesAPI exits, `checks/remnawave-container-audit.sh` verifies that the Panel and supporting services are running and their required health checks are healthy.
2. Nginx hardening is applied and verified.
3. The optional `api` stage asks for explicit opt-in. It skips on headless/non-TTY runs or when declined.
4. When accepted, the operator enters a Panel administrator username and hidden password.
5. The helper posts to `/api/auth/login`, checks that the returned access-token payload carries `role=ADMIN`, then creates a Server Deployment API token through `POST /api/tokens`.
6. The new token is immediately tested using `GET /api/config-profiles`.
7. Only after that request succeeds is the credential saved to shared local state.
8. WARP/MASQUE reuses the validated credential. An explicit 401/403 may trigger re-authentication; timeouts and server errors do not cause unnecessary token minting.
9. If validation or local persistence fails after the remote token has been minted, the helper attempts `DELETE /api/tokens/{uuid}` with the still-in-memory administrator JWT. If cleanup itself fails, it reports the token UUID without printing the one-time token secret and preserves the original setup error.

This role-claim check is a guard, not JWT signature verification. The Panel validates the issued API token on actual API calls.

## Storage and logging

Default shared state:

```text
/var/lib/server-deployment/remnawave/api.json
```

- Parent directory: `0700`.
- Credential file: `0600`.
- Writes are atomic via a temporary file and `os.replace`.
- Symlinked state files and files with group/other permissions are rejected.
- The API token is never printed.
- The install-time prompt and API setup output are sent directly to `/dev/tty`, outside the installer's `tee` log stream.
- Override the path with `SD_REMNAWAVE_API_STATE_FILE`.

State is kept outside the repository. The default project backup archives application/config paths and does not include the default `STATE_DIR`; keep it that way. Never broaden backup scopes to include this file in archives intended for sharing, and never put it in source control, configuration examples or logs.

## Supported Panel version

The supported baseline for this project is **Remnawave Panel 3.0.0 or newer**. Compatibility with Panel 2.x is intentionally out of scope and will not be tested. The API-token scope catalog is documented by the Remnawave SDK as part of the API scope model introduced in v2.8.0; the project uses the newer 3.x Panel baseline. The installer does not silently downgrade permissions for older Panels.

## Token permissions and expiry

The helper now queries the deployed Panel's administrator-only `GET /api/tokens/scopes` catalog before minting a token. It resolves the fine-grained permissions for the operations currently used by WARP/MASQUE:

- `GET /api/config-profiles` — list profiles;
- `GET /api/config-profiles/{uuid}` — read a selected profile;
- `PATCH /api/config-profiles` — update the profile configuration.

The expected scope keys are `config-profiles:list`, `config-profiles:get` and `config-profiles:update`. The implementation uses the keys advertised by the running Panel, verifies that each required method/path has exactly one catalog entry, and refuses to mint a token if the catalog is missing, ambiguous or does not expose a fine-grained permission. It never falls back to `*` or a resource-wide write permission. The catalog response is grouped by resource and contains endpoint entries with `key`, `method` and `path`; this matches the Panel's scope-catalog contract. The installer checks the exact endpoint-to-scope mapping instead of trusting a hard-coded grant list. It does not attempt to support pre-3.0 Panels.

The token lifetime is now 365 days rather than 3650. The current payload is therefore equivalent to:

```json
{
  "name": "server-deployment-api",
  "expiresInDays": 365,
  "scopes": [
    "config-profiles:list",
    "config-profiles:get",
    "config-profiles:update"
  ]
}
```

The shared token currently covers Config Profile operations used by WARP/MASQUE only. A source audit of the current branch found no active Routing Protection consumer of this shared token; its API integration remains future work. When Routing & Protection or another consumer is implemented, its exact API methods and required scopes must be added explicitly with tests; do not broaden this token pre-emptively. The eGamesAPI Subscription Page credential remains separate. If the deployed Panel does not expose the required scope catalog, this optional API setup fails closed and the base installation remains intact. Disposable-Panel acceptance is still required on the Panel 3.x version selected for the supported install path. There is no acceptance requirement for Panel 2.x.

## URL and proxy policy

- Local Backend URLs may use plain HTTP only for loopback hosts (`localhost`, loopback IPv4, or `::1`).
- Non-loopback API URLs must use HTTPS.
- URL credentials, path, query and fragment are rejected.
- The direct loopback Backend requests include the headers required by the existing eGamesAPI/Remnawave ProxyCheckMiddleware flow:
  `X-Forwarded-For: 127.0.0.1`, `X-Forwarded-Proto: https`, `X-Remnawave-Client-Type: browser`.
- Those forwarded headers are never spoofed for a remote HTTPS URL; the remote reverse proxy owns them.

## Legacy WARP migration

The previous WARP implementation stored its Panel token under the WARP state directory in `panel-api.json`.

On first use, the common helper:
- migrates only files with `tokenSource=server-deployment`;
- validates the token against `GET /api/config-profiles`;
- writes it to the shared API state before removing the old copy;
- leaves manually supplied/unmanaged tokens alone.

A transient API error aborts the migration and preserves the legacy file. A rejected token is not promoted.

## Install-time behavior

The shared API stage is optional and is placed after the Remnawave container audit and Nginx hardening. Declining it, running without a controlling TTY, or a token-setup failure does not invalidate an otherwise successful base Remnawave installation. It can be configured later through:

```bash
sudo ./manage.sh
# Manage server → Shared Remnawave API credentials
```

Check-only and dry-run modes do not create or update credentials.

## Removal

Both Server Deployment removal modes delete the configured `STATE_DIR` (default `/var/lib/server-deployment`), which includes the shared API credential:
- component removal deletes the Server Deployment state along with local component paths;
- self-removal deletes the configured project state and logs while preserving the backup directory.

When `SD_REMNAWAVE_API_STATE_FILE` explicitly points outside `STATE_DIR`, that external path is intentionally not part of the automatic removal allowlist and must be removed separately after review.

The removal notices explicitly identify the shared API token as data being deleted. Remote Config Profiles or Node settings are not automatically reverted by local removal; disable or reverse those integrations separately before destroying the Panel.

## Test coverage

Fast tests cover:
- local/remote URL validation and proxy headers;
- administrator login and token-creation payload;
- token secrecy and 0700/0600 storage;
- token reuse and explicit authentication-failure refresh;
- no re-issue on transient network/server failures;
- migration of project-managed WARP tokens and rejection of unmanaged tokens;
- headless optional-stage skip;
- the API stage's order after Panel readiness.

A live acceptance test against the pinned Remnawave Panel API is still required. It must confirm token creation, the exact scopes/expiry behavior, token reuse, and that the eGamesAPI Subscription Page credential remains untouched.


## Token lifecycle rollback contract

Token creation is a remote side effect and is treated as a small transaction:
- the Panel response must include both the token UUID and the one-time token secret;
- if the UUID is present but the secret is missing, immediate revocation is attempted;
- after token creation, Config Profile list validation must succeed before the credential is persisted;
- a validation or persistence failure triggers a DELETE rollback using the administrator JWT;
- a failed rollback is surfaced as a warning containing the UUID only; the original setup failure remains the primary error;
- the administrator JWT is held in memory only and is never written to shared state;
- token-management calls use `X-Remnawave-Client-Type: browser`; forwarded-IP/proto headers are added only for loopback requests.

Automated tests cover the rollback paths and secret-safe warning behavior. They do not prove that a live Panel accepts the DELETE request or that a process crash between remote minting and local persistence is recovered automatically.
