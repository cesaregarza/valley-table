"""Tests for site/server.py. Run with
python3 -m unittest discover -s tests
They use a small fixture, not the published data.json.
"""

import gzip
import http.client
import importlib.util
import json
import pathlib
import re
import shutil
import socket
import tempfile
import threading
import unittest
from datetime import date
from unittest import mock

SITE = pathlib.Path(__file__).resolve().parent.parent / "site"
spec = importlib.util.spec_from_file_location("valley_server", SITE / "server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)

ORIGIN = "https://mcallen.garz.ai"
# Every script and stylesheet tag in a served page.
LOADS = re.compile(r'<script\b[^>]*>|<link\b[^>]*\brel="stylesheet"[^>]*>')


def place(rid, name, city, activity, price, menu=(), service="2026-12-01", **extra):
    record = {
        "id": rid,
        "name": name,
        "street": "100 Main St",
        "city": city,
        "cuisine": extra.pop("cuisine", "Mexican"),
        "checked": "2026-12-10",
        "activity": activity,
        "serviceDate": service,
        "description": "",
        "food": extra.pop("food", ""),
        "hours": "",
        "price": price,
        "priceBasis": "restaurant" if price is not None else "none",
        "menu": [{"dish": d, "price": p} for d, p in menu],
        "sources": [
            {"label": "Site", "url": "https://example.com/" + rid},
            {"label": "Bad", "url": "javascript:alert(1)"},
        ],
    }
    record.update(extra)
    return record


FIXTURE = {
    "updated": "2026-12-17",
    "research": {"visits": 3, "posts": 5},
    "restaurants": [
        place("taco-uno", "Taquería Uno", "McAllen", "recent", 9, [("Tacos de trompo", 2.5)]),
        place("pho-mission", "Pho Mission", "Mission", "recent", 14, [("Pho tai", 13)], cuisine="Vietnamese"),
        place("old-diner", "Old Diner", "McAllen", "unknown", None, service=None),
        place("bbq-pharr", "Pharr BBQ", "Pharr", "indirect", 18, food="Brisket by the pound", brand="Pharr BBQ"),
    ]
    + [place("filler-%02d" % i, "Cafe %02d" % i, "Edinburg", "indirect", 11) for i in range(20)],
}
FIXTURE_BYTES = (json.dumps(FIXTURE, ensure_ascii=False, indent=1) + "\n").encode()


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        root = pathlib.Path(cls.tmp)
        for name in {name for name, _ in server.ASSETS.values()} - {"data.json"}:
            shutil.copy(SITE / name, root / name)
        (root / "data.json").write_bytes(FIXTURE_BYTES)
        # No index or key is read here. Explore has its own tests.
        off = mock.Mock(return_value=mock.Mock(available=False))
        with mock.patch.object(server.discovery, "Explorer", off):
            cls.httpd = server.make_server(str(root), "127.0.0.1", 0, ORIGIN, [ORIGIN])
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp)

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        conn.close()
        return resp, data

    def rpc(self, payload, headers=None):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        h.update(headers or {})
        resp, data = self.request("POST", "/mcp", json.dumps(payload), h)
        return resp, (json.loads(data) if data else None)

    def call(self, name, arguments, rid=1):
        resp, reply = self.rpc({"jsonrpc": "2.0", "id": rid, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}})
        self.assertEqual(resp.status, 200)
        return reply["result"]

    # -- HTTP ---------------------------------------------------------------

    def test_healthz(self):
        resp, data = self.request("GET", "/healthz")
        self.assertEqual((resp.status, data), (200, b"ok\n"))

    def test_api_returns_exact_file(self):
        resp, data = self.request("GET", "/api/restaurants")
        self.assertEqual(resp.status, 200)
        self.assertEqual(data, FIXTURE_BYTES)
        self.assertTrue(resp.getheader("Content-Type").startswith("application/json"))

    def test_gzip_and_etag(self):
        resp, data = self.request("GET", "/api/restaurants", headers={"Accept-Encoding": "gzip"})
        self.assertEqual(resp.getheader("Content-Encoding"), "gzip")
        etag = resp.getheader("ETag")
        resp, data = self.request("GET", "/api/restaurants", headers={"If-None-Match": etag})
        self.assertEqual((resp.status, data), (304, b""))

    def test_index_headers(self):
        resp, data = self.request("GET", "/")
        self.assertEqual(resp.status, 200)
        csp = resp.getheader("Content-Security-Policy")
        self.assertIn("default-src 'none'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertEqual(resp.getheader("X-Content-Type-Options"), "nosniff")
        self.assertNotIn("Python", resp.getheader("Server"))

    def test_only_the_guide_document_can_request_location(self):
        restricted = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
        guide = restricted.replace("geolocation=()", "geolocation=(self)")
        resp, _ = self.request("GET", "/?district=la-plaza")
        self.assertEqual(resp.getheader("Permissions-Policy"), guide)
        cached, _ = self.request("GET", "/", headers={"If-None-Match": resp.getheader("ETag")})
        self.assertEqual(cached.status, 304)
        self.assertEqual(cached.getheader("Permissions-Policy"), guide)
        for path in ("/place/taco-uno", "/api/guide", "/app.js", "/missing"):
            other, _ = self.request("GET", path)
            self.assertEqual(other.getheader("Permissions-Policy"), restricted, path)
        error, _ = self.request("POST", "/")
        self.assertEqual(error.getheader("Permissions-Policy"), restricted)

    def test_place_deep_link(self):
        resp, data = self.request("GET", "/place/taco-uno")
        self.assertEqual(resp.status, 200)
        self.assertIn(b"Valley Table", data)
        resp, _ = self.request("GET", "/place/nope")
        self.assertEqual(resp.status, 404)

    def test_place_renders_known_ids_only(self):
        with mock.patch.object(server.hours, "local_date", return_value=date(2030, 1, 7)), \
                mock.patch.object(server.place, "render", return_value="<p>&lt;page&gt;</p>") as render:
            for path in ("/place/nope", "/place/", "/place/taco-uno/x", "/place/%2e%2e%2fserver.py"):
                resp, data = self.request("GET", path)
                self.assertEqual((resp.status, data), (404, b"Not found\n"), path)
            render.assert_not_called()
            resp, data = self.request("GET", "/place/taco%2Duno")
            self.assertEqual((resp.status, data), (200, b"<p>&lt;page&gt;</p>"))
            self.assertEqual(resp.getheader("Content-Type"), "text/html; charset=utf-8")
            self.request("GET", "/place/taco-uno")
            render.assert_called_once()
            g, rid, summary = render.call_args.args
            self.assertEqual((rid, summary["today"]), ("taco-uno", "2030-01-07"))
            self.assertIs(g, self.httpd.RequestHandlerClass.app.guide)

    def test_place_render_error_is_500(self):
        with mock.patch.object(server.hours, "local_date", return_value=date(2030, 1, 8)), \
                mock.patch.object(server.place, "render", side_effect=RuntimeError("boom")):
            resp, data = self.request("GET", "/place/taco-uno")
        self.assertEqual((resp.status, data), (500, b"Internal error\n"))

    def test_api_guide(self):
        resp, data = self.request("GET", "/api/guide")
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.getheader("Content-Type"), "application/json; charset=utf-8")
        self.assertEqual(resp.getheader("Cache-Control"), "no-cache")
        s = json.loads(data)
        self.assertEqual(s["updated"], "2026-12-17")
        self.assertRegex(s["today"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertEqual(s["bands"], [1, 21, 1, 0, 1])
        self.assertEqual(s["limits"], [10, 15, 25])
        self.assertEqual(s["median"], 11)
        self.assertIs(s["explore"], False)
        self.assertEqual(len(s["restaurants"]), 24)
        first = s["restaurants"][0]
        self.assertEqual(set(first), {"id", "name", "brand", "street", "city", "cuisine", "food", "price",
                                      "activity", "facets", "listed", "menuCount", "kinds", "proof"})
        # The food tree for the selector, and each location's picks from it.
        self.assertEqual([g["id"] for g in s["food"]], [g.id for g in server.foods.GROUPS])
        picks = {g["id"] for g in s["food"]} | {k["id"] for g in s["food"] for k in g["kinds"]}
        kinds = {it["id"]: it["kinds"] for it in s["restaurants"]}
        self.assertTrue(all(found and set(found) <= picks for found in kinds.values()))
        self.assertEqual(kinds["pho-mission"], ["asian", "noodles", "pho", "vietnamese"])
        # What names each dish kind at a location, for the kinds a dish put it in.
        for it in s["restaurants"]:
            self.assertLessEqual(set(it["proof"]), set(it["kinds"]), it["id"])
            self.assertLessEqual({p["from"] for p in it["proof"].values()}, set(server.foods.PROOF_ORDER), it["id"])
        self.assertTrue(any(it["proof"] for it in s["restaurants"]))
        self.assertEqual({it["menuCount"] for it in s["restaurants"]}, {0})
        brands = {it["id"]: it["brand"] for it in s["restaurants"]}
        self.assertEqual((brands["bbq-pharr"], brands["taco-uno"]), ("Pharr BBQ", ""))
        resp, data = self.request("HEAD", "/api/guide")
        self.assertEqual((resp.status, data), (200, b""))

    def test_api_guide_follows_the_local_date(self):
        tags = set()
        for day in (date(2030, 1, 9), date(2030, 1, 10)):
            with mock.patch.object(server.hours, "local_date", return_value=day):
                resp, data = self.request("GET", "/api/guide")
            self.assertEqual(json.loads(data)["today"], day.isoformat())
            tags.add(resp.getheader("ETag"))
        self.assertEqual(len(tags), 2)

    def test_new_assets_and_types(self):
        types = {
            "/base.css": "text/css; charset=utf-8",
            "/place.css": "text/css; charset=utf-8",
            "/list.js": "text/javascript; charset=utf-8",
            "/geist.woff2": "font/woff2",
            "/geist-mono.woff2": "font/woff2",
        }
        for path, ctype in types.items():
            resp, _ = self.request("GET", path)
            self.assertEqual((resp.status, resp.getheader("Content-Type")), (200, ctype), path)
        self.assertIsNone(server.Asset(bytes(range(256)), "font/woff2").gzipped)
        # Any query string serves the page. An address from the earlier page still opens the list.
        # The served page is index.html with only its script and style references pinned.
        home = self.httpd.RequestHandlerClass.app.assets["/"].body
        self.assertEqual(re.sub(rb"/assets/[0-9a-f]{32}/", b"/", home), (SITE / "index.html").read_bytes())
        for path in ("/?food=ramen,mexican&price=1,2&menus=1", "/?band=1&city=McAllen&sort=price"):
            resp, data = self.request("GET", path)
            self.assertEqual((resp.status, data), (200, home), path)

    def test_csp_adds_only_font_src(self):
        resp, _ = self.request("GET", "/")
        self.assertEqual(resp.getheader("Content-Security-Policy"), (
            "default-src 'none'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; font-src 'self'; connect-src 'self'; base-uri 'none'; "
            "form-action 'none'; frame-ancestors 'none'"
        ))

    def test_unknown_paths_404(self):
        for path in ("/data.json", "/server.py", "/../server.py", "/site/index.html", "/menu.idx",
                     "/discovery.py", "/semantic.py", "/api/explore/x"):
            resp, _ = self.request("GET", path)
            self.assertEqual(resp.status, 404, path)

    def test_mcp_get_and_delete_405(self):
        for path in ("/mcp", "/api/explore"):
            for method in ("GET", "DELETE"):
                resp, _ = self.request(method, path)
                self.assertEqual(resp.status, 405)
                self.assertEqual(resp.getheader("Allow"), "POST")

    # -- versioned scripts and styles ---------------------------------------

    def loads(self, path):
        """The ETag and the script and stylesheet URLs of a served page, each checked to be versioned."""
        resp, data = self.request("GET", path)
        self.assertEqual((resp.status, resp.getheader("Cache-Control")), (200, "no-cache"), path)
        urls = []
        for tag in LOADS.findall(data.decode()):
            ref = re.search(r'\b(?:src|href)="([^"]*)"', tag)
            self.assertIsNotNone(ref, tag)
            self.assertRegex(ref[1], r"^/assets/[0-9a-f]{32}/[^/]+$")
            urls.append(ref[1])
        return resp.getheader("ETag"), urls

    def assertGone(self, path):
        resp, data = self.request("GET", path)
        self.assertEqual((resp.status, data, resp.getheader("Cache-Control")), (404, b"Not found\n", "no-store"), path)

    def released(self, files):
        """An App over a copy of the served files with some replaced, as the next release would start."""
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        shutil.copytree(self.tmp, root, dirs_exist_ok=True)
        for name, body in files.items():
            (root / name).write_bytes(body)
        off = mock.Mock(return_value=mock.Mock(available=False))
        with mock.patch.object(server.discovery, "Explorer", off):
            return server.App(str(root), ORIGIN, [ORIGIN])

    def test_pages_load_every_script_and_style_versioned(self):
        home, place_urls = self.loads("/")[1], self.loads("/place/taco-uno")[1]
        self.assertEqual([u.rsplit("/", 1)[1] for u in home], ["base.css", "style.css", "list.js", "app.js"])
        self.assertEqual([u.rsplit("/", 1)[1] for u in place_urls], ["base.css", "place.css"])
        for url in home + place_urls:
            name = url.rsplit("/", 1)[1]
            resp, data = self.request("GET", url)
            self.assertEqual((resp.status, data), (200, (SITE / name).read_bytes()), url)
            self.assertEqual(resp.getheader("Cache-Control"), "public, max-age=31536000, immutable")
            self.assertEqual(resp.getheader("Content-Type"), server.ASSETS["/" + name][1])
            self.assertIn("script-src 'self'", resp.getheader("Content-Security-Policy"))
            # Older pages keep loading the plain path, revalidated on every use.
            resp, data = self.request("GET", "/" + name)
            self.assertEqual((resp.status, resp.getheader("Cache-Control"), data),
                             (200, "no-cache", (SITE / name).read_bytes()), name)

    def test_wrong_asset_paths_fail(self):
        digest = self.loads("/")[1][-1].split("/")[2]  # app.js
        for path in ("/assets/", "/assets/app.js", "/assets/%s" % digest, "/assets/%s/" % digest,
                     "/assets/%s/list.js" % digest, "/assets/%s/app.js/" % digest,
                     "/assets/%s/../app.js" % digest, "/assets/%s/%%61pp.js" % digest,
                     "/assets/%s/app.js" % digest.upper(), "/assets/%s/app.js" % ("0" * 32),
                     "/assets/%s/index.html" % digest, "/assets/%s/data.json" % digest,
                     "/assets/%s/server.py" % digest, "/assets/%s/geist.woff2" % digest):
            self.assertGone(path)

    def test_pinned_conditional_gzip_and_head(self):
        path = self.loads("/")[1][-1]
        app_js = (SITE / "app.js").read_bytes()
        resp, _ = self.request("GET", path)
        resp, data = self.request("GET", path, headers={"If-None-Match": resp.getheader("ETag")})
        self.assertEqual((resp.status, data), (304, b""))
        self.assertEqual(resp.getheader("Cache-Control"), "public, max-age=31536000, immutable")
        resp, data = self.request("GET", path, headers={"Accept-Encoding": "gzip"})
        self.assertEqual((resp.getheader("Content-Encoding"), gzip.decompress(data)), ("gzip", app_js))
        resp, data = self.request("HEAD", path)
        self.assertEqual((resp.status, data, resp.getheader("Content-Length")), (200, b"", str(len(app_js))))
        tag = self.loads("/place/taco-uno")[0]
        resp, data = self.request("GET", "/place/taco-uno", headers={"If-None-Match": tag})
        self.assertEqual((resp.status, data), (304, b""))

    def test_changed_file_gets_a_new_url_and_page_etag(self):
        (home_tag, home), (place_tag, place_urls) = self.loads("/"), self.loads("/place/taco-uno")
        files = {name: (SITE / name).read_bytes() + b"\n/* next release */\n" for name in ("app.js", "place.css")}
        with mock.patch.object(self.httpd.RequestHandlerClass, "app", self.released(files)):
            (new_home_tag, new_home), (new_place_tag, new_place_urls) = self.loads("/"), self.loads("/place/taco-uno")
            self.assertNotEqual(new_home_tag, home_tag)
            self.assertNotEqual(new_place_tag, place_tag)
            changed = [(a, b) for a, b in zip(home + place_urls, new_home + new_place_urls) if a != b]
            self.assertEqual([b.rsplit("/", 1)[1] for _, b in changed], ["app.js", "place.css"])
            for stale, fresh in changed:
                name = fresh.rsplit("/", 1)[1]
                for path in (fresh, "/" + name):
                    resp, data = self.request("GET", path)
                    self.assertEqual((resp.status, data), (200, files[name]), path)
                self.assertGone(stale)  # the old fingerprint is never answered with the new bytes
            # A cached page from before the release revalidates and gets the new one.
            resp, _ = self.request("GET", "/", headers={"If-None-Match": home_tag})
            self.assertEqual(resp.status, 200)
        for _, fresh in changed:
            self.assertGone(fresh)  # an old replica in a rolling deploy refuses the new one

    def test_data_only_release_keeps_urls_and_page_etag(self):
        home, place_urls = self.loads("/"), self.loads("/place/taco-uno")[1]
        data = json.dumps(dict(FIXTURE, updated="2026-12-18")).encode()
        with mock.patch.object(self.httpd.RequestHandlerClass, "app", self.released({"data.json": data})):
            self.assertEqual(self.loads("/"), home)
            self.assertEqual(self.loads("/place/taco-uno")[1], place_urls)

    def test_pin_rewrites_only_exact_references_in_the_head(self):
        app = self.httpd.RequestHandlerClass.app
        self.assertEqual(app.pin('<p src="/app.js">'), '<p src="/app.js">')  # no head, no change
        page = app.pin('<head><script src="/app.js" defer></script><link href="/app.js?x"></head>'
                       '<body><a href="/app.js">x</a></body>')
        head, body = page.split("</head>")
        self.assertEqual(head, '<head><script src="%s" defer></script><link href="/app.js?x">' % app.urls["/app.js"])
        self.assertEqual(body, '<body><a href="/app.js">x</a></body>')

    # -- MCP transport -------------------------------------------------------

    def test_initialize_negotiates_versions(self):
        for version in ("2025-03-26", "2025-06-18", "2025-11-25"):
            resp, reply = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                    "params": {"protocolVersion": version, "capabilities": {},
                                               "clientInfo": {"name": "t", "version": "0"}}})
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.getheader("Content-Type"), "application/json")
            self.assertIsNone(resp.getheader("Mcp-Session-Id"))
            self.assertEqual(reply["result"]["protocolVersion"], version)
            self.assertIn("tools", reply["result"]["capabilities"])
        _, reply = self.rpc({"jsonrpc": "2.0", "id": 2, "method": "initialize",
                             "params": {"protocolVersion": "1999-01-01"}})
        self.assertEqual(reply["result"]["protocolVersion"], "2025-11-25")

    def test_notification_202(self):
        resp, reply = self.rpc({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.assertEqual(resp.status, 202)
        self.assertIsNone(reply)

    def test_ping_and_unknown_method(self):
        _, reply = self.rpc({"jsonrpc": "2.0", "id": "a", "method": "ping"})
        self.assertEqual(reply, {"jsonrpc": "2.0", "id": "a", "result": {}})
        _, reply = self.rpc({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})
        self.assertEqual(reply["error"]["code"], -32601)

    def test_bad_requests(self):
        resp, data = self.request("POST", "/mcp", "{", {"Content-Type": "application/json"})
        self.assertEqual((resp.status, json.loads(data)["error"]["code"]), (400, -32700))
        resp, reply = self.rpc([{"jsonrpc": "2.0", "id": 1, "method": "ping"}])
        self.assertEqual((resp.status, reply["error"]["code"]), (400, -32600))
        resp, _ = self.request("POST", "/mcp", "{}", {"Content-Type": "text/plain"})
        self.assertEqual(resp.status, 415)
        # Announce an oversized body without sending it, so the reply is not raced by a reset.
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(b"POST /mcp HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\n"
                         b"Content-Length: %d\r\n\r\n" % (server.MAX_BODY + 1))
            self.assertTrue(sock.recv(64).startswith(b"HTTP/1.0 413"))
        resp, _ = self.request("POST", "/mcp", "[" * 60000, {"Content-Type": "application/json"})
        self.assertEqual(resp.status, 400)

    def test_origin_and_version_header(self):
        resp, _ = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"Origin": "https://evil.example"})
        self.assertEqual(resp.status, 403)
        resp, _ = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"Origin": ORIGIN})
        self.assertEqual(resp.status, 200)
        resp, _ = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"MCP-Protocol-Version": "2020-01-01"})
        self.assertEqual(resp.status, 400)
        resp, _ = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"MCP-Protocol-Version": "2025-06-18"})
        self.assertEqual(resp.status, 200)

    # -- tools ---------------------------------------------------------------

    def test_tools_list_read_only(self):
        _, reply = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        tools = {t["name"]: t for t in reply["result"]["tools"]}
        self.assertEqual(set(tools), {"search_restaurants", "get_restaurant"})
        for tool in tools.values():
            self.assertTrue(tool["annotations"]["readOnlyHint"])

    def test_search_default_order_and_dishes(self):
        result = self.call("search_restaurants", {})
        data = result["structuredContent"]
        self.assertFalse(result["isError"])
        self.assertEqual(data["results"][0]["id"], "taco-uno")
        self.assertEqual(data["total"], 24)
        self.assertEqual(json.loads(result["content"][0]["text"]), data)
        data = self.call("search_restaurants", {"query": "trompo"})["structuredContent"]
        self.assertEqual([r["id"] for r in data["results"]], ["taco-uno"])
        data = self.call("search_restaurants", {"query": "taqueria"})["structuredContent"]
        self.assertEqual(data["total"], 1)

    def test_search_filters(self):
        data = self.call("search_restaurants", {"city": "mission"})["structuredContent"]
        self.assertEqual([r["id"] for r in data["results"]], ["pho-mission"])
        data = self.call("search_restaurants", {"max_price": 10})["structuredContent"]
        self.assertEqual([r["id"] for r in data["results"]], ["taco-uno"])
        data = self.call("search_restaurants", {"recent_only": True})["structuredContent"]
        self.assertEqual({r["id"] for r in data["results"]}, {"taco-uno", "pho-mission"})
        data = self.call("search_restaurants", {"city": "Laredo"})["structuredContent"]
        self.assertIn("McAllen", data["known_cities"])

    def test_search_limit_cap_and_offset(self):
        data = self.call("search_restaurants", {"limit": 50})["structuredContent"]
        self.assertEqual((len(data["results"]), data["limit"], data["next_offset"]), (15, 15, 15))
        data = self.call("search_restaurants", {"limit": 15, "offset": 15})["structuredContent"]
        self.assertEqual((len(data["results"]), data["next_offset"]), (9, None))

    def test_sources_https_only(self):
        data = self.call("get_restaurant", {"id": "taco-uno"})["structuredContent"]
        self.assertEqual([s["url"] for s in data["restaurant"]["sources"]], ["https://example.com/taco-uno"])
        self.assertEqual(data["page"], ORIGIN + "/place/taco-uno")

    def test_tool_errors(self):
        self.assertTrue(self.call("get_restaurant", {"id": "missing"})["isError"])
        self.assertTrue(self.call("search_restaurants", {"limit": "ten"})["isError"])
        self.assertTrue(self.call("search_restaurants", {"max_price": True})["isError"])
        _, reply = self.rpc({"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                             "params": {"name": "delete_everything", "arguments": {}}})
        self.assertEqual(reply["error"]["code"], -32602)
        _, reply = self.rpc({"jsonrpc": "2.0", "id": 10, "method": "tools/call",
                             "params": {"name": ["search_restaurants"], "arguments": {}}})
        self.assertEqual(reply["error"]["code"], -32602)

    def test_unknown_arguments_rejected(self):
        result = self.call("search_restaurants", {"maxPrice": 1})
        self.assertTrue(result["isError"])
        text = result["content"][0]["text"]
        self.assertIn("maxPrice", text)
        self.assertIn("Did you mean max_price?", text)
        self.assertNotIn("structuredContent", result)
        result = self.call("get_restaurant", {"id": "taco-uno", "verbose": True})
        self.assertTrue(result["isError"])
        self.assertIn("verbose", result["content"][0]["text"])
        result = self.call("search_restaurants", {"x" * 500: 1})
        self.assertTrue(result["isError"])
        self.assertLess(len(result["content"][0]["text"]), 300)
        # Every documented argument is still accepted.
        result = self.call("search_restaurants", {"query": "", "city": "McAllen", "max_price": 30,
                                                  "recent_only": False, "limit": 5, "offset": 0})
        self.assertFalse(result["isError"])

    def test_notes_explain_fields(self):
        for phrase in ("local means", "serviceDate", "null", "per person"):
            self.assertIn(phrase, server.NOTES)

    def test_odd_ids_still_answered(self):
        body = '{"jsonrpc":"2.0","id":"\\ud800","method":"ping"}'
        resp, data = self.request("POST", "/mcp", body, {"Content-Type": "application/json"})
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(data)["result"], {})


NOTE = {"note": "Lively crowd, a shaded patio, live music and late night tacos.", "checked": "2026-12-09",
        "sources": ["https://reviews.example/chain-1"], "author": "Someone", "quote": "raw review"}


class AtmosphereTest(unittest.TestCase):
    def guide(self, *records):
        return server.Guide({"restaurants": list(records)}, ORIGIN)

    def records(self):
        return [
            place("chain-1", "Chain", "McAllen", "recent", 10, brand="Chain", atmosphere=NOTE,
                  menus=[{"source": "https://chain.example/menu", "checked": "2026-12-01", "channel": "restaurant",
                          "items": [{"dish": "Fried Chicken Plate", "price": 11, "methods": ["fried"]}]}]),
            place("chain-2", "Chain", "McAllen", "recent", 10, brand="Chain"),
            place("bad-note", "Other", "McAllen", "recent", 10,
                  atmosphere={**NOTE, "sources": ["javascript:alert(1)"]}),
            place("taco-uno", "Taqueria Uno", "McAllen", "recent", 9, [("Tacos de trompo", 2.5)]),
        ]

    def ids(self, guide, query, keep=None):
        return [r["id"] for r, _ in guide.find(query, keep)]

    def test_note_words_find_only_that_location(self):
        g = self.guide(*self.records())
        for query in ("patio", "live music", "lively McAllen", "Shaded patio", "the patio"):
            with self.subTest(query=query):
                self.assertEqual(self.ids(g, query), ["chain-1"])
        self.assertEqual([hits for _, hits in g.find("live music")], [[]])

    def test_note_needs_every_word_whole(self):
        g = self.guide(*self.records())
        for query in ("pat", "patio karaoke", "quiet", "zzzz"):
            with self.subTest(query=query):
                self.assertEqual(self.ids(g, query), [])

    def test_note_sets_aside_only_whole_place_words(self):
        olive = place("olive", "Olive Garden", "McAllen", "recent", 15,
                      atmosphere={**NOTE, "note": "Diners mention soft background music."})
        g = self.guide(olive, *self.records())
        self.assertEqual(g.query_matches("live music")["ids"], ["chain-1"])
        self.assertEqual([r["id"] for r in g.search({"query": "live music"})["results"]], ["chain-1"])
        self.assertEqual(g.query_matches("olive music")["ids"], ["olive"])
        self.assertEqual(g.query_matches("background music McAllen")["ids"], ["olive"])

    def test_note_with_a_nonpublic_host_or_repeated_link_is_dropped(self):
        for urls in (["https://www./reviews"], ["https://reviews..example/123"], ["https://localhost/reviews"],
                     ["https://127.0.0.1/reviews"], ["https://reviews.local/1"],
                     ["https://reviews.example", "https://reviews.example/"]):
            with self.subTest(urls=urls):
                g = self.guide(place("p", "Patio Place", "McAllen", "recent", 10, atmosphere={**NOTE, "sources": urls}))
                self.assertNotIn("atmosphere", g.get({"id": "p"})["restaurant"])
                self.assertEqual(g.query_matches("shaded")["ids"], [])
                self.assertEqual(g.search({"query": "shaded"})["total"], 0)

    def test_note_never_matches_food(self):
        g = self.guide(*self.records())
        self.assertEqual(self.ids(g, "tacos"), ["taco-uno"])
        self.assertEqual(self.ids(g, "patio tacos"), [])
        self.assertEqual(self.ids(g, "fried patio"), [])
        self.assertEqual(g.query_matches("patio")["matches"], {})
        plain = self.guide(*[{k: v for k, v in r.items() if k != "atmosphere"} for r in self.records()])
        for query in ("chicken", "fried chicken", "tacos", "plate", "music chicken", "zzzz"):
            with self.subTest(query=query):
                self.assertEqual([(r["id"], hits) for r, hits in g.find(query)],
                                 [(r["id"], hits) for r, hits in plain.find(query)])
        self.assertEqual(self.ids(g, "fried chicken"), ["chain-1"])

    def test_note_changes_nothing_else_in_the_index(self):
        noted = self.guide(*self.records())
        plain = self.guide(*[{k: v for k, v in r.items() if k != "atmosphere"} for r in self.records()])
        for rid in plain.index:
            a, b = dict(noted.index[rid]), dict(plain.index[rid])
            self.assertEqual(b.pop("note"), frozenset())
            a.pop("note")
            self.assertEqual(a, b)
        self.assertEqual(noted.index["bad-note"]["note"], frozenset())

    def test_search_filters_still_apply(self):
        g = self.guide(*self.records())
        self.assertEqual(g.search({"query": "patio", "city": "McAllen"})["total"], 1)
        self.assertEqual(g.search({"query": "patio", "city": "Pharr"})["total"], 0)
        result = g.search({"query": "patio"})["results"][0]
        self.assertNotIn("atmosphere", result)
        self.assertEqual((result["matches"], result["matchCount"]), ([], 0))

    def test_get_restaurant_returns_only_a_valid_note(self):
        g = self.guide(*self.records())
        self.assertEqual(g.get({"id": "chain-1"})["restaurant"]["atmosphere"],
                         {"note": NOTE["note"], "checked": "2026-12-09", "sources": NOTE["sources"]})
        for rid in ("chain-2", "bad-note"):
            self.assertNotIn("atmosphere", g.get({"id": rid})["restaurant"])
        self.assertIn("atmosphere", server.NOTES)


class FrontendTest(unittest.TestCase):
    def test_reload_link_stays_until_the_first_render(self):
        html = (SITE / "index.html").read_text()
        at = html.index('id="reload"')
        # A plain link to this same address, query included, that works with no script.
        self.assertIn('<a href="">', html[at : html.index("</p>", at)])
        js = (SITE / "app.js").read_text()
        start = js[js.index("async function start()") :]
        self.assertEqual(js.count('$("reload")?.remove()'), 1)
        self.assertLess(start.index("render();"), start.index('$("reload")?.remove()'))

    def test_no_unsafe_dom_or_offsite_assets(self):
        js = (SITE / "app.js").read_text()
        html = (SITE / "index.html").read_text()
        self.assertNotRegex(js, r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(")
        self.assertNotRegex(html, r"<script(?![^>]*src=\"/(?:list|app)\.js\")")
        self.assertNotRegex(html, r"(src|href)=\"(https?:)?//")
        self.assertNotRegex(html, r"style=\"")

    def test_prose_has_no_semicolons(self):
        html = (SITE / "index.html").read_text()
        text = re.sub(r"<svg.*?</svg>|<[^>]+>", " ", html, flags=re.S)
        self.assertNotIn(";", text)


if __name__ == "__main__":
    unittest.main()
