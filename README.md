# Valley Table

Valley Table is a guide to restaurants in McAllen and the Texas Rio Grande
Valley. This repository holds the web service, its tests, the offline menu
importer and the offline Explore index builder. The service and offline tools
use only the Python 3.13 standard library. The site uses plain JavaScript.

The guide data in `site/data.json` is a reviewed snapshot. It changes only
through a pull request, and the server never edits it.

## Running locally

```sh
python3 -IB site/server.py --host 127.0.0.1 --port 8080
```

The guide is then at <http://127.0.0.1:8080/>. With `--host 127.0.0.1` the
server accepts connections from this machine only. Without `--host` it listens
on every interface (`0.0.0.0`), and `--port` defaults to 8080. `--root` names
another directory to serve the site files from.

Two environment variables shape absolute links and the MCP origin check.
`PUBLIC_URL` is the base for restaurant links in MCP results and defaults to the
production address. `ALLOWED_ORIGINS` is a comma-separated list of origins that
may call `/mcp` from a browser and defaults to `PUBLIC_URL`. Explore accepts
requests only from pages on the `PUBLIC_URL` origin. For local testing set both
to `http://127.0.0.1:8080`.

`VALLEY_TABLE_OPENAI_KEY_FILE` turns on live Explore phrases with a valid index.
`VALLEY_TABLE_TYPESAFE_KEY_FILE` can additionally enable a relevance check of
the suggestions. Without either key the site works fully, and [Explore](#explore)
matches phrases locally against the guide's menus.

At startup the server reads every file it serves from a fixed allowlist, plus
the Explore index `site/menu.idx` and the configured key files.
After that it reads no files. Its only outbound network use is a live Explore
phrase, described below. Ordinary search, local phrases, mood buttons, place
pages and MCP never leave the server.

## Pages and endpoints

| Path | Method | Purpose |
| --- | --- | --- |
| `/` | GET | The guide home page |
| `/place/<id>` | GET | A complete HTML page for one restaurant |
| `/api/guide` | GET | Price tier limits and band counts, the median estimate, the food groups and one summary per restaurant, with hours for the current local day |
| `/api/search?q=…` | GET | Restaurants and menu items matching the query, including cooking method words |
| `/api/explore` | POST | Explore suggestions from checked menus, for one phrase or one mood |
| `/api/restaurants` | GET | The original data file, unchanged |
| `/mcp` | POST | The read-only MCP endpoint, unchanged |
| `/healthz` | GET | Liveness check |

`/api/guide` is the only list the page fetches. Each restaurant row carries
`menuCount`, the number of checked menu items on its page, which drives the
"With a checked menu" pick, and `kinds`, the ids of the food groups and kinds
it belongs to. Its `proof` maps each kind a dish put it in to what names that
dish there: `from` is `menu` for a checked item, with its `dish`, `price` and
`anchor`, `sample` for an earlier sample, with its `dish` and `price`, or `note`
when the row's own `food` line names it. The top-level `food` list is the
selector's tree, `limits` holds the upper bounds of the first three price
tiers, and the `explore` flag says whether live Explore phrases are on. The
`typesafe` flag says whether the optional relevance check is also available.

The search page sends ordinary queries to `/api/search`, which uses the same
matcher as the MCP `search_restaurants` tool without filters or paging. It
recognizes common street abbreviations such as N 10th St for North 10th
Street, TX or Texas after a known city, and plurals such as pizzas and
sandwiches. A method word such as fried, grilled or a la parrilla matches
only items whose source states that method for the main food of the dish.
Ordinary search stays local and never calls a provider.

The reply keeps `ids` in guide order and `matches` for menu evidence. Two
additional arrays of ids let the page distinguish how a place matched.
`places` covers searches satisfied by a name, brand, city or address.
`exact` identifies full restaurant or brand names. The page can also read an
older reply without these fields.

## Evidence and source links

A checked menu item is a dish read from a dated source: the restaurant's own
menu, a pickup menu, a delivery app or a public listing. Each one shows its
price when listed, any stated cooking methods, the kind of source, the day it
was checked and a link to that source. Older sample prices are labelled as
samples and never count as checked.

Every checked item on a place page has a stable anchor, `dish-` followed by 16
hex digits derived from its source, channel and dish name. Search and Explore
results link straight to that row, as `/place/<id>#dish-…`. The section of all
checked items keeps the anchor `#h-menus`. Every checked item is in the page
HTML, so a deep link works without JavaScript.

In `/api/search` results, a checked item adds `kind: "menu"`, its `dish`,
`methods`, `price`, `channel`, `source`, `checked` day and `anchor`. A sample
item has `kind: "sample"` and no anchor. The MCP tools and their schemas are
unchanged.

## Atmosphere notes

A record may carry an optional `atmosphere` object for its own address, shaped
as `{"note": "…", "checked": "YYYY-MM-DD", "sources": ["https://…"]}`. The note is
one short paraphrase of what diners report, written by the operator from
reviewed public pages. It holds no author names and no quoted reviews.

The server accepts a note of 12 to 280 characters with no control, line break
or invisible formatting characters, a real checked day and one or two distinct
plain https links. Anything malformed or unsourced drops the whole note, and
extra keys are never copied. A valid note shows near the top of that address's
place page under From diners, with the day it was checked, a line that it is
reported experience and links naming each source host. These links never become
the Website or Menu buttons, and other locations of the same brand never show
the note.

Ordinary search and `search_restaurants` find the place when every remaining
word of the query is a whole word of the note, such as "patio", "live music" or
"lively McAllen". Words in the place's name, street or city are set aside
first. A query with a guide food word or a cooking method gets no help from the
note, so "patio tacos" matches as before. A note never adds a menu match and
never reaches Explore or its index. `get_restaurant` returns the cleaned note
and omits an invalid one. Search summaries carry no note.

The checks cover shape only, so the operator reviews every note and link before
it ships. Notes should describe the room and the service. Any word in a note is
searchable, including filler such as "diners" and dish words outside the guide's
food list, such as brisket. `/api/restaurants` serves the data file unchanged,
invalid notes included.

## The home page

Start with a search, Around here, a district, food, meal price or a mood.
Show restaurants opens the list with your picks. An address with a query
string opens the list directly.

- **Around here.** Tap the button below search on either page to request
  one browser location. The default radius is 5 miles. Choose 1, 3, 5, 10
  or 25 miles, update your position manually, or turn the filter off. This
  works together with named areas and your other picks. Distances are
  approximate straight-line miles. Restaurants appear nearest first, with
  search relevance breaking ties. Each chain shows its closest matching
  branch, even when sorting those branches by name or meal price.
- **Food district.** A visitor can pick an area before searching or change it
  above the list on a phone and in the sidebar on desktop. For example,
  `/?district=palms-crossing` opens the Palms Crossing restaurants directly.
  The guide applies all picks to each branch before grouping brands. All areas
  includes every branch, even ones outside the 14 featured districts. An
  unknown district link uses All areas and keeps the other valid picks.
  See the [district review](research/districts.md) for coverage and corrections.
- **Food.** The selector lists nine groups, each with the kinds inside it. A
  kind may sit in more than one group, such as ramen in Asian and in Noodles,
  and has the same restaurants in each. A kind that names a dish counts every
  restaurant with that dish on its menu, in its dish line or in its
  description, whatever the restaurant's cuisine. Several food picks widen the
  list. Typing in the selector or in the main search box offers the kinds whose
  names match.
- **Price.** The four tiers are the priced bands under
  [Hours and prices](#hours-and-prices), shown as $ to $$$$. A place with no
  estimate has no tier and drops out when a tier is picked.
- **Counts.** The number beside a choice is how many restaurants the list would
  hold with that choice and the picks in every other control. Locations of one
  brand count as one restaurant. A choice that would show nothing is dimmed.
  During searches, districts stay selectable even with zero direct results
  because a similar dish may still match there.
- **With a checked menu.** For a place search or when browsing, any checked
  item at the location counts. A dish search requires a matching checked item.
  Earlier samples never qualify.
- **Ordinary search order.** Exact names appear first, then matching checked items.
  The guide's order breaks ties. Choosing a price or alphabetical sort takes
  precedence over both.
- **Search suggestions.** A budget like "tacos under $10" or "$$" offers a
  price filter. A mood like "date night" offers the corresponding mood button
  when ordinary search has no results. "Near me" and "around here" offer a
  city picker and point to the Around here button. Typing or following a link
  never requests location.
  "Open now" points to listed hours. The guide cannot confirm current availability.
- **The list** grows by a fixed step with a "Show more" button and says how
  many it shows. At its end it offers each pick to drop, with the size of the
  wider list.
- **A card** names a dish only as the reason the restaurant is listed: the menu
  items a search found, or, under a picked dish, the item that names it, marked
  as on the menu, in an earlier sample or in the guide's notes. A place's own
  dish line stays on its place page.

The groups and kinds are one table in `site/foods.py`, and the server works out
each restaurant's kinds from the guide data when it builds `/api/guide`. The
rules for which restaurants fit the picks and for every count are in
`site/list.js`, which the page loads before `site/app.js`.

The list's address holds the district ID in `district`, the search in `q`,
comma-separated lists in `food` and `price` (price tiers count from 1),
`menus=1` and `sort`. A `mood` can share a link with a district.
`/?show=all` is the whole list. The start page keeps its address bare.
For ordinary lists, Back restores the rows shown, expanded branches, scroll position
and selected link once the results arrive. When the link came from Similar
dishes, the page keeps the returned suggestions in the history entry so
Back can restore them without another Explore request.

### Distance coverage and privacy

Only the guide document allows same-origin geolocation. The browser must
allow the request. Each tap uses `getCurrentPosition` with no cached fix,
a 10-second browser timeout and a 15-second overall deadline. Cancel ignores
any later response. Invalid fixes, timestamps in the future or over a minute
old, and accuracy worse than 1 km leave the ordinary guide available.

The page computes great-circle distances in memory. The guide never sends
the device location or distances to a server, saves them in storage, or
writes them to the URL or history. It discards the fix after computing
distances. Leaving the page, clearing the filter or reloading discards those
distances. Shared links keep the regular filters and ordinary sort. Existing
search and Explore requests send the same fields as before. Back from a
Similar dish restores the original guide-wide suggestions. Nearby results,
branch order, focus and scroll position stay out of that history entry.

Of 546 branches, 257 have a reviewed civic site and 129 have an estimated
site. Around here excludes the other 160. Estimates use a street range or
a Texas point with an inferred municipality. A branch must still match the
reviewed ID, street including suite, and city exactly. This prevents borrowing
a neighbor’s position or carrying a location through a move.
See [coordinate sources and updates](research/geocoding.md#around-here).

## Explore

Explore looks across every checked menu item in the guide. The page reaches
it two ways.

- **Similar dishes**, a panel under the results of a search. Nothing happens
  until the visitor presses its button. When live phrases are on, the press
  sends the phrase for a live ranking, as described under
  [Privacy and provider behavior](#privacy-and-provider-behavior). When they
  are off, the words are matched against menus in the guide and nothing leaves
  the server. The page applies distance, district, food and price picks to the
  restaurants in the returned suggestions, including when a pick changes.
  Price uses the estimated meal per person. A dish can cost more or less.
- **A mood button**: Comfort food, For sharing, Sweet tooth, Date night or
  Brunch. Moods match dish names against fixed food lists on the server and
  never call either provider. Choosing a mood keeps the district and nearby
  filters. Changing either keeps the mood. Picking food, price,
  checked menus or a new search leaves the mood.

Both lists filter returned suggestions by district and radius in the browser. The
server still ranks the whole guide and limits each list to 12 suggestions,
so a short list can miss other matching dishes nearby.

Suggestions are based on dish names only and do not verify ambience or dietary
safety. The panel says so when it finds nothing.

The page posts one of these to `/api/explore` as `application/json`:

- `{"query": "…"}`, 1 to 120 characters, for live embeddings alone.
- `{"query": "…", "typesafe": true}` for live embeddings with the additional
  check. Only pages that disclose both providers send this flag. A missing
  flag, including a request from an older page, keeps the check off.
- `{"query": "…", "local": true}` when they are off. The server then ranks
  locally and never calls either provider. Both flags accept only the JSON
  literal `true`, and they cannot be combined.
- `{"vibe": "comfort"}`, or `share`, `sweet`, `date` or `brunch`.

The reply is `{"direct": [...], "related": [...], "status": "..."}`. Each
element is `{"id": ..., "item": {...}}`, with the same checked item fields as
search, including the anchor. The page looks up each place by id in the
`/api/guide` data it already holds.

- **Direct matches** are checked items that the ordinary search matches for the
  phrase. They always come first. The page already lists them as the search
  results, so the Similar dishes panel shows the related list only.
- **Related suggestions** are ranked from checked dish names and their stated
  cooking methods only. Foods, food families, cooking methods and moods named
  in the phrase first narrow the candidates, and a named method must be stated
  for that dish. Live ranking computes cosine similarity once per distinct
  eligible vector. Each matching menu position keeps its own place and price.
- A chicken burger ("hamburguesa de pollo") also relates to chicken sandwiches,
  in related only and under the same methods and other foods: "grilled chicken
  burger" can suggest a grilled chicken sandwich, never a fried one. A plain
  burger does not.
- Each list holds at most 12 items, with one item per restaurant brand across
  both lists.
- Both lists read the whole phrase, up to 120 characters. The main search reads
  only its first 12 words, so for a longer phrase the two can differ: a method
  or food named after the twelfth word narrows Explore but not the main search.

Local matching reads English and common Spanish food words, such as sopa,
postre or desayuno, and a short list of Spanish names read as their English
dish words, such as "aros de cebolla" for onion rings. A dish whose name is the
whole phrase comes first, then dishes whose main food holds the phrase's
words, then dishes holding them anywhere in the name. It is word matching, not
translation, so a phrase in other words may find nothing.

Status `ok` means the server computed or reused a live ranking. `local` means
nothing left the server.
`limited` means the live call was over quota, and `unavailable` means live
ranking is off and nothing local was found, or the provider call failed. After
a failed or limited live call, related holds the local ranking. Direct matches
still show, and the main search is never hidden or changed.

### What Explore cannot tell you

Suggestions read dish names and stated methods only. They say nothing about
ambience, service, price level, amenities, or whether a dish suits a diet or an
allergy. Date night, for example, means dishes such as steak, seafood or pasta,
not a quiet room. Explore refuses a phrase that excludes something or asks
about a diet, allergy or safety, such as "no pork", "sin pollo", vegan or
gluten free. It gets no direct or related list and never reaches either
provider, so the guide never seems to certify what a dish lacks. A phrase only
about the place, or one too vague to rank, gets no related list. Check dietary
needs with the restaurant.

### Privacy and provider behavior

The text above the Similar dishes button names the enabled providers.
Nothing goes to them until the visitor presses it. Local phrases, refused
phrases and moods are never sent. The phrase is the visitor's search, so
it is in the page address like any search.
It reaches `/api/explore` in the POST body, and request logs record only the
method, the path without its query string and the status. When a fresh
embedding is needed, the server normalizes the phrase (Unicode NFKC, case
folded, spaces collapsed) and sends that text alone to the OpenAI embeddings API
(`text-embedding-3-small`, 256 dimensions), with no visitor address, cookie or
other request detail. The server caches the result vector under a hash of
the normalized phrase. Concurrent misses can send the same phrase twice.
OpenAI handles what it receives under its API terms.

The server waits up to eight seconds for the embedding. A successful live
ranking can then use one optional request to [TypeSafe System One](https://docs.typesafe.ai/api/system-one).
Jev receives the same normalized phrase and up to 12 distinct checked dish
titles with their stated methods. Direct matches and whole-title matches,
including aliases, stay out of this check. No restaurant, price, source or
visitor fields are attached. Dish names are sent as listed.

Each title and method combination gets one independent [yes/no question](https://docs.typesafe.ai/primitives/noul)
in the batch. English and Spanish equivalents and close substitutes count.
Only a probability below 0.40 removes a suggestion. Identical labels share
that decision. The remaining checked dishes keep their original order. The
list can be empty. The server caches only complete batches of decisions under
a hash of the full request including the phrase and labels.

The server waits at most 1.25 seconds for Jev. A timeout, missing or malformed
answer, concurrent request for the same batch, exhausted quota or provider
failure leaves the original live ranking and `ok` status intact. Neither
provider gets retries or redirects. Logs and replies omit keys and provider
responses. Request logs omit the search phrase.

Each provider call opens and closes its own HTTPS connection. Both providers
reuse Python's default TLS context from first use until the process exits.
Certificate and hostname checks stay enabled. Restart the process after a
change to the system trust store.

### Repeated searches and timing

For a successful live ranking, the server remembers the ordered menu entries
before the Jev check. The cache key hashes the words used by local search,
the normalized provider text and the TypeSafe flag together. A hit skips the
menu scan and embedding step. Each request still gets a fresh reply and only
an opted-in request can use Jev. A failed check can run again on the next
request. An embedding failure never caches a fallback ranking.

Vectors, rankings and decisions each have a separate 128-entry cache in
process memory. Each entry is reusable for ten minutes from insertion.
It can leave sooner if newer entries push it out. Expired entries stay in
memory until looked up, evicted or the process stops. These caches retain
no search text and write nothing to disk. Rankings belong to the bundled menu
and survive updates to hours alone.

Every 20 completed live ranking attempts, the server logs counts and total
elapsed milliseconds separately for ranking hits and misses, then resets
the counters. Time includes provider waits. Misses include failed or limited
embedding calls. Local searches, refusals, moods and phrases with no eligible
items are excluded. The summary contains no queries, hashes, dishes, visitor
identifiers or provider data.

### Quota

Each provider has a separate budget per server process of two simultaneous
calls, ten per rolling minute and 300 per rolling day. A call counts when it
starts, so failed calls count too. A stalled call holds its slot until it
ends. Exceeding the embedding budget gives `limited`. Exceeding the Jev budget
skips that check. Moods and local phrases use no quota. A hit in a provider's
own cache uses none of its quota. A ranking hit skips the embedding call but
can still use Jev quota if that check is enabled and its decisions are absent.

### Key handling

Live phrases need a dedicated OpenAI key used for nothing else. Mount it as a
file, readable by the server only, and set `VALLEY_TABLE_OPENAI_KEY_FILE` to its
absolute path. The server reads it once at startup and never sends it to a
browser. A relative path, a missing or malformed file, or a missing or stale
index leaves live phrases off while the rest of the site, local phrases and moods
included, keeps working. Keep the key out of the repository, the image, the server's
environment and every page. The offline index build uses its own key, as
described in `research/README.md`.

For Jev, mount a separate TypeSafe key dedicated to Valley Table under the
same restrictions. Set `VALLEY_TABLE_TYPESAFE_KEY_FILE` to its absolute path.
An absent, unreadable or malformed file disables the check, as does a key
identical to the embedding key. Embeddings continue to work without Jev.

### The index

Live ranking compares the phrase with `site/menu.idx`, a compact index of
signed 8-bit vectors for the exact ordered dish texts. Its header and checksum
bind the model, the dimensions and those texts, so an index that no longer
matches `site/data.json` is refused at startup. The index is built offline with
`research/build_index.py`. It is never served, and the server makes no network
call to load it. A release may leave it out on purpose. Explore then offers
local phrase matching, moods and direct matches. See `research/README.md` for building and
checking it.

## Hours and prices

Listed hours come from the sources and may be out of date. The guide never
claims a place is open now. The current day is the local date in McAllen
(America/Chicago). Each day reads as listed times, Closed, not listed or
unclear. If any part of an hours text cannot be read with confidence, every day
for that place shows as unclear. A missing day is never taken as closed.

The price field estimates one meal per person before tax, tips and fees. Price
bands are under $10, $10 to under $15, $15 to under $25, $25 and over, and no
price. Bands use the unrounded estimate, so rounding on the page never moves a
place into another band. The home page shows the four priced bands as the
tiers $ to $$$$ and reads their limits from `/api/guide`.

## Design, fonts and CSP

The pages follow the device light or dark theme. Text uses Geist and Geist
Mono, taken from the latin, normal-style variable weight files of the
`@fontsource-variable/geist` and `@fontsource-variable/geist-mono` packages,
version 5.3.1. Both fonts are under the SIL Open Font License 1.1, and their
license texts are in `licenses/`.

The fonts are served from this origin as `/geist.woff2` and
`/geist-mono.woff2`. The Content Security Policy allows scripts, styles, fonts
and connections from the same origin only, with no inline code and no framing,
so the pages load nothing from third parties. The browser talks only to this
server. The server makes all provider calls for live Explore phrases.

## MCP

`POST /mcp` is a stateless, read-only MCP server over the streamable HTTP
transport with JSON replies only. It offers the `search_restaurants` and
`get_restaurant` tools and accepts protocol versions 2025-11-25, 2025-06-18 and
2025-03-26. Point an MCP client that supports streamable HTTP at the `/mcp` URL
of a running server, such as `http://127.0.0.1:8080/mcp` locally. Requests need
`Content-Type: application/json` and a body of at most 64 KiB. A request with an
`Origin` header outside `ALLOWED_ORIGINS` is refused.

## Tests

```sh
python3 -B -m unittest discover -s tests
node --test tests/list.test.js
```

The tests need no key. The second command tests the list rules in
`site/list.js` and needs Node 20 or later. GitHub Actions runs both, on Python
3.13, and checks JavaScript syntax for every pull request and every push to
`main`. When
`site/menu.idx` is present it also checks, offline and without a key, that the
index matches the current `site/data.json`.

For the optional browser checks, run the local server with
`PUBLIC_URL=http://127.0.0.1:8080` and neither provider key configured.
In an environment with Playwright and Chromium available, run
`node tests/diner.browser.cjs 8080`. Set `CHROMIUM` to the executable path
to use a system installation. These phone and desktop checks exercise
keyboard selection, district links, simulated browser locations, permission
failures, filters, delayed searches on Back and the opt-in Explore controls.
The browser allows only loopback requests, simulates both
provider disclosures and intercepts the live Explore requests.

## Offline tools

`research/import_menus.py` merges reviewed menu posts into a copy of the
snapshot offline. `research/build_index.py` builds and checks the Explore index.
See `research/README.md`. After an area review, `research/build_districts.py`
copies the [reviewed membership](research/districts.json) into `site/list.js`.

## Deployment

This repository has no deployment workflow. A release promotes one exact,
reviewed Git revision of this repository into the operator chart in
`cesaregarza/GarzAICluster`, through a separate pull request there.

Pages and APIs keep their `no-cache` or `no-store` headers. The home and place
pages load their scripts and styles from `/assets/<digest>/<name>`, where the
digest is taken from the file's bytes at startup. A release that changes a file
changes its URL, and a release that leaves it alone keeps the URL, so the edge
can keep these responses as `public, max-age=31536000, immutable`. Only the
exact paths for the files the running process loaded are answered. Any other
`/assets/` path is a 404 with `no-store`. The plain paths such as `/app.js`
still work for pages loaded before a release. While the home page starts, it
shows a plain reload link, which keeps the search and is removed once the
guide has loaded and the page has rendered for the first time.

Live Explore phrases are on only when a release ships an index that passes
`--check` and the operator mounts the dedicated key file. Without either, the
release serves everything else, with Explore phrases matched locally and mood
buttons working.
