# Features

- **Workspaces and projects** — projects live in workspaces and carry a short
  key prefix (2–5 uppercase alphanumerics), so tasks get stable human keys
  like `DSP-123` that work in search and URLs.
- **Boards, list and My Tasks** — each project has configurable board columns
  (statuses with todo / in-progress / done categories and optional WIP
  limits); drag and drop tasks on the kanban board, or use list and
  assigned-to-me views. Task, comment, and attachment activity is broadcast
  live to other open clients; structural changes (statuses, boards, members,
  projects) appear on reload or the next refetch.
- **Tasks** — rich-text (Lexical) descriptions, subtasks (one level deep),
  priorities, multiple assignees with one primary (the legacy single-assignee
  field stays the primary), start/due dates, estimates, tags, watchers,
  relations (blocks / related / blocked by) and milestones (a checkpoint
  flag that requires a due date). Finish-to-start dependencies are
  cycle-checked and projects choose whether a blocked task may start
  (`warn` by default, asking for an explicit acknowledgement); blocked
  state is derived on every task payload. Soft-deleted tasks can be
  restored. The web UI duplicates or deletes a task (confirmation plus
  undo toast) and multi-selects tasks in the list and board for bulk
  status, assignee, priority, due date, tag, move and delete actions
  (start date is available through the API); every bulk item reports
  success, conflict or error instead of a silent partial success.
- **Approvals** - request sign-off on a task from one or more project
  members with an any/all policy; approvers approve, request changes or
  reject with a note, and the requester, task creator or a project admin can
  cancel or re-request. Pending approvals badge tasks and filter the list,
  and a workspace-wide `/approvals` list doubles as My Approvals, backed by
  in-app/email notifications and webhook events. Approval never changes the
  task status. See [`approvals.md`](approvals.md).
- **Custom fields** — a workspace-level library of typed fields (text,
  number, date, single/multi-select, checkbox) enabled per project with
  required/default settings; typed task values are validated on write and
  the task list filters, sorts and groups by them.
- **Recurring tasks and reminders** — attach a daily/weekly/monthly/yearly
  rule (or the supported RRULE subset) with its own timezone to a task;
  completing the task creates exactly one successor with the next due date,
  and due-soon/overdue reminders land in the existing inbox. A background
  scheduler runs idempotent jobs with retry and dead-letter tracking, and
  instance admins can inspect and requeue them at `/scheduler`.
- **Notifications and email** - per-user in-app/email preferences with
  immediate or daily/weekly digest delivery, project/task mutes and
  unsubscribe links. SMTP is configured by instance admins in Settings with a
  test send and a durable outbox (retry, backoff, dead-letter); mentions,
  assignments, comments and due-soon/overdue reminders email through it, and
  password-reset/invitation links reuse the same hashed-token primitives.
- **Comments and activity** — comment threads with author-only edits, plus an
  append-only activity log per project and task.
- **Project overview and status updates** - a project Overview tab with a
  rich-text brief, key facts, resource links and a members/roles summary,
  plus a status-update stream (on track / at risk / off track / on hold /
  complete) that drives the project health chip and carries its own
  discussion with @mentions. See [`project-overview.md`](project-overview.md).
- **File attachments** — streaming uploads (25 MiB default cap) stored on
  local disk with content-type sniffing, scoped downloads, and soft delete.
- **Search, inbox, saved views** — full-text search across tasks and
  comments, a personal inbox, and reusable saved views (list/board/calendar
  layouts with filters, sort, grouping, visible columns and project sharing),
  including a month/week calendar with drag-to-reschedule.
- **Import/export** - project JSON archive import (dry run, user mapping)
  and CSV/JSON export, importers for Asana/Monday/Trello/Jira exports, and a
  streaming workspace/instance NDJSON export; see [`import-export.md`](import-export.md).
- **Workload & capacity planning** - per-assignee workload for a
  workspace or project in calendar week/month buckets from open tasks,
  due dates and estimates, with a configurable points/hours unit, default
  and per-user weekly capacity, over-capacity highlights, filters,
  drag-or-dialog version-checked reassignment and a dashboard workload
  widget. See [`workload.md`](workload.md).
- **Templates** - save a project as a reusable workspace template
  (statuses, boards, fields, tasks, subtasks, tags, relations and relative
  dates) and instantiate it with a new name, start date and owner,
  weekend-aware date shifting and an assignee policy; task templates
  prefill repeated tasks and their subtasks. See [`templates.md`](templates.md).
- **External sharing** - workspace guests scoped to explicitly granted
  projects (read-only or comment access) and public read-only share links for
  a project, board or task with expiry, revocation and optional password.
  Capability tokens are stored hashed, invalid links share one 404, access is
  rate-limited and audited, and the portal-lite page at `/share/{token}`
  renders the shared view without any authenticated API. See
  `external-sharing.md`.
- **Goals, OKRs and portfolios** - workspace objectives and key results with
  manual progress or visibility-scoped rollups from linked projects/tasks,
  and project portfolios with per-project completion/health rollups. The web
  UI adds `/goals`, `/portfolios` and a `/strategy` map; dashboards can
  embed goal and portfolio widgets. See [`goals-portfolios.md`](goals-portfolios.md).
- **Time tracking and timesheets** - log manual time or run a start/stop
  timer on any task (with a billable flag), see task totals vs the estimate,
  and submit a weekly timesheet for workspace admin+ review
  (draft/submitted/approved/rejected with versioned approve/reject/withdraw).
  Entries are private to their owner (project admins+ can review); timesheet
  and project-time CSV exports are formula-neutralised. Dashboards gain a
  `time` widget. See [`time-tracking.md`](time-tracking.md).
- **Installable app and offline use** - an installable PWA with a manifest,
  service worker and app-shell cache; recently viewed projects, tasks, My
  Tasks and Inbox stay readable offline, and task creates, comments and
  field updates made offline are queued with visible pending/synced/failed/
  conflict states and replayed on reconnect (conflicts are resolved, never
  overwritten silently). See [`pwa.md`](pwa.md).
- **Web push notifications** - VAPID-backed background notifications for the
  installed PWA, with per-device subscriptions and a per-user switch. Payloads
  are encrypted and carry only generic text, opaque ids and a task deep link;
  the private VAPID key is a write-only runtime secret. See [`pwa.md`](pwa.md) and
  [`notifications.md`](notifications.md).
- **API tokens** — personal `dsp_...` tokens with read or write scope for
  scripts and integrations (the plaintext secret is shown once, at creation).
- **Account security** - TOTP multi-factor authentication with hashed
  single-use recovery codes and an admin enforcement policy, self-service
  password reset/invitation pages, session listing and revocation (self and
  admin), and a dedicated redacted security audit log with admin filters and
  CSV/NDJSON export. See [`security.md`](security.md).
- **Outbound webhooks** — project-scoped subscriptions to task, comment,
  project and status events, delivered as signed JSON with retries, a
  delivery log, replay and dead letters (see [Webhooks](webhooks.md)).
- **Automation rules** - project- or workspace-scoped rules with event,
  due-date and scheduled triggers, AND/OR conditions over task fields and
  custom fields, and ordered actions (assign, status, priority, dates, tags,
  watchers, comments, notifications, task creation, webhooks). Runs execute
  as durable scheduler jobs with retry/dead-letter, per-action results and a
  run log; rules are capped, validated against live rows and protected from
  loops (see [Automations](automations.md)).
- **Instance administration** — instance admins manage user accounts
  (create, disable, reset passwords) and runtime settings from the admin UI
  (`/users`, `/settings`). Runtime settings are stored in Postgres; secrets
  are write-only and encrypted at rest. There is no public sign-up.
