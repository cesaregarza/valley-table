"""Tests for site/place.py, the server-rendered place page. Run with
python3 -m unittest discover -s tests
They use a small fixture and fixed stand-ins for hours.week and catalog.band.
"""

import hashlib
import pathlib
import sys
import types
import unittest
from html.parser import HTMLParser
from unittest import mock
from urllib.parse import quote

SITE = pathlib.Path(__file__).resolve().parent.parent / "site"
sys.path.insert(0, str(SITE))

# The real modules are owned elsewhere. Stand-ins keep these tests about rendering only.
for _name in ("hours", "catalog"):
    try:
        __import__(_name)
    except ImportError:
        sys.modules[_name] = types.ModuleType(_name)

import place  # noqa: E402


def fake_band(price):
    return 0 if price < 10 else 1 if price < 15 else 2 if price < 25 else 3


TIMES = ["Closed", "9 am–9 pm", "9 am–9 pm", "9 am–9 pm", "9 am–10 pm", "9 am–10 pm", "10 am–4 pm"]


def fake_week(raw):
    if "unclear" in raw:
        return ["unclear"] * 7
    if raw == "every day":
        return list(TIMES)
    return ["not listed"] * 7


class Guide:
    def __init__(self, records):
        self.public_url = "https://guide.example"
        self.by_id = {r["id"]: r for r in records}

    def page_url(self, rid):
        return "%s/place/%s" % (self.public_url, quote(rid, safe=""))


def record(rid, name, city="Edinburg", **extra):
    r = {
        "id": rid,
        "name": name,
        "street": extra.pop("street", "100 Test St"),
        "city": city,
        "cuisine": extra.pop("cuisine", "Mexican"),
        "food": extra.pop("food", "Test plate"),
        "description": extra.pop("description", "A test note."),
        "hours": extra.pop("hours", "every day"),
        "price": extra.pop("price", 12.4),
        "priceBasis": extra.pop("priceBasis", "restaurant"),
        "menu": extra.pop("menu", []),
        "activity": extra.pop("activity", "recent"),
        "serviceDate": extra.pop("serviceDate", "2026-12-02"),
        "checked": extra.pop("checked", "2026-12-20"),
        "sources": extra.pop("sources", []),
    }
    r.update(extra)
    return r


def summary(records, facets=None, listed=None):
    facets = facets or {}
    listed = listed or {}
    return {
        "updated": "2027-01-06",
        "today": "2027-01-06",  # a Wednesday
        "bands": [3, 8, 5, 1, 4],
        "median": 11.25,
        "restaurants": [
            {
                "id": r["id"], "name": r["name"], "brand": r.get("brand", ""), "street": r["street"],
                "city": r["city"], "cuisine": r["cuisine"], "food": r["food"], "price": r["price"],
                "activity": r["activity"], "facets": facets.get(r["id"], ["Mexican"]),
                "listed": listed.get(r["id"], "9 am–9 pm"),
            }
            for r in records
        ],
    }


class Parsed(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tags, self.attrs, self.hrefs, self.ids, self.links = [], [], [], [], []
        self.open = []  # tags currently open, for telling whether an element sits in a details box
        self.in_details = []  # ids found inside a details box
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        a = dict(attrs)
        for k, v in attrs:
            self.attrs.append(k)
            if k == "href":
                self.hrefs.append(v)
        if "id" in a:
            self.ids.append(a["id"])
            if "details" in self.open:
                self.in_details.append(a["id"])
        if tag == "a":
            self.links.append(a)
        if tag not in ("meta", "link", "br", "img", "input"):
            self.open.append(tag)

    def handle_endtag(self, tag):
        if tag in self.open:
            del self.open[len(self.open) - 1 - self.open[::-1].index(tag):]


class PlaceTest(unittest.TestCase):
    def setUp(self):
        patches = [mock.patch.object(place.hours, "week", fake_week, create=True),
                   mock.patch.object(place.catalog, "band", fake_band, create=True)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def page(self, records, rid, **kw):
        return place.render(Guide(records), rid, summary(records, **kw))

    def test_page_shell(self):
        recs = [record("a", "Alpha Grill")]
        html = self.page(recs, "a")
        self.assertTrue(html.startswith("<!doctype html>"))
        self.assertIn("<title>Alpha Grill, Edinburg · Valley Table</title>", html)
        self.assertIn('<link rel="canonical" href="https://guide.example/place/a">', html)
        self.assertLess(html.index('href="/base.css"'), html.index('href="/place.css"'))
        self.assertIn('href="/favicon.svg"', html)
        # Links back to the list search for the town and pick the food group of the place.
        self.assertIn('<a class="crumb" href="/?q=Edinburg">Edinburg</a>', html)
        self.assertIn('href="/?q=Edinburg&amp;food=mexican"', html)
        self.assertIn('href="/#about"', html)
        self.assertIn('href="/#agents"', html)
        self.assertIn("Powered by Baton", html)
        self.assertNotIn(";", html.split("<body>", 1)[1].replace("&amp;", "").replace("&lt;", "")
                         .replace("&gt;", "").replace("&quot;", "").replace("&#x27;", ""))

    def test_no_inline_style_script_or_handlers(self):
        recs = [record("a", "Alpha Grill", activity="unknown", hours="unclear text"), record("b", "Beta")]
        parsed = Parsed(self.page(recs, "a"))
        self.assertNotIn("script", parsed.tags)
        self.assertNotIn("style", parsed.tags)
        self.assertNotIn("style", parsed.attrs)
        self.assertFalse([a for a in parsed.attrs if a.startswith("on")])
        for href in parsed.hrefs:
            self.assertTrue(href == "#main" or href.startswith("/") or href.startswith("https://"), href)

    def test_escapes_data(self):
        evil = '<script>alert("x")</script>'
        recs = [record("a<b>", evil, description=evil, food=evil, hours="unclear " + evil,
                       menu=[{"dish": evil, "price": 3}])]
        html = self.page(recs, "a<b>")
        self.assertNotIn("<script", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn('href="https://guide.example/place/a%3Cb%3E"', html)

    def test_unsafe_urls_dropped(self):
        bad = ["javascript:alert(1)", "http://plain.example/x", "https://user:pw@evil.example/",
               "data:text/html,hi", "https://sp ace.example/", "//evil.example/"]
        recs = [record("a", "Alpha", sources=[{"label": "Menu prices", "url": u} for u in bad]
                       + [{"label": "Service evidence", "url": "https://news.example/story"}])]
        html = self.page(recs, "a")
        for u in bad:
            self.assertNotIn(u.split(":", 1)[-1].lstrip("/"), html)
        self.assertIn('href="https://news.example/story"', html)

    def test_prices_round_and_keep_cents(self):
        recs = [record("a", "Alpha", price=14.5, menu=[{"dish": "Plate", "price": 13}, {"dish": "Soup", "price": None}])]
        html = self.page(recs, "a")
        self.assertIn('<p class="est-fig">$15</p>', html)
        self.assertIn("<td>$13.00</td>", html)
        self.assertIn('<span class="none">not listed</span>', html)
        self.assertIn("8 of the 17 places with a price fall in the $10–15 range. Guide median $11.25.", html)
        self.assertIn('class="bar bar-on p100"', html)
        self.assertIn("Estimated from the restaurant&#x27;s own prices.", html)

    def test_no_price(self):
        html = self.page([record("a", "Alpha", price=None, priceBasis="none")], "a")
        self.assertIn('<p class="est-none">no price</p>', html)
        self.assertNotIn("est-fig", html)

    def test_hours_states(self):
        html = self.page([record("a", "Alpha")], "a")
        self.assertIn("Today, 9 am–9 pm", html)
        self.assertIn('<tr class="is-today"><th scope="row">Tuesday to Thursday</th><td>9 am–9 pm</td></tr>', html)
        self.assertIn("<th scope=\"row\">Friday and Saturday</th><td>9 am–10 pm</td>", html)
        self.assertIn("<td>closed</td>", html)
        self.assertNotIn("open now", html.lower())

        html = self.page([record("a", "Alpha", hours="unclear, sources vary")], "a")
        self.assertIn('<p class="hours-big">Unclear</p>', html)
        self.assertIn('<p class="hours-raw">unclear, sources vary</p>', html)
        self.assertIn("Shown as listed. Call to confirm.", html)

        html = self.page([record("a", "Alpha", hours="")], "a")
        self.assertIn('<p class="hours-big hours-none">not listed</p>', html)
        self.assertNotIn('class="week"', html)

    def test_notes_and_evidence(self):
        html = self.page([record("a", "Alpha")], "a")
        self.assertIn("Last sign of service Dec 2, 2026", html)
        self.assertIn("Last checked Dec 20, 2026", html)
        self.assertNotIn("note-quiet", html)

        html = self.page([record("a", "Alpha", serviceDate="2026-10")], "a")
        self.assertIn("Last sign of service Oct 2026", html)

        html = self.page([record("a", "Alpha", activity="indirect")], "a")
        self.assertIn("Not recently confirmed", html)
        self.assertNotIn("Last sign of service", html)

        html = self.page([record("a", "Alpha", activity="unknown", serviceDate=None)], "a")
        self.assertIn('class="note-warn"', html)
        self.assertIn("Nothing recent shows whether it is operating. Call before you go.", html)

    def test_checked_menus(self):
        items = [{"dish": "Dish %d" % i, "price": 5 + i, "methods": ["fried", "bogus", "grilled"]} for i in range(15)]
        recs = [record("a", "Alpha", menus=[
            {"source": "https://alpha.example/menu", "channel": "restaurant", "checked": "2026-12-18", "items": items},
            {"source": "http://insecure.example/menu", "channel": "pickup", "items": items},
        ], menu=[{"dish": "Dish 1", "price": 6}, {"dish": "Old plate", "price": 9.5}])]
        html = self.page(recs, "a")
        self.assertIn("15 items from 1 checked source.", html)
        self.assertIn("Restaurant menu · Checked Dec 18, 2026", html)
        self.assertIn('<span class="tag">Fried</span><span class="tag">Grilled</span>', html)
        self.assertNotIn("Bogus", html)
        # A checked list never folds, so every row is in the page without a script.
        self.assertNotIn("<details", html)
        self.assertEqual(html.count('<tr id="dish-'), 15)
        self.assertIn("Dish 14", html)
        self.assertNotIn("insecure.example", html)
        # The sample already in a checked list is not repeated.
        self.assertEqual(html.count('<th scope="row">Dish 1 <'), 1)
        self.assertNotIn('<th scope="row">Dish 1</th>', html)
        self.assertIn("Old plate", html)

    def test_item_anchor_format(self):
        def expected(source, channel, dish):
            return "dish-" + hashlib.sha256((source + "\n" + channel + "\n" + dish).encode("utf-8")).hexdigest()[:16]

        src = "https://alpha.example/menu"
        self.assertEqual(place.item_anchor(src, "restaurant", "  Café plate "), expected(src, "restaurant", "Café plate"))
        self.assertEqual(place.item_anchor(src, None, "Taco"), expected(src, "", "Taco"))
        self.assertNotEqual(place.item_anchor(src, "pickup", "Taco"), place.item_anchor(src, "delivery", "Taco"))
        self.assertRegex(place.item_anchor(src, None, "Taco"), r"^dish-[0-9a-f]{16}$")

    def test_deep_anchors_on_every_checked_row(self):
        src_a, src_b = "https://alpha.example/menu", "https://order.example/alpha?x=1&y=2"
        items = [{"dish": "Dish %d" % i, "price": 5 + i} for i in range(20)]
        recs = [record("a", "Alpha", menus=[
            {"source": src_a, "channel": "restaurant", "checked": "2026-12-18", "items": items},
            {"source": src_b, "channel": "delivery", "checked": "2026-12-10",
             "items": [{"dish": "Dish 3", "price": 9}, {"dish": "Dish 3", "price": 9}, {"dish": "Flan"}]},
            {"source": src_a, "channel": "listing", "items": [{"dish": "Dish 3", "price": 8}]},
        ], menu=[{"dish": "Old plate %d" % i, "price": 4} for i in range(14)])]
        html = self.page(recs, "a")
        parsed = Parsed(html)
        anchors = [i for i in parsed.ids if i.startswith("dish-")]
        # Unique ids, one per distinct source, channel and dish, and none folded away.
        self.assertEqual(len(anchors), len(set(anchors)))
        self.assertEqual(len(anchors), 20 + 2 + 1)
        self.assertFalse([i for i in parsed.in_details if i.startswith("dish-")])
        for i in range(20):
            self.assertIn('<tr id="%s">' % place.item_anchor(src_a, "restaurant", "Dish %d" % i), html)
        self.assertIn('<tr id="%s">' % place.item_anchor(src_b, "delivery", "Dish 3"), html)
        self.assertIn('<tr id="%s">' % place.item_anchor(src_a, "listing", "Dish 3"), html)
        # The repeated row stays visible without a second copy of the id.
        self.assertEqual(html.count("<th scope=\"row\">Dish 3<span"), 4)
        self.assertIn('id="h-menus"', html)
        self.assertIn('<a class="jump" href="#h-menus">See 24 checked menu items</a>', html)
        self.assertLess(html.index('class="jump"'), html.index('id="h-price"'))
        # Each landed row names its source, channel and date.
        self.assertIn('<span class="row-meta" aria-hidden="true">order.example · Delivery app · Checked Dec 10, 2026</span>',
                      html)
        self.assertIn('<span class="row-meta" aria-hidden="true">alpha.example · Public listing</span>', html)
        self.assertIn("<td>$9.00</td>", html)
        self.assertIn('<td><span class="none">not listed</span></td>', html)

    def test_checked_rows_link_to_their_source(self):
        src = "https://order.example/alpha?x=1&y=2"
        recs = [record("a", "Alpha", menus=[
            {"source": src, "channel": "pickup", "checked": "2026-12-18", "items": [{"dish": "Taco <b>", "price": 3}]},
            {"source": "javascript:alert(1)", "channel": "pickup", "items": [{"dish": "Bad", "price": 1}]},
        ])]
        html = self.page(recs, "a")
        parsed = Parsed(html)
        rows = [a for a in parsed.links if a.get("href") == src and "class" not in a]
        # One link from the group heading and one from the row.
        self.assertEqual(len(rows), 2)
        for a in rows:
            self.assertEqual(a.get("rel"), "noopener noreferrer")
        self.assertIn('<td class="src"><a href="https://order.example/alpha?x=1&amp;y=2" rel="noopener noreferrer">Source'
                      '<span class="vh"> for Taco &lt;b&gt;: order.example · Pickup menu · Checked Dec 18, 2026</span></a></td>',
                      html)
        self.assertNotIn("javascript", html)
        self.assertNotIn(">Bad<", html)
        self.assertEqual(sum(1 for i in parsed.ids if i.startswith("dish-")), 1)
        for a in parsed.links:
            if a.get("href", "").startswith("https://"):
                self.assertEqual(a.get("rel"), "noopener noreferrer", a)

    def test_samples_stay_separate_and_unanchored(self):
        recs = [record("a", "Alpha", menu=[{"dish": "Old plate %d" % i, "price": 4} for i in range(14)])]
        html = self.page(recs, "a")
        parsed = Parsed(html)
        self.assertFalse([i for i in parsed.ids if i.startswith("dish-")])
        self.assertNotIn('class="jump"', html)
        self.assertNotIn('id="h-menus"', html)
        self.assertNotIn('class="src"', html)
        self.assertNotIn("row-meta", html)
        # Samples keep their own heading, note and fold.
        self.assertIn("<span>Sample menu item</span>", html)
        self.assertIn("Single items before tax. Prices change.", html)
        self.assertIn("<summary>Show 4 more items</summary>", html)

        recs = [record("a", "Alpha", menus=[{"source": "https://alpha.example/menu", "channel": "restaurant",
                                             "items": [{"dish": "New plate", "price": 7}]}],
                       menu=[{"dish": "Old plate", "price": 4}])]
        html = self.page(recs, "a")
        samples = html.split('id="h-price"', 1)[1].split('id="h-menus"', 1)[0]
        self.assertIn("Old plate", samples)
        self.assertNotIn("dish-", samples)
        self.assertNotIn("New plate", samples)
        self.assertIn("from earlier checks with no source date", samples)

    def test_website_only_for_own_site(self):
        own = record("a", "Alpha", menus=[{"source": "https://alpha.example/menu", "channel": "restaurant", "items": []}],
                     sources=[{"label": "Restaurant details", "url": "https://alpha.example/about"}])
        html = self.page([own], "a")
        self.assertIn('<a class="btn" href="https://alpha.example/menu" rel="noopener noreferrer">Menu</a>', html)
        self.assertIn('>Website</a>', html)

        shared = [
            record("a", "Alpha", menus=[{"source": "https://orders.example/r/alpha", "channel": "restaurant", "items": []}],
                   sources=[{"label": "Restaurant details", "url": "https://orders.example/r/alpha/info"}]),
            record("b", "Beta", sources=[{"label": "Menu prices", "url": "https://orders.example/r/beta"}]),
        ]
        html = self.page(shared, "a")
        self.assertIn(">Menu on orders.example</a>", html)
        self.assertNotIn(">Website</a>", html)

        listed = record("a", "Alpha", sources=[{"label": "Menu prices", "url": "https://www.yelp.com/menu/alpha"}])
        html = self.page([listed], "a")
        self.assertIn(">Menu on yelp.com</a>", html)
        self.assertNotIn(">Website</a>", html)

    def test_brand_locations_and_sibling_menu(self):
        recs = [
            record("a1", "Chain", brand="Chain", street="1 First St"),
            record("a2", "Chain", brand="Chain", street="2 Second St", city="Pharr",
                   menus=[{"source": "https://chain.example/menu", "channel": "restaurant",
                           "items": [{"dish": "Combo", "price": 9}]}]),
            record("o1", "Other One"), record("o2", "Other Two"), record("o3", "Other Three"),
        ]
        html = self.page(recs, "a1")
        self.assertIn("2 locations of Chain", html)
        self.assertIn('<span class="loc-name" aria-current="page">1 First St, Edinburg</span>', html)
        self.assertIn('<a class="loc-name" href="/place/a2">2 Second St, Pharr</a>', html)
        self.assertIn("No menu has been checked at this address.", html)
        self.assertIn('<a href="/place/a2">See 1 checked menu item from the 2 Second St, Pharr location</a>', html)
        self.assertNotIn("Combo", html)
        self.assertIn("<title>Chain, 1 First St, Edinburg · Valley Table</title>", html)
        more = html.split('id="h-more"', 1)[1]
        self.assertNotIn("/place/a2", more)
        self.assertIn("More Mexican places in Edinburg", more)
        self.assertEqual(more.count('class="card"'), 3)

    def test_related_fallback_heading(self):
        recs = [record("a", "Alpha"), record("b", "Beta"), record("c", "Gamma", cuisine="Pizza")]
        html = self.page(recs, "a", facets={"c": ["Pizza and Italian"]},
                         listed={"b": "unclear", "c": "Closed"})
        more = html.split('id="h-more"', 1)[1]
        self.assertIn("More places in Edinburg", more)
        self.assertIn("Unclear, see page", more)
        self.assertIn("Listed closed today", more)
        self.assertIn("All Mexican places in Edinburg", more)

    def test_unknown_id(self):
        with self.assertRaises(KeyError):
            self.page([record("a", "Alpha")], "missing")


NOTE = {"note": "Diners mention a shaded patio and live music on weekends.", "checked": "2026-12-09",
        "sources": ["https://reviews.example/alpha", "https://www.talk.example/t/alpha"]}


class AtmosphereTest(unittest.TestCase):
    setUp = PlaceTest.setUp
    page = PlaceTest.page

    def bad(self, **change):
        return {**NOTE, **change}

    def test_valid_note_is_copied_clean(self):
        a = place.atmosphere(record("a", "Alpha", atmosphere={**NOTE, "author": "Someone", "note": "  Diners   mention a patio. "}))
        self.assertEqual(a, {"note": "Diners mention a patio.", "checked": "2026-12-09", "sources": NOTE["sources"]})
        self.assertEqual(place.atmosphere(record("a", "Alpha", atmosphere=self.bad(sources=NOTE["sources"][:1])))["sources"],
                         NOTE["sources"][:1])

    def test_malformed_notes_are_dropped(self):
        cases = [
            None, "a patio", [NOTE], {}, self.bad(note=None), self.bad(note=7), self.bad(note="Patio."),
            self.bad(note="x" * 300), self.bad(note="Quiet room‮ with patio"), self.bad(note="Quiet​ room patio"),
            self.bad(note="Quiet room\x00 patio"), self.bad(checked="2026-12"), self.bad(checked="2026-02-30"),
            self.bad(checked=20261209), self.bad(checked=" 2026-12-09"), self.bad(sources=[]), self.bad(sources=None),
            self.bad(sources="https://reviews.example/alpha"),
            self.bad(sources=NOTE["sources"] + ["https://third.example/"]),
            self.bad(sources=[NOTE["sources"][0], NOTE["sources"][0]]),
            self.bad(sources=[NOTE["sources"][0], "javascript:alert(1)"]),
            self.bad(sources=["http://reviews.example/alpha"]), self.bad(sources=["https://u:p@reviews.example/"]),
            self.bad(sources=["https://reviews.example/a b"]), self.bad(sources=["//reviews.example/a"]),
            self.bad(sources=["https://reviews.example/" + "a" * 600]), self.bad(sources=[{"url": NOTE["sources"][0]}]),
            self.bad(checked="2026-12-09\n"), self.bad(checked="٢٠٢٦-12-09"),
            self.bad(note="Quiet room\nwith patio"), self.bad(note="Quiet room with patio"),
            self.bad(sources=["https://reviews.example/‮ab"]),
            self.bad(sources=["https://reviews.example/a", "https://Reviews.example/a#top"]),
            self.bad(sources=["https://reviews.example", "https://reviews.example/"]),
            self.bad(sources=["https://reviews.example", "https://www.reviews.example/"]),
            self.bad(sources=["https://reviews.example?a=1", "https://reviews.example/?a=1"]),
            self.bad(sources=["https://www./reviews"]), self.bad(sources=["https://reviews..example/123"]),
            self.bad(sources=["https://localhost/reviews"]), self.bad(sources=["https://reviews.localhost/1"]),
            self.bad(sources=["https://reviews.local/1"]), self.bad(sources=["https://router.home.arpa/1"]),
            self.bad(sources=["https://127.0.0.1/reviews"]), self.bad(sources=["https://[::1]/reviews"]),
            self.bad(sources=["https://reviews.example./1"]), self.bad(sources=["https://-reviews.example/1"]),
            self.bad(sources=["https://re_views.example/1"]), self.bad(sources=["https://reviews/1"]),
            self.bad(sources=["https://%72eviews.example/1"]),
        ]
        for a in cases:
            with self.subTest(a=a):
                r = record("a", "Alpha", atmosphere=a)
                self.assertIsNone(place.atmosphere(r))
                html = self.page([r], "a")
                self.assertNotIn("s-diners", html)
                self.assertNotIn("From diners", html)

    def test_public_hosts_are_kept(self):
        for url in ("https://reviews.example", "https://talk.example/t/1", "https://www.reviews.example/a",
                    "https://xn--caf-dma.example/a", "https://a-b.reviews.example:8443/a"):
            with self.subTest(url=url):
                self.assertEqual(place.atmosphere(record("a", "Alpha", atmosphere=self.bad(sources=[url])))["sources"], [url])

    def test_block_renders_before_price_with_safe_links(self):
        html = self.page([record("a", "Alpha", atmosphere=NOTE)], "a")
        block = html.split('<section class="sec s-diners"', 1)[1].split("</section>", 1)[0]
        self.assertLess(html.index("s-diners"), html.index("s-price"))
        self.assertIn('<h2 class="label" id="h-diners">From diners</h2>', block)
        self.assertIn('<p class="diners-note">Diners mention a shaded patio and live music on weekends.</p>', block)
        self.assertIn("checked Dec 9, 2026. Your visit may differ.", block)
        self.assertIn('<a href="https://reviews.example/alpha" rel="noopener noreferrer">Reports on reviews.example</a>', block)
        self.assertIn('<a href="https://www.talk.example/t/alpha" rel="noopener noreferrer">Reports on talk.example</a>', block)

    def test_same_host_links_get_distinct_names(self):
        a = self.bad(sources=["https://reviews.example/1", "https://reviews.example/2"])
        html = self.page([record("a", "Alpha", atmosphere=a)], "a")
        self.assertIn(">Reports on reviews.example, page 1</a>", html)
        self.assertIn(">Reports on reviews.example, page 2</a>", html)

    def test_note_is_escaped(self):
        evil = '<script>alert("x")</script> loud room'
        html = self.page([record("a", "Alpha", atmosphere=self.bad(note=evil))], "a")
        self.assertNotIn("<script", html)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt; loud room", html)

    def test_note_links_never_become_buttons_or_website(self):
        menus = [{"source": "https://alpha.example/menu", "channel": "restaurant", "items": []}]
        plain = record("a", "Alpha", menus=menus)
        noted = record("a", "Alpha", menus=menus, atmosphere=self.bad(sources=["https://alpha.example/reviews"]))
        actions = [self.page([r], "a").split('<div class="actions">', 1)[1].split("</div>", 1)[0] for r in (plain, noted)]
        self.assertEqual(actions[0], actions[1])
        self.assertNotIn(">Website</a>", actions[1])
        self.assertNotIn("alpha.example/reviews", actions[1])

    def test_only_this_location_shows_its_note(self):
        recs = [record("a1", "Chain", brand="Chain", street="1 First St", atmosphere=NOTE),
                record("a2", "Chain", brand="Chain", street="2 Second St")]
        self.assertIn("From diners", self.page(recs, "a1"))
        other = self.page(recs, "a2")
        self.assertNotIn("From diners", other)
        self.assertNotIn("reviews.example", other)
        self.assertNotIn("patio", other)


if __name__ == "__main__":
    unittest.main()
