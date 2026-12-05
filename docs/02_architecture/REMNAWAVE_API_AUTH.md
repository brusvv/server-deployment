# Remnawave Panel API authentication

## Purpose

Server Deployment has multiple integrations that need an authenticated Remnawave Panel API connection. The API token lifecycle belongs in one shared library, not inside an individual feature such as WARP/MASQUE.

The shared entry point is `lib/remnawave_api.py`. Current and planned consumers include:
- WARP/MASQUE Config Profile operations;
- future Routing & Protection profile/list management;
- future guarded migration and reconciliation tools.

The eGamesAPI Subscription Page token is a separate credential for the subscription-page service. It is created during the eGamesAPI install flow and stored in its Compose configuration. Server Deployment does not extract, reuse or overwrite it.

## Lifecycle

1. After eGamesAPI exits, `checks/remnawave-container-audit.sh` verifies that the Panel and supporting services are running and their required health checks are healthy.
2. Nginx hardening is applied and verified.
3. The optional `api` stage asks for explicit opt-in. It skips on headless/non-TTY runs or when declined.
4. When accepted, the operator enters a Panel administrator username and hidden password.
5. The helper posts to `/api/auth/login`, checks that the returned access-token payload carries `role=ADMIN`, then creates a Server Deployment API token through `POST /api/tokens`.
6. The new token is immediately tested using `GET /api/config-profiles`.
7. Only after that request succeeds is the credential saved to shared local state.
8. WARP and future integrations reuse the same validated credential. An explicit 401/403 may trigger re-authentication; timeouts and server errors do not cause unnecessary token minting.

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

## Token permissions and expiry: explicit trade-off

The implementation follows the token-creation payload already present in the WARP feature branch, generalized under the token name `server-deployment-api`:

```json
{
  "name": "server-deployment-api",
  "expiresInDays": 3650,
  "scopes": ["*"]
}
```

This requests wildcard/full API scopes and a 3650-day lifetime. It is a long-lived high-privilege credential and is not least-privilege. The code prints a warning before creating it. Do not silently interpret it as a restricted integration token.

Before a production release, inspect the OpenAPI/schema for the exact deployed Remnawave version and determine whether fine-grained scopes can cover each consumer. If supported, split credentials by consumer or narrow scopes and reduce expiry. The current helper intentionally keeps the payload compatible with the source branch until that API contract is verified against the target version.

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
