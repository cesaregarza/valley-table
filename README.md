# Valley Table

Valley Table is a guide to restaurants in McAllen and the Texas Rio Grande
Valley. This repository holds the web service, its tests and the offline menu
importer. The service uses only the Python 3.13 standard library and has no
third-party dependencies.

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
may call `/mcp` from a browser and defaults to `PUBLIC_URL`. For local testing
set both to `http://127.0.0.1:8080`.

The server reads every file it serves from a fixed allowlist once at startup.
After that it touches neither the filesystem nor the network.

## Pages and endpoints

| Path | Method | Purpose |
| --- | --- | --- |
| `/` | GET | The guide home page |
| `/place/<id>` | GET | A complete HTML page for one restaurant |
| `/api/guide` | GET | Price band counts, the median estimate and one summary per restaurant, with hours for the current local day |
| `/api/search?q=…` | GET | Restaurants and menu items matching the query, including cooking method words |
| `/api/restaurants` | GET | The original data file, unchanged |
| `/mcp` | POST | The read-only MCP endpoint, unchanged |
| `/healthz` | GET | Liveness check |

The search page sends its query to `/api/search`, which uses the same matcher as
the MCP `search_restaurants` tool without filters or paging. A method word such
as fried, grilled or a la parrilla matches only items whose source states that
method for the main food of the dish.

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
so the pages load nothing from third parties.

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

GitHub Actions runs the same tests on Python 3.13 and checks JavaScript syntax
for every pull request and every push to `main`.

## Menu import

`research/import_menus.py` merges reviewed menu posts into a copy of the
snapshot offline. See `research/README.md`.

## Deployment

This repository has no deployment workflow. A release promotes one exact,
reviewed Git revision of this repository into the operator chart in
`cesaregarza/GarzAICluster`, through a separate pull request there.
