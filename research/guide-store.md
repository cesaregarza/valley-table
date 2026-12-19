# Hours handoff through PostgreSQL

This is the operations guide for `research/guide_store.py` and the site option
`--hours-snapshot`. Together they let a gated hours-only release reach the
running site without a pull request, a deploy or a restart.

```
gated release directory      operator host        PostgreSQL          site host
(CES-1817 output)       ->   guide_store push  -> one head row   ->   guide_store pull -> snapshot file -> server.py
                             publisher role       stored revisions    reader role          read-only        --hours-snapshot
```

Nothing here is switched on by default. Without `--hours-snapshot` the site
serves its bundled `data.json` exactly as before and never looks for a file.
The site never connects to the database. It reads one local file.

## What may change

A release may change only two things against the head it was built on.

- `hours` on existing branches, and only to regular weekly hours in the one
  canonical spelling, for example
  `Mon–Thu 11 am–10 pm · Fri–Sat 11 am–11 pm · Sun 11 am–10 pm`. Every day is
  listed as time ranges or `Closed`, days with the same listing form runs,
  Monday comes first, and the text must be exactly what the site's hours reader
  writes back for it.
- `updated`, moved forward to a real day no later than the release day, and
  only together with an hours change.

Branch ids, their order, names, menus, prices, links, activity, counts, field
order and number types must be exactly as they were. Hours on a branch the
release does not touch are left alone and never need to parse. The Explore
index is untouched, so no embedding is made and no budget or cache is reset.

The same rule is checked twice with the same code (`hours_changes` in
`site/server.py`). The publisher checks a release against the stored head. The
site checks every snapshot file against its own bundled `data.json`.

## Roles and trust

| Who | Holds | Can do |
| --- | --- | --- |
| Owner | the database owner login, used once for `init` | create the schema and grant the two roles |
| Publisher | a login on the operator host only | add a revision, move the head, add history |
| Reader | a login on the host that runs `pull` | read the head and its bytes |
| Site process | no database login at all | read the snapshot file |

The publisher role cannot change or delete a stored revision or a history row.
It has no such grant, and triggers refuse those statements from any role for as
long as the triggers exist. The reader role has
`SELECT` only. Keep the publisher login off the site host and out of the site
container.

The database holds only the exact bytes of each published `public/data.json`,
its SHA-256, and the list of head moves. The review files of a release
(`review/audit.json`, `notices.json`, `material.json`, `report.txt`) are read on
the operator host to decide, and are never stored, logged or sent anywhere.

Trust limits to keep in mind.

- `push` trusts the release directory to be the output of the CES-1817 gate on
  a host the operator controls. It checks the release for consistency and
  safety. It does not re-review evidence and does not parse the board.
- The snapshot file's header detects damage and truncation. It is not a
  signature. Anyone who can write that file can serve any guide that passes the
  hours-only rule, so only the `pull` account should be able to write there.
- A snapshot can never change anything but hours and the guide date, whoever
  wrote it, because the site checks it against the bundled guide.

## Setup

Requires PostgreSQL 14 or later and psycopg 3 for the database commands
(`pip install "psycopg[binary]"` into the environment that runs the tool, not
the user site, since the examples use `python3 -I`). The site needs neither.

Connections come from libpq defaults only. Put each login in a service file
(`~/.pg_service.conf`, with the password in `~/.pgpass`, both mode 0600) and
select it with `PGSERVICE`. No command takes a connection string, and none is
printed. Errors name the kind of failure and never the host or account.

```sh
# Once, as the owner. Role names are examples.
psql -c "CREATE ROLE valley_guide_publisher LOGIN" -c "CREATE ROLE valley_guide_reader LOGIN"
PGSERVICE=valley-owner python3 -IB research/guide_store.py init \
    --publisher valley_guide_publisher --reader valley_guide_reader

# Once, as the publisher. The first head is the bundled guide, byte for byte.
PGSERVICE=valley-publisher python3 -IB research/guide_store.py seed
```

`init` is safe to run again. It creates the schema `valley_guide` with three
tables: `revision` (immutable guide bytes keyed by their SHA-256, at most
620000 bytes each), `head` (one row) and `history` (append-only head moves).
The two roles must be different.

`seed` takes no path. It reads the `site/data.json` of the checkout the tool
runs from, and only starts an empty store. Once a head exists, `seed` with the
same bytes does nothing and with any other bytes is refused. Two seeds started
together cannot both win.

Every writer (`seed`, `push`, `rollback`) first takes one PostgreSQL advisory
transaction lock, before it reads anything. A second writer waits there for
the first to commit, for at most five seconds, and then decides on what the
first one left. Statements are limited to thirty seconds.

## Commands

Each command runs once and exits. Exit status 0 means done, 1 means refused
with the head untouched, 3 means the database or a file could not be used, and
2 is a usage error.

| Command | Role | Effect |
| --- | --- | --- |
| `init [--publisher ROLE] [--reader ROLE]` | owner | create tables, grant roles |
| `seed` | publisher | make the bundled guide the first head of an empty store |
| `push RELEASE_DIR [--after-rollback]` | publisher | publish one gated release |
| `pull --out FILE [--attempts N]` | reader | write the head to the snapshot file |
| `status [--file FILE]` | reader | print the head and check a snapshot file against it |
| `rollback --to REV --expect-head REV` | publisher | move the head to a stored revision |

`push` prints `published REV`, `replay REV` when the head already is this
release, or `unchanged REV` for a release that changes nothing. All three exit
0, so running the same release again is safe.

`pull` writes a new file beside the target, syncs it, sets it read-only and
renames it over the target, so a reader sees the old file or the new one and
never part of either. A file that already holds the head and has mode 0444 is
left as it is. A file with the right bytes and any other mode is replaced, which
restores the read-only mode. Whatever sits at the path is opened without
waiting and read only if it is a regular file, so a pipe, a device or a link
there is replaced and never read or followed. `pull` tries the database at most
`--attempts` times (default 2, at most 5), two seconds apart, then exits 3 and
leaves the file alone.

## Scheduling

Run `push` after the gate on the operator host and `pull` on the site host.
Both are safe to repeat. A cron example follows. A systemd timer works the same
way.

```cron
# operator host: publish today's gated release, if there is one
15 6 * * *  PGSERVICE=valley-publisher python3 -IB /srv/valley-table/research/guide_store.py push /srv/valley-releases/current
# site host: bring the snapshot file up to the head, one pull at a time
*/5 * * * * PGSERVICE=valley-reader flock -n /srv/valley-handoff/pull.lock python3 -IB /srv/valley-table/research/guide_store.py pull --out /srv/valley-handoff/guide.snapshot
```

Only one `pull` may run per target file at a time. Two overlapping pulls can
each read a different head, and the older one can rename its file in last. The
tool does not prevent this itself. Run every pull for a target under the same
local lock, as with `flock -n` above (a run that finds the lock taken exits at
once and the next one catches up), or use a single-instance systemd timer.
This includes a pull run by hand during a rollback, which must use the same
`flock` on the same lock file. Use one lock file per target, on a local
filesystem.

Alert on exit status 1 from `push` (a refusal needs a person) and on repeated
status 3 from either command.

## The site

```sh
python3 -IB site/server.py --host 127.0.0.1 --port 8080 --hours-snapshot /srv/valley-handoff/guide.snapshot
```

The path comes only from the command line. No request can name a file, and
there is no HTTP endpoint that writes. At most every five seconds one request
thread looks at the file. A new file is read in full (bounded), its header is
checked against its bytes, the guide is parsed strictly and compared with the
bundled guide, and the new guide, its search index, MCP tools and today's pages
are built before anything is switched. The switch is one step. Each request
takes one view of one guide on one local date and uses it to the end, so a
reply never mixes two guides, also when the date turns. `/api/restaurants`,
`/api/guide`, `/api/search`, place pages and MCP all move together. ETags
change with the bytes, so existing cache behavior carries over.

Explore keeps the object it built at startup, with its index, budgets and
caches. That is sound because Explore reads menus only, and a snapshot cannot
change them. A refresh makes no model call.

When the file is missing, damaged, too large, or changes anything beyond hours
and the guide date, the site keeps the guide it is serving and writes one line
to stderr naming the kind of failure. At startup that guide is the bundled one.
The site also holds the guide date to the rule above. A file whose date
differs from the bundled guide while no hours differ from it is refused, and so
is a file that carries the hours already being served under a later day. The
exact bundled bytes, a return to an earlier snapshot and any real hours change
are still taken. A file counts as looked at only once its bytes were read. If opening or reading
it fails, the same file is tried again at the next look, and the guide in use
stays. A database outage changes nothing for the site, since `pull` then leaves
the file alone.

Limit. When a new bundled `data.json` ships (for example after a menu import),
the site refuses snapshots built on the old bundle and serves the new bundle,
so carry the published hours into that bundle in its pull request. The store
cannot be moved to a new bundle in place, because `seed` never replaces a head.
Publishing stays stopped until the owner sets up an empty store (a new database,
or the `valley_guide` schema dropped and `init` run again) and the publisher
seeds it from the new checkout. That step is manual on purpose in this slice.

## What stops publication

`push` refuses, exits 1 and leaves the head where it was when any of these
holds.

- A release file is missing, empty, a link, too large or not strict JSON
  (duplicate keys and non-finite numbers count as damage).
- The audit is not a `valley-table.guide-ledger.v1` ledger, its parent,
  revision or day is malformed, or its last run is not this release.
- The guide bytes on disk do not hash to the audited revision.
- `exceptions` is not empty, or `publication_hold` in the last run or in the
  notices is missing or not empty.
- `notices.json` is for another day, its `notices` list is not the same as the
  last run's, or any notice in it is not `expired`. The gate holds publication
  for every live notice, so a live notice beside an empty hold list is refused
  as a contradiction.
- The run's Explore index is not `verified`, `action: keep`, `changed: false`
  and `embed: 0`.
- The head is not the release's parent (a stale base or a writer that lost the
  race). A second writer waits for the first, then sees the moved head and is
  refused as stale. If the wait passes five seconds it gives up with exit 3
  instead.
- The guide differs from the head in anything but canonical weekly hours and
  the guide date, as described above.
- An audit entry id is used twice, or an entry the latest run applied (status
  `applied`, based on this parent, released this day) is not `kind: hours`,
  `review_state: approved` with a `sha256:` evidence digest.
- `material.json` is not exactly the difference between the head and the
  release. It must be a list with one row per changed branch
  (`field: hours`, `before` and `after` equal to the old and new text, `changes`
  naming at least one applied entry of that same branch), one row for a moved
  guide date (`branch: null`, `field: updated`, no entry ids), and no other row
  or key. Every applied entry must be named in a row, so an approval cannot be
  borrowed from another branch or release, or left over. A release that changes
  nothing has an empty list.
- The revision was head before and `--after-rollback` was not given. This
  covers the revision a rollback left and every revision it skipped.
- There is no head yet, or the stored head does not match its own digest.

A refusal (exit 1) always leaves the head unchanged. Refusal messages name the
rule and never quote guide or review text.

A database error, a lock or statement timeout, or missing psycopg exits 3.
Exit 3 does not by itself say where the head is.

- When the failure came before the commit was sent (no connection, a lock or
  statement timeout, a constraint error), the transaction was not committed and
  the head is unchanged.
- When the connection was lost while the commit was being sent or
  acknowledged, the outcome is unknown. The server may have committed and the
  head may have moved, although the command reported a failure.

So after exit 3 from `push`, `seed` or `rollback`, never assume the step was
undone. Run `status` first and compare the head it prints with the digest you
expect. That is the release's revision (`sha256sum public/data.json`), the
rollback target, or the previous head. If the head is already the intended revision,
the step is done and needs no retry. If it is still the previous head, run the
same command again. Do not reset, reseed or drop anything to clear the
doubt, and do not roll back on a guess.

Publish only from a fresh base and ledger that the gate accepted. A held or
refused release directory must never replace the accepted base or ledger that
the next run builds on.

## Rollback

```sh
PGSERVICE=valley-reader    python3 -IB research/guide_store.py status
PGSERVICE=valley-publisher python3 -IB research/guide_store.py rollback --to TARGET_REV --expect-head CURRENT_REV
PGSERVICE=valley-reader    flock /srv/valley-handoff/pull.lock python3 -IB research/guide_store.py pull --out /srv/valley-handoff/guide.snapshot
```

The manual pull takes the same lock as the scheduled one and waits for it, so
the two never write the target at once.

`--to` names the head you want and must be a stored revision. `--expect-head`
names the head you believe is current, and the command is refused when it is
not. The seeded bundle stays stored, so its revision (`sha256sum site/data.json`)
is always a valid target and returns the site to the bundled bytes. The site
follows within the pull interval plus five seconds.

A rollback sticks. `push` never moves the head to a revision that was head
before unless someone passes `--after-rollback`. After A, B, C and a rollback
from C to A, a scheduled replay of the old release for B is therefore refused,
although A is its parent. A push of the revision that is head now stays a
harmless replay. Releases built on a revision that is no longer head are
refused as stale.

Limits. Rollback restores a stored guide. It does not edit the ledger or the
release directory, so the gate must be told separately. For an immediate stop
that needs no database, restart the site without `--hours-snapshot`, or remove
the snapshot file and restart. Removing the file alone does not revert a
running site, because a missing file keeps the last good guide.

## Rehearsal

Use a disposable local PostgreSQL and synthetic data only.

1. Create a throwaway database and export `PGDATABASE`, `PGHOST` and friends
   (or a `PGSERVICE`) for it.
2. Run the scenarios on it. Each test makes its own schemas `vt_test_<random>`
   and drops only those.

   ```sh
   VALLEY_GUIDE_TEST_PG=1 python3 -B -m unittest discover -s tests -p 'test_guide_*.py' -v
   ```

   `PostgresTest` covers publication, an overlapping second writer refused as
   stale, two seeds of an empty store, a stale base, bad changes, material and
   entries that do not match the change, held and damaged releases, replay,
   return to the previous version, rollback to the seeded bytes, a replay of a
   skipped revision and the append-only triggers.
   `test_guide_refresh.py` covers the local server: the whole-guide switch
   across pages, APIs, search and MCP, the day boundary, bad files, a missing
   file and rollback, with no database.
3. By hand, with the real roles on the same database: `init`, `seed`, `push` a
   CES-1817 release directory, `push` it again (replay), `pull`, start
   `site/server.py --hours-snapshot`, and compare `/api/restaurants` with the
   release's `public/data.json`. Stop PostgreSQL and run `pull` (exit 3, file
   and site unchanged). Start it, `rollback` to the seed revision, `pull`, and
   compare `/api/restaurants` with `site/data.json`.

Without `VALLEY_GUIDE_TEST_PG=1` the same scenarios run against an in-memory
stand-in and need neither PostgreSQL nor psycopg, which is what CI runs.
