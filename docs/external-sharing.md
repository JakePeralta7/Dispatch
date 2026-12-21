# External sharing: guests and public links (E19)

This document describes Dispatch's external-collaboration surface: workspace
**guests** (project-scoped people) and **public read-only share links** for a
project, board or task, plus the portal-lite page that renders them.

## Guests

A guest is an ordinary `WorkspaceMember` row whose role is `guest`, combined
with explicit `ProjectMember` grants:

| Piece | Value | Meaning |
| --- | --- | --- |
| `workspace_member.role` | `guest` | Ranks **below viewer**: no workspace-wide reads or management. |
| `project_member.role` | `viewer` | Read-only access to that one project. |
| `project_member.role` | `commenter` | Read plus posting/editing their own comments. |

What a guest can reach is exactly the set of granted projects (and the tasks,
comments, attachments and activity inside them). Project export requires
`member`, so guests do not get it. The role cap in `app.services.authz`
applies at read time too, so even a stale project row that says
`member`/`admin`/`owner` resolves to at most `commenter`; project deletion
checks the capped role as well. Intake-form submission history is member+
for guests (it can hold free-text answers and contact data), and personal
account surfaces (sessions, password, personal API tokens) stay the user's
own without exposing workspace data.

Guests **cannot**:

- see other projects -- granted or not, in the same workspace or any other
  (ungranted projects are the uniform 404);
- list workspace members, manage members or roles, read workspace settings,
  goals/portfolios, workspace dashboards, custom-field libraries, template
  libraries, automations or the security audit log (workspace-wide reads are
  viewer+);
- create or revoke share links, create projects, or manage project members;
- be granted `member`/`admin`/`owner` project roles, and cannot be made a
  workspace `guest` with a surviving write grant (conversion caps existing
  project rows at `commenter`).

Creating a project never grants guests anything. Membership changes are the
only path that adds or removes access, and they are explicit.

Management lives under workspace administration (`/workspaces/{id}/settings`):

| Route | Purpose |
| --- | --- |
| `GET /api/v1/workspaces/{workspace_id}/guests` | List guests with grants (admin+). |
| `POST /api/v1/workspaces/{workspace_id}/guests` | Invite an existing user as a guest with grants; `send_invitation` queues the existing invitation email for passwordless users. |
| `GET /api/v1/workspaces/{workspace_id}/guests/{user_id}` | One guest and grants. |
| `PATCH /api/v1/workspaces/{workspace_id}/guests/{user_id}` | Replace the whole grant set. |
| `DELETE /api/v1/workspaces/{workspace_id}/guests/{user_id}` | Remove the guest and every grant. |
| `PUT /api/v1/workspaces/{workspace_id}/guests/{user_id}/projects/{project_id}?access=read\|comment` | Grant or change one project. |
| `DELETE /api/v1/workspaces/{workspace_id}/guests/{user_id}/projects/{project_id}` | Remove one grant. |

A user who already has a non-guest workspace membership is refused
(`409 member_exists`): converting means removing that membership first, so a
normal member is never silently downgraded (or a guest silently upgraded).
Accepting an invitation records `guest.accept` for every workspace where the
user is a guest.

## Public share links

A ShareLink is a bearer capability for exactly one target:

- `project` -- the whole project (tasks, boards, statuses as a read-only list);
- `board` -- one board of the project;
- `task` -- one task of the project.

Creation is project admin+ and lives under
`/api/v1/projects/{project_id}/share-links` (list/get/create/revoke are
admin+). The token is a 256-bit URL-safe secret shown **once** in
the create response; only its SHA-256 hex is stored (`token_hash`), with a
short display `token_prefix`.

| Property | Behaviour |
| --- | --- |
| Expiry | Optional `expires_at`; checked on every access. |
| Revocation | `DELETE .../share-links/{id}`, idempotent; every later access is 404. |
| Password | Optional 8-128 character password, stored as an Argon2id hash. A correct check mints a 2-hour HMAC unlock token bound to the link id, its token digest and its current password hash, sent in the `X-Share-Unlock` header (never the URL). Changing the password or rotating the link invalidates outstanding unlock tokens; a process restart asks again. |
| Constant-time check | The presented token is re-hashed and compared with `hmac.compare_digest`. |
| Uniform 404 | Unknown, malformed, revoked, expired, archived project, deleted board/task/workspace all return the same 404 body. |
| Rate limits | Bounded in-process sliding window: 60 reads/minute and 10 password attempts/5 minutes per link prefix + source address; over budget is `429 rate_limited`. Single-replica by deployment contract, like the login/form throttles. |
| Audit | `share.create`, `share.view`, `share.password_failure`, `share.revoke`, `share.expired_access` and `share.denied` (revoked/unavailable target) go to the security log with no token, password or hash. Unknown-token guesses are not audited (unbounded anonymous noise). |

Public endpoints (no session, no cookie; the token is the only authorization):

- `GET /api/v1/public/shares/{token}` -- sanitized payload;
- `POST /api/v1/public/shares/{token}/unlock` -- password check (the second
  non-Bearer CSRF exemption, scoped by path pattern).

Sanitized payloads contain project name/key/description, board and status
names, and task key/title/description text/status/priority/due date/assignee
**display name**. They never contain internal ids, comments, attachments,
custom fields, emails, usernames, watchers or any other project. Listings are
capped at 200 tasks (and 50 subtasks) with a `truncated` flag. Archived
projects and soft-deleted targets read as unavailable (404). The portal-lite
page is `/share/{token}` in the web app; it prompts for a password, renders the
read-only view responsively and shows one unavailable state for every invalid
link. It calls only the public endpoints above, never authenticated APIs.

## MCP and client surface

`dispatch-mcp` exposes nine tools in the new `sharing` toolset:
`list_share_links`, `get_share_link`, `create_share_link`,
`revoke_share_link`, `list_guests`, `get_guest`, `invite_guest`, `update_guest`
and `revoke_guest` (the two `revoke_*` are destructive with dry-run plans and
plan tokens). The Python client adds `share_links.*` and `guests.*` operations
with `ShareLinksResource`/`GuestsResource`.

## Deliberate limitations

- Public links are read-only; there is no public commenting or task creation.
- No per-link IP allow-list, domain restriction, download of attachments or
  custom-field exposure.
- Unlock tokens are signed with the per-process secret, so a restart asks for
  the password again; the throttle is in-process (single replica).
- MCP create/invite tools replay idempotency keys only from an in-process
  cache: the API has no server-side `Idempotency-Key` for these routes, so a
  retry after an MCP restart can create a second link or re-send an invite
  update. The API operations themselves are safe to repeat for reads and
  revocation.
- Expired share-link rows are not swept automatically; they stay visible to
  project admins as inert metadata.
- Guests are a workspace membership, not an instance-level role: they still
  own their account (sessions, password, personal tokens) like any user.