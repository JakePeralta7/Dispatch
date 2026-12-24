# Database connection budget

Postgres is provisioned with `max_connections=200` (`POSTGRES_INITDB_ARGS`
in `compose.yaml`). Every production engine is built by
`app.db.create_engine` with explicit pool settings (from `Settings`'s
`DISPATCH_DB_*` variables, defaults below) — never SQLAlchemy's implicit
defaults:

| Setting | Default |
|---|---|
| `pool_size` | 10 |
| `max_overflow` | 5 |
| `pool_timeout` | 30s |
| `pool_recycle` | 3600s |
| `pool_pre_ping` | true |
| `statement_timeout` (web/CLI connections) | 60000ms (`0` disables) |

Worst case per app process is `pool_size + max_overflow` = **15**
connections. The startup migration lock's pinned connection is drawn from
the migration engine's pool, so it is inside that 15, not additive; the
scheduler's advisory-lock leadership connection is likewise drawn from the
web engine's pool for the life of the process (a standby process connects
only for its retry probe), so it is inside that 15 too, not additive; the
table still reserves headroom beyond the raw sum for admin/`psql` sessions
and a concurrently running operator CLI (`create-admin` / `storage-sweep`,
each its own short-lived process with the same pool settings):

| Topology | Worst case | Share of 200 |
|---|---|---|
| Default Compose: 1 app process | 15 | 7.5% |
| + 1 concurrent CLI process | 30 | 15% |
| 2 app processes (not supported today — see below) | 30 | 15% |
| 4 app processes | 60 | 30% |
| 8 app processes | 120 | 60% |

Even 8 processes stay under the ~70% ceiling (140 of 200). Scaling beyond
that, or raising the `DISPATCH_DB_*` pool sizes, requires re-running this
arithmetic and raising `max_connections` to match. Multiple app processes
are not supported today regardless: realtime events travel over an
in-process bus, so Compose pins exactly one app replica (see
`AGENTS.md`); the multi-process rows are budget headroom only.

> **Existing volumes (major upgrade):** the `pgdata` volume is mounted at
> `/var/lib/postgresql`. Postgres 19 keeps its data under
> `/var/lib/postgresql/19/docker`; an existing Postgres 18 volume
> (`18/docker`) is refused by the Postgres 19 entrypoint and is not upgraded
> in place. Back up and migrate via [Major-version upgrades](backup-restore.md#major-version-upgrades) before
> starting Postgres 19, preserving the old data until the new instance is
> verified.
>
> **Existing volumes (settings):** `POSTGRES_INITDB_ARGS` is applied only
> when Postgres first initialises an empty data directory. An existing
> `pgdata` volume keeps its current `max_connections` (the image default
> when unset) until an operator runs
> `ALTER SYSTEM SET max_connections = 200;` and restarts the `db`
> service — or recreates the volume from a backup. This change does not
> touch a live database.

Per-role `statement_timeout`: web and CLI engines set it per connection
(asyncpg `server_settings` at connect time, the Ampy3 pattern). Migration
engines — `init_db`'s temporary engine, the lifespan's migration engine,
and the bare `alembic` CLI (`NullPool`, one connection) — run with it
disabled, because DDL and the session advisory-lock wait can legitimately
exceed any query timeout. There is no `LISTEN`/`NOTIFY` connection today
(realtime is an in-process bus, single replica by design); if one is ever
added it must use a dedicated connection with `statement_timeout`
disabled so an idle listener is never cancelled.
