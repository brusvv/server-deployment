# Remnawave Panel API authentication

## Purpose

Server Deployment uses **one shared API token** for its Remnawave integrations. The token is named `server-deployment`, stored once at:

```text
/var/lib/server-deployment/remnawave/api.json
```

The same credential is consumed by Config Profile management, Server RU Guard, WARP/MASQUE, Client Whitelist, Client Host Inspector, Subscription Settings and Domain Route Inspector. Individual modules request only the part of the shared token contract they need; they do not create new tokens.

The eGamesAPI credentials remain separate. In the pinned eGamesAPI 3.8.4 installer, eGamesAPI creates:
- `remnawave-reverse-proxy`: its own management API token with wildcard scope `["*"]`, 3650-day expiry, stored at `/opt/remnawave/token` with mode `0600`;
- `subscription-page`: a separate token for the eGamesAPI Subscription Page, with its own Subscription Page / subscription / metadata / user-lookup scopes, 3650-day expiry, stored in the eGamesAPI compose configuration.

Both belong to eGamesAPI. Server Deployment neither borrows nor revokes them. In particular, it does not reuse the wildcard management token because that would discard the least-privilege boundary of the `server-deployment` token.

## Lifecycle

1. Install and start the Remnawave Panel through the selected eGamesAPI flow. API-token provisioning cannot run before the Panel API is available.
2. During the pinned eGamesAPI combined Panel + Node install, Server Deployment's verified compatibility hook runs immediately after the eGamesAPI Subscription Page token has been created. At that point the installer still holds the one-time ADMIN JWT returned during Panel registration.
3. The hook passes that JWT to `lib/remnawave_api.py configure-from-admin-jwt` through stdin (never argv or an environment variable). The helper checks the ADMIN role claim and uses the JWT only in memory to create the scoped `server-deployment` token; it does not ask for the administrator password a second time.
4. The hook is applied to the pinned eGamesAPI Caddy and Nginx install modules. The prefill patcher requires the exact reviewed source anchor and fails closed if it changes. If automatic token provisioning fails at runtime, eGamesAPI installation continues with a warning; the token can be configured later from **Manage server → API**.
5. When configuring manually or after a missed hook, the helper asks for one administrator login and hidden password, sends `POST /api/auth/login`, requires the returned access-token payload to identify the role as `ADMIN`, and keeps that short-lived administrator JWT only in memory.
4. It reads the deployed Panel's `GET /api/tokens/scopes` catalog. It resolves the exact endpoint scopes below by resource, HTTP method, path and scope key. Missing, ambiguous or changed entries fail closed; the helper never falls back to wildcard or resource-wide permissions.
5. It creates one token using `POST /api/tokens` with name `server-deployment`, expiry 365 days, and the exact ten scopes listed below.
6. The newly issued token must pass read checks for Config Profiles, Subscription Templates, Hosts, Subscription Settings and Nodes before it is saved to the shared state file.
7. If validation or local persistence fails, the helper attempts to revoke the newly created token with the in-memory administrator JWT. The administrator password and JWT are never persisted.
8. Previously issued **Server Deployment-managed** per-feature tokens found in the known legacy state files are treated as migration candidates. They are revoked only after the replacement shared token has passed validation and has been stored. The helper does not revoke tokens that are not marked `tokenSource=server-deployment`. If revocation fails, the warning identifies the token UUID so it can be revoked from Remnawave Settings → API Tokens.
9. Subsequent modules validate and reuse the canonical token. Re-entering a module does not mint another token.

The JWT role-claim check is a guard, not local signature verification. The Panel validates issued API tokens when actual API requests are made.

## Exact permission audit

The shared token contract contains ten fine-grained endpoint scopes:

| Scope | Required operation | Consumer |
|---|---|---|
| `config-profiles:list` | `GET /api/config-profiles` | Xray inbound manager, Server RU Guard, WARP/MASQUE, Route Inspector |
| `config-profiles:get` | `GET /api/config-profiles/{uuid}` | Xray inbound manager, Server RU Guard, WARP/MASQUE; Route Inspector profile detail |
| `config-profiles:update` | `PATCH /api/config-profiles` | Xray inbound manager, Server RU Guard, WARP/MASQUE |
| `subscription-template:list` | `GET /api/subscription-templates` | Client Whitelist |
| `subscription-template:get` | `GET /api/subscription-templates/{uuid}` | Client Whitelist |
| `subscription-template:update` | `PATCH /api/subscription-templates` | Client Whitelist |
| `hosts:list` | `GET /api/hosts` | Client Host Inspector |
| `subscription-settings:get` | `GET /api/subscription-settings` | Response Rules / HWID settings |
| `subscription-settings:update` | `PATCH /api/subscription-settings` | Response Rules / HWID settings |
| `nodes:list` | `GET /api/nodes` | Domain Route Inspector |

The token deliberately does **not** receive:

- `*`, resource-wide `:read` / `:write`, or any wildcard permission;
- `users:list` — Route Inspector can operate without optional user context;
- `config-profiles:get-computed` — Route Inspector can read profile detail through `config-profiles:get`;
- `hosts:update`, Node update/disable/delete scopes, or permissions to modify Internal Squads or Hosts;
- User, subscription or other Panel administration scopes not listed above.

The shared token has write access only to the three API areas that Server Deployment actually manages: Config Profiles, Subscription Templates and Subscription Settings. Hosts and Nodes are read-only. A consumer may call only its own documented endpoints; the fact that the credential is shared does not make those modules call unrelated APIs.

The code treats the scope catalogue as the source of supported permission identifiers. The exact scope contract is tested offline against fixtures, but a live acceptance against the deployed Panel version is still required to confirm that the Panel advertises and enforces every expected permission. The setup fails closed if it does not.

## Token name, storage and secrecy

- Panel token name: `server-deployment`.
- Lifetime requested: 365 days.
- Canonical state file: `/var/lib/server-deployment/remnawave/api.json`.
- Parent directory: `0700`; credential file: `0600`.
- Writes are atomic via a temporary file and `os.replace`.
- Symlinked state files and files with group/other permissions are rejected.
- The token secret is never printed or written to an installer log.
- The administrator password and JWT are never saved.
- State remains outside the repository and must never be placed in source control, examples, shared archives or logs.

## Local and remote Panel URL policy

- Local Backend URLs may use plain HTTP only for loopback hosts (`localhost`, loopback IPv4 or `::1`).
- Non-loopback API URLs must use HTTPS.
- URL credentials, path, query and fragment are rejected.
- Requests to a local Backend include the headers required by the Remnawave ProxyCheckMiddleware flow: `X-Forwarded-For: 127.0.0.1`, `X-Forwarded-Proto: https`, `X-Remnawave-Client-Type: browser`.
- Those forwarded headers are not spoofed for a remote HTTPS URL; the configured reverse proxy owns them.

## Legacy per-feature credential migration

The previous implementation stored separate tokens in:

```text
/var/lib/server-deployment/remnawave/client-whitelist-api.json
/var/lib/server-deployment/remnawave/client-host-inspector-api.json
/var/lib/server-deployment/remnawave/route-inspector-api.json
/var/lib/server-deployment/remnawave/subscription-settings-api.json
```

After the new `server-deployment` token has been validated and stored, the helper attempts to revoke older tokens from these paths and from the prior canonical Config Profiles state. It removes a legacy local file only after successful remote revocation. If a legacy file remains, inspect its warning and the token list in Panel before deleting or revoking it manually.

Only records explicitly marked `tokenSource=server-deployment` are eligible. Manually supplied tokens and eGamesAPI credentials are untouched. This migration does not alter any Remnawave Config Profile, Host, Node, Squad or subscription object.

## Install-time behavior

The verified eGamesAPI hook creates the shared token during the combined Panel + Node install for both supported frontends. The generic `api` stage later verifies and reuses it; it does not mint another token. If the hook failed or was unavailable (for example, an already-installed Panel predating this integration), use **Manage server → API** to create or repair the shared token. Extended+ still requires a valid token before Routing & Protection.

The same setup can be run later from **Manage server → API**:

```bash
sudo python3 lib/remnawave_api.py configure
```

Feature-specific menu entries are compatibility entry points to this same setup. They do not create per-feature tokens.

Check-only and dry-run modes never mint a token. A real interactive setup requires a controlling TTY.

## Removal

Both Server Deployment removal modes delete the configured `STATE_DIR` (default `/var/lib/server-deployment`), including the canonical Remnawave API credential. Remote Config Profiles, Hosts, Node settings, Squads or subscriptions are not automatically reverted by local removal; reverse those integrations separately before destroying the Panel.

When `SD_REMNAWAVE_API_STATE_FILE` explicitly points outside `STATE_DIR`, that external path is not part of the automatic removal allowlist and must be reviewed separately.

## Test coverage and live acceptance

Automated tests cover:
- administrator login and one-token creation with the exact ten-scope union;
- rejection of wildcard, resource-wide and extra optional permissions;
- one shared credential file used by all module consumers;
- token reuse without a second login or token mint;
- revocation of old Server Deployment-managed per-feature tokens after successful migration;
- secret-safe output, 0700/0600 storage and rollback after validation/persistence failures;
- local/remote URL validation and proxy-header policy.

Mocked tests do not prove live Panel enforcement. On the disposable VM, the acceptance must confirm successful creation of one `server-deployment` token, its exact expiry and scope list, successful API reads across the five resources, and denial of Host/Node mutation or unlisted endpoints. The eGamesAPI Subscription Page credential must remain unchanged.
