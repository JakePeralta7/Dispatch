# Backup and restore

Dispatch state is two things that must stay consistent with each other:

1. the **Postgres database** (in the `pgdata` volume under Compose), and
2. the **attachment files** (in the `attachments` volume under Compose).

Backing up only one of them loses data (rows pointing at missing files, or
files no row references).

## Backup producer (live — no quiet moment needed)

The supported way to take a backup is the in-repo producer, which runs
while the app keeps serving:

```sh
# From a checkout (needs a pg_dump with major >= the server major on PATH,
# or DISPATCH_PG_DUMP_BIN pointing at one):
python -m app.cli backup --output-dir /path/to/backups

# Under Compose (the app image ships a matching-major pg_dump, DATABASE_URL
# is already configured, and attachments live at /data/attachments):
docker compose run --rm -v "$PWD/backups:/backups" app \
  python -m app.cli backup --output-dir /backups
```

Configuration, in precedence order:

| Setting | CLI | Environment | Default |
| --- | --- | --- | --- |
| Output directory | `--output-dir` | `DISPATCH_BACKUP_DIR` | `<cwd>/data/backups` |
| `pg_dump` binary | `--pg-dump-bin` | `DISPATCH_PG_DUMP_BIN` | `pg_dump` on `PATH` |
| Attachments directory | `--attachments-dir` | `DISPATCH_ATTACHMENT_DIR` | `data/attachments` locally, `/data/attachments` under Compose |
| Database connection | — | `DATABASE_URL` | `app/config.py` |

The database password is parsed from `DATABASE_URL` and passed to
`pg_dump` via the `PGPASSWORD` environment variable only — never on the
command line, in the manifest, or in logs; error text is scrubbed of the
password in both raw and percent-encoded forms.

> **Warning:** `pg_dump` major version must be >= the server major.
> `pg_dump` refuses to dump a server newer than itself ("server version
> mismatch"). The producer checks this up front and fails with a clear
> error before publishing anything; point `--pg-dump-bin` /
> `DISPATCH_PG_DUMP_BIN` at a matching binary (or run the producer
> operator-side, or via the database container's own tools) when the
> default binary lags.

A finished set looks like:

```text
20261215T010203-456789Z-dispatch.dump            # pg_dump custom-format dump
20261215T010203-456789Z-attachments.tar.gz       # attachments tree as-is at backup time
20261215T010203-456789Z-manifest.json            # written last — see below
```

The manifest records the SHA-256 and byte size of each output file, a UTC
timestamp, the database name (never credentials), the Alembic version
stamp read from the database, the app version, and a per-file listing of
the attachments tarball (path, SHA-256, size per file).

**Atomicity:** each file is staged under a temporary name and renamed into
place, with the manifest renamed **last**. A set without a manifest is
incomplete — do not restore from it. A failed run (non-zero `pg_dump`,
missing binary, unreadable version stamp, version mismatch) exits
non-zero and leaves no publishable files behind: this run's staged and
already-renamed files are removed. Re-runs never overwrite earlier sets;
same-timestamp runs get a `-N` suffix.

**Consistency:** `pg_dump` takes a single-transaction snapshot (repeatable
read), so the dump is internally consistent at one point in time and the
app may stay live while it runs — concurrent writes appear whole or not at
all. The trade-off is duration: a long dump holds its snapshot open for
the whole run (delaying vacuum cleanup of rows deleted mid-dump).

**Attachments consistency:** uploads are write-once — bytes stream into a
`.part-` temp file and are atomically renamed into place under a fresh
server-generated key, and stored objects are never mutated afterwards
(`app/storage.py`). A plain per-file copy is therefore consistent per
file, and the producer archives the tree as-is, excluding in-progress
`.part-` temps (partial uploads) and never following symlinks. A file
deleted mid-copy (a soft-delete racing the backup) is skipped and
counted in the manifest (`skipped_vanished_files`) rather than failing
the run. The tarball is taken moments before the dump snapshot, not from one cross-set
transaction, so an upload or soft-delete racing the window between them
can skew the set in two bounded ways: an orphan file in the tarball with
no live row in the dump (harmless — the storage sweep reclaims it), or,
rarely, a live attachment row in the dump whose file was renamed into
place after the tarball was taken (the file still exists on the live
system; re-running the producer captures it). The restore procedure's
reconciliation check detects either case.

## What's in / what's out

| Data | In the backup set? | Notes |
| --- | --- | --- |
| Database contents (users, workspaces, projects, tasks, comments, activity, attachment metadata) | Yes — in the dump | Password, session, API-token and setup-token **hashes** travel in the dump; plaintext secrets never do |
| Runtime settings and encrypted secrets (`app_settings`, `app_setting_secret`) | Yes — in the dump | Non-secret settings are plain JSON in the dump; write-only secrets (for example the OIDC client secret) are ciphertext encrypted with `DISPATCH_SETTINGS_KEY` |
| Attachment files | Yes — in the tarball | Copied as-is at backup time; `.part-` temps excluded |
| Manifest (hashes, sizes, timestamp, database name, Alembic stamp, app version) | Yes | Written last; a set without one is incomplete |
| `DATABASE_URL` (and the discrete `DATABASE_*` variables Compose assembles it from) | **No — separate custody** | By name only, below; the producer never copies it |
| CSRF secret, realtime tickets, login throttle | No | Per-process or in-memory; re-minted/rebuilt on boot |
| Source code | No | Versioned in git |

## The secrets pair rule

Most secrets in Dispatch are one-way hashes: sessions, API tokens and the
setup token are opaque values stored only as SHA-256 hashes in the
database, passwords are Argon2id hashes in the database, and the CSRF
secret is a per-process random value re-minted on every boot. Those need no
separate key to restore.

There are two separate-custody items:

- **Database credentials**: the restored instance needs its own
  `DATABASE_URL` (or, under Compose, `DATABASE_PASSWORD` /
  `DATABASE_NAME` / `DATABASE_USERNAME` in its `.env`, from which Compose
  assembles `DATABASE_URL`) set by name before it can connect to the
  restored database. Those values are never copied into a backup set.
  Without them the restored instance cannot run at all.
- **`DISPATCH_SETTINGS_KEY`**: UI-owned write-only secrets in
  `app_setting_secret` (currently the OIDC client secret, if configured)
  are ciphertext in the dump encrypted with the key derived from this
  bootstrap variable. Keep the key in separate custody outside the backup
  set. Restoring the dump without the matching key leaves non-secret
  settings and the rest of the app usable, but stored secrets fail closed
  (OIDC stays disabled) until you either supply the matching key or set a
  working key, Clear the unreadable secret in Settings, and re-enter it.

Those values are never copied into a backup set.

Treat every backup set as confidential regardless: it contains password
hashes, session/API-token hashes, and encrypted secret ciphertext, so
anyone holding a set holds material worth attacking offline.

## Restore procedure

1. **Verify the set.** Check both output files against the manifest (a set
   without a manifest is incomplete — do not restore from it):

   ```sh
   sha256sum <stamp>-dispatch.dump <stamp>-attachments.tar.gz
   # compare with dump.sha256 / attachments.sha256 in <stamp>-manifest.json
   ```

2. **Restore into a fresh database** and place the attachments. The
   restore target must be empty first: `pg_restore` loads the dump's
   schema creation, so loading it into a database that already has data
   fails with already-exists errors. Under Compose that means removing
   the target deployment's volumes first:

   > **Warning:** `docker compose down -v` destroys the target deployment's
   > Postgres data and attachment files. That is the point — the verified
   > backup set is the source of truth for the restored instance. Do not
   > run this against a deployment whose current data you still need.

   ```sh
   docker compose down -v
   docker compose up -d db
   docker compose exec -T db pg_restore -U dispatch -d dispatch --no-owner < <stamp>-dispatch.dump
   docker run --rm -v dispatch_attachments:/dst -v "$PWD/backups:/src" postgres:19-alpine \
     tar xzf /src/<stamp>-attachments.tar.gz -C /dst
   docker compose up -d
   ```

   (`pg_restore` major must be >= the dump's format major; any current
   `pg_restore` from a matching-or-newer client works. Outside Compose,
   extract the tarball into whatever directory the restored instance's
   `DISPATCH_ATTACHMENT_DIR` names.) If your `.env` sets a non-default
   `DATABASE_NAME`/`DATABASE_USERNAME`, use those values instead of
   `dispatch`.

3. **Place the secrets by name.** Set `DATABASE_URL` — or, under Compose,
   `DATABASE_PASSWORD` / `DATABASE_NAME` / `DATABASE_USERNAME` in the
   restored instance's `.env` — to the restored database's credentials
   before starting the app, and set `DISPATCH_SETTINGS_KEY` to the key
   that encrypted any stored UI secrets in the dump (or a new key followed
   by Clear + re-enter in Settings). Take these values from separate
   custody, never from the backup set (they are not in it).

4. **Check the migration head.** The restored database's stamp should
   match `database.alembic_version` in the manifest:

   ```sql
   SELECT version_num FROM alembic_version;
   ```

   On startup the app upgrades an older stamp to head automatically
   (including its baseline-stamp recovery); a stamp **newer** than the
   deployed code understands means you restored onto older code — deploy
   matching code first instead of starting the older app against it.

5. **Boot and verify.** Start the stack, then:

   - `curl http://127.0.0.1:8080/api/v1/healthz` answers
     `{"status": "ok", ...}` (liveness only; it never touches the
     database). `GET /api/v1/readyz` answers 200 `ready` only when the
     database is reachable (503 `not_ready` otherwise, with
     `checks.database` reporting `ok`/`unavailable`/`not_configured`);
     `GET /healthz` and `GET /readyz` at the root serve the same handlers.
   - Sign in with a restored account and check that setup still shows as
     completed (`GET /api/v1/setup/status` reports
     `setup_completed: true` — the setup page also reflects this).
   - Spot-check row counts (projects, tasks, comments) against what you
     expect from before the backup, and confirm foreign keys join (e.g.
     attachment rows resolve to their tasks).
   - **Attachment reconciliation:** every non-deleted attachment row's
     file must exist in the restored tree with the row's `sha256`:

     ```sql
     SELECT storage_key, sha256 FROM attachment
     WHERE deleted_at IS NULL AND storage_key IS NOT NULL;
     ```

     Compare each `storage_key`/`sha256` pair against the restored
     attachments directory (the manifest's `attachments.files` listing
     gives the same pairs to check the tarball before restoring). A
     missing file means an upload raced the backup window (see the skew
     note above): the bytes are still on the live system, so re-take the
     backup or copy the file across. Orphan files with no live row are
     harmless and are reclaimed by the tidy-up below.

6. **Tidy up orphans.** A restore may carry files whose attachment row was
   soft-deleted (or that raced the backup window). A dry run (list only,
   the default) is always safe to run against a live app; stop the app
   before `--delete`, because an upload in flight renames its temp file
   into place before its database row commits, and sweeping inside that
   gap could strand the committed row without its file:

   ```sh
   docker compose stop app
   docker compose exec app python -m app.cli storage-sweep --delete
   docker compose start app
   ```

   That removes the candidates and prunes directories left empty. Objects
   referenced by a non-deleted attachment row are never listed, in-progress
   `.part-` upload temps are always excluded, and unreferenced objects
   less than the grace period old (1 hour by default; `--grace-hours`
   adjusts it, `0` sweeps everything else) are skipped as possibly
   in-flight uploads.

## Major-version upgrades

A Postgres major version cannot read an older major's data directory in
place. Postgres 19 stores its data under `/var/lib/postgresql/19/docker`; an
existing Postgres 18 `pgdata` volume holds `/var/lib/postgresql/18/docker`,
and the Postgres 19 official entrypoint refuses to start against it. Back up
the old instance first — the live backup producer above runs on Postgres 18
with a matching-or-newer `pg_dump` (and `pg_restore` for the later restore) —
and preserve that backup (and the old volume where possible) until the
upgraded instance is verified.

Choose one path before starting Postgres 19:

- **Dump and restore (recommended):** take a live backup set (plus
  `pg_dumpall --globals-only` if custom roles/grants exist), stop the old
  stack, and remove only the old `pgdata` volume (or use
  `docker compose down -v` and restore both volumes from the verified backup
  set, since it also removes `attachments`). Start Postgres 19 and restore
  with the restore procedure above into a fresh volume.
- **`pg_upgrade` / relocation:** with a full backup already taken, stop the
  old stack and run `pg_upgrade` from the Postgres 18 binaries into the new
  `19/docker` layout, or relocate the old data out of the paths the Postgres
  19 entrypoint guards before starting it. Keep the old volume until the new
  instance is verified; never point Postgres 19 at `18/docker`.

Attachments live in the separate `attachments` volume and survive the
database major upgrade; a full backup set includes them.

## Scheduling, encryption, shipping

The producer deliberately stops at writing one finished, timestamped set
(dump + attachments tarball + manifest) to a directory you choose.
Scheduling it, encrypting the set at rest, copying it off the host, and
alerting on missing or stale sets are operator tooling concerns that wrap
the producer from the outside — the set format (manifest last,
hash-verified, never overwritten) is the contract such tooling picks up,
and a restore drill like the one above is how you prove the whole chain
works. Nothing in the committed code or configuration names a scheduler,
an encryption tool, or a destination.
