"""Tests for site/discovery.py. Run with
python3 -m unittest discover -s tests
They use a small fixture and a stand-in for semantic.Embeddings. Nothing calls out.
"""

import hashlib
import importlib.util
import pathlib
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

SITE = pathlib.Path(__file__).resolve().parent.parent / "site"
sys.path.insert(0, str(SITE))
spec = importlib.util.spec_from_file_location("discovery_server", SITE / "server.py")
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)

import discovery  # noqa: E402
import semantic  # noqa: E402


def rec(rid, name, groups=(), brand="", city="McAllen", sample=()):
    return {
        "id": rid, "name": name, "brand": brand, "street": "1 %s St" % rid, "city": city,
        "cuisine": "American", "description": "", "food": "", "hours": "", "activity": "recent",
        "serviceDate": "2026-12-01", "checked": "2026-12-10", "price": 12, "priceBasis": "restaurant",
        "sources": [], "menu": [{"dish": d, "price": p} for d, p in sample],
        "menus": [
            {"source": src, "channel": ch, "checked": "2026-12-01",
             "items": [{"dish": d, "price": p, "methods": list(m)} for d, p, m in items]}
            for src, ch, items in groups
        ],
    }


RECORDS = [
    rec("wing-a", "Wing Co", brand="Wing Co", groups=[
        ("https://wingco.example/menu", "restaurant", [
            ("Steamed Wings", None, ["steamed"]), ("Fried Wings", 9, ["fried"]),
            ("Side of Steamed Rice", 3, ["steamed"]), ("Smoked & Fried Wings", 12, ["smoked", "fried"])]),
        ("https://delivery.example/wingco", "delivery", [("Steamed Shrimp", 15, ["steamed"])]),
    ]),
    rec("wing-b", "Wing Co", brand="Wing Co", city="Pharr", groups=[
        ("https://wingco.example/pharr", "restaurant", [("Steamed Wings", 10, ["steamed"])])]),
    rec("sea", "Gulf Shack", groups=[("https://gulf.example/menu", "restaurant", [
        ("Steamed Shrimp", 14, ["steamed"]), ("Coctel de Camaron", 13, []), ("Fish Tacos", 11, ["fried"])])]),
    rec("kitchen", "Home Kitchen", groups=[("https://home.example/menu", "pickup", [
        ("Chicken Pot Pie", 11, []), ("Caldo de Res", 10, []), ("Crab Cake", 9, []),
        ("Kids Mac & Cheese", 5, [])])]),
    rec("diner", "Corner Diner", groups=[("https://diner.example/menu", "restaurant", [
        ("Mac & Cheese", 8, []), ("Pancakes", 7, []), ("Tres Leches", 5, [])])]),
    rec("sweets", "Sweet Spot", sample=[("Flan", 3)], groups=[("https://sweet.example/menu", "listing", [
        ("Chocolate Cake", None, []), ("Churros", 4, [])])]),
    rec("slice", "Slice House", groups=[("https://slice.example/menu", "restaurant", [
        ("Large Pizza", 18, []), ("Nachos Supreme", 11, []), ("Ribeye", 28, []),
        ("Fried Cheese Sticks", 8, ["fried"]), ("Lemon Pepper Wings", 12, ["fried"])])]),
    rec("pho", "Pho Corner", groups=[("https://pho.example/menu", "restaurant", [
        ("Pho Tai", 12, []), ("Wonton Soup", 9, []), ("French Onion Soup", 8, []),
        ("Honey Garlic Wings", 13, ["fried"])])]),
    rec("fry", "Fry Shack", groups=[("https://fry.example/menu", "restaurant", [
        ("Fried Cheesecake", 7, ["fried"]), ("Onion Rings", 5, ["fried"]), ("Platanos Fritos", 6, ["fried"]),
        ("Peach Cobbler", 6, [])])]),
    rec("bar", "Agave Bar", groups=[("https://agave.example/menu", "restaurant", [
        ("Lemon Iced Tea", 3, []), ("Horchata", 4, [])])]),
]
BY_ID = {r["id"]: r for r in RECORDS}
BRAND = {r["id"]: r["brand"] or r["id"] for r in RECORDS}


class FakeEmbeddings:
    """Scores come from a table keyed by item text. Records every query it is sent."""

    def __init__(self, root, texts):
        self._key = "fixture only"
        self.texts = list(texts)
        self.available = True
        self.table = {}
        self.error = None
        self.reply = None
        self.calls = []
        self.positions = []

    def nearest(self, query, positions):
        self.calls.append(query)
        self.positions.append(positions)
        if self.error is not None:
            raise self.error
        if self.reply is not None:
            return self.reply
        return [self.table.get(self.texts[i], 0.0) for i in positions]


class Broken:
    def __init__(self, root, texts):
        raise OSError("no index")


def explorer(factory=FakeEmbeddings, records=RECORDS):
    guide = server.Guide({"restaurants": records}, "https://guide.example")
    with mock.patch.object(discovery.semantic, "Embeddings", factory):
        return discovery.Explorer(guide, "/nonexistent")


def dishes(elements):
    return [e["item"]["dish"] for e in elements]


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.ex = explorer()
        self.fake = self.ex.embeddings

    def assert_real(self, out):
        """Every element is a checked item of its own place, with its own group's source, once per brand."""
        elements = out["direct"] + out["related"]
        for e in elements:
            it = e["item"]
            groups = BY_ID[e["id"]]["menus"]
            self.assertTrue(any(
                g["source"] == it["source"] and g["channel"] == it["channel"] and g["checked"] == it["checked"]
                and any(x["dish"] == it["dish"] and x["price"] == it["price"] and x["methods"] == it["methods"]
                        for x in g["items"])
                for g in groups), e)
            self.assertEqual(it["kind"], "menu")
            key = "%s\n%s\n%s" % (it["source"], it["channel"] or "", it["dish"].strip())
            self.assertEqual(it["anchor"], "dish-" + hashlib.sha256(key.encode()).hexdigest()[:16])
            self.assertNotIn("Flan", it["dish"])
        brands = [BRAND[e["id"]] for e in elements]
        self.assertEqual(len(brands), len(set(brands)))
        self.assertLessEqual(len(out["direct"]), discovery.MAX_RESULTS)
        self.assertLessEqual(len(out["related"]), discovery.MAX_RESULTS)

    def test_corpus_is_checked_titles_and_methods_in_order(self):
        texts = discovery.corpus(self.ex.guide)
        self.assertEqual(self.fake.texts, texts)
        self.assertEqual(len(texts), sum(len(g["items"]) for r in RECORDS for g in r["menus"]))
        self.assertEqual(texts.count("Steamed Wings (steamed)"), 2)
        self.assertIn("Smoked & Fried Wings (smoked, fried)", texts)
        self.assertIn("Chicken Pot Pie", texts)
        self.assertNotIn("Flan", texts)
        self.assertFalse(any("Wing Co" in t or "McAllen" in t for t in texts))

    def test_exact_matches_first_and_priced_location_wins(self):
        out = self.ex.explore(query="steamed wings")
        self.assertEqual([(e["id"], e["item"]["dish"], e["item"]["price"]) for e in out["direct"]],
                         [("wing-b", "Steamed Wings", 10)])
        self.assert_real(out)

    def test_method_filter_comes_before_ranking(self):
        self.fake.table = {"Steamed Shrimp (steamed)": 0.99, "Side of Steamed Rice (steamed)": 0.98,
                           "Fried Wings (fried)": 0.97}
        out = self.ex.explore(query="steamed wings")
        self.assertEqual((out["related"], out["status"], self.fake.calls), ([], "local", []))
        out = self.ex.explore(query="something steamed")
        self.assertEqual(out["status"], "ok")
        self.assertEqual(self.fake.positions, [[i for i, t in enumerate(self.fake.texts)
                                                if t in ("Steamed Wings (steamed)", "Steamed Shrimp (steamed)")]])
        self.assertEqual(dishes(out["related"]), ["Steamed Shrimp", "Steamed Shrimp"])
        self.assertTrue(all("steamed" in e["item"]["methods"] for e in out["related"]))
        wing = next(e for e in out["related"] if e["id"] == "wing-a")
        self.assertEqual(wing["item"]["source"], "https://delivery.example/wingco")
        self.assert_real(out)

    def test_multi_method_items(self):
        for q in ("smoked wings", "smoked fried wings", "alitas ahumadas"):
            out = self.ex.explore(query=q)
            self.assertEqual(dishes(out["direct"]), ["Smoked & Fried Wings"], q)
        self.assertEqual(self.ex.explore(query="smoked shrimp")["direct"], [])

    def test_spanish_requests(self):
        self.assertEqual(dishes(self.ex.explore(query="alitas al vapor")["direct"]), ["Steamed Wings"])
        self.fake.available = False
        out = self.ex.explore(query="algo para compartir")
        self.assertEqual((out["direct"], dishes(out["related"]), out["status"]),
                         ([], ["Nachos Supreme"], "local"))
        self.fake.available = True
        self.fake.table = {"Chocolate Cake": 0.99}
        out = self.ex.explore(query="sopa calientita")
        self.assertEqual((dishes(out["related"]), out["status"]), (["Caldo de Res", "Pho Tai"], "ok"))

    def test_vibe_buttons_are_local_and_curated(self):
        expect = {"comfort": {"Chicken Pot Pie", "Mac & Cheese"}, "share": {"Nachos Supreme"},
                  "brunch": {"Pancakes"}, "date": {"Ribeye"}}
        for vibe in discovery.VIBES:
            out = self.ex.explore(vibe=vibe)
            self.assertEqual((out["direct"], out["status"]), ([], "local"))
            self.assertTrue(out["related"], vibe)
            self.assertTrue(expect.get(vibe, set()) <= set(dishes(out["related"])), vibe)
            self.assertFalse(any("Kids" in d for d in dishes(out["related"])))
            self.assert_real(out)
        sweet = dishes(self.ex.explore(vibe="sweet")["related"])
        self.assertIn("Tres Leches", sweet)
        self.assertNotIn("Crab Cake", sweet)
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.ex.explore(vibe="spicy"), {"direct": [], "related": [], "status": "local"})

    def test_vibe_phrase_ranks_only_curated_titles(self):
        self.fake.table = {"Large Pizza": 0.2, "Nachos Supreme": 0.3, "Chocolate Cake": 0.99}
        out = self.ex.explore(query="something to share with a group")
        self.assertEqual((dishes(out["related"]), out["status"]), (["Nachos Supreme"], "ok"))

    def test_restrictions_ambience_and_vague_requests_get_no_related(self):
        self.fake.table = {t: 0.9 for t in self.fake.texts}
        for q in ("tacos sin gluten", "no pork", "vegan options", "nut free dessert", "quiet patio",
                  "something good", "cheap", "comida para hoy"):
            out = self.ex.explore(query=q)
            self.assertEqual((out["related"], out["status"]), ([], "local"), q)
        self.assertEqual(self.fake.calls, [])

    def test_low_scores_and_margin(self):
        self.fake.table = {t: 0.4 for t in self.fake.texts}
        out = self.ex.explore(query="crunchy")
        self.assertEqual((out, self.fake.calls), ({"direct": [], "related": [], "status": "ok"}, ["crunchy"]))
        self.fake.table = {"Large Pizza": 0.6, "Churros": 0.5, "Mac & Cheese": 0.46, "Pancakes": 0.44}
        self.assertEqual(dishes(self.ex.explore(query="crispy")["related"]), ["Large Pizza", "Churros", "Mac & Cheese"])

    def test_no_match(self):
        out = self.ex.explore(query="zzqx")
        self.assertEqual(out, {"direct": [], "related": [], "status": "ok"})

    def test_equal_scores_prefer_priced_item_once_per_brand(self):
        self.fake.table = {"Steamed Wings (steamed)": 0.8}
        out = self.ex.explore(query="zzqx")
        self.assertEqual([(e["id"], e["item"]["price"]) for e in out["related"]], [("wing-b", 10)])

    def test_exact_brand_not_repeated_in_related(self):
        self.fake.table = {"Tres Leches": 0.9, "Chocolate Cake": 0.95, "Crab Cake": 0.99}
        out = self.ex.explore(query="churros")
        self.assertEqual([e["id"] for e in out["direct"]], ["sweets"])
        self.assertEqual([e["id"] for e in out["related"]], ["diner"])
        self.assert_real(out)

    def test_provider_errors(self):
        cases = [(semantic.Limited(), "limited"), (semantic.Unavailable(), "unavailable"),
                 (RuntimeError("boom"), "unavailable")]
        for error, status in cases:
            self.fake.error = error
            out = self.ex.explore(query="churros")
            self.assertEqual((dishes(out["direct"]), out["status"]), (["Churros"], status))
            self.assertEqual(dishes(out["related"]), ["Fried Cheesecake", "Tres Leches"])  # local fallback
            out = self.ex.explore(query="postre de durazno")
            self.assertEqual((dishes(out["related"])[0], out["status"]), ("Peach Cobbler", status))
            self.assert_real(out)
        self.fake.error = semantic.Limited()
        out = self.ex.explore(query="postre")
        self.assertEqual(out["status"], "limited")
        self.assertIn("Tres Leches", dishes(out["related"]))
        self.assertEqual(self.ex.explore(query="zzqx"), {"direct": [], "related": [], "status": "limited"})
        self.fake.error = None
        self.fake.reply = [0.5]
        self.assertEqual(self.ex.explore(query="crunchy")["status"], "unavailable")
        self.fake.reply = None
        self.fake.table = {t: float("nan") for t in self.fake.texts}
        self.assertEqual(self.ex.explore(query="crunchy")["status"], "unavailable")

    def test_local_flag_never_uses_a_ready_provider(self):
        self.fake.table = {t: 0.99 for t in self.fake.texts}
        with mock.patch.object(self.fake, "nearest", side_effect=AssertionError("called")) as nearest:
            for q in ("postre de durazno", "aros de cebolla", "crunchy", "quiet patio", "tacos sin gluten"):
                out = self.ex.explore(query=q, local=True)
                self.assertEqual(out["status"], "local", q)
                self.assert_real(out)
            self.assertEqual(dishes(self.ex.explore(query="aros de cebolla", local=True)["related"]),
                             ["Onion Rings", "French Onion Soup"])
        nearest.assert_not_called()
        self.assertTrue(self.ex.available)

    def test_offline_ranking_shows_local_status(self):
        ex = explorer(Broken)
        out = ex.explore(query="pay de durazno")
        self.assertEqual((out["direct"], dishes(out["related"]), out["status"]), ([], ["Peach Cobbler"], "local"))
        self.assertEqual(ex.explore(query="zzqx")["status"], "unavailable")

    def test_aliases(self):
        self.assertEqual(discovery.tokens("Aros de Cebolla y Miel"), ["onion", "rings", "honey"])
        self.assertEqual(discovery.tokens("Parm, Durazno, Ajo, Plátano"), ["parmesan", "peach", "garlic", "banana"])
        local = lambda q: dishes(self.ex.explore(query=q, local=True)["related"])  # noqa: E731
        self.assertEqual(local("aros de cebolla fritos"), ["Onion Rings"])  # the method still counts
        self.assertEqual(local("banana frita"), ["Platanos Fritos"])
        self.assertEqual(local("alitas con miel y ajo")[0], "Honey Garlic Wings")
        self.assertEqual(local("postre de durazno")[0], "Peach Cobbler")

    def test_live_ranking_puts_a_whole_dish_alias_first(self):
        self.fake.table = {"French Onion Soup": 0.9}
        out = self.ex.explore(query="aros de cebolla")
        self.assertEqual((dishes(out["related"]), out["status"]), (["Onion Rings", "French Onion Soup"], "ok"))

    def test_soup_for_bad_weather(self):
        for q in ("soup for a rainy day", "algo calientito para un dia de lluvia", "something for a chilly night"):
            out = self.ex.explore(query=q, local=True)
            self.assertEqual(dishes(out["related"]), ["Wonton Soup", "Caldo de Res"], q)

    def test_no_unwanted_local_suggestions(self):
        def everything(q):
            out = self.ex.explore(query=q, local=True)
            self.assert_real(out)
            return dishes(out["direct"]) + dishes(out["related"])

        self.assertNotIn("Fried Cheesecake", everything("fried cheese"))
        self.assertIn("Fried Cheese Sticks", everything("fried cheese"))
        self.assertNotIn("Fried Cheese Sticks", everything("fried cheesecake"))
        self.assertFalse([d for d in everything("fried wings") + everything("alitas fritas") if "Steamed" in d])
        self.assertNotIn("Lemon Iced Tea", everything("lemon pepper"))
        self.assertIn("Lemon Iced Tea", everything("lemon drink"))
        self.assertFalse({"Horchata", "Lemon Iced Tea"} & set(everything("something sweet")))
        for q in ("purple elephant dancing", "house special combo", "no onion rings", "peach without sugar"):
            self.assertEqual(self.ex.explore(query=q, local=True)["related"], [], q)

    def test_cold_start(self):
        ex = explorer(Broken)
        self.assertFalse(ex.available)
        self.assertEqual(ex.explore(vibe="comfort")["status"], "local")
        self.assertTrue(ex.explore(vibe="comfort")["related"])
        self.assertEqual(ex.explore(query="crunchy"), {"direct": [], "related": [], "status": "unavailable"})
        self.fake.available = False
        self.assertFalse(self.ex.available)
        self.assertEqual(self.ex.explore(query="crunchy")["status"], "unavailable")
        self.fake.available = True
        self.assertTrue(self.ex.available)
        self.assertEqual(self.ex.explore(query="crunchy")["status"], "ok")


def collision_records():
    """'no' sits inside the street Nolana and 'sin' inside the name's word Cuisine."""
    golden = rec("golden", "Golden Cuisine", groups=[("https://golden.example/menu", "restaurant", [
        ("Fried Pork Dumplings", 9, ["fried"]), ("Shrimp Fried Rice", 11, ["fried"]),
        ("Chicken Lo Mein", 10, [])])])
    golden["street"] = "2000 Nolana Ave"
    pedro = rec("pedro", "Don Pedro", groups=[("https://pedro.example/menu", "restaurant", [
        ("Tacos al Pastor", 8, []), ("Peanut Butter Pie", 5, [])])])
    return [golden, pedro]


class RefusalTest(unittest.TestCase):
    """Exclusion and safety phrases get nothing, before any search or provider call."""

    COLLISIONS = {"no pork": "Fried Pork Dumplings", "no shrimp": "Shrimp Fried Rice",
                  "sin pollo": "Chicken Lo Mein", "sin camarón": "Shrimp Fried Rice"}
    ENGLISH = ("no pork", "No Shrimp", "without chicken", "pork-free", "gluten free dumplings", "nut allergy",
               "I don't want pork", "dont want shrimp", "vegan", "safe for celiacs", "anything except pork",
               "not spicy", "never shrimp", "low carb", "healthy dumplings")
    SPANISH = ("sin pollo", "Sin Camarón", "ni pollo ni res", "nada de cerdo", "alergia al cacahuate",
               "alergias", "platos vegetarianos", "libre de gluten", "comida saludable", "excepto puerco",
               "nunca camarones", "menos picante")

    def setUp(self):
        self.ex = explorer(records=collision_records())
        self.fake = self.ex.embeddings
        self.fake.table = {t: 0.99 for t in self.fake.texts}

    def test_collisions_are_real_in_ordinary_search(self):
        for q, dish in self.COLLISIONS.items():
            found = [h["dish"] for _, hits in self.ex.guide.find(q) for h in hits]
            self.assertIn(dish, found, q)

    def test_exclusion_and_safety_phrases_get_nothing(self):
        self.assertTrue(self.ex.available)
        with mock.patch.object(self.ex, "direct", side_effect=AssertionError("direct")), \
                mock.patch.object(self.ex.guide, "find", side_effect=AssertionError("find")):
            for q in self.ENGLISH + self.SPANISH:
                self.assertTrue(discovery.refused(q), q)
                for local in (False, True):
                    self.assertEqual(self.ex.explore(query=q, local=local),
                                     {"direct": [], "related": [], "status": "local"}, q)
        self.assertEqual(self.fake.calls, [])

    def test_positive_requests_and_name_words_still_work(self):
        for q, dish in (("pork dumplings", "Fried Pork Dumplings"), ("camarones", "Shrimp Fried Rice"),
                        ("pollo", "Chicken Lo Mein"), ("don pedro tacos", "Tacos al Pastor"),
                        ("peanut butter pie", "Peanut Butter Pie"), ("golden cuisine pork", "Fried Pork Dumplings")):
            self.assertFalse(discovery.refused(q), q)
            self.assertIn(dish, dishes(self.ex.explore(query=q)["direct"]), q)
        self.assertEqual(self.fake.calls, [])  # each had an exact match or nothing left to rank
        out = self.ex.explore(query="something to slurp")
        self.assertEqual((out["status"], self.fake.calls), ("ok", ["something to slurp"]))


def wing_records():
    return [
        rec("buff", "Buffalo Stop", groups=[("https://buff.example/menu", "restaurant", [("Buffalo Wings", 10, [])])]),
        rec("veg", "Green Plate", groups=[("https://veg.example/menu", "restaurant", [
            ("Cauliflower Wings", 9, ["baked"])])]),
        rec("grill", "Mesquite Pit", groups=[("https://grill.example/menu", "restaurant", [
            ("Mesquite Wings", 12, ["grilled"])])]),
    ]


class LongPhraseTest(unittest.TestCase):
    """Explore reads the whole bounded phrase, where ordinary search keeps only its first words."""

    LONG = (
        "I want a plate of the very best wings you have preferably grilled",
        "quiero unas alitas muy buenas para la cena de hoy con mis amigos, de preferencia a la parrilla",
        "wings!!" + " very" * 21 + " grilled",  # exactly 120 characters
        "Wings... any kind -- from anywhere; you know, honestly: whatever's best, but (ideally) GRILLED!",
    )

    def setUp(self):
        self.ex = explorer(records=wing_records())
        self.fake = self.ex.embeddings

    def test_phrases_run_past_the_ordinary_cutoff(self):
        for q in self.LONG:
            self.assertLessEqual(len(q), server.MAX_EXPLORE, q)
            self.assertGreater(len(server.words(server.fold(q))), server.MAX_TOKENS, q)
            self.assertFalse(server.Query(q).methods, q)  # ordinary search never sees the method
            self.assertEqual(server.Query(q, limit=None).methods, {"grilled"}, q)
        self.assertEqual(len(self.LONG[2]), server.MAX_EXPLORE)

    def test_late_method_narrows_related_local_and_live(self):
        self.fake.table = {"Buffalo Wings": 0.99, "Cauliflower Wings (baked)": 0.98,
                           "Mesquite Wings (grilled)": 0.5}
        for q in self.LONG:
            for local, status in ((True, "local"), (False, "ok")):
                out = self.ex.explore(query=q, local=local)
                self.assertEqual((out["direct"], dishes(out["related"]), out["status"]),
                                 ([], ["Mesquite Wings"], status), q)
        self.assertEqual(self.fake.calls, list(self.LONG))

    def test_late_method_narrows_direct(self):
        q = "wings " * server.MAX_TOKENS + "grilled"
        ordinary = {h["dish"] for _, hits in self.ex.guide.find(q) for h in hits}
        self.assertEqual(ordinary, {"Buffalo Wings", "Cauliflower Wings", "Mesquite Wings"})
        out = self.ex.explore(query=q)
        self.assertEqual((dishes(out["direct"]), out["related"], out["status"]), (["Mesquite Wings"], [], "local"))
        self.assertEqual(self.fake.calls, [])

    def test_late_refusal_word_still_refuses(self):
        q = "I want a plate of the very best wings you have but please no buffalo"
        self.assertEqual(self.ex.explore(query=q), {"direct": [], "related": [], "status": "local"})
        self.assertEqual(self.fake.calls, [])


def sandwich_records():
    return [
        rec("barn", "Barn", groups=[("https://barn.example/menu", "restaurant", [
            ("Fried Chicken Sandwich", 9, ["fried"]), ("Classic Burger", 8, [])])]),
        rec("grill", "Grill", groups=[("https://grill.example/menu", "restaurant", [
            ("Grilled Chicken Sandwich", 10, ["grilled"]), ("Steak Sandwich", 12, [])])]),
        rec("plain", "Plain", groups=[("https://plain.example/menu", "restaurant", [("Chicken Sandwich", 8, [])])]),
        rec("patty", "Patty", groups=[("https://patty.example/menu", "restaurant", [
            ("Chicken Burger", 11, []), ("Bacon Burger", 10, [])])]),
    ]


class ChickenBurgerTest(unittest.TestCase):
    """A chicken burger also relates to chicken sandwiches, never as a direct match."""

    SANDWICHES = {"Fried Chicken Sandwich", "Grilled Chicken Sandwich", "Chicken Sandwich"}

    def setUp(self):
        self.ex = explorer(records=sandwich_records())
        self.fake = self.ex.embeddings

    def test_english_and_spanish(self):
        for q in ("chicken burger", "Chicken Burgers", "hamburguesa de pollo", "hamburguesas de pollo"):
            out = self.ex.explore(query=q, local=True)
            self.assertEqual(dishes(out["direct"]), ["Chicken Burger"], q)
            self.assertEqual(set(dishes(out["related"])), self.SANDWICHES, q)
        self.fake.table = {t: 0.6 for t in self.fake.texts}
        out = self.ex.explore(query="hamburguesa de pollo")
        self.assertEqual((dishes(out["direct"]), set(dishes(out["related"])), out["status"]),
                         (["Chicken Burger"], self.SANDWICHES, "ok"))

    def test_methods_still_apply(self):
        for q in ("grilled chicken burger", "hamburguesa de pollo a la parrilla"):
            out = self.ex.explore(query=q, local=True)
            self.assertEqual((out["direct"], dishes(out["related"])), ([], ["Grilled Chicken Sandwich"]), q)
        out = self.ex.explore(query="fried chicken burger", local=True)
        self.assertEqual(dishes(out["related"]), ["Fried Chicken Sandwich"])

    def test_plain_burger_and_other_foods_unchanged(self):
        for q in ("burger", "hamburguesa", "chicken burger with fries", "chicken cheeseburger"):
            out = self.ex.explore(query=q, local=True)
            self.assertFalse([d for d in dishes(out["direct"]) + dishes(out["related"]) if "Sandwich" in d], q)
        self.assertNotIn("Steak Sandwich", dishes(self.ex.explore(query="chicken burger", local=True)["related"]))
        for q in ("no chicken burger", "hamburguesa sin pollo", "chicken burger sin gluten"):
            self.assertEqual(self.ex.explore(query=q), {"direct": [], "related": [], "status": "local"}, q)
        self.assertEqual(self.fake.calls, [])

    def test_phrase_words_not_cached(self):
        before = dict(self.ex._stems)
        for q in ("zorblaxian chicken burger", "hamburguesa de pollo qwyzzt"):
            self.ex.explore(query=q, local=True)
        self.assertEqual(self.ex._stems, before)
        self.assertNotIn("zorblaxian", self.ex._stems)


class RankingTest(unittest.TestCase):
    def setUp(self):
        self.ex = explorer()
        self.fake = self.ex.embeddings
        self.fake.table = {"Fried Cheesecake (fried)": 0.9}

    def test_repeat_skips_menu_scan_and_returns_new_items(self):
        first = self.ex.explore(query="churros")
        first["direct"][0]["item"]["dish"] = "edited"
        first["related"][0]["item"]["methods"].clear()
        with mock.patch.object(self.ex, "direct", side_effect=AssertionError("rescanned")):
            again = self.ex.explore(query="  CHURROS  ")
        self.assertEqual(self.fake.calls, ["churros"])
        self.assertEqual(dishes(again["direct"]), ["Churros"])
        self.assertEqual(again["related"][0]["item"]["methods"], ["fried"])
        other = explorer(records=[r for r in RECORDS if r["id"] != "sweets"])
        self.assertFalse(other.explore(query="churros")["direct"])
        self.assertEqual(other.embeddings.calls, ["churros"])

    def test_key_respects_both_parsers_and_provider_without_storing_words(self):
        # Only the provider equates ß and ss. Only the parsers strip accents.
        queries = ["maß", "mass", "zórblaxian", "zorblaxian"]
        for q in queries * 2:
            self.ex.explore(query=q)
        self.assertEqual(self.fake.calls, queries)
        cache = self.ex._rankings._cache
        self.assertTrue(all(isinstance(k, bytes) and len(k) == 32 for k in cache))
        for q in queries:
            self.assertNotIn(q, repr(cache))

    def test_expiry_is_fixed_and_oldest_entry_is_evicted(self):
        with mock.patch.object(semantic, "CACHE_SIZE", 2), mock.patch.object(semantic, "_now") as clock:
            clock.return_value = 0
            self.ex.explore(query="churros")
            clock.return_value = semantic.CACHE_TTL - 1
            self.ex.explore(query="churros")
            clock.return_value = semantic.CACHE_TTL
            for q in ("churros", "crispy", "crunchy", "churros"):
                self.ex.explore(query=q)
            self.assertEqual(len(self.ex._rankings._cache), 2)
        self.assertEqual(self.fake.calls, ["churros", "churros", "crispy", "crunchy", "churros"])

    def test_screen_failure_retries_then_reuses_success_only_with_consent(self):
        with mock.patch.object(semantic, "read_key", return_value="fixture"):
            self.ex.jev = semantic.Jev(self.fake)
        with mock.patch.object(semantic, "_JEV_GATE", semantic.Gate()), \
                mock.patch.object(semantic, "_jev_decisions", side_effect=[semantic.Unavailable(), (False,)]) as ask:
            first = self.ex.explore(query="churros", typesafe=True)
            self.assertEqual(dishes(first["related"]), ["Fried Cheesecake"])
            for _ in range(2):
                self.assertEqual(self.ex.explore(query="churros", typesafe=True)["related"], [])
            self.assertEqual(self.fake.calls, ["churros"])
            self.assertEqual(self.ex.explore(query="churros"), first)
            self.assertEqual(self.fake.calls, ["churros", "churros"])
            self.assertEqual(ask.call_count, 2)

    def test_concurrent_hits_and_fallback_report_only_aggregate_numbers(self):
        query = "zorblaxian"
        with mock.patch.object(sys, "stderr") as log:
            self.fake.error = RuntimeError("provider detail")
            self.assertEqual(self.ex.explore(query=query)["status"], "unavailable")
            self.fake.error = None
            live = self.ex.explore(query=query)
            self.assertEqual(live["status"], "ok")
            for args in ({"query": query, "local": True}, {"query": "sin pollo"}, {"query": "quiet patio"},
                         {"vibe": "comfort"}):
                self.assertEqual(self.ex.explore(**args)["status"], "local")
            log.write.assert_not_called()
            repeats = discovery.REPORT_EVERY - 2
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: self.ex.explore(query=query), range(repeats)))
            self.assertEqual(results, [live] * repeats)
            self.assertEqual(self.fake.calls, [query, query])
            log.write.assert_called_once()
            self.assertRegex(log.write.call_args.args[0],
                             rf"\Asimilar dishes ranking_hits={repeats} hit_ms=\d+\.\d ranking_misses=2 miss_ms=\d+\.\d\n\Z")

    def test_log_failure_leaves_the_reply_alone(self):
        with mock.patch.object(discovery, "REPORT_EVERY", 1), mock.patch.object(sys, "stderr") as log:
            log.write.side_effect = OSError()
            self.assertEqual(self.ex.explore(query="churros")["status"], "ok")
            log.write.assert_called_once()


class ScreenTest(unittest.TestCase):
    def setUp(self):
        self.ex = explorer()
        self.screen = self.ex.jev = mock.Mock(available=True)
        self.screen.rejected.return_value = set()

    def test_only_related_titles_and_methods_in_shortlist_order(self):
        self.ex = explorer(records=sandwich_records())
        self.ex.jev = self.screen
        self.ex.embeddings.table = {t: 0.6 for t in self.ex.embeddings.texts}
        for query in ("chicken burger", "hamburguesa de pollo"):
            baseline = self.ex.explore(query=query)
            self.screen.rejected.return_value = {("Grilled Chicken Sandwich", ("grilled",))}
            out = self.ex.explore(query=query, typesafe=True)
            self.assertEqual(dishes(out["direct"]), ["Chicken Burger"])
            expected = [row for row in baseline["related"] if row["item"]["dish"] != "Grilled Chicken Sandwich"]
            self.assertEqual(out, {**baseline, "related": expected})
            self.screen.rejected.assert_called_with(query, [
                ("Fried Chicken Sandwich", ("fried",)), ("Grilled Chicken Sandwich", ("grilled",)),
                ("Chicken Sandwich", ()),
            ])
        self.screen.rejected.return_value = set()
        out = self.ex.explore(query="hamburguesa de pollo a la parrilla", typesafe=True)
        self.assertEqual(dishes(out["related"]), ["Grilled Chicken Sandwich"])
        self.assertEqual(self.screen.rejected.call_args.args[1], [("Grilled Chicken Sandwich", ("grilled",))])

    def test_duplicates_share_a_no_and_zero_suggestions_is_valid(self):
        self.ex.embeddings.table = {"Steamed Shrimp (steamed)": 0.99}
        query = "something steamed"
        self.assertEqual(dishes(self.ex.explore(query=query)["related"]), ["Steamed Shrimp"] * 2)
        label = ("Steamed Shrimp", ("steamed",))
        self.screen.rejected.return_value = {label}
        self.assertEqual(self.ex.explore(query=query, typesafe=True), {"direct": [], "related": [], "status": "ok"})
        self.screen.rejected.assert_called_once_with(query, [label])

    def test_exact_alias_is_not_screened(self):
        self.ex.embeddings.table = {"French Onion Soup": 0.9}
        query = "aros de cebolla"
        self.screen.rejected.return_value = {("French Onion Soup", ())}
        self.assertEqual(dishes(self.ex.explore(query=query, typesafe=True)["related"]), ["Onion Rings"])
        self.screen.rejected.assert_called_once_with(query, [("French Onion Soup", ())])

    def test_no_screen_without_consent_or_successful_nonempty_live_shortlist(self):
        self.ex.embeddings.table = {"Churros": 0.9}
        self.assertTrue(self.ex.explore(query="crunchy")["related"])
        for args in ({"query": "crunchy", "local": True}, {"vibe": "comfort"}, {"query": ""},
                     {"query": "sin pollo"}, {"query": "gluten free"}, {"query": "grilled shrimp"}):
            self.ex.explore(**args, typesafe=True)
        self.screen.available = False
        self.assertTrue(self.ex.explore(query="crunchy", typesafe=True)["related"])
        self.screen.available = True
        self.ex.embeddings.table = {}
        self.assertEqual(self.ex.explore(query="crispy", typesafe=True)["related"], [])
        for error in (semantic.Limited(), semantic.Unavailable()):
            self.ex.embeddings.error = error
            self.ex.explore(query="crisp", typesafe=True)
        self.screen.rejected.assert_not_called()

    def test_failure_keeps_the_original_live_ranking(self):
        self.ex.embeddings.table = {"French Onion Soup": 0.9}
        query = "aros de cebolla"
        baseline = self.ex.explore(query=query)
        for error in (semantic.Limited(), semantic.Unavailable(), ValueError("upstream detail")):
            self.screen.rejected.side_effect = error
            self.assertEqual(self.ex.explore(query=query, typesafe=True), baseline)


class DonasTest(unittest.TestCase):
    """Doñas in a combo name is not a donut."""

    def setUp(self):
        self.ex = explorer(records=[
            rec("dona", "Las Doñas", groups=[("https://dona.example/menu", "restaurant", [
                ("Combo Doñas Gorditas", 10, [])])]),
            rec("bakery", "Bakery", groups=[("https://bakery.example/menu", "restaurant", [
                ("Glazed Donut", 2, [])])]),
            rec("churreria", "Churrería", groups=[("https://churreria.example/menu", "restaurant", [
                ("Churros con Canela", 4, [])])]),
        ])

    def test_not_sweet(self):
        sweet = dishes(self.ex.explore(vibe="sweet")["related"])
        self.assertEqual(set(sweet), {"Glazed Donut", "Churros con Canela"})
        out = self.ex.explore(query="algo dulce con canela", local=True)
        self.assertNotIn("Combo Doñas Gorditas", dishes(out["direct"]) + dishes(out["related"]))
        self.assertIn("Churros con Canela", dishes(out["direct"]) + dishes(out["related"]))


if __name__ == "__main__":
    unittest.main()
