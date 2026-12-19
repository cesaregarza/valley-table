#!/usr/bin/env python3
"""Offline guide update from an approved change set.

Reads the current public snapshot, a small file of reviewed proposals and the
ledger of the previous release, then writes a new release folder holding a
proposed snapshot, a before and after report, the list of material changes
and a private ledger. Standard library only. It opens no connection, reads no
key and never embeds text. The site never imports this file.

    python3 -IB research/update_guide.py --base site/data.json \
        --changes CHANGES.json --as-of 2026-12-18 --out-dir /tmp/vt-release

Nothing is written until every check has passed, and the base is never
touched, so a refused batch leaves the last good release as it was.
"""

from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shutil
import sys
import tempfile
from typing import Any, Iterable, Sequence

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent
SITE_DIR = str(REPO / "site")
if SITE_DIR not in sys.path:
    sys.path.insert(0, SITE_DIR)

import discovery  # noqa: E402
import hours  # noqa: E402
import semantic  # noqa: E402
import server  # noqa: E402


def _sibling(name: str):
    """Load a reviewed tool from this folder by path, never from the import path."""
    spec = importlib.util.spec_from_file_location("valley_update_" + name, HERE / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


im = _sibling("import_menus")

CHANGES_KIND = "valley-table.guide-changes.v1"
LEDGER_KIND = "valley-table.guide-ledger.v1"
KINDS = ("opening", "hours", "hours_exception", "menu", "retraction", "reopening")
CHANGE_KEYS = frozenset({
    "id", "branch", "kind", "source", "observation", "effective_from",
    "effective_to", "evidence", "base_revision", "review", "value",
})
OBSERVATION_KEYS = frozenset({"id", "observed_at", "published_at"})
REVIEW_KEYS = frozenset({"state", "reviewer", "reviewed_at"})
LEDGER_KEYS = frozenset({"kind", "revision", "parent", "as_of", "entries", "exceptions", "runs"})
NOTICE_KEYS = frozenset({"id", "from", "to", "listed"})

# The public allowlist. These are the fields the site reads today.
TOP_KEYS = ("updated", "research", "restaurants")
RECORD_KEYS = frozenset({
    "id", "name", "brand", "city", "street", "cuisine", "food", "description",
    "hours", "price", "priceBasis", "menu", "menus", "activity", "serviceDate",
    "checked", "sources", "atmosphere",
})
SOURCE_KEYS = frozenset({"label", "url"})
OPENING_REQUIRED = frozenset({"name", "street", "city", "cuisine"})
OPENING_OPTIONAL = frozenset({"food", "brand"})
SOURCE_LABEL = "Restaurant details"

ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")
EVIDENCE_RE = re.compile(r"sha256:[0-9a-f]{64}")
PHONE_RE = re.compile(r"\d{3}[\s.)-]{1,2}\d{3}[\s.-]\d{4}")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")

APPROVAL_DAYS = 14
MAX_NOTICE_DAYS = 7
MAX_CHANGES = 200
MAX_CHANGES_BYTES = 1_000_000
MAX_LEDGER_BYTES = 4_000_000
MAX_TEXT_CHARS = 110
ONE_DAY = dt.timedelta(days=1)

# Statuses of proposals that passed review and are on record. Only applied
# ones are in the public snapshot. Scheduled and active are dated notices,
# which stay in the private ledger.
ACCEPTED = ("applied", "scheduled", "active")
RUNTIME_LIMIT = (
    "The site reads one weekly schedule per branch and has no field for a dated"
    " exception. A dated notice is therefore never written to public/data.json."
    " The confirmed weekly hours stay byte for byte as they were."
)
NOT_PUBLISHED = "accepted and kept outside the public guide, not published"


class UpdateError(Exception):
    """A refusal of the whole batch. Messages name a place and a reason only."""


class Skip(Exception):
    """One proposal is set aside with a status and a reason. The batch goes on."""

    def __init__(self, status: str, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


class Unshowable(Exception):
    """A week the site's hours reader would not show as written."""


def fail(message: str):
    raise UpdateError(message)


# ---------------------------------------------------------------- values


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def as_day(value: Any, where: str, *, nullable: bool = False) -> dt.date | None:
    if value is None and nullable:
        return None
    if not im.valid_day(value):
        fail(f"{where}: not a YYYY-MM-DD day")
    return dt.date.fromisoformat(value)


def as_moment(value: Any, where: str, *, nullable: bool = False) -> dt.datetime | None:
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not im.AT_RE.fullmatch(value):
        fail(f"{where}: not UTC ISO time")
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        fail(f"{where}: not UTC ISO time")


def as_id(value: Any, where: str) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        fail(f"{where}: id is malformed")
    return value


def exact_keys(obj: Any, keys: Iterable[str], where: str) -> dict:
    if not isinstance(obj, dict) or set(obj) != set(keys):
        fail(f"{where}: keys are not exactly {', '.join(sorted(keys))}")
    return obj


def plain(value: Any, where: str) -> str:
    """Short public text under the dish rules, with no link, markup or phone number."""
    try:
        text = im.clean_dish(value, where)
    except im.MenuImportError:
        fail(f"{where}: text is not allowed")
    if len(text) > MAX_TEXT_CHARS or PHONE_RE.search(text):
        fail(f"{where}: text is not allowed")
    return text


def own_hours(record: dict) -> str:
    value = record.get("hours")
    return value if isinstance(value, str) else ""


# ---------------------------------------------------------------- hours


def day_value(entry: Any, where: str) -> str:
    """One day as the site would show it. A time range, Closed or not listed."""
    if not isinstance(entry, str) or not entry or len(entry) > 60 or entry != entry.strip():
        fail(f"{where}: hours entry is not text")
    folded = entry.casefold()
    if folded == "closed":
        return hours.CLOSED
    if folded == hours.NOT_LISTED:
        return hours.NOT_LISTED
    week = hours.week("Mon " + entry)
    lone = all(value == hours.NOT_LISTED for value in week[1:])
    if not lone or week[0] in (hours.UNCLEAR, hours.NOT_LISTED, hours.CLOSED):
        fail(f"{where}: hours entry is not one readable time range")
    return week[0]


def week_text(week: Sequence[str]) -> str:
    """Hours text for seven shown values, checked against the site's reader."""
    runs: list[list] = []
    for index, value in enumerate(week):
        if runs and runs[-1][2] == value:
            runs[-1][1] = index
        else:
            runs.append([index, index, value])
    parts = []
    for first, last, value in runs:
        label = DAY_NAMES[first] if first == last else f"{DAY_NAMES[first]}–{DAY_NAMES[last]}"
        parts.append(f"{label} {value}")
    text = " · ".join(parts)
    if tuple(hours.week(text)) != tuple(week):
        raise Unshowable()
    return text


def notice_state(notice: dict, as_of: dt.date) -> str:
    """Where a dated notice stands on one day. It is never a public state."""
    today = as_of.isoformat()
    if notice["to"] < today:
        return "expired"
    return "scheduled" if notice["from"] > today else "active"


def notice_view(exceptions: dict[str, list[dict]], as_of: dt.date) -> list[dict]:
    """Every notice on record with its state on that day, for replay and review."""
    return [
        dict(notice, branch=branch, state=notice_state(notice, as_of))
        for branch in sorted(exceptions)
        for notice in sorted(exceptions[branch], key=lambda item: (item["from"], item["id"]))
    ]


# ---------------------------------------------------------------- inputs


def read_bytes(path: str, cap: int, where: str) -> bytes:
    try:
        with open(path, "rb") as handle:
            data = handle.read(cap + 1)
    except OSError:
        fail(f"{where}: cannot read file")
    if len(data) > cap:
        fail(f"{where}: input is too large")
    return data


def decode(data: bytes, where: str) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        fail(f"{where}: not valid UTF-8")


def clean_value(kind: str, value: Any, where: str) -> dict:
    """The supported facts. Anything else is refused, with no free patch paths."""
    if not isinstance(value, dict):
        fail(f"{where}: value must be an object")
    if kind == "hours":
        exact_keys(value, {"weekly"}, where)
        weekly = value["weekly"]
        if not isinstance(weekly, dict) or set(weekly) != set(WEEKDAYS):
            fail(f"{where}: hours need all seven weekdays, a partial week is refused")
        week = [day_value(weekly[name], f"{where} {name}") for name in WEEKDAYS]
        try:
            return {"text": week_text(week)}
        except Unshowable:
            fail(f"{where}: the site cannot show this week")
    if kind == "hours_exception":
        exact_keys(value, {"listed"}, where)
        listed = day_value(value["listed"], where)
        if listed == hours.NOT_LISTED:
            fail(f"{where}: a dated notice needs Closed or a time range")
        return {"listed": listed}
    if kind == "menu":
        return clean_menu_value(value, where)
    if kind == "retraction":
        field = value.get("field")
        if field == "menu":
            exact_keys(value, {"field", "channel"}, where)
            if not isinstance(value["channel"], str) or value["channel"] not in im.CHANNELS:
                fail(f"{where}: channel is not allowed")
            return {"field": field, "channel": value["channel"]}
        if field == "hours_exception":
            exact_keys(value, {"field", "target"}, where)
            return {"field": field, "target": as_id(value["target"], where)}
        if field in ("hours", "service"):
            exact_keys(value, {"field"}, where)
            return {"field": field}
        fail(f"{where}: retraction field is not supported")
    if kind == "opening":
        if not OPENING_REQUIRED <= set(value) <= OPENING_REQUIRED | OPENING_OPTIONAL:
            fail(f"{where}: opening fields are not supported")
        return {key: plain(value[key], f"{where} {key}") for key in sorted(value)}
    if value:
        fail(f"{where}: a reopening takes an empty value")
    return {}


def clean_menu_value(value: dict, where: str) -> dict:
    keys = set(value)
    if not {"channel", "mode"} <= keys <= {"channel", "mode", "items", "remove"}:
        fail(f"{where}: menu keys are not channel, mode, items and remove")
    channel, mode = value["channel"], value["mode"]
    if not isinstance(channel, str) or channel not in im.CHANNELS:
        fail(f"{where}: channel is not allowed")
    if mode not in ("replace", "amend"):
        fail(f"{where}: menu mode is not replace or amend")
    raw_items = value.get("items", [])
    raw_remove = value.get("remove", [])
    for part in (raw_items, raw_remove):
        if not isinstance(part, list) or len(part) > im.MAX_POST_ITEMS:
            fail(f"{where}: items and remove must be lists")
    items = [
        im.clean_item(item, f"{where} item {index}", exact=True)
        for index, item in enumerate(raw_items)
    ]
    remove = [plain(dish, f"{where} remove {index}") for index, dish in enumerate(raw_remove)]
    names = [im.dish_key(item["dish"]) for item in items] + [im.dish_key(dish) for dish in remove]
    if len(set(names)) != len(names):
        fail(f"{where}: a dish is named twice")
    if mode == "replace" and (not items or remove):
        fail(f"{where}: a replacement needs items and no remove list")
    if mode == "amend" and not names:
        fail(f"{where}: an amendment needs items or a remove list")
    return {"channel": channel, "mode": mode, "items": items, "remove": remove}


def parse_changes(raw: str) -> list[dict]:
    data = exact_keys(im.strict_json(raw, "change set"), {"kind", "changes"}, "change set")
    if data["kind"] != CHANGES_KIND:
        fail("change set: kind is not " + CHANGES_KIND)
    listed = data["changes"]
    if not isinstance(listed, list) or len(listed) > MAX_CHANGES:
        fail("change set: changes must be a short list")
    seen: set[str] = set()
    out = []
    for number, entry in enumerate(listed, 1):
        where = f"change {number}"
        exact_keys(entry, CHANGE_KEYS, where)
        change_id = as_id(entry["id"], where)
        if change_id in seen:
            fail(f"{where}: id is repeated")
        seen.add(change_id)
        branch = entry["branch"]
        if not isinstance(branch, str) or not im.RESTAURANT_ID_RE.fullmatch(branch):
            fail(f"{where}: branch id is malformed")
        kind = entry["kind"]
        if not isinstance(kind, str) or kind not in KINDS:
            fail(f"{where}: kind is not a supported fact")
        source = im.clean_url(entry["source"], where)
        observation = exact_keys(entry["observation"], OBSERVATION_KEYS, f"{where} observation")
        observed = as_moment(observation["observed_at"], f"{where} observed_at")
        published = as_moment(observation["published_at"], f"{where} published_at", nullable=True)
        first = as_day(entry["effective_from"], f"{where} effective_from")
        last = as_day(entry["effective_to"], f"{where} effective_to", nullable=True)
        if last is not None and last < first:
            fail(f"{where}: effective dates are reversed")
        if kind == "hours_exception" and (last is None or (last - first).days >= MAX_NOTICE_DAYS):
            fail(f"{where}: a dated notice needs an end date within {MAX_NOTICE_DAYS} days")
        evidence = entry["evidence"]
        if not isinstance(evidence, str) or not EVIDENCE_RE.fullmatch(evidence):
            fail(f"{where}: evidence is not a sha256 reference")
        revision = entry["base_revision"]
        if not isinstance(revision, str) or not im.SHA256_RE.fullmatch(revision):
            fail(f"{where}: base_revision is not lowercase hex")
        review = exact_keys(entry["review"], REVIEW_KEYS, f"{where} review")
        if review["state"] not in ("approved", "rejected"):
            fail(f"{where}: review state is not approved or rejected")
        approved = review["state"] == "approved"
        value = clean_value(kind, entry["value"], where) if approved else None
        fact = [branch, kind, source, entry["effective_from"], entry["effective_to"],
                value if approved else entry["value"]]
        out.append({
            "number": number,
            "id": change_id,
            "branch": branch,
            "kind": kind,
            "source": source,
            "observation": as_id(observation["id"], f"{where} observation"),
            "observed": observed,
            "published": published,
            "from_day": first,
            "to_day": last,
            "evidence": evidence,
            "base_revision": revision,
            "approved": approved,
            "reviewer": as_id(review["reviewer"], f"{where} reviewer"),
            "reviewed": as_moment(review["reviewed_at"], f"{where} reviewed_at"),
            "value": value,
            "digest": sha(canonical(entry).encode("utf-8")),
            "fact": sha(canonical(fact).encode("utf-8")),
        })
    return out


def empty_ledger() -> dict:
    return {"kind": LEDGER_KIND, "revision": None, "parent": None, "as_of": None,
            "entries": [], "exceptions": {}, "runs": []}


def parse_ledger(raw: str) -> dict:
    data = im.strict_json(raw, "ledger")
    if not isinstance(data, dict) or data.get("kind") != LEDGER_KIND:
        fail("ledger: kind is not " + LEDGER_KIND)
    exact_keys(data, LEDGER_KEYS, "ledger")
    revision = data["revision"]
    if not isinstance(revision, str) or not im.SHA256_RE.fullmatch(revision):
        fail("ledger: revision is not lowercase hex")
    as_day(data["as_of"], "ledger as_of")
    if not isinstance(data["entries"], list) or not isinstance(data["runs"], list):
        fail("ledger: entries and runs must be lists")
    for entry in data["entries"]:
        if not isinstance(entry, dict) or not all(
            isinstance(entry.get(key), str) for key in ("id", "digest", "fact", "status")
        ):
            fail("ledger: an entry is malformed")
    if not isinstance(data["exceptions"], dict):
        fail("ledger: exceptions must be an object")
    for held in data["exceptions"].values():
        if not isinstance(held, list):
            fail("ledger: notices are malformed")
        for notice in held:
            exact_keys(notice, NOTICE_KEYS, "ledger notice")
            as_id(notice["id"], "ledger notice")
            first = as_day(notice["from"], "ledger notice")
            last = as_day(notice["to"], "ledger notice")
            if last < first or not isinstance(notice["listed"], str):
                fail("ledger: a notice is malformed")
    return data


# ---------------------------------------------------------------- review


def iso(moment: dt.datetime | None) -> str | None:
    if moment is None:
        return None
    return moment.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def audit_entry(change: dict, as_of: dt.date) -> dict:
    """What the private ledger keeps. Ids, digests, times and a verdict, never content."""
    waited = change["reviewed"] - change["observed"]
    return {
        "id": change["id"],
        "digest": change["digest"],
        "fact": change["fact"],
        "branch": change["branch"],
        "kind": change["kind"],
        "source": change["source"],
        "observation": change["observation"],
        "observed_at": iso(change["observed"]),
        "published_at": iso(change["published"]),
        "effective_from": change["from_day"].isoformat(),
        "effective_to": change["to_day"].isoformat() if change["to_day"] else None,
        "evidence": change["evidence"],
        "base_revision": change["base_revision"],
        "review_state": "approved" if change["approved"] else "rejected",
        "reviewer": change["reviewer"],
        "reviewed_at": iso(change["reviewed"]),
        "review_minutes": int(waited.total_seconds() // 60),
        "release_day": None,
        "release_days": None,
        "late": False,
        "first_seen": as_of.isoformat(),
        "status": "",
        "reason": "",
    }


def triage(change: dict, revision: str, as_of: dt.date, facts: set[str]) -> tuple[str, str] | None:
    """A verdict for a proposal that cannot go on, or None when it can."""
    if not change["approved"]:
        return "rejected", "review rejected the proposal"
    observed_day = change["observed"].date()
    reviewed_day = change["reviewed"].date()
    # Times are UTC and the release day is local, so one day of slack is allowed.
    if max(observed_day, reviewed_day) > as_of + ONE_DAY:
        fail(f"change {change['number']}: observation or review is in the future")
    if change["reviewed"] < change["observed"]:
        return "stale", "the review predates the observation"
    if change["base_revision"] != revision:
        return "stale", "approved against another base revision"
    if (as_of - reviewed_day).days > APPROVAL_DAYS:
        return "stale", f"the approval is older than {APPROVAL_DAYS} days"
    if change["fact"] in facts:
        return "duplicate", "the same fact was already proposed"
    notice = change["kind"] == "hours_exception"
    if change["to_day"] is not None and change["to_day"] < as_of:
        if notice:
            return "late", "the notice ended before this release"
        return "stale", "the effective dates have passed"
    if not notice and change["from_day"] > as_of:
        return "held", "not yet effective, propose it again on or after that day"
    return None


def menu_slot(source: str, channel: str) -> str:
    return f"menu {source} {channel}"


def slots(change: dict) -> set[str]:
    """What a proposal claims on its branch. Two claims on one slot conflict."""
    kind, value = change["kind"], change["value"]
    if kind == "opening":
        return {"branch"}
    if kind == "hours":
        return {"hours"}
    if kind == "reopening":
        return {"service"}
    if kind == "menu":
        return {menu_slot(change["source"], value["channel"])}
    if kind == "hours_exception":
        return {"notice " + day for day in span(change["from_day"], change["to_day"])}
    if value["field"] == "menu":
        return {menu_slot(change["source"], value["channel"])}
    if value["field"] == "hours_exception":
        return {"retract " + value["target"]}
    return {value["field"]}


def span(first: dt.date, last: dt.date) -> list[str]:
    return [(first + step * ONE_DAY).isoformat() for step in range((last - first).days + 1)]


# ---------------------------------------------------------------- apply


def need(by_id: dict[str, dict], branch: str) -> dict:
    record = by_id.get(branch)
    if record is None:
        raise Skip("held", "the branch is not in the guide")
    return record


def add_source(record: dict, url: str) -> None:
    listed = record.get("sources")
    listed = list(listed) if isinstance(listed, list) else []
    if not any(isinstance(item, dict) and item.get("url") == url for item in listed):
        listed.append({"label": SOURCE_LABEL, "url": url})
    record["sources"] = listed


def later_day(record: dict, day: str) -> None:
    current = record.get("checked")
    if not im.valid_day(current) or current < day:
        record["checked"] = day


def apply_menu(record: dict, change: dict, day: str) -> None:
    value, source = change["value"], change["source"]
    key = (source, value["channel"])
    menus = list(record.get("menus", []))
    old = next((menu for menu in menus if (menu["source"], menu["channel"]) == key), None)
    if old is not None and old["checked"] > day:
        raise Skip("stale", "the guide already has a newer menu for this source")
    if value["mode"] == "replace":
        items = value["items"]
    else:
        # An amendment touches only the dishes it names, so a partial report
        # never drops the rest of a checked menu.
        if old is None:
            raise Skip("held", "there is no checked menu from this source to amend")
        fresh = {im.dish_key(item["dish"]): item for item in value["items"]}
        drop = {im.dish_key(dish) for dish in value["remove"]}
        if drop - {im.dish_key(item["dish"]) for item in old["items"]}:
            raise Skip("held", "a dish to remove is not in the checked menu")
        items = []
        for item in old["items"]:
            name = im.dish_key(item["dish"])
            if name not in drop:
                items.append(fresh.pop(name, item))
        items.extend(fresh.values())
        if not items:
            raise Skip("held", "the amendment would empty the menu, use a retraction")
    if len(items) > im.MAX_POST_ITEMS:
        raise Skip("held", "too many dishes for one source")
    entry = {"source": source, "channel": value["channel"], "checked": day,
             "items": copy.deepcopy(items)}
    menus = [menu for menu in menus if menu is not old] + [entry]
    menus.sort(key=lambda menu: (menu["source"], menu["channel"]))
    record["menus"] = menus


def retract_menu(record: dict, change: dict, day: str) -> None:
    key = (change["source"], change["value"]["channel"])
    menus = list(record.get("menus", []))
    kept = [menu for menu in menus if (menu["source"], menu["channel"]) != key]
    if len(kept) == len(menus):
        raise Skip("held", "there is no checked menu from this source to retract")
    # The same guard as a menu change. An older observation cannot remove a
    # menu that was checked after it.
    if any(menu["checked"] > day for menu in menus if menu not in kept):
        raise Skip("stale", "the guide already has a newer menu for this source")
    if kept:
        record["menus"] = kept
    else:
        del record["menus"]


def apply_change(change: dict, snapshot: dict, by_id: dict[str, dict], state: dict) -> str:
    """Apply one approved fact to the working snapshot. Returns the field group it touched."""
    kind, value, branch = change["kind"], change["value"], change["branch"]
    day = change["observed"].date().isoformat()
    if kind == "opening":
        if branch in by_id:
            raise Skip("held", "the branch id is already in the guide")
        record = {
            "id": branch, "name": value["name"], "city": value["city"],
            "street": value["street"], "cuisine": value["cuisine"],
            "food": value.get("food", ""), "hours": "", "price": None,
            "priceBasis": "none", "menu": [], "activity": "indirect",
            "serviceDate": None, "checked": day,
            "sources": [{"label": SOURCE_LABEL, "url": change["source"]}],
        }
        if "brand" in value:
            record["brand"] = value["brand"]
        snapshot["restaurants"].append(record)
        by_id[branch] = record
        return "branch"
    record = need(by_id, branch)
    if kind == "hours_exception":
        return "hours"
    if kind == "menu":
        apply_menu(record, change, day)
        return "menus"
    if kind == "retraction" and value["field"] == "menu":
        retract_menu(record, change, day)
        return "menus"
    if kind == "retraction" and value["field"] == "hours_exception":
        held = state.get(branch, [])
        kept = [notice for notice in held if notice["id"] != value["target"]]
        if len(kept) == len(held):
            raise Skip("held", "the branch has no accepted notice with that id")
        state[branch] = kept
        return "notice"
    if kind == "hours" or (kind == "retraction" and value["field"] == "hours"):
        record["hours"] = value["text"] if kind == "hours" else ""
        return "hours"
    if kind == "reopening":
        published = change["published"]
        record["activity"] = "recent"
        record["serviceDate"] = published.date().isoformat() if published else None
        add_source(record, change["source"])
    else:
        record["activity"] = "unknown"
        record["serviceDate"] = None
    later_day(record, day)
    return "record"


def settle_notices(
    by_id: dict[str, dict],
    state: dict[str, list[dict]],
    pending: dict[str, list[tuple[dict, dict]]],
    as_of: dt.date,
) -> tuple[dict[str, list[dict]], list[dict], list[dict]]:
    """Record dated notices in the ledger. The snapshot is never touched here.

    Returns the notices still on record, this run's events and every notice
    with its state on the release day, expired ones included, so none is
    dropped without a line in the report.
    """
    events: list[dict] = []
    for branch in sorted(set(state) | set(pending)):
        if branch not in by_id:
            fail("ledger: names a branch that is not in the base")
        notices = list(state.get(branch, []))
        for change, entry in pending.get(branch, []):
            notice = {"id": change["id"], "from": entry["effective_from"],
                      "to": entry["effective_to"], "listed": change["value"]["listed"]}
            notices.append(notice)
            entry["status"] = notice_state(notice, as_of)
            entry["reason"] = NOT_PUBLISHED
            events.append({"branch": branch, "id": notice["id"], "event": "accepted"})
        state[branch] = notices
    listing = notice_view(state, as_of)
    kept: dict[str, list[dict]] = {}
    for row in listing:
        if row["state"] == "expired":
            events.append({"branch": row["branch"], "id": row["id"], "event": "expired"})
        else:
            notice = {key: row[key] for key in sorted(NOTICE_KEYS)}
            kept.setdefault(row["branch"], []).append(notice)
    return kept, events, listing


def build(base_raw: bytes, changes: list[dict], ledger: dict, as_of: dt.date) -> dict:
    """Turn a base, a batch and the previous ledger into a proposed release."""
    revision = sha(base_raw)
    snapshot = im.parse_base(decode(base_raw, "base snapshot"))
    canonical_base = im.render(snapshot)
    before = copy.deepcopy(snapshot)
    by_id = {record["id"]: record for record in snapshot["restaurants"]}
    if ledger["revision"] not in (None, revision):
        fail("ledger: does not belong to this base revision")
    if ledger["as_of"] and ledger["as_of"] > as_of.isoformat():
        fail("as-of: earlier than the last run in the ledger")

    known = {entry["id"]: entry for entry in ledger["entries"]}
    facts = {entry["fact"] for entry in ledger["entries"] if entry["status"] in ACCEPTED}
    state = copy.deepcopy(ledger["exceptions"])
    entries: list[dict] = []
    live: list[tuple[dict, dict]] = []
    carried = 0
    for change in sorted(changes, key=lambda item: (item["observed"], item["id"])):
        prior = known.get(change["id"])
        if prior is not None:
            if prior["digest"] != change["digest"]:
                fail(f"change {change['number']}: id was already used for another proposal")
            carried += 1
            continue
        entry = audit_entry(change, as_of)
        # A notice that starts on the release day is already too late to help.
        entry["late"] = change["kind"] == "hours_exception" and change["from_day"] <= as_of
        entries.append(entry)
        verdict = triage(change, revision, as_of, facts)
        if verdict:
            entry["status"], entry["reason"] = verdict
        else:
            facts.add(change["fact"])
            live.append((change, entry))

    claims: dict[tuple[str, str], list[str]] = {}
    for change, _ in live:
        for slot in slots(change):
            claims.setdefault((change["branch"], slot), []).append(change["id"])
    for change, entry in live:
        rivals = {other for slot in slots(change) for other in claims[(change["branch"], slot)]}
        rivals.discard(change["id"])
        if rivals:
            entry["status"] = "conflict"
            entry["reason"] = "conflicts with " + ", ".join(sorted(rivals))
        elif change["kind"] == "hours_exception":
            days = set(span(change["from_day"], change["to_day"]))
            accepted = state.get(change["branch"], [])
            if any(days & set(span(dt.date.fromisoformat(n["from"]), dt.date.fromisoformat(n["to"])))
                   for n in accepted if n["to"] >= as_of.isoformat()):
                entry["status"] = "conflict"
                entry["reason"] = "overlaps an accepted notice, retract that one first"
    live = [pair for pair in live if not pair[1]["status"]]

    credit: dict[tuple[str, str], list[str]] = {}
    pending: dict[str, list[tuple[dict, dict]]] = {}
    live.sort(key=lambda pair: (pair[0]["kind"] != "opening", pair[0]["observed"], pair[0]["id"]))
    for change, entry in live:
        try:
            group = apply_change(change, snapshot, by_id, state)
        except Skip as skip:
            entry["status"], entry["reason"] = skip.status, skip.reason
            continue
        if change["kind"] == "hours_exception":
            pending.setdefault(change["branch"], []).append((change, entry))
        elif group == "notice":
            entry["status"] = "retracted"
            entry["reason"] = "the notice left the ledger, nothing public changed"
        else:
            entry["status"] = "applied"
            credit.setdefault((change["branch"], group), []).append(change["id"])

    exceptions, events, notices = settle_notices(by_id, state, pending, as_of)

    # Only what reached the snapshot gets a release day. A dated notice is
    # never recorded as published.
    days = [snapshot["updated"]]
    for change, entry in live:
        if entry["status"] == "applied":
            # Weekly hours share the gate's McAllen calendar, including after midnight UTC.
            observed = change["observed"]
            observed_day = hours.local_date(observed) if change["kind"] == "hours" else observed.date()
            entry["release_day"] = as_of.isoformat()
            entry["release_days"] = max(0, (as_of - observed_day).days)
            days.append(observed_day.isoformat())
    snapshot["updated"] = max(days)

    rendered = im.render(snapshot)
    data = base_raw if rendered == canonical_base else rendered
    hold = [row["id"] for row in notices if row["state"] != "expired"]
    run_record = {"as_of": as_of.isoformat(), "parent": revision, "revision": sha(data),
                  "events": events, "notices": notices, "publication_hold": hold}
    return {
        "data": data,
        "base_revision": revision,
        "revision": sha(data),
        "entries": entries,
        "carried": carried,
        "events": events,
        "notices": notices,
        "hold": hold,
        "material": material(before, snapshot, credit),
        "ledger": {
            "kind": LEDGER_KIND,
            "revision": sha(data),
            "parent": revision,
            "as_of": as_of.isoformat(),
            "entries": ledger["entries"] + entries,
            "exceptions": exceptions,
            "runs": ledger["runs"] + [run_record],
        },
    }


# ---------------------------------------------------------------- diff


def item_text(item: dict | None) -> str | None:
    if item is None:
        return None
    price = "no price" if item["price"] is None else "$%.2f" % item["price"]
    methods = " (%s)" % ", ".join(item["methods"]) if item["methods"] else ""
    return f"{item['dish']} {price}{methods}"


def show(value: Any) -> str | None:
    if value is None or isinstance(value, str):
        return value
    return canonical(value)


def menu_rows(branch: str, before: list[dict], after: list[dict], ids: list[str]) -> list[dict]:
    old = {(menu["source"], menu["channel"]): menu for menu in before}
    new = {(menu["source"], menu["channel"]): menu for menu in after}
    rows = []
    for key in sorted(set(old) | set(new)):
        first, second = old.get(key), new.get(key)
        if first == second:
            continue
        row = {"branch": branch, "field": "menu", "source": key[0], "channel": key[1],
               "changes": ids}
        was = {im.dish_key(item["dish"]): item for item in first["items"]} if first else {}
        now = {im.dish_key(item["dish"]): item for item in second["items"]} if second else {}
        for name in list(was) + [name for name in now if name not in was]:
            if was.get(name) != now.get(name):
                rows.append(dict(row, before=item_text(was.get(name)), after=item_text(now.get(name))))
        if first and second and first["checked"] != second["checked"]:
            rows.append(dict(row, field="menu checked", before=first["checked"],
                             after=second["checked"]))
    return rows


def material(before: dict, after: dict, credit: dict[tuple[str, str], list[str]]) -> list[dict]:
    """Every public difference between the base and the proposal, and nothing else."""
    rows: list[dict] = []
    if before["updated"] != after["updated"]:
        rows.append({"branch": None, "field": "updated", "before": before["updated"],
                     "after": after["updated"], "changes": []})
    old = {record["id"]: record for record in before["restaurants"]}
    for record in sorted(after["restaurants"], key=lambda item: item["id"]):
        branch = record["id"]
        prior = old.get(branch)
        if prior is None:
            address = ", ".join(str(record.get(key) or "") for key in ("name", "street", "city"))
            rows.append({"branch": branch, "field": "branch", "before": None, "after": address,
                         "changes": sorted(set(credit.get((branch, "branch"), [])))})
            prior = {"id": branch, "name": record.get("name"), "street": record.get("street"),
                     "city": record.get("city")}
        for key in sorted(set(prior) | set(record)):
            if prior.get(key) == record.get(key):
                continue
            group = key if key in ("hours", "menus") else "record"
            ids = sorted(set(credit.get((branch, group), []) + credit.get((branch, "branch"), [])))
            if key == "menus":
                rows.extend(menu_rows(branch, prior.get(key, []), record.get(key, []), ids))
            elif branch in old or record.get(key) not in ("", None, [], "none", "indirect"):
                rows.append({"branch": branch, "field": key, "before": show(prior.get(key)),
                             "after": show(record.get(key)), "changes": ids})
    return rows


# ---------------------------------------------------------------- release checks


def corpus_of(data: bytes, where: str) -> list[str]:
    try:
        guide = server.Guide(json.loads(data), "")
        return list(discovery.corpus(guide))
    except (ValueError, TypeError, AttributeError):
        fail(f"{where}: not a valid guide")


def index_plan(base: bytes, data: bytes, index: str | None, budget: int, without: bool) -> dict:
    """Decide what the Explore index needs. Nothing is embedded here.

    The index is bound to the exact ordered menu texts, so hours and prices
    never cost a rebuild, while a renamed dish or a reordered guide does.
    """
    old = corpus_of(base, "base snapshot")
    new = corpus_of(data, "proposed snapshot")
    distinct = semantic.unique(new)
    plan = {"texts": len(new), "distinct": len(distinct), "changed": old != new,
            "embed": 0, "batches": 0, "chars": 0, "verified": False}
    if old == new:
        plan["action"] = "keep"
        if index is not None and new:
            try:
                semantic.unpack(semantic.read_index(index), new)
            except (OSError, ValueError):
                fail("index: does not match the menu texts, rebuild or leave it out")
            plan["verified"] = True
        return plan
    if without:
        plan["action"] = "omit"
        return plan
    size = semantic.HEAD.size + semantic.DIM * len(distinct) + semantic.SEAL
    if not distinct:
        plan["action"] = "omit"
        return plan
    if len(distinct) > budget:
        fail(f"index: menu texts changed and a rebuild embeds {len(distinct)} texts,"
             f" over the budget of {budget}. Raise --embed-budget or pass --without-index")
    if size > semantic.MAX_INDEX_BYTES:
        fail("index: a rebuilt index would exceed the size cap")
    plan.update(action="rebuild", embed=len(distinct), batches=-(-len(distinct) // 128),
                chars=sum(len(text) for text in distinct), bytes=size)
    return plan


def check_public(data: bytes, hidden: Iterable[str]) -> None:
    """The last gate before anything is written. Size, allowlist and no research leakage."""
    if len(data) > im.MAX_OUTPUT_BYTES:
        fail("public data: snapshot exceeds the size cap")
    text = decode(data, "public data")
    snapshot = im.parse_base(text)
    if set(snapshot) != set(TOP_KEYS):
        fail("public data: top level fields are outside the allowlist")
    for number, record in enumerate(snapshot["restaurants"], 1):
        if not set(record) <= RECORD_KEYS:
            fail(f"public data: restaurant {number} has a field outside the allowlist")
        listed = record.get("sources", [])
        if not isinstance(listed, list) or any(
            not isinstance(item, dict) or not set(item) <= SOURCE_KEYS for item in listed
        ):
            fail(f"public data: restaurant {number} has a source outside the allowlist")
    for needle in hidden:
        if needle and needle in text:
            fail("public data: a research reference reached the snapshot")


def check_out(out_dir: str) -> None:
    if os.path.lexists(out_dir):
        fail("output: folder already exists")
    target = pathlib.Path(os.path.realpath(out_dir))
    if not target.parent.is_dir():
        fail("output: parent folder does not exist")
    private = pathlib.Path(os.path.realpath(HERE / "private"))
    repo = pathlib.Path(os.path.realpath(REPO))
    if target.is_relative_to(repo) and not target.is_relative_to(private):
        fail("output: must be outside the repository or under research/private")


def write_release(out_dir: str, files: dict[str, bytes]) -> None:
    """Write the whole folder beside its final name, then move it into place."""
    parent = os.path.dirname(os.path.abspath(out_dir))
    try:
        temp = tempfile.mkdtemp(prefix=".guide-update-", dir=parent)
    except OSError:
        fail("output: cannot write release folder")
    try:
        for name, data in files.items():
            path = os.path.join(temp, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "xb") as handle:
                handle.write(data)
        if os.path.lexists(out_dir):
            raise FileExistsError(out_dir)
        os.rename(temp, out_dir)
    except OSError:
        shutil.rmtree(temp, ignore_errors=True)
        fail("output: cannot write release folder")


# ---------------------------------------------------------------- report


def report(result: dict, plan: dict, as_of: dt.date) -> str:
    lines = [
        "Valley Table guide update",
        f"as of              {as_of.isoformat()}",
        f"base revision      {result['base_revision']}",
        f"proposed revision  {result['revision']}",
        f"snapshot bytes     {len(result['data'])} of {im.MAX_OUTPUT_BYTES}",
        "",
        f"Proposals ({len(result['entries'])} new, {result['carried']} already in the ledger)",
    ]
    for entry in result["entries"]:
        dates = entry["effective_from"] + (" to " + entry["effective_to"] if entry["effective_to"] else " onward")
        lines.append(f"  [{entry['status']}] {entry['id']}  {entry['branch']}  {entry['kind']}  {dates}")
        lines.append(f"      source    {entry['source']}")
        lines.append(f"      evidence  {entry['evidence']}")
        timing = f"observed {entry['observed_at']}, reviewed {entry['reviewed_at']} after {entry['review_minutes']} minutes"
        if entry["release_days"] is not None:
            timing += f", released after {entry['release_days']} days"
        lines.append(f"      timing    {timing}")
        if entry["reason"]:
            lines.append(f"      reason    {entry['reason']}")
        if entry["late"]:
            lines.append("      LATE      the notice starts on or before the release day")
    if not result["entries"]:
        lines.append("  none")
    lines += ["", "Dated notices, NOT in public/data.json"]
    for row in result["notices"]:
        lines.append(f"  [{row['state']}] {row['id']}  {row['branch']}  {row['from']} to {row['to']}"
                     f"  {row['listed']}")
    if not result["notices"]:
        lines.append("  none")
    for event in result["events"]:
        lines.append(f"  event  {event['branch']}  {event['id']}  {event['event']}")
    if result["hold"]:
        lines += [
            "",
            "PUBLICATION HOLD",
            f"  {RUNTIME_LIMIT}",
            f"  Held notices  {', '.join(result['hold'])}",
            "  No diner sees these notices. Do not report them as published.",
            "  Do not publish this release as covering them. Before it goes out, record on",
            "  the ticket how each affected branch is handled, or retract the notice.",
            "  The hold ends by itself in the first run after the last day of each notice.",
        ]
    lines += ["", f"Material changes ({len(result['material'])})"]
    for row in result["material"]:
        where = " ".join(str(row[key]) for key in ("source", "channel") if key in row)
        lines.append(f"  {row['branch'] or 'guide'}  {row['field']}  {where}".rstrip())
        lines.append(f"      before  {row['before'] if row['before'] not in (None, '') else 'none'}")
        lines.append(f"      after   {row['after'] if row['after'] not in (None, '') else 'none'}")
        if row["changes"]:
            lines.append(f"      from    {', '.join(row['changes'])}")
    if not result["material"]:
        lines.append("  none, the proposed snapshot is the base byte for byte")
    lines += ["", "Release checks", "  public data allowlist  passed", "  snapshot size          passed"]
    if plan["action"] == "keep":
        checked = "verified against the given index" if plan["verified"] else "no index was given to verify"
        lines.append(f"  explore index          keep, menu texts are unchanged, no embedding work, {checked}")
    elif plan["action"] == "omit":
        lines.append("  explore index          omit, menu texts changed, release without site/menu.idx")
    else:
        lines.append(
            f"  explore index          rebuild, {plan['embed']} texts in {plan['batches']} batches,"
            f" {plan['chars']} characters, {plan['bytes']} bytes, within the budget"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- run


def run(base, out_dir, as_of, *, changes=None, ledger=None, index=None,
        embed_budget: int = 0, without_index: bool = False) -> dict:
    try:
        return _run(base, out_dir, as_of, changes, ledger, index, embed_budget, without_index)
    except im.MenuImportError as error:
        raise UpdateError(str(error)) from None


def _run(base, out_dir, as_of, changes, ledger, index, embed_budget, without_index) -> dict:
    day = as_day(as_of, "as-of")
    if isinstance(embed_budget, bool) or not isinstance(embed_budget, int) or embed_budget < 0:
        fail("embed budget: must be a count of texts")
    out_dir = str(out_dir)
    check_out(out_dir)
    base_raw = read_bytes(str(base), im.MAX_BASE_BYTES, "base snapshot")
    proposals: list[dict] = []
    if changes is not None:
        raw = read_bytes(str(changes), MAX_CHANGES_BYTES, "change set")
        proposals = parse_changes(decode(raw, "change set"))
    prior = empty_ledger()
    if ledger is not None:
        raw = read_bytes(str(ledger), MAX_LEDGER_BYTES, "ledger")
        prior = parse_ledger(decode(raw, "ledger"))

    result = build(base_raw, proposals, prior, day)
    plan = index_plan(base_raw, result["data"], None if index is None else str(index),
                      embed_budget, without_index)
    hidden = {LEDGER_KIND, CHANGES_KIND}
    for entry in result["ledger"]["entries"]:
        hidden.add(str(entry.get("evidence") or "").removeprefix("sha256:"))
        hidden.add(str(entry.get("base_revision") or ""))
    check_public(result["data"], hidden)
    result["ledger"]["runs"][-1]["index"] = plan

    def pretty(value) -> bytes:
        return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")

    write_release(out_dir, {
        os.path.join("public", "data.json"): result["data"],
        os.path.join("review", "report.txt"): report(result, plan, day).encode("utf-8"),
        os.path.join("review", "material.json"): pretty(result["material"]),
        os.path.join("review", "notices.json"): pretty({
            "as_of": day.isoformat(), "runtime_limit": RUNTIME_LIMIT,
            "publication_hold": result["hold"], "notices": result["notices"],
        }),
        os.path.join("review", "audit.json"): pretty(result["ledger"]),
    })
    counts: dict[str, int] = {}
    for entry in result["entries"]:
        counts[entry["status"]] = counts.get(entry["status"], 0) + 1
    return {
        "base_revision": result["base_revision"],
        "revision": result["revision"],
        "bytes": len(result["data"]),
        "material": len(result["material"]),
        "statuses": dict(sorted(counts.items())),
        "carried": result["carried"],
        "late": sorted(entry["id"] for entry in result["entries"] if entry["late"]),
        "index": plan["action"],
        "embed": plan["embed"],
        "hold": result["hold"],
    }


# ---------------------------------------------------------------- demo


def demo_inputs() -> tuple[bytes, dict]:
    """A made-up base and batch for a rehearsal. No real place, post or person."""
    source = "https://tacosdelvalle.com/menu"
    base = {
        "updated": "2026-12-10",
        "research": {"visits": 2, "posts": 2},
        "restaurants": [
            {"id": "R01", "name": "Tacos Del Valle", "city": "McAllen", "street": "1 Main St",
             "cuisine": "Mexican", "food": "Tacos", "hours": "Mon–Sun 11 am–9 pm",
             "price": 9.99, "priceBasis": "restaurant", "menu": [], "activity": "recent",
             "serviceDate": "2026-12-01", "checked": "2026-12-10",
             "sources": [{"label": "Menu prices", "url": source}],
             "menus": [{"source": source, "channel": "restaurant", "checked": "2026-12-10",
                        "items": [{"dish": "Taco Plate", "price": 9.99, "methods": []},
                                  {"dish": "Grilled Wings", "price": 12, "methods": ["grilled"]}]}]},
            {"id": "R02", "name": "Smoke House", "city": "Edinburg", "street": "2 Oak Ave",
             "cuisine": "Barbecue", "food": "Brisket", "hours": "", "price": None,
             "priceBasis": "none", "menu": [], "activity": "indirect", "serviceDate": None,
             "checked": "2026-12-09", "sources": []},
        ],
    }
    raw = im.render(base)

    def change(change_id: str, kind: str, value: dict, first: str, last: str | None,
               state: str = "approved", branch: str = "R01") -> dict:
        return {
            "id": change_id, "branch": branch, "kind": kind, "source": source,
            "observation": {"id": "obs-" + change_id, "observed_at": "2026-12-17T15:00:00Z",
                            "published_at": "2026-12-17T14:00:00Z"},
            "effective_from": first, "effective_to": last,
            "evidence": "sha256:" + sha(change_id.encode("utf-8")),
            "base_revision": sha(raw),
            "review": {"state": state, "reviewer": "reviewer-1",
                       "reviewed_at": "2026-12-17T16:30:00Z"},
            "value": value,
        }

    changes = {"kind": CHANGES_KIND, "changes": [
        change("demo-closure", "hours_exception", {"listed": "closed"}, "2026-12-24", "2026-12-24"),
        change("demo-menu", "menu", {"channel": "restaurant", "mode": "amend", "items": [
            {"dish": "Taco Plate", "price": 10.49, "methods": []},
            {"dish": "Smoked Brisket Taco", "price": 4.5, "methods": ["smoked"]},
        ]}, "2026-12-17", None),
        change("demo-rejected", "hours", {"weekly": {"monday": "closed"}}, "2026-12-17", None,
               state="rejected", branch="R02"),
    ]}
    return raw, changes


def demo(folder: str) -> dict:
    """Write the made-up inputs under a new folder and rehearse one release there."""
    check_out(folder)
    raw, changes = demo_inputs()
    try:
        os.mkdir(folder)
        os.mkdir(os.path.join(folder, "input"))
        with open(os.path.join(folder, "input", "base.json"), "xb") as handle:
            handle.write(raw)
        with open(os.path.join(folder, "input", "changes.json"), "x", encoding="utf-8") as handle:
            handle.write(json.dumps(changes, ensure_ascii=False, indent=2) + "\n")
    except OSError:
        fail("output: cannot write demo folder")
    return run(os.path.join(folder, "input", "base.json"), os.path.join(folder, "release"),
               "2026-12-18", changes=os.path.join(folder, "input", "changes.json"),
               embed_budget=50)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Propose a Valley Table snapshot from an approved change set, offline."
    )
    parser.add_argument("--base", help="current public snapshot JSON, never written")
    parser.add_argument("--changes", help="approved change set JSON, omit to only expire notices")
    parser.add_argument("--ledger", help="review/audit.json of the release that produced the base")
    parser.add_argument("--as-of", help="release day, YYYY-MM-DD")
    parser.add_argument("--out-dir", help="new release folder, must not exist")
    parser.add_argument("--index", help="existing menu.idx to verify when menu texts are unchanged")
    parser.add_argument("--embed-budget", type=int, default=0,
                        help="most texts a rebuild may embed, default 0")
    parser.add_argument("--without-index", action="store_true",
                        help="accept changed menu texts by releasing without an index")
    parser.add_argument("--demo", help="write made-up inputs and a rehearsal under this new folder")
    args = parser.parse_args(argv)
    try:
        if args.demo:
            summary = demo(args.demo)
        else:
            if not (args.base and args.as_of and args.out_dir):
                fail("arguments: --base, --as-of and --out-dir are required")
            summary = run(args.base, args.out_dir, args.as_of, changes=args.changes,
                          ledger=args.ledger, index=args.index,
                          embed_budget=args.embed_budget, without_index=args.without_index)
    except UpdateError as error:
        print(f"update_guide: refused, {error}", file=sys.stderr)
        return 1
    print(json.dumps(summary, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
