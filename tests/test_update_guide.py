"""Tests for research/update_guide.py. Run with
python3 -B -m unittest discover -s tests
Every place, post, reviewer and evidence reference here is made up. Releases
are written to temporary folders outside the repository.
"""

import contextlib
import hashlib
import importlib.util
import io
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "site"))

import hours  # noqa: E402
import semantic  # noqa: E402


def load_module():
    spec = importlib.util.spec_from_file_location(
        "valley_update_guide", ROOT / "research" / "update_guide.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ug = load_module()

SOURCE = "https://tacosdelvalle.com/menu"
WEEK = "Mon–Sun 11 am–9 pm"
CLOSED_THURSDAY = "Mon–Wed 11 am–9 pm · Thu Closed · Fri–Sun 11 am–9 pm"
FULL_WEEK = {
    "monday": "10am-8pm", "tuesday": "10am-8pm", "wednesday": "10am-8pm",
    "thursday": "10am-8pm", "friday": "10am-8pm", "saturday": "closed", "sunday": "closed",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def vector_for(text):
    out = []
    seed = text.encode()
    while len(out) < semantic.DIM:
        seed = hashlib.sha256(seed).digest()
        out += [(b - 127.5) / 127.5 for b in seed]
    return out[: semantic.DIM]


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.raw, _ = ug.demo_inputs()
        self.base = self.dir / "base.json"
        self.base.write_bytes(self.raw)

    def tearDown(self):
        self.tmp.cleanup()

    def change(self, change_id, kind, value, first="2026-12-17", last=None, *, branch="R01",
               state="approved", revision=None, observed="2026-12-17T15:00:00Z",
               reviewed="2026-12-17T16:30:00Z", source=SOURCE):
        return {
            "id": change_id, "branch": branch, "kind": kind, "source": source,
            "observation": {"id": "obs-" + change_id, "observed_at": observed,
                            "published_at": None},
            "effective_from": first, "effective_to": last,
            "evidence": "sha256:" + sha(change_id.encode()),
            "base_revision": revision or sha(self.raw),
            "review": {"state": state, "reviewer": "reviewer-fixture", "reviewed_at": reviewed},
            "value": value,
        }

    def closure(self, change_id="c-closure", day="2026-12-24", **extra):
        return self.change(change_id, "hours_exception", {"listed": "closed"}, day, day, **extra)

    def price_edit(self, change_id="c-menu", price=10.49, **extra):
        value = {"channel": "restaurant", "mode": "amend",
                 "items": [{"dish": "Taco Plate", "price": price, "methods": []}]}
        return self.change(change_id, "menu", value, **extra)

    def release(self, name, changes=None, *, base=None, as_of="2026-12-18", ledger=None, **extra):
        out = self.dir / name
        path = None
        if changes is not None:
            path = self.dir / (name + ".changes.json")
            path.write_text(json.dumps({"kind": ug.CHANGES_KIND, "changes": changes}),
                            encoding="utf-8")
        summary = ug.run(
            str(base or self.base), str(out), as_of,
            changes=None if path is None else str(path),
            ledger=None if ledger is None else str(ledger), **extra,
        )
        return out, summary

    def refuse(self, fragment, name, changes=None, **extra):
        before = self.base.read_bytes()
        with self.assertRaises(ug.UpdateError) as caught:
            self.release(name, changes, **extra)
        self.assertIn(fragment, str(caught.exception))
        self.assertFalse((self.dir / name).exists())
        self.assertEqual(self.base.read_bytes(), before)
        return str(caught.exception)

    @staticmethod
    def data_path(out):
        return out / "public" / "data.json"

    @staticmethod
    def audit_path(out):
        return out / "review" / "audit.json"

    def data(self, out):
        return json.loads(self.data_path(out).read_text(encoding="utf-8"))

    def audit(self, out):
        return json.loads(self.audit_path(out).read_text(encoding="utf-8"))

    def place(self, out, branch="R01"):
        return next(r for r in self.data(out)["restaurants"] if r["id"] == branch)

    def status(self, out):
        return {entry["id"]: entry["status"] for entry in self.audit(out)["entries"]}


class Closure(Case):
    def notices(self, out):
        return json.loads((out / "review" / "notices.json").read_text(encoding="utf-8"))

    def report(self, out):
        return (out / "review" / "report.txt").read_text(encoding="utf-8")

    def test_dated_closure_never_reaches_the_public_week(self):
        out, summary = self.release("one", [self.closure()])
        self.assertEqual(self.data_path(out).read_bytes(), self.raw)
        self.assertEqual(self.place(out)["hours"], WEEK)
        self.assertNotIn("c-closure", self.data_path(out).read_text(encoding="utf-8"))
        self.assertEqual((summary["material"], summary["hold"], summary["late"]),
                         (0, ["c-closure"], []))
        self.assertEqual((summary["index"], summary["embed"]), ("keep", 0))
        entry = self.audit(out)["entries"][0]
        self.assertEqual((entry["status"], entry["reason"]), ("scheduled", ug.NOT_PUBLISHED))
        self.assertEqual((entry["review_minutes"], entry["release_day"], entry["release_days"]),
                         (90, None, None))
        self.assertEqual(self.notices(out), {
            "as_of": "2026-12-18",
            "runtime_limit": ug.RUNTIME_LIMIT,
            "publication_hold": ["c-closure"],
            "notices": [{"branch": "R01", "id": "c-closure", "from": "2026-12-24",
                         "to": "2026-12-24", "listed": "Closed", "state": "scheduled"}],
        })
        report = self.report(out)
        for line in ("PUBLICATION HOLD", "NOT in public/data.json", "[scheduled] c-closure",
                     "Do not report them as published", "Material changes (0)"):
            self.assertIn(line, report)
        self.assertNotIn("released after", report)

    def test_effective_day_expiry_and_a_missed_build(self):
        out, _ = self.release("one", [self.closure()])
        ledger = self.audit(out)["exceptions"]
        states = [ug.notice_view(ledger, ug.as_day(day, "t"))[0]["state"]
                  for day in ("2026-12-23", "2026-12-24", "2026-12-25", "2027-03-01")]
        self.assertEqual(states, ["scheduled", "active", "expired", "expired"])

        active, summary = self.release(
            "active", base=self.data_path(out), ledger=self.audit_path(out), as_of="2026-12-24"
        )
        self.assertEqual(self.data_path(active).read_bytes(), self.raw)
        self.assertEqual(summary["hold"], ["c-closure"])
        self.assertEqual(self.notices(active)["notices"][0]["state"], "active")
        self.assertIn("[active] c-closure", self.report(active))

        # Nothing was built between the 18th and the 31st. The public week
        # never changed, so no diner saw a recurring closure, and the notice
        # leaves the ledger with a line in the report.
        missed, summary = self.release(
            "missed", base=self.data_path(out), ledger=self.audit_path(out), as_of="2026-12-31"
        )
        self.assertEqual(self.data_path(missed).read_bytes(), self.raw)
        self.assertEqual((summary["hold"], summary["material"]), ([], 0))
        self.assertEqual(self.notices(missed)["notices"][0]["state"], "expired")
        self.assertEqual(self.audit(missed)["exceptions"], {})
        self.assertEqual(self.audit(missed)["runs"][-1]["events"],
                         [{"branch": "R01", "id": "c-closure", "event": "expired"}])
        self.assertIn("[expired] c-closure", self.report(missed))
        self.assertNotIn("PUBLICATION HOLD", self.report(missed))
        self.assertEqual(self.status(missed), {"c-closure": "scheduled"})

    def test_same_day_notice_is_already_late(self):
        out, summary = self.release("one", [self.closure(day="2026-12-18")])
        self.assertEqual(self.status(out), {"c-closure": "active"})
        self.assertEqual((summary["late"], summary["hold"]), (["c-closure"], ["c-closure"]))
        self.assertEqual(self.data_path(out).read_bytes(), self.raw)
        self.assertIn("LATE", self.report(out))
        ahead, summary = self.release("ahead", [self.closure(day="2026-12-19")])
        self.assertEqual((self.status(ahead), summary["late"]), ({"c-closure": "scheduled"}, []))

    def test_ended_notice_is_flagged_and_kept_on_record(self):
        late = self.closure(day="2026-12-16", observed="2026-12-15T15:00:00Z",
                            reviewed="2026-12-17T16:30:00Z")
        out, summary = self.release("one", [late])
        self.assertEqual(self.status(out), {"c-closure": "late"})
        self.assertEqual((summary["late"], summary["hold"]), (["c-closure"], []))
        self.assertEqual(self.data_path(out).read_bytes(), self.raw)
        self.assertIn("LATE", self.report(out))

    def test_weekly_edit_still_applies_beside_a_notice(self):
        batch = [self.closure(), self.change("c-hours", "hours", {"weekly": FULL_WEEK})]
        out, summary = self.release("one", batch)
        self.assertEqual(self.status(out), {"c-closure": "scheduled", "c-hours": "applied"})
        self.assertEqual(self.place(out)["hours"], "Mon–Fri 10 am–8 pm · Sat–Sun Closed")
        self.assertEqual(summary["hold"], ["c-closure"])
        overlap = self.closure("c-again", revision=sha(self.data_path(out).read_bytes()),
                               source="https://tacosdelvalle.com/news")
        again, _ = self.release("two", [overlap], base=self.data_path(out),
                                ledger=self.audit_path(out))
        self.assertEqual(self.status(again)["c-again"], "conflict")

    def test_retracted_notice_leaves_the_ledger(self):
        out, _ = self.release("one", [self.closure()])
        retraction = self.change(
            "c-retract", "retraction", {"field": "hours_exception", "target": "c-closure"},
            revision=sha(self.data_path(out).read_bytes()),
        )
        after, summary = self.release("two", [retraction], base=self.data_path(out),
                                      ledger=self.audit_path(out))
        self.assertEqual(self.data_path(after).read_bytes(), self.raw)
        self.assertEqual(self.status(after)["c-retract"], "retracted")
        self.assertEqual((self.audit(after)["exceptions"], summary["hold"]), ({}, []))


class Menus(Case):
    def test_price_edit_keeps_the_rest_and_needs_no_embedding(self):
        texts = ug.corpus_of(self.raw, "fixture")
        self.assertEqual(texts, ["Taco Plate", "Grilled Wings (grilled)"])
        index = self.dir / "menu.idx"
        index.write_bytes(semantic.pack(texts, [vector_for(t) for t in semantic.unique(texts)]))
        out, summary = self.release("one", [self.price_edit()], index=index)
        menu = self.place(out)["menus"][0]
        self.assertEqual(menu["checked"], "2026-12-17")
        self.assertEqual(menu["items"], [
            {"dish": "Taco Plate", "price": 10.49, "methods": []},
            {"dish": "Grilled Wings", "price": 12, "methods": ["grilled"]},
        ])
        self.assertEqual((summary["index"], summary["embed"]), ("keep", 0))
        self.assertTrue(self.audit(out)["runs"][-1]["index"]["verified"])
        rows = json.loads((out / "review" / "material.json").read_text(encoding="utf-8"))
        self.assertIn(("menu", "Taco Plate $9.99", "Taco Plate $10.49"),
                      [(row["field"], row["before"], row["after"]) for row in rows])
        self.assertEqual(self.data(out)["updated"], "2026-12-17")

        index.write_bytes(semantic.pack(["Other"], [vector_for("Other")]))
        self.refuse("index", "two", [self.price_edit()], index=index)

    def test_changed_dish_text_is_gated_on_the_budget(self):
        rename = self.change("c-rename", "menu", {
            "channel": "restaurant", "mode": "amend", "remove": ["grilled wings"],
            "items": [{"dish": "Smoked Wings", "price": 12, "methods": ["smoked"]}],
        })
        self.refuse("budget", "zero", [rename])
        self.refuse("budget", "small", [rename], embed_budget=1)
        out, summary = self.release("rebuild", [rename], embed_budget=2)
        self.assertEqual((summary["index"], summary["embed"]), ("rebuild", 2))
        self.assertEqual([item["dish"] for item in self.place(out)["menus"][0]["items"]],
                         ["Taco Plate", "Smoked Wings"])
        out, summary = self.release("omit", [rename], without_index=True)
        self.assertEqual((summary["index"], summary["embed"]), ("omit", 0))

    def test_amend_and_retract_are_scoped(self):
        missing = self.change("c-missing", "menu", {
            "channel": "restaurant", "mode": "amend", "remove": ["Flan"]})
        elsewhere = self.price_edit("c-elsewhere", branch="R02")
        out, _ = self.release("one", [missing, elsewhere])
        self.assertEqual(self.status(out), {"c-missing": "held", "c-elsewhere": "held"})
        self.assertEqual(self.data_path(out).read_bytes(), self.raw)
        gone = self.change("c-gone", "retraction", {"field": "menu", "channel": "restaurant"})
        out, _ = self.release("two", [gone], without_index=True)
        self.assertNotIn("menus", self.place(out))

    def test_older_observation_cannot_retract_a_newer_menu(self):
        # The menu was checked on the 10th. This observation is from the 1st.
        old = self.change("c-old-retract", "retraction", {"field": "menu", "channel": "restaurant"},
                          first="2026-12-01", observed="2026-12-01T15:00:00Z",
                          reviewed="2026-12-10T15:00:00Z")
        out, summary = self.release("one", [old], without_index=True)
        self.assertEqual(self.status(out), {"c-old-retract": "stale"})
        self.assertIn("newer menu", self.audit(out)["entries"][0]["reason"])
        self.assertEqual(self.data_path(out).read_bytes(), self.raw)
        self.assertEqual((summary["material"], summary["index"]), (0, "keep"))
        same_day = self.change("c-same-day", "retraction",
                               {"field": "menu", "channel": "restaurant"}, first="2026-12-10",
                               observed="2026-12-10T15:00:00Z", reviewed="2026-12-10T16:00:00Z")
        out, _ = self.release("two", [same_day], without_index=True)
        self.assertEqual(self.status(out), {"c-same-day": "applied"})


class Review(Case):
    def test_evening_hours_and_menu_use_their_own_observation_dates(self):
        times = {"observed": "2026-12-18T00:45:00Z", "reviewed": "2026-12-18T01:00:00Z"}
        batch = [self.change("c-hours", "hours", {"weekly": FULL_WEEK}, **times),
                 self.price_edit(**times)]
        out, _ = self.release("mixed", batch)
        self.assertEqual(self.data(out)["updated"], "2026-12-18")
        self.assertEqual(self.place(out)["menus"][0]["checked"], "2026-12-18")
        self.assertEqual({e["kind"]: e["release_days"] for e in self.audit(out)["entries"]},
                         {"hours": 1, "menu": 0})

    def test_simultaneous_proposals_for_one_branch(self):
        monday_off = dict(FULL_WEEK, monday="closed")
        batch = [
            self.closure(),
            self.price_edit(),
            self.price_edit("c-menu-again"),
            self.change("c-hours-a", "hours", {"weekly": FULL_WEEK}),
            self.change("c-hours-b", "hours", {"weekly": monday_off}),
        ]
        out, summary = self.release("one", batch)
        self.assertEqual(self.status(out), {
            "c-closure": "scheduled", "c-menu": "applied", "c-menu-again": "duplicate",
            "c-hours-a": "conflict", "c-hours-b": "conflict",
        })
        self.assertEqual(summary["statuses"],
                         {"applied": 1, "conflict": 2, "duplicate": 1, "scheduled": 1})
        place = self.place(out)
        self.assertEqual(place["hours"], WEEK)
        self.assertEqual(place["menus"][0]["items"][0]["price"], 10.49)
        reasons = {entry["id"]: entry["reason"] for entry in self.audit(out)["entries"]}
        self.assertIn("c-hours-b", reasons["c-hours-a"])

    def test_rejected_and_stale_items_change_nothing(self):
        batch = [
            self.change("c-rejected", "hours", {"weekly": {"monday": "closed"}}, state="rejected"),
            self.price_edit("c-other-base", revision="0" * 64),
            self.price_edit("c-old", price=11, observed="2026-11-20T15:00:00Z",
                            reviewed="2026-11-21T15:00:00Z"),
            self.price_edit("c-backwards", price=12, reviewed="2026-12-17T14:00:00Z"),
            self.change("c-future", "reopening", {}, first="2026-12-30"),
            self.change("c-full-week", "hours", {"weekly": FULL_WEEK}, branch="R02"),
        ]
        out, summary = self.release("one", batch)
        self.assertEqual(self.status(out), {
            "c-rejected": "rejected", "c-other-base": "stale", "c-old": "stale",
            "c-backwards": "stale", "c-future": "held", "c-full-week": "applied",
        })
        self.assertEqual(self.place(out), json.loads(self.raw)["restaurants"][0])
        self.assertEqual(self.place(out, "R02")["hours"], "Mon–Fri 10 am–8 pm · Sat–Sun Closed")
        self.assertEqual(summary["material"], 2)

    def test_unsupported_facts_refuse_the_batch(self):
        good = self.price_edit()
        cases = {
            "partial week": self.change("c", "hours", {"weekly": {"monday": "closed"}}),
            "unreadable hours": self.change("c", "hours", {"weekly": dict(FULL_WEEK, monday="late")}),
            "two days in one": self.change(
                "c", "hours", {"weekly": dict(FULL_WEEK, monday="9am-5pm · Tue closed")}),
            "unknown kind": dict(good, kind="phone"),
            "patch path": dict(good, path="/restaurants/0/price"),
            "extra value key": self.change("c", "reopening", {"phone": "none"}),
            "open ended notice": self.change("c", "hours_exception", {"listed": "closed"}),
            "long notice": self.change(
                "c", "hours_exception", {"listed": "closed"}, "2026-12-20", "2026-12-30"),
            "mutable evidence": dict(good, evidence="https://tacosdelvalle.com/post"),
            "contact data": self.change("c", "opening", {
                "name": "Nuevo Cafe", "street": "956-555-0100 Elm St", "city": "Mission",
                "cuisine": "Cafe"}, branch="R03"),
            "link in name": self.change("c", "opening", {
                "name": "Visit nuevo.cafe", "street": "3 Elm St", "city": "Mission",
                "cuisine": "Cafe"}, branch="R03"),
            "repeated dish": self.change("c", "menu", {
                "channel": "restaurant", "mode": "amend", "remove": ["Taco Plate"],
                "items": [{"dish": "taco plate", "price": 1, "methods": []}]}),
            "future review": self.price_edit(reviewed="2026-12-25T10:00:00Z"),
        }
        for name, change in cases.items():
            with self.subTest(name):
                message = self.refuse("change 1", "refused", [change])
                self.assertNotIn("Nuevo", message)
        self.refuse("id is repeated", "refused", [good, dict(good)])

    def test_reused_id_with_other_content_is_refused(self):
        out, _ = self.release("one", [self.price_edit()])
        revision = sha(self.data_path(out).read_bytes())
        with self.assertRaises(ug.UpdateError) as caught:
            self.release("two", [self.price_edit(price=11, revision=revision)],
                         base=self.data_path(out), ledger=self.audit_path(out))
        self.assertIn("already used", str(caught.exception))
        self.assertFalse((self.dir / "two").exists())


class Releases(Case):
    def test_rerun_is_a_no_op_and_output_is_deterministic(self):
        batch = [self.closure(), self.price_edit(),
                 self.change("c-rejected", "reopening", {}, state="rejected")]
        one, _ = self.release("one", batch)
        twin, _ = self.release("twin", batch)
        for name in ("public/data.json", "review/audit.json", "review/material.json",
                     "review/report.txt"):
            self.assertEqual((one / name).read_bytes(), (twin / name).read_bytes())
        again, summary = self.release("again", batch, base=self.data_path(one),
                                      ledger=self.audit_path(one))
        self.assertEqual(self.data_path(again).read_bytes(), self.data_path(one).read_bytes())
        self.assertEqual((summary["material"], summary["carried"], summary["statuses"]),
                         (0, 3, {}))
        self.assertEqual(self.audit(again)["entries"], self.audit(one)["entries"])
        self.assertEqual(self.audit(again)["exceptions"], self.audit(one)["exceptions"])

    def test_rollback_returns_to_the_last_good_release(self):
        one, _ = self.release("one", [self.closure()])
        good = self.data_path(one).read_bytes()
        hours_change = self.change("c-hours", "hours", {"weekly": FULL_WEEK}, branch="R02",
                                   revision=sha(good))
        two, _ = self.release("two", [hours_change], base=self.data_path(one),
                              ledger=self.audit_path(one))
        self.assertEqual(self.audit(two)["parent"], sha(good))
        self.assertEqual(self.audit(two)["revision"], sha(self.data_path(two).read_bytes()))
        self.assertEqual(self.data_path(one).read_bytes(), good)

        # Rolling back means publishing release one again with its own ledger.
        with self.assertRaises(ug.UpdateError) as caught:
            self.release("wrong", [hours_change], base=self.data_path(one),
                         ledger=self.audit_path(two))
        self.assertIn("does not belong", str(caught.exception))
        redo, _ = self.release("redo", [hours_change], base=self.data_path(one),
                               ledger=self.audit_path(one))
        self.assertEqual(self.data_path(redo).read_bytes(), self.data_path(two).read_bytes())
        self.assertEqual(self.audit_path(redo).read_bytes(), self.audit_path(two).read_bytes())

    def test_opening_retraction_and_reopening(self):
        opening = self.change("c-open", "opening", {
            "name": "Nuevo Cafe", "street": "3 Elm St #2", "city": "Mission", "cuisine": "Cafe"},
            branch="R03", source="https://nuevocafe.com/")
        opening_hours = self.change("c-open-hours", "hours", {"weekly": FULL_WEEK}, branch="R03",
                                    source="https://nuevocafe.com/")
        closed = self.change("c-closed", "retraction", {"field": "service"})
        one, _ = self.release("one", [opening, opening_hours, closed])
        self.assertEqual(set(self.status(one).values()), {"applied"})
        new = self.place(one, "R03")
        self.assertLessEqual(set(new), ug.RECORD_KEYS)
        self.assertEqual((new["name"], new["activity"], new["price"], new["checked"]),
                         ("Nuevo Cafe", "indirect", None, "2026-12-17"))
        self.assertEqual(new["hours"], "Mon–Fri 10 am–8 pm · Sat–Sun Closed")
        self.assertEqual(new["sources"], [{"label": "Restaurant details",
                                           "url": "https://nuevocafe.com/"}])
        self.assertEqual((self.place(one)["activity"], self.place(one)["serviceDate"]),
                         ("unknown", None))

        reopened = self.change("c-reopen", "reopening", {}, first="2026-12-19",
                               observed="2026-12-19T15:00:00Z", reviewed="2026-12-19T16:00:00Z",
                               revision=sha(self.data_path(one).read_bytes()))
        two, _ = self.release("two", [reopened], base=self.data_path(one),
                              ledger=self.audit_path(one), as_of="2026-12-20")
        place = self.place(two)
        self.assertEqual((place["activity"], place["checked"]), ("recent", "2026-12-19"))
        self.assertEqual(self.place(two, "R03"), new)

    def test_public_data_holds_no_research(self):
        out, _ = self.release("one", [self.closure(), self.price_edit()])
        public = self.data_path(out).read_text(encoding="utf-8")
        audit = self.audit_path(out).read_text(encoding="utf-8")
        for private in ("c-closure", "obs-c-menu", "reviewer-fixture", "sha256:",
                        sha(b"c-closure"), sha(self.raw), "evidence", "observation"):
            self.assertNotIn(private, public)
        self.assertIn(sha(b"c-closure"), audit)
        self.assertEqual({path.name for path in (out / "public").iterdir()}, {"data.json"})
        for record in self.data(out)["restaurants"]:
            self.assertLessEqual(set(record), ug.RECORD_KEYS)

        base = json.loads(self.raw)
        base["restaurants"][0]["phone"] = "unpublished"
        self.base.write_bytes(ug.im.render(base))
        self.refuse("allowlist", "extra")

    def test_size_cap_and_safe_output_paths(self):
        cap = ug.im.MAX_OUTPUT_BYTES
        ug.im.MAX_OUTPUT_BYTES = 100
        try:
            self.refuse("size cap", "big", [self.closure()])
        finally:
            ug.im.MAX_OUTPUT_BYTES = cap
        taken = self.dir / "taken"
        taken.mkdir()
        (taken / "keep.txt").write_text("keep", encoding="utf-8")
        with self.assertRaises(ug.UpdateError):
            self.release("taken", [self.closure()])
        self.assertEqual((taken / "keep.txt").read_text(encoding="utf-8"), "keep")
        inside = ROOT / "tests" / "release-fixture-must-not-exist"
        with self.assertRaises(ug.UpdateError) as caught:
            ug.run(str(self.base), str(inside), "2026-12-18")
        self.assertIn("outside the repository", str(caught.exception))
        self.assertFalse(inside.exists())
        self.assertEqual(sorted(path.name for path in self.dir.iterdir()),
                         ["base.json", "big.changes.json", "taken", "taken.changes.json"])

    def test_cli_demo_and_refusal(self):
        folder = self.dir / "demo"
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            self.assertEqual(ug.main(["--demo", str(folder)]), 0)
        summary = json.loads(printed.getvalue())
        self.assertEqual(summary["statuses"], {"applied": 1, "rejected": 1, "scheduled": 1})
        self.assertEqual(summary["hold"], ["demo-closure"])
        self.assertEqual((summary["index"], summary["embed"]), ("rebuild", 3))
        report = (folder / "release" / "review" / "report.txt").read_text(encoding="utf-8")
        self.assertIn("[rejected] demo-rejected", report)
        self.assertIn("after   Smoked Brisket Taco $4.50 (smoked)", report)
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            self.assertEqual(ug.main(["--demo", str(folder)]), 1)
            self.assertEqual(ug.main(["--base", str(self.base)]), 1)
        self.assertIn("refused", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
