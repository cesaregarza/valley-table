"""Tests for research/geocode.py. Run with
python3 -B -m unittest discover -s tests
Every catalog and address point here is synthetic, apart from one public
TxGIO row quoted on the ticket as a regression fixture. Files live in
temporary folders.
"""

import contextlib
import importlib.util
import io
import json
import pathlib
import tempfile
import unittest
from unittest import mock

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "research" / "geocode.py"


def load_module():
    spec = importlib.util.spec_from_file_location("valley_geocode", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


geo = load_module()

AS_OF = "2026-12-18"

LA_PLAZA = {
    "attributes": {
        "objectid": 7064584, "dateupdate": "20240628", "add_number": "2200",
        "addnum_suf": None, "st_premod": None, "st_predir": "SOUTH",
        "st_pretyp": None, "st_presep": None, "st_name": "10TH",
        "st_postyp": "STREET", "st_posdir": None, "st_posmod": None,
        "full_addr": "2200 S 10TH ST", "building": None, "floor": None,
        "unit": None, "post_comm": "MCALLEN", "post_code": None, "state": "TX",
        "country": "US", "county": "Hidalgo", "fips": 48215,
        "source": "Rio Grande Valley ECD", "date_acq": "2026-03-18",
    },
    "geometry": {"x": -98.23628854903798, "y": 26.18446902415078},
}


def feature(oid, number, name, *, predir=None, pretyp=None, postyp=None, posmod=None,
            unit=None, comm="MCALLEN", fips=48215, x=-98.23, y=26.2, full=None):
    parts = [str(number), predir, pretyp, name, postyp, posmod]
    return {
        "attributes": {
            "objectid": oid, "dateupdate": "20250115", "add_number": str(number),
            "addnum_suf": None, "st_premod": None, "st_predir": predir,
            "st_pretyp": pretyp, "st_presep": None, "st_name": name,
            "st_postyp": postyp, "st_posdir": None, "st_posmod": posmod,
            "full_addr": full or " ".join(part for part in parts if part),
            "building": None, "floor": None, "unit": unit, "post_comm": comm,
            "post_code": None, "state": "TX", "country": "US",
            "county": "Synthetic", "fips": fips, "source": "Synthetic ECD",
            "date_acq": "2026-03-18",
        },
        "geometry": {"x": x, "y": y},
    }


def points():
    return [
        LA_PLAZA,
        feature(1001, 400, "MAIN", predir="NORTH", postyp="STREET", x=-98.2301, y=26.2051),
        feature(1002, 500, "MAIN", predir="NORTH", postyp="STREET", x=-98.2302, y=26.2101),
        feature(1003, 1500, "FRONTAGE", predir="N", postyp="RD", comm="PHARR", x=-98.1851, y=26.1951),
        feature(1004, 1500, "FRONTAGE", predir="S", postyp="RD", comm="PHARR", x=-98.1852, y=26.1921),
        feature(1005, 2600, "FRONTAGE", predir="N", postyp="RD", comm="PHARR", x=-98.1701, y=26.1952),
        feature(1006, 2600, "FRONTAGE", predir="S", postyp="RD", comm="PHARR", x=-98.1702, y=26.1922),
        feature(1007, 601, "10TH", predir="S", postyp="AVE", comm="EDINBURG", x=-98.1631, y=26.2961),
        feature(1008, 601, "10TH", predir="S", postyp="ST", comm="MCALLEN", x=-98.2361, y=26.1981),
        feature(1009, 601, "10TH", predir="N", postyp="AVE", comm="EDINBURG", x=-98.1632, y=26.3061),
        feature(1010, 232, "83", predir="E", pretyp="US HIGHWAY", posmod="BUSINESS",
                comm="SAN JUAN", full="232 E BUS 83", x=-98.1521, y=26.1891),
        feature(1011, 900, "GRIFFIN", predir="E", postyp="PKWY", unit="A", comm="MISSION",
                x=-98.3151, y=26.2321),
        feature(1012, 900, "GRIFFIN", predir="E", postyp="PKWY", unit="STE B", comm="MISSION",
                x=-98.3141, y=26.2322),
        feature(1013, 4401, "2", predir="W", pretyp="INTERSTATE", x=-98.2701, y=26.1901),
        feature(1014, 100, "ELIZABETH", predir="E", postyp="ST", comm="BROWNSVILLE",
                fips=48061, x=25.9011, y=-97.4971),
        feature(1015, 200, "ELIZABETH", predir="E", postyp="ST", comm="BROWNSVILLE",
                fips=48061, x=-95.37, y=29.76),
        feature(1016, 300, "ELIZABETH", predir="E", postyp="ST", comm="BROWNSVILLE",
                fips=48061, x=0, y=0),
        feature(1017, 4415, "CONWAY", predir="N", postyp="AVE", comm="MISSION",
                x=-98.3251, y=26.2551),
        feature(1018, 700, "WARE", predir="N", postyp="RD", comm="MISSION", x=-98.2861, y=26.2101),
        feature(1019, 1300, "TRENTON", predir="W", postyp="RD", x=-98.2401, y=26.2671),
    ]


def catalog():
    rows = [
        ("A01", "McAllen", "2200 S 10th St Ste S03"),
        ("A02", "McAllen", "2200 S 10th St, Ste K04C"),
        ("B01", "McAllen", "400 N Main St"),
        ("C01", "Pharr", "1500 N Frontage Rd"),
        ("C02", "Pharr", "2600 Frontage Rd"),
        ("D01", "Edinburg", "601 S 10th Ave"),
        ("E01", "San Juan", "232 E Business Hwy 83"),
        ("E02", "san juan", " 232 e business hwy 83 "),
        ("F01", "Mission", "900 E Griffin Pkwy, Suite A"),
        ("F02", "Mission", "900 E Griffin Pkwy Ste B"),
        ("F03", "Mission", "900 E Griffin Pkwy #Z"),
        ("G01", "McAllen", "4401 W Expy 83"),
        ("H01", "Weslaco", ""),
        ("H02", "Weslaco", "Downtown"),
        ("I01", "Brownsville", "100 E Elizabeth St"),
        ("I02", "Brownsville", "200 E Elizabeth St"),
        ("I03", "Brownsville", "300 E Elizabeth St"),
        ("J01", "Palmhurst", "4415 N Conway Ave, Suite 110"),
        ("J02", "McAllen", "700 N Ware Rd"),
        ("K01", "McAllen", "1300 Trenton Rd"),
        ("L01", "Springfield", "1 Main St"),
    ]
    return {
        "updated": AS_OF,
        "restaurants": [
            {"id": rid, "name": f"Synthetic {rid}", "city": city, "street": street}
            for rid, city, street in rows
        ],
    }


def review(street, city, decision, **extra):
    row = {
        "street": street, "city": city, "decision": decision,
        "reviewer": "synthetic operator", "date": AS_OF, "note": "synthetic check",
    }
    row.update(extra)
    return row


def street_key(text):
    return geo.street_form(geo.split_address(text)[1])[0]


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = pathlib.Path(folder.name)
        self.count = 0

    def path(self, stem):
        self.count += 1
        return self.dir / f"{stem}-{self.count}.json"

    def write(self, stem, value):
        path = self.path(stem)
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def write_points(self, rows=None, lines=None):
        path = self.path("points")
        if lines is None:
            lines = [json.dumps(row) for row in (points() if rows is None else rows)]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def go(self, *, cat=None, pts=None, **options):
        cat = self.write("catalog", catalog() if cat is None else cat)
        pts = self.write_points() if pts is None else pts
        out = self.path("results")
        for name in ("previous", "reviews"):
            if isinstance(options.get(name), (dict, list)):
                value = options[name]
                if name == "reviews":
                    value = {"reviews": value}
                options[name] = self.write(name, value)
        results = geo.run(cat, pts, out, AS_OF, **options)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8")), results)
        return results, out

    @staticmethod
    def address(results, rid):
        key = next(row["key"] for row in results["locations"] if row["id"] == rid)
        return next(row for row in results["addresses"] if row["key"] == key)


class NormalizeTests(unittest.TestCase):
    def test_business_route_spellings_agree(self):
        self.assertEqual(street_key("600 U.S. 83 Business"), "BUS 83")
        self.assertEqual(street_key("2901 US-83 Business"), "BUS 83")
        self.assertEqual(street_key("701 E US Business 83"), "E BUS 83")
        self.assertEqual(street_key("2020 E Business Highway 83"), "E BUS 83")
        self.assertEqual(street_key("1001 W Business Hwy 83"), "W BUS 83")

    def test_state_farm_and_interstate_spellings_agree(self):
        self.assertEqual(street_key("1401 TX-100, Suite 7"), "SH 100")
        self.assertEqual(street_key("1683 State Highway 100"), "SH 100")
        self.assertEqual(street_key("814 W Interstate Hwy 2"), "W I 2")
        self.assertEqual(street_key("1933 West Interstate 2"), "W I 2")
        tokens = geo.street_tokens("N FARM TO MARKET ROAD 3167")
        self.assertEqual(geo.street_form(tokens)[0], street_key("307 N FM 3167"))

    def test_ordinals_suffixes_and_directions(self):
        self.assertEqual(street_key("202 South First Street"), street_key("202 S 1st St"))
        self.assertEqual(street_key("1300 East Nolana Avenue, Suite 100"), "E NOLANA AVE")
        self.assertEqual(street_key("500 N. Closner Blvd."), "N CLOSNER BLVD")

    def test_suite_is_split_from_the_street(self):
        self.assertEqual(
            geo.split_address("108 E FM 495, Building B, Suite C"),
            ("108", ["E", "FM", "495"], "BUILDING B SUITE C"),
        )
        number, tokens, suite = geo.split_address("2370 N Expressway Sp. #1336")
        self.assertEqual((number, tokens), ("2370", ["N", "EXPRESSWAY"]))
        self.assertEqual(geo.unit_key(suite), "1336")
        self.assertEqual(geo.unit_key("Suite B-81"), geo.unit_key("b81"))
        self.assertIsNone(geo.split_address("Downtown"))
        self.assertIsNone(geo.split_address(""))

    def test_no_highway_alias_or_direction_guess(self):
        def form(text):
            return geo.street_form(geo.split_address(text)[1])

        self.assertEqual(geo.street_level(form("1 W Expy 83"), form("1 W Interstate 2")), 0)
        self.assertEqual(geo.street_level(form("1 N 10th St"), form("1 S 10th St")), 0)
        self.assertEqual(geo.street_level(form("1 W Nolana Ave"), form("1 W Nolana Loop")), 0)
        self.assertEqual(geo.street_level(form("1 Trenton Rd"), form("1 W Trenton Rd")), 1)
        self.assertEqual(geo.street_level(form("1 S Tenth Street"), form("1 S 10th St")), 2)

    def test_address_key_is_trimmed_and_case_insensitive(self):
        same = geo.address_key(" 232 e business hwy 83 ", "san juan")
        self.assertEqual(same, geo.address_key("232 E Business Hwy 83", "San Juan"))
        self.assertNotEqual(same, geo.address_key("232 E Business Hwy 83 #2", "San Juan"))

    def test_coordinates_are_checked_strictly(self):
        self.assertEqual(geo.coordinate_problem(-98.23, 26.2, 48215), "")
        self.assertEqual(geo.coordinate_problem(26.2, -98.23, 48215), "swapped")
        self.assertEqual(geo.coordinate_problem(-98.23, 26.2, 48061), "out_of_region")
        self.assertEqual(geo.coordinate_problem(0, 0, 48215), "implausible")
        self.assertEqual(geo.coordinate_problem(True, 26.2, 48215), "implausible")
        self.assertEqual(geo.coordinate_problem(float("nan"), 26.2, 48215), "implausible")
        self.assertEqual(geo.coordinate_problem("-98.23", "26.2", 48215), "implausible")
        self.assertEqual(geo.coordinate_problem(10**1000, 26.2, 48215), "implausible")
        self.assertEqual(geo.coordinate_problem(-98.23, -(10**1000), 48215), "implausible")
        self.assertEqual(geo.coordinate_problem(float("inf"), 26.2, 48215), "implausible")
        self.assertFalse(geo.in_region(10**1000, 10**1000))
        self.assertFalse(geo.in_region(None, None))
        self.assertTrue(geo.in_region(26.2, -98.23))


class MatchTests(Base):
    def test_every_location_is_reconciled(self):
        results, _ = self.go()
        summary = results["summary"]
        self.assertEqual(summary["locations"], 21)
        self.assertEqual(summary["distinct_addresses"], 20)
        self.assertEqual(summary["shared_addresses"], 1)
        self.assertEqual(
            summary["locations_by_status"],
            {"exact": 10, "approximate": 0, "disputed": 7, "missing": 4},
        )
        self.assertEqual(sum(summary["locations_by_status"].values()), 21)
        self.assertEqual(summary["match_rate"], round(10 / 21, 4))
        self.assertEqual(summary["review_load"], 8)
        self.assertEqual(summary["exportable"], 9)
        self.assertIs(results["source"]["edition_inferred"], True)
        self.assertRegex(
            results["source"]["edition"], r"^extract sha256 [0-9a-f]{16}, acquired 2026-03-18$"
        )
        self.assertEqual(summary["exact_site_with_unverified_suite"], 3)
        self.assertEqual(
            summary["points"]["invalid"],
            {"swapped": 1, "out_of_region": 1, "implausible": 1},
        )
        self.assertEqual([row["id"] for row in results["locations"]],
                         [row["id"] for row in catalog()["restaurants"]])
        for row in results["locations"]:
            self.assertIn(row["status"], geo.STATUSES)
            located = row["status"] in ("exact", "approximate")
            self.assertEqual(row["lat"] is not None, located)
            self.assertEqual(row["lon"] is not None, located)

    def test_shopping_center_is_a_site_match_for_both_branches(self):
        results, _ = self.go(edition="synthetic edition")
        first, second = self.address(results, "A01"), self.address(results, "A02")
        self.assertNotEqual(first["key"], second["key"])
        self.assertEqual(first["restaurant_ids"], ["A01"])
        self.assertEqual(second["restaurant_ids"], ["A02"])
        for row in (first, second):
            self.assertEqual((row["status"], row["accuracy"]), ("exact", "site"))
            self.assertEqual(row["method"], "address_point")
            self.assertEqual(row["confidence"], "high")
            self.assertIs(row["automatic"]["suite_verified"], False)
            self.assertAlmostEqual(row["lat"], 26.184469, places=6)
            self.assertAlmostEqual(row["lon"], -98.2362885, places=6)
            self.assertEqual(row["point"]["objectid"], 7064584)
            self.assertEqual(row["point"]["source_updated"], "2024-06-28")
            self.assertEqual(row["point"]["source_acquired"], "2026-03-18")
            self.assertEqual(row["date"], AS_OF)
        self.assertEqual(first["street"], "2200 S 10th St Ste S03")
        self.assertEqual(first["parsed"]["suite"], "STE S03")
        self.assertEqual(second["parsed"]["suite"], "STE K04C")
        source = results["source"]
        self.assertEqual(source["edition"], "synthetic edition")
        self.assertIs(source["edition_inferred"], False)
        self.assertRegex(source["points_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(source["license"], "CC0-1.0")
        self.assertEqual(source["updated_earliest"], "2024-06-28")
        self.assertEqual(source["acquired_latest"], "2026-03-18")

    def test_ordinary_storefront(self):
        results, _ = self.go()
        row = self.address(results, "B01")
        self.assertEqual((row["status"], row["accuracy"], row["confidence"]),
                         ("exact", "site", "high"))
        self.assertEqual((row["lat"], row["lon"]), (26.2051, -98.2301))
        self.assertIsNone(row["automatic"]["suite_verified"])
        self.assertFalse(row["needs_review"])

    def test_frontage_road_keeps_its_side(self):
        results, _ = self.go()
        row = self.address(results, "C01")
        self.assertEqual(row["point"]["objectid"], 1003)
        self.assertEqual(row["confidence"], "high")
        open_side = self.address(results, "C02")
        self.assertEqual(open_side["status"], "disputed")
        self.assertEqual(open_side["automatic"]["reason"], "ambiguous_street")
        self.assertIsNone(open_side["lat"])
        self.assertEqual(
            [item["objectid"] for item in open_side["automatic"]["candidates"]],
            [1005, 1006],
        )
        self.assertTrue(open_side["needs_review"])

    def test_similarly_named_streets_stay_apart(self):
        results, _ = self.go()
        row = self.address(results, "D01")
        self.assertEqual(row["point"]["objectid"], 1007)
        self.assertEqual(row["point"]["post_comm"], "EDINBURG")
        self.assertEqual(row["confidence"], "high")

    def test_food_truck_park_shares_one_address(self):
        results, _ = self.go()
        row = self.address(results, "E01")
        self.assertEqual(row["restaurant_ids"], ["E01", "E02"])
        self.assertEqual(row["status"], "exact")
        self.assertEqual(row["parsed"]["street_key"], "E BUS 83")
        by_id = {item["id"]: item for item in results["locations"]}
        self.assertEqual(by_id["E01"]["key"], by_id["E02"]["key"])
        self.assertEqual(by_id["E02"]["street"], " 232 e business hwy 83 ")
        self.assertEqual((by_id["E01"]["lat"], by_id["E01"]["lon"]),
                         (by_id["E02"]["lat"], by_id["E02"]["lon"]))

    def test_co_tenants_use_unit_points_or_wait_for_review(self):
        results, _ = self.go()
        first, second, third = (self.address(results, rid) for rid in ("F01", "F02", "F03"))
        self.assertEqual((first["accuracy"], first["point"]["objectid"]), ("unit", 1011))
        self.assertEqual((second["accuracy"], second["point"]["objectid"]), ("unit", 1012))
        self.assertIs(first["automatic"]["suite_verified"], True)
        self.assertNotEqual((first["lat"], first["lon"]), (second["lat"], second["lon"]))
        self.assertEqual(third["status"], "disputed")
        self.assertEqual(third["automatic"]["reason"], "unit_mismatch")
        self.assertIsNone(third["lat"])

    def test_highway_alias_is_not_guessed(self):
        results, _ = self.go()
        row = self.address(results, "G01")
        self.assertEqual(row["status"], "missing")
        self.assertEqual(row["automatic"]["reason"], "no_street_match")
        self.assertIsNone(row["lat"])
        self.assertEqual([item["objectid"] for item in row["automatic"]["candidates"]], [1013])

    def test_city_only_and_unknown_city_get_no_position(self):
        results, _ = self.go()
        for rid, reason in (("H01", "no_street_number"), ("H02", "no_street_number"),
                            ("L01", "unknown_city")):
            row = self.address(results, rid)
            self.assertEqual(row["status"], "missing")
            self.assertEqual(row["automatic"]["reason"], reason)
            self.assertIsNone(row["lat"])
            self.assertIsNone(row["lon"])
            self.assertEqual(row["automatic"]["candidates"], [])

    def test_bad_points_are_quarantined(self):
        results, _ = self.go()
        for rid, reason in (("I01", "swapped"), ("I02", "out_of_region"), ("I03", "implausible")):
            row = self.address(results, rid)
            self.assertEqual(row["status"], "disputed")
            self.assertEqual(row["automatic"]["reason"], reason)
            self.assertIsNone(row["lat"])
            candidate = row["automatic"]["candidates"][0]
            self.assertEqual(candidate["problem"], reason)
            self.assertIsNone(candidate["lat"])
            self.assertIsNone(candidate["lon"])

    def test_postal_locality_is_handled_cautiously(self):
        results, _ = self.go()
        alias = self.address(results, "J01")
        self.assertEqual((alias["status"], alias["confidence"]), ("exact", "medium"))
        self.assertEqual(alias["automatic"]["flags"], ["postal_alias"])
        self.assertEqual(alias["point"]["post_comm"], "MISSION")
        self.assertTrue(alias["needs_review"])
        other = self.address(results, "J02")
        self.assertEqual(other["status"], "disputed")
        self.assertEqual(other["automatic"]["reason"], "locality_mismatch")
        self.assertIsNone(other["lat"])

    def test_missing_direction_is_never_filled_in(self):
        results, _ = self.go()
        row = self.address(results, "K01")
        self.assertEqual(row["status"], "disputed")
        self.assertEqual(row["automatic"]["reason"], "street_inexact")
        self.assertIsNone(row["lat"])
        self.assertIsNone(row["point"])
        self.assertEqual([item["objectid"] for item in row["automatic"]["candidates"]], [1019])
        self.assertTrue(row["needs_review"])

    def test_point_for_another_unit_is_never_used(self):
        rows = points() + [
            feature(2101, 3190, "ALTON GLOOR", predir="W", postyp="BLVD", unit="UNIT 02",
                    comm="BROWNSVILLE", fips=48061, x=-97.53, y=25.95),
        ]
        cat = catalog()
        cat["restaurants"].append(
            {"id": "P01", "name": "Synthetic P01", "city": "Brownsville",
             "street": "3190 W Alton Gloor Blvd Ste 6 and 7"}
        )
        pts = self.write_points(rows)
        results, _ = self.go(cat=cat, pts=pts)
        row = self.address(results, "P01")
        self.assertEqual(row["status"], "disputed")
        self.assertEqual(row["automatic"]["reason"], "unit_mismatch")
        self.assertIsNone(row["lat"])
        self.assertEqual([item["objectid"] for item in row["automatic"]["candidates"]], [2101])
        confirm = [review("3190 W Alton Gloor Blvd Ste 6 and 7", "Brownsville", "confirm",
                          objectid=2101, lat=25.95, lon=-97.53)]
        results, _ = self.go(cat=cat, pts=pts, reviews=confirm)
        row = self.address(results, "P01")
        self.assertEqual(row["status"], "disputed")
        self.assertIsNone(row["lat"])
        self.assertEqual(results["summary"]["reviews_unapplied"][0]["why"], "unit_mismatch")

    def test_compound_units_cannot_verify_a_single_tenant(self):
        for suite, unit in (
            ("Ste 6 and 7", "UNIT 67"), ("Ste 1 & 2", "12"), ("Suites A/B", "AB"),
            ("Building B, Suite C", "BC"), ("Ste 6-8", "68"), ("Ste 67", "6 and 7"),
            ("Ste 67", "STE"), ("Ste 6 and 7", "6 and 7"), ("Ste 6.7", "67"),
        ):
            with self.subTest(suite=suite, unit=unit):
                street = f"400 Main St {suite}"
                cat = {"restaurants": [{"id": "B", "street": street, "city": "McAllen"}]}
                tenant = feature(1, 400, "MAIN", postyp="ST", unit=unit)
                confirm = review(street, "McAllen", "confirm", objectid=1, lat=26.2, lon=-98.23)
                held, _ = self.go(cat=cat, pts=self.write_points([tenant]), reviews=[confirm])
                self.assertEqual(self.address(held, "B")["automatic"]["reason"], "unit_mismatch")
                self.assertEqual(held["summary"]["reviews_unapplied"][0]["why"], "unit_mismatch")
                self.assertEqual(geo.export_view(held)["coordinates"], [])

                site = feature(2, 400, "MAIN", postyp="ST")
                shared, _ = self.go(cat=cat, pts=self.write_points([tenant, site]),
                                    reviews=[dict(confirm, objectid=2)])
                row = self.address(shared, "B")
                self.assertIs(row["automatic"]["suite_verified"], False)
                self.assertEqual(row["automatic"]["accuracy"], "site")
                self.assertEqual((row["method"], row["accuracy"]), ("manual_confirmation", "site"))

    def test_source_qualifiers_cannot_become_plain_sites_or_verified_units(self):
        for fields in ({"building": "B", "unit": "C"}, {"floor": "2"},
                       {"full_addr": "400 MAIN ST STE B & C"},
                       {"full_addr": "400 MAIN ST STE B", "unit": "C"}):
            with self.subTest(fields=fields):
                source = feature(1, 400, "MAIN", postyp="ST")
                source["attributes"].update(fields)
                row, _ = geo.clean_point(source, "synthetic")
                self.assertTrue(row["unit"])
                self.assertIsNone(row["unit_key"])

    def test_several_points_at_one_place_are_one_site(self):
        rows = points() + [
            feature(2001, 800, "PECAN", predir="W", postyp="BLVD", unit="1", x=-98.25, y=26.21),
            feature(2002, 800, "PECAN", predir="W", postyp="BLVD", unit="2", x=-98.25, y=26.21),
            feature(2003, 810, "PECAN", predir="W", postyp="BLVD", x=-98.251, y=26.21),
            feature(2004, 810, "PECAN", predir="W", postyp="BLVD", unit="9", x=-98.252, y=26.211),
        ]
        cat = catalog()
        cat["restaurants"] += [
            {"id": "M01", "name": "Synthetic M01", "city": "McAllen", "street": "800 W Pecan Blvd"},
            {"id": "M02", "name": "Synthetic M02", "city": "McAllen", "street": "810 W Pecan Blvd"},
        ]
        results, _ = self.go(cat=cat, pts=self.write_points(rows))
        stacked = self.address(results, "M01")
        self.assertEqual(stacked["status"], "disputed")
        self.assertEqual(stacked["automatic"]["reason"], "unit_point_only")
        self.assertIsNone(stacked["lat"])
        plain = self.address(results, "M02")
        self.assertEqual((plain["status"], plain["point"]["objectid"]), ("exact", 2003))
        self.assertEqual(plain["automatic"]["flags"], ["several_points"])
        self.assertEqual(plain["confidence"], "medium")
        self.assertTrue(plain["needs_review"])


def estimate(street, city, lat, lon, **extra):
    fields = {"accuracy": "street_range", "source": "synthetic range estimate",
              "benchmark": "synthetic benchmark 2026"}
    fields.update(extra)
    return review(street, city, "correct", lat=lat, lon=lon, **fields)


class ReviewTests(Base):
    def reviews(self):
        return [
            review("1300 Trenton Rd", "McAllen", "confirm", objectid=1019,
                   lat=26.2671, lon=-98.2401),
            estimate("4401 W Expy 83", "McAllen", 26.19, -98.27),
            review("4415 n conway ave, suite 110", "PALMHURST", "reject"),
            review("2600 Frontage Rd", "Pharr", "confirm", objectid=999999,
                   lat=26.1952, lon=-98.1701),
            review("1 Nowhere St", "Pharr", "reject"),
        ]

    def test_decisions_are_applied_and_audited(self):
        results, _ = self.go(reviews=self.reviews())
        confirmed = self.address(results, "K01")
        self.assertEqual((confirmed["status"], confirmed["accuracy"]), ("exact", "site"))
        self.assertEqual(confirmed["method"], "manual_confirmation")
        self.assertEqual(confirmed["confidence"], "reviewed")
        self.assertEqual((confirmed["lat"], confirmed["lon"]), (26.2671, -98.2401))
        self.assertEqual(confirmed["point"]["objectid"], 1019)
        self.assertEqual(confirmed["correction"]["reviewer"], "synthetic operator")
        self.assertEqual(confirmed["automatic"]["status"], "disputed")
        self.assertFalse(confirmed["needs_review"])
        estimated = self.address(results, "G01")
        self.assertEqual((estimated["status"], estimated["accuracy"]),
                         ("approximate", "street_range"))
        self.assertEqual(estimated["method"], "manual_estimate")
        self.assertIsNone(estimated["point"])
        self.assertEqual((estimated["lat"], estimated["lon"]), (26.19, -98.27))
        self.assertEqual(estimated["correction"]["source"], "synthetic range estimate")
        self.assertEqual(estimated["correction"]["benchmark"], "synthetic benchmark 2026")
        rejected = self.address(results, "J01")
        self.assertEqual((rejected["status"], rejected["method"]), ("missing", "manual_rejection"))
        self.assertIsNone(rejected["lat"])
        self.assertEqual(rejected["automatic"]["status"], "exact")
        waiting = self.address(results, "C02")
        self.assertEqual(waiting["status"], "disputed")
        self.assertIsNone(waiting["correction"])
        summary = results["summary"]
        self.assertEqual(summary["reviews_applied"], 3)
        self.assertEqual(
            sorted(item["why"] for item in summary["reviews_unapplied"]),
            ["address_not_in_catalog", "objectid_not_found"],
        )
        self.assertEqual(
            summary["locations_by_status"],
            {"exact": 10, "approximate": 1, "disputed": 6, "missing": 4},
        )
        self.assertEqual(summary["review_load"], 6)
        self.assertEqual(summary["exportable"], 11)
        self.assertRegex(results["reviews_sha256"], r"^[0-9a-f]{64}$")

    def test_reviews_reapply_identically(self):
        first, _ = self.go(reviews=self.reviews())
        second, _ = self.go(reviews=self.reviews())
        self.assertEqual(first, second)

    def refused(self, rows, rid, why, *, cat=None, pts=None, status=None):
        results, _ = self.go(reviews=rows, cat=cat, pts=pts)
        self.assertEqual([item["why"] for item in results["summary"]["reviews_unapplied"]], [why])
        self.assertEqual(results["summary"]["reviews_applied"], 0)
        row = self.address(results, rid)
        self.assertIsNone(row["correction"])
        if status:
            self.assertEqual(row["status"], status)
            self.assertIsNone(row["lat"])
        return row

    def test_incomplete_address_never_gets_a_manual_position(self):
        cat = catalog()
        cat["restaurants"] += [
            {"id": "Q01", "name": "Synthetic Q01", "city": "Weslaco", "street": "123"},
            {"id": "Q02", "name": "Synthetic Q02", "city": "Springfield", "street": "9 Elm St"},
        ]
        for rid, street, city in (("H02", "Downtown", "Weslaco"), ("H01", "", "Weslaco"),
                                  ("Q01", "123", "Weslaco"), ("Q02", "9 Elm St", "Springfield")):
            with self.subTest(rid):
                self.refused([estimate(street, city, 26.159, -97.99)], rid,
                             "address_incomplete", cat=cat, status="missing")
        self.refused(
            [review("Downtown", "Weslaco", "confirm", objectid=1001, lat=26.2051, lon=-98.2301)],
            "H02", "address_incomplete", status="missing",
        )

    def test_estimate_must_fall_in_the_county_of_the_address(self):
        self.refused([estimate("4401 W Expy 83", "McAllen", 25.95, -97.53)], "G01",
                     "outside_county", status="missing")

    def test_confirm_needs_the_same_street(self):
        rows = points() + [
            feature(5001, 400, "OAK", predir="N", postyp="ST", x=-98.2001, y=26.2301),
        ]
        row = self.refused(
            [review("400 N Main St", "McAllen", "confirm", objectid=5001,
                    lat=26.2301, lon=-98.2001)],
            "B01", "street_mismatch", pts=self.write_points(rows),
        )
        self.assertEqual((row["status"], row["point"]["objectid"]), ("exact", 1001))
        self.refused(
            [review("4401 W Expy 83", "McAllen", "confirm", objectid=1013,
                    lat=26.1901, lon=-98.2701)],
            "G01", "street_mismatch", status="missing",
        )

    def test_confirm_needs_the_same_postal_locality(self):
        self.refused(
            [review("700 N Ware Rd", "McAllen", "confirm", objectid=1018,
                    lat=26.2101, lon=-98.2861)],
            "J02", "locality_mismatch", status="disputed",
        )

    def test_confirm_never_uses_an_invalid_point(self):
        self.refused(
            [review("100 E Elizabeth St", "Brownsville", "confirm", objectid=1014,
                    lat=25.9011, lon=-97.4971)],
            "I01", "point_invalid", status="disputed",
        )

    def test_confirm_is_bound_to_the_position_the_reviewer_saw(self):
        self.refused(
            [review("1300 Trenton Rd", "McAllen", "confirm", objectid=1019,
                    lat=26.2672, lon=-98.2401)],
            "K01", "point_changed", status="disputed",
        )

    def test_confirm_never_turns_a_unit_point_into_a_shared_site(self):
        cat = catalog()
        cat["restaurants"].append(
            {"id": "R01", "name": "Synthetic R01", "city": "Mission",
             "street": "900 E Griffin Pkwy"}
        )
        export = self.path("export")
        rows = [review("900 E Griffin Pkwy", "Mission", "confirm", objectid=1011,
                       lat=26.2321, lon=-98.3151)]
        results, _ = self.go(cat=cat, reviews=rows, export=export, edition="synthetic edition")
        row = self.address(results, "R01")
        self.assertEqual(row["status"], "disputed")
        self.assertEqual(row["automatic"]["reason"], "unit_point_only")
        self.assertIsNone(row["lat"])
        self.assertIsNone(row["correction"])
        self.assertEqual([item["why"] for item in results["summary"]["reviews_unapplied"]],
                         ["unit_mismatch"])
        exported = {item["id"]: item for item in
                    json.loads(export.read_text(encoding="utf-8"))["coordinates"]}
        self.assertNotIn("R01", exported)
        self.assertEqual((exported["F01"]["accuracy"], exported["F01"]["basis"]),
                         ("unit", "txgio_address_point"))
        matching = [review("900 E Griffin Pkwy, Suite A", "Mission", "confirm", objectid=1011,
                           lat=26.2321, lon=-98.3151)]
        results, _ = self.go(cat=cat, reviews=matching)
        row = self.address(results, "F01")
        self.assertEqual((row["status"], row["accuracy"], row["method"]),
                         ("exact", "unit", "manual_confirmation"))

    def test_confirm_resolves_a_two_point_dispute(self):
        rows = [
            review("2600 Frontage Rd", "Pharr", "confirm", objectid=1006,
                   lat=26.1922, lon=-98.1702),
            review("900 E Griffin Pkwy #Z", "Mission", "reject"),
        ]
        results, _ = self.go(reviews=rows)
        row = self.address(results, "C02")
        self.assertEqual((row["status"], row["accuracy"]), ("exact", "site"))
        self.assertEqual(row["method"], "manual_confirmation")
        self.assertEqual(row["point"]["objectid"], 1006)
        self.assertEqual((row["lat"], row["lon"]), (26.1922, -98.1702))
        self.assertEqual(results["summary"]["reviews_unapplied"], [])

    def test_bad_reviews_are_refused(self):
        good = estimate("4401 W Expy 83", "McAllen", 26.19, -98.27)
        confirm = review("1300 Trenton Rd", "McAllen", "confirm", objectid=1019,
                         lat=26.2671, lon=-98.2401)
        cases = {
            "outside": {**good, "lat": 29.76, "lon": -95.37},
            "swapped": {**good, "lat": -98.27, "lon": 26.19},
            "huge": {**good, "lat": 10**1000},
            "text": {**good, "lat": "26.19"},
            "exact label": {**good, "accuracy": "site"},
            "city centre label": {**good, "accuracy": "city"},
            "no benchmark": {k: v for k, v in good.items() if k != "benchmark"},
            "blank benchmark": {**good, "benchmark": " "},
            "blank source": {**good, "source": ""},
            "future": {**good, "date": "2026-12-19"},
            "extra": {**good, "extra": 1},
            "no reviewer": {**good, "reviewer": " "},
            "unknown": {**good, "decision": "approve"},
            "bool objectid": {**confirm, "objectid": True},
            "confirm without position": {k: v for k, v in confirm.items() if k != "lat"},
        }
        for name, row in cases.items():
            with self.subTest(name), self.assertRaises(geo.GeocodeError):
                self.go(reviews=[row])
        with self.assertRaises(geo.GeocodeError):
            self.go(reviews=[good, {**good, "street": " 4401 w expy 83 "}])


class RerunTests(Base):
    def edition(self, *rows, previous=None, reviews=None):
        cat = {"restaurants": [{"id": "B", "street": "400 Main St", "city": "McAllen"}]}
        pts = self.write_points([feature(2, 500, "OAK"), *rows])
        results, _ = self.go(cat=cat, pts=pts, previous=previous, reviews=reviews)
        return results

    def test_movement_baseline_and_hold_survive_edition_gaps(self):
        site = feature(1, 400, "MAIN", postyp="ST")
        moved = feature(1, 400, "MAIN", postyp="ST", y=26.21)
        unit = feature(1, 400, "MAIN", postyp="ST", unit="A")
        for gap in ((), (unit,)):
            with self.subTest(gap="disputed" if gap else "missing"):
                first = self.edition(site)
                absent = self.edition(*gap, previous=first)
                self.assertEqual(self.address(absent, "B")["status"], "disputed" if gap else "missing")
                held = self.edition(moved, previous=absent)
                absent_again = self.edition(*gap, previous=held)
                returned = self.edition(moved, previous=absent_again)
                repeated = self.edition(moved, previous=returned)
                self.assertEqual(repeated["summary"]["reused"], 1)
                for results in (held, returned, repeated):
                    auto = self.address(results, "B")["automatic"]
                    self.assertEqual(auto["reason"], "point_moved")
                    self.assertEqual(auto["moved_from"], {"lat": 26.2, "lon": -98.23})
                    self.assertEqual(geo.export_view(results)["coordinates"], [])
                self.assertEqual(geo.export_view(self.edition(site, previous=repeated))["coordinates"], [])
                confirmed = review("400 Main St", "McAllen", "confirm",
                                   objectid=1, lat=26.21, lon=-98.23)
                cleared = self.edition(moved, previous=repeated, reviews=[confirmed])
                self.assertEqual(geo.export_view(cleared)["coordinates"][0]["lat"], 26.21)

    def test_stale_confirmation_blocks_automatic_export_below_movement_threshold(self):
        site = feature(1, 400, "MAIN", postyp="ST")
        shifted = feature(1, 400, "MAIN", postyp="ST", y=26.2005)
        pin = review("400 Main St", "McAllen", "confirm", objectid=1, lat=26.2, lon=-98.23)
        first = self.edition(site, reviews=[pin])
        self.assertEqual(first["summary"]["reviews_applied"], 1)
        for prior in (first, self.edition(previous=first)):
            held = self.edition(shifted, previous=prior, reviews=[pin])
            self.assertEqual(held["summary"]["reviews_unapplied"][0]["why"], "point_changed")
            repeat = self.edition(shifted, previous=held)
            self.assertEqual(repeat["summary"]["reused"], 1)
            for results in (held, repeat):
                self.assertTrue(self.address(results, "B")["needs_review"])
                self.assertEqual(geo.export_view(results)["coordinates"], [])
            cleared = self.edition(shifted, previous=repeat, reviews=[dict(pin, lat=26.2005)])
            self.assertEqual(geo.export_view(cleared)["coordinates"][0]["lat"], 26.2005)
        # A refused first submission never establishes a trusted pin.
        unrelated = self.edition(shifted, reviews=[pin])
        self.assertEqual(geo.export_view(unrelated)["coordinates"][0]["lat"], 26.2005)
        close = feature(1, 400, "MAIN", postyp="ST", y=26.200005)
        self.assertEqual(self.edition(close, previous=first, reviews=[pin])["summary"]["exportable"], 1)
        replacement = feature(3, 400, "MAIN", postyp="ST")
        self.assertEqual(self.edition(replacement, previous=first)["summary"]["exportable"], 0)

    def test_cached_suite_cannot_replace_a_confirmed_site_without_review(self):
        street = "400 N Main St, Suite A"
        cat = {"restaurants": [{"id": "B", "street": street, "city": "McAllen"}]}
        pts = self.write_points([
            feature(1, 400, "MAIN", predir="N", postyp="ST"),
            feature(2, 400, "MAIN", predir="N", postyp="ST", unit="A", y=26.21),
        ])
        pin = review(street, "McAllen", "confirm", objectid=1, lat=26.2, lon=-98.23)
        first, _ = self.go(cat=cat, pts=pts, reviews=[pin])
        self.assertEqual(self.address(first, "B")["automatic"]["accuracy"], "unit")
        repeated, _ = self.go(cat=cat, pts=pts, previous=first, reviews=[pin])
        self.assertEqual(geo.export_view(repeated)["coordinates"][0]["accuracy"], "site")
        for reviews, reasons in ((None, []), ([dict(pin, lat=26.2005)], ["point_changed"]),
                                 ([dict(pin, objectid=3)], ["objectid_not_found"])):
            with self.subTest(reasons=reasons):
                held, _ = self.go(cat=cat, pts=pts, previous=repeated, reviews=reviews)
                self.assertEqual(held["summary"]["reused"], 1)
                refused = held["summary"]["reviews_unapplied"]
                self.assertEqual([r["why"] for r in refused], reasons)
                self.assertEqual(geo.export_view(held)["coordinates"], [])
                fresh = dict(pin, objectid=2, lat=26.21)
                cleared, _ = self.go(cat=cat, pts=pts, previous=held, reviews=[fresh])
                self.assertEqual(geo.export_view(cleared)["coordinates"][0]["accuracy"], "unit")

    def test_same_inputs_give_identical_bytes(self):
        _, first = self.go()
        _, second = self.go()
        self.assertEqual(first.read_bytes(), second.read_bytes())

    def test_unchanged_addresses_are_reused_without_matching(self):
        pts = self.write_points()
        first, out = self.go(pts=pts)
        with mock.patch.object(geo, "match_address", side_effect=AssertionError("rematched")):
            second, _ = self.go(pts=pts, previous=out)
        self.assertEqual(second["summary"]["cache"], "valid")
        self.assertEqual(second["summary"]["reused"], 20)
        self.assertEqual(second["summary"]["matched_this_run"], 0)
        self.assertEqual(second["summary"]["changed_locations"], [])
        self.assertEqual(second["locations"], first["locations"])
        self.assertTrue(all(row["reused"] for row in second["addresses"]))

    def test_relocated_branch_is_rechecked_alone(self):
        pts = self.write_points()
        _, out = self.go(pts=pts)
        cat = catalog()
        cat["restaurants"][2]["street"] = "500 N Main St"
        with mock.patch.object(geo, "match_address", wraps=geo.match_address) as matcher:
            results, _ = self.go(cat=cat, pts=pts, previous=out)
        self.assertEqual(matcher.call_count, 1)
        self.assertEqual(results["summary"]["reused"], 19)
        self.assertEqual(results["summary"]["matched_this_run"], 1)
        self.assertEqual(results["summary"]["changed_locations"], ["B01"])
        row = self.address(results, "B01")
        self.assertEqual((row["status"], row["point"]["objectid"]), ("exact", 1002))
        self.assertEqual((row["lat"], row["lon"]), (26.2101, -98.2302))
        self.assertFalse(row["reused"])
        moved = next(item for item in results["locations"] if item["id"] == "B01")
        self.assertTrue(moved["address_changed"])

    def test_new_location_is_reported(self):
        pts = self.write_points()
        _, out = self.go(pts=pts)
        cat = catalog()
        cat["restaurants"].append(
            {"id": "N01", "name": "Synthetic N01", "city": "McAllen", "street": "500 N Main St"}
        )
        results, _ = self.go(cat=cat, pts=pts, previous=out)
        self.assertEqual(results["summary"]["new_locations"], ["N01"])
        self.assertEqual(results["summary"]["matched_this_run"], 1)

    def test_other_points_or_rules_void_the_cache(self):
        _, out = self.go()
        rows = points() + [feature(3001, 1, "ELM", postyp="ST")]
        results, _ = self.go(pts=self.write_points(rows), previous=out)
        self.assertEqual(results["summary"]["cache"], "stale_points")
        self.assertEqual(results["summary"]["reused"], 0)
        self.assertEqual(results["summary"]["matched_this_run"], 20)
        old = json.loads(out.read_text(encoding="utf-8"))
        old["rules"] = "0:other"
        results, _ = self.go(previous=old)
        self.assertEqual(results["summary"]["cache"], "stale_rules")
        self.assertEqual(results["summary"]["reused"], 0)

    def test_moved_point_is_quarantined_until_confirmed(self):
        _, out = self.go()
        rows = points()
        rows[1] = feature(1001, 400, "MAIN", predir="NORTH", postyp="STREET",
                          x=-98.2301, y=26.2151)
        pts = self.write_points(rows)
        second, out2 = self.go(pts=pts, previous=out)
        row = self.address(second, "B01")
        self.assertEqual(row["status"], "disputed")
        self.assertEqual(row["automatic"]["reason"], "point_moved")
        self.assertIsNone(row["lat"])
        self.assertEqual(row["automatic"]["moved_from"], {"lat": 26.2051, "lon": -98.2301})
        self.assertGreater(row["automatic"]["moved_m"], 1000)
        self.assertEqual(second["summary"]["locations_by_status"]["exact"], 9)
        self.assertEqual(second["summary"]["locations_by_status"]["disputed"], 8)
        stale = [review("400 N Main St", "McAllen", "confirm", objectid=1001,
                        lat=26.2051, lon=-98.2301)]
        held, _ = self.go(pts=pts, previous=out2, reviews=stale)
        self.assertEqual(self.address(held, "B01")["status"], "disputed")
        self.assertIsNone(self.address(held, "B01")["lat"])
        self.assertEqual(held["summary"]["reviews_unapplied"][0]["why"], "point_changed")
        confirm = [review("400 N Main St", "McAllen", "confirm", objectid=1001,
                          lat=26.2151, lon=-98.2301)]
        third, out3 = self.go(pts=pts, previous=out2, reviews=confirm)
        row = self.address(third, "B01")
        self.assertEqual((row["status"], row["method"]), ("exact", "manual_confirmation"))
        self.assertEqual((row["lat"], row["lon"]), (26.2151, -98.2301))
        self.assertEqual(third["summary"]["reused"], 20)
        later = points()
        later[1] = rows[1]
        later.append(feature(3001, 1, "ELM", postyp="ST"))
        fourth, _ = self.go(pts=self.write_points(later), previous=out3, reviews=confirm)
        row = self.address(fourth, "B01")
        self.assertEqual(fourth["summary"]["cache"], "stale_points")
        self.assertEqual(row["automatic"]["status"], "exact")
        self.assertEqual(row["status"], "exact")

    def test_manual_estimate_is_the_baseline_for_a_later_point(self):
        rows = [estimate("400 N Main St", "McAllen", 26.21, -98.2301)]
        first, out = self.go(reviews=rows)
        self.assertEqual(self.address(first, "B01")["status"], "approximate")
        self.assertEqual(self.address(first, "B01")["automatic"]["lat"], 26.2051)
        later = points()
        later[1] = feature(1001, 400, "MAIN", predir="NORTH", postyp="STREET",
                           x=-98.2301, y=26.2052)
        pts = self.write_points(later)
        second, out2 = self.go(pts=pts, previous=out)
        row = self.address(second, "B01")
        self.assertEqual(row["status"], "disputed")
        self.assertEqual(row["automatic"]["reason"], "point_moved")
        self.assertEqual(row["automatic"]["moved_from"], {"lat": 26.21, "lon": -98.2301})
        self.assertIsNone(row["lat"])
        kept, _ = self.go(pts=pts, previous=out, reviews=rows)
        row = self.address(kept, "B01")
        self.assertEqual((row["status"], row["method"]), ("approximate", "manual_estimate"))
        self.assertEqual(row["automatic"]["reason"], "point_moved")
        confirm = [review("400 N Main St", "McAllen", "confirm", objectid=1001,
                          lat=26.2052, lon=-98.2301)]
        third, _ = self.go(pts=pts, previous=out2, reviews=confirm)
        row = self.address(third, "B01")
        self.assertEqual((row["status"], row["method"]), ("exact", "manual_confirmation"))
        self.assertEqual((row["lat"], row["lon"]), (26.2052, -98.2301))

    def test_malformed_cache_is_discarded(self):
        fresh, out = self.go()
        old = json.loads(out.read_text(encoding="utf-8"))
        good = old["addresses"][2]["automatic"]
        shapes = [
            {"status": "missing"},
            dict(good, lat=10**1000),
            dict(good, lat=29.76, lon=-95.37),
            dict(good, lat=None, lon=None),
            dict(good, point=None),
            dict(good, status="approximate"),
            dict(good, flags="high"),
            dict(good, matched_on="yesterday"),
            dict(good, status=["exact"]),
            "junk",
            None,
        ]
        for number, shape in enumerate(shapes):
            with self.subTest(number):
                broken = json.loads(json.dumps(old))
                broken["addresses"][2]["automatic"] = shape
                for row in broken["addresses"]:
                    row["lat"], row["lon"], row["status"] = 10**1000, 10**1000, "exact"
                    row["needs_review"] = False
                broken["addresses"].append("junk")
                broken["locations"].append(7)
                export = self.path("export")
                results, _ = self.go(previous=broken, export=export, edition="synthetic edition")
                self.assertEqual(results["summary"]["cache"], "valid")
                self.assertEqual(results["summary"]["reused"], 19)
                self.assertFalse(self.address(results, "B01")["reused"])
                self.assertEqual(results["locations"], fresh["locations"])
                rows = json.loads(export.read_text(encoding="utf-8"))["coordinates"]
                self.assertEqual(len(rows), 9)
                self.assertTrue(all(geo.in_region(row["lat"], row["lon"]) for row in rows))

    def test_cached_exact_must_match_the_current_extract(self):
        fresh, out = self.go()

        def cached(data, rid):
            key = next(row["key"] for row in data["locations"] if row["id"] == rid)
            return next(row for row in data["addresses"] if row["key"] == key)["automatic"]

        def fake_object(data):
            cached(data, "B01")["point"]["objectid"] = 424242

        def wrong_place(data):
            auto = cached(data, "B01")
            auto["lat"] = auto["point"]["lat"] = 26.3
            auto["lon"] = auto["point"]["lon"] = -98.2

        def wrong_place_top_only(data):
            cached(data, "B01")["lat"] = 26.2052

        def other_street_object(data):
            cached(data, "B01").update(json.loads(json.dumps(cached(data, "D01"))))

        def other_unit(data):
            cached(data, "F01").update(json.loads(json.dumps(cached(data, "F02"))))

        def unit_for_site(data):
            cached(data, "F03").update(json.loads(json.dumps(cached(data, "F01"))))

        def dropped_flag(data):
            cached(data, "J01").update(flags=[], confidence="high")

        def edited_metadata(data):
            cached(data, "B01")["point"]["source_updated"] = "2026-12-01"

        def invented_exact(data):
            cached(data, "K01").update(json.loads(json.dumps(cached(data, "B01"))))

        cases = {
            "fabricated object id": (fake_object, "B01"),
            "in-region wrong coordinate": (wrong_place, "B01"),
            "wrong top-level coordinate": (wrong_place_top_only, "B01"),
            "object from another street": (other_street_object, "B01"),
            "unit swapped for another": (other_unit, "F01"),
            "unit given to an unmatched suite": (unit_for_site, "F03"),
            "review flag dropped": (dropped_flag, "J01"),
            "source date edited": (edited_metadata, "B01"),
            "exact invented for a disputed street": (invented_exact, "K01"),
        }
        for name, (tamper, rid) in cases.items():
            with self.subTest(name):
                old = json.loads(out.read_text(encoding="utf-8"))
                tamper(old)
                export = self.path("export")
                with mock.patch.object(geo, "match_address", wraps=geo.match_address) as matcher:
                    results, _ = self.go(previous=old, export=export, edition="synthetic edition")
                self.assertEqual(matcher.call_count, 1)
                self.assertEqual(results["summary"]["cache"], "valid")
                self.assertEqual(results["summary"]["reused"], 19)
                row = self.address(results, rid)
                self.assertFalse(row["reused"])
                self.assertEqual(row["automatic"], self.address(fresh, rid)["automatic"])
                self.assertNotEqual(row["automatic"]["reason"], "point_moved")
                self.assertEqual(results["locations"], fresh["locations"])
                rows = json.loads(export.read_text(encoding="utf-8"))["coordinates"]
                self.assertEqual(
                    [(item["id"], item["lat"], item["lon"]) for item in rows],
                    [(item["id"], round(item["lat"], 6), round(item["lon"], 6))
                     for item in fresh["locations"]
                     if item["lat"] is not None and item["id"] != "J01"],
                )

    def test_malformed_stale_cache_never_sets_a_baseline(self):
        fresh, out = self.go()
        old = json.loads(out.read_text(encoding="utf-8"))
        old["source"] = {"points_sha256": "0" * 64}
        for row in old["addresses"]:
            row["lat"], row["lon"] = 10**1000, "x"
            row["correction"] = {"decision": "correct"}
            row["automatic"] = {"lat": 10**1000, "lon": 10**1000, "moved_from": [1]}
        results, _ = self.go(previous=old)
        self.assertEqual(results["summary"]["cache"], "stale_points")
        self.assertEqual(results["locations"], fresh["locations"])
        old["addresses"] = [{"key": row["key"], "automatic": 5, "correction": "x"}
                            for row in fresh["addresses"]]
        results, _ = self.go(previous=old)
        self.assertEqual(results["locations"], fresh["locations"])

    def test_previous_file_must_be_a_results_file(self):
        with self.assertRaises(geo.GeocodeError):
            self.go(previous={"format": "something else"})


class InputTests(Base):
    def test_points_file_is_read_strictly(self):
        good = json.dumps(LA_PLAZA)
        broken = dict(LA_PLAZA, attributes={k: v for k, v in LA_PLAZA["attributes"].items()
                                            if k != "date_acq"})
        clash = json.loads(good)
        clash["geometry"]["y"] = 26.19
        cases = {
            "not json": [good, "{nope"],
            "nan": [good, good.replace("26.18446902415078", "NaN")],
            "missing field": [json.dumps(broken)],
            "no attributes": [json.dumps({"geometry": {"x": 1, "y": 2}})],
            "clashing objectid": [good, json.dumps(clash)],
            "nothing usable": [""],
        }
        for name, lines in cases.items():
            with self.subTest(name), self.assertRaises(geo.GeocodeError):
                self.go(pts=self.write_points(lines=lines))

    def test_repeats_and_other_counties_are_counted_not_matched(self):
        other = feature(4001, 2200, "10TH", predir="S", postyp="ST", fips=48201)
        lines = [json.dumps(row) for row in points()] + [json.dumps(LA_PLAZA), json.dumps(other)]
        results, _ = self.go(pts=self.write_points(lines=lines))
        stats = results["summary"]["points"]
        self.assertEqual(stats["duplicates"], 1)
        self.assertEqual(stats["skipped"], {"outside_counties": 1})
        self.assertEqual(stats["features"], 22)
        self.assertEqual(stats["indexed"], 20)
        self.assertEqual(self.address(results, "A01")["status"], "exact")

    def test_catalog_and_date_are_checked(self):
        cat = catalog()
        cat["restaurants"].append(dict(cat["restaurants"][0]))
        with self.assertRaises(geo.GeocodeError):
            self.go(cat=cat)
        with self.assertRaises(geo.GeocodeError):
            self.go(cat={"restaurants": []})
        cat = self.write("catalog", catalog())
        with self.assertRaises(geo.GeocodeError):
            geo.run(cat, self.write_points(), self.path("results"), "18 Dec 2026")


class OutputTests(Base):
    def test_export_holds_only_shareable_fields(self):
        export = self.path("export")
        results, out = self.go(export=export, edition="synthetic edition")
        data = json.loads(export.read_text(encoding="utf-8"))
        self.assertEqual(data["format"], "valley-table-coordinates.v1")
        self.assertIn("TxGIO", data["attribution"])
        self.assertEqual(
            set(data["source"]), {"name", "license", "edition", "points_sha256"}
        )
        self.assertEqual(data["source"]["edition"], "synthetic edition")
        ids = [row["id"] for row in data["coordinates"]]
        self.assertEqual(ids, ["A01", "A02", "B01", "C01", "D01", "E01", "E02", "F01", "F02"])
        self.assertEqual(len(ids), results["summary"]["exportable"])
        flagged = self.address(results, "J01")
        self.assertEqual((flagged["status"], flagged["needs_review"]), ("exact", True))
        for row in data["coordinates"]:
            self.assertEqual(
                set(row),
                {"id", "lat", "lon", "status", "accuracy", "basis", "provenance", "checked",
                 "source_updated", "source_acquired"},
            )
            self.assertEqual((row["status"], row["basis"]), ("exact", "txgio_address_point"))
            self.assertIsNone(row["provenance"])
        text = export.read_text(encoding="utf-8")
        for private in ('"street"', "candidates", "reviewer", '"note"', "objectid",
                        "full_addr", "S03", "K04C", "Synthetic ECD", "restaurant_ids"):
            self.assertNotIn(private, text)
        for path in (out, export):
            self.assertNotIn(str(self.dir), path.read_text(encoding="utf-8"))

    def test_export_needs_a_stated_edition(self):
        export = self.path("export")
        for edition in (None, " "):
            with self.subTest(edition), self.assertRaises(geo.GeocodeError):
                self.go(export=export, edition=edition)
        self.assertFalse(export.exists())

    def test_export_marks_manual_estimates_and_confirmed_points(self):
        export = self.path("export")
        rows = [
            estimate("4401 W Expy 83", "McAllen", 26.19, -98.27),
            estimate("700 N Ware Rd", "McAllen", 26.2101, -98.2861, accuracy="approximate",
                     source="Synthetic Texas point 1018", benchmark="Synthetic city boundary"),
            review("1300 Trenton Rd", "McAllen", "confirm", objectid=1019,
                   lat=26.2671, lon=-98.2401),
        ]
        self.go(export=export, reviews=rows, edition="synthetic edition")
        text = export.read_text(encoding="utf-8")
        by_id = {item["id"]: item for item in json.loads(text)["coordinates"]}
        row = by_id["G01"]
        self.assertEqual((row["status"], row["basis"]), ("approximate", "manual_street_range"))
        self.assertEqual(row["accuracy"], "street_range")
        self.assertEqual(
            row["provenance"],
            {"source": "synthetic range estimate", "benchmark": "synthetic benchmark 2026"},
        )
        self.assertIsNone(row["source_updated"])
        self.assertIsNone(row["source_acquired"])
        self.assertNotIn("not TxGIO", json.loads(text)["manual_note"])
        inferred = by_id["J02"]
        self.assertEqual((inferred["status"], inferred["basis"]), ("approximate", "manual_approximate"))
        self.assertEqual(inferred["provenance"], {"source": "Synthetic Texas point 1018",
                                                 "benchmark": "Synthetic city boundary"})
        self.assertEqual((by_id["K01"]["status"], by_id["K01"]["basis"]),
                         ("exact", "txgio_address_point"))
        self.assertNotIn("J01", by_id)
        self.assertTrue(all(item["basis"] == "txgio_address_point"
                            for item in by_id.values() if item["status"] == "exact"))
        for private in ("synthetic operator", "synthetic check", "Expy", "Trenton"):
            self.assertNotIn(private, text)

    def test_command_line_writes_once_and_never_overwrites(self):
        cat = self.write("catalog", catalog())
        pts = self.write_points()
        out = self.path("results")
        argv = ["--catalog", str(cat), "--points", str(pts), "--out", str(out),
                "--as-of", AS_OF]
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.assertEqual(geo.main(argv), 0)
        self.assertEqual(json.loads(stdout.getvalue())["locations"], 21)
        before = out.read_bytes()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            self.assertEqual(geo.main(argv), 1)
        self.assertIn("output already exists", stderr.getvalue())
        self.assertEqual(out.read_bytes(), before)
        self.assertNotIn(str(self.dir), stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
