# Address matching

`geocode.py` matches each catalog street address to a point in a pinned offline
extract of the Texas statewide address points. It uses only the Python standard
library and never opens a connection. It reads the catalog and writes new files.
It never changes `site/data.json`, and nothing on the site reads its output.

```sh
python3 -IB research/geocode.py --catalog site/data.json \
    --points /path/points.ndjson --out /path/results.json \
    --as-of 2026-12-18
```

| Option | Purpose |
| --- | --- |
| `--catalog` | The public snapshot. Only `id`, `street` and `city` are read. |
| `--points` | The address point extract, one ArcGIS feature per line. |
| `--out` | New results file. An existing file is never overwritten. |
| `--as-of` | Run date. The tool never reads the clock. |
| `--edition` | Label for the source edition. Required with `--export`. |
| `--previous` | Optional earlier results, reused for unchanged addresses. |
| `--reviews` | Optional manual review decisions. |
| `--export` | Optional new file holding only the shareable fields. |

The command prints the summary and exits 0. A refusal prints one short reason
and exits 1 without writing anything. Messages and output files never contain a
file path.

Keep the extract, the results, the review file and the export out of the
repository. The tests use synthetic addresses, plus one public TxGIO row quoted
on the ticket.

## Sources and obligations

Two sources can put a position in the results. They have different terms and
different accuracy, and the tool keeps them apart.

**TxGIO StratMap Address Points.** The 2026 catalog entry lists the collection
as CC0 1.0, published 2026-07-28, and links the state's most recent feature
service. CC0 allows keeping and sharing derived coordinates and asks for no
credit. We credit the source anyway. Every results file and export carries this
line.

> Address points from the Texas Geographic Information Office (TxGIO) StratMap
> Address Points, released under CC0 1.0.

Only a direct match or confirmation against a TxGIO address point can
make a location `exact`. If the operator infers the municipality from Census
boundaries, the Texas coordinate remains an estimate. Credit both sources
in that record's provenance.

**Census geocoder street ranges.** A Census result is a position interpolated
along a street range. It is a work of the United States government and in the
public domain. That is not the same thing as CC0, and the TxGIO line above must
not be used for it. Credit it by its own source and benchmark. A range estimate
is never exact. It enters only through the review file as `street_range`, comes
out `approximate`, and is exported with a `manual_street_range` basis and its
stated provenance.

Google results are not used, because its terms restrict storing coordinates in a
shared catalog.

The operator supplies the extract from the official public `/0/query` service
with `outSR=4326`, limited to the four counties (FIPS 48215, 48061, 48427 and
48489) and to the house numbers in the catalog. The county ZIP download returned
403, so the offline county file and its packaged metadata were not checked.

The tool pins whatever it is given. It records the SHA-256 of the extract and
the earliest and latest publisher acquisition date (`date_acq`) and source
update date (`dateupdate`). Each matched point keeps its own two dates as
`source_acquired` and `source_updated`. They mean different things and are never
merged. Pass the edition with `--edition`, for example
`"TxGIO 2026-07-28 | 2026-12-18 filtered extract"`. A private run without it
records a label built from the digest and the latest acquisition date and sets
`edition_inferred`. An export is refused without a stated edition.

The run costs nothing. There is no paid service, key or network call.

## How an address is matched

One match is run for each distinct street and city pair, compared after trimming
and ignoring case. Restaurants that share a pair share one result and keep their
own ids. A suite makes a different pair, so two tenants of one building are
matched separately even when they land on the same point.

1. The original street text is kept. The part after the first comma, or after a
   marker such as `Ste`, `Suite`, `Unit`, `Sp`, `Space`, `Bldg` or `#`, is the
   suite. The line must start with a house number followed by a street. A line
   without both gets no position.
2. The city selects one county from a fixed table. An unknown city gets no
   position.
3. Street words are reduced to one spelling. This covers directions, common
   street types, ordinals such as `Tenth` and `10th`, and the spellings of one
   route designation, such as `US-83 Business` and `Business Hwy 83`, or
   `TX-100` and `State Highway 100`. One road name is never swapped for another.
   `Expressway 83` and `Interstate 2` stay different streets.
4. Candidates are the points in that county with the same house number. Each
   point is compared through its structured street fields and through
   `full_addr`.
5. A point matches only when the street text is identical, direction and street
   type included, and its postal community equals the catalog city.
6. A direction or street type that is absent on one side, or sits in another
   position, is never filled in. `1414 University Dr` does not become
   `W University Dr`. The fitting points are kept as candidates and the address
   is disputed, with reason `street_inexact` for one fitting street and
   `ambiguous_street` for several.
7. Palmhurst, Palmview and Alton also accept the postal community Mission. Such
   a match is exact with medium confidence and waits for review. Any other point
   whose postal community differs from the catalog city is kept as a candidate
   and the address is disputed.
8. A single suite matching a single source unit gives accuracy `unit`.
   `Ste B-81` matches `UNIT B81`. Numeric ranges, lists and combined building
   and suite labels cannot verify a tenant, even by manual confirmation.
   `Ste 6 and 7` cannot match unit `67`. An ambiguous source unit, building
   or floor cannot stand for a plain civic point.
   Otherwise only a point without a unit can stand for the civic address, with
   accuracy `site`. A point for a different unit is never used. When the only
   points belong to other units the address is disputed with reason
   `unit_mismatch`, or `unit_point_only` when the catalog names no suite. Points
   at several places without a single civic point are disputed as
   `several_points`.

Coordinates must be finite numbers of coordinate size inside a coarse box around
the county of the point. A point with latitude and longitude swapped, outside
the box or otherwise implausible is counted, shown without a position and never
used. If it was the only candidate the address is disputed. There is no city
centre fallback anywhere in the tool.

## Reading the results

`addresses` holds one record per distinct pair. `locations` holds one row per
restaurant id in catalog order. Every location has exactly one status.

| Status | Meaning |
| --- | --- |
| `exact` | A TxGIO address point for this civic address, matched or confirmed. |
| `approximate` | A reviewer's checked estimate, such as a Census street range. |
| `disputed` | Candidates exist but none is safe to use. No position is given. |
| `missing` | No usable candidate, or a reviewer rejected the match. No position is given. |

`exact` describes the civic address, not the door. Read `accuracy` beside it.

- `unit` means a point for that suite.
- `site` means the point for the building or parcel. For a mall or a strip
  centre the branch may be some distance from it. `automatic.suite_verified` is
  false when the catalog names a suite that no point confirmed. The summary
  counts these as `exact_site_with_unverified_suite`.
- `street_range` and `approximate` appear only on manual estimates.

Each record also holds `method`, `confidence`, `date`, the chosen `point` with
its object id, provider and two source dates, the untouched `automatic` result
with its `reason`, `flags` and `candidates`, and any `correction`. The method is
`address_point`, `manual_confirmation`, `manual_estimate`, `manual_rejection` or
`none`. A manual estimate never has a `point`.

`needs_review` is true for every disputed address and for every automatic exact
match that carries a flag. The flags are `postal_alias`, `several_points` and
`invalid_point_ignored`. Such a match shows its position in the private results
and is left out of the export until a reviewer confirms it.

Reasons on disputed addresses are `street_inexact`, `ambiguous_street`,
`several_points`, `unit_mismatch`, `unit_point_only`, `locality_mismatch`,
`point_moved`, `swapped`, `out_of_region` and `implausible`. Reasons on missing
addresses are `unknown_city`, `no_street_number`, `no_candidate` and
`no_street_match`. A `no_street_match` record lists the points at that house
number in the city, which is where a highway alias usually shows up.

The summary gives the match rate over locations, counts by status for locations
and for distinct addresses, the number of shared addresses, the review load, the
count that is `exportable`, the reviews applied and not applied, the reuse
counts and the point counts.

## Manual review

Decisions live in a private JSON file that the operator keeps between runs. It
is applied again on every run, so a decision persists and the outcome can be
reproduced from the same inputs. The results record the SHA-256 of the file and
copy each applied decision into the address record.

```json
{"reviews": [
 {"street": "1414 University Dr", "city": "Edinburg", "decision": "confirm",
  "objectid": 1019, "lat": 26.3051, "lon": -98.1701, "reviewer": "name",
  "date": "2026-12-18", "note": "west side, checked against the storefront"},
 {"street": "4401 W Expy 83", "city": "McAllen", "decision": "correct",
  "lat": 26.19, "lon": -98.27, "accuracy": "street_range",
  "source": "U.S. Census Bureau Geocoder, batch address match",
  "benchmark": "Public_AR_Current, run 2026-12-18", "reviewer": "name",
  "date": "2026-12-18", "note": "exact match type, checked on the frontage road"},
 {"street": "1300 Trenton Rd", "city": "McAllen", "decision": "reject",
  "reviewer": "name", "date": "2026-12-18", "note": "wrong building"}
]}
```

Street and city are matched to the catalog pair after trimming and ignoring
case. Each entry holds exactly the fields shown for its decision, and the date
may not be later than `--as-of`. A decision that cannot be applied is listed in
the summary with its reason and changes nothing.

### Confirm

`confirm` picks one candidate point and makes the address exact. It is how a
disputed address is settled, including a choice between two points or between
two directions. It applies only when all of these hold.

- The catalog address is complete, with a house number, a street and a known
  city.
- The point is in the extract under the same county and house number.
- The point is on the same street. A direction or street type absent on one side
  is allowed here, because the reviewer chose it. A different street name,
  direction or type is refused, and so is a highway alias.
- The postal community of the point equals the catalog city or its listed alias.
- The point passes the coordinate check.
- The point either has no unit or has the unit named by the catalog suite. A
  point for one unit is refused when the catalog names another suite or no suite
  at all, so one tenant's point never becomes a shared site.
- `lat` and `lon` are the position shown in `candidates`, within one metre.
  With `--previous`, an applied confirmation binds that address to the
  reviewed object and position. A changed object or a shift beyond one metre
  requires a fresh decision even if the automatic match has high confidence.
  Omitting `--reviews` or submitting a refused decision cannot release a
  different cached candidate. A refused first submission establishes no hold.

The reasons for a refused confirmation are `address_incomplete`,
`objectid_not_found`, `street_mismatch`, `locality_mismatch`, `point_invalid`,
`unit_mismatch` and `point_changed`. An address that confirm cannot settle needs
a corrected catalog address or a checked estimate.

### Correct, for checked estimates only

`correct` attaches an estimate with status `approximate`. Use accuracy
`street_range` for an interpolated position and `approximate` for other checked
estimates. The December 18 pilot included 28 Texas coordinates whose
municipalities were inferred from Census boundaries. Their attribution
identifies the public Texas records and the boundary evidence. `source` and
`benchmark` are both required and both are published in the export, so write
them for a public reader.

The address must be complete. An estimate for a city-only line, a house number
without a street or an unknown city is refused with `address_incomplete`. The
position must fall inside the county of the catalog city, or it is refused with
`outside_county`. Never enter a city centre.

To bring in Census results, the operator runs the comparison outside this
repository and adds one `correct` entry for each address that passed their own
check. Use only results that the Census service reports as a match for the full
street address, never a ZIP, city or county fallback. Set `accuracy` to
`street_range`, `source` to the service and `benchmark` to the benchmark name
and run date. Leave out any address that TxGIO already places exactly. This tool
has no Census client and makes no calls.

### Reject

`reject` withdraws an automatic match. The address becomes missing.

## Reruns

The same inputs give identical bytes.

With `--previous`, an address whose pair is unchanged keeps its earlier
automatic result and its original match date, and is not matched again. This
happens only when the extract has the same SHA-256 and the matching rules are
the same. The rules identifier includes a digest of `geocode.py`, so any edit to
the tool voids reuse. The summary reports `cache`, `reused` and
`matched_this_run`.

A cached result is reused only if it has the full expected shape. A cached
result without a position needs nothing more. A cached exact result must also be
reproduced from the current extract for this address. Its source object must be
in the extract under the same county and house number, on the same street and
postal locality, and the cached position, unit choice, accuracy, flags,
confidence and point details must all equal what the extract gives now. This
check looks only at the points on that one street and does not run the matcher.
Anything that fails is discarded and that address is matched again. Because the
extract and rules are unchanged in this case, a discarded entry never causes a
`point_moved` dispute. Final fields and the export are always rebuilt from the
current run, never copied from the earlier file.

A restaurant whose address changed is matched afresh under its new pair and
listed in `changed_locations`. Its old position is never carried over. New ids
are listed in `new_locations`.

When a new extract or new rules place an address more than 75 metres from
its last automatic position or checked estimate, the address becomes disputed
with reason `point_moved`. Previously confirmed points use the stricter object
and one-metre check above. The private `last_position` field preserves the
comparison and any pending hold across missing or disputed editions. A
cached rerun cannot lift a hold. Confirm the new point to release it.

## Export

`--export` writes the only fields meant for a shared catalog and needs
`--edition`. It holds the TxGIO attribution line, a note on manual rows, the
source name, licence, edition and extract digest, and one row per restaurant
with `id`, `lat`, `lon`, `status`, `accuracy`, `basis`, `provenance`, `checked`
and the two source dates.

- A restaurant is exported only when it has a position and nothing is waiting
  for review. Disputed, missing and flagged matches are left out.
- An `exact` row always has basis `txgio_address_point`.
- A manual estimate is `approximate` and has basis `manual_street_range` or
  `manual_approximate`. Credit each estimate according to the `source` and
  `benchmark` in its provenance. Public attribution strings may include
  Texas object IDs, as they do for the 28 boundary-assisted estimates.
- The exporter omits raw point objects, street text, suites, candidates,
  movement history, reviewer names and private notes.

## What the operator still does

The repository proves the rules on synthetic fixtures. The real batch over the
starting release, strict address verification, the Census comparison, the
approximate tier, the sample review across cities, the review of every disputed
match and the coverage report are delivered by the operator outside the
repository. The county boxes and the short postal alias table are deliberately
conservative and should be checked against the real run.

## Around here

The December 19 replay of the December 18, 2026 review supplies 386 eligible
positions for the 546-branch guide. The browser uses only the reviewed export,
joined by ID to the original street and city in the address snapshot. The
runtime rechecks all three fields against each guide row before use. A move,
unit change or unrecognized ID leaves the branch in ordinary browsing only
until another review. Eight named-district members have no eligible point.

### Reading a point

Each row in `reviewedPoints()` in `site/list.js` holds ID, street, city, WGS84
latitude and longitude in degrees, the source key below, and source-specific
provenance. All checks used the December 18 edition of the filtered extract
with SHA-256 `42582f82a12f351d88306dc076311abda5b28d0c756ab53e189ebff48436094b`.

| Key | Branches | Status | Export basis and accuracy | Remaining fields |
|---|---:|---|---|---|
| `site` | 257 | exact | `txgio_address_point`, `site` | Source acquisition and update dates |
| `street_range` | 101 | approximate | `manual_street_range`, `street_range` | Census row and segment |
| `inferred_city` | 28 | approximate | `manual_approximate`, `approximate` | Texas object ID |

Site and inferred-city points come from [Texas Geographic Information Office
StratMap Address Points](https://geographic.texas.gov/stratmap/address-points.html),
July 28, 2026, and contributing 911 districts (CC0 1.0). Inferred cities use
the U.S. Census Bureau’s [TIGERweb incorporated places](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Places_CouSub_ConCity_SubMCD/MapServer/4)
as of January 1, 2026. Street ranges use the [U.S. Census Bureau Geocoder](https://geocoding.geo.census.gov/geocoder/Geocoding_Services_API.html),
benchmark Public_AR_Current 4, December 18, 2026. Valley Table made the
matching and exclusion decisions. No agency endorsement is implied. Even an
exact civic site can represent several tenants and cannot identify an entrance.

### Rebuilding the browser data

Keep the two reviewed files outside the checkout. The importer checks their
pinned SHA-256 digests, takes positions and provenance only from
`coordinates.json`, and copies only the original street and city from
`branches.csv`. Disputed, missing and held records remain outside the script.

```sh
python3 -IB research/build_nearby.py "$REVIEWED_DIRECTORY"
python3 -IB research/build_nearby.py "$REVIEWED_DIRECTORY" --check
node --test tests/list.test.js
```

For a correction, recheck the source edition, credits, actual address and
eligible IDs. Review both new input digests together. Update the importer
and this source key if provenance changes. Rebuild the script, reconcile
coverage and the expected counts in the tests, and review the diff including
any [affected districts](districts.md). Never update a guard from a changed
live street while carrying forward the old point.
