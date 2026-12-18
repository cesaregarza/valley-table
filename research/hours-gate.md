# Hours gate

`gate_hours.py` is the unattended gatekeeper between a finished restaurant
research run and the guide updater. It reads one sealed run folder, decides
which regular weekly hours may go on, and passes only those to
`update_guide.run`, which builds a normal release with its own validations and
index checks. It retires the manual transfer of eligible hours and nothing
else.

It is offline and standard library only. It runs no model, opens no
connection, follows no link, contacts no board and replays no seat. It never
writes to the run folder, the base or `site/`. A model may suggest a change or
triage the review queue later. It gets no publisher authority here. This path
is a local rehearsal. Publishing stays a separate step with a separate owner.

```sh
python3 -IB research/gate_hours.py --run-dir RUN --base site/data.json \
    --sources SOURCES.json --index site/menu.idx \
    --out-dir /srv/valley-table/gate/2026-12-18T1700 \
    [--now 2026-12-18T17:00:00Z] [--ledger LAST/release/review/audit.json] \
    [--dry-run]
```

| exit | meaning |
| --- | --- |
| 0 | The folder was written, or the dry run passed. The summary is on stdout. |
| 1 | Refused. An input is damaged, uncertain or mismatched. Nothing was written. |
| 2 | Deferred. `STOP`, `PAUSED` or a running refresh. Nothing was written. Try again later. |

A refusal or deferral leaves every earlier gate folder as it was, so the last
good output is preserved.

## Trusted inputs

- `--run-dir` is the runner's folder for one research run. The files named
  below are trusted locally. Guest post text is not.
- `--base` is the current public snapshot. `--ledger` is the `audit.json` of
  the release that produced that base. Both follow the updater's contract,
  and the updater refuses a ledger that belongs to another base.
- `--sources` is an operator file kept outside any agent's reach, such as
  `{"branch-id": "https://restaurant.example/contact/"}`. Each link is the
  exact first-party page the operator verified for that branch before
  deployment. A proposal cannot add a branch or a link to it.
- `--index` is the existing `menu.idx`. Hours never change menu texts, so the
  updater verifies it and plans no embedding work.
- `--now` is the gate time in UTC and defaults to the clock. The release day
  is that moment in McAllen.

## Run folder checks

Any failure here refuses the whole run.

- The gate reads `catalog.json`, `refresh-state.json`, and one `wave-NN.json`
  plan with one `wNN/` folder for each sealed wave. Each must be a plain file
  or folder, never a link. Other root entries, such as launcher scripts,
  logs, `__pycache__`, a config or `run.lock`, are ignored and never opened.
- Any root name shaped like `wNN` or `wave-NN.json` that has no sealed digest
  blocks the run, so a started wave cannot be skipped over.
- `refresh-state.json` must be schema 1 with `uncertain` false. Its
  `wave_digests` name every sealed wave, numbered from `00` with no gap, and
  every completed wave has a digest.
- Each `wNN/` must hold exactly its receipt, start, end, posts and one start
  and one trace file per seat, all plain files. The SHA-256 over each sorted
  file name and its bytes must equal the sealed digest. Files are parsed from
  the bytes that were hashed.
- The receipt must be for the `restaurants` workspace, the `dining` provider
  and the wave's model, with every requested seat completed. Seats are
  numbered from 1 in goal order. Each has the alias `swarm-RUN-SEAT`, a
  nonblank code and exactly one nonblank session id. No alias or session
  repeats anywhere in the run, so no agent reviews its own post.
- The sealed start record must hold one task per seat, and each task must end
  with that seat's nonblank goal task.
- A review goal must name its proposal number. The first review wave, `01`,
  says it as `Verify #N ` at the start of the task. Every later review wave
  carries an integer `seq`. When both are present they must agree.
- Posts must come from a seat of the wave, with sequence numbers above the
  wave's base, up to its head and rising. No message id repeats.
- A review wave must directly follow a branch wave.

### Clock checks

- Within a wave, `start <= sNN.at <= post.at <= vNN.at <= end` must hold for
  every seat and each of its posts. Anything outside refuses the run.
- A wave must not start before the wave ahead of it ended, and post times
  must not run backwards across the run.
- A proposal must be posted within 24 hours before `--now`, and so must its
  passing check. A post dated after `--now` is held.
- The updater refuses a release day earlier than the last run in the ledger.

## Proposal rules

Every branch seat and every branch post gets one row in `summary.json` with a
status, a fixed reason and a minimal reference of wave, seat, alias, sequence
number, message id and the SHA-256 of the post text. No post text, note or
review reason is ever copied, and none is read as an instruction.

A proposal goes on only when all of these hold.

1. Its text is one strict `hours.v1` object with exactly the agreed keys.
   `url`, `official` and `hours` may be null in the schema. Such a proposal
   is well formed and is held as reporting no source or no hours.
2. It names the branch its seat was assigned in the wave goals.
3. Its name and street equal the frozen catalog and the base exactly. The
   city may carry a trailing `, TX` and nothing else differs.
4. `url` and `official` both equal the operator's link for that branch, that
   link is already a source of the branch in the frozen catalog, and it is in
   the seat's trace.
5. `status` is `listed` and `second`, `start` and `end` are null. A closure,
   an exception, a date window or a second source is held.
6. The site's hours reader shows all seven days from the text, such as
   `Sun–Thu 11am–10pm · Fri–Sat 11am–11pm`. An unreadable, hedged, partial,
   all closed or round the clock week is held.
7. The whole base record of the branch equals the frozen catalog. Changed
   hours, a removed source link or a retracted service all hold it. Changes
   on other branches do not matter.
8. The ledger holds no dated notice for the branch.
9. Every post from a seat assigned the branch makes the same claim. A
   different week, link or status, a null one or a malformed post holds every
   proposal for the branch.
10. It was posted within 24 hours before the gate time.
11. A post in the review wave directly after it replies to its message id
    with one strict `hours-check.v1` object. That check has the verdict
    `pass`, a nonblank reason, the same branch, sequence number and link,
    comes from a seat assigned that branch and that proposal number whose
    trace holds the link, and is fresh.
12. No other check on the branch falls short of that. Checks are gathered by
    the reviewing seat's assigned branch and by the post they reply to. One
    negative, partial, uncertain, malformed or mislinked check holds every
    proposal for the branch, whatever it replies to.
13. Neither seat's trace reports an issue, a block or an error.

| status | meaning |
| --- | --- |
| `applied` | Reached the proposed snapshot through the updater. |
| `unchanged` | The guide already lists the same week. Nothing to do. |
| `carried` | Already decided in the given ledger. Not sent again. |
| `duplicate` | The same claim as an earlier approved proposal for the branch. |
| `skipped` | The seat posted nothing. |
| `held` | A rule above failed. The reason says which. |
| `stale` | Older than 24 hours, or set aside as stale by the updater. |
| `malformed` | Not one `hours.v1` object. |
| `conflict` | Set aside by the updater against another change. |

A post is `carried` only when the ledger entry with its change id has the
same post SHA-256, branch, source and kind. The same id for any other content
refuses the run. The gate never rebuilds an old change under a new base.

## Outputs

The gate writes a private staging folder beside `--out-dir` and moves it into
place only after every step has passed. The folder must be new and must sit
outside the repository or under the ignored `research/private/`.

- `changes.json` is the approved change set in the updater's format. Change
  ids, the reviewer and all times come from receipts and launcher records.
- `release/` is exactly what `update_guide.run` wrote. `public/data.json` is
  the only file meant for the site. `review/audit.json` is the next ledger.
- `summary.json` holds every row, the counts by status, `parent` and
  `revision` of the snapshot, and the updater's own summary under `release`.
- `queue.json` holds the rows that need a person or a later triage step.

`--dry-run` does all of the above, prints the summary and keeps nothing.

Running the same inputs again gives the same change set and snapshot. Running
on the previous output with its ledger reports the earlier proposals as
`carried`, and without the ledger as `unchanged`. Neither applies a change
twice.

## Notices and holds from the updater

The updater keeps dated notices in the ledger and never in the snapshot. The
gate adds none, since it only sends weekly hours, but it honours what is on
record.

- A branch with a notice in the ledger is held at rule 8 until the notice
  expires or is retracted through an operator change set.
- While any notice is scheduled or active, the updater's summary lists it
  under `release.hold` and `review/report.txt` carries a `PUBLICATION HOLD`
  block. That release is held. It is not published and not adopted.
- A release can change only the audit. An expired notice leaving the ledger,
  or a change the updater set aside as stale or conflicting, gives
  `revision` equal to `parent` with a new `audit.json`. The snapshot and the
  ledger are still one pair. Adopt both or neither.

## Scheduling handoff

The gate is meant for a timer on the trusted host, with no assistant awake.
The schedule is not installed by this change. The scheduler keeps one record
of the accepted state, which is a snapshot and the ledger that produced it.
Each tick should

1. pick a new output folder name, for example the UTC time of the tick
2. run the command with the accepted snapshot as `--base` and its paired
   ledger as `--ledger`, or `site/data.json` and no ledger before any release
   has been accepted
3. on exit 2, do nothing and wait for the next tick
4. on exit 1, alert the operator and change nothing
5. on exit 0, leave the folder for the release owner and change nothing yet

A gate folder is a proposal. It becomes the accepted state only when the
release owner has accepted and published its `release/public/data.json`.
From then on the base is that file and the ledger is the
`release/review/audit.json` beside it. Never take the base from one folder
and the ledger from another. Never adopt

- a staging folder named `.hours-gate-*`
- a dry run, which keeps nothing to adopt
- a refused or deferred run
- a held release, one whose summary has a nonempty `release.hold`
- a folder the release owner has not accepted, however clean its summary

Until a folder is accepted, later ticks keep running against the old accepted
pair and report the same proposals again, each in its own new folder. That is
safe, since no change is applied twice.

Overlap is safe. When the runner provides `refresh.lock` the gate takes a
shared, nonblocking lock on it and holds it from the first read to the move
into place, so it defers while a refresh writes and no refresh starts under
it. A lock that is a link or not a plain file refuses the run. Two gate runs
never share an output folder, since an existing folder is refused and staging
is private to each run. To stop the gate, create `STOP` or `PAUSED` in the
run folder. It is checked before reading and again just before the move. A
crash leaves no output folder. A staging folder left by a killed process
holds nothing live and can be removed by the operator.

## Operator rehearsal

The four-round pilot is rehearsed privately by the operator against the real
run folder with `--dry-run` first, then with a new folder under
`research/private/` or outside the repository. Compare `summary.json` with the
expected held, skipped, changed and unchanged branches, run it again for the
fresh replay, and chain it with the ledger. The made-up equivalents of the
pilot, false pass, duplicate, drift, conflicting review, stop and crash cases
live in [tests/test_gate_hours.py](../tests/test_gate_hours.py).

## Limits

- Regular weekly hours only. Menus, openings, closures and dated notices
  still go through an operator change set.
- A branch needs an operator link that is already one of its catalog sources.
- Source links follow the importer's link rules, so a link with a query or a
  fragment is refused in the sources file.
- The gate trusts the launcher's `at`, `seq` and `reply` fields and the
  runner's plans and receipts. It checks them against each other and never
  against the board.
