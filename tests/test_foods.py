"""Tests for site/foods.py, the food groups and kinds of the home page selector, and for
Guide.serving, which finds the restaurants of a dish kind and what names the dish at each. Run with
python3 -m unittest discover -s tests
They use a small fixture, not the published data.json.
"""

import importlib.util
import pathlib
import re
import unittest
from datetime import date

SITE = pathlib.Path(__file__).resolve().parent.parent / "site"
spec = importlib.util.spec_from_file_location("valley_server_foods", SITE / "server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)
foods, catalog = server.foods, server.catalog

ORIGIN = "https://guide.example"
PICK_ID = r"^[a-z0-9-]{1,40}$"  # the ids the page accepts in an address


def place(rid, name, cuisine, menu=(), **extra):
    record = {
        "id": rid,
        "name": name,
        "street": extra.pop("street", "100 Main St"),
        "city": "McAllen",
        "cuisine": cuisine,
        "checked": "2026-12-10",
        "activity": "recent",
        "serviceDate": "2026-12-01",
        "description": extra.pop("description", ""),
        "food": "",
        "hours": "",
        "price": 12,
        "priceBasis": "restaurant",
        "menu": [{"dish": dish, "price": 9} for dish in menu],
        "sources": [{"label": "Site", "url": "https://example.com/" + rid}],
    }
    record.update(extra)
    return record


def fried(rid, name, cuisine, *dishes):
    """A place whose checked menu states that each dish is fried."""
    menus = [{"source": "https://example.com/menu/" + rid, "checked": "2026-12-18", "channel": "restaurant",
              "items": [{"dish": dish, "price": 9, "methods": ["fried"]} for dish in dishes]}]
    return place(rid, name, cuisine, menus=menus)


RECORDS = [
    place("taq-1", "Taqueria Uno", "Taquería", ["Tacos de trompo"]),
    place("taq-2", "Taqueria Dos", "Taquería", ["Birria ramen"]),
    place("taq-3", "Taqueria Tres", "Tacos"),
    place("marisco", "Mariscos del Valle", "Mexican seafood", ["Shrimp cocktail"]),
    place("sushi", "Sushi Ko", "Japanese sushi", ["Tonkotsu ramen"]),
    place("chain-a", "Burger Barn North", "Burgers", ["Cheeseburger"], brand="Burger Barn"),
    place("chain-b", "Burger Barn South", "Burgers", ["Cheeseburger"], brand="Burger Barn"),
    place("taphouse", "Pho Street Taphouse", "Bar and grill", ["Loaded fries"], street="12 Pho St"),
    place("ethiopian", "Addis", "Ethiopian", ["Injera platter"]),
]


def build(records=RECORDS):
    guide = server.Guide({"restaurants": list(records)}, ORIGIN)
    rows = catalog.summary(guide, date(2026, 12, 17))["restaurants"]
    return guide, rows


class TableTest(unittest.TestCase):
    def setUp(self):
        self.cuisines = {name for name, _ in catalog.FACETS} | {catalog.OTHER}
        self.picks = [g.id for g in foods.GROUPS] + list(foods.KINDS)

    def test_pick_ids_are_unique_and_fit_an_address(self):
        self.assertEqual(len(self.picks), len(set(self.picks)))
        for pick in self.picks:
            self.assertRegex(pick, PICK_ID)

    def test_every_kind_sits_in_a_group(self):
        listed = [kind for g in foods.GROUPS for kind in g.kinds]
        self.assertEqual(set(listed), set(foods.KINDS))
        for g in foods.GROUPS:
            self.assertEqual(len(g.kinds), len(set(g.kinds)), g.id)

    def test_whole_group_rows_say_what_they_count(self):
        for g in foods.GROUPS:
            self.assertTrue(g.whole.startswith("Any "), g.id)
            if not g.broad:  # the union of its kinds, which must then all be dishes
                self.assertTrue(all(foods.KINDS[kind].dish for kind in g.kinds), g.id)
                self.assertIn("dish", g.whole)

    def test_kinds_are_defined_by_the_guides_own_words(self):
        for kid, kind in foods.KINDS.items():
            self.assertTrue(kind.cuisine or kind.search or kind.every, kid)
            self.assertLessEqual(set(kind.every), self.cuisines, kid)
            re.compile(kind.cuisine)
            self.assertEqual(kind.dish, bool(kind.search) and not kind.cuisine, kid)

    def test_every_broad_cuisine_has_a_group_and_a_pick(self):
        for g in foods.GROUPS:
            self.assertLessEqual(set(g.broad), self.cuisines, g.id)
        # Every location has at least one broad cuisine, so it sits in at least one group.
        self.assertEqual({broad for g in foods.GROUPS for broad in g.broad}, self.cuisines)
        self.assertEqual(set(foods.FACET_PICK), self.cuisines)
        self.assertLessEqual(set(foods.FACET_PICK.values()), set(self.picks))


class AssignTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tree, cls.picks, cls.proofs = foods.assign(*build())
        cls.groups = {g["id"]: g for g in cls.tree}

    def kinds(self, group):
        return {k["id"]: k for k in self.groups[group]["kinds"]}

    def test_tree_keeps_group_order_and_shape(self):
        self.assertEqual([g["id"] for g in self.tree], [g.id for g in foods.GROUPS])
        self.assertEqual(self.groups["mexican"]["whole"], "Any Mexican restaurant")
        self.assertEqual([g["id"] for g in self.tree if g["dishes"]], ["noodles"])
        for g in self.tree:
            self.assertEqual(set(g), {"id", "label", "whole", "dishes", "kinds"})
            for kind in g["kinds"]:
                self.assertEqual(set(kind), {"id", "label", "dish", "listed"})

    def test_kinds_with_no_restaurant_are_dropped(self):
        self.assertNotIn("korean", self.kinds("asian"))
        self.assertNotIn("korean", {pick for picks in self.picks.values() for pick in picks})

    def test_place_kinds_come_first_then_by_restaurants(self):
        mexican = list(self.kinds("mexican"))
        self.assertEqual(mexican[:2], ["taco-shops", "mexican-seafood"])  # three taco shops, one seafood place
        dish = [k["dish"] for k in self.groups["mexican"]["kinds"]]
        self.assertEqual(dish, sorted(dish))

    def test_small_kinds_stay_in_the_payload_unlisted(self):
        self.assertIs(self.kinds("mexican")["taco-shops"]["listed"], True)  # three restaurants
        self.assertIs(self.kinds("asian")["ramen"]["listed"], False)  # two restaurants
        self.assertEqual(foods.MIN_LISTED, 3)

    def test_a_brand_counts_once(self):
        # Two locations of one brand are one restaurant, so burger places stay below the listing bar.
        self.assertIs(self.kinds("american")["burger-places"]["listed"], False)
        self.assertIn("burger-places", self.picks["chain-a"])
        self.assertIn("burger-places", self.picks["chain-b"])

    def test_a_dish_kind_counts_any_kind_of_restaurant(self):
        self.assertEqual({rid for rid, picks in self.picks.items() if "ramen" in picks}, {"taq-2", "sushi"})
        # A taqueria with birria ramen joins Noodles through the dish, never Asian.
        self.assertIn("noodles", self.picks["taq-2"])
        self.assertNotIn("asian", self.picks["taq-2"])

    def test_a_kind_in_two_groups_has_one_membership(self):
        self.assertIn("mexican-seafood", self.kinds("mexican"))
        self.assertIn("mexican-seafood", self.kinds("seafood"))
        self.assertEqual(self.picks["marisco"].count("mexican-seafood"), 1)
        self.assertLessEqual({"mexican", "seafood", "mexican-seafood", "shrimp"}, set(self.picks["marisco"]))

    def test_every_location_sits_in_a_group(self):
        groups = set(self.groups)
        for rid, picks in self.picks.items():
            self.assertTrue(groups & set(picks), rid)
            self.assertEqual(picks, sorted(picks))
        self.assertEqual(self.picks["ethiopian"], ["more"])

    def test_a_dish_keeps_the_item_that_put_the_location_there(self):
        # One dish may be the reason for two kinds.
        item = {"from": "sample", "dish": "Birria ramen", "price": 9}
        self.assertEqual(self.proofs["taq-2"], {"ramen": item, "birria": item})
        self.assertEqual(self.proofs["marisco"]["shrimp"]["dish"], "Shrimp cocktail")
        for rid, proofs in self.proofs.items():
            self.assertTrue(proofs, rid)
            self.assertLessEqual(set(proofs), set(self.picks[rid]), rid)

    def test_a_cuisine_line_needs_no_proof(self):
        # A sushi bar is Japanese by its cuisine line, which the card already shows.
        self.assertIn("japanese", self.picks["sushi"])
        self.assertEqual(set(self.proofs["sushi"]), {"ramen"})
        self.assertNotIn("ethiopian", self.proofs)


class ServingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.guide, _ = build(RECORDS + [
            place("bakery", "Sweet Crumb", "Bakery", description="Known for tres leches and fresh pho on Fridays."),
            fried("wings", "Wing Stop", "Wings", "Fried Wings"),
            place("wings-sample", "Wing Shack", "Wings", ["Fried Wings"], description="Fried wings by the pound."),
            place("noted", "Saigon Corner", "Vietnamese", food="Pho with brisket"),
            place("both", "Corner Bar", "Bar and grill", ["Old ramen"], food="House ramen",
                  menus=[{"source": "https://example.com/menu/both", "checked": "2026-12-18", "channel": "pickup",
                          "items": [{"dish": "Spicy ramen", "price": 11}]}]),
        ])

    def test_menu_items_and_descriptions_count(self):
        self.assertEqual(set(self.guide.serving("ramen")), {"taq-2", "sushi", "both"})
        self.assertIn("bakery", self.guide.serving("pho"))

    def test_the_proof_is_the_strongest_thing_that_names_the_food(self):
        ramen, pho = self.guide.serving("ramen"), self.guide.serving("pho")
        # A checked item with a row on the place page comes before a sample and the dish line.
        self.assertEqual({k: v for k, v in ramen["both"].items() if k != "anchor"},
                         {"from": "menu", "dish": "Spicy ramen", "price": 11})
        self.assertRegex(ramen["both"]["anchor"], r"^dish-[0-9a-f]{16}$")
        self.assertEqual(ramen["taq-2"], {"from": "sample", "dish": "Birria ramen", "price": 9})
        self.assertEqual(pho["noted"], {"from": "note"})
        # A description names the food without anything to show for it.
        self.assertIsNone(pho["bakery"])

    def test_name_and_street_words_never_count(self):
        # The ordinary search reads "pho" in a name or a street as a place word. A dish kind must not.
        self.assertIs(self.guide.match("taphouse", server.Query("pho"))[0], True)
        self.assertNotIn("taphouse", self.guide.serving("pho"))

    def test_a_stated_method_needs_a_menu_item(self):
        self.assertEqual(set(self.guide.serving("fried wings")), {"wings"})


if __name__ == "__main__":
    unittest.main()
