#!/usr/bin/env python3
"""Unattended gate from a finished research run to an hours change set.

Reads a sealed restaurant run folder read-only, decides which weekly hours
proposals may go on, and hands only those to update_guide.run, which builds
the release with its own checks. Standard library only. It runs no model,
opens no connection, follows no link and never writes to the run folder.
Guest text is data. Nothing in it is followed or copied to an output.

    python3 -IB research/gate_hours.py --run-dir RUN --base site/data.json \
        --sources SOURCES.json --index site/menu.idx --out-dir /tmp/vt-gate \
        [--now 2026-12-18T17:00:00Z] [--ledger LAST/release/review/audit.json] \
        [--dry-run]

Exit 0 wrote the folder, 1 refused the inputs, 2 deferred to a stop, a pause
or a running refresh. See research/hours-gate.md.
"""

from __future__ import annotations

import argparse
import collections
import contextlib
import datetime as dt
import fcntl
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import stat
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent


def _sibling(name: str):
    """Load a reviewed tool from this folder by path, never from the import path."""
    spec = importlib.util.spec_from_file_location("valley_gate_" + name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ug = _sibling("update_guide")
im, hours = ug.im, ug.hours

SUMMARY_KIND = "valley-table.hours-gate.v1"
WORKSPACE = "restaurants"
PROVIDER = "dining"
ROLES = ("branch", "review")
PROPOSAL_TEXT = ("id", "name", "street", "city", "status", "note")
PROPOSAL_NULL = ("url", "official", "hours", "second", "start", "end")
PROPOSAL_KEYS = frozenset(("kind",) + PROPOSAL_TEXT + PROPOSAL_NULL)
CHECK_KEYS = frozenset({"kind", "id", "seq", "verdict", "url", "reason"})
RUN_RE = re.compile(r"[A-Za-z0-9]{1,32}")
MID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")
# Any root name shaped like a wave. One that is not sealed blocks the run.
WAVE_NAME_RE = re.compile(r"w\d+|wave-\d+\.json")
# The first review wave names its proposal in the task. Later ones carry goal.seq.
FIRST_REVIEW = "01"
VERIFY_RE = re.compile(r"Verify #(\d{1,9}) ")
NUMBER = (int, float)
# The only wording a regular week may use. The site's reader also drops source
# notes and parentheticals, so anything beyond this is held before it is read.
LETTERS_RE = re.compile(r"[^\W\d_]+")
HOURS_WORDS = frozenset(
    "mon monday tue tues tuesday wed wednesday thu thur thurs thursday fri friday sat saturday"
    " sun sunday daily every day weekdays weekend weekends am pm noon midnight closed and to"
    " through thru".split()
)
HOURS_MARKS = frozenset("0123456789:,·&-‐‑‒–—−")

MAX_AGE = dt.timedelta(hours=24)
MAX_FILE_BYTES = 4_000_000
MAX_WAVES = 99
MAX_SEATS = 99
HELD = "held"
# Statuses that need nobody. Every other row goes to the review queue.
SETTLED = ("applied", "unchanged", "carried", "skipped")


class Deferred(Exception):
    """Not now. A stop, a pause or a running refresh. Nothing was written."""


# ---------------------------------------------------------------- reading


def load(data: bytes, where: str):
    return im.strict_json(ug.decode(data, where), where)


def shaped(value, where: str, *, exact: bool = False, **types) -> dict:
    """An object with these typed fields, and no others when exact."""
    good = isinstance(value, dict) and all(
        isinstance(value.get(key), kind) and not isinstance(value.get(key), bool)
        for key, kind in types.items()
    )
    if not good or (exact and set(value) != set(types)):
        ug.fail(f"{where}: malformed")
    return value


def listing(folder: str, where: str) -> dict[str, str]:
    """Names directly in a folder as file, folder or other. Nothing is followed."""
    found = {}
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                found[entry.name] = ("folder" if entry.is_dir(follow_symlinks=False)
                                     else "file" if entry.is_file(follow_symlinks=False)
                                     else "other")
    except OSError:
        ug.fail(f"{where}: cannot list folder")
    return found


def halted(run_dir: str) -> None:
    for name in ("STOP", "PAUSED"):
        if os.path.lexists(os.path.join(run_dir, name)):
            raise Deferred(f"the run folder holds {name}")


@contextlib.contextmanager
def shared_lock(run_dir: str):
    """Share refresh.lock without waiting and without creating it. Absent is fine."""
    handle = None
    try:
        handle = os.open(os.path.join(run_dir, "refresh.lock"),
                         os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        pass
    except OSError:
        ug.fail("run: refresh.lock is not a plain file")
    try:
        if handle is not None:
            if not stat.S_ISREG(os.fstat(handle).st_mode):
                ug.fail("run: refresh.lock is not a plain file")
            try:
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except OSError:
                raise Deferred("a refresh holds the run lock") from None
        yield
    finally:
        if handle is not None:
            os.close(handle)


def load_wave(run_dir: str, tag: str, digest: str) -> dict:
    """One sealed wave. Every file is hashed and parsed from the same bytes."""
    where = f"wave {tag}"
    config = shaped(
        load(ug.read_bytes(os.path.join(run_dir, f"wave-{tag}.json"), MAX_FILE_BYTES, where), where),
        where, role=str, model=str, goals=list, brief=str,
    )
    goals, role = config["goals"], config["role"]
    if role not in ROLES or not 1 <= len(goals) <= MAX_SEATS:
        ug.fail(f"{where}: role or goals are not supported")
    numbers = range(1, len(goals) + 1)
    names = {"receipt.json", "start.json", "end.json", "posts.json"}
    names |= {f"{kind}{number:02d}.json" for kind in "sv" for number in numbers}
    folder = os.path.join(run_dir, "w" + tag)
    if listing(folder, where) != dict.fromkeys(names, "file"):
        ug.fail(f"{where}: files are missing or unrelated")
    seal = hashlib.sha256()
    doc = {}
    for name in sorted(names):
        data = ug.read_bytes(os.path.join(folder, name), MAX_FILE_BYTES, where)
        seal.update(name.encode("utf-8") + data)
        doc[name.removesuffix(".json")] = data
    if seal.hexdigest() != digest:
        ug.fail(f"{where}: does not match its sealed digest")
    doc = {name: load(data, f"{where} {name}") for name, data in doc.items()}

    receipt = shaped(doc["receipt"], where + " receipt", run=str, workspace=str, provider=str,
                     model=str, requested=int, completed=int, seats=list)
    start = shaped(doc["start"], where + " start", start=NUMBER, base=int, tasks=list)
    end = shaped(doc["end"], where + " end", end=NUMBER, posts=int, head=int)
    run = receipt["run"]
    counts = {len(goals), len(receipt["seats"]), len(start["tasks"]), receipt["requested"],
              receipt["completed"]}
    if (not RUN_RE.fullmatch(run) or receipt["workspace"] != WORKSPACE
            or receipt["provider"] != PROVIDER or receipt["model"] != config["model"]
            or len(counts) != 1):
        ug.fail(f"{where}: the receipt does not match the wave")
    seats = {}
    for number, goal, seat, task in zip(numbers, goals, receipt["seats"], start["tasks"]):
        place = f"{where} seat {number}"
        shaped(goal, place, id=str, task=str)
        shaped(seat, place, seat=int, run=str, workspace=str, alias=str, code=str, outcome=str)
        alias = f"swarm-{run}-{number}"
        owned = (seat["seat"], seat["run"], seat["workspace"], seat["alias"], seat["outcome"])
        began = shaped(doc[f"s{number:02d}"], place, at=NUMBER, alias=str)
        trace = shaped(doc[f"v{number:02d}"], place, seat=int, at=NUMBER, blocked=dict,
                       errors=dict, tools=dict, ids=list, urls=list)
        ids, urls = trace["ids"], trace["urls"]
        if (owned != (number, run, WORKSPACE, alias, "completed") or not seat["code"].strip()
                or began["alias"] != alias or trace["seat"] != number or "issue" not in trace
                or len(ids) != 1 or not isinstance(ids[0], str) or not ids[0].strip()
                or any(not isinstance(value, str) for value in urls)
                or not goal["id"].strip() or not goal["task"].strip()
                or not isinstance(task, str) or not task.endswith(goal["task"])
                or not start["start"] <= began["at"] <= trace["at"] <= end["end"]):
            ug.fail(f"{place}: the receipt, start, trace and task do not agree")
        verify = None
        if role == "review":
            named = VERIFY_RE.match(goal["task"]) if tag == FIRST_REVIEW else None
            verify = goal.get("seq", int(named[1]) if named else None)
            if type(verify) is not int or (named and int(named[1]) != verify):
                ug.fail(f"{place}: the review goal names no proposal number")
        clean = trace["issue"] is None and not trace["blocked"] and not trace["errors"]
        seats[number] = {"alias": alias, "branch": goal["id"], "verify": verify,
                         "session": ids[0], "urls": frozenset(urls), "clean": clean,
                         "from": began["at"], "to": trace["at"]}

    listed = doc["posts"]
    if (not isinstance(listed, list) or len(listed) != end["posts"]
            or start["start"] > end["end"] or start["base"] > end["head"]):
        ug.fail(f"{where}: posts do not match the start and end records")
    posts, last = [], start["base"]
    for post in listed:
        shaped(post, where + " post", exact=True, mid=str, seq=int, seat=int, text=str, at=str,
               reply=(str, type(None)))
        moment = ug.as_moment(post["at"], where + " post")
        seat = seats.get(post["seat"])
        if (not MID_RE.fullmatch(post["mid"]) or seat is None
                or not last < post["seq"] <= end["head"]
                or not seat["from"] <= moment.timestamp() <= seat["to"]):
            ug.fail(f"{where}: a post is out of order, outside its seat's time or not from a seat")
        last = post["seq"]
        raw = post["text"].encode("utf-8", "surrogatepass")
        posts.append(dict(post, moment=moment, sha256=ug.sha(raw), size=len(raw)))
    return {"tag": tag, "role": role, "seats": seats, "posts": posts,
            "base": start["base"], "head": end["head"], "start": start["start"], "end": end["end"]}


def load_run(run_dir: str) -> tuple[bytes, list[dict]]:
    """The frozen catalog and every sealed wave, or a refusal of the whole run.

    Other root entries, such as launcher scripts and logs, are never opened.
    """
    found = listing(run_dir, "run")
    want = {"catalog.json": "file", "refresh-state.json": "file"}
    if any(found.get(name) != kind for name, kind in want.items()):
        ug.fail("run: the catalog or the refresh state is missing or not a plain file")
    path = os.path.join(run_dir, "refresh-state.json")
    state_raw = ug.read_bytes(path, MAX_FILE_BYTES, "refresh state")
    state = shaped(load(state_raw, "refresh state"), "refresh state", schema=int,
                   completed_waves=list, wave_digests=dict)
    if state["schema"] != 1 or state.get("uncertain") is not False:
        ug.fail("refresh state: uncertain or not schema 1")
    digests = state["wave_digests"]
    tags = sorted(digests)
    if (not 1 <= len(tags) <= MAX_WAVES or tags != [f"{number:02d}" for number in range(len(tags))]
            or any(not isinstance(value, str) or not im.SHA256_RE.fullmatch(value)
                   for value in digests.values())
            or any(type(number) is not int or f"{number:02d}" not in digests
                   for number in state["completed_waves"])):
        ug.fail("refresh state: sealed waves are malformed")
    for tag in tags:
        want |= {f"wave-{tag}.json": "file", "w" + tag: "folder"}
    if any(found.get(name) != kind for name, kind in want.items()):
        ug.fail("run: a sealed wave is missing or not a plain file and folder")
    if any(WAVE_NAME_RE.fullmatch(name) and name not in want for name in found):
        ug.fail("run: a wave is not sealed")

    waves = [load_wave(run_dir, tag, digests[tag]) for tag in tags]
    seats = [seat for wave in waves for seat in wave["seats"].values()]
    if (len({seat["alias"] for seat in seats}) != len(seats)
            or len({seat["session"] for seat in seats}) != len(seats)):
        ug.fail("run: an alias or a session is shared by two seats")
    for prior, wave in zip([None] + waves, waves):
        if wave["role"] == "review" and (prior is None or prior["role"] != "branch"):
            ug.fail(f"wave {wave['tag']}: a review wave does not follow a branch wave")
        if prior and (wave["base"] < prior["head"] or wave["start"] < prior["end"]):
            ug.fail(f"wave {wave['tag']}: starts before the wave ahead of it ended")
    posts = [post for wave in waves for post in wave["posts"]]
    if (len({post["mid"] for post in posts}) != len(posts)
            or any(first["moment"] > later["moment"] for first, later in zip(posts, posts[1:]))):
        ug.fail("run: posts repeat or are out of order")
    if ug.read_bytes(path, MAX_FILE_BYTES, "refresh state") != state_raw:
        ug.fail("refresh state: changed while the run was read")
    catalog = ug.read_bytes(os.path.join(run_dir, "catalog.json"), im.MAX_BASE_BYTES, "catalog")
    return catalog, waves


def load_sources(path: str) -> dict[str, str]:
    """The operator's verified page for each branch. No proposal can add to it."""
    data = load(ug.read_bytes(path, ug.MAX_CHANGES_BYTES, "sources"), "sources")
    if not isinstance(data, dict) or any(
        not im.RESTAURANT_ID_RE.fullmatch(branch) for branch in data
    ):
        ug.fail("sources: expected an object of branch id to link")
    return {branch: im.clean_url(url, "sources") for branch, url in data.items()}


def by_id(raw: bytes, where: str) -> dict[str, dict]:
    return {record["id"]: record for record in im.parse_base(ug.decode(raw, where))["restaurants"]}


# ---------------------------------------------------------------- deciding


def guest(post: dict, kind: str, keys: frozenset) -> dict | None:
    """A guest post as one strict object of the expected kind, or None."""
    if post["size"] > im.MAX_POST_BYTES:
        return None
    try:
        payload = im.strict_json(post["text"], "post")
    except im.MenuImportError:
        return None
    if not isinstance(payload, dict) or set(payload) != keys or payload["kind"] != kind:
        return None
    return payload


def proposal_of(post: dict) -> dict | None:
    """A top-level hours.v1 post with typed fields. Link and hours may be null."""
    payload = guest(post, "hours.v1", PROPOSAL_KEYS)
    if (payload is None or post["reply"] is not None
            or any(not isinstance(payload[key], str) for key in PROPOSAL_TEXT)
            or any(not isinstance(payload[key], (str, type(None))) for key in PROPOSAL_NULL)):
        return None
    return payload


def plain_hours(text: str) -> bool:
    """Only days, times and separators. No note, source, parenthetical or other script."""
    rest = LETTERS_RE.sub("", text)
    return (set(LETTERS_RE.findall(text.casefold())) <= HOURS_WORDS
            and all(char.isspace() or char in HOURS_MARKS for char in rest))


def identity(record: dict) -> tuple:
    city = record.get("city")
    return (record.get("name"), record.get("street"),
            city.removesuffix(", TX") if isinstance(city, str) else city)


def target(check: dict, by_mid: dict, sources: dict) -> dict | None:
    """The proposal a check clearly passes, by exact reply, number, branch and source."""
    item = by_mid.get(check["post"]["reply"])
    body = guest(check["post"], "hours-check.v1", CHECK_KEYS)
    if item is None or body is None:
        return None
    seat, branch, seq = check["seat"], item["branch"], item["post"]["seq"]
    url = sources.get(branch)
    clear = (
        check["wave"] == item["wave"] + 1
        and type(body["seq"]) is int and body["seq"] == seq == seat["verify"]
        and body["verdict"] == "pass"
        and isinstance(body["reason"], str) and body["reason"].strip()
        and body["id"] == branch == seat["branch"] == item["payload"]["id"]
        and url is not None and body["url"] == url and url in seat["urls"] and seat["clean"]
        and item["post"]["moment"] < check["post"]["moment"]
    )
    return item if clear else None


def verdict(item: dict, base: dict, catalog: dict, sources: dict, notices: dict,
            claims: set, checks: list[dict], now: dt.datetime) -> tuple[str, str]:
    """One proposal's status and reason. The first rule that fails decides."""
    payload, post, seat, branch = item["payload"], item["post"], item["seat"], item["branch"]
    if payload["id"] != branch:
        return HELD, "names a branch its seat was not assigned"
    if None in (payload["url"], payload["official"], payload["hours"]):
        return HELD, "reports no official source or no weekly hours"
    if not seat["clean"]:
        return HELD, "the seat trace reports a problem"
    known, live = catalog.get(branch), base.get(branch)
    if (known is None or live is None or not im.RESTAURANT_ID_RE.fullmatch(branch)
            or any(identity(record) != identity(payload) for record in (known, live))):
        return HELD, "not an exact match for the known branch"
    url = sources.get(branch)
    if url is None or payload["url"] != url or payload["official"] != url:
        return HELD, "the source is not the operator verified page for this branch"
    listed = known.get("sources")
    if not isinstance(listed, list) or not any(
        isinstance(source, dict) and source.get("url") == url for source in listed
    ):
        return HELD, "the source is not an established catalog source"
    if url not in seat["urls"]:
        return HELD, "the source is missing from the seat trace"
    if payload["status"] != "listed" or any(payload[key] is not None for key in ("second", "start", "end")):
        return HELD, "not regular weekly hours, it has a second source, a status or dates"
    if item["noted"]:
        return HELD, "the hours carry a note or wording beyond days and times"
    week = item["week"]
    if hours.UNCLEAR in week:
        return HELD, "the hours are ambiguous or unreadable"
    if hours.NOT_LISTED in week:
        return HELD, "a partial week"
    if hours.ALL_DAY in week or set(week) == {hours.CLOSED}:
        return HELD, "an all closed or round the clock week is not supported"
    item["weekly"] = dict(zip(ug.WEEKDAYS, week))
    try:
        ug.clean_value("hours", {"weekly": item["weekly"]}, "hours")
    except ug.UpdateError:
        return HELD, "the site cannot show this week"
    if week == hours.week(ug.own_hours(live)):
        return "unchanged", "the guide already lists these hours"
    if live != known:
        return HELD, "the branch changed since the research catalog"
    if notices.get(branch):
        return HELD, "the branch has a dated notice on record"
    if len(claims) > 1:
        return HELD, "conflicting or malformed claims for this branch"
    if post["moment"] > now:
        return HELD, "posted after the gate time"
    if now - post["moment"] > MAX_AGE:
        return "stale", "observed more than 24 hours before the gate time"
    # Every check on the branch counts, linked to this proposal or not.
    if any(check["target"] is None for check in checks):
        return HELD, "a check on this branch is negative, partial, malformed or mislinked"
    passes = [check for check in checks if check["target"] is item]
    fresh = [check for check in passes
             if dt.timedelta(0) <= now - check["post"]["moment"] <= MAX_AGE]
    if not passes:
        return HELD, "no checked reply"
    if not fresh:
        return HELD, "the passing check is not fresh"
    item["review"] = fresh[0]
    return "approved", ""


def decide(waves: list[dict], base: dict, catalog: dict, sources: dict, ledger: dict,
           now: dt.datetime) -> tuple[list[dict], list[dict]]:
    """A row for every branch seat and post, and the proposals that may go on."""
    known = {entry["id"]: entry for entry in ledger["entries"]}
    rows, items, checks = [], [], []
    by_mid: dict[str, dict] = {}
    owner: dict[str, str] = {}
    claims: dict[str, set] = {}
    for index, wave in enumerate(waves):
        for post in wave["posts"]:
            seat = wave["seats"][post["seat"]]
            branch = seat["branch"]
            row = {"wave": wave["tag"], "seat": post["seat"], "branch": branch,
                   "alias": seat["alias"], "seq": post["seq"], "mid": post["mid"],
                   "sha256": post["sha256"]}
            if wave["role"] == "review":
                checks.append({"wave": index, "seat": seat, "post": post, "row": row})
                continue
            rows.append(row)
            owner[post["mid"]] = branch
            payload = proposal_of(post)
            change_id = f"{seat['alias']}.{post['seq']}"
            entry = known.get(change_id)
            # The ledger keeps what it decided. The same id for other content is refused.
            if entry is not None and tuple(
                entry.get(key) for key in ("evidence", "branch", "kind", "source")
            ) != ("sha256:" + post["sha256"], branch, "hours", payload and payload["url"]):
                ug.fail("ledger: a change id was used for another proposal")
            if payload is None:
                row.update(status="malformed", reason="not one hours.v1 proposal")
                claims.setdefault(branch, set()).add(("malformed", post["seq"]))
                continue
            listed = payload["hours"]
            noted = listed is not None and not plain_hours(listed)
            item = {"id": change_id, "wave": index, "seat": seat, "branch": branch, "post": post,
                    "payload": payload, "row": row, "noted": noted,
                    "week": None if listed is None or noted else hours.week(listed)}
            items.append(item)
            by_mid[post["mid"]] = item
            # An annotated week claims its own raw text, never the week a clean post reads to.
            claims.setdefault(branch, set()).add((listed if noted else item["week"],) + tuple(
                payload[key] for key in ("id", "url", "official", "status", "second", "start", "end")))
            if entry is not None:
                row.update(status="carried", reason="already in the ledger as " + entry["status"])
        if wave["role"] == "branch":
            quiet = set(wave["seats"]) - {post["seat"] for post in wave["posts"]}
            rows += [{"wave": wave["tag"], "seat": number, "branch": wave["seats"][number]["branch"],
                      "alias": wave["seats"][number]["alias"], "status": "skipped",
                      "reason": "the seat posted nothing"} for number in sorted(quiet)]

    # A check belongs to its seat's assigned branch and to the branch it replies to.
    scope: dict[str, list[dict]] = {}
    for check in checks:
        check["target"] = target(check, by_mid, sources)
        reply = check["post"]["reply"]
        for branch in {check["seat"]["branch"], owner.get(reply)} - {None}:
            scope.setdefault(branch, []).append(check)
        if reply not in owner:
            rows.append(dict(check["row"], status=HELD, reason="a review that replies to no proposal"))

    approved, seen = [], set()
    for item in items:
        row, branch = item["row"], item["branch"]
        row["reviews"] = [check["post"]["seq"] for check in scope.get(branch, [])]
        if "status" in row:
            continue
        status, reason = verdict(item, base, catalog, sources, ledger["exceptions"],
                                 claims[branch], scope.get(branch, []), now)
        if status == "approved" and branch in seen:
            status, reason = "duplicate", "the same hours as an earlier approved proposal"
        row.update(status=status, reason=reason)
        if status == "approved":
            seen.add(branch)
            approved.append(item)
    return rows, approved


def change(item: dict, revision: str) -> dict:
    """An update_guide change. Ids, times and attribution come from receipts, never guest text."""
    post, review = item["post"], item["review"]
    return {
        "id": item["id"], "branch": item["branch"], "kind": "hours",
        "source": item["payload"]["url"],
        "observation": {"id": item["id"], "observed_at": post["at"], "published_at": None},
        "effective_from": hours.local_date(post["moment"]).isoformat(), "effective_to": None,
        "evidence": "sha256:" + post["sha256"], "base_revision": revision,
        "review": {"state": "approved", "reviewer": review["seat"]["alias"],
                   "reviewed_at": review["post"]["at"]},
        "value": {"weekly": item["weekly"]},
    }


# ---------------------------------------------------------------- run


def pretty(value) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def run(run_dir, base, sources, out_dir, *, now=None, index=None, ledger=None,
        dry_run: bool = False) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    run_dir, out_dir = str(run_dir), str(out_dir)
    try:
        ug.check_out(out_dir)
        if pathlib.Path(os.path.realpath(out_dir)).is_relative_to(os.path.realpath(run_dir)):
            ug.fail("output: must be outside the run folder")
        # The lock is held from the first read to the move into place.
        with shared_lock(run_dir):
            halted(run_dir)
            return _run(run_dir, str(base), str(sources), out_dir, now,
                        None if index is None else str(index),
                        None if ledger is None else str(ledger), dry_run)
    except im.MenuImportError as error:
        raise ug.UpdateError(str(error)) from None


def _run(run_dir, base, sources, out_dir, now, index, ledger, dry_run) -> dict:
    catalog_raw, waves = load_run(run_dir)
    base_raw = ug.read_bytes(base, im.MAX_BASE_BYTES, "base snapshot")
    prior = ug.empty_ledger()
    if ledger is not None:
        prior = ug.parse_ledger(ug.decode(ug.read_bytes(ledger, ug.MAX_LEDGER_BYTES, "ledger"), "ledger"))
    rows, approved = decide(waves, by_id(base_raw, "base snapshot"), by_id(catalog_raw, "catalog"),
                            load_sources(sources), prior, now)
    changes = {"kind": ug.CHANGES_KIND,
               "changes": [change(item, ug.sha(base_raw)) for item in approved]}

    try:
        stage = tempfile.mkdtemp(prefix=".hours-gate-", dir=os.path.dirname(os.path.abspath(out_dir)))
    except OSError:
        ug.fail("output: cannot write gate folder")
    day = hours.local_date(now).isoformat()
    try:
        path = os.path.join(stage, "changes.json")
        pathlib.Path(path).write_bytes(pretty(changes))
        release = ug.run(base, os.path.join(stage, "release"), day,
                         changes=path, ledger=ledger, index=index)
        audit = json.loads(pathlib.Path(stage, "release", "review", "audit.json").read_bytes())
        final = {entry["id"]: entry for entry in audit["entries"]}
        for item in approved:
            entry = final[item["id"]]
            item["row"].update(change=item["id"], status=entry["status"],
                               reason=entry["reason"] or "reached the proposed snapshot")
        summary = {
            "kind": SUMMARY_KIND, "now": ug.iso(now), "as_of": day, "dry_run": dry_run,
            "parent": release["base_revision"], "revision": release["revision"],
            "counts": dict(sorted(collections.Counter(row["status"] for row in rows).items())),
            "proposals": rows, "release": release,
        }
        pathlib.Path(stage, "summary.json").write_bytes(pretty(summary))
        pathlib.Path(stage, "queue.json").write_bytes(pretty(
            {"kind": SUMMARY_KIND, "queue": [row for row in rows if row["status"] not in SETTLED]}))
        halted(run_dir)
        if not dry_run:
            if os.path.lexists(out_dir):
                ug.fail("output: folder already exists")
            os.rename(stage, out_dir)
    except OSError:
        ug.fail("output: cannot write gate folder")
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Gate weekly hours from a finished research run into a guide release, offline."
    )
    parser.add_argument("--run-dir", required=True, help="sealed research run folder, read only")
    parser.add_argument("--base", required=True, help="current public snapshot JSON, never written")
    parser.add_argument("--sources", required=True, help="operator JSON of branch id to verified link")
    parser.add_argument("--index", required=True, help="existing menu.idx, verified by the updater")
    parser.add_argument("--out-dir", required=True, help="new private folder, must not exist")
    parser.add_argument("--now", help="gate time in UTC, default the clock")
    parser.add_argument("--ledger", help="release/review/audit.json of the release that produced the base")
    parser.add_argument("--dry-run", action="store_true", help="check everything and keep nothing")
    args = parser.parse_args(argv)
    try:
        now = ug.as_moment(args.now, "now") if args.now else None
        summary = run(args.run_dir, args.base, args.sources, args.out_dir, now=now,
                      index=args.index, ledger=args.ledger, dry_run=args.dry_run)
    except Deferred as wait:
        print(f"gate_hours: deferred, {wait}", file=sys.stderr)
        return 2
    except ug.UpdateError as error:
        print(f"gate_hours: refused, {error}", file=sys.stderr)
        return 1
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
