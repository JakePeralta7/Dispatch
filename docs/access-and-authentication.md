# Users and permissions

Dispatch is **project-private**: a project — and everything in it (tasks,
comments, attachments, activity) — is visible only to an instance admin, a
workspace owner/admin, or a project member. Anything you cannot see is
indistinguishable from something that does not exist (404); a visible project
you lack the role for returns 403 instead. Viewers are read-only.

- **Instance admins** (created at setup, via the [first-run CLI](deployment.md#first-run-the-setup-token), or by another
  instance admin) can do everything and manage user accounts.
- **Workspace roles**, ranked: owner > admin > member > viewer.
- **Project members** carry the same role scale inside their project.
- Mutations generally require member or above; viewers can read but not
  change anything.

Sessions use an HttpOnly cookie plus a CSRF token (fetch
`GET /api/v1/auth/csrf` before mutating calls). API tokens authenticate as
their owner (`Authorization: Bearer dsp_...`), are limited to read- or
write-scoped calls, and can never call instance-admin, setup, or
token-management endpoints.

## Single sign-on (OIDC, optional)

Dispatch can delegate human sign-in to an OpenID Connect issuer using the
authorization-code flow with PKCE (S256), a signed state cookie, and
`id_token` validation against the issuer's JWKS (RS256-family only,
issuer/audience/expiry/nonce checked). It is off by default and fully
issuer-agnostic: endpoints come from the operator's discovery document,
and no issuer URL is baked into the code or configuration defaults.

Configuration is UI-owned: instance admins edit it at `/settings` →
Single sign-on (or `GET/PUT /api/v1/settings`) and it is persisted in
Postgres. The login page shows a "Continue with single sign-on" button
via the public `GET /api/auth/oidc/config` probe (compat alias:
`/api/v1/auth/oidc/config`), which returns only
`{"enabled": true|false}`; with SSO disabled or incompletely configured
the login/callback endpoints answer 404 and nothing is fetched from any
issuer. Invalid stored configuration and stored secrets that cannot be
decrypted fail closed (OIDC stays disabled; no public-client downgrade).
Session and state cookies follow the Settings → Network and cookies
posture (`cookie_secure`, or auto-`Secure` on HTTPS/trusted-proxy
requests). Successful SSO sign-in sets the same session + CSRF cookies as
password sign-in.

The `DISPATCH_OIDC_*` environment variables are no longer live
configuration: a legacy value is imported once at startup from the app
process environment only (see
[Legacy runtime env import](configuration.md#legacy-runtime-env-import-one-time)), and afterwards environment changes are ignored. Compose
does not forward these legacy variables.

Provisioning model (phase 1):

- Identity is the issuer's immutable `sub` claim only. A first SSO
  sign-in creates a plain Dispatch user with **no local password**;
  returning subjects always land on that same account.
- New SSO users are never instance admins and carry no workspace or
  project roles: `is_instance_admin` and memberships stay
  database-managed, and group/role claims are ignored entirely.
- SSO accounts are **never auto-linked** to password accounts by email
  (a matching email on a different `sub` produces a distinct account,
  and the email is only stored when unused). Username collisions are
  suffixed deterministically. SSO access is additive to a user's
  project/workspace memberships exactly like any other account — grant
  memberships in the usual places after first sign-in.
- Disabled accounts fail closed at the callback (403, no session).
- Password sign-in and the change/reset flows are unchanged for
  password accounts, and password login stays as the **break-glass**
  path. An SSO-only account has no password to change (`POST
  /auth/change-password` answers `no_password_set`); an instance admin
  can set one via the usual reset-password action, which is the
  deliberate break-glass provisioning path (it revokes sessions).
- Logout is local-only: `POST /auth/logout` destroys the Dispatch
  session; the issuer session is not terminated in phase 1, so a later
  SSO sign-in may complete without re-authenticating at the issuer.

Operator checklist:

1. Register a confidential client with your issuer (authorization-code
   grant, scopes `openid profile email`) and allow exactly one redirect
   URI: the full Redirect URI value you will enter in Settings, for
   example `https://dispatch.example.test/api/auth/oidc/callback`.
   Redirect URIs must match byte-for-byte, so register the HTTPS endpoint
   exactly as you deploy it (scheme, host, and path), never a wildcard.
   The `/api/v1/auth/oidc/callback` path remains a supported compat
   alias (existing registered redirect URIs keep working).
2. Ensure bootstrap `DISPATCH_SETTINGS_KEY` is set (at least 32
   characters; see [Configuration](configuration.md)) so the client secret can be stored
   encrypted. Sign in as an instance admin, open `/settings` → Single
   sign-on, enter Enable single sign-on, Issuer URL (for example
   `https://issuer.example.test`), Client ID, Redirect URI, and Client
   secret (write-only; shows Configured once stored), then click Save
   changes. OIDC settings are request-scoped and apply without a restart
   in the single-replica app. To rotate or remove the secret later, use
   the write-only Replace (type a new value + Save) or Clear secret
   (sends an explicit null on Save) actions.
3. Sign in once with SSO, confirm the provisioned account, then grant
   workspace/project memberships (and nothing else) in-app.

## API token rotation reminders (D9)

API tokens carry rotation reminders (reminder-only: a flagged token still
authenticates exactly as before; nothing is force-expired).
`GET /api/v1/auth/tokens` adds `age_days`, `days_until_expiry` (null when
the token never expires), `rotation_due`, and `rotation_reasons` to each
token: `age_exceeded` at 90+ days old, `expiring_soon` when a token
expires within 30 days, and `expired` when its expiry has passed
(informational — expired tokens were already rejected by validity and
still are). Expiry is optional: creation accepts an `expires_at`
(optional, default never-expires) alongside name and scopes. The age
basis is the token row's `created_at`; Dispatch has no in-place rotation,
so rotating means creating a new token and revoking the old one — the new
token's clock starts at zero and its badge clears. The API tokens
settings page shows a warning "Rotation due" badge naming the reason(s)
for live tokens flagged due.
