"""Tests for research/guide_store.py, the hours-only publisher. Run with
python3 -m unittest discover -s tests

Everything here is synthetic. The scenarios run against an in-memory stand-in
for the guide tables. They run again on PostgreSQL only when
VALLEY_GUIDE_TEST_PG=1 is set, psycopg 3 is installed and libpq (PGSERVICE or
PG* variables) points at a disposable database. That run makes its own schemas
named vt_test_<random> and drops only those.
"""

import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
import pathlib
import secrets
import shutil
import stat
import tempfile
import threading
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("valley_guide_store", ROOT / "research" / "guide_store.py")
gs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gs)
server = gs.server

DAY = "2026-12-18"
NEW = "Mon–Thu 11 am–10 pm · Fri–Sat 11 am–11 pm · Sun 11 am–10 pm"
NEXT = "Mon Closed · Tue–Sun 7:30 am–2 pm, 5–9 pm"
# Historic texts on branches a release leaves alone. Neither is canonical and one does not parse.
OLD = "Daily 7:00 AM–3:00 PM"
ODD = "Typically listed daily 7 a.m.–2 p.m. · another directory lists closing at 1 p.m."
EMPTY_GUIDE = b'{"restaurants":[],"private_ignored":true}\n'
LIVE_NOTICE = {"id": "n1", "branch": "uno", "from": DAY, "to": DAY, "listed": "Closed", "state": "active"}
# A notice is over only once its last day is before the release day.
PAST_NOTICE = {**LIVE_NOTICE, "from": "2026-12-16", "to": "2026-12-17", "state": "expired"}


def branch(rid, name, hours_text):
    return {"id": rid, "name": name, "city": "McAllen", "street": "1 Main St", "cuisine": "Mexican",
            "food": "Tacos", "description": "", "hours": hours_text, "price": 9, "priceBasis": "restaurant",
            "menu": [{"dish": "Taco", "price": 2.5}], "activity": "recent", "serviceDate": "2026-12-01",
            "checked": "2026-12-10", "sources": [{"label": "Site", "url": "https://example.com/" + rid}]}


BASE = {"updated": "2026-12-17", "research": {"visits": 3, "posts": 5},
        "restaurants": [branch("uno", "Taquería Uno", ""), branch("dos", "Café Dos", OLD),
                        branch("tres", "Tres", ODD), branch("cuatro", "Cuatro", "")]}


def encode(data):
    return (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def digest(body):
    return hashlib.sha256(body).hexdigest()


def edit(data, updated=None, **hours_by_id):
    """A copy of a guide with new hours on the named branches and, when given, a new guide date."""
    out = copy.deepcopy(data)
    for r in out["restaurants"]:
        if r["id"] in hours_by_id:
            r["hours"] = hours_by_id[r["id"]]
    if updated:
        out["updated"] = updated
    return out


def changed(fn):
    """BASE with canonical hours on the first branch and one more change made by fn."""
    out = edit(BASE, uno=NEW)
    fn(out)
    return out


def entry_id(branch_id, day=DAY):
    return "e-%s-%s" % (branch_id, day)


def entry(branch_id, base, day):
    return {"base_revision": base, "branch": branch_id, "kind": "hours", "status": "applied",
            "review_state": "approved", "evidence": "sha256:" + "a" * 64, "id": entry_id(branch_id, day),
            "release_day": day}


def write_release(root, parent_body, data, *, approve=None, as_of=DAY, tweak=None, body=None, files=None):
    """A release directory in the shape the CES-1817 gate writes.

    The material rows list the real difference from the parent, as the gate's
    do: a row for a moved guide date, then one hours row per changed branch in
    id order. approve names the branches with an applied entry and defaults to
    the branches whose hours changed. tweak(audit, notices, material) edits the
    review files before they are written and files replaces whole files.
    """
    body = encode(data) if body is None else body
    parent, revision = digest(parent_body), digest(body)
    old = json.loads(parent_body)
    was = {r["id"]: r.get("hours") for r in old["restaurants"]}
    now = {r["id"]: r.get("hours") for r in data["restaurants"]}
    moved = sorted(b for b in now if b in was and was[b] != now[b])
    approve = moved if approve is None else approve
    material = []
    if old.get("updated") != data.get("updated"):
        material.append({"branch": None, "field": "updated", "before": old.get("updated"),
                         "after": data.get("updated"), "changes": []})
    material += [{"branch": b, "field": "hours", "before": was[b], "after": now[b],
                  "changes": [entry_id(b, as_of) if b in approve else "nobody"]} for b in moved]
    run = {"parent": parent, "revision": revision, "as_of": as_of, "events": [], "notices": [],
           "publication_hold": [],
           "index": {"verified": True, "action": "keep", "embed": 0, "changed": False}}
    audit = {"kind": "valley-table.guide-ledger.v1", "parent": parent, "revision": revision, "as_of": as_of,
             "exceptions": {},
             "runs": [{**copy.deepcopy(run), "parent": "0" * 64, "revision": parent, "as_of": "2026-12-11"}, run],
             # The first entry was applied in an older release, so it approves nothing here.
             "entries": [entry("cuatro", "f" * 64, "2026-12-11")] + [entry(b, parent, as_of) for b in approve]}
    notices = {"as_of": as_of, "publication_hold": [], "notices": [], "runtime_limit": "synthetic"}
    if tweak:
        tweak(audit, notices, material)
    written = {"public/data.json": body, "review/audit.json": json.dumps(audit).encode(),
               "review/notices.json": json.dumps(notices).encode(),
               "review/material.json": json.dumps(material, ensure_ascii=False).encode(),
               "review/report.txt": b"synthetic report\n", **(files or {})}
    root = pathlib.Path(root)
    (root / "public").mkdir()
    (root / "review").mkdir()
    for name, raw in written.items():
        (root / name).write_bytes(raw)
    return str(root)


class FakeStore:
    """The Store interface in memory. One mutex stands in for the writer lock."""

    def __init__(self):
        self.revisions, self.current, self.history = {}, None, []
        self.mutex = threading.RLock()

    @contextlib.contextmanager
    def transaction(self):
        with self.mutex:
            saved = dict(self.revisions), self.current, list(self.history)
            try:
                yield
            except BaseException:
                self.revisions, self.current, self.history = saved
                raise

    def lock(self):
        pass  # every transaction here already holds the mutex

    def head(self):
        return None if self.current is None else (self.current, self.revisions[self.current])

    def body(self, revision):
        return self.revisions.get(revision)

    def put(self, revision, body):
        self.revisions.setdefault(revision, body)

    def move(self, action, parent, revision, as_of=None):
        self.current = revision
        self.history.append((action, parent, revision))


class Scenarios:
    """Publication rules, run against whichever store make_store() gives."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = self.make_store()
        self.seed_body = encode(BASE)
        self.assertEqual(gs.seed(self.store, self.seed_body), ("seeded", digest(self.seed_body)))

    def release(self, data, parent=None, **options):
        return write_release(tempfile.mkdtemp(dir=self.tmp), parent or self.seed_body, data, **options)

    def head(self):
        return gs.fetch(self.store)[0]

    def publish(self, data, parent=None, **options):
        loaded = gs.load_release(self.release(data, parent, **options))
        self.assertEqual(gs.publish(self.store, loaded), ("published", loaded.revision))
        return loaded

    def refused(self, directory, **options):
        """The refusal message for a release that must leave the head where it was."""
        head = self.head()
        with self.assertRaises(gs.Refused) as caught:
            gs.publish(self.store, gs.load_release(directory), **options)
        self.assertEqual(self.head(), head)
        return str(caught.exception)

    def racing(self, step):
        """Start step() on a thread. Returns the thread and the list its outcome lands in."""
        results = []

        def run():
            try:
                results.append(step()[0])
            except Exception as exc:
                results.append("%s: %s" % (type(exc).__name__, exc))

        return threading.Thread(target=run), results

    # -- publication ------------------------------------------------------------

    def test_publish_stores_the_exact_guide_bytes(self):
        data = edit(BASE, updated=DAY, uno=NEW, dos=NEXT)
        loaded = self.publish(data)
        self.assertEqual(gs.fetch(self.store), (digest(encode(data)), encode(data)))
        self.assertEqual(gs.check_change(self.seed_body, loaded), ["uno", "dos"])
        self.assertEqual(loaded.applied, {entry_id("uno"): "uno", entry_id("dos"): "dos"})
        # Branches the release left alone keep their historic text, readable or not.
        kept = {r["id"]: r["hours"] for r in json.loads(gs.fetch(self.store)[1])["restaurants"]}
        self.assertEqual((kept["tres"], kept["cuatro"]), (ODD, ""))

    def test_replay_and_no_change_are_safe(self):
        directory = self.release(edit(BASE, uno=NEW))
        loaded = gs.load_release(directory)
        self.assertEqual(gs.publish(self.store, loaded), ("published", loaded.revision))
        for _ in range(2):
            self.assertEqual(gs.publish(self.store, gs.load_release(directory)), ("replay", loaded.revision))
        same = gs.load_release(self.release(edit(BASE, uno=NEW), parent=loaded.body))
        self.assertEqual((same.parent, same.revision, same.material), (loaded.revision, loaded.revision, []))
        self.assertEqual(gs.publish(self.store, same), ("unchanged", loaded.revision))
        self.assertEqual(self.head(), loaded.revision)

    def test_stale_base_is_refused(self):
        first = self.publish(edit(BASE, uno=NEW))
        stale = self.release(edit(BASE, dos=NEXT))  # still built on the seed
        self.assertIn("stale", self.refused(stale))
        self.assertEqual(self.head(), first.revision)
        self.publish(edit(BASE, uno=NEW, dos=NEXT), parent=first.body)

    def test_overlapping_writer_waits_then_is_refused_as_stale(self):
        first = gs.load_release(self.release(edit(BASE, uno=NEW)))
        second = gs.load_release(self.release(edit(BASE, dos=NEXT)))
        peer = self.peer(self.store)
        thread, results = self.racing(lambda: gs.publish(peer, second))
        with self.store.transaction():
            self.assertEqual(gs.publish(self.store, first)[0], "published")  # not yet committed
            thread.start()
            thread.join(0.5)
            self.assertTrue(thread.is_alive())  # the second writer waits
        thread.join(15)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].startswith("Refused: stale release"), results)
        self.assertEqual(self.head(), first.revision)

    def test_two_seeds_of_an_empty_store_cannot_both_win(self):
        first = self.make_store()
        peer = self.peer(first)
        thread, results = self.racing(lambda: gs.seed(peer, encode(edit(BASE, uno=NEW))))
        with first.transaction():
            self.assertEqual(gs.seed(first, self.seed_body)[0], "seeded")  # not yet committed
            thread.start()
            thread.join(0.5)
            self.assertTrue(thread.is_alive())  # the second seed waits though there is no head row yet
        thread.join(15)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(results), 1)
        self.assertTrue(results[0].startswith("Refused: a head exists"), results)
        self.assertEqual(gs.fetch(first), (digest(self.seed_body), self.seed_body))

    # -- refusals ---------------------------------------------------------------

    def test_changes_outside_hours_are_refused(self):
        cases = {
            "name": changed(lambda d: d["restaurants"][1].update(name="Other")),
            "menu price": changed(lambda d: d["restaurants"][0]["menu"][0].update(price=3)),
            "number type": changed(lambda d: d["restaurants"][0].update(price=9.0)),
            "new branch field": changed(lambda d: d["restaurants"][0].update(note="x")),
            "link": changed(lambda d: d["restaurants"][0]["sources"][0].update(url="https://example.org/x")),
            "activity": changed(lambda d: d["restaurants"][0].update(activity="indirect")),
            "branch order": changed(lambda d: d["restaurants"].reverse()),
            "dropped branch": changed(lambda d: d["restaurants"].pop()),
            "new branch": changed(lambda d: d["restaurants"].append(branch("cinco", "Cinco", NEW))),
            "branch id": changed(lambda d: d["restaurants"][3].update(id="otro")),
            "counts": changed(lambda d: d["research"].update(posts=6)),
            "new guide field": changed(lambda d: d.update(note="x")),
            "field order": changed(lambda d: d["restaurants"][2].update({"name": d["restaurants"][2].pop("name")})),
        }
        for name, data in cases.items():
            with self.subTest(name):
                message = self.refused(self.release(data))
                self.assertIn("change not allowed", message)
                for private in ("Taquería", "Other", "11 am", "example"):
                    self.assertNotIn(private, message)

    def test_hours_that_are_not_canonical_weekly_hours_are_refused(self):
        for text in ("Daily 11 am–10 pm", "Mon–Sat 11 am–10 pm", "Open 24 hours", "Mon-Sun 11am-10pm",
                     "Mon–Thu 11 am–10 pm · Fri–Sun 11 am–10 pm", NEW + " · menu at https://example.com",
                     NEW + " ", ODD, "", None, 7, [NEW]):
            with self.subTest(text):
                self.assertIn("regular weekly hours", self.refused(self.release(edit(BASE, dos=text))))

    def test_material_must_describe_the_actual_change(self):
        data = edit(BASE, updated=DAY, uno=NEW, dos=NEXT)  # rows: guide date, dos, uno

        def swap(a, n, m):
            m[1]["after"], m[2]["after"] = m[2]["after"], m[1]["after"]

        cases = {
            "swapped between branches": swap,
            "empty": lambda a, n, m: m.clear(),
            "hours row missing": lambda a, n, m: m.pop(),
            "date row missing": lambda a, n, m: m.pop(0),
            "row twice": lambda a, n, m: m.append(dict(m[2])),
            "row for an unchanged branch": lambda a, n, m: m.append(
                {"branch": "tres", "field": "hours", "before": ODD, "after": NEW, "changes": [entry_id("uno")]}),
            "wrong before": lambda a, n, m: m[1].update(before="Mon–Sun 9 am–5 pm"),
            "null before": lambda a, n, m: m[2].update(before=None),
            "wrong after": lambda a, n, m: m[2].update(after=NEXT),
            "null after": lambda a, n, m: m[2].update(after=None),
            "other field": lambda a, n, m: m[2].update(field="name"),
            "no entry ids": lambda a, n, m: m[2].update(changes=[]),
            "entry of another branch": lambda a, n, m: m[2].update(changes=list(m[1]["changes"])),
            "unknown entry": lambda a, n, m: m[2].update(changes=["e-elsewhere"]),
            "older entry": lambda a, n, m: m[2].update(changes=[entry_id("cuatro", "2026-12-11")]),
            "entry twice": lambda a, n, m: m[2].update(changes=m[2]["changes"] * 2),
            "ids not a list": lambda a, n, m: m[2].update(changes=entry_id("uno")),
            "date row with entries": lambda a, n, m: m[0].update(changes=list(m[2]["changes"])),
            "wrong date": lambda a, n, m: m[0].update(after="2026-12-17"),
            "extra key": lambda a, n, m: m[2].update(source="https://example.com"),
            "key missing": lambda a, n, m: m[2].pop("before"),
        }
        for name, tweak in cases.items():
            with self.subTest(name):
                self.assertIn("material.json", self.refused(self.release(data, tweak=tweak)))
        for raw in (b"null", b"{}", b"[null]", b'"x"', b'{"synthetic":true}'):
            with self.subTest(raw):
                self.assertIn("material.json", self.refused(
                    self.release(data, files={"review/material.json": raw})))
        self.publish(data)

    def test_applied_entries_must_belong_to_this_release(self):
        self.assertIn("not approved", self.refused(self.release(edit(BASE, uno=NEW, dos=NEXT), approve=("uno",))))
        self.assertIn("not approved", self.refused(self.release(edit(BASE, cuatro=NEW), approve=())))
        last = {
            "pending": {"review_state": "pending"}, "not applied": {"status": "skipped"},
            "other kind": {"kind": "menu"}, "another base": {"base_revision": "e" * 64},
            "another day": {"release_day": "2026-12-17"}, "no evidence": {"evidence": "none"}, "no id": {"id": ""},
            "other branch": {"branch": "dos"},
        }
        cases = {name: (lambda a, n, m, fields=fields: a["entries"][-1].update(fields)) for name, fields in last.items()}
        cases["approval left over"] = lambda a, n, m: a["entries"].append(entry("tres", a["parent"], DAY))
        cases["entry id twice"] = lambda a, n, m: a["entries"].append(dict(a["entries"][-1]))
        cases["entries not a list"] = lambda a, n, m: a.update(entries={})
        for name, tweak in cases.items():
            with self.subTest(name):
                self.refused(self.release(edit(BASE, uno=NEW), tweak=tweak))

    def test_guide_date_rules(self):
        for updated, hours_by_id in (("2026-12-19", {"uno": NEW}), ("2026-12-16", {"uno": NEW}),
                                     ("2026-13-01", {"uno": NEW}), (DAY, {})):
            with self.subTest(updated):
                self.refused(self.release(edit(BASE, updated=updated, **hours_by_id)))
        self.refused(self.release(changed(lambda d: d.update(updated=None))))
        self.publish(edit(BASE, updated=DAY, uno=NEW))

    def test_held_or_inconsistent_review_is_refused(self):
        def both(row):
            def tweak(a, n, m):
                a["runs"][-1]["notices"].append(dict(row))
                n["notices"].append(dict(row))
            return tweak

        cases = {
            "kind": lambda a, n, m: a.update(kind="other"),
            "exception": lambda a, n, m: a["exceptions"].update(uno="open"),
            "run hold": lambda a, n, m: a["runs"][-1]["publication_hold"].append("uno"),
            "notice hold": lambda a, n, m: n["publication_hold"].append("uno"),
            "hold missing": lambda a, n, m: n.pop("publication_hold"),
            "hold not a list": lambda a, n, m: a["runs"][-1].update(publication_hold=None),
            "notice day": lambda a, n, m: n.update(as_of="2026-12-17"),
            # A notice that has not expired contradicts an empty hold list.
            "live notice, holds cleared": both(LIVE_NOTICE),
            "scheduled notice, holds cleared": both({**LIVE_NOTICE, "state": "scheduled"}),
            "notice without a state": both({"id": "n1", "branch": "uno"}),
            "live notice in notices.json only": lambda a, n, m: n["notices"].append(dict(LIVE_NOTICE)),
            "expired notice in notices.json only": lambda a, n, m: n["notices"].append({**LIVE_NOTICE, "state": "expired"}),
            "live notice in the run only": lambda a, n, m: a["runs"][-1]["notices"].append(dict(LIVE_NOTICE)),
            # Marked expired, but its own dates do not say so.
            "expired yet through the release day": both({**PAST_NOTICE, "to": DAY}),
            "expired yet on the release day only": both({**LIVE_NOTICE, "state": "expired"}),
            "expired yet in the future": both({**PAST_NOTICE, "from": "2026-12-20", "to": "2026-12-21"}),
            "expired with reversed days": both({**PAST_NOTICE, "from": "2026-12-17", "to": "2026-12-16"}),
            "expired with an unreal day": both({**PAST_NOTICE, "to": "2026-12-00"}),
            "expired with a day that is not text": both({**PAST_NOTICE, "from": 20261216}),
            "expired with null days": both({**PAST_NOTICE, "from": None, "to": None}),
            "expired without from": both({k: v for k, v in PAST_NOTICE.items() if k != "from"}),
            "expired without to": both({k: v for k, v in PAST_NOTICE.items() if k != "to"}),
            "notices not a list": lambda a, n, m: n.update(notices=None),
            "notices missing": lambda a, n, m: n.pop("notices"),
            "index embeds": lambda a, n, m: a["runs"][-1]["index"].update(embed=3),
            "index rebuilt": lambda a, n, m: a["runs"][-1]["index"].update(action="rebuild", changed=True),
            "index unverified": lambda a, n, m: a["runs"][-1]["index"].update(verified=False),
            "index missing": lambda a, n, m: a["runs"][-1].pop("index"),
            "another run last": lambda a, n, m: a["runs"].reverse(),
            "no runs": lambda a, n, m: a.update(runs=[]),
            "parent malformed": lambda a, n, m: a.update(parent="main"),
            "revision of other bytes": lambda a, n, m: a.update(revision="b" * 64),
            "day malformed": lambda a, n, m: a.update(as_of="2026-12-32"),
            "no entries": lambda a, n, m: a.pop("entries"),
        }
        for name, tweak in cases.items():
            with self.subTest(name):
                self.refused(self.release(edit(BASE, uno=NEW), tweak=tweak))
        # An expired notice on record in both places holds nothing.
        self.publish(edit(BASE, uno=NEW), tweak=both(PAST_NOTICE))

    def test_missing_or_corrupt_files_are_refused(self):
        def broken(change, **options):
            directory = pathlib.Path(self.release(edit(BASE, uno=NEW), **options))
            change(directory)
            return self.refused(str(directory))

        broken(lambda d: (d / "review" / "report.txt").unlink())
        broken(lambda d: (d / "review" / "material.json").write_bytes(b""))
        broken(lambda d: (d / "review" / "audit.json").write_bytes(b"{"))
        broken(lambda d: (d / "review" / "notices.json").write_bytes(b'{"as_of":1,"as_of":2}'))
        broken(lambda d: (d / "public" / "data.json").unlink())
        self.assertIn("audited revision", broken(lambda d: (d / "public" / "data.json").write_bytes(
            (d / "public" / "data.json").read_bytes() + b" ")))
        twice = encode(edit(BASE, uno=NEW)).replace(b'"name":', b'"name":"x","name":', 1)
        self.assertIn("strict JSON", broken(lambda d: None, body=twice))
        self.assertIn("valid guide", broken(lambda d: None, body=b'{"restaurants":[{"id":""}]}\n'))
        self.assertIn("too large", broken(lambda d: None, body=b" " * (server.MAX_GUIDE + 1)))

    # -- rollback and seeding ---------------------------------------------------

    def test_rollback_returns_to_the_bundled_bytes_and_sticks(self):
        seed = digest(self.seed_body)
        directory = self.release(edit(BASE, uno=NEW))
        first = gs.load_release(directory)
        gs.publish(self.store, first)
        for to, expect in ((seed, seed), ("c" * 64, first.revision)):
            with self.assertRaises(gs.Refused):
                gs.rollback(self.store, to, expect)
        self.assertEqual(self.head(), first.revision)
        self.assertEqual(gs.rollback(self.store, first.revision, first.revision), ("unchanged", first.revision))
        self.assertEqual(gs.rollback(self.store, seed, first.revision), ("rolled back", seed))
        self.assertEqual(gs.fetch(self.store), (seed, self.seed_body))
        # A scheduled push of the same release does not undo the rollback.
        self.assertIn("head before", self.refused(directory))
        self.assertEqual(gs.publish(self.store, first, after_rollback=True), ("published", first.revision))
        self.assertEqual(gs.publish(self.store, first), ("replay", first.revision))

    def test_a_revision_skipped_by_a_rollback_needs_the_flag_too(self):
        seed = digest(self.seed_body)
        directory = self.release(edit(BASE, uno=NEW))
        second = gs.load_release(directory)
        gs.publish(self.store, second)
        third = self.publish(edit(BASE, uno=NEW, dos=NEXT), parent=second.body)
        self.assertEqual(gs.rollback(self.store, seed, third.revision), ("rolled back", seed))
        # The middle revision was never rolled back from, yet its old release would advance the head.
        self.assertIn("head before", self.refused(directory))
        self.assertEqual(self.head(), seed)
        self.assertEqual(gs.publish(self.store, second, after_rollback=True), ("published", second.revision))
        self.assertIn("head before", self.refused(self.release(edit(BASE, uno=NEW, dos=NEXT), parent=second.body)))

    def test_rollback_to_the_previous_version(self):
        first = self.publish(edit(BASE, uno=NEW))
        second = self.publish(edit(BASE, uno=NEW, dos=NEXT), parent=first.body)
        self.assertEqual(gs.rollback(self.store, first.revision, second.revision), ("rolled back", first.revision))
        self.assertEqual(gs.fetch(self.store), (first.revision, first.body))
        # New work goes on from the restored head.
        self.publish(edit(BASE, uno=NEW, tres=NEXT), parent=first.body)

    def test_seed_only_starts_an_empty_store(self):
        seed = digest(self.seed_body)
        self.assertEqual(gs.seed(self.store, self.seed_body), ("unchanged", seed))
        for body in (encode(edit(BASE, uno=NEW)), EMPTY_GUIDE, b"", b"[]\n", b" " * (server.MAX_GUIDE + 1)):
            with self.assertRaises(gs.Refused):
                gs.seed(self.store, body)
        self.assertEqual(gs.fetch(self.store), (seed, self.seed_body))
        empty = self.make_store()
        loaded = gs.load_release(self.release(edit(BASE, uno=NEW)))
        for step in (lambda: gs.seed(empty, EMPTY_GUIDE), lambda: gs.publish(empty, loaded),
                     lambda: gs.rollback(empty, loaded.parent, loaded.revision), lambda: gs.fetch(empty)):
            with self.assertRaises(gs.Refused):
                step()


class FakeStoreTest(Scenarios, unittest.TestCase):
    def make_store(self):
        return FakeStore()

    def peer(self, store):
        return store

    def test_only_guide_bytes_are_stored(self):
        loaded = self.publish(edit(BASE, uno=NEW))
        self.assertEqual(set(self.store.revisions.values()), {self.seed_body, loaded.body})
        self.assertEqual(self.store.history, [("seed", None, digest(self.seed_body)),
                                              ("push", digest(self.seed_body), loaded.revision)])


@unittest.skipUnless(os.environ.get("VALLEY_GUIDE_TEST_PG") == "1",
                     "set VALLEY_GUIDE_TEST_PG=1 with libpq pointed at a disposable database")
class PostgresTest(Scenarios, unittest.TestCase):
    def make_store(self):
        store = self.enterContext(gs.database("vt_test_" + secrets.token_hex(6)))
        with store.transaction():
            store.init()
            store.init()  # setting up twice is harmless
        self.addCleanup(self.drop, store)
        return store

    def peer(self, store):
        return self.enterContext(gs.database(store.schema))

    def drop(self, store):
        with store.transaction():
            store.conn.execute(store.q("DROP SCHEMA {s} CASCADE"))

    def test_revisions_and_history_are_append_only_and_the_head_is_one_row(self):
        import psycopg
        self.publish(edit(BASE, uno=NEW))
        for statement in ("DELETE FROM {s}.revision", "UPDATE {s}.revision SET stored_at = now()",
                          "UPDATE {s}.history SET action = 'push'", "DELETE FROM {s}.history",
                          "TRUNCATE {s}.revision CASCADE",
                          "INSERT INTO {s}.head (revision) SELECT revision FROM {s}.head",
                          "INSERT INTO {s}.head (only_row, revision) SELECT false, revision FROM {s}.head"):
            with self.subTest(statement), self.assertRaises(psycopg.Error), self.store.transaction():
                self.store.conn.execute(self.store.q(statement))
        with self.assertRaises(psycopg.Error), self.store.transaction():
            self.store.conn.execute(self.store.q("INSERT INTO {s}.revision (revision, body) VALUES (%s, %s)"),
                                    ("a" * 64, b"other bytes"))
        self.assertEqual(gs.fetch(self.store)[1], encode(edit(BASE, uno=NEW)))


class CommandTest(unittest.TestCase):
    """The command line against the in-memory store, with the snapshot file on disk."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.store = FakeStore()
        self.out = self.tmp / "guide.snapshot"
        (self.tmp / "data.json").write_bytes(encode(BASE))
        # seed reads the bundled guide beside the site code and takes no other path.
        for name, value in (("database", lambda: contextlib.nullcontext(self.store)), ("SITE_DIR", self.tmp)):
            patch = mock.patch.object(gs, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = gs.main([str(a) for a in argv])
        return code, out.getvalue().strip(), err.getvalue().strip()

    def release(self, data, parent, **options):
        return write_release(tempfile.mkdtemp(dir=self.tmp), parent, data, **options)

    def mode(self):
        return stat.S_IMODE(self.out.stat().st_mode)

    def test_seed_push_pull_status_rollback(self):
        seed, first = digest(encode(BASE)), digest(encode(edit(BASE, uno=NEW)))
        self.assertEqual(self.run_cli("seed"), (0, "seeded " + seed, ""))
        self.assertEqual(self.run_cli("seed"), (0, "unchanged " + seed, ""))
        directory = self.release(edit(BASE, uno=NEW), encode(BASE))
        self.assertEqual(self.run_cli("push", directory), (0, "published " + first, ""))
        self.assertEqual(self.run_cli("push", directory), (0, "replay " + first, ""))

        self.assertEqual(self.run_cli("status", "--file", self.out)[0], 1)  # nothing pulled yet
        self.assertEqual(self.run_cli("pull", "--out", self.out), (0, "written " + first, ""))
        self.assertEqual(server.snapshot_body(self.out.read_bytes()), encode(edit(BASE, uno=NEW)))
        self.assertEqual(self.mode(), 0o444)
        inode = self.out.stat().st_ino
        self.assertEqual(self.run_cli("pull", "--out", self.out), (0, "current " + first, ""))
        self.assertEqual(self.out.stat().st_ino, inode)  # an unchanged head rewrites nothing
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if p.is_file()), ["data.json", "guide.snapshot"])
        code, line, _ = self.run_cli("status", "--file", self.out)
        self.assertEqual((code, line.startswith("head %s " % first), line.endswith("snapshot file current")),
                         (0, True, True))

        self.assertEqual(self.run_cli("rollback", "--to", seed, "--expect-head", seed)[0], 1)
        self.assertEqual(self.run_cli("rollback", "--to", seed, "--expect-head", first), (0, "rolled back " + seed, ""))
        self.assertEqual(self.run_cli("status", "--file", self.out)[0], 1)  # the file is behind until the next pull
        self.assertEqual(self.run_cli("pull", "--out", self.out), (0, "written " + seed, ""))
        self.assertEqual(server.snapshot_body(self.out.read_bytes()), encode(BASE))  # the bundled bytes again
        code, _, err = self.run_cli("push", directory)
        self.assertEqual((code, err.startswith("refused: ")), (1, True))
        self.assertEqual(self.run_cli("push", directory, "--after-rollback"), (0, "published " + first, ""))

    def test_seed_takes_only_the_bundled_guide(self):
        self.assertEqual(self.run_cli("seed")[0], 0)
        seed = self.store.current
        (self.tmp / "data.json").write_bytes(EMPTY_GUIDE)
        self.assertEqual(self.run_cli("seed")[0], 1)
        (self.tmp / "data.json").write_bytes(encode(edit(BASE, uno=NEW)))
        code, _, err = self.run_cli("seed")
        self.assertEqual((code, err), (1, "refused: a head exists: seed only starts an empty store"))
        self.assertEqual((self.store.current, self.store.revisions), (seed, {seed: encode(BASE)}))
        for argv in (("seed", "--data", self.tmp / "data.json"), ("seed", "--expect-head", seed),
                     ("seed", self.tmp / "data.json")):
            with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
                gs.main([str(a) for a in argv])
            self.assertEqual(stop.exception.code, 2)

    def test_refusals_exit_1_and_say_nothing_private(self):
        self.run_cli("seed")
        held = self.release(edit(BASE, uno=NEW), encode(BASE), tweak=lambda a, n, m: n["publication_hold"].append("uno"))
        renamed = self.release(changed(lambda d: d["restaurants"][0].update(name="Secret Name")), encode(BASE))
        unbacked = self.release(edit(BASE, uno=NEW), encode(BASE), tweak=lambda a, n, m: m.clear())
        for directory in (held, renamed, unbacked, self.tmp / "nowhere"):
            code, out, err = self.run_cli("push", directory)
            self.assertEqual((code, out), (1, ""))
            self.assertTrue(err.startswith("refused: "))
            for private in ("Secret", "Taquería", "synthetic", "11 am", str(self.tmp)):
                self.assertNotIn(private, err)
        self.assertEqual(self.store.current, digest(encode(BASE)))
        self.assertEqual(self.run_cli("init", "--publisher", "valley_guide", "--reader", "valley_guide")[0], 1)
        self.assertEqual(self.run_cli("init", "--publisher", "Robert'); --")[0], 1)
        for argv in (("rollback", "--to", "main", "--expect-head", "a" * 64), ("rollback", "--to", "a" * 64),
                     ("pull",), ("pull", "--out", self.out, "--attempts", "9"), ("publish",)):
            with self.assertRaises(SystemExit) as stop, contextlib.redirect_stderr(io.StringIO()):
                gs.main([str(a) for a in argv])
            self.assertEqual(stop.exception.code, 2)

    def test_reader_outage_keeps_the_last_good_file(self):
        self.run_cli("seed")
        self.assertEqual(self.run_cli("pull", "--out", self.out)[0], 0)
        before = (self.out.read_bytes(), self.out.stat().st_ino)
        down = mock.Mock(side_effect=gs.Unavailable("database: cannot connect (OperationalError)"))
        with mock.patch.object(gs, "database", down), mock.patch.object(gs, "RETRY_SECONDS", 0):
            self.assertEqual(self.run_cli("pull", "--out", self.out),
                             (3, "", "unavailable: database: cannot connect (OperationalError)"))
            self.assertEqual(down.call_count, 2)  # bounded: the default is two tries
            self.assertEqual(self.run_cli("pull", "--out", self.out, "--attempts", "1")[0], 3)
            self.assertEqual(down.call_count, 3)
            self.assertEqual(self.run_cli("push", self.release(edit(BASE, uno=NEW), encode(BASE)))[0], 3)
        self.assertEqual((self.out.read_bytes(), self.out.stat().st_ino), before)
        self.assertEqual(self.run_cli("pull", "--out", self.tmp / "no-such-dir" / "guide.snapshot")[0], 3)

    def test_a_damaged_file_is_replaced_whole(self):
        self.run_cli("seed")
        self.out.write_bytes(gs.snapshot_bytes(encode(BASE))[:-9])
        self.assertIsNone(gs.held(str(self.out)))
        self.assertEqual(self.run_cli("pull", "--out", self.out)[0], 0)
        self.assertEqual(gs.held(str(self.out)), encode(BASE))
        self.assertFalse(gs.write_snapshot(str(self.out), encode(BASE)))
        with self.assertRaises(ValueError):
            server.snapshot_body(gs.snapshot_bytes(b" " * (server.MAX_GUIDE + 1)))

    def test_pull_restores_the_read_only_mode(self):
        seed = digest(encode(BASE))
        self.run_cli("seed")
        self.run_cli("pull", "--out", self.out)
        for unsafe in (0o644, 0o666, 0o400):
            os.chmod(self.out, unsafe)
            self.assertEqual(gs.held(str(self.out)), encode(BASE))  # the bytes are right, the mode is not
            self.assertEqual(self.run_cli("pull", "--out", self.out), (0, "written " + seed, ""))
            self.assertEqual((self.mode(), gs.held(str(self.out), read_only=True)), (0o444, encode(BASE)))
        self.assertEqual(self.run_cli("pull", "--out", self.out), (0, "current " + seed, ""))

    def test_pull_never_waits_on_something_that_is_not_a_file(self):
        self.run_cli("seed")
        if hasattr(os, "mkfifo"):
            os.mkfifo(self.out)  # opening a pipe for reading would wait for a writer that never comes
            self.assertIsNone(gs.held(str(self.out)))
            self.assertEqual(self.run_cli("status", "--file", self.out)[0], 1)
            self.assertEqual(self.run_cli("pull", "--out", self.out)[0], 0)
            self.assertTrue(stat.S_ISREG(os.lstat(self.out).st_mode))
        self.run_cli("pull", "--out", self.out)
        real = self.tmp / "elsewhere"
        os.replace(self.out, real)
        os.symlink(real, self.out)  # a link is replaced by a file of its own, never followed
        self.assertIsNone(gs.held(str(self.out)))
        self.assertEqual(self.run_cli("pull", "--out", self.out)[0], 0)
        self.assertTrue(stat.S_ISREG(os.lstat(self.out).st_mode))
        self.assertEqual(gs.held(str(self.out), read_only=True), encode(BASE))


if __name__ == "__main__":
    unittest.main()
