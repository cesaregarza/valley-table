"""HTTP tests for POST /api/explore, checked-menu anchors and the /api/guide Explore fields.

The explorer is a stand-in, so no index, key or network is used. Run with
python3 -m unittest discover -s tests
"""

import hashlib
import http.client
import importlib.util
import json
import pathlib
import shutil
import socket
import tempfile
import threading
import unittest
from unittest import mock

SITE = pathlib.Path(__file__).resolve().parent.parent / "site"
spec = importlib.util.spec_from_file_location("valley_server_explore", SITE / "server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)

ORIGIN = "https://valley.example"
OTHER = "https://mcp-client.example"
SOURCE = "https://smokehouse.example/menu"
ODD_SOURCE = "https://user@listing.example/menu"  # the place page refuses links with credentials

FIXTURE = {
    "updated": "2026-12-17",
    "restaurants": [
        {
            "id": "smokehouse",
            "name": "Smokehouse",
            "city": "McAllen",
            "activity": "recent",
            "price": 15,
            "menu": [{"dish": "Tacos de trompo", "price": 3}],
            "menus": [
                {"source": SOURCE, "checked": "2026-12-01", "channel": "restaurant",
                 "items": [{"dish": " Brisket plate ", "price": 18, "methods": ["smoked"]},
                           {"dish": "Banana pudding", "price": 5}]},
                {"source": ODD_SOURCE, "checked": "2026-12-02", "channel": "listing",
                 "items": [{"dish": "Brisket sandwich", "price": 11}]},
            ],
        },
        {"id": "cafe", "name": "Cafe", "city": "Pharr", "activity": "indirect", "price": 9},
    ],
}


def anchor(source, channel, dish):
    key = "%s\n%s\n%s" % (source, channel or "", dish.strip())
    return "dish-" + hashlib.sha256(key.encode()).hexdigest()[:16]


ITEM = {"dish": "Brisket plate", "price": 18, "methods": ["smoked"], "source": SOURCE,
        "channel": "restaurant", "checked": "2026-12-01", "kind": "menu",
        "anchor": anchor(SOURCE, "restaurant", "Brisket plate")}


class FakeExplorer:
    """Records calls. Each test sets result or error."""

    available = True
    typesafe = True

    def __init__(self, guide, root):
        self.guide, self.root = guide, root
        self.calls = []
        self.result = {"direct": [{"id": "smokehouse", "item": ITEM}], "related": [], "status": "ok"}
        self.error = None

    def explore(self, *, query=None, vibe=None, **extra):
        # Extra keyword arguments are recorded as passed, so tests see exactly what arrived.
        self.calls.append({"query": query, "vibe": vibe, **extra})
        if self.error:
            raise self.error
        return self.result


class ExploreHTTPTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        root = pathlib.Path(cls.tmp)
        for name in {name for name, _ in server.ASSETS.values()} - {"data.json"}:
            shutil.copy(SITE / name, root / name)
        (root / "data.json").write_text(json.dumps(FIXTURE))
        with mock.patch.object(server.discovery, "Explorer", FakeExplorer):
            cls.httpd = server.make_server(str(root), "127.0.0.1", 0, ORIGIN + "/", [ORIGIN, OTHER])
        cls.app = cls.httpd.RequestHandlerClass.app
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp)

    def setUp(self):
        self.explorer = FakeExplorer(self.app.guide, self.tmp)
        self.app.explorer = self.explorer

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def post(self, body, path="/api/explore", **headers):
        h = {"Content-Type": "application/json", "Origin": ORIGIN, "Sec-Fetch-Site": "same-origin"}
        h.update({k.replace("_", "-"): v for k, v in headers.items()})
        h = {k: v for k, v in h.items() if v is not None}
        if not isinstance(body, (bytes, str)):
            body = json.dumps(body)
        return self.request("POST", path, body, h)

    def assertRefused(self, status, body, **headers):
        resp, data = self.post(body, **headers)
        self.assertEqual(resp.status, status, (body, headers))
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
        self.assertEqual(set(json.loads(data)), {"error"})
        self.assertEqual(self.explorer.calls, [])
        return data

    # -- accepted requests ------------------------------------------------------

    def test_query_and_vibe_reach_the_explorer(self):
        resp, data = self.post({"query": "  smoky brisket  "})
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("Content-Type"), "application/json")
        self.assertEqual(resp.getheader("Cache-Control"), "no-store")
        self.assertEqual(json.loads(data), {"direct": [{"id": "smokehouse", "item": ITEM}],
                                            "related": [], "status": "ok"})
        for vibe in server.VIBES:
            self.post({"vibe": vibe})
        resp, _ = self.post({"query": "x" * 120}, Content_Type="application/json; charset=utf-8")
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.explorer.calls, [{"query": "smoky brisket", "vibe": None}]
                         + [{"query": None, "vibe": v} for v in server.VIBES]
                         + [{"query": "x" * 120, "vibe": None}])

    def test_local_query_reaches_the_explorer(self):
        resp, data = self.post({"query": "  smoky brisket  ", "local": True})
        self.assertEqual((resp.status, resp.getheader("Cache-Control")), (200, "no-store"))
        self.assertEqual(json.loads(data)["status"], "ok")
        self.post(b'{"local":true,"query":"pho"}')
        self.assertEqual(self.explorer.calls, [{"query": "smoky brisket", "vibe": None, "local": True},
                                               {"query": "pho", "vibe": None, "local": True}])

    def test_paid_query_passes_no_local_flag(self):
        self.post({"query": "pho"})
        self.post({"vibe": "brunch"})
        self.assertEqual(self.explorer.calls, [{"query": "pho", "vibe": None},
                                               {"query": None, "vibe": "brunch"}])

    def test_typesafe_is_opt_in_only_for_live_queries(self):
        body = {"query": "  caldo  ", "typesafe": True}
        self.assertRefused(403, body, Origin=OTHER)
        self.assertRefused(400, {**body, "local": True})
        self.assertRefused(400, {"vibe": "comfort", "typesafe": True})
        self.assertRefused(400, b'{"query":"caldo","typesafe":true,"typesafe":true}')
        for bad in (None, False, 1, "true", [], {}):
            self.assertRefused(400, {**body, "typesafe": bad})
        self.assertEqual(self.post(body)[0].status, 200)
        self.assertEqual(self.explorer.calls, [{"query": "caldo", "vibe": None, "typesafe": True}])

    def test_local_query_keeps_the_origin_gate(self):
        body = {"query": "brisket", "local": True}
        self.assertRefused(403, body, Origin=None)
        self.assertRefused(403, body, Origin=OTHER)
        self.assertRefused(403, body, Sec_Fetch_Site="cross-site")
        self.assertRefused(415, body, Content_Type="text/plain")

    def test_local_flag_must_be_true_on_a_query(self):
        bad = [
            b'{"query":"pho","local":false}', b'{"query":"pho","local":null}',
            b'{"query":"pho","local":1}', b'{"query":"pho","local":1.0}',
            b'{"query":"pho","local":"true"}', b'{"query":"pho","local":[true]}',
            b'{"query":"pho","local":{}}',
            b'{"query":"pho","local":true,"local":true}',
            b'{"query":"pho","local":true,"x":1}',
            b'{"query":"pho","local":true,"vibe":"comfort"}',
            b'{"vibe":"comfort","local":true}', b'{"local":true}',
            b'{"query":"pho","Local":true}',
            b'{"query":"","local":true}', b'{"query":"   ","local":true}',
            json.dumps({"query": "x" * 121, "local": True}).encode(),
            b'{"query":"a\\nb","local":true}', b'{"query":5,"local":true}',
        ]
        for body in bad:
            self.assertRefused(400, body)

    def test_accepted_without_fetch_metadata(self):
        resp, _ = self.post({"vibe": "sweet"}, Sec_Fetch_Site=None)
        self.assertEqual(resp.status, 200)
        resp, _ = self.post({"query": "café con leche ☕"})
        self.assertEqual(resp.status, 200)

    def test_lists_are_capped(self):
        row = {"id": "cafe", "item": ITEM}
        self.explorer.result = {"direct": [row] * 20, "related": [row] * 20, "status": "local", "debug": 1}
        reply = json.loads(self.post({"vibe": "share"})[1])
        self.assertEqual((len(reply["direct"]), len(reply["related"]), reply["status"]), (12, 12, "local"))
        self.assertNotIn("debug", reply)

    def test_failures_degrade_to_unavailable(self):
        unavailable = {"direct": [], "related": [], "status": "unavailable"}
        self.explorer.error = RuntimeError("secret upstream detail")
        with mock.patch("sys.stderr") as err:
            resp, data = self.post({"query": "private phrase"})
        self.assertEqual((resp.status, json.loads(data)), (200, unavailable))
        logged = "".join(str(c) for c in err.write.call_args_list)
        self.assertNotIn("private phrase", logged)
        self.assertNotIn("secret upstream detail", logged)
        self.explorer.error = None
        for bad in (None, [], {"status": "weird", "direct": [], "related": []},
                    {"status": "ok", "direct": "x", "related": []},
                    {"status": "ok", "direct": [float("nan")], "related": []},
                    {"status": "ok", "direct": [object()], "related": []}):
            self.explorer.result = bad
            self.assertEqual(json.loads(self.post({"vibe": "date"})[1]), unavailable, bad)
        self.app.explorer = None
        self.assertEqual(json.loads(self.post({"vibe": "date"})[1]), unavailable)
        self.assertEqual(json.loads(self.post({"query": "tacos"})[1]), unavailable)

    def test_limited_passes_through(self):
        self.explorer.result = {"direct": [], "related": [], "status": "limited"}
        self.assertEqual(json.loads(self.post({"query": "pho"})[1])["status"], "limited")

    # -- refused requests -------------------------------------------------------

    def test_origin_gate(self):
        body = {"query": "brisket"}
        self.assertRefused(403, body, Origin=None)
        self.assertRefused(403, body, Origin="https://evil.example")
        self.assertRefused(403, body, Origin=OTHER)  # allowed for MCP, not for paid lookups
        self.assertRefused(403, body, Origin=ORIGIN + "/")
        self.assertRefused(403, body, Origin="null")
        self.assertRefused(403, body, Sec_Fetch_Site="cross-site")
        self.assertRefused(403, body, Sec_Fetch_Site="same-site")
        self.assertRefused(403, body, Sec_Fetch_Site="none")
        # Host and forwarding headers never stand in for Origin.
        self.assertRefused(403, body, Origin=None, Host="valley.example",
                           X_Forwarded_Host="valley.example", X_Forwarded_Proto="https")

    def test_duplicate_origin_refused(self):
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            body = b'{"vibe":"comfort"}'
            sock.sendall(b"POST /api/explore HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                         b"Origin: %s\r\nOrigin: %s\r\nContent-Length: %d\r\n\r\n%s"
                         % (ORIGIN.encode(), ORIGIN.encode(), len(body), body))
            self.assertTrue(sock.recv(64).startswith(b"HTTP/1.0 403"))
        self.assertEqual(self.explorer.calls, [])

    def test_query_string_and_type(self):
        resp, _ = self.post({"vibe": "comfort"}, path="/api/explore?q=brisket")
        self.assertEqual(resp.status, 400)
        self.assertRefused(415, {"vibe": "comfort"}, Content_Type="text/plain")
        self.assertRefused(415, {"vibe": "comfort"}, Content_Type=None)
        self.assertRefused(415, {"vibe": "comfort"}, Content_Type="application/x-www-form-urlencoded")
        self.assertEqual(self.explorer.calls, [])

    def test_invalid_bodies(self):
        bad = [
            b"", b"{", b"null", b"[]", b'"brisket"', b"{}",
            b'{"query":"a","vibe":"comfort"}',
            b'{"query":"a","query":"b"}',
            b'{"vibe":"comfort","vibe":"comfort"}',
            b'{"q":"brisket"}', b'{"Query":"brisket"}',
            b'{"query":5}', b'{"query":null}', b'{"query":["a"]}', b'{"query":{"a":1}}',
            b'{"vibe":"party"}', b'{"vibe":"Comfort"}', b'{"vibe":1}',
            b'{"query":""}', b'{"query":"   "}',
            json.dumps({"query": "x" * 121}).encode(),
            b'{"query":"a\\u0000b"}', b'{"query":"a\\nb"}', b'{"query":"\\tbrisket"}',
            b'{"query":"a\\u2028b"}', b'{"query":"a\\u007fb"}',
            b'{"query":"\\ud800"}', b'{"query":"a\\udfffb"}',
            b'{"query":NaN}', b'{"query":"a","x":Infinity}',
            b'{"query":"\xff"}', b'\xef\xbb\xbf{"vibe":"comfort"}',
        ]
        for body in bad:
            data = self.assertRefused(400, body)
            self.assertNotIn(b"brisket", data)

    def test_size_limits(self):
        # Headers only, so an unread body never races the reply with a reset.
        cases = {b"Content-Length: %d" % (server.EXPLORE_BODY + 1): b"413",
                 b"Transfer-Encoding: chunked": b"411", b"Content-Length: -1": b"400"}
        for header, status in cases.items():
            with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
                sock.sendall(b"POST /api/explore HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                             b"Origin: %s\r\n%s\r\n\r\n" % (ORIGIN.encode(), header))
                self.assertTrue(sock.recv(64).startswith(b"HTTP/1.0 " + status), header)
        self.assertEqual(self.explorer.calls, [])

    def test_other_routes_unchanged(self):
        resp, _ = self.post({"vibe": "comfort"}, path="/api/explore/")
        self.assertEqual(resp.status, 404)
        resp, _ = self.request("OPTIONS", "/api/explore")
        self.assertEqual((resp.status, resp.getheader("Allow")), (405, "POST"))
        resp, data = self.request("GET", "/healthz")
        self.assertEqual((resp.status, data), (200, b"ok\n"))
        self.assertEqual(self.explorer.calls, [])

    # -- guide and search fields -------------------------------------------------

    def test_guide_flags_and_counts(self):
        s = json.loads(self.request("GET", "/api/guide")[1])
        self.assertIs(s["explore"], True)
        self.assertIs(s["typesafe"], True)
        counts = {it["id"]: it["menuCount"] for it in s["restaurants"]}
        self.assertEqual(counts, {"smokehouse": 2, "cafe": 0})

    def test_web_search_anchors_checked_items_only(self):
        data = json.loads(self.request("GET", "/api/search?q=brisket")[1])
        self.assertEqual(data["ids"], ["smokehouse"])
        items = data["matches"]["smokehouse"]["items"]
        self.assertEqual(items[0], ITEM)
        self.assertEqual(items[1]["source"], ODD_SOURCE)
        self.assertNotIn("anchor", items[1])  # no row on the place page to link to
        items = json.loads(self.request("GET", "/api/search?q=trompo")[1])["matches"]["smokehouse"]["items"]
        self.assertEqual([(it["kind"], "anchor" in it) for it in items], [("sample", False)])

    def test_mcp_matches_have_no_anchor(self):
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "search_restaurants", "arguments": {"query": "brisket"}}}
        resp, data = self.request("POST", "/mcp", json.dumps(msg), {"Content-Type": "application/json"})
        result = json.loads(data)["result"]["structuredContent"]["results"][0]
        self.assertEqual(result["matchCount"], 2)
        for it in result["matches"]:
            self.assertNotIn("anchor", it)
        self.assertEqual(self.explorer.calls, [])


class ExplorerStartupTest(unittest.TestCase):
    def test_broken_explorer_leaves_the_site_up(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        root = pathlib.Path(tmp)
        for name in {name for name, _ in server.ASSETS.values()} - {"data.json"}:
            shutil.copy(SITE / name, root / name)
        (root / "data.json").write_text(json.dumps(FIXTURE))
        with mock.patch.object(server.discovery, "Explorer", side_effect=ValueError("bad index")), \
                mock.patch("sys.stderr"):
            app = server.App(str(root), ORIGIN, [ORIGIN])
        self.assertIsNone(app.explorer)
        self.assertIs(app.today()[0]["explore"], False)
        self.assertIs(app.today()[0]["typesafe"], False)


if __name__ == "__main__":
    unittest.main()
