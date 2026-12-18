"use strict";
// Tests for site/list.js, the home page's list logic. Run with: node --test tests/list.test.js
const assert = require("node:assert/strict");
const { test } = require("node:test");
const path = require("node:path");

const list = require(path.join(__dirname, "..", "site", "list.js"));

const place = (key, kinds, tier, checked = false) => ({ key, kinds, tier, checked });
const picks = (food = [], price = [], menus = false) => ({ food: new Set(food), price: new Set(price), menus });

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
  assert.deepEqual(list.similarMatches(dishes, picks()), dishes);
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
  assert.deepEqual(hint("open now near me"), { q: "", city: true, hours: true });
  assert.deepEqual(hint("pizza open now in Pharr"), { q: "pizza in Pharr", city: false, hours: true });
  assert.equal(hint("tacos 10th Street"), null);
  assert.equal(hint("Near Mercedes"), null);
  assert.equal(hint("hamburger"), null);
});

// The page's picks while the Brunch mood is shown: choosing a mood clears everything else.
const inMood = (more = {}) => ({ q: "", ...picks(), mood: "brunch", ...more });

test("a mood holds while nothing else is asked for", () => {
  assert.equal(list.moodKept(inMood()), "brunch");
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
