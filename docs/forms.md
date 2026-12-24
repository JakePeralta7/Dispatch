# Forms and intake

Project admins build forms from the project's enabled custom fields (plus
title and description questions) at `/projects/{id}/forms`. A form maps every
submission to a task: answers become the task title/description and typed
custom-field values, while form-level defaults fill priority, assignee, tags
and a due-date offset. Each form also carries an active toggle, an optional
close date, a submission limit, a confirmation message and an optional
http(s) redirect.

Creating a form mints a public link; the full URL is shown exactly once
(regenerate replaces it, revoke kills it, both invalidate the old link). Only
the SHA-256 of the token is stored, and the builder shows a prefix plus the
last successful public read/submission time (coalesced to one write a
minute). The public page lives at `/forms/{token}` and the API at
`/api/v1/public/forms/{token}`: it returns only the form name, description,
confirmation and question fields -- never the project, its members, task
defaults or task data -- and every invalid/expired/revoked/inactive/
exhausted token is an indistinguishable 404. Soft-deleting the project or
its workspace also makes the link a 404.

Submissions create the task atomically with a history row (source, status,
answers), attachments and default tags, record a `form.submitted`
activity/webhook event and notify the form owner. Internal (signed-in)
submissions take typed answers plus optional base64 attachments; public
submissions take multipart answers and files. A public submission executes
through the form capability: the task engine runs as the form creator while
they still hold member+, otherwise a project/workspace admin or instance
admin, so demoting or removing the creator does not break intake. That
executor only performs the fixed field mapping/defaults/attachment path; the
activity actor stays null (system) for public submissions. If no eligible
member remains, intake fails closed with a conflict.

Every required project custom field must be on the form (the builder refuses
to save otherwise). If a field becomes required later, a public submission
fails closed with a generic 422 that never echoes the field name or project
metadata. Answer validation never leaks internal field names either.

Abuse controls are a honeypot and an in-process sliding-window throttle of
10 attempts per 300 seconds per form and source address (single replica, as
deployed). The public POST is the one CSRF-exempt non-Bearer route because
it never reads a session or cookie. No CAPTCHA is included (deferred); the
optional redirect is rendered as a Continue link after the confirmation.
