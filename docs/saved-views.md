# Saved views, the calendar and the timeline

The project page renders the same tasks as a board, a list/table, a
calendar or a timeline, and every view choice is URL state (`?view=`,
`?sort=`, `?group_by=`, `?columns=`, `?calendar=`, `?zoom=`, `?date=`) so a
bookmark restores exactly what was on screen. `GET /api/v1/projects/{id}/tasks` accepts
`group_by` next to the existing filters and sort: it keeps each group's rows
contiguous (`status`, `assignee`, `priority`, `due_date` or
`field:<id>`) without changing the response shape, so the web partitions
the fetched page client-side.

Saved views extend the saved-filter endpoints (`/api/v1/saved-filters`):
a view stores criteria plus `layout` (list/board/calendar/timeline), `sort`,
`group_by`, `visible_columns` and `sharing`. Private views are owner-only
(404 for everyone else); project-shared views are readable by the project's
members, while writes stay with the owner or a project admin (403 for other
members). `PUT|DELETE /saved-filters/{id}/default` stores each user's
default view per project (a per-user overlay, so a shared view can be one
user's default without editing the owner's row). PATCH accepts an optional
`version`: when it is sent a stale value is `409 version_conflict`, and the
web client always sends it. Existing saved filters keep working unchanged:
migration `0015` extends the table in place with defaults (layout list,
sharing private, version 1, no pinned columns) and does not rewrite
criteria; `0017` (after the `0016` notification migration) only widens the layout check to
admit `timeline`.

The timeline (`?view=timeline`) draws a Gantt-style chart from start/due
dates: a bar spans both dates, a task with one date is a one-day bar
anchored on it, a milestone is a marker on its due date, and tasks with
neither date are listed beside the chart instead of disappearing.
`?zoom=day|week|month` picks the scale and `?date=` (shared with the
calendar) the period. Dragging a bar moves both dates, dragging an edge
resizes one, and a milestone marker moves its due date; every write is the
ordinary version-checked task PATCH with an optimistic preview that rolls
back on `409 version_conflict` (the page refreshes the task versions and
shows the conflict). Enter on a focused bar opens the keyboard-accessible
date dialog, and each bar carries a screen-reader label with its dates,
milestone and dependency state. `blocked_by` relations draw dependency
arrows (the optional critical-path toggle highlights the longest chain,
a client-side heuristic over the loaded task page rather than a server
scheduler), and grouping reuses the saved-view `group_by` keys. Below the `md`
breakpoint the chart is replaced by a read-only list, and rows are windowed
vertically so only the visible lanes of a large project are in the DOM.

The calendar places tasks on their due date (undated tasks are counted in a
hint instead). Dragging a task to another day sends the ordinary
version-checked task PATCH, so a concurrent edit is a 409 surfaced in place
rather than a lost update; the same move is available from the keyboard
through each task's reschedule dialog. Below the `md` breakpoint the grid
becomes a day-by-day agenda.
