# Valley Table

Valley Table is a guide to restaurants in McAllen and the Texas Rio Grande
Valley. This repository holds the web service, its tests, the offline menu
importer and the offline Explore index builder. All of it uses only the Python
3.13 standard library and has no third-party dependencies.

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

A third variable, `VALLEY_TABLE_OPENAI_KEY_FILE`, turns on live Explore phrases.
See [Explore](#explore). Without it the site works fully, and Explore matches
phrases locally against the guide's menus instead.

At startup the server reads every file it serves from a fixed allowlist, plus
the Explore index `site/menu.idx` and the key file when they are configured.
After that it reads no files. Its only outbound network use is a live Explore
phrase, described below. Ordinary search, local phrases, mood buttons, place
pages and MCP never leave the server.

## Pages and endpoints

| Path | Method | Purpose |
| --- | --- | --- |
| `/` | GET | The guide home page |
| `/place/<id>` | GET | A complete HTML page for one restaurant |
| `/api/guide` | GET | Price band counts, the median estimate and one summary per restaurant, with hours for the current local day |
| `/api/search?q=…` | GET | Restaurants and menu items matching the query, including cooking method words |
| `/api/explore` | POST | Explore suggestions from checked menus, for one phrase or one mood |
| `/api/restaurants` | GET | The original data file, unchanged |
| `/mcp` | POST | The read-only MCP endpoint, unchanged |
| `/healthz` | GET | Liveness check |

`/api/guide` is the only list the page fetches. Each restaurant row carries
`menuCount`, the number of checked menu items on its page, which drives the
Checked menus filter. The top-level `explore` flag says whether live Explore
phrases are on.

The search page sends its query to `/api/search`, which uses the same matcher as
the MCP `search_restaurants` tool without filters or paging. The restaurant ids
it returns are the same as before. A method word such as fried, grilled or a la
parrilla matches only items whose source states that method for the main food
of the dish. Ordinary search is exact and local: it never calls a provider.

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

## Explore

An Explore button beside the main search opens a dialog that looks across every
checked menu item in the guide, apart from the filters on the page. It offers
two separate ways in.

- **A phrase**, such as "something crispy to share", typed and sent by hand.
  The phrase box always works. When live phrases are on, a note under the box
  says, before anything is sent, that finding dishes shares the phrase with
  OpenAI. When they are off, the note says phrases are matched by words in the
  guide's menus and nothing is sent to OpenAI.
- **A mood button**: Comfort food, For sharing, Sweet tooth, Date night or
  Brunch. Moods match dish names against fixed food lists on the server and
  never call OpenAI.

Both come with a note that suggestions are based on dishes only and do not
verify ambience or dietary safety.

The page posts one of these to `/api/explore` as `application/json`:

- `{"query": "…"}`, 1 to 120 characters, when live phrases are on.
- `{"query": "…", "local": true}` when they are off. The server then ranks
  locally and never calls OpenAI. Only the JSON literal `true` is accepted.
- `{"vibe": "comfort"}`, or `share`, `sweet`, `date` or `brunch`.

The reply is `{"direct": [...], "related": [...], "status": "..."}`. Each
element is `{"id": ..., "item": {...}}`, with the same checked item fields as
search, including the anchor. The page looks up each place by id in the
`/api/guide` data it already holds.

- **Direct matches** are checked items that the ordinary search matches for the
  phrase. They always come first and are labelled apart.
- **Related suggestions** are ranked from checked dish names and their stated
  cooking methods only. Foods, food families, cooking methods and moods named
  in the phrase first narrow the candidates, and a named method must be stated
  for that dish.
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

Status `ok` means a live ranking ran. `local` means nothing left the server.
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
gluten free: it gets no direct and no related list and is never sent to
OpenAI, so the guide never seems to certify what a dish lacks. A phrase only
about the place, or one too vague to rank, gets no related list. Check dietary
needs with the restaurant.

### Privacy and provider behavior

Nothing is sent to OpenAI until a visitor submits a phrase while live phrases
are on. Local phrases, refused phrases and moods are never sent. The phrase travels
in the POST body, never in a URL, and request logs record only the method, path
and status. The server normalizes the phrase (Unicode NFKC, case folded, spaces
collapsed) and sends that text alone to the OpenAI embeddings API
(`text-embedding-3-small`, 256 dimensions), with no visitor address, cookie or
other request detail. The result vector is kept in process memory, keyed by a
hash of the normalized phrase, and reused for the same phrase for ten minutes.
At most 128 vectors are kept. An expired entry is dropped only when its phrase
comes again or newer entries push it out, so it can stay in memory until then
or until the process restarts. A phrase repeated after ten minutes, after
being pushed out, or while its first call is still running is sent again.
Nothing is written to disk. OpenAI handles what it receives under its API
terms.

Each request has an eight second limit, no retries and no redirects. Errors are
reported to the page only as `unavailable` or `limited` and never carry the
phrase, the key or provider text.

### Quota

Live calls are capped per server process: two at a time, ten per rolling
minute and 300 per rolling day. A call counts when it starts, so failed calls
count too. A call over any cap is refused at once with status `limited`. Moods,
local phrases and repeated phrases served from memory use no quota.

### Key handling

Live phrases need a dedicated OpenAI key used for nothing else. Mount it as a
file, readable by the server only, and set `VALLEY_TABLE_OPENAI_KEY_FILE` to its
absolute path. The server reads it once at startup and never sends it to a
browser. A relative path, a missing or malformed file, or a missing or stale
index leaves live phrases off while the rest of the site, local phrases and moods
included, keeps working. Keep the key out of the repository, the image, the server's
environment and every page. The offline index build uses its own key, as
described in `research/README.md`.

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
place into another band.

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
server. The one provider call, for a live Explore phrase, is made by the
server.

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
```

The tests need no key. GitHub Actions runs them on Python 3.13 and checks
JavaScript syntax for every pull request and every push to `main`. When
`site/menu.idx` is present it also checks, offline and without a key, that the
index matches the current `site/data.json`.

## Offline tools

`research/import_menus.py` merges reviewed menu posts into a copy of the
snapshot offline. `research/build_index.py` builds and checks the Explore index.
See `research/README.md`.

## Deployment

This repository has no deployment workflow. A release promotes one exact,
reviewed Git revision of this repository into the operator chart in
`cesaregarza/GarzAICluster`, through a separate pull request there.

Live Explore phrases are on only when a release ships an index that passes
`--check` and the operator mounts the dedicated key file. Without either, the
release serves everything else, with Explore phrases matched locally and mood
buttons working.
