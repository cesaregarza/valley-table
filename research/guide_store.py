#!/usr/bin/env python3
"""Operator tool that hands gated hours-only guide releases to the site through PostgreSQL.

    python3 -IB research/guide_store.py init [--publisher ROLE] [--reader ROLE]
    python3 -IB research/guide_store.py seed
    python3 -IB research/guide_store.py push RELEASE_DIR [--after-rollback]
    python3 -IB research/guide_store.py pull --out FILE
    python3 -IB research/guide_store.py status [--file FILE]
    python3 -IB research/guide_store.py rollback --to REVISION --expect-head REVISION

Each command runs once and exits, so a timer can call push and pull. The
database is the one libpq finds through PGSERVICE or the other standard PG*
variables. No connection string is ever an argument and none is printed.
Database commands need psycopg 3, everything else is the standard library.

Exit status: 0 done (a replay or an unchanged head included), 1 refused with
the head untouched, 3 the database or a file could not be used. See
research/guide-store.md for roles, scheduling and rollback.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import pathlib
import re
import stat
import sys
import tempfile
import time
from datetime import date
from typing import NamedTuple

# The reviewed site modules sit in ../site. The checks a release must pass here are
# the same functions the running site applies to a snapshot file.
SITE_DIR = pathlib.Path(__file__).resolve().parent.parent / "site"
if str(SITE_DIR) not in sys.path:
    sys.path.insert(0, str(SITE_DIR))

import server  # noqa: E402

SCHEMA = "valley_guide"
LEDGER_KIND = "valley-table.guide-ledger.v1"
GUIDE_FILE = "public/data.json"
AUDIT_FILE = "review/audit.json"
NOTICES_FILE = "review/notices.json"
MATERIAL_FILE = "review/material.json"
# Review files that must be present. The report is for people and is not read for decisions.
REVIEW_FILES = (AUDIT_FILE, NOTICES_FILE, MATERIAL_FILE, "review/report.txt")
MATERIAL_KEYS = {"branch", "field", "before", "after", "changes"}
MAX_REVIEW = 4_000_000
HEX = re.compile(r"^[0-9a-f]{64}$")
EVIDENCE = re.compile(r"^sha256:[0-9a-f]{64}$")
IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
LOCK_TIMEOUT = "5s"
STATEMENT_TIMEOUT = "30s"
CONNECT_TIMEOUT = 10
MAX_ATTEMPTS = 5
RETRY_SECONDS = 2
SNAPSHOT_MODE = 0o444
SNAPSHOT_FILE_MAX = server.SNAPSHOT_HEADER + 1 + server.MAX_GUIDE

# One statement each. {s} is the schema and {cap} the byte cap.
DDL = (
    "CREATE SCHEMA IF NOT EXISTS {s}",
    """CREATE TABLE IF NOT EXISTS {s}.revision (
        revision text PRIMARY KEY,
        body bytea NOT NULL CHECK (octet_length(body) BETWEEN 1 AND {cap}),
        stored_at timestamptz NOT NULL DEFAULT now(),
        CHECK (revision = encode(sha256(body), 'hex')))""",
    """CREATE TABLE IF NOT EXISTS {s}.head (
        only_row boolean PRIMARY KEY DEFAULT true CHECK (only_row),
        revision text NOT NULL REFERENCES {s}.revision,
        moved_at timestamptz NOT NULL DEFAULT now())""",
    """CREATE TABLE IF NOT EXISTS {s}.history (
        seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        action text NOT NULL CHECK (action IN ('seed', 'push', 'rollback')),
        parent text REFERENCES {s}.revision,
        revision text NOT NULL REFERENCES {s}.revision,
        as_of date,
        moved_at timestamptz NOT NULL DEFAULT now())""",
    """CREATE OR REPLACE FUNCTION {s}.keep() RETURNS trigger LANGUAGE plpgsql AS
        $$ BEGIN RAISE EXCEPTION 'guide revisions and history are append-only'; END $$""",
    "CREATE OR REPLACE TRIGGER keep_rows BEFORE UPDATE OR DELETE ON {s}.revision"
    " FOR EACH ROW EXECUTE FUNCTION {s}.keep()",
    "CREATE OR REPLACE TRIGGER keep_table BEFORE TRUNCATE ON {s}.revision"
    " FOR EACH STATEMENT EXECUTE FUNCTION {s}.keep()",
    "CREATE OR REPLACE TRIGGER keep_rows BEFORE UPDATE OR DELETE ON {s}.history"
    " FOR EACH ROW EXECUTE FUNCTION {s}.keep()",
    "CREATE OR REPLACE TRIGGER keep_table BEFORE TRUNCATE ON {s}.history"
    " FOR EACH STATEMENT EXECUTE FUNCTION {s}.keep()",
)
PUBLISHER_GRANTS = (
    "GRANT USAGE ON SCHEMA {s} TO {role}",
    "GRANT SELECT, INSERT ON {s}.revision, {s}.history TO {role}",
    "GRANT SELECT, INSERT, UPDATE ON {s}.head TO {role}",
)
READER_GRANTS = (
    "GRANT USAGE ON SCHEMA {s} TO {role}",
    "GRANT SELECT ON {s}.head, {s}.revision TO {role}",
)


class Refused(Exception):
    """The input or the head does not allow this step. Nothing was changed. Messages carry no guide or review text."""


class Unavailable(Exception):
    """The database or a file could not be used. Nothing was changed."""


class Release(NamedTuple):
    parent: str
    revision: str
    as_of: str
    body: bytes  # the exact bytes of public/data.json, the only part that is ever stored
    data: dict
    applied: dict  # entry id -> branch, for each approved hours change the latest run applied
    material: list  # the rows of review/material.json


def digest(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def is_day(value: object) -> bool:
    if not isinstance(value, str) or not server.DAY.match(value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def read_regular(path: pathlib.Path, limit: int) -> bytes:
    """The bytes of a regular, nonempty file of at most limit bytes. Links and anything else are refused."""
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise OSError
        with open(path, "rb") as fh:
            raw = fh.read(limit + 1)
    except OSError:
        raise Refused("%s: missing or not a readable regular file" % path.name) from None
    if not 0 < len(raw) <= limit:
        raise Refused("%s: empty or too large" % path.name)
    return raw


def parse(raw: bytes, name: str):
    try:
        return server.strict_json(raw)
    except ValueError:
        raise Refused("%s: not strict JSON" % name) from None


def guide_data(body: bytes) -> dict:
    """The parsed guide in these bytes, after the checks the site makes when it loads one."""
    if not 0 < len(body) <= server.MAX_GUIDE:
        raise Refused("guide: empty or over %d bytes" % server.MAX_GUIDE)
    data = parse(body, "guide")
    try:
        server.Guide(data, "")
    except (ValueError, TypeError, AttributeError):
        raise Refused("guide: not a valid guide") from None
    return data


def load_release(directory: str) -> Release:
    """A CES-1817 release directory, checked on its own before any database step.

    The audit must be a guide ledger whose last run is this release, with no
    exception, no publication hold, and a verified Explore index that is kept,
    unchanged and needs no embedding. The notices file must repeat the run's
    notices, all of them expired. The revision must be the SHA-256 of the
    guide bytes as they are on disk. Every entry the run applied must be an
    approved hours change for this release day. check_change() later ties
    those entries and the material rows to the actual difference.
    """
    root = pathlib.Path(directory)
    body = read_regular(root / GUIDE_FILE, server.MAX_GUIDE)
    review = {name: read_regular(root / name, MAX_REVIEW) for name in REVIEW_FILES}
    audit = parse(review[AUDIT_FILE], "audit.json")
    notices = parse(review[NOTICES_FILE], "notices.json")
    material = parse(review[MATERIAL_FILE], "material.json")
    if not isinstance(material, list) or not all(isinstance(row, dict) for row in material):
        raise Refused("material.json: not a list of changes")
    if not isinstance(audit, dict) or audit.get("kind") != LEDGER_KIND:
        raise Refused("audit.json: not a guide ledger")
    parent, revision, as_of = audit.get("parent"), audit.get("revision"), audit.get("as_of")
    if not (isinstance(parent, str) and HEX.match(parent) and isinstance(revision, str) and HEX.match(revision)
            and is_day(as_of)):
        raise Refused("audit.json: parent, revision or day is malformed")
    if revision != digest(body):
        raise Refused("guide bytes do not match the audited revision")
    if audit.get("exceptions") != {}:
        raise Refused("audit.json: open exceptions")
    runs = audit.get("runs")
    run = runs[-1] if isinstance(runs, list) and runs else None
    if not isinstance(run, dict) or (run.get("parent"), run.get("revision"), run.get("as_of")) != (parent, revision, as_of):
        raise Refused("audit.json: the last run is not this release")
    listed = notices.get("notices") if isinstance(notices, dict) else None
    if not isinstance(listed, list) or notices.get("as_of") != as_of or listed != run.get("notices"):
        raise Refused("notices.json: not the notices of this release")
    # The gate holds publication for every notice that has not expired, so a live notice
    # beside an empty hold list is a contradiction, not a release. A notice only counts as
    # expired when its own dates say so: real days, in order, ending before the release day.
    live = [n for n in listed if not (
        isinstance(n, dict) and n.get("state") == "expired" and is_day(n.get("from")) and is_day(n.get("to"))
        and n["from"] <= n["to"] < as_of)]
    if live or run.get("publication_hold") != [] or notices.get("publication_hold") != []:
        raise Refused("release is held or its hold state is missing or inconsistent")
    index = run.get("index")
    if not (isinstance(index, dict) and index.get("verified") is True and index.get("action") == "keep"
            and index.get("changed") is False and type(index.get("embed")) is int and index["embed"] == 0):
        raise Refused("audit.json: the Explore index is not verified, kept and free of embedding work")
    entries = audit.get("entries")
    if not isinstance(entries, list) or not all(
            isinstance(e, dict) and isinstance(e.get("id"), str) and e["id"] for e in entries):
        raise Refused("audit.json: entries are missing or malformed")
    if len({e["id"] for e in entries}) != len(entries):
        raise Refused("audit.json: an entry id is used twice")
    applied = {}
    for e in entries:
        # What the latest run put in the guide: applied on this parent, released this day.
        if (e.get("status"), e.get("base_revision"), e.get("release_day")) != ("applied", parent, as_of):
            continue
        if not (e.get("kind") == "hours" and e.get("review_state") == "approved" and isinstance(e.get("branch"), str)
                and isinstance(e.get("evidence"), str) and EVIDENCE.match(e["evidence"])):
            raise Refused("audit.json: the run applied something that is not an approved hours change")
        applied[e["id"]] = e["branch"]
    return Release(parent, revision, as_of, body, guide_data(body), applied, material)


def check_change(parent_body: bytes, release: Release) -> list[str]:
    """Ids whose hours this release changes, after checking that the change is allowed.

    Against the parent's exact bytes the release may differ only in canonical
    weekly hours and in a guide date that moves forward, no later than the
    release day, alongside such a change. review/material.json must then list
    exactly that difference: one hours row per changed branch with the old and
    new text and the ids of the approved entries behind it, one row for a moved
    guide date, and nothing else. Every entry the run applied must be credited
    in a row for its own branch, so approvals cannot be borrowed or left over.
    """
    old = parse(parent_body, "stored head")
    try:
        changed = server.hours_changes(old, release.data)
    except ValueError as exc:
        raise Refused("change not allowed: %s" % exc) from None
    was, now = old.get("updated"), release.data.get("updated")
    if now != was and not (changed and now <= release.as_of):
        raise Refused("change not allowed: guide date without an hours change, or past the release day")
    before = {r["id"]: r.get("hours") for r in old["restaurants"]}
    after = {r["id"]: r.get("hours") for r in release.data["restaurants"]}
    expected = {(branch, "hours"): [before[branch], after[branch]] for branch in changed}
    if now != was:
        expected[(None, "updated")] = [was, now]
    credited: list[str] = []
    for row in release.material:
        branch, ids = row.get("branch"), row.get("changes")
        if (set(row) != MATERIAL_KEYS or not isinstance(branch, (str, type(None))) or not isinstance(row["field"], str)
                or not isinstance(ids, list) or not all(isinstance(i, str) for i in ids) or len(set(ids)) != len(ids)):
            raise Refused("change not allowed: material.json has a malformed row")
        pair = expected.pop((branch, row["field"]), None)
        # Compared as JSON text, so null, "" and numbers never stand in for each other.
        if pair is None or json.dumps(pair) != json.dumps([row["before"], row["after"]]):
            raise Refused("change not allowed: material.json does not match the change")
        if (not ids) != (branch is None) or any(release.applied.get(i) != branch for i in ids):
            raise Refused("change not allowed: material.json credits an entry that is not approved for that branch")
        credited += ids
    if expected or sorted(credited) != sorted(release.applied):
        raise Refused("change not allowed: material.json and the applied entries do not cover the same changes")
    return changed


class Store:
    """The guide tables over one psycopg connection: stored revisions, the single head and its history."""

    def __init__(self, conn, schema: str = SCHEMA):
        if not IDENT.match(schema):
            raise ValueError("schema name")
        from psycopg import sql
        self.conn, self.sql, self.schema = conn, sql, schema

    def q(self, text: str, **names: str):
        idents = {k: self.sql.Identifier(v) for k, v in names.items()}
        return self.sql.SQL(text).format(s=self.sql.Identifier(self.schema), cap=self.sql.Literal(server.MAX_GUIDE), **idents)

    @contextlib.contextmanager
    def transaction(self):
        """One transaction with bounded waits. Leaving it by an exception undoes every step."""
        with self.conn.transaction():
            self.conn.execute("SET LOCAL lock_timeout = '%s'" % LOCK_TIMEOUT)
            self.conn.execute("SET LOCAL statement_timeout = '%s'" % STATEMENT_TIMEOUT)
            yield

    def init(self, publisher: str | None = None, reader: str | None = None) -> None:
        for statement in DDL:
            self.conn.execute(self.q(statement))
        for role, grants in ((publisher, PUBLISHER_GRANTS), (reader, READER_GRANTS)):
            for statement in grants if role else ():
                self.conn.execute(self.q(statement, role=role))

    def lock(self) -> None:
        """Let one writer at a time past this point until its transaction ends.

        Taken before a writer's first read, so each writer sees everything the one
        before it committed, also when there is no head row yet to lock. The wait
        is bounded by the lock timeout.
        """
        self.conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                          ("valley-table.guide-store." + self.schema,))

    def head(self) -> tuple[str, bytes] | None:
        """(revision, guide bytes) of the head. The head row and the bytes are two plain reads."""
        row = self.conn.execute(self.q("SELECT revision FROM {s}.head")).fetchone()
        return None if row is None else (row[0], self.body(row[0]))

    def body(self, revision: str) -> bytes | None:
        row = self.conn.execute(self.q("SELECT body FROM {s}.revision WHERE revision = %s"), (revision,)).fetchone()
        return None if row is None else bytes(row[0])

    def put(self, revision: str, body: bytes) -> None:
        self.conn.execute(self.q("INSERT INTO {s}.revision (revision, body) VALUES (%s, %s) ON CONFLICT DO NOTHING"),
                          (revision, body))

    def move(self, action: str, parent: str | None, revision: str, as_of: str | None = None) -> None:
        """Point the head at a stored revision and record the move. The caller holds the writer lock.

        An existing head row is updated. Only an empty store gets a row inserted,
        and that insert fails rather than replace a row it did not see.
        """
        moved = self.conn.execute(self.q("UPDATE {s}.head SET revision = %s, moved_at = now()"), (revision,))
        if moved.rowcount == 0:
            self.conn.execute(self.q("INSERT INTO {s}.head (revision) VALUES (%s)"), (revision,))
        self.conn.execute(self.q(
            "INSERT INTO {s}.history (action, parent, revision, as_of) VALUES (%s, %s, %s, %s::date)"),
            (action, parent, revision, as_of))


def locked_head(store) -> tuple[str, bytes] | None:
    """The head as a writer sees it: after every earlier writer, and before any later one."""
    store.lock()
    head = store.head()
    if head is not None and (head[1] is None or digest(head[1]) != head[0]):
        raise Refused("stored head does not match its revision")
    return head


def seed(store, body: bytes) -> tuple[str, str]:
    """Make the bundled guide the first head of an empty store. A store with a head is never reseeded."""
    if not guide_data(body)["restaurants"]:
        raise Refused("guide: no branches")
    revision = digest(body)
    with store.transaction():
        head = locked_head(store)
        if head is not None:
            if head[0] == revision:
                return "unchanged", revision
            raise Refused("a head exists: seed only starts an empty store")
        store.put(revision, body)
        store.move("seed", None, revision)
    return "seeded", revision


def publish(store, release: Release, after_rollback: bool = False) -> tuple[str, str]:
    """Advance the head from the release's parent to the release, or do nothing on a replay.

    A revision that was head before is only published again with after_rollback,
    so a scheduled replay of an old release cannot move the head after a rollback.
    """
    with store.transaction():
        head = locked_head(store)
        if head is None:
            raise Refused("no head yet: seed first")
        current, body = head
        if current == release.revision:
            return ("unchanged" if release.parent == release.revision else "replay"), current
        if current != release.parent:
            raise Refused("stale release: the head is not its parent")
        if store.body(release.revision) is not None and not after_rollback:
            raise Refused("this revision was head before: pass --after-rollback to publish it again")
        check_change(body, release)
        store.put(release.revision, release.body)
        store.move("push", current, release.revision, release.as_of)
    return "published", release.revision


def rollback(store, to: str, expect_head: str) -> tuple[str, str]:
    """Move the head from expect_head back to a revision already stored, such as the seeded bundle."""
    with store.transaction():
        head = locked_head(store)
        if head is None or head[0] != expect_head:
            raise Refused("the head is not the expected revision")
        if to == expect_head:
            return "unchanged", to
        body = store.body(to)
        if body is None or digest(body) != to:
            raise Refused("no such stored revision")
        store.move("rollback", expect_head, to)
    return "rolled back", to


def fetch(store) -> tuple[str, bytes]:
    """The head as (revision, guide bytes), read without a lock and checked against its revision and the cap."""
    with store.transaction():
        head = store.head()
    if head is None:
        raise Refused("no head yet: seed first")
    revision, body = head
    if digest(body) != revision or not 0 < len(body) <= server.MAX_GUIDE:
        raise Refused("stored head does not match its revision")
    return head


def snapshot_bytes(body: bytes) -> bytes:
    header = {"kind": server.SNAPSHOT_KIND, "revision": digest(body), "size": len(body)}
    return json.dumps(header, separators=(",", ":")).encode() + b"\n" + body


def held(path: str, read_only: bool = False) -> bytes | None:
    """The guide bytes a valid snapshot file already holds, or None.

    Only a regular file within the size bound is read, and the open never waits,
    so a pipe, device or link put at the path reads as None. With read_only the
    file must also have exactly the mode pull gives it.
    """
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_size > SNAPSHOT_FILE_MAX
                or (read_only and stat.S_IMODE(st.st_mode) != SNAPSHOT_MODE)):
            return None
        with open(fd, "rb", closefd=False) as fh:
            return server.snapshot_body(fh.read(SNAPSHOT_FILE_MAX + 1))
    except (OSError, ValueError):
        return None
    finally:
        os.close(fd)


def write_snapshot(path: str, body: bytes) -> bool:
    """Put the guide at path as a read-only snapshot file, all at once. False when it is already there.

    The file is written beside its final place, synced, then renamed over it,
    so a reader sees the old file or the new one and never a part of either.
    A file with the right bytes but any other mode is replaced the same way.
    """
    if held(path, read_only=True) == body:
        return False
    target = pathlib.Path(path).absolute()
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=target.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(snapshot_bytes(body))
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, SNAPSHOT_MODE)
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    with contextlib.suppress(OSError):  # make the rename itself durable where the platform allows
        fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    return True


@contextlib.contextmanager
def database(schema: str = SCHEMA):
    """A Store on the database libpq selects from its service file and PG* variables. Errors name no host or account."""
    try:
        import psycopg
    except ImportError:
        raise Unavailable("database commands need psycopg 3") from None
    try:
        conn = psycopg.connect("", connect_timeout=CONNECT_TIMEOUT, application_name="valley-guide-store")
    except psycopg.Error as exc:
        raise Unavailable("database: cannot connect (%s)" % type(exc).__name__) from None
    try:
        with conn:
            yield Store(conn, schema)
    except psycopg.Error as exc:
        raise Unavailable("database: %s %s" % (type(exc).__name__, exc.sqlstate or "")) from None


def cmd_init(args) -> str:
    for role in (args.publisher, args.reader):
        if role is not None and not IDENT.match(role):
            raise Refused("role names are lowercase letters, digits and underscores")
    if args.publisher is not None and args.publisher == args.reader:
        raise Refused("the publisher and the reader must be different roles")
    with database() as store, store.transaction():
        store.init(args.publisher, args.reader)
    return "initialized"


def cmd_seed(args) -> str:
    """Seed from the guide bundled with this checkout and from nowhere else."""
    body = read_regular(SITE_DIR / "data.json", server.MAX_GUIDE)
    with database() as store:
        return "%s %s" % seed(store, body)


def cmd_push(args) -> str:
    release = load_release(args.release)
    with database() as store:
        return "%s %s" % publish(store, release, args.after_rollback)


def cmd_pull(args) -> str:
    for attempt in range(1, args.attempts + 1):
        try:
            with database() as store:
                revision, body = fetch(store)
            break
        except Unavailable:
            if attempt == args.attempts:
                raise
            time.sleep(RETRY_SECONDS)
    try:
        wrote = write_snapshot(args.out, body)
    except OSError as exc:
        raise Unavailable("snapshot file: %s" % type(exc).__name__) from None
    return "%s %s" % ("written" if wrote else "current", revision)


def cmd_status(args) -> str:
    with database() as store:
        revision, body = fetch(store)
    line = "head %s %d bytes" % (revision, len(body))
    if args.file is None:
        return line
    if held(args.file) != body:
        raise Refused("%s, and the snapshot file is missing, damaged or not this head" % line)
    return line + ", snapshot file current"


def cmd_rollback(args) -> str:
    with database() as store:
        return "%s %s" % rollback(store, args.to, args.expect_head)


def revision_arg(value: str) -> str:
    if not HEX.match(value):
        raise argparse.ArgumentTypeError("a revision is 64 lowercase hex digits")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init", help="create the tables, and grant the two roles when named")
    p.add_argument("--publisher", metavar="ROLE")
    p.add_argument("--reader", metavar="ROLE")
    p.set_defaults(run=cmd_init)
    p = sub.add_parser("seed", help="make the bundled site/data.json the first head of an empty store")
    p.set_defaults(run=cmd_seed)
    p = sub.add_parser("push", help="publish one gated release directory")
    p.add_argument("release", metavar="RELEASE_DIR")
    p.add_argument("--after-rollback", action="store_true", help="publish a revision that was head before")
    p.set_defaults(run=cmd_push)
    p = sub.add_parser("pull", help="write the head to a snapshot file for the site")
    p.add_argument("--out", required=True, metavar="FILE")
    p.add_argument("--attempts", type=int, default=2, choices=range(1, MAX_ATTEMPTS + 1))
    p.set_defaults(run=cmd_pull)
    p = sub.add_parser("status", help="show the head, and check a snapshot file against it")
    p.add_argument("--file", metavar="FILE")
    p.set_defaults(run=cmd_status)
    p = sub.add_parser("rollback", help="move the head back to a stored revision")
    p.add_argument("--to", required=True, type=revision_arg, metavar="REVISION")
    p.add_argument("--expect-head", required=True, type=revision_arg, metavar="REVISION")
    p.set_defaults(run=cmd_rollback)
    args = parser.parse_args(argv)
    try:
        print(args.run(args))
    except Refused as exc:
        print("refused: %s" % exc, file=sys.stderr)
        return 1
    except Unavailable as exc:
        print("unavailable: %s" % exc, file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
