# Security: MFA, password reset, audit log and sessions (E24)

This document is the reference for Dispatch's account-security surface. It
covers what is stored, which state machine a login walks, what an operator can
configure and what is deliberately out of scope.

## TOTP multi-factor authentication

- **Enrollment** is self-service at `/settings/security` (API:
  `POST /api/v1/auth/mfa/enroll` then `POST /api/v1/auth/mfa/enroll/verify`).
  The server returns a base32 secret and an `otpauth://` provisioning URI
  exactly once; the UI shows both (secret and URI are copyable, and the URI can
  be rendered as a QR code by any authenticator). Confirming the first 6-digit
  code enables MFA and returns ten single-use recovery codes exactly once.
- **Storage**: the TOTP secret is Fernet-encrypted with the bootstrap
  `DISPATCH_SETTINGS_KEY` (never plaintext). Recovery codes are stored only as
  HMAC-SHA256 hashes keyed by that server-side key material, with a
  `used_at` stamp, so a stolen database alone cannot brute-force them. Without the settings key, enrollment
  fails closed with `409 settings_key_missing` instead of storing a weak secret.
- **Verification**: RFC 6238, SHA-1, 6 digits, 30-second steps, one step of
  clock skew in each direction. The highest accepted step is persisted
  (`user_mfa.last_used_step`) and a code must map to a strictly newer step, so a
  code cannot be replayed. Recovery codes are single-use and equally
  replay-proof.
- **Session state**: a login with MFA enabled creates a session whose
  `mfa_verified_at` is NULL. Only the challenge endpoints, `/auth/mfa`,
  `/auth/me`, logout, CSRF and own-session management are reachable until the
  challenge succeeds (`403 mfa_required` elsewhere). Completing it stamps the
  session and clears any setup restriction. Enabling MFA also revokes every
  other session; disabling it revokes everything but the current session.
- **Throttling**: challenge and disable attempts are counted per user + source
  IP in the same in-process throttle as password login (5 failures, 60-second
  lockout), and lockouts are audited.
- **Admin reset**: an instance admin can call
  `POST /api/v1/admin/users/{id}/mfa/reset` (UI: Users → Reset MFA) when a user
  loses both authenticator and recovery codes. It removes MFA, revokes every
  session and is audited.

### Enforcement policy

`mfa_enforcement` (Settings → Security) is one of:

| Value | Who must use MFA |
| --- | --- |
| `off` (default) | Nobody; enrollment stays optional. |
| `admins` | Instance administrators only. Workspace/project roles are not instance identities, so they are not targeted separately. |
| `all` | Every user. |

`mfa_grace_days` (default 7, 0–90) starts on the first successful interactive
login under the policy. Inside the window the session is normal but the login
response and `/auth/mfa` carry `mfa_grace_expires_at` (the UI shows a warning).
After it, the session is restricted to MFA management (`403
mfa_setup_required` elsewhere) until enrollment completes. `0` restricts
immediately.

API tokens are a separate credential and are **not** challenged for MFA. A
read/write token keeps working under any enforcement policy; MFA protects
interactive (cookie) sessions.

### OIDC handoff

OIDC sign-in establishes the same session record as password login. If the
provisioned user has MFA enabled, the callback redirects to
`/login?mfa=1&next=...` and the TOTP/recovery challenge completes there. If an
enforcement policy applies and the grace window has lapsed, the callback
redirects to the restricted security page. The issuer is never asked for a
second factor: MFA is Dispatch-local, layered on top of SSO.

## Self-service password reset and invitations

The email primitives come from EAB-86; the web pages exist at
`/forgot-password`, `/reset-password#token=...` and
`/accept-invitation#token=...` (fragments keep the bearer out of server logs
and Referer headers).

- Request is `POST /auth/password-reset/request`, always `202 accepted` with
  the same body whether or not the account exists (enumeration resistance),
  and is speed-bumped per source IP.
- Only SHA-256 of the 32-byte token is stored, with purpose and expiry (60
  minutes for reset, 7 days for invitation); redemption locks the row, is
  single-use and validates the password policy before consuming it.
- A completed reset revokes every session. An invitation only sets the first
  password for a passwordless account; an account that already has one is
  refused.

## Security audit log

`security_event` is a dedicated append-only table, deliberately separate from
the business `activity_event` feed (which stays task/project history). Each row
records the event type, outcome (`success`, `failure`, `denied`, `info`), the
subject user, the actor, source IP/user agent, request id and a small redacted
JSON detail document.

Recorded families: password and OIDC login outcomes, logout, MFA
enroll/enable/challenge/disable/regeneration/admin reset, password change,
password-reset request/confirm, invitation send/accept, session revoke and
revoke-all (self and admin), API token create/revoke, runtime settings updates
and admin user create/update/password reset.

Redaction happens before insert: keys matching password/token/secret/hash/code/
cookie/authorization/CSRF/TOTP/recovery/credential/key are dropped, values are
limited to scalars or short string lists, and text is truncated to 200
characters. Credentials are never passed in the first place; the filter is the
second line of defence and is unit-tested.

Instance admins read it at `/security-audit` (API
`GET /api/v1/admin/security-events`, filters by event type, outcome, user,
actor, since/until, cursor pagination) and export CSV or NDJSON with
`GET /api/v1/admin/security-events/export`. Exports are capped by
`security_export_max_rows` (default 50,000) and spreadsheet formula injection is
neutralized in CSV cells. Rows are retained for `security_retention_days`
(default 365; 0 keeps forever), swept by the same bounded retention loop as the
other tables.

## Session management

`/settings/security` lists the caller's live sessions (start, last seen,
expiry, IP, user agent, MFA verified) and can revoke one, all others, or all
(API: `GET/DELETE /auth/sessions...`). Admins get the same operations for any
user under `/admin/users/{id}/sessions`. Revoking the current session clears
both auth cookies.

## API/MCP surface decisions

`/auth/mfa*`, `/auth/sessions*` and every admin/audit route are session-only:
API tokens are refused by the existing forbidden-prefix rules. Consequently the
Python client's token registry and the stdio MCP server expose no MFA, session
or audit tools: an agent holding a token must not be able to enroll a factor,
read the audit log or cut browser sessions. The MCP golden surface is unchanged
and the exclusion is documented in `mcp/dispatch-mcp/README.md`.

## Deliberately deferred

- **SCIM 2.0 users/groups and role mapping**: no customer demand is proven for
  this self-hosted single-instance product, and OIDC group claims are
  intentionally ignored (roles stay database-managed). The OIDC `sub`
  provisioning plus admin UI covers onboarding. Revisit when a paying
  deployment requires automated deprovisioning.
- **Per-project token scopes**: tokens remain instance-scoped with
  read/write narrowing; project-scoped tokens are a separate design.
- **WebAuthn/passkeys, email OTP, SMS**: TOTP + recovery codes is the
  dependency-free baseline.