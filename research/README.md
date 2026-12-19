# Valley Table offline tools

Three offline tools that use only the Python standard library. The server serves
only allowlisted files from `site/`, so this folder never ships with the site.

- `import_menus.py` merges reviewed menu posts into the snapshot. It never
  touches the network or credentials.
- `build_index.py` builds and checks the Explore index. See
  [Explore index](#explore-index).
- `profiles.py` reconciles reviewed business profiles and dated observations.
  It is offline and never edits the site snapshot.

## Business profiles

`profiles.py` uses a small catalog export as its identity boundary. The
catalog can be a compact `{"branches": [...]}` object or the current
`site/data.json`, whose top-level `restaurants` array is accepted directly.
Each row needs the existing `id`, name, street and city. When a current row
has no stored permalink, the canonical value is `/place/<id>`. Identity is
never inferred from a name, chain, URL or address. Two tenants at one address
remain two branch ids, while one reviewed brand profile may explicitly list
several branch ids.

The input contract has three JSON objects.

- `{"branches": [...]}` is the compact catalog shape. Each branch has `id`,
  `name`, `street`, `city` and optionally `permalink`. The alternative
  `site/data.json` shape is `{"restaurants": [...]}` with the same identity
  fields.
- `{"profiles": [...]}` contains reviewed `website`, `menu` or eligible
  `social` records. Each record has a stable profile `id` and names `kind`,
  `scope`, `branch_ids`, `url`, a `review_state`, `reviewed_at`,
  `last_successful_check` and public owner `evidence` source URLs.
  `uncertain`, `rejected`, `failed` and lookalike matches remain review
  history and are not public profiles.
- `{"observations": [...]}` contains reviewed `menu`, `hours` or
  `operating_status` records. Each record has a stable observation `id` and
  names `field`, `affected_branch_ids`, the source URL, publication time when
  known, observation time, effective dates and a value. Hours retain all seven
  weekly entries. A `correct` record can name `replaces`. All source history
  remains durable.

Only verified records affect current state. Failed checks and generic
promotional posts cannot refresh a field. Repeated observations of the same
source fact are ignored. Conflicting verified values for one effective date
are held for review. A changed street or city invalidates old branch-scoped
claims. Unrelated catalog additions and reordering are safe. Existing
permalinks cannot change. Current state is evaluated as of the explicit
`--as-of YYYY-MM-DD` value when supplied. Future and expired observations do
not become current, and temporary closures require an end date.

The research result retains normalized evidence URLs and observation history,
never copied post text or private evidence. `public_projection()` is the
explicit allowlist. It includes branch id and permalink, reviewed profile
URLs, current hours/status/menu values and per-field freshness. It does not
export review notes, private evidence, copied posts or the observation
history.

The no-input baseline emits a zero-profile coverage report.

```sh
python3 -IB research/profiles.py --catalog site/data.json \
    --as-of 2026-12-18 --out /tmp/profiles.json \
    --public-out /tmp/profiles.public.json
```

Replay a synthetic or reviewed selection offline with the same catalog and
`--as-of` date. The made-up cases live in
[tests/test_profiles.py](../tests/test_profiles.py).

```sh
python3 -IB research/profiles.py --catalog site/data.json \
    --profiles profiles.approved.json --observations observations.approved.json \
    --previous /tmp/profiles.json --out /tmp/profiles.next.json \
    --public-out /tmp/profiles.next.public.json --as-of 2026-12-18
```

Outputs must be new paths. Inputs and `site/data.json` are never overwritten.
The command prints a deterministic coverage report, including catalog branch
count even when no profiles or observations are supplied.

## Menu import

`import_menus.py` merges operator-reviewed Baton menu posts into a copy of the
public Valley Table snapshot.

```sh
python3 -IB research/import_menus.py --db PRIVATE.db \
    --conversation THREAD --selection APPROVED.json \
    --base snapshot.json --out new.json
```

### Workflow

1. Take a private copy of the board database. The importer opens it read only
   with `mode=ro`, `PRAGMA query_only=ON` and one explicit read transaction.
2. The research operator reconciles launch receipts, authors, source pages and
   independent checks, then writes the private selection file. Each entry is
   exactly `{"id": ..., "sha256": ..., "items": [...]}` with the post id, the
   lowercase SHA-256 of the raw UTF-8 post text and the zero-based indices of
   the approved dishes.
3. Run the importer against the current `site/data.json` as the base and a new
   output path. It refuses to write if any input fails a check, and it never
   overwrites an existing file or one of its inputs.
4. Inspect every selected source page and the diff of the new snapshot.
5. Copy the reviewed output over `site/data.json` in a pull request and run
   `python3 -B -m unittest discover -s tests` there.

Keep the database and selection file out of the repository.

### Checks

Every selected post must exist in the named thread and match its digest. A
missing post and a post in another thread get the same refusal. Its text must
be a strict JSON object of kind `menu.v1` with a known restaurant id, an allowed
channel, an allowed source link and a list of dishes. Every dish in the post is
validated, not only the selected ones. Dish names allow Unicode letters and
ordinary punctuation up to 110 characters, and refuse control characters,
markup, links, bare domains, mentions, emails and instruction text, also in
fullwidth or other NFKC forms. Prices are USD from 0.01 to 500 with at most two
decimals, or null. Post prices are read as exact decimals, so extra digits are
refused rather than rounded. A missing price becomes null. A post `method` may
be one allowed name, a nonempty list of distinct allowed names, null or absent.

Source links must be plain `https` links on a public DNS name with no port,
credentials, percent encoding, query or fragment. The only exceptions are
`#page=N` on a PDF and the `category` and `id` selectors on Logan's Roadhouse
location menu pages.

Refusals name the selection number and the reason. They never repeat post
text, ids or thread names.

### Merge rules

- Posts are grouped by restaurant, source and channel. Within a group the
  latest UTC post day wins and older posts are reported as superseded.
- Dishes from the same day are merged in post time order. Repeats that differ
  only in case or spacing are dropped when price and the set of methods agree
  and refused when they disagree. Method order does not count.
- Each group replaces only the matching source and channel entry in that
  restaurant's `menus` array. Other sources and every other field stay as they
  were. A base entry with a later day than the new post is refused.
- `updated` moves forward to the latest accepted post day and never back. No
  service date, activity or headline price changes.
- Rerunning the same selection on its own output gives identical bytes.

### Public projection

Each `menus` entry holds only `source`, `channel`, `checked` and `items`, and
each item holds only `dish`, `price` and `methods`. `methods` is always a list
of distinct allowed names in post order, empty when unknown, for example
`{"dish":"Smoked Wings Full","price":12,"methods":["smoked","fried"]}`. The
base must already use this form. No post text, message id, thread name, author
or post time reaches the snapshot. Output uses the existing compact layout with
one restaurant per line, `]}` closing the last line and one trailing newline.
It must stay under 620000 bytes so the snapshot stays small when deployed.

After a snapshot changes, rebuild the Explore index, or leave it out of the
release. The server refuses an index that does not match the snapshot.

## Address matching

`geocode.py` matches catalog street addresses to an offline extract of Texas
address points and writes new result files. It never touches the network or the
snapshot. See [Address matching](geocoding.md).

## Explore index

`build_index.py` writes `site/menu.idx`, the index live Explore phrases are
ranked against. Its inputs are exactly the ordered texts that
`discovery.corpus()` derives from `site/data.json`: one text per checked menu
item, its dish name followed by any stated methods, such as
`Smoked Wings Full (smoked, fried)`. Older sample prices are not included.

```sh
# Check: offline, no key, no network
python3 -IB research/build_index.py --root site --check

# Build: calls the OpenAI embeddings API, with
# VALLEY_TABLE_OPENAI_API_KEY already set in the environment
python3 -IB research/build_index.py --root site
```

`--root` names the folder holding `data.json` and the index. The tool always
imports its code from the `site/` folder of this repository, never from
`--root`.

### Check

`--check` reads the snapshot and the index and confirms that the index
belongs to exactly the current texts. It needs no key and opens no connection.
It exits 0 with the number of texts it matched, or 1 with a short reason, for
example a missing index, a checksum mismatch, or an index for another snapshot,
model or dimension count. CI runs it whenever `site/menu.idx` is present.

### Build

Building is the only step that sends menu text offsite. It embeds each
distinct text once, in batches of 128, with `text-embedding-3-small` at 256
dimensions, and stops on the first failed or rate-limited batch. The key comes
from the `VALLEY_TABLE_OPENAI_API_KEY` environment variable and is used only
for this run. Load it from a secret store rather than typing it on the command
line. Messages never repeat the key or provider text. The new index is
written beside the old one, read back, then swapped in, so a failed build
leaves any existing index untouched.

Only public dish names and methods from the snapshot are sent. No visitor
phrase is involved. Review the index change in the same pull request as the
snapshot it matches, and run `--check` before merging.

### Index format

The file holds a header with a format marker, the model name, the dimensions,
the text count, the distinct text count and a SHA-256 digest binding the model,
the dimensions and the exact ordered texts. One 256-byte signed 8-bit vector
follows for each distinct text, in first-seen order, then a SHA-256 checksum
of everything before it. Vectors are scaled to unit length, then stretched to
the full 8-bit range, since cosine similarity ignores length.

### Releases without an index

`site/menu.idx` is optional. A release may leave it out on purpose, for example
when it should make no provider calls. The server then turns live phrases off,
matches Explore phrases locally by words in the menus, and keeps mood buttons,
direct matches and every other page working. The
runtime key is separate from the build key: the server reads its own dedicated
key from the file named by `VALLEY_TABLE_OPENAI_KEY_FILE`, as described in the
main README.

## Guide update

`update_guide.py` turns a small file of approved proposals into a proposed
release. It is offline, reads no key, embeds nothing and never writes the
base, `site/` or any input. A refused batch writes nothing, so the last good
release stays as it was.

```sh
# Rehearse with made-up inputs. Writes input/ and release/ under a new folder.
python3 -IB research/update_guide.py --demo /tmp/vt-demo

# Check the current snapshot with no proposals. The output is the base byte
# for byte, and the summary prints the base revision that approvals must cite.
python3 -IB research/update_guide.py --base site/data.json \
    --as-of 2026-12-18 --index site/menu.idx --out-dir /tmp/vt-check

# A real batch
python3 -IB research/update_guide.py --base site/data.json \
    --changes CHANGES.json --ledger LAST/review/audit.json \
    --as-of 2026-12-18 --index site/menu.idx --out-dir /tmp/vt-release
```

The release folder must be new, and must sit outside the repository or under
the ignored `research/private/`. It holds `public/data.json`, the only file
meant for the site, and four private files under `review/`. `report.txt` is
the before and after report, `material.json` lists every public difference
and nothing else, `notices.json` lists dated notices with their state on the
release day, and `audit.json` is the ledger to pass as `--ledger` next time.
Keep the change set and the `review/` folder out of the repository.

### Change set

The file is `{"kind": "valley-table.guide-changes.v1", "changes": [...]}`.
Each change has exactly these keys.

- `id`, a stable proposal id, and `branch`, the restaurant id.
- `kind`, one of the supported facts below, with its `value`.
- `source`, a public link under the menu import link rules.
- `observation` with `id`, `observed_at` and `published_at`, in UTC.
- `effective_from` and `effective_to` days. The end may be null except on a
  dated notice.
- `evidence`, an immutable `sha256:` reference. It is recorded and never
  opened.
- `base_revision`, the SHA-256 of the snapshot the reviewer approved against.
- `review` with `state` of `approved` or `rejected`, `reviewer` and
  `reviewed_at`.

There are no patch paths. The supported facts map onto fields the site
already reads.

| kind | value | effect |
| --- | --- | --- |
| `opening` | `name`, `street`, `city`, `cuisine`, optional `food`, `brand` | adds a branch with a new id |
| `hours` | `weekly` with all seven weekdays | replaces the confirmed week |
| `hours_exception` | `listed`, `closed` or one time range | a dated notice of up to seven days, kept in the ledger and never published |
| `menu` | `channel`, `mode`, `items`, `remove` | `replace` swaps one source and channel group, `amend` touches only the named dishes |
| `retraction` | `field` of `menu`, `hours`, `service` or `hours_exception` | removes that one claim |
| `reopening` | empty | sets activity to recent and adds the source |

A week with fewer than seven days is refused, so a partial report never
overwrites a confirmed schedule. A malformed or unsupported change refuses the
whole batch and names only its position.

### Verdicts

Every proposal gets one status in the ledger and the report.

- `applied` reached the proposed snapshot.
- `scheduled` and `active` are accepted dated notices, before and within their
  dates. They are on record only and are not in the snapshot. `retracted` is
  a retraction that removed such a notice from the ledger.
- `rejected` was rejected in review.
- `stale` was approved against another base revision, has an approval older
  than 14 days, a review that predates its observation, or dates that have
  passed. A menu change or menu retraction is also stale when the guide's
  menu for that source was checked after the observation.
- `duplicate` repeats a fact already proposed. `conflict` marks two approved
  proposals for the same field of one branch, and neither is applied.
- `held` cannot apply yet, for example an unknown branch or a future start.
- `late` is a notice that ended before the release day. Every notice that
  starts on or before the release day is flagged late as well, the same day
  included, whatever its status.

The ledger also records minutes from observation to review and, for applied
changes only, days from observation to release. For weekly `hours`, the guide
date (`updated`) and release lag use the observation day in McAllen. Other
changes keep their UTC observation dates. Running the same batch again
on its own output with its ledger changes nothing. A proposal id reused with
other content is refused.

### Dated notices

The site reads one weekly schedule per branch and has no field for a dated
exception. Writing a one-day closure into the weekly text would show diners a
closure every week until the next build. So a dated notice never changes
`public/data.json`. The confirmed weekly hours stay byte for byte as they
were, and a full `hours` change still applies as usual beside a notice.

An accepted notice lives in the ledger and in `review/notices.json`, with its
branch, start and end days, listed value and its state on the release day,
`scheduled`, `active` or `expired`. It is never recorded as applied or
published and gets no release day.

Any release with a scheduled or active notice carries a publication hold. The
summary lists the held ids under `hold`, and the report has a `PUBLICATION
HOLD` block with the operator instructions. No diner sees the notice, so do
not report it as published. Record on the ticket how each affected branch is
handled before the release goes out, or retract the notice. The first run
after a notice ends reports it as `expired`, removes it from the ledger and
lifts the hold. A missed build in between changes nothing public.

To check the dates without a release, replay the ledger. Running again with
the same base and ledger and a later `--as-of` shows each state in
`review/notices.json`, and `notice_view()` gives the same answer in a test.
Showing dated exceptions to diners needs a runtime change outside this tool.

### Release checks

- Public data must pass the field allowlist in `RECORD_KEYS`, the menu rules
  of the importer and the 620000 byte cap. No id, evidence reference or
  reviewer reaches the snapshot.
- The Explore index is bound to the ordered menu texts. Hours and price edits
  leave them unchanged, so the plan is `keep` with no embedding work, and
  `--index` verifies the existing file. When the texts change the batch is
  refused unless `--embed-budget N` covers every distinct text, or
  `--without-index` accepts a release with no index. The tool never builds.
  After a `rebuild` plan, run `build_index.py` and its `--check` as above.

### Publishing and rollback

Read `review/report.txt`, then copy `public/data.json` over `site/data.json`
in a pull request with any rebuilt index, and run the tests there. Nothing is
merged or deployed by this tool. To roll back, publish the previous release
folder's `public/data.json` again and continue from that folder's
`audit.json`. A ledger from another release is refused. The made-up cases
live in [tests/test_update_guide.py](../tests/test_update_guide.py).
