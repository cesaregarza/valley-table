"use strict";
// Tests for site/list.js, the home page's list logic. Run with: node --test tests/list.test.js
const assert = require("node:assert/strict");
const { test } = require("node:test");
const path = require("node:path");

const list = require(path.join(__dirname, "..", "site", "list.js"));
const { districts } = require("../research/districts.json");
const { restaurants } = require("../site/data.json");

const place = (key, kinds, tier, checked = false) => ({ key, kinds, tier, checked });
const picks = (food = [], price = [], menus = false) => ({ food: new Set(food), price: new Set(price), menus });

test("browser districts follow the reviewed addresses and stable links", () => {
  const ids = new Set(), branches = new Set();
  const guide = new Map(restaurants.map((r) => [r.id, r]));
  assert.deepEqual(list.districts, districts.map(({ id, name, city, branches }) => ({
    id, name, city, branches: branches.map((b) => [b.id, b.street]),
  })), "Run python3 -IB research/build_districts.py after a district review");
  for (const area of districts) {
    assert.match(area.id, /^[a-z0-9]+(-[a-z0-9]+)*$/);
    assert.ok(!ids.has(area.id) && area.name && area.city && area.anchor && area.boundary && area.links.length);
    ids.add(area.id);
    for (const branch of area.branches) {
      assert.ok(!branches.has(branch.id), branch.id);
      branches.add(branch.id);
      assert.equal(list.districtFor(guide.get(branch.id)), area.id, branch.name + " needs address review");
    }
  }
  assert.equal(restaurants.filter((r) => list.districtFor(r)).length, branches.size);
  assert.deepEqual(districts.map((d) => [d.id, d.branches.length]), [
    ["palms-crossing", 6], ["la-plaza", 8], ["10th-dove", 8], ["10th-auburn", 9],
    ["mercado-district", 5], ["downtown-mcallen", 7], ["arts-district", 4], ["10th-central", 7],
    ["west-expressway", 4], ["downtown-brownsville", 6], ["downtown-harlingen", 4],
    ["west-griffin", 5], ["south-jackson", 5], ["downtown-port-isabel", 4],
  ]);
  assert.equal(branches.size, 82);
});

test("shared addresses keep separate tenants and a refresh never infers membership", () => {
  const plaza = restaurants.filter((r) => list.districtFor(r) === "la-plaza");
  assert.equal(plaza.filter((r) => r.street.startsWith("2200 S 10th St")).length, 7);
  assert.ok(plaza.some((r) => r.id === "V4c7f38c605")); // Logan’s on the ring road
  const branch = restaurants.find((r) => r.id === "M1832");
  assert.equal(list.districtFor({ ...branch, name: "Renamed", price: 42 }), "palms-crossing");
  for (const change of [{ id: "new tenant" }, { city: "Pharr" }, { street: "3300 W Expy 83 Ste 1235" }, { street: "" }]) {
    assert.equal(list.districtFor({ ...branch, ...change }), "");
  }
  // Costa Messa now belongs to a separate area west of Palms Crossing.
  assert.equal(list.districtFor(restaurants.find((r) => r.id === "R24")), "west-expressway");
  for (const id of ["V673ec93172", "M1302", "M1911", "Vdc3cc736a7"]) {
    assert.equal(list.districtFor(restaurants.find((r) => r.id === id)), "");
  }
});

test("only reviewed locations with unchanged IDs, streets and cities receive distances", () => {
  const known = restaurants.filter(list.pointFor);
  const points = known.map(list.pointFor);
  assert.equal(restaurants.length, 546);
  assert.equal(points.length, 386);
  assert.equal(points.filter((p) => p.status === "approximate").length, 129);
  assert.equal(points.filter((p) => p.accuracy === "site").length, 257);
  assert.equal(points.filter((p) => p.accuracy === "inferred_city").length, 28);
  assert.equal(points.filter((p) => p.accuracy === "street_range").length, 101);
  assert.equal(new Set(points.map((p) => [p.lat, p.lon].join())).size, 353);
  assert.equal(known.filter(list.districtFor).length, 74);
  for (const b of known) {
    const point = list.pointFor(b);
    assert.ok(point.lat > 25 && point.lat < 27 && point.lon > -100 && point.lon < -97);
    assert.equal(list.pointFor({ ...b, name: "Renamed", price: null }), point);
    assert.equal(list.pointFor({ ...b, id: "new tenant" }), null);
    assert.equal(list.pointFor({ ...b, street: b.street + " " }), null);
    assert.equal(list.pointFor({ ...b, city: b.city.toLowerCase() }), null);
  }
  for (const id of ["M1832", "V854541dc82", "V083afaeb17"]) {
    const b = restaurants.find((r) => r.id === id);
    assert.ok(list.districtFor(b));
    assert.equal(list.pointFor(b), null);
  }
});

test("a one-time position must be fresh, plausible and sufficiently precise", () => {
  const now = Date.now();
  const coords = { latitude: 26.18, longitude: -98.23, accuracy: 5 };
  const check = (change, timestamp = now) => list.positionError({ coords: { ...coords, ...change }, timestamp }, now);
  assert.equal(check({}), "");
  assert.equal(check({ accuracy: 0 }), "");
  assert.ok(list.positionError(null, now));
  for (const timestamp of [null, NaN, now - 60001, now + 1, String(now)]) assert.ok(check({}, timestamp));
  for (const fields of [{ latitude: 91 }, { longitude: -181 }, { latitude: NaN }, { longitude: null },
    { accuracy: -1 }, { accuracy: undefined }, { accuracy: Infinity }, { accuracy: 1001 }]) assert.ok(check(fields));
});

test("unrounded straight-line miles include the boundary and exclude unlocated branches", () => {
  const here = { latitude: 26.184469, longitude: -98.236289 };
  assert.equal(list.milesBetween(here, { lat: here.latitude, lon: here.longitude }), 0);
  assert.ok(Math.abs(list.milesBetween(here, { lat: 26.1941, lon: -98.232078 }) - 0.71482) < 0.00001);
  const branch = (id, key, tier) => ({ id, key, tier, kinds: ["tacos"], menus: 1, district: "center" });
  const records = [branch("far", "A", 0), branch("near", "A", 1), branch("outside", "B", 1), branch("unknown", "C", 1)];
  const nearby = { radius: 5, miles: new Map([["far", 5], ["near", 4.999], ["outside", 5.001]]) };
  const active = { ...picks(["tacos"], [], true), district: "center", nearby };
  const pool = list.searchPool(records, null);
  assert.deepEqual(list.matching(pool, active).map((p) => p.id), ["far", "near"]);
  assert.equal(list.countChoice(pool, active, "price", 1), 1);
  assert.equal(list.countChoice(pool, active, "district", ""), 1);
  assert.equal(list.countChoice(pool, { ...active, nearby: null }, "district", ""), 3);
  const suggestions = records.map((it) => ({ it }));
  assert.deepEqual(list.similarMatches(suggestions, active).map((p) => p.it.id), ["near"]);
  assert.deepEqual(list.similarMatches(suggestions, { ...active, price: new Set([0]) }).map((p) => p.it.id), ["far"]);
  assert.deepEqual(list.similarMatches(suggestions, picks()).map((p) => p.it.id), ["far", "outside", "unknown"]);
});

test("Taco Palenque branches must each satisfy district, search, food, price and menu picks", () => {
  const records = restaurants.filter((r) => r.brand === "Taco Palenque").map((r) => ({
    ...r, key: r.brand, kinds: ["tacos"], tier: list.tierOf(r.price, [10, 15, 25]),
    menus: r.menus?.length || 0, district: list.districtFor(r),
  }));
  const ids = new Set(records.map((it) => it.id));
  const found = { ids, places: ids, matches: new Map() };
  const pool = list.searchPool(records, found);
  const plaza = { ...picks(["tacos"]), district: "la-plaza" };
  const auburn = { ...picks(["tacos"], [1], true), district: "10th-auburn" };
  const matches = (p) => list.matching(pool, p).map(({ it }) => it.id);
  assert.equal(matches(picks()).length, records.length);
  assert.equal(list.restaurants(pool), 1);
  assert.deepEqual(matches(plaza), ["V74f64ce9a0"]);
  assert.deepEqual(matches(auburn), ["Vd522fb7f8d"]);
  assert.deepEqual(matches({ ...auburn, district: "la-plaza" }), []);
  assert.deepEqual(matches({ ...auburn, food: new Set(["pizza"]) }), []);
  assert.equal(list.countChoice(pool, plaza, "menus"), 0);
  assert.equal(list.countChoice(pool, auburn, "district", "la-plaza"), 0);
  assert.equal(list.countChoice(pool, auburn, "district", ""), 1);
  assert.equal(list.countChoice(pool, plaza, "district", "10th-auburn"), 1);
  const dishes = records.map((it) => ({ it }));
  assert.equal(list.similarMatches(dishes, picks()).length, 1);
  assert.deepEqual(list.similarMatches(dishes, plaza).map(({ it }) => it.id), matches(plaza));
  assert.deepEqual(list.similarMatches(dishes, auburn).map(({ it }) => it.id), matches(auburn));
  ids.delete("Vd522fb7f8d");
  assert.deepEqual(list.matching(list.searchPool(records, found), auburn), []);
});

// Six ramen places, five of them Mexican, as in the guide: most ramen here is birria ramen.
const POOL = [
  place("i:taqueria-1", ["mexican", "ramen", "tacos"], 0, true),
  place("i:taqueria-2", ["mexican", "ramen", "tacos"], 1),
  place("i:taqueria-3", ["mexican", "ramen"], 1),
  place("b:Birria Co", ["mexican", "ramen"], 1),
  place("b:Birria Co", ["mexican", "ramen"], 1), // a second location of the same brand
  place("i:fusion", ["mexican", "asian", "ramen"], 2, true),
  place("i:sushi", ["asian", "ramen", "japanese"], 2, true),
  place("i:tacos-only", ["mexican", "tacos"], 0),
  place("i:mariscos", ["mexican", "seafood"], 2),
  place("i:steak", ["american"], 3, true),
  place("i:unpriced", ["american"], null),
];

test("with no picks every location fits and brands count once", () => {
  assert.equal(list.matching(POOL, picks()).length, POOL.length);
  assert.equal(list.restaurants(POOL), POOL.length - 1);
});

test("several food picks are a union, never a sum", () => {
  const ramen = list.countChoice(POOL, picks(), "food", "ramen");
  const mexican = list.countChoice(POOL, picks(), "food", "mexican");
  assert.deepEqual([ramen, mexican], [6, 7]);
  const both = list.restaurants(list.matching(POOL, picks(["ramen", "mexican"])));
  assert.equal(both, 8); // the seven Mexican restaurants and the one sushi bar
  assert.notEqual(both, ramen + mexican);
});

test("a choice is counted inside the picks of every other facet", () => {
  // Seafood alone, then seafood once a price tier is picked.
  assert.equal(list.countChoice(POOL, picks(), "food", "seafood"), 1);
  assert.equal(list.countChoice(POOL, picks([], [0]), "food", "seafood"), 0);
  // A price tier is counted inside the food pick and the menu pick.
  assert.equal(list.countChoice(POOL, picks(["ramen"]), "price", 1), 3);
  assert.equal(list.countChoice(POOL, picks(["ramen"], [], true), "price", 1), 0);
  assert.equal(list.countChoice(POOL, picks(["ramen"], [2]), "menus"), 2);
});

test("a facet's own picks do not narrow its counts", () => {
  // With Asian picked, the number beside Mexican is still every Mexican restaurant.
  assert.equal(list.countChoice(POOL, picks(["asian"]), "food", "mexican"), 7);
  // With one tier picked, the other tiers keep their own numbers.
  assert.equal(list.countChoice(POOL, picks([], [0]), "price", 2), 3);
});

test("each number equals the list that choice gives", () => {
  for (const [food, price] of [[["ramen"], 1], [["mexican"], 2], [[], 0]]) {
    const shown = list.restaurants(list.matching(POOL, picks(food, [price])));
    assert.equal(list.countChoice(POOL, picks(food), "price", price), shown);
  }
});

test("a place with no price sits in no tier", () => {
  assert.equal(list.matching(POOL, picks([], [0, 1, 2, 3])).some((it) => it.tier === null), false);
  assert.equal(list.matching(POOL, picks()).some((it) => it.tier === null), true);
});

test("checked menus use place evidence for places, matching dishes for everything else", () => {
  const records = ["sample", "dish", "name", "city", "street", "unchecked"].map((id) =>
    ({ id, key: id, menus: id === "unchecked" ? 0 : 3, kinds: [], tier: 1 }));
  const found = {
    ids: new Set(records.map((it) => it.id)),
    matches: new Map([
      ["sample", { items: [{ anchor: "" }] }],
      ["dish", { items: [{ anchor: "dish-0123456789abcdef" }] }],
    ]),
  };
  const checked = () => list.matching(list.searchPool(records, found), picks([], [], true)).map((p) => p.key);
  assert.deepEqual(checked(), ["dish"]); // older reply without place evidence
  found.places = new Set(["name", "city", "street", "unchecked"]);
  found.exact = new Set(["name"]);
  assert.deepEqual(checked(), ["dish", "name", "city", "street"]);
  assert.equal(list.countChoice(list.searchPool(records, found), picks(), "menus"), 4);
  assert.equal(list.checkedHit(found, "name"), false);
  assert.equal(list.checkedHit(found, "sample"), false);
  const order = () => [...found.ids].sort((a, b) => list.searchRank(found, a) - list.searchRank(found, b));
  assert.deepEqual(order(), ["name", "dish", "sample", "city", "street", "unchecked"]);
  found.exact.clear();
  assert.deepEqual(order(), ["dish", "sample", "name", "city", "street", "unchecked"]);
});

test("similar dishes follow changing restaurant picks without changing the cached answer", () => {
  const dishes = POOL.map((it) => ({ it, m: { price: 1 } }));
  assert.equal(list.similarMatches(dishes, picks([], [0])).length, 2);
  assert.equal(list.similarMatches(dishes, picks(["ramen"], [0], true)).length, 1);
  assert.equal(list.similarMatches(dishes, picks(["american"], [0])).length, 0);
  assert.equal(list.similarMatches(dishes, picks(["american"], [0, 1, 2, 3])).length, 1);
  // The two Birria Co locations produce one suggestion. A later pick still sees both.
  assert.deepEqual(list.similarMatches(dishes, picks()), dishes.filter((_, i) => i !== 4));
  assert.equal(dishes.length, POOL.length);
});

test("query hints offer guide tiers, moods, cities and listed hours", () => {
  const hint = (q) => list.searchHint(q, [10, 15, 25], { date: "Date night" });
  assert.deepEqual(hint(" tacos UNDER $10 "), { q: "tacos", price: [0] });
  assert.deepEqual(hint("tacos $10"), { q: "tacos", price: [0] });
  assert.deepEqual(hint("wings under $15"), { q: "wings", price: [0, 1] });
  assert.deepEqual(hint("$$"), { q: "", price: [1] });
  assert.deepEqual(hint("pizza under $12"), { q: "pizza", price: [] });
  assert.deepEqual(hint("date   Night"), { mood: "date" });
  assert.deepEqual(hint("tacos near me"), { q: "tacos", city: true, hours: false });
  assert.deepEqual(hint("tacos near  ME"), { q: "tacos", city: true, hours: false });
  assert.deepEqual(hint("tacos AROUND  here"), { q: "tacos", city: true, hours: false });
  assert.equal(list.withoutLocationHint("tacos near  ME open now"), "tacos open now");
  assert.equal(list.withoutLocationHint("tacos near Mercedes"), "tacos near Mercedes");
  assert.deepEqual(hint("open now near me"), { q: "", city: true, hours: true });
  assert.deepEqual(hint("pizza open now in Pharr"), { q: "pizza in Pharr", city: false, hours: true });
  assert.equal(hint("tacos 10th Street"), null);
  assert.equal(hint("Near Mercedes"), null);
  assert.equal(hint("hamburger"), null);
});

// The page's picks while the Brunch mood is shown.
const inMood = (more = {}) => ({ q: "", ...picks(), mood: "brunch", ...more });

test("a mood holds on its own or with a district", () => {
  assert.equal(list.moodKept(inMood()), "brunch");
  assert.equal(list.moodKept(inMood({ district: "10th-dove" })), "brunch");
  assert.equal(list.moodKept({ q: "", ...picks(), mood: "" }), "");
});

test("a search typed while a mood is shown leaves the mood", () => {
  assert.equal(list.moodKept(inMood({ q: "brisket" })), "");
});

test("a kind picked under the search box while a mood is shown leaves the mood", () => {
  assert.equal(list.moodKept(inMood({ food: new Set(["ramen"]) })), "");
});

test("a price or a checked-menu pick beside a mood leaves the mood", () => {
  assert.equal(list.moodKept(inMood({ price: new Set([1]) })), "");
  assert.equal(list.moodKept(inMood({ menus: true })), "");
});

test("tiers come from the unrounded price and the server's limits", () => {
  const limits = [10, 15, 25];
  const cases = [[0, 0], [9.99, 0], [10, 1], [14.6, 1], [15, 2], [24.99, 2], [25, 3], [180, 3], [null, null]];
  for (const [price, tier] of cases) assert.equal(list.tierOf(price, limits), tier, String(price));
  assert.deepEqual(list.tiers(limits), [
    { signs: "$", range: "under $10", long: "under $10" },
    { signs: "$$", range: "$10–15", long: "$10 to $15" },
    { signs: "$$$", range: "$15–25", long: "$15 to $25" },
    { signs: "$$$$", range: "$25 up", long: "$25 and up" },
  ]);
});

test("typed text finds groups and kinds by the start of a word", () => {
  const tree = [
    { id: "asian", label: "Asian", kinds: [{ id: "ramen", label: "Ramen" }, { id: "japanese", label: "Japanese and sushi" }] },
    { id: "breakfast", label: "Breakfast", kinds: [{ id: "pancakes", label: "Pancakes and waffles" }] },
    { id: "italian", label: "Italian", kinds: [{ id: "pasta", label: "Pasta" }, { id: "pizza-places", label: "Pizza places" }] },
    { id: "noodles", label: "Noodles", kinds: [{ id: "pasta", label: "Pasta" }, { id: "ramen", label: "Ramen" }] },
  ];
  assert.deepEqual(list.suggest(tree, "pa"), [
    { id: "pancakes", label: "Pancakes and waffles", groups: ["Breakfast"] },
    { id: "pasta", label: "Pasta", groups: ["Italian", "Noodles"] },
  ]);
  // A label that starts with the text comes before one that holds it in a later word.
  assert.deepEqual(list.suggest(tree, "su").map((hit) => hit.id), ["japanese"]);
  assert.deepEqual(list.suggest(tree, "p").map((hit) => hit.id), ["pancakes", "pasta", "pizza-places"]);
  assert.deepEqual(list.suggest(tree, "Así").map((hit) => hit.id), ["asian"]);
  assert.deepEqual(list.suggest(tree, "waffles pan").map((hit) => hit.id), ["pancakes"]);
  assert.deepEqual(list.suggest(tree, "  "), []);
  assert.deepEqual(list.suggest(tree, "zzz"), []);
});
