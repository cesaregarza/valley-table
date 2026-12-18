#!/usr/bin/env python3
"""Deterministic, offline importer for reviewed business profiles.

This module deliberately has no knowledge of the live site or its large
snapshot.  A small catalog containing the existing branch ids is the identity
boundary.  Profile and observation files are proposals; only records marked
``verified`` are allowed into the current state or the public projection.

The command line interface writes a private-safe research result and, when
requested, a smaller public projection.  It never edits an input or site
file, and it never makes a network request.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import ipaddress
import json
import math
import pathlib
import re
import sys
from urllib.parse import urlsplit


class ProfileError(Exception):
    """An input refusal that does not include private source content."""


ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
BRANCH_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
URL_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~/:?#=&,+%"
)
SOCIAL_HOSTS = {
    "facebook": {"facebook.com", "www.facebook.com"},
    "instagram": {"instagram.com", "www.instagram.com"},
    "tiktok": {"tiktok.com", "www.tiktok.com"},
    "youtube": {"youtube.com", "www.youtube.com", "youtu.be"},
    "x": {"x.com", "www.x.com", "twitter.com", "www.twitter.com"},
    "threads": {"threads.net", "www.threads.net"},
}
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
FIELDS = ("menu", "hours", "operating_status")
STATUSES = frozenset({"open", "temporarily_closed", "permanently_closed", "unknown"})
PRIVATE_KEYS = frozenset({"body", "content", "copied_post", "post_text", "raw_post", "text"})


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ProfileError("duplicate JSON key")
        result[key] = value
    return result


def _constant(name):
    raise ValueError(name)


def load_json(path: pathlib.Path, *, optional: bool = False):
    """Load strict UTF-8 JSON without accepting duplicate or non-finite data."""
    if optional and not path.exists():
        return None
    try:
        raw = path.read_bytes()
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_constant=_constant,
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise ProfileError(f"{path.name}: invalid JSON") from None
    return value


def _text(value, where: str, *, max_len: int = 300) -> str:
    if not isinstance(value, str) or not value or len(value) > max_len or value != value.strip():
        raise ProfileError(f"{where}: invalid text")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise ProfileError(f"{where}: control character")
    return value


def _id(value, where: str, *, branch: bool = False) -> str:
    pattern = BRANCH_ID_RE if branch else ID_RE
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ProfileError(f"{where}: invalid id")
    return value


def _date(value, where: str, *, nullable: bool = False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not DATE_RE.fullmatch(value):
        raise ProfileError(f"{where}: invalid date")
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        raise ProfileError(f"{where}: invalid date") from None
    return value


def _timestamp(value, where: str, *, nullable: bool = False):
    if value is None and nullable:
        return None
    if not isinstance(value, str) or not value:
        raise ProfileError(f"{where}: timestamp required")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ProfileError(f"{where}: invalid timestamp") from None
    if parsed.tzinfo is None:
        raise ProfileError(f"{where}: timestamp needs timezone")
    return parsed.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _url(value, where: str) -> str:
    value = _text(value, where, max_len=500)
    if any(char not in URL_CHARS for char in value):
        raise ProfileError(f"{where}: invalid URL characters")
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        raise ProfileError(f"{where}: invalid URL") from None
    if parsed.scheme != "https" or not host or parsed.username or parsed.password or port is not None:
        raise ProfileError(f"{where}: public HTTPS URL required")
    if parsed.query or parsed.fragment or "%" in value:
        raise ProfileError(f"{where}: URL query, fragment or encoding is not allowed")
    host = host.lower().rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None or "." not in host or host.endswith((".local", ".internal", ".test", ".invalid", ".example")):
        raise ProfileError(f"{where}: private or invalid host")
    if any(not part or len(part) > 63 for part in host.split(".")):
        raise ProfileError(f"{where}: invalid host")
    return value


def _state(record: dict, where: str) -> str:
    review = record.get("review")
    value = review.get("state") if isinstance(review, dict) else record.get("review_state", record.get("match_state"))
    if value not in {"verified", "uncertain", "rejected", "failed"}:
        raise ProfileError(f"{where}: review state required")
    return value


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _hash(value) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def validate_catalog(raw) -> list[dict]:
    """Return stable branch identities; never infer identity from addresses."""
    if not isinstance(raw, dict):
        raise ProfileError("catalog: object required")
    entries = raw.get("branches", raw.get("restaurants"))
    if not isinstance(entries, list):
        raise ProfileError("catalog: branches list required")
    result = []
    ids = set()
    permalinks = set()
    for index, item in enumerate(entries):
        where = f"catalog[{index}]"
        if not isinstance(item, dict):
            raise ProfileError(f"{where}: object required")
        branch_id = _id(item.get("id"), f"{where}.id", branch=True)
        name = _text(item.get("name"), f"{where}.name", max_len=200)
        permalink = item.get("permalink", f"/place/{branch_id}")
        permalink = _text(permalink, f"{where}.permalink", max_len=300)
        if not permalink.startswith("/") or "//" in permalink or "?" in permalink or "#" in permalink:
            raise ProfileError(f"{where}.permalink: stable local path required")
        if branch_id in ids or permalink in permalinks:
            raise ProfileError(f"{where}: duplicate branch identity")
        ids.add(branch_id)
        permalinks.add(permalink)
        identity = {"id": branch_id, "name": name, "permalink": permalink}
        for key in ("brand", "street", "city"):
            if key in item and item[key] is not None:
                identity[key] = _text(item[key], f"{where}.{key}", max_len=200)
        if "street" not in identity or "city" not in identity:
            raise ProfileError(f"{where}: street and city are required for address safeguards")
        result.append(identity)
    return result


def _catalog_map(catalog: list[dict]) -> dict[str, dict]:
    return {item["id"]: item for item in catalog}


def _check_previous_catalog(previous, catalog):
    if not previous:
        return set()
    prior = previous.get("catalog") if isinstance(previous, dict) else None
    if not isinstance(prior, list):
        raise ProfileError("previous: catalog is missing")
    old = {item.get("id"): item for item in prior if isinstance(item, dict)}
    new = {item["id"]: item for item in catalog}
    if set(old) - set(new):
        raise ProfileError("previous: an existing branch was removed")
    moved = set()
    for branch_id, item in old.items():
        current = new[branch_id]
        if item.get("permalink") != current["permalink"]:
            raise ProfileError("previous: existing permalink changed")
        if (item.get("street"), item.get("city")) != (current.get("street"), current.get("city")):
            moved.add(branch_id)
    return moved


def _evidence(item: dict, where: str) -> list[dict]:
    evidence = item.get("evidence", [])
    if not isinstance(evidence, list):
        raise ProfileError(f"{where}.evidence: list required")
    public = []
    for index, source in enumerate(evidence):
        source_where = f"{where}.evidence[{index}]"
        if not isinstance(source, dict):
            raise ProfileError(f"{source_where}: object required")
        visibility = source.get("visibility", "public")
        if visibility not in {"public", "private"}:
            raise ProfileError(f"{source_where}.visibility: invalid")
        url = _url(source.get("source_url"), f"{source_where}.source_url")
        relation = source.get("relation", "owner")
        if relation not in {"owner", "branch", "brand", "correction"}:
            raise ProfileError(f"{source_where}.relation: invalid")
        observed = _timestamp(source.get("observed_at"), f"{source_where}.observed_at")
        if visibility == "public":
            public.append({"source_url": url, "relation": relation, "observed_at": observed})
    return public


def normalize_profiles(raw, catalog: list[dict]) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, dict) or not isinstance(raw.get("profiles"), list):
        raise ProfileError("profiles: profiles list required")
    branches = _catalog_map(catalog)
    result = []
    seen = set()
    for index, item in enumerate(raw["profiles"]):
        where = f"profiles[{index}]"
        if not isinstance(item, dict):
            raise ProfileError(f"{where}: object required")
        profile_id = _id(item.get("id"), f"{where}.id")
        if profile_id in seen:
            raise ProfileError(f"{where}: duplicate profile id")
        seen.add(profile_id)
        scope = item.get("scope")
        if scope not in {"brand", "branch"}:
            raise ProfileError(f"{where}.scope: brand or branch required")
        branch_ids = item.get("branch_ids")
        if not isinstance(branch_ids, list) or not branch_ids or len(set(branch_ids)) != len(branch_ids):
            raise ProfileError(f"{where}.branch_ids: distinct nonempty list required")
        branch_ids = [_id(value, f"{where}.branch_ids", branch=True) for value in branch_ids]
        if any(value not in branches for value in branch_ids):
            raise ProfileError(f"{where}.branch_ids: unknown catalog id")
        if scope == "branch" and len(branch_ids) != 1:
            raise ProfileError(f"{where}: branch profile must name one branch")
        kind = item.get("kind")
        if kind not in {"website", "menu", "social"}:
            raise ProfileError(f"{where}.kind: invalid")
        platform = item.get("platform")
        if kind == "social":
            if platform not in SOCIAL_HOSTS:
                raise ProfileError(f"{where}.platform: unsupported social platform")
        elif platform is not None:
            raise ProfileError(f"{where}.platform: only social profiles have platforms")
        url = _url(item.get("url"), f"{where}.url")
        if kind == "social" and urlsplit(url).hostname.lower().rstrip(".") not in SOCIAL_HOSTS[platform]:
            raise ProfileError(f"{where}.url: does not match social platform")
        review_state = _state(item, where)
        owner_match = item.get("owner_match")
        if owner_match == "lookalike":
            review_state = "rejected"
        elif owner_match == "uncertain" and review_state == "verified":
            review_state = "uncertain"
        elif owner_match not in {None, "verified", "uncertain", "lookalike", "rejected"}:
            raise ProfileError(f"{where}.owner_match: invalid")
        review = item.get("review")
        reviewed_at = review.get("reviewed_at") if isinstance(review, dict) else item.get("reviewed_at")
        reviewed_at = _timestamp(reviewed_at, f"{where}.reviewed_at")
        check = item.get("last_successful_check", item.get("checked_at", item.get("last_checked")))
        last_successful = _timestamp(check, f"{where}.last_successful_check", nullable=True)
        if review_state in {"verified", "uncertain"} and last_successful is None:
            raise ProfileError(f"{where}: successful check required")
        evidence = _evidence(item, where)
        if review_state in {"verified", "uncertain"} and not any(e["relation"] in {"owner", "branch", "brand"} for e in evidence):
            raise ProfileError(f"{where}: owner evidence required")
        action = item.get("action", "set")
        if action not in {"set", "remove"}:
            raise ProfileError(f"{where}.action: invalid")
        normalized = {
            "id": profile_id,
            "scope": scope,
            "branch_ids": branch_ids,
            "kind": kind,
            "url": url,
            "review_state": review_state,
            "reviewed_at": reviewed_at,
            "last_successful_check": last_successful,
            "evidence": evidence,
            "action": action,
        }
        if platform is not None:
            normalized["platform"] = platform
        result.append(normalized)
    return result


def _weekly(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise ProfileError(f"{where}: weekly object required")
    if set(value) != set(WEEKDAYS):
        raise ProfileError(f"{where}: all seven weekdays required")
    result = {}
    for day in WEEKDAYS:
        entry = value[day]
        if not isinstance(entry, str) or len(entry) > 100 or entry != entry.strip() or any(ord(c) < 32 for c in entry):
            raise ProfileError(f"{where}.{day}: invalid schedule")
        result[day] = entry
    return result


def _observation_value(field: str, value, where: str):
    if field == "hours":
        return {"weekly": _weekly(value.get("weekly") if isinstance(value, dict) else value, f"{where}.weekly")}
    if field == "operating_status":
        if isinstance(value, dict):
            value = value.get("status")
        if value not in STATUSES:
            raise ProfileError(f"{where}: invalid operating status")
        return {"status": value}
    if field == "menu":
        if value is None:
            return {"available": False}
        if not isinstance(value, dict):
            raise ProfileError(f"{where}: menu object required")
        available = value.get("available", True)
        if not isinstance(available, bool):
            raise ProfileError(f"{where}.available: boolean required")
        result = {"available": available}
        if value.get("menu_url") is not None:
            result["menu_url"] = _url(value["menu_url"], f"{where}.menu_url")
        return result
    raise ProfileError(f"{where}: unsupported field")


def normalize_observations(raw, catalog: list[dict]) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, dict) or not isinstance(raw.get("observations"), list):
        raise ProfileError("observations: observations list required")
    branches = _catalog_map(catalog)
    result = []
    seen = set()
    for index, item in enumerate(raw["observations"]):
        where = f"observations[{index}]"
        if not isinstance(item, dict):
            raise ProfileError(f"{where}: object required")
        if PRIVATE_KEYS.intersection(item):
            raise ProfileError(f"{where}: copied post content is not accepted")
        obs_id = _id(item.get("id"), f"{where}.id")
        if obs_id in seen:
            raise ProfileError(f"{where}: duplicate observation id")
        seen.add(obs_id)
        branch_ids = item.get("affected_branch_ids", item.get("branch_ids"))
        if not isinstance(branch_ids, list) or not branch_ids or len(set(branch_ids)) != len(branch_ids):
            raise ProfileError(f"{where}.affected_branch_ids: distinct nonempty list required")
        branch_ids = [_id(value, f"{where}.affected_branch_ids", branch=True) for value in branch_ids]
        if any(value not in branches for value in branch_ids):
            raise ProfileError(f"{where}.affected_branch_ids: unknown catalog id")
        field = item.get("field")
        if field not in FIELDS:
            raise ProfileError(f"{where}.field: invalid")
        source_url = _url(item.get("source_url"), f"{where}.source_url")
        observed_at = _timestamp(item.get("observed_at"), f"{where}.observed_at")
        published_at = _timestamp(item.get("published_at"), f"{where}.published_at", nullable=True)
        effective_from = _date(item.get("effective_from"), f"{where}.effective_from")
        effective_to = _date(item.get("effective_to"), f"{where}.effective_to", nullable=True)
        if effective_to and effective_to < effective_from:
            raise ProfileError(f"{where}: effective dates are reversed")
        state = _state(item, where)
        review = item.get("review")
        reviewed_at = review.get("reviewed_at") if isinstance(review, dict) else item.get("reviewed_at")
        reviewed_at = _timestamp(reviewed_at, f"{where}.reviewed_at")
        action = item.get("action", "set")
        if action not in {"set", "remove", "correct"}:
            raise ProfileError(f"{where}.action: invalid")
        generic = item.get("generic_promotion", item.get("is_generic_promotion", False))
        if not isinstance(generic, bool):
            raise ProfileError(f"{where}.generic_promotion: boolean required")
        if generic:
            state = "rejected"
        replaces = item.get("replaces")
        if replaces is not None:
            replaces = _id(replaces, f"{where}.replaces")
        if action == "correct" and replaces is None:
            raise ProfileError(f"{where}: correction target required")
        if action != "correct" and replaces is not None:
            raise ProfileError(f"{where}: only corrections may replace an observation")
        if replaces == obs_id:
            raise ProfileError(f"{where}: observation cannot replace itself")
        value = None if action == "remove" else _observation_value(field, item.get("value"), f"{where}.value")
        if field == "operating_status" and value and value.get("status") == "temporarily_closed" and effective_to is None:
            raise ProfileError(f"{where}: temporary closure needs effective_to")
        normalized = {
            "id": obs_id,
            "field": field,
            "affected_branch_ids": branch_ids,
            "source_url": source_url,
            "published_at": published_at,
            "observed_at": observed_at,
            "effective_from": effective_from,
            "effective_to": effective_to,
            "review_state": state,
            "reviewed_at": reviewed_at,
            "action": action,
            "value": value,
        }
        if replaces is not None:
            normalized["replaces"] = replaces
        result.append(normalized)
    return result


def _profile_event_key(record):
    return _hash({key: value for key, value in record.items() if key != "id"})


def _observation_event_key(record):
    # observed_at and id are intentionally excluded: repeated checks of the
    # same fact cannot move freshness forward.
    return _hash({key: value for key, value in record.items() if key not in {"id", "observed_at", "reviewed_at"}})


def _merge_profiles(previous, incoming, moved=None):
    moved = moved or set()
    history = list(previous.get("profile_history", [])) if previous else []
    known = {_profile_event_key(item) for item in history}
    current = {
        item["id"]: item
        for item in (previous.get("profiles", []) if previous else [])
        if not (item.get("scope") == "branch" and any(branch in moved for branch in item.get("branch_ids", [])))
    }
    for item in incoming:
        event_key = _profile_event_key(item)
        is_new = event_key not in known
        if is_new:
            history.append(item)
            known.add(event_key)
        # A failed or uncertain re-check is review history, not an automatic
        # demotion of a previously verified profile.  A verified removal is a
        # deliberate correction and does replace the active record.
        if is_new and (item["review_state"] == "verified" or item["id"] not in current):
            current[item["id"]] = item
    return sorted(current.values(), key=lambda item: item["id"]), sorted(history, key=lambda item: (item["id"], _canonical(item)))


def _merge_observations(previous, incoming):
    history = list(previous.get("observations", [])) if previous else []
    known_by_id = {item["id"]: item for item in history}
    known_ids = set(known_by_id)
    known_events = {_observation_event_key(item) for item in history}
    duplicates = 0
    duplicate_keys = set(previous.get("duplicate_event_keys", [])) if previous else set()
    accepted_ids = set()
    for item in incoming:
        event_key = _observation_event_key(item)
        if item["id"] in known_ids:
            if _canonical(known_by_id[item["id"]]) != _canonical(item):
                raise ProfileError(f"observation {item['id']}: existing record changed")
            continue
        if event_key in known_events:
            duplicates += 1
            duplicate_keys.add(event_key)
            continue
        history.append(item)
        known_by_id[item["id"]] = item
        known_ids.add(item["id"])
        known_events.add(event_key)
        accepted_ids.add(item["id"])
    return sorted(history, key=lambda item: (item["effective_from"], item["observed_at"], item["id"])), duplicate_keys, accepted_ids


def _eligible_observations(observations, invalidated_fields, invalidated_observations, fresh_ids, as_of):
    """Return one branch-scoped eligibility stream for current and conflicts."""
    by_id = {item["id"]: item for item in observations}
    for item in observations:
        if not item.get("replaces"):
            continue
        target = by_id.get(item["replaces"])
        if target is None or item["action"] != "correct" or target["field"] != item["field"]:
            raise ProfileError(f"observation {item['id']}: invalid correction target")
        if not set(item["affected_branch_ids"]).issubset(target["affected_branch_ids"]):
            raise ProfileError(f"observation {item['id']}: correction branch is outside target")
    eligible = []
    for item in observations:
        if item["review_state"] != "verified":
            continue
        if item["effective_from"] > as_of or (item["effective_to"] and item["effective_to"] < as_of):
            continue
        for branch_id in item["affected_branch_ids"]:
            if (item["id"], branch_id, item["field"]) in invalidated_observations:
                continue
            if f"{branch_id}:{item['field']}" in invalidated_fields and item["id"] not in fresh_ids:
                continue
            eligible.append((branch_id, item))
    # Invalidation is applied before deriving supersession. This prevents an
    # old correction for a moved branch from suppressing a shared target on an
    # unaffected branch.
    superseded = {
        (item["replaces"], branch_id, item["field"])
        for branch_id, item in eligible
        if item.get("replaces")
    }
    return [
        (branch_id, item)
        for branch_id, item in eligible
        if (item["id"], branch_id, item["field"]) not in superseded
    ]


def _current_state(catalog, profiles, observations, invalidated_fields=None, invalidated_observations=None, fresh_ids=None, as_of=None):
    """Compute current data and conflicts from the same eligible stream."""
    as_of = as_of or dt.date.today().isoformat()
    eligible = _eligible_observations(
        observations, invalidated_fields or set(), invalidated_observations or set(), fresh_ids or set(), as_of
    )
    current = {branch["id"]: {} for branch in catalog}
    candidates = {}
    conflicts = {}
    grouped = {}
    for branch_id, item in eligible:
        grouped.setdefault((branch_id, item["field"], item["effective_from"]), []).append(item)
        key = (branch_id, item["field"])
        rank = (item["effective_from"], item["observed_at"], item["id"])
        if key not in candidates or rank > candidates[key][0]:
            candidates[key] = (rank, item)
    blocked = set()
    for key, items in grouped.items():
        if len({_canonical(item["value"]) for item in items}) > 1 and not any(item["action"] == "correct" for item in items):
            branch_id, field, effective = key
            conflicts.setdefault((branch_id, field), []).append(effective)
            blocked.add((branch_id, field))

    for (branch_id, field), (_, item) in candidates.items():
        if (branch_id, field) in blocked:
            continue
        current[branch_id][field] = {
            "observation_id": item["id"],
            "source_url": item["source_url"],
            "published_at": item["published_at"],
            "observed_at": item["observed_at"],
            "effective_from": item["effective_from"],
            "effective_to": item["effective_to"],
            "action": item["action"],
            "value": item["value"],
        }
    return current, conflicts


def public_projection(result: dict) -> dict:
    """Build the only projection intended for a public export."""
    branches = []
    profiles = [item for item in result["profiles"] if item["review_state"] == "verified" and item["action"] == "set"]
    for identity in result["catalog"]:
        branch_id = identity["id"]
        listed = []
        for profile in profiles:
            if branch_id not in profile["branch_ids"]:
                continue
            entry = {"kind": profile["kind"], "url": profile["url"], "scope": profile["scope"]}
            if "platform" in profile:
                entry["platform"] = profile["platform"]
            listed.append(entry)
        state = result["current"][branch_id]
        branch = {"id": branch_id, "permalink": identity["permalink"], "profiles": sorted(listed, key=_canonical), "freshness": {}}
        for field in FIELDS:
            if field not in state:
                continue
            observed = state[field]
            branch["freshness"][field] = {
                "checked_at": observed["observed_at"],
                "effective_from": observed["effective_from"],
                "source_url": observed["source_url"],
            }
            if observed["value"] is None:
                continue
            if field == "hours":
                branch["hours"] = observed["value"]["weekly"]
            elif field == "operating_status":
                branch["operating_status"] = observed["value"]["status"]
            elif field == "menu":
                branch["menu"] = observed["value"]
        branches.append(branch)
    return {"version": "profiles.public.v1", "branches": branches, "coverage": result["coverage"]}


def build(catalog_raw, profiles_raw=None, observations_raw=None, previous=None, *, as_of=None) -> dict:
    catalog = validate_catalog(catalog_raw)
    moved = _check_previous_catalog(previous, catalog)
    profiles = normalize_profiles(profiles_raw, catalog)
    observations = normalize_observations(observations_raw, catalog)
    current_profiles, profile_history = _merge_profiles(previous, profiles, moved)
    history, duplicate_keys, fresh_ids = _merge_observations(previous, observations)
    invalidated_fields = set(previous.get("invalidated_fields", [])) if previous else set()
    invalidated_observations = {
        tuple(value) for value in (previous.get("invalidated_observations", []) if previous else [])
    }
    for branch_id in moved:
        invalidated_fields.update(f"{branch_id}:{field}" for field in FIELDS)
        invalidated_observations.update(
            (item["id"], branch_id, item["field"])
            for item in history
            if branch_id in item["affected_branch_ids"]
        )
    fresh_observation_fields = {
        f"{branch_id}:{item['field']}"
        for item in observations
        if item["review_state"] == "verified"
        and item["id"] in fresh_ids
        for branch_id in item["affected_branch_ids"]
    }
    invalidated_fields -= fresh_observation_fields
    invalidated = {value.split(":", 1)[0] for value in invalidated_fields}
    as_of = as_of or dt.date.today().isoformat()
    _date(as_of, "as_of")
    current, conflicts = _current_state(
        catalog, current_profiles, history, invalidated_fields, invalidated_observations, fresh_ids, as_of
    )
    verified_profiles = [item for item in current_profiles if item["review_state"] == "verified" and item["action"] == "set"]
    uncertain = sum(item["review_state"] == "uncertain" for item in current_profiles)
    rejected = sum(item["review_state"] in {"rejected", "failed"} or item["action"] == "remove" for item in current_profiles)
    accepted = sum(item["review_state"] == "verified" for item in history)
    failed = sum(item["review_state"] in {"rejected", "failed"} for item in history)
    covered = sum(bool(current[item["id"]]) for item in catalog)
    profile_branches = {branch_id for item in verified_profiles for branch_id in item["branch_ids"]}
    coverage = {
        "catalog_branches": len(catalog),
        "branches_with_verified_profiles": len(profile_branches),
        "branches_with_current_observations": covered,
        "profiles": len(current_profiles),
        "verified_profiles": len(verified_profiles),
        "uncertain_profiles": uncertain,
        "rejected_profiles": rejected,
        "observations": len(history),
        "accepted_observations": accepted,
        "failed_or_rejected_observations": failed,
        "duplicate_observations_ignored": len(duplicate_keys),
        "conflicting_fields_held": len(conflicts),
    }
    return {
        "version": "profiles.v1",
        "as_of": as_of,
        "catalog": catalog,
        "profiles": current_profiles,
        "profile_history": profile_history,
        "observations": history,
        "current": current,
        "invalidated_branches": sorted(invalidated),
        "invalidated_fields": sorted(invalidated_fields),
        "invalidated_observations": sorted(invalidated_observations),
        "duplicate_event_keys": sorted(duplicate_keys),
        "conflicts": {
            f"{branch_id}:{field}": sorted(dates)
            for (branch_id, field), dates in sorted(conflicts.items())
        },
        "coverage": coverage,
    }


def _write_new(path: pathlib.Path, value):
    if path.exists():
        raise ProfileError(f"{path.name}: output already exists")
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run(catalog_path, profiles_path=None, observations_path=None, *, previous_path=None, out_path=None, public_path=None, as_of=None):
    catalog_path = pathlib.Path(catalog_path)
    profiles_path = pathlib.Path(profiles_path) if profiles_path else None
    observations_path = pathlib.Path(observations_path) if observations_path else None
    previous_path = pathlib.Path(previous_path) if previous_path else None
    out_path = pathlib.Path(out_path) if out_path else None
    public_path = pathlib.Path(public_path) if public_path else None
    paths = [path for path in (profiles_path, observations_path, previous_path) if path is not None]
    if out_path in paths or public_path in paths or (out_path and public_path and out_path == public_path):
        raise ProfileError("output must differ from every input")
    if any(path is not None and path.exists() for path in (out_path, public_path)):
        raise ProfileError("output already exists")
    result = build(
        load_json(catalog_path),
        load_json(profiles_path, optional=True) if profiles_path else None,
        load_json(observations_path, optional=True) if observations_path else None,
        load_json(previous_path, optional=True) if previous_path else None,
        as_of=as_of,
    )
    if out_path:
        _write_new(out_path, result)
    if public_path:
        _write_new(public_path, public_projection(result))
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Merge reviewed business profiles offline")
    parser.add_argument("--catalog", required=True, type=pathlib.Path)
    parser.add_argument("--profiles", type=pathlib.Path)
    parser.add_argument("--observations", type=pathlib.Path)
    parser.add_argument("--previous", type=pathlib.Path)
    parser.add_argument("--out", type=pathlib.Path, required=True)
    parser.add_argument("--public-out", type=pathlib.Path)
    parser.add_argument("--as-of", type=str)
    args = parser.parse_args(argv)
    try:
        result = run(
            args.catalog,
            args.profiles,
            args.observations,
            previous_path=args.previous,
            out_path=args.out,
            public_path=args.public_out,
            as_of=args.as_of,
        )
    except ProfileError as error:
        print(f"profiles: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result["coverage"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
