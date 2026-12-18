"""Tests for site/catalog.py, the /api/guide summary. Run with
python3 -m unittest discover -s tests
Listed hours come from a stand-in for hours.week so these tests pin only the catalog.
"""

import math
import pathlib
import sys
import unittest
from datetime import date
from types import SimpleNamespace
from unittest import mock

SITE = pathlib.Path(__file__).resolve().parent.parent / "site"
if str(SITE) not in sys.path:
    sys.path.insert(0, str(SITE))

import catalog  # noqa: E402

KEYS = {"id", "name", "brand", "street", "city", "cuisine", "food", "price", "activity", "facets", "listed"}
THURSDAY = date(2026, 12, 17)


def fake_week(raw):
    if raw == "daily":
        return tuple("day %d" % i for i in range(7))
    if raw == "hedged":
        return ("unclear",) * 7
    if raw == "weekends":
        return ("Closed",) * 5 + ("noon–11 pm",) * 2
    return ("not listed",) * 7


def rec(rid, **fields):
    return {"id": rid, **fields}


def guide(*records, updated="2026-12-18"):
    return SimpleNamespace(ordered=list(records), updated=updated)


class BandTest(unittest.TestCase):
    def test_edges_use_unrounded_price(self):
        cases = [(0, 0), (9.99, 0), (10, 1), (14.6, 1), (15, 2), (24.99, 2), (25, 3), (180, 3)]
        for price, want in cases:
            self.assertEqual(catalog.band(price), want, price)

    def test_no_price(self):
        for value in (None, True, False, "12", -1, math.nan, math.inf):
            self.assertEqual(catalog.band(value), 4, value)


class FacetTest(unittest.TestCase):
    def test_groups_match_the_old_page(self):
        self.assertEqual(catalog.facets("Tex-Mex"), ["Mexican"])
        self.assertEqual(catalog.facets("Latin American"), ["Latin American and Caribbean"])
        self.assertEqual(catalog.facets("Café and bakery"), ["Cafes and bakeries"])
        self.assertEqual(catalog.facets("Seafood and Mexican"), ["Mexican", "Seafood"])
        self.assertEqual(catalog.facets("Sports bar, wings"), ["American", "Bars and brewpubs"])
        self.assertEqual(catalog.facets("Thai"), ["Asian"])

    def test_unmatched_is_other(self):
        for cuisine in ("", None, "Ethiopian"):
            self.assertEqual(catalog.facets(cuisine), ["Other"])


@mock.patch.object(catalog.hours, "week", fake_week)
class SummaryTest(unittest.TestCase):
    def test_shape_counts_and_median(self):
        g = guide(
            rec("a", name=" A ", price=0, food="Tacos", hours="daily", activity="recent"),
            rec("b", name="B", price=14.6, brand="Chain", activity="indirect"),
            rec("c", name="C", price=None, activity="bogus"),
            rec("d", name="D", price=30),
            rec("e", name="E", price=12, cuisine="Pho"),
        )
        s = catalog.summary(g, THURSDAY)
        self.assertEqual(set(s), {"updated", "today", "limits", "bands", "median", "restaurants"})
        self.assertEqual((s["updated"], s["today"]), ("2026-12-18", "2026-12-17"))
        self.assertEqual(s["limits"], [10, 15, 25])  # the page draws its price tiers from these
        self.assertEqual(s["bands"], [1, 2, 0, 1, 1])
        self.assertAlmostEqual(s["median"], 13.3)
        for it in s["restaurants"]:
            self.assertEqual(set(it), KEYS)
            self.assertTrue(it["facets"])
        a, b, c = (next(it for it in s["restaurants"] if it["id"] == i) for i in "abc")
        self.assertEqual((a["name"], a["price"], a["listed"]), ("A", 0, "day 3"))
        self.assertEqual((b["brand"], c["brand"], c["street"]), ("Chain", "", ""))
        self.assertEqual((c["activity"], c["price"], c["listed"]), ("unknown", None, "not listed"))

    def test_no_prices(self):
        s = catalog.summary(guide(rec("a"), updated=None), THURSDAY)
        self.assertEqual((s["bands"], s["median"], s["updated"]), ([0, 0, 0, 0, 1], None, None))

    def test_complete_places_first_then_guide_order(self):
        g = guide(
            rec("no-food", price=9, hours="daily"),
            rec("hedged", price=9, food="x", hours="hedged"),
            rec("full-1", price=9, food="x", hours="daily"),
            rec("no-price", food="x", hours="daily"),
            rec("closed-today", price=9, food="x", hours="weekends"),
            rec("full-2", price=0, food="x", hours="daily"),
        )
        ids = [it["id"] for it in catalog.summary(g, THURSDAY)["restaurants"]]
        self.assertEqual(ids, ["full-1", "closed-today", "full-2", "no-food", "hedged", "no-price"])

    def test_listed_follows_the_day(self):
        g = guide(rec("w", hours="weekends"))
        self.assertEqual(catalog.summary(g, THURSDAY)["restaurants"][0]["listed"], "Closed")
        sunday = catalog.summary(g, date(2026, 12, 20))
        self.assertEqual((sunday["today"], sunday["restaurants"][0]["listed"]), ("2026-12-20", "noon–11 pm"))


if __name__ == "__main__":
    unittest.main()
