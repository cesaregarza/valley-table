"use strict";
// Optional browser checks against the local, keyless server. See README.
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const origin = "http://127.0.0.1:" + Number(process.argv[2] || 8080);

async function exercise(browser, phone) {
  const page = await browser.newPage({
    viewport: phone ? { width: 390, height: 844 } : { width: 1440, height: 915 },
    isMobile: phone, hasTouch: phone,
  });
  page.setDefaultTimeout(8000);
  const errors = [], requests = [];
  let delay = false;
  let liveGuide = null;
  page.on("pageerror", (err) => errors.push(err.message));
  await page.route("**/*", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== origin) return route.abort();
    if (url.pathname === "/api/guide" && liveGuide) return route.fulfill({ json: liveGuide });
    if (url.pathname === "/api/explore") {
      const body = request.postDataJSON();
      requests.push(body);
      if (liveGuide) return route.fulfill({ json: { status: "ok", direct: [], related: [] } });
      if (!body.vibe && body.local !== true) return route.abort();
    }
    if (delay && url.pathname === "/api/search") await new Promise((resolve) => setTimeout(resolve, 250));
    await route.continue();
  });
  const at = (selector) => page.locator(selector);
  const settle = () => page.waitForFunction(() => !document.querySelector("#q:disabled, [aria-busy=true]"));
  const go = async (query = "") => {
    await page.goto(origin + "/" + query);
    await settle();
  };
  const title = () => at("#list-title").innerText();
  const position = () => page.evaluate(() => scrollY);
  const center = (a) => a.evaluate((el) => el.scrollIntoView({ block: "center" }));
  const back = async (a) => {
    await center(a);
    const y = await position(), href = await a.getAttribute("href");
    const rows = await at("#list > li").count(), open = await at("details[open]").count();
    await a.click();
    await page.waitForURL(origin + href);
    delay = true;
    await page.goBack();
    await settle();
    delay = false;
    assert.equal(await at("#list > li").count(), rows);
    assert.equal(await at("details[open]").count(), open);
    assert.equal(await a.getAttribute("href"), href);
    assert.ok(await a.evaluate((el) => el === document.activeElement), href);
    assert.ok(Math.abs(y - await position()) < 12, "Back should restore the previous scroll position");
  };

  const startArea = at("#start").getByRole("combobox", { name: "Food district" });
  const area = at("#side").getByRole("combobox", { name: "Food district" });
  const branches = (list = "#list") => at(list + " .entry > a").evaluateAll((rows) => rows.map((a) => a.dataset.id));
  await go();
  await startArea.press("ArrowDown");
  assert.equal(await startArea.inputValue(), "palms-crossing");
  assert.match(await startArea.locator("option:checked").innerText(), /Palms Crossing, McAllen \(6\)/);
  await at("#start [data-tier='2']").click();
  await at("#start [data-act=food-open]").click();
  await at("#food-q").fill("Mexican");
  await at("#food-hits [data-id=mexican]").click();
  await at("#food-show").click();
  const shared = page.url();
  const params = new URL(shared).searchParams;
  assert.equal(params.get("district"), "palms-crossing");
  assert.equal(params.get("food"), "mexican");
  assert.equal(params.get("price"), "3");
  assert.deepEqual(await branches(), ["M1832"]);
  assert.equal(await at("#shown").innerText(), "1 result shown");
  await back(at("#list .entry > a"));
  assert.equal(page.url(), shared);
  await page.reload();
  await settle();
  assert.equal(await area.inputValue(), "palms-crossing");
  assert.deepEqual(await branches(), ["M1832"]);
  await at("#widen [data-drop=all]").click();
  assert.equal(await area.inputValue(), "");
  assert.equal(new URL(page.url()).search, "?show=all");

  await go("?district=la-plaza");
  assert.equal((await branches()).length, 8);
  await at("#q").fill("Taco Palenque");
  await at("#q").press("Enter");
  await settle();
  // The exact name leads. Palenque Grill also has a matching menu item here.
  assert.deepEqual(await branches(), ["V74f64ce9a0", "V8357c25ec0"]);
  assert.equal(await at("#list .branches").count(), 0);
  await area.selectOption("10th-auburn");
  await at("#sort").selectOption("price");
  assert.deepEqual(await branches(), ["Vd522fb7f8d"]);
  await back(at("#list .entry > a"));
  assert.equal(await area.inputValue(), "10th-auburn");
  if (phone) {
    await at("#chip-price").tap();
    await at("#narrow .district select").selectOption("la-plaza");
    await at("#narrow [data-act=close]").tap();
    assert.equal(await area.inputValue(), "10th-auburn");
    assert.deepEqual(await branches(), ["Vd522fb7f8d"]);
  }
  await area.selectOption("");
  assert.ok(await at("#list .branches").count());
  await go("?district=palms-crossing&price=1");
  assert.deepEqual(await branches(), []);
  await at("#widen [data-drop=district]").click();
  assert.equal(new URL(page.url()).search, "?price=1");
  assert.ok((await branches()).length > 0);
  await go("?district=unknown&food=ramen");
  assert.equal(await area.inputValue(), "");
  assert.ok((await branches()).length > 0);

  for (const key of ["Enter", "Space", "click"]) {
    await go();
    await at("#q").fill("ram");
    const ramen = at("#suggest [data-id=ramen]");
    if (key === "click") await ramen.click();
    else {
      await page.keyboard.press("Tab");
      await page.keyboard.press("Tab");
      assert.ok(await ramen.evaluate((el) => el === document.activeElement));
      await page.keyboard.press(key);
    }
    await page.waitForURL(origin + "/?food=ramen");
    assert.ok(await at("#suggest").isHidden());
    assert.ok(await at("#list > li").count());
  }

  await go("?q=McAllen&menus=1");
  assert.ok(await at("#list > li").count());
  assert.doesNotMatch(await title(), /on a checked menu/);
  await go("?q=Palenque%20Grill&menus=1");
  assert.equal(await at("#list .card-name").first().innerText(), "Palenque Grill");
  await go("?q=Taco%20Palenque");
  assert.equal(await at("#list .card-name").first().innerText(), "Taco Palenque");
  assert.equal(await at("#list > li").first().locator(".dish-name").count(), 0);
  await at("#list .branches summary").first().click();
  await back(at(".branches[open] .branch-link").last());
  await at("#sort").selectOption("name");
  const names = await at("#list .card-name").allInnerTexts();
  assert.deepEqual(names, [...names].sort((a, b) => a.localeCompare(b, "en", { sensitivity: "base" })));

  await go("?q=tacos");
  await at("#more").click();
  await back(at("#list a.dish-name").last());
  if (phone) {
    const narrow = at("#narrow-open");
    await center(narrow);
    const y = await position();
    await narrow.tap();
    await at("#narrow [data-tier='0']").tap();
    await at("#narrow [data-act=close]").tap();
    assert.ok(Math.abs(y - await position()) < 12);
    assert.equal(new URL(page.url()).searchParams.get("price"), null);
    await narrow.tap();
    await at("#narrow [data-act=food-open]").tap();
    await at("#food-show").tap();
    assert.equal(await at("dialog[open]").count(), 0);
    assert.ok(Math.abs(y - await position()) < 12);
    await narrow.tap();
    await at("#narrow [data-tier='0']").tap();
    const expected = await at("#narrow-show").textContent();
    await at("#narrow-show").tap();
    assert.ok((await title()).startsWith(expected.replace("Show ", "")));
    assert.ok(await at("#list-title").evaluate((el) => el === document.activeElement && el.getBoundingClientRect().top >= 0));
    assert.ok(await at("#list .card-name").first().evaluate((el) => el.getBoundingClientRect().bottom < innerHeight));
    await go("?q=tacos");
    await narrow.tap();
    await at("#narrow [data-act=food-open]").tap();
    await at("#food-q").fill("pizza");
    await at("#food [data-act=words]").tap();
    await settle();
    assert.equal(await at("dialog[open]").count(), 0);
    assert.match(await title(), /pizza/);
    assert.ok(await at("#list-title").evaluate((el) => el === document.activeElement && el.getBoundingClientRect().top >= 0));
    assert.ok(await at("#list .card-name").first().evaluate((el) => el.getBoundingClientRect().bottom < innerHeight));
  }

  for (const q of ["tacos under $10", "tacos $10", "$$"]) {
    await go("?q=" + encodeURIComponent(q));
    assert.equal(await at("#list > li").count(), 0);
    await at("#search-help button").click();
    await settle();
    assert.equal(new URL(page.url()).searchParams.get("price"), q === "$$" ? "2" : "1");
    assert.ok(await at("#list > li").count());
  }
  await go("?q=tacos%20near%20me%20open%20now");
  assert.match(await at("#search-help").innerText(), /listed hours/);
  await at("#search-help select").selectOption("Pharr");
  await at("#search-help button").click();
  assert.equal(new URL(page.url()).searchParams.get("q"), "tacos in Pharr");
  await go("?q=date%20night");
  assert.deepEqual(requests, []);
  await at("#search-help button").click();
  await settle();
  assert.deepEqual(requests, [{ vibe: "date" }]);
  assert.ok(await at("#list .dish-name").count());

  await go("?q=chicken%20burger&price=1");
  assert.doesNotMatch(await at("#similar-text").innerText(), /OpenAI|TypeSafe/);
  await at("#similar-ask").click();
  await at("#similar-list .dish-name").first().waitFor();
  const ids = await at("#similar-list .entry > a").evaluateAll((rows) => rows.map((a) => a.dataset.id));
  const guide = await (await fetch(origin + "/api/guide")).json();
  for (const id of ids) {
    const it = guide.restaurants.find((r) => r.id === id);
    assert.ok(it.price !== null && it.price < guide.limits[0]);
  }
  await back(at("#similar-list a.dish-name").first());
  assert.deepEqual(requests, [{ vibe: "date" }, { local: true, query: "chicken burger" }]);

  await area.selectOption("10th-dove");
  assert.deepEqual(await branches("#similar-list"), ["M1101"]);
  await area.selectOption("la-plaza");
  assert.deepEqual(await branches("#similar-list"), []);
  assert.equal(requests.length, 2);
  await go();
  await startArea.selectOption("10th-auburn");
  await at("#start [data-vibe=comfort]").click();
  await settle();
  assert.deepEqual(await branches(), ["M2091"]);
  await area.selectOption("10th-dove");
  assert.deepEqual(await branches(), ["R28"]);
  assert.equal(new URL(page.url()).search, "?mood=comfort&district=10th-dove");
  assert.deepEqual(requests.slice(2), [{ vibe: "comfort" }]);

  // Simulate an older guide and one with both providers. Intercept every Explore POST.
  for (const typesafe of [false, true]) {
    liveGuide = { ...guide, explore: true };
    if (typesafe) liveGuide.typesafe = true;
    else delete liveGuide.typesafe;
    const before = requests.length;
    await go("?q=chicken%20burger");
    const text = await at("#similar-text").innerText();
    assert.ok(await at("#similar-text").isVisible());
    assert.match(text, /OpenAI/);
    assert.equal(text.includes("TypeSafe"), typesafe);
    assert.equal(requests.length, before);
    await at("#similar-ask").click();
    await at("#similar-ask").waitFor({ state: "hidden" });
    const body = { query: "chicken burger" };
    if (typesafe) body.typesafe = true;
    assert.deepEqual(requests.slice(before), [body]);
  }
  liveGuide = null;
  await exerciseNearby(page, go, settle);

  // A location can move between releases even when its public ID stays the same.
  liveGuide = { ...guide, restaurants: guide.restaurants.map((r) =>
    r.id === "V74f64ce9a0" ? { ...r, street: "Moved" } : r) };
  await go("?q=Taco%20Palenque");
  await at("#around-here").click();
  await page.evaluate(() => window.fixes[0].ok(window.positionAtMall()));
  assert.match(await at("#nearby-status").textContent(), /385 of 546/);
  assert.equal(await at('#list [data-id="V74f64ce9a0"]').count(), 0);
  assert.equal(await at('#list [data-key="b:Taco Palenque"] > a').getAttribute("data-id"), "V207defc5fd");
  assert.deepEqual(errors, []);
  await page.close();
  console.log((phone ? "Phone" : "Desktop") + " diner checks passed");
}

async function exerciseNearby(page, go, settle) {
  const at = (selector) => page.locator(selector);
  const locate = at("#around-here"), radius = at("#radius"), clear = at("#nearby-clear");
  const mall = { latitude: 26.184475, longitude: -98.236295, accuracy: 15 };
  // Use Chromium's location API first, so a restrictive response header would fail this check.
  await page.context().setGeolocation(mall);
  await page.context().grantPermissions(["geolocation"], { origin });
  await go();
  assert.ok(await radius.isHidden());
  await locate.press("Enter");
  await radius.waitFor();
  assert.equal(await radius.inputValue(), "5");
  assert.equal(await at("#sort").inputValue(), "nearest");
  assert.match(await at("#nearby-status").textContent(), /straight-line.*386 of 546/);
  assert.equal(await at("#list > li > a .distance").first().textContent(), "<0.1 mi");
  assert.equal(new URL(page.url()).search, "?show=all");
  await clear.click();
  assert.equal(await at(".distance").count(), 0);

  // Now control timing, cancellation and browser failures. Each navigation starts with zero calls.
  await page.addInitScript((coords) => {
    window.fixes = [];
    window.positionAtMall = () => ({ coords, timestamp: Date.now() });
    Object.defineProperty(navigator, "geolocation", { value: {
      getCurrentPosition(ok, fail, options) { window.fixes.push({ ok, fail, options }); },
      watchPosition() { throw new Error("unexpected tracking"); },
    } });
  }, mall);
  const calls = () => page.evaluate(() => window.fixes.length);
  const succeed = (i = 0) => page.evaluate((i) => window.fixes[i].ok(window.positionAtMall()), i);
  await go("?district=palms-crossing");
  assert.equal(await calls(), 0);
  await locate.click();
  assert.equal(await clear.innerText(), "Cancel");
  await clear.click();
  await locate.click();
  await succeed(0);
  assert.ok(await radius.isHidden());
  await succeed(1);
  assert.equal(await at("#list > li").count(), 0);
  assert.match(await at("#list-sub").innerText(), /turn off/i);
  await at('#widen [data-drop="nearby"]').click();
  assert.equal(await at("#list > li").count(), 6);
  assert.equal(await at("#side .district select").inputValue(), "palms-crossing");
  for (const [code, message] of [[1, /denied/], [2, /unavailable/], [3, /timed out/]]) {
    await locate.click();
    await page.evaluate((code) => window.fixes.at(-1).fail({ code }), code);
    assert.match(await at("#nearby-status").textContent(), message);
    assert.equal(await at("#list > li").count(), 6);
    assert.ok(await radius.isHidden());
  }

  await go("?q=Taco%20Palenque");
  const requests = [];
  page.on("request", (request) => {
    // Chromium may finish fetching the favicon after the guide is ready.
    if (request.method() === "GET" && request.url() === origin + "/favicon.svg") return;
    requests.push([request.url(), request.postData()]);
  });
  await locate.click();
  await succeed();
  const chain = at('#list [data-key="b:Taco Palenque"]');
  const members = () => chain.locator(".branch-link").evaluateAll((rows) => rows.map((a) => a.dataset.id));
  // Palenque Grill has a dish match at the same civic point. The exact name wins this tie.
  assert.equal(await at("#list .entry > a").first().getAttribute("data-id"), "V74f64ce9a0");
  assert.equal(await chain.locator(":scope > a").getAttribute("data-id"), "V74f64ce9a0");
  assert.deepEqual(await members(), ["V74f64ce9a0", "V207defc5fd", "V65e7748d4b", "V4cff7f6c5c"]);
  assert.match(await chain.locator(".branch-facts .distance").last().textContent(), /estimated site/);
  await radius.selectOption("1");
  assert.deepEqual(await members(), ["V74f64ce9a0", "V207defc5fd"]);
  await radius.selectOption("10");
  assert.equal((await members()).length, 6);
  await at("#sort").selectOption("price");
  assert.equal(await chain.locator(":scope > a").getAttribute("data-id"), "V74f64ce9a0");
  await at("#sort").selectOption("nearest");
  assert.equal(await calls(), 1);
  assert.equal(new URL(page.url()).search, "?q=Taco%20Palenque&sort=price");
  assert.deepEqual(await page.evaluate(() => [history.state, localStorage.length, sessionStorage.length]), [null, 0, 0]);
  assert.deepEqual(requests, []);
  await page.reload();
  await settle();
  assert.ok(await radius.isHidden());
  assert.equal(await calls(), 0);
  assert.equal(await at("#sort").inputValue(), "price");
  await go("?q=tacos%20near%20%20me&price=2&menus=1");
  assert.equal(await calls(), 0);
  await locate.click();
  await succeed();
  await settle();
  assert.equal(new URL(page.url()).search, "?q=tacos&price=2&menus=1");
  assert.ok(await at("#list .distance").count());
  await clear.click();
  assert.equal(new URL(page.url()).search, "?q=tacos&price=2&menus=1");
  assert.equal(await at(".distance").count(), 0);
  await locate.click();
  await succeed(1);
  await at("#q").fill("burritos near Me");
  await page.waitForURL((url) => url.searchParams.get("q") === "burritos");
  assert.equal(await at("#q").inputValue(), "burritos near Me");
  await page.keyboard.type("rcedes");
  await at("#q").press("Enter");
  assert.equal(new URL(page.url()).searchParams.get("q"), "burritos near Mercedes");

  await go("?q=tacos%20around%20%20here");
  assert.equal(await calls(), 0);
  await locate.click();
  await succeed();
  await settle();
  assert.equal(new URL(page.url()).search, "?q=tacos");
  // The nearest branch has no checked taco hit. Others in the radius have one, so a
  // menu-first sort must include the chain in the checked group while keeping the closest address.
  await at("#sort").selectOption({ value: "" });
  const checked = Number.parseInt(await at("#list-sub").innerText(), 10);
  while (await at("#list > li").count() < checked && await at("#more").isVisible()) await at("#more").click();
  const keys = await at("#list > li").evaluateAll((items) => items.map((item) => item.dataset.key));
  assert.ok(keys.slice(0, checked).includes("b:Taco Palenque"));
  assert.equal(await chain.locator(":scope > a").getAttribute("data-id"), "V74f64ce9a0");

  // Keep replies fixed across three simulated positions. Neither changes to proximity nor
  // Back from a Similar result may send another request or store the local choice of branch.
  const traffic = [];
  const ids = ["M1601", "M2091", "M2282"];
  const related = ["V207defc5fd", "Vd522fb7f8d"].map((id) => ({
    id, item: { kind: "menu", dish: "Fixture", anchor: "dish-0123456789abcdef", source: "https://example.org/menu" },
  }));
  const query = "?q=fixture&price=2";
  await page.route(origin + "/api/search?q=fixture", (route) => {
    traffic.push(route.request().url());
    return route.fulfill({ json: { ids, places: ids } });
  });
  await page.route(origin + "/api/explore", (route) => {
    traffic.push(route.request().postDataJSON());
    return route.fulfill({ json: { status: "local", direct: [], related } });
  });
  await go(query);
  await locate.click();
  await succeed();
  await radius.selectOption("1");
  await at("#similar-ask").click();
  const result = at("#similar-list .entry > a");
  await result.waitFor();
  assert.equal(await result.getAttribute("data-id"), related[0].id);
  const update = async (latitude, longitude) => {
    await locate.click();
    await page.evaluate((coords) => window.fixes.at(-1).ok({ coords, timestamp: Date.now() }),
      { latitude, longitude, accuracy: 10 });
    assert.equal(new URL(page.url()).search, query);
  };
  await update(26.231053, -98.224764);
  assert.equal(await result.count(), 0);
  assert.match(await at("#similar-title").textContent(), /None of these suggestions fit within 1 mile/);
  assert.equal(await at("#list .entry > a").getAttribute("data-id"), "M2282");
  await update(26.27412, -98.21841);
  assert.equal(await result.getAttribute("data-id"), related[1].id);
  assert.deepEqual(traffic, [origin + "/api/search?q=fixture", { query: "fixture", local: true }]);
  await result.click();
  await page.waitForURL(origin + "/place/" + related[1].id);
  await page.goBack();
  await settle();
  assert.ok(await radius.isHidden());
  assert.equal(await result.getAttribute("data-id"), related[0].id);
  const saved = await page.evaluate(() => history.state);
  assert.deepEqual(Object.keys(saved), ["related"]);
  assert.deepEqual(saved.related.items.map((p) => p.id), related.map((p) => p.id));
  assert.equal(traffic.filter((request) => request.query).length, 1);
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROMIUM, chromiumSandbox: true });
  try {
    await exercise(browser, true);
    await exercise(browser, false);
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
