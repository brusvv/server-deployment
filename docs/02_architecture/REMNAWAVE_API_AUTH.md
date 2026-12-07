# Remnawave Panel API authentication

## Purpose

Server Deployment manages Remnawave API credentials in one helper, `lib/remnawave_api.py`, but keeps tokens **separate by consumer and permission boundary**. The fact that token lifecycle code is shared does not mean that consumers share one token.

Active token consumers:

- **Config Profiles token** — Server Xray RU Guard and WARP/MASQUE. It can list/read/update Config Profiles only.
- **Client Whitelist token** — Subscription Template list/detail/update only. It does not reuse the Config Profiles token.
- **Client Host Inspector token** — read-only Host discovery for the Client Whitelist Xray dynamic-outbound preflight. It has only the `hosts:list` scope.
- **Route Inspector token** — read-only Node and Config Profile discovery. Optional read scopes enrich the display when the deployed Panel advertises them.
- **eGamesAPI Subscription Page token** — separate credential owned by eGamesAPI; Server Deployment never extracts or reuses it.

Migration/reconciliation are not automatically granted API access. Add a new consumer only after auditing its actual method/path calls and defining an exact least-privilege contract.

## Lifecycle

1. After eGamesAPI exits, `checks/remnawave-container-audit.sh` verifies that the Panel and supporting services are running and their required health checks are healthy.
2. Nginx hardening is applied and verified.
3. The generic `api` stage configures the Config Profiles token. This stage is optional in Standard/Extended profiles, but **mandatory in Extended+** because Xray Server RU Guard needs it.
4. When accepted, the operator enters a Panel administrator username and hidden password.
5. The helper posts to `/api/auth/login`, checks that the returned access-token payload carries `role=ADMIN`, then creates a Server Deployment API token through `POST /api/tokens`.
6. The Config Profiles token is validated using `GET /api/config-profiles` before it is saved.
7. WARP/MASQUE and Xray Server RU Guard use this Config Profiles token; they do not get Subscription Template permissions.
8. Extended+ Routing & Protection separately creates/validates the dedicated Client Whitelist token and the read-only Client Host Inspector token before template preview/apply.
9. Route Inspector has its own read-only token setup and state file.
10. If validation or local persistence fails after a remote token has been minted, the helper attempts `DELETE /api/tokens/{uuid}` with the still-in-memory administrator JWT. If cleanup itself fails, it reports the token UUID without printing the one-time token secret and preserves the original setup error.

This role-claim check is a guard, not JWT signature verification. The Panel validates each issued API token on actual API calls.

## Storage and logging

Default managed state files:

```text
/var/lib/server-deployment/remnawave/api.json
/var/lib/server-deployment/remnawave/client-whitelist-api.json
/var/lib/server-deployment/remnawave/client-host-inspector-api.json
/var/lib/server-deployment/remnawave/route-inspector-api.json
```

- Parent directory: `0700`.
- Credential files: `0600`.
- Writes are atomic via a temporary file and `os.replace`.
- Symlinked state files and files with group/other permissions are rejected.
- API tokens are never printed.
- Install-time prompts and API setup output are sent directly to `/dev/tty`, outside the installer's `tee` log stream.
- The Config Profiles path can be overridden with `SD_REMNAWAVE_API_STATE_FILE`; the other consumer state paths have their own CLI `--state-file` override.

State is kept outside the repository. The default project backup excludes the default `STATE_DIR`; keep it that way. Never put tokens in source control, configuration examples, shared archives or logs.

## Supported Panel version

The supported baseline for this project is **Remnawave Panel 3.0.0 or newer**. Compatibility with Panel 2.x is intentionally out of scope and will not be tested. The API-token scope catalog is documented by the Remnawave SDK as part of the API scope model introduced in v2.8.0; the project uses the newer 3.x Panel baseline. The installer does not silently downgrade permissions for older Panels.

## Token permissions and expiry

Before minting a token, the helper queries the deployed Panel's administrator-only `GET /api/tokens/scopes` catalog. It resolves endpoint permissions by exact resource + HTTP method + path + key, requires a unique catalog entry for every required operation, and fails closed if the catalog is missing, ambiguous or does not advertise the expected granular scope. It never falls back to `*` or resource-wide read/write scopes.

The current contracts are:

| Token | Consumer(s) | Required endpoint scopes |
|---|---|---|
| `server-deployment-api` | Server RU Guard, WARP/MASQUE | `config-profiles:list`, `config-profiles:get`, `config-profiles:update` |
| `sd-client-whitelist` | Client Whitelist | `subscription-template:list`, `subscription-template:get`, `subscription-template:update` |
| `sd-client-host-inspector` | Client Whitelist Host binding preflight | `hosts:list` |
| `sd-route-inspector` | Domain Route Inspector | `nodes:list`, `config-profiles:list`; optional exact read-only scopes for profile details/computed config and users only when advertised |

Client Whitelist uses these calls:

- `GET /api/subscription-templates` — list templates;
- `GET /api/subscription-templates/{uuid}` — read a selected template;
- `PATCH /api/subscription-templates` — update only selected subscription templates.

The separate Client Host Inspector token uses only:

- `GET /api/hosts` — read Host-to-Xray-template assignment, enabled/visible state, Node/inbound binding and subscription-type exclusions.

Its token is stored separately in `client-whitelist-api.json`; the Host Inspector token is stored in `client-host-inspector-api.json`. Both consumers and exact scope lists are checked before reuse. Neither token can be reused as a Config Profiles token, and the Host Inspector token cannot modify Hosts, templates, Config Profiles or users. Config Profile credentials do not inherit Subscription Template or Host scopes. Route Inspector has its own state file and read-only contract.

The token lifetime is 365 days. The Config Profiles token payload is equivalent to:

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

The dedicated Client Whitelist token payload is equivalent to:

```json
{
  "name": "sd-client-whitelist",
  "expiresInDays": 365,
  "scopes": [
    "subscription-template:list",
    "subscription-template:get",
    "subscription-template:update"
  ]
}
```

Tests verify exact scope mapping, separate state files, no wildcard/broad grants, rejection of a template-only token for Config Profile calls, token secrecy, secure storage and rollback after validation/persistence failures.

These tests use a mocked scope catalog. **Disposable-Panel acceptance is still required** to prove that the supported live Panel build publishes the expected entries, accepts each token payload, enforces the intended denied operations and preserves correct read-back/rollback behavior. A live result must be attached to the exact source SHA. The project baseline is Panel 3.0.0 or newer; Panel 2.x is out of scope.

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

The Config Profiles `api` stage runs after the Remnawave container audit and Nginx hardening. It is optional in Standard/Extended profiles and in the Cascade Exit profile, but Extended+ declares it mandatory. Declining it or running without a controlling TTY stops Extended+ before Routing & Protection; the installer must not report Extended+ as successfully deployed.

The dedicated Client Whitelist and Client Host Inspector tokens are configured inside the mandatory Extended+ Routing & Protection stage, after the RU-zone/DLC preparation and before template preview/apply. The Host Inspector token is used only when checking a Remnawave-generated Xray `proxy` outbound. If either token setup or validation fails, the stage stops before any template PATCH, Config Profile PATCH or nftables apply.

Route Inspector credentials are separate and configured from its management/read-only workflow. Check-only and dry-run modes do not mint or update credentials.

The eGamesAPI Subscription Page credential is not modified by any of these flows.

## Removal

Both Server Deployment removal modes delete the configured `STATE_DIR` (default `/var/lib/server-deployment`), which includes the managed Config Profiles, Client Whitelist, Client Host Inspector and Route Inspector credentials:
- component removal deletes the Server Deployment state along with local component paths;
- self-removal deletes the configured project state and logs while preserving the backup directory.

When `SD_REMNAWAVE_API_STATE_FILE` explicitly points outside `STATE_DIR`, that external path is intentionally not part of the automatic removal allowlist and must be removed separately after review.

The removal notices identify the managed Remnawave API credentials as data being deleted. Remote Config Profiles or Node settings are not automatically reverted by local removal; disable or reverse those integrations separately before destroying the Panel.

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
