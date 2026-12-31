# Alerting and runbooks

## What this repo ships (and what it does not)

Dispatch ships **no Prometheus/Alertmanager deployment and no monitoring
profile** (fleet ruling DP9). This page is a docs-only set of
Prometheus-style alert rules and runbooks for an operator-provided
Prometheus/Alertmanager, if one exists. Copy the rules below into your
own monitoring; nothing here adds instrumentation, exporters, or code
to Dispatch, and no rule depends on new Dispatch instrumentation (the
readiness rule uses an existing endpoint via an optional operator
prober, described below). The series semantics are the ones the
existing `/metrics` endpoint already serves — see
[Metrics](operations.md#metrics).

## Scrape shape

Point your scraper at the existing unauthenticated metrics endpoint:

```yaml
scrape_configs:
  - job_name: "dispatch"
    metrics_path: "/metrics"
    static_configs:
      - targets: ["<app-host>:8080"]  # replace with your deployment's address
```

The job name `dispatch` above is the shape the rules below assume; the
Metrics section of [`operations.md`](operations.md#metrics) defines the endpoint and series but no job
name. `/metrics` is unauthenticated and reveals the route inventory and
process statistics; restrict it at your reverse proxy or firewall so
only your scraper can reach it (see [Metrics](operations.md#metrics)).
The default Compose publish is loopback (`127.0.0.1:8080` on the host;
see `compose.yaml`), so a scraper on another host needs a reachable
bind or proxy path in your deployment — adjust that in your own
deployment config, not here.

Optionally, for the readiness rule below, add an HTTP prober (for
example a blackbox exporter module) that requests `GET /readyz` and
exposes `probe_success`. Dispatch exposes no native readiness series
on `/metrics`; the prober job name used by the rule is
`dispatch-readyz`, path `/readyz` (the root alias; the canonical
`/api/v1/readyz` serves the same handler). Without a prober, skip that
one rule — a database outage is then only visible indirectly (see
[Known signal gaps](#known-signal-gaps)).

## Alert rules

Starting thresholds, tuned to Dispatch's defaults. Adjust the numbers
below if your tolerances differ (for example a longer scrape interval
changes what the 2m `for:` on the scrape rule means); the signals
themselves are fixed by the code.

```yaml
groups:
  - name: dispatch
    interval: 30s
    rules:
      # Several consecutive missed scrapes (rule interval 30s over a typical
      # 15-60s scrape interval), not one transient failure.
      - alert: DispatchScrapeDown
        expr: up{job="dispatch"} == 0
        for: 2m
        labels:
          severity: critical
        annotations:
          summary: "Dispatch is not scrapeable"
          description: "Prometheus cannot scrape job dispatch (/metrics) for over 2m. The app process may be down, or the scrape path may be unreachable."
          runbook: "docs/alerting.md#runbook-dispatchscrapedown"

      # Only fires with an operator HTTP prober on /readyz (see above); there
      # is no native readiness series. 2m matches the scrape rule: a few
      # consecutive failed probes, not one. The RED counter is not a
      # substitute: it only records requests someone actually made, so a
      # database outage with no prober traffic is invisible to it, and a
      # prober's own 503s would feed the 5xx burn rule below.
      - alert: DispatchReadinessUnavailable
        expr: probe_success{job="dispatch-readyz"} == 0
        for: 2m
        labels:
          severity: critical
        annotations:
          summary: "Dispatch reports not ready"
          description: "/readyz is returning not_ready: the database leg is unavailable or not configured. See checks.database in the /readyz body."
          runbook: "docs/alerting.md#runbook-dispatchreadinessunavailable"

      # 5xx burn from the RED counter. The status label is the full numeric
      # HTTP status as a string, so "5.." is 500-599. /metrics scrapes are
      # not counted, so instrumentation cannot feed its own denominator,
      # and WebSocket scopes are not recorded as HTTP requests at all.
      # The volume guard (>= 10 requests in the window) keeps a near-idle
      # deployment from firing on one failed request out of one. Tune both
      # numbers to your traffic. Both sides of the division are summed to a
      # single unlabeled sample first: the default `and` matching compares
      # all labels, so ratio-ing per-series samples (method/route/status
      # labels differ between numerator and denominator subsets) would
      # never match — the sum()s are what make the vector matching sound.
      - alert: DispatchHttp5xxBurn
        expr: sum(rate(dispatch_http_requests_total{status=~"5.."}[5m])) / sum(rate(dispatch_http_requests_total[5m])) > 0.05 and sum(increase(dispatch_http_requests_total[5m])) >= 10
        for: 5m
        labels:
          severity: warning
        annotations:
          summary: "Dispatch HTTP 5xx rate above 5%"
          description: "Over 5% of Dispatch HTTP requests have returned 5xx for over 5m (at least 10 requests in the window). Group the counter by route to find the failing endpoint."
          runbook: "docs/alerting.md#runbook-dispatchhttp5xxburn"
```

The `runbook:` annotations are repo-relative paths; rewrite them to
wherever you publish these docs internally if your Alertmanager needs
absolute URLs.

There is deliberately no alert on `dispatch_realtime_connections`
dropping to zero, no retention, scheduler or backup-age rule, and no
latency rule; all five are recorded as signal gaps (with manual checks) under
[Known signal gaps](#known-signal-gaps) rather than papered over with
invented series or thresholds.

## Shared checks

Placeholders, defined once; the runbooks just refer to these:

- `DISPATCH_URL` — base URL of your deployment, no trailing slash.
  Default Compose publish is loopback, so `http://127.0.0.1:8080` unless
  you overrode `DISPATCH_BIND_HOST`/`DISPATCH_PORT`.
- `<app-host>:8080` — the scrape target in the scrape shape above.
- `${DATABASE_USERNAME:-dispatch}` / `${DATABASE_NAME:-dispatch}` — the
  Compose defaults for the Postgres role and database (`compose.yaml`).
- `${DISPATCH_BACKUP_DIR:-data/backups}` — where backup sets are written:
  `--output-dir` wins, then `DISPATCH_BACKUP_DIR`, then `<cwd>/data/backups`
  (`resolve_output_dir` in `app/backup.py`). The manual backup-age check
  below relies on this default matching the producer's.

```bash
# Base URL of your deployment, no trailing slash. In PowerShell, set
# $env:DISPATCH_URL instead.
export DISPATCH_URL="http://127.0.0.1:8080"

curl -fsS "$DISPATCH_URL/api/v1/healthz"; echo   # liveness only; never touches the database
curl -sS "$DISPATCH_URL/api/v1/readyz"; echo     # 200 {"status":"ready","checks":{"database":"ok"}} or 503 {"status":"not_ready","checks":{"database":"unavailable"|"not_configured"}}
curl -fsS "$DISPATCH_URL/metrics" | grep -E '^dispatch_(http_requests_total|realtime_connections)'
docker compose ps
docker compose logs app --tail 100
```

Dispatch logs are one JSON object per line (`timestamp`, `level`,
`logger`, `service`, `version`, `message`, plus `request_id` when bound
— see `app/logging_config.py`; formatting/redaction/request-id helpers
delegate to shared `quoin-web`. An inbound `X-Request-ID` is trimmed first,
then echoed only when the trimmed value is at most 64 ASCII characters
matching `[A-Za-z0-9][A-Za-z0-9._:-]*`; otherwise it is replaced with a fresh
32-character lowercase hex id. Grep on the message text still works; grep on
the logger name separates components:

```bash
docker compose logs app | grep '"logger": "dispatch.retention"' | tail -20
docker compose logs app | grep -E 'readiness|retention sweep' | tail -20
```

Database spot-checks behind the readiness and retention checks.
`SELECT 1` is what `/readyz` itself probes; the retention counts are
the manual backstop for the log-only sweeps (see
[Known signal gaps](#known-signal-gaps)):

```bash
docker compose exec db psql -U "${DATABASE_USERNAME:-dispatch}" "${DATABASE_NAME:-dispatch}" -c "SELECT 1;"
docker compose exec db psql -U "${DATABASE_USERNAME:-dispatch}" "${DATABASE_NAME:-dispatch}" -c \
  "SELECT (SELECT count(*) FROM activity_event) AS activity_events, (SELECT count(*) FROM session WHERE expires_at < now()) AS expired_sessions;"
```

## Runbook: DispatchScrapeDown

**Symptom.** `up{job="dispatch"} == 0` for over 2m: the app process is
down, stuck, or unreachable from the scraper. Note this rule can only
fire if the job is actually configured and was reachable before; a
never-configured job is invisible to it.

**Check.** From the scraper's host (not just anywhere):

```bash
curl -fsS "$DISPATCH_URL/metrics" | head -5
curl -fsS "$DISPATCH_URL/api/v1/healthz"; echo
docker compose ps
docker compose logs app --tail 50
```

**Likely causes.** App container stopped or crash-looping (a failed
migration at startup exits the process); published port bound to
loopback while the scraper is on another host; proxy/firewall change
in front of `/metrics`. A `/metrics` 500 alone is unlikely: rendering
the registry is the only failure that can 500 there (instrumentation
itself is fail-open and never breaks request handling), so an
unreachable scrape is almost always process or path, not metrics
content.

**Action.** Fix the reachability or restart the service
(`docker compose restart app` as a last resort after reading the
logs). If the container is crash-looping, read the last log lines
before restarting again — a loop usually means a deployment problem
(volume, database reachability, image), not runtime config content.

**Restore / escalate.** Restored when `up{job="dispatch"}` is 1 again
and `/api/v1/healthz` and `/api/v1/readyz` answer. Escalate outside
Dispatch when the failure is the host, volume, or network path the
scraper uses.

## Runbook: DispatchReadinessUnavailable

**Symptom.** `/readyz` returns `503 not_ready` for over 2m, as seen by
the operator prober. The body's `checks.database` value names the leg:
`unavailable` (the bounded 2s database probe timed out or errored) or
`not_configured` (no async database engine was constructed).
`/api/v1/healthz` is liveness only and stays `ok` throughout — it is
deliberately not the readiness signal. If
[DispatchScrapeDown](#runbook-dispatchscrapedown) fires at the same
time, the process or scrape path is down and this rule is the same
outage from the prober's side.

**Check.**

```bash
curl -sS "$DISPATCH_URL/api/v1/readyz"; echo
curl -fsS "$DISPATCH_URL/api/v1/healthz"; echo
docker compose ps
docker compose logs app --tail 50
docker compose logs db --tail 50
```

Plus the `SELECT 1` database spot-check in
[Shared checks](#shared-checks). First confirm the prober itself is
honest: probe `/readyz` by hand from the prober's host. If the hand
probe returns 200, the prober's path (DNS, port, proxy) is the
problem, not Dispatch. Note that a prober hitting Dispatch directly
also lands in the RED counter (route template `/readyz` or
`/api/v1/readyz`, status 503) while the database is down, so
[DispatchHttp5xxBurn](#runbook-dispatchhttp5xxburn) may contribute
to the same outage; treat the readiness alert as primary.

**Likely causes.** Postgres down, saturated, or unreachable from the
app process (`unavailable`); database connection environment missing
so no engine was built (`not_configured`); pool exhaustion under load
making the 2s probe time out; disk full on the database volume.

**Action.** Fix whichever leg `checks.database` names. For
`unavailable`, check Postgres health and free space first, then the
app logs for the readiness-probe error lines (`readiness: database
check failed`). Do not restart-loop the app at a database outage —
restarting the app cannot fix Postgres.

**Restore / escalate.** Restored when `/readyz` returns 200 with
`checks.database` = "ok". Escalate to the database/host owner when
Postgres is reachable by hand but the probe still fails, or when the
database volume itself is unhealthy.

## Runbook: DispatchHttp5xxBurn

**Symptom.** More than 5% of counted HTTP requests returned 5xx over
the trailing 5m window, sustained for 5m (with at least 10 requests in
the window). The counter `dispatch_http_requests_total` is labelled by
method (whitelisted; anything unknown collapses to `OTHER`), route
template (`unmatched` when no route matched), and full numeric status
string. `/metrics` scrapes are not counted, WebSocket scopes are not
recorded as HTTP requests, and an unhandled downstream exception is
recorded as a 500 before it propagates. 4xx rejections (including
setup/CSRF guard short-circuits, which the outermost metrics
middleware still records) are counted too, but as 4xx they do not feed
this rule.

**Check.**

```bash
curl -fsS "$DISPATCH_URL/metrics" | grep -E '^dispatch_http_requests_total'
docker compose logs app --tail 100
```

In Prometheus, break the ratio down before acting:
`sum by (route) (rate(dispatch_http_requests_total{status=~"5.."}[5m]))`
against the same grouping without the status filter shows which route
template is failing. A single-route failure and an everything-500
failure are different incidents (route bug or downstream dependency
versus database/process trouble). The `dispatch_realtime_connections`
gauge in the same scrape is diagnostic context here, not a signal:
its value is whatever the last scrape refreshed it to.

**Likely causes.** Database errors surfacing as 500s; a bad deploy
(migration or code) breaking one endpoint; downstream exceptions
before response start, which are recorded as 500 and re-raised.

**Action.** Fix the named leg: the route's recent deploy, or the
database (see
[DispatchReadinessUnavailable](#runbook-dispatchreadinessunavailable)).
If the burn started exactly at a deploy and no external cause is
visible, roll that deploy back rather than debugging forward under
fire.

**Restore / escalate.** Restored when the 5xx ratio falls back under
the threshold for a full window and the failing endpoint answers by
hand. Escalate outside Dispatch when the logs show a downstream
dependency being rejected while Dispatch itself is healthy.

## Known signal gaps

These are gaps in the existing instrumentation, recorded here instead
of papered over with invented rules:

- **No realtime-connections-to-zero rule.**
  `dispatch_realtime_connections` is a live count of WebSocket sockets
  in this process (refreshed from the connection registry on each
  scrape; no labels). Zero is the steady state for an idle or
  single-operator deployment — overnight, or whenever no browser is
  open — so a plain `== 0` rule would false-fire constantly. A
  drop-from-nonzero form is no better: it still fires legitimately
  every time the last user closes their browser, and the gauge cannot
  distinguish "nobody connected" from "handshakes failing" (a failed
  handshake never increments it). `absent()` does not help either: the
  series is present whenever a scrape succeeds, so its absence means
  the scrape itself is down, which
  [DispatchScrapeDown](#runbook-dispatchscrapedown) already covers.
  Manual check instead:

  ```bash
  curl -fsS "$DISPATCH_URL/metrics" | grep -E '^dispatch_realtime_connections'
  ```

  Treat a surprising zero as a prompt to check the websocket path by
  hand (sign in, open a project, watch for live updates), not as an
  alertable symptom on its own.

- **No readiness series on `/metrics`.** Readiness is only the
  `/readyz` endpoint (200/503 on the bounded database probe).
  `/metrics` deliberately stays up during a database outage.
  `DispatchReadinessUnavailable` therefore needs an operator HTTP
  prober; without one, a database-down leg is invisible to Prometheus
  except indirectly through the 5xx burn rule (when real traffic hits
  database errors). The RED counter cannot substitute for the prober:
  it records only requests someone actually made, so an outage nobody
  happens to hit leaves no samples at all.

- **No retention-sweep metric.** The retention loop's outcome is only
  log lines (`retention sweep deleted activity=... inbox_read=...
  sessions=...` when a tick deleted something, `retention sweep
  failed; retrying next tick` on error, and the
  `retention sweeps disabled by settings` opt-out line) — nothing is
  exported to `/metrics`. So there is deliberately **no retention
  alert rule**. Manual check instead:

  ```bash
  docker compose logs app | grep '"logger": "dispatch.retention"' | tail -20
  ```

  Plus the expired-rows spot-check in [Shared checks](#shared-checks).
  No "deleted" line is normal on a quiet install (the line is only
  emitted when a tick actually deletes rows); a growing backlog of
  expired sessions or over-horizon activity with no deleted lines —
  or repeated `retention sweep failed` lines — means the sweep is not
  completing: check the Retention settings in the instance-admin Settings
  UI (`/settings`, `retention_enabled`) and the app logs. Retention
  changes are `restart_required` (applied after the app process restarts).
  A deliberate `retention_enabled=false` opt-out shows up as the disabled
  log line and is a policy choice, not an incident. Legacy
  `DISPATCH_RETENTION_ENABLED` env is imported once at startup only and is
  not live configuration.

- **No scheduler alert rule.** `/metrics` exports
  `dispatch_scheduler_jobs{status}`, `dispatch_scheduler_last_tick_timestamp_seconds`
  and `dispatch_scheduler_leader`, but job volume and acceptable queue age
  depend on the deployment, so no threshold ships. Manual check instead:

  ```bash
  curl -fsS "$DISPATCH_URL/metrics" | grep -E '^dispatch_scheduler_'
  ```

  A `dead_letter` count that keeps growing, or a last-tick timestamp that
  stops advancing while the app serves, means reminders are not being
  delivered: inspect `/scheduler` in the admin UI, the `scheduler_job`
  table and the `dispatch.scheduler` log lines (`scheduler tick failed`,
  `scheduler job ... failed attempt`).

- **No backup-age metric.** The backup producer (`python -m app.cli
  backup`) writes one timestamped set at a time (dump + attachments
  tarball + manifest, manifest last) and exports nothing to
  `/metrics`; scheduling it and alerting on missing or stale sets are
  operator tooling wrapped around the producer from the outside (see
  the "Scheduling, encryption, shipping" section of
  [`backup-restore.md`](backup-restore.md)). So there is deliberately **no backup-age alert
  rule** here. Manual check instead — the newest manifest in your
  backup directory:

  ```bash
  ls -1t "${DISPATCH_BACKUP_DIR:-data/backups}"/*-manifest.json 2>/dev/null | head -1
  ```

  A set without a manifest is incomplete — do not restore from it.
  Wrap the producer in your own scheduler and age check if you need
  alerting on backup freshness.

- **No latency rule.** `dispatch_http_request_duration_seconds`
  (time to response start, buckets 1ms–5s) exists, but this repo
  documents no latency SLO, so this page invents no threshold for it.
  Operators with their own SLO can derive a rule from
  `dispatch_http_request_duration_seconds_bucket` in their Prometheus.
  The `process_*`/`python_*` collectors describe the serving process
  only (and `process_*` series are absent on platforms without
  `/proc`, e.g. Windows dev runs; the production Linux containers
  serve them) — there is no process-health rule here either.
