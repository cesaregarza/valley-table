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
  assert.deepEqual(errors, []);
  await page.close();
  console.log((phone ? "Phone" : "Desktop") + " diner checks passed");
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
