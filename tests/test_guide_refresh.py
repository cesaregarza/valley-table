"""Tests for the opt-in hours snapshot in site/server.py. Run with
python3 -m unittest discover -s tests

A local server reads a snapshot file written the way `guide_store.py pull`
writes it. Synthetic data only, no database and no network.
"""

import copy
import http.client
import importlib.util
import io
import json
import os
import pathlib
import shutil
import tempfile
import threading
import unittest
from datetime import date
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("valley_guide_store_refresh", ROOT / "research" / "guide_store.py")
gs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gs)
server = gs.server

ORIGIN = "https://valley.example"
FRIDAY = date(2026, 12, 18)
NEW = "Mon–Thu 11 am–10 pm · Fri–Sat 11 am–11 pm · Sun 11 am–10 pm"
NEXT = "Mon Closed · Tue–Sun 7:30 am–2 pm, 5–9 pm"
OLD = "Daily 7:00 AM–3:00 PM"


def branch(rid, name, hours_text):
    return {"id": rid, "name": name, "city": "McAllen", "street": "1 Main St", "cuisine": "Mexican",
            "food": "Tacos", "description": "", "hours": hours_text, "price": 9, "priceBasis": "restaurant",
            "menu": [{"dish": "Taco", "price": 2.5}], "activity": "recent", "serviceDate": "2026-12-01",
            "checked": "2026-12-10", "sources": [{"label": "Site", "url": "https://example.com/" + rid}]}


BASE = {"updated": "2026-12-17", "research": {"visits": 3, "posts": 5},
        "restaurants": [branch("uno", "Taquería Uno", ""), branch("dos", "Café Dos", OLD)]}


def encode(data):
    return (json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def edit(updated=None, **hours_by_id):
    out = copy.deepcopy(BASE)
    for r in out["restaurants"]:
        if r["id"] in hours_by_id:
            r["hours"] = hours_by_id[r["id"]]
    if updated:
        out["updated"] = updated
    return out


BUNDLED = encode(BASE)


class WeeklyHoursTest(unittest.TestCase):
    def test_canonical_weekly_hours(self):
        for text in (NEW, NEXT, "Mon–Sun 11 am–10 pm", "Mon–Fri 6:30 am–8 pm · Sat 8 am–3 pm · Sun Closed",
                     "Mon–Thu 5 pm–midnight · Fri–Sat 5 pm–2 am · Sun noon–8 pm"):
            self.assertTrue(server.weekly_hours(text), text)

    def test_everything_else_is_refused(self):
        for text in ("", None, 5, OLD, "Daily 11 am–10 pm", "Mon-Sun 11 am-10 pm", "Mon–Sun 11am–10pm",
                     "mon–sun 11 am–10 pm", "Mon–Sat 11 am–10 pm", "Mon–Sun Closed", "Open 24 hours",
                     "Mon–Thu 11 am–10 pm · Fri–Sun 11 am–10 pm", "Tue–Sun 11 am–10 pm · Mon Closed",
                     "Mon–Sun 11 am–10 pm (call ahead)", NEW + " ", NEW + " · see https://example.com",
                     "Mon–Sun 11 am–10 pm · Sun not listed", "Mon–Sun 11 am–10 pm<script>"):
            self.assertFalse(server.weekly_hours(text), text)


class Site(unittest.TestCase):
    """A site folder with the synthetic guide bundled, and a place for the snapshot file."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root = self.tmp / "site"
        self.root.mkdir()
        for name in {name for name, _ in server.ASSETS.values()} - {"data.json"}:
            shutil.copy(ROOT / "site" / name, self.root / name)
        (self.root / "data.json").write_bytes(BUNDLED)
        self.snap = self.tmp / "handoff" / "guide.snapshot"
        self.snap.parent.mkdir()
        patch = mock.patch.object(server, "REFRESH_SECONDS", 0)  # every request looks at the file
        patch.start()
        self.addCleanup(patch.stop)
        self.log = io.StringIO()

    def app(self, snapshot=True, explorer=None):
        explorer = explorer or mock.Mock(return_value=mock.Mock(available=False))
        with mock.patch.object(server.discovery, "Explorer", explorer), mock.patch("sys.stderr", self.log):
            return server.App(str(self.root), ORIGIN, [ORIGIN], str(self.snap) if snapshot else None)

    def put(self, data):
        """Deliver a guide the way pull does."""
        gs.write_snapshot(str(self.snap), encode(data))

    def put_raw(self, raw):
        tmp = self.snap.with_name("raw.tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, self.snap)

    def view(self, app):
        with mock.patch("sys.stderr", self.log):
            return app.view()

    def hours(self, app, rid="uno"):
        return self.view(app).guide.by_id[rid]["hours"]


class AppTest(Site):
    def test_disabled_by_default(self):
        self.put(edit(uno=NEW))  # a valid snapshot the site was never told about
        app = self.app(snapshot=False)
        view = self.view(app)
        self.assertIsNone(app.snapshot)
        self.assertIs(view.data, app.assets["/api/restaurants"])
        self.assertIs(view.guide, app.guide)
        self.assertEqual((view.data.body, self.hours(app)), (BUNDLED, ""))
        self.assertEqual(app.today(), (view.summary, view.guide_json, view.pages))
        self.assertEqual(self.log.getvalue(), "")

    def test_missing_file_serves_the_bundled_guide(self):
        app = self.app()
        for _ in range(3):
            self.assertEqual(self.view(app).data.body, BUNDLED)
        self.assertEqual(self.log.getvalue(), "hours snapshot not used: FileNotFoundError\n")  # said once

    def test_a_snapshot_in_place_is_served_from_startup(self):
        self.put(edit(updated="2026-12-18", uno=NEW))
        app = self.app()
        self.assertEqual((app.guide.updated, app.guide.by_id["uno"]["hours"]), ("2026-12-18", NEW))
        self.assertEqual(self.view(app).data.body, encode(edit(updated="2026-12-18", uno=NEW)))
        self.assertNotIn(str(self.snap), self.log.getvalue())

    def test_a_date_only_file_at_first_start_falls_back_to_the_bundle(self):
        self.put(edit(updated="2026-12-18"))  # sealed and well formed, yet no hours differ from the bundle
        app = self.app()
        view = self.view(app)
        self.assertIs(app.guide, app._bundled[2])
        self.assertEqual((view.data.body, view.guide.updated, view.summary["updated"]),
                         (BUNDLED, "2026-12-17", "2026-12-17"))
        self.assertEqual(self.log.getvalue(), "hours snapshot not used: ValueError\n")
        self.put(edit(updated="2026-12-18", uno=NEW))  # the same day with a real change is taken
        self.assertEqual((self.hours(app), self.view(app).guide.updated), (NEW, "2026-12-18"))

    def test_the_guide_date_moves_only_with_an_hours_change(self):
        app = self.app()
        self.put(edit(updated="2026-12-18"))  # date only, against the bundled guide in use
        self.assertEqual(self.view(app).data.body, BUNDLED)

        good = edit(updated="2026-12-18", uno=NEW)
        self.put(good)
        self.assertEqual(self.view(app).data.body, encode(good))
        # The hours already being served, under a later day, are a date-only advance.
        for updated in ("2026-12-19", "2026-12-25"):
            self.put(edit(updated=updated, uno=NEW))
            view = self.view(app)
            self.assertEqual((view.data.body, view.guide.updated, view.summary["updated"]),
                             (encode(good), "2026-12-18", "2026-12-18"), updated)
            self.assertEqual(view.mcp.tools["get_restaurant"]({"id": "uno"})["restaurant"]["hours"], NEW)
        self.assertEqual(self.log.getvalue().count("hours snapshot not used: ValueError"), 3)

        # Real hours changes still go through: a correction with a new day, one on the same day,
        # a second branch, that branch reverted, and a return to an earlier snapshot and its day.
        for data in (edit(updated="2026-12-19", uno=NEXT), edit(updated="2026-12-19", uno=NEW),
                     edit(updated="2026-12-20", uno=NEW, dos=NEXT), edit(updated="2026-12-20", uno=NEW),
                     good):
            self.put(data)
            self.assertEqual(self.view(app).data.body, encode(data), data["updated"])
        # A date-only advance from that restored snapshot is refused like any other.
        self.put(edit(updated="2026-12-21", uno=NEW))
        self.assertEqual(self.view(app).data.body, encode(good))

        # Rolling back to the exact bundled bytes always works, and the rule holds again from there.
        self.put(BASE)
        self.assertEqual(self.view(app).data.body, BUNDLED)
        self.assertIs(app.guide, app._bundled[2])
        self.put(edit(updated="2026-12-22"))
        self.assertEqual((self.view(app).data.body, self.hours(app)), (BUNDLED, ""))
        self.put(edit(updated="2026-12-22", dos=NEXT))
        self.assertEqual(self.hours(app, "dos"), NEXT)

    def test_a_view_is_one_guide_on_one_day(self):
        app = self.app()
        with mock.patch.object(server.hours, "local_date", return_value=FRIDAY):
            before = self.view(app)
            self.put(edit(updated="2026-12-18", uno=NEW))
            after = self.view(app)
        with mock.patch.object(server.hours, "local_date", return_value=date(2026, 12, 19)):
            next_day = self.view(app)
        self.assertIsNot(before, after)
        self.assertIs(next_day.guide, after.guide)
        self.assertEqual((before.day, after.day, next_day.day), (FRIDAY, FRIDAY, date(2026, 12, 19)))
        for view, updated, text in ((before, "2026-12-17", ""), (after, "2026-12-18", NEW),
                                    (next_day, "2026-12-18", NEW)):
            # Raw data, search, MCP, the summary and its JSON all come from the same guide and day.
            self.assertEqual(json.loads(view.data.body)["updated"], updated)
            self.assertEqual((view.guide.updated, view.summary["updated"]), (updated, updated))
            self.assertEqual(view.guide.by_id["uno"]["hours"], text)
            self.assertIs(view.mcp.tools["get_restaurant"].__self__, view.guide)
            self.assertEqual(view.mcp.tools["get_restaurant"]({"id": "uno"})["restaurant"]["hours"], text)
            self.assertEqual(json.loads(view.guide_json.body)["today"], view.day.isoformat())
        listed = [{r["id"]: r["listed"] for r in v.summary["restaurants"]}["uno"] for v in (before, after, next_day)]
        self.assertEqual(listed, ["not listed", "11 am–11 pm", "11 am–11 pm"])
        # A request that began on the earlier view still gets that view's page.
        self.assertIn(b"hours-none", app.place_page("uno", before).body)
        self.assertNotIn(b"hours-none", app.place_page("uno", after).body)
        self.assertIsNone(app.place_page("nope", after))

    def test_explore_keeps_its_index_budgets_and_caches(self):
        embeddings = mock.Mock(available=True)
        with mock.patch.object(server.discovery.semantic, "Embeddings", return_value=embeddings) as made:
            app = self.app(explorer=server.discovery.Explorer)
            explorer = app.explorer
            for data in (edit(uno=NEW), edit(uno=NEW, dos=NEXT), BASE):
                self.put(data)
                view = self.view(app)
                self.assertEqual(view.data.body, encode(data))
                self.assertIs(view.summary["explore"], True)
        self.assertIs(app.explorer, explorer)
        self.assertIs(app.explorer.embeddings, embeddings)
        made.assert_called_once()
        embeddings.nearest.assert_not_called()  # a refresh makes no model call

    def test_looks_are_spaced(self):
        app = self.app()
        with mock.patch.object(server, "REFRESH_SECONDS", 3600):
            self.view(app)  # this look finds nothing and puts the next one an hour away
            self.put(edit(uno=NEW))
            self.assertEqual(self.hours(app), "")
            app._next_look = 0.0
            self.assertEqual(self.hours(app), NEW)

    def test_a_failed_read_is_tried_again_at_the_next_look(self):
        app = self.app()
        self.put(edit(uno=NEW))
        # The file opens and stats, then reading it fails, as on a passing I/O error.
        with mock.patch.object(server, "open", side_effect=OSError("transient"), create=True):
            for _ in range(2):
                self.assertEqual(self.hours(app), "")
        self.assertEqual(self.log.getvalue().count("hours snapshot not used: OSError"), 2)
        self.assertEqual(self.hours(app), NEW)  # the same file, untouched, is read once reading works
        self.put(edit(uno=NEW, dos=NEXT))
        with mock.patch.object(server.os, "fstat", side_effect=OSError("transient")):
            self.assertEqual(self.hours(app, "dos"), OLD)
        self.assertEqual(self.hours(app, "dos"), NEXT)

    def test_a_look_in_progress_never_blocks_a_request(self):
        app = self.app()
        self.put(edit(uno=NEW))
        with app._looking:
            self.assertEqual(self.hours(app), "")
        self.assertEqual(self.hours(app), NEW)


class RefreshHTTPTest(Site):
    def setUp(self):
        super().setUp()
        self.explorer = mock.Mock(return_value=mock.Mock(available=False))
        with mock.patch.object(server.discovery, "Explorer", self.explorer), mock.patch("sys.stderr", self.log):
            self.httpd = server.make_server(str(self.root), "127.0.0.1", 0, ORIGIN, [ORIGIN], str(self.snap))
        self.app_ = self.httpd.RequestHandlerClass.app
        self.port = self.httpd.server_address[1]
        patch = mock.patch("sys.stderr", self.log)  # request and refresh lines stay out of the test output
        patch.start()
        self.addCleanup(patch.stop)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp.status, data

    def get(self, path):
        status, data = self.request("GET", path)
        self.assertEqual(status, 200, path)
        return data

    def mcp_hours(self, rid="uno"):
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "get_restaurant", "arguments": {"id": rid}}}
        status, data = self.request("POST", "/mcp", json.dumps(msg), {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        return json.loads(data)["result"]["structuredContent"]["restaurant"]["hours"]

    def serving(self):
        """What every public surface says about branch uno right now."""
        guide = json.loads(self.get("/api/guide"))
        return {
            "data": self.get("/api/restaurants"),
            "updated": guide["updated"],
            "listed": {r["id"]: r["listed"] for r in guide["restaurants"]}["uno"],
            "page has hours": b"hours-none" not in self.get("/place/uno"),
            "mcp": self.mcp_hours(),
            "search": json.loads(self.get("/api/search?q=taco"))["ids"],
        }

    def test_the_whole_guide_switches_without_a_restart(self):
        with mock.patch.object(server.hours, "local_date", return_value=FRIDAY):
            before = self.serving()
            self.assertEqual(before, {"data": BUNDLED, "updated": "2026-12-17", "listed": "not listed",
                                      "page has hours": False, "mcp": "", "search": ["dos", "uno"]})
            new = edit(updated="2026-12-18", uno=NEW)
            self.put(new)
            self.assertEqual(self.serving(), {"data": encode(new), "updated": "2026-12-18", "listed": "11 am–11 pm",
                                              "page has hours": True, "mcp": NEW, "search": ["dos", "uno"]})
            # Rolling back to the bundled bytes brings back the startup guide itself.
            self.put(BASE)
            self.assertEqual(self.serving(), before)
        self.assertIs(self.app_.guide, self.app_._bundled[2])
        self.explorer.assert_called_once()
        self.assertEqual(self.get("/healthz"), b"ok\n")

    def test_bad_or_missing_files_keep_the_last_good_guide(self):
        good = edit(uno=NEW)
        self.put(good)
        self.assertEqual((self.get("/api/restaurants"), self.mcp_hours()), (encode(good), NEW))
        sealed = gs.snapshot_bytes(encode(edit(uno=NEXT)))
        renamed = edit(uno=NEXT)
        renamed["restaurants"][1]["name"] = "Another Name"
        fewer = edit(uno=NEXT)
        fewer["restaurants"].pop()
        priced = edit(uno=NEXT)
        priced["restaurants"][0]["menu"][0]["price"] = 1
        bad = {
            "cut short": sealed[:-20],
            "one byte off": sealed[:-3] + b"x" + sealed[-2:],
            "no header": encode(edit(uno=NEXT)),
            "empty": b"",
            "header only": sealed.split(b"\n", 1)[0] + b"\n",
            "not json": gs.snapshot_bytes(b"not json\n"),
            "duplicate key": gs.snapshot_bytes(encode(edit(uno=NEXT)).replace(b'"hours":', b'"hours":"","hours":', 1)),
            "too large": gs.snapshot_bytes(b" " * (server.MAX_GUIDE + 1)),
            "renamed branch": gs.snapshot_bytes(encode(renamed)),
            "fewer branches": gs.snapshot_bytes(encode(fewer)),
            "menu price": gs.snapshot_bytes(encode(priced)),
            "loose hours": gs.snapshot_bytes(encode(edit(uno="Mon-Sun 11am-10pm"))),
            "cleared hours": gs.snapshot_bytes(encode(edit(dos=""))),
            "date moved back": gs.snapshot_bytes(encode(edit(updated="2026-12-01", uno=NEXT))),
        }
        said = self.log.getvalue().count("hours snapshot not used")
        for name, raw in bad.items():
            self.put_raw(raw)
            self.assertEqual((self.get("/api/restaurants"), self.mcp_hours()), (encode(good), NEW), name)
        self.assertEqual(self.log.getvalue().count("hours snapshot not used") - said, len(bad))  # each said once
        for private in ("Another Name", "Taquería", str(self.snap)):
            self.assertNotIn(private, self.log.getvalue())
        self.snap.unlink()
        self.assertEqual(self.get("/api/restaurants"), encode(good))
        self.snap.mkdir()  # a directory where the file should be
        self.assertEqual(self.get("/api/restaurants"), encode(good))
        self.snap.rmdir()
        self.put(edit(uno=NEXT))  # and the next good file is picked up
        self.assertEqual((self.get("/api/restaurants"), self.mcp_hours()), (encode(edit(uno=NEXT)), NEXT))

    def test_no_request_can_write_or_name_a_file(self):
        self.put(edit(uno=NEW))
        for method in ("PUT", "DELETE", "PATCH"):
            self.assertEqual(self.request(method, "/api/restaurants")[0], 405, method)
        self.assertEqual(self.request("POST", "/api/restaurants")[0], 404)
        for path in ("/guide.snapshot", "/handoff/guide.snapshot", "/api/restaurants?file=/etc/hostname",
                     "/api/guide?snapshot=" + str(self.snap)):
            status, data = self.request("GET", path)
            self.assertNotIn(b"valley-table.guide-snapshot", data, path)
        self.assertEqual(self.request("GET", "/guide.snapshot")[0], 404)
        self.assertEqual(self.get("/api/restaurants?file=/etc/hostname"), encode(edit(uno=NEW)))


if __name__ == "__main__":
    unittest.main()
