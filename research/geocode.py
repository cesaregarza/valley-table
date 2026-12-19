#!/usr/bin/env python3
"""Offline matcher from catalog street addresses to Texas address points.

Reads the public snapshot and a pinned extract of TxGIO StratMap Address
Points, one ArcGIS feature per line, and writes a new results file. Standard
library only, no network. The site never imports this file.

    python3 -IB research/geocode.py --catalog site/data.json \
        --points /path/points.ndjson --out /path/results.json \
        --as-of 2026-12-18

See research/geocoding.md for the rules and for how to read the results.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import pathlib
import re
import sys
import unicodedata

FORMAT = "valley-table-geocode.v1"
EXPORT_FORMAT = "valley-table-coordinates.v1"
RULES_VERSION = "1"

SOURCE_NAME = "TxGIO StratMap Address Points"
SOURCE_LICENSE = "CC0-1.0"
ATTRIBUTION = (
    "Address points from the Texas Geographic Information Office (TxGIO) "
    "StratMap Address Points, released under CC0 1.0."
)

MAX_CATALOG_BYTES = 2_000_000
MAX_REVIEWS_BYTES = 1_000_000
MAX_PREVIOUS_BYTES = 20_000_000
MAX_POINTS_BYTES = 1_000_000_000
MAX_CANDIDATES = 12
MAX_NOTE_CHARS = 300
MAX_NAME_CHARS = 80
MOVED_METERS = 75.0
CONFIRM_METERS = 1.0
MAX_COORDINATE = 1000
MARGIN = 0.03

STATUSES = ("exact", "approximate", "disputed", "missing")

# County name and a coarse latitude and longitude box. The boxes are a
# plausibility gate for coordinates, not a boundary test.
COUNTIES = {
    48215: ("Hidalgo", (26.03, 26.79, -98.60, -97.86)),
    48061: ("Cameron", (25.83, 26.42, -97.87, -97.10)),
    48427: ("Starr", (26.23, 26.79, -99.18, -98.32)),
    48489: ("Willacy", (26.29, 26.62, -98.01, -97.22)),
}

CITY_COUNTY = {
    **dict.fromkeys(
        (
            "ALAMO", "ALTON", "DONNA", "EDCOUCH", "EDINBURG", "ELSA", "HIDALGO",
            "LA JOYA", "LA VILLA", "MCALLEN", "MERCEDES", "MISSION", "PALMHURST",
            "PALMVIEW", "PENITAS", "PHARR", "PROGRESO", "SAN JUAN",
            "SULLIVAN CITY", "WESLACO",
        ),
        48215,
    ),
    **dict.fromkeys(
        (
            "BROWNSVILLE", "COMBES", "HARLINGEN", "LA FERIA", "LAGUNA VISTA",
            "LOS FRESNOS", "PORT ISABEL", "RIO HONDO", "SAN BENITO", "SANTA ROSA",
            "SOUTH PADRE ISLAND",
        ),
        48061,
    ),
    **dict.fromkeys(("ESCOBARES", "LA GRULLA", "RIO GRANDE CITY", "ROMA"), 48427),
    **dict.fromkeys(("LYFORD", "RAYMONDVILLE", "SAN PERLITA", "SEBASTIAN"), 48489),
}

# Small towns whose mail is delivered under a neighbouring postal name. A
# match through this table is never high confidence.
POSTAL_ALIASES = {
    "PALMHURST": frozenset({"MISSION"}),
    "PALMVIEW": frozenset({"MISSION"}),
    "ALTON": frozenset({"MISSION"}),
}

DIRS = frozenset({"N", "S", "E", "W", "NE", "NW", "SE", "SW"})
TYPES = frozenset(
    {
        "ST", "AVE", "RD", "DR", "BLVD", "LN", "CT", "CIR", "PL", "TRL", "PKWY",
        "HWY", "EXPY", "FWY", "TER", "SQ", "PLZ", "WAY", "LOOP", "ROW", "RUN",
        "PASS", "PATH", "XING",
    }
)
WORDS = {
    "NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W",
    "NORTHEAST": "NE", "NORTHWEST": "NW", "SOUTHEAST": "SE", "SOUTHWEST": "SW",
    "STREET": "ST", "STR": "ST", "AVENUE": "AVE", "AV": "AVE", "ROAD": "RD",
    "DRIVE": "DR", "BOULEVARD": "BLVD", "BLV": "BLVD", "LANE": "LN",
    "COURT": "CT", "CIRCLE": "CIR", "PLACE": "PL", "TRAIL": "TRL",
    "PARKWAY": "PKWY", "PKY": "PKWY", "HIGHWAY": "HWY", "HIWAY": "HWY",
    "HWAY": "HWY", "EXPRESSWAY": "EXPY", "EXPWY": "EXPY", "EXPWAY": "EXPY",
    "EXP": "EXPY", "FREEWAY": "FWY", "TERRACE": "TER", "SQUARE": "SQ",
    "PLAZA": "PLZ", "CROSSING": "XING", "BUSINESS": "BUS", "INTERSTATE": "I",
    "IH": "I", "FIRST": "1", "SECOND": "2", "THIRD": "3", "FOURTH": "4",
    "FIFTH": "5", "SIXTH": "6", "SEVENTH": "7", "EIGHTH": "8", "NINTH": "9",
    "TENTH": "10", "ELEVENTH": "11", "TWELFTH": "12",
}
ORDINAL_RE = re.compile(r"(\d+)(?:ST|ND|RD|TH)")

# Spellings of one route designation. These never turn one road name into
# another, so Expressway 83 stays distinct from Interstate 2.
ROUTES = (
    (re.compile(r"\bU S\b"), "US"),
    (re.compile(r"\bFARM TO MARKET(?: RD)?\b"), "FM"),
    (re.compile(r"\bFM RD\b"), "FM"),
    (re.compile(r"\bSTATE HWY\b"), "SH"),
    (re.compile(r"\bTX (?=\d)"), "SH "),
    (re.compile(r"\bUS HWY\b"), "US"),
    (re.compile(r"\bI HWY (?=\d)"), "I "),
    (re.compile(r"\b(?:US |HWY )?BUS (?:US |HWY )?(\d+)\b"), r"BUS \1"),
    (re.compile(r"\b(?:US |HWY )?(\d+) BUS\b"), r"BUS \1"),
)

UNIT_RE = re.compile(
    r"\s(?:SUITES|SUITE|STE|UNITS|UNIT|SPACE|SPC|SP|BLDG|BUILDING|APT|LOT|STALL)\b"
    r"|\s*#"
)
SINGLE_UNIT = re.compile(
    r"(?:(?:STE|SUITE|UNIT|SP|SPC|SPACE|APT|LOT|STALL)\b\.?\s*)?"
    r"(?:NO\b\.?\s*)?#?\s*([A-Z0-9]+|[A-Z]+-[0-9]+|[0-9]+-[A-Z]+)"
)
UNIT_WORDS = frozenset(
    {
        "STE", "SUITE", "SUITES", "UNIT", "UNITS", "SP", "SPC", "SPACE", "BLDG",
        "BUILDING", "APT", "LOT", "STALL", "NO", "AND",
    }
)

ATTRS = (
    "objectid", "dateupdate", "add_number", "addnum_suf", "st_premod",
    "st_predir", "st_pretyp", "st_presep", "st_name", "st_postyp", "st_posdir",
    "st_posmod", "full_addr", "building", "floor", "unit", "post_comm", "state",
    "fips", "source", "date_acq",
)
STREET_ATTRS = (
    "st_premod", "st_predir", "st_pretyp", "st_presep", "st_name", "st_postyp",
    "st_posdir", "st_posmod",
)

ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
DAY_RE = re.compile(r"(\d{4})-?(\d{2})-?(\d{2})")

# A manual position is always an estimate. Only an address point is exact.
MANUAL_ACCURACY = frozenset({"street_range", "approximate"})
REVIEW_BASE = frozenset({"street", "city", "decision", "reviewer", "date", "note"})
REVIEW_KEYS = {
    "confirm": REVIEW_BASE | {"objectid", "lat", "lon"},
    "correct": REVIEW_BASE | {"lat", "lon", "accuracy", "source", "benchmark"},
    "reject": REVIEW_BASE,
}
AUTO_KEYS = frozenset(
    {
        "status", "reason", "accuracy", "lat", "lon", "method", "confidence",
        "flags", "suite_verified", "point", "candidates", "matched_on",
    }
)


class GeocodeError(Exception):
    """A refusal with a short reason that is safe to print."""


def fail(message: str):
    raise GeocodeError(message)


# ---------------------------------------------------------------- reading


def _bad_constant(_name):
    raise ValueError("non-finite number")


def read_bytes(path, cap: int, where: str) -> bytes:
    try:
        with open(path, "rb") as handle:
            raw = handle.read(cap + 1)
    except OSError:
        fail(f"cannot read {where}")
    if len(raw) > cap:
        fail(f"{where} is too large")
    return raw


def load_json(raw: bytes, where: str):
    try:
        return json.loads(raw.decode("utf-8"), parse_constant=_bad_constant)
    except ValueError:
        fail(f"{where} is not valid JSON")


def dumps(value) -> bytes:
    text = json.dumps(value, ensure_ascii=False, indent=1, sort_keys=True)
    return (text + "\n").encode("utf-8")


def iso_day(value) -> str | None:
    """Return YYYY-MM-DD for 20240628 or 2024-06-28, otherwise None."""
    match = DAY_RE.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return None
    try:
        return dt.date(*(int(part) for part in match.groups())).isoformat()
    except ValueError:
        return None


def valid_day(value) -> bool:
    return isinstance(value, str) and "-" in value and iso_day(value) == value


def is_number(value) -> bool:
    """True for a finite number small enough to be a coordinate. The size
    test comes first, so a huge integer never reaches float arithmetic."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    if isinstance(value, int):
        return abs(value) <= MAX_COORDINATE
    return math.isfinite(value) and abs(value) <= MAX_COORDINATE


# ---------------------------------------------------------- normalizing


def fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[.'’`]", "", text.upper())


def city_name(text: str) -> str:
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", fold(text)).split())


def street_tokens(text: str) -> list[str]:
    return re.sub(r"[^A-Z0-9]+", " ", fold(text)).split()


def split_address(text: str):
    """Split a street line into house number, street tokens and suite text.

    Returns None when the line does not start with a house number.
    """
    head, _, rest = text.upper().partition(",")
    marker = UNIT_RE.search(head)
    if marker:
        rest = head[marker.start():] + " " + rest
        head = head[: marker.start()]
    tokens = street_tokens(head)
    if not tokens or not re.fullmatch(r"\d{1,6}", tokens[0]) or int(tokens[0]) == 0:
        return None
    suite = " ".join(rest.replace(",", " ").split())
    return str(int(tokens[0])), tokens[1:], suite


def unit_key(text: str) -> str | None:
    """Only a single identifier can verify a tenant. B-81 is B81, 6-8 is a range."""
    match = SINGLE_UNIT.fullmatch((text or "").strip().upper())
    if match and match[1] not in UNIT_WORDS:
        return match[1].replace("-", "")
    return None


def canon_street(tokens: list[str]) -> list[str]:
    out = []
    for token in tokens:
        token = WORDS.get(token, token)
        ordinal = ORDINAL_RE.fullmatch(token)
        out.append(str(int(ordinal.group(1))) if ordinal else token)
    text = " ".join(out)
    for pattern, replacement in ROUTES:
        text = pattern.sub(replacement, text)
    return text.split()


def street_form(tokens: list[str]):
    """Return (text, directions, core, type) for street tokens, or None."""
    canon = canon_street(tokens)
    if not canon:
        return None
    rest = list(canon)
    dirs = []
    if len(rest) > 1 and rest[0] in DIRS:
        dirs.append(rest.pop(0))
    if len(rest) > 1 and rest[-1] in DIRS:
        dirs.append(rest.pop())
    kind = rest.pop() if len(rest) > 1 and rest[-1] in TYPES else ""
    return " ".join(canon), tuple(sorted(dirs)), tuple(rest), kind


def street_level(ours, theirs) -> int:
    """2 for the same street text, 1 when only a direction or a street type
    is absent on one side or sits in another position, 0 otherwise."""
    if ours[0] == theirs[0]:
        return 2
    if ours[2] != theirs[2]:
        return 0
    if ours[1] != theirs[1] and ours[1] and theirs[1]:
        return 0
    if ours[3] != theirs[3] and ours[3] and theirs[3]:
        return 0
    return 1


def address_key(street: str, city: str) -> str:
    """Key for one distinct trimmed, case-insensitive street and city pair."""
    pair = street.strip().casefold() + "\n" + city.strip().casefold()
    return hashlib.sha256(pair.encode("utf-8")).hexdigest()[:16]


def parse_address(street: str, city: str):
    town = city_name(city)
    split = split_address(street)
    number, tokens, suite = split if split else (None, [], "")
    form = street_form(tokens) if split else None
    parsed = {
        "number": number,
        "street_key": form[0] if form else None,
        "suite": suite or None,
        "locality": town or None,
        "county_fips": CITY_COUNTY.get(town),
    }
    return parsed, form


# --------------------------------------------------------------- points


def coordinate_problem(x, y, fips: int) -> str:
    """Return "" for a plausible longitude x and latitude y in the county."""
    if not is_number(x) or not is_number(y):
        return "implausible"
    lat0, lat1, lon0, lon1 = COUNTIES[fips][1]
    lat0, lat1, lon0, lon1 = lat0 - MARGIN, lat1 + MARGIN, lon0 - MARGIN, lon1 + MARGIN
    if lat0 <= y <= lat1 and lon0 <= x <= lon1:
        return ""
    if lat0 <= x <= lat1 and lon0 <= y <= lon1:
        return "swapped"
    if (x == 0 and y == 0) or abs(y) > 90 or abs(x) > 180:
        return "implausible"
    return "out_of_region"


def in_region(lat, lon) -> bool:
    """True when the position passes the coordinate check for any county."""
    return any(not coordinate_problem(lon, lat, fips) for fips in COUNTIES)


def _text(value, where: str) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return " ".join(value.split())
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    fail(f"{where} has a field of the wrong type")


def clean_point(obj, where: str):
    """Return (row, "") for a usable feature or (None, reason) to skip it."""
    if not isinstance(obj, dict) or not isinstance(obj.get("attributes"), dict):
        fail(f"{where} has no attributes")
    attrs = obj["attributes"]
    for name in ATTRS:
        if name not in attrs:
            fail(f"{where} lacks {name}")
    objectid = attrs["objectid"]
    if isinstance(objectid, bool) or not isinstance(objectid, int):
        fail(f"{where} has no integer objectid")
    text = {name: _text(attrs[name], where) for name in ATTRS if name != "objectid"}
    fips = int(text["fips"]) if text["fips"].isdigit() else 0
    if fips not in COUNTIES or text["state"].upper() not in ("", "TX"):
        return None, "outside_counties"
    if not re.fullmatch(r"\d{1,6}", text["add_number"]) or int(text["add_number"]) == 0:
        return None, "no_house_number"
    number = str(int(text["add_number"]))
    forms = []
    form = street_form(street_tokens(" ".join(text[name] for name in STREET_ATTRS)))
    if form:
        forms.append(form)
    split = split_address(text["full_addr"])
    if split and split[0] == number:
        form = street_form(split[1])
        if form and all(form[0] != other[0] for other in forms):
            forms.append(form)
    if not forms:
        return None, "no_street_name"
    geometry = obj.get("geometry")
    x = geometry.get("x") if isinstance(geometry, dict) else None
    y = geometry.get("y") if isinstance(geometry, dict) else None
    problem = coordinate_problem(x, y, fips)
    # Keep a unit marker even if its contents cannot identify one tenant.
    suffix = split[2] if split else ""
    unit = " ".join(part for part in (text["addnum_suf"], text["unit"]) if part) or suffix
    key = unit_key(unit)
    if suffix and (split[0] != number or key != unit_key(suffix)):
        key = None
    if text["building"] or text["floor"]:
        unit = " ".join(part for part in (text["building"], text["floor"], unit) if part)
        key = None
    row = {
        "objectid": objectid,
        "fips": fips,
        "number": number,
        "forms": forms,
        "full_addr": text["full_addr"],
        "unit": unit,
        "unit_key": key,
        "post_comm": city_name(text["post_comm"]),
        "provider": text["source"],
        "updated": iso_day(text["dateupdate"]),
        "acquired": iso_day(text["date_acq"]),
        "problem": problem,
        "lat": None if problem else round(float(y), 7),
        "lon": None if problem else round(float(x), 7),
    }
    return row, ""


def load_points(path):
    """Read the extract once. Returns (index, info) and the file digest."""
    digest = hashlib.sha256()
    index: dict = {}
    seen: dict = {}
    skipped: dict = {}
    invalid: dict = {}
    counties: dict = {}
    days = {"acquired": [], "updated": []}
    size = features = duplicates = indexed = 0
    try:
        handle = open(path, "rb")
    except OSError:
        fail("cannot read points")
    with handle:
        for number, raw in enumerate(handle, 1):
            digest.update(raw)
            size += len(raw)
            if size > MAX_POINTS_BYTES:
                fail("points file is too large")
            line = raw.strip()
            if not line:
                continue
            where = f"points line {number}"
            obj = load_json(line, where)
            features += 1
            row, reason = clean_point(obj, where)
            if row is None:
                skipped[reason] = skipped.get(reason, 0) + 1
                continue
            mark = hashlib.sha256(line).digest()
            if row["objectid"] in seen:
                if seen[row["objectid"]] != mark:
                    fail(f"{where} repeats an objectid with different content")
                duplicates += 1
                continue
            seen[row["objectid"]] = mark
            if row["problem"]:
                invalid[row["problem"]] = invalid.get(row["problem"], 0) + 1
            for name in days:
                if row[name]:
                    days[name].append(row[name])
            county = COUNTIES[row["fips"]][0]
            counties[county] = counties.get(county, 0) + 1
            index.setdefault((row["fips"], row["number"]), []).append(row)
            indexed += 1
    if not indexed:
        fail("points file has no usable features")
    for rows in index.values():
        rows.sort(key=lambda row: row["objectid"])
    info = {
        "points_sha256": digest.hexdigest(),
        "features": features,
        "indexed": indexed,
        "duplicates": duplicates,
        "skipped": skipped,
        "invalid": invalid,
        "counties": counties,
        "acquired_earliest": min(days["acquired"], default=None),
        "acquired_latest": max(days["acquired"], default=None),
        "updated_earliest": min(days["updated"], default=None),
        "updated_latest": max(days["updated"], default=None),
    }
    return index, info


def view(row) -> dict:
    """The public description of one source point. A point that failed the
    coordinate check never shows a position."""
    return {
        "objectid": row["objectid"],
        "full_addr": row["full_addr"],
        "unit": row["unit"] or None,
        "post_comm": row["post_comm"] or None,
        "county_fips": row["fips"],
        "provider": row["provider"] or None,
        "source_updated": row["updated"],
        "source_acquired": row["acquired"],
        "lat": row["lat"],
        "lon": row["lon"],
        "problem": row["problem"] or None,
    }


def views(rows) -> list[dict]:
    rows = sorted(rows, key=lambda row: row["objectid"])
    return [view(row) for row in rows[:MAX_CANDIDATES]]


# ------------------------------------------------------------- matching


def blank(status: str, reason: str, as_of: str, **extra) -> dict:
    auto = {
        "status": status,
        "reason": reason,
        "accuracy": None,
        "lat": None,
        "lon": None,
        "method": "none",
        "confidence": "none",
        "flags": [],
        "suite_verified": None,
        "point": None,
        "candidates": [],
        "matched_on": as_of,
    }
    auto.update(extra)
    return auto


def one_place(rows) -> bool:
    return len({(round(row["lat"], 6), round(row["lon"], 6)) for row in rows}) == 1


def row_fit(row, form, town) -> tuple[int, int]:
    """Street level, and 2 for the same postal locality, 1 for a listed
    alias, 0 otherwise."""
    level = max(street_level(form, other) for other in row["forms"])
    aliases = POSTAL_ALIASES.get(town, frozenset())
    place = 2 if row["post_comm"] == town else 1 if row["post_comm"] in aliases else 0
    return level, place


def match_address(parsed: dict, form, index: dict, as_of: str) -> dict:
    """Match one parsed address against the point index."""
    fips = parsed["county_fips"]
    if fips is None:
        return blank("missing", "unknown_city", as_of)
    if parsed["number"] is None or form is None:
        return blank("missing", "no_street_number", as_of)
    rows = index.get((fips, parsed["number"]), [])
    if not rows:
        return blank("missing", "no_candidate", as_of)
    scored = [(*row_fit(row, form, parsed["locality"]), row) for row in rows]
    local = [item for item in scored if item[0] and item[1]]
    if not local:
        away = [row for level, place, row in scored if level and not place]
        if away:
            return blank("disputed", "locality_mismatch", as_of, candidates=views(away))
        near = [row for level, place, row in scored if place]
        return blank("missing", "no_street_match", as_of, candidates=views(near))
    best = max(level for level, _, _ in local)
    group = [item for item in local if item[0] == best]
    if best == 1:
        # A direction or street type is absent or differs in position. That
        # is never filled in here. A reviewer confirms one candidate.
        several = len({row["forms"][0][0] for _, _, row in group}) > 1
        return blank(
            "disputed",
            "ambiguous_street" if several else "street_inexact",
            as_of,
            candidates=views([row for _, _, row in group]),
        )
    place = max(place for _, place, _ in group)
    return settle([row for _, where, row in group if where == place], place, parsed, as_of)


def settle(group, place: int, parsed: dict, as_of: str) -> dict:
    """Choose the point among rows on the same street in one postal locality.

    The matcher ends here, and a cached exact result is checked against it.
    """
    flags = []
    if place == 1:
        flags.append("postal_alias")
    good = [row for row in group if not row["problem"]]
    if not good:
        reason = sorted({row["problem"] for row in group})[0]
        return blank("disputed", reason, as_of, candidates=views(group))
    if len(good) < len(group):
        flags.append("invalid_point_ignored")
    suite_key = unit_key(parsed["suite"] or "")
    units = [row for row in good if suite_key and row["unit_key"] == suite_key]
    plain = [row for row in good if not row["unit"]]
    if units and one_place(units):
        chosen, accuracy = units[0], "unit"
    elif plain and one_place(plain):
        # The civic address point. A point for another unit is never used.
        chosen, accuracy = plain[0], "site"
        if not one_place(good):
            flags.append("several_points")
    else:
        if plain or units:
            reason = "several_points"
        else:
            reason = "unit_mismatch" if parsed["suite"] else "unit_point_only"
        return blank("disputed", reason, as_of, candidates=views(good))
    return blank(
        "exact",
        "",
        as_of,
        accuracy=accuracy,
        lat=chosen["lat"],
        lon=chosen["lon"],
        method="address_point",
        confidence="medium" if flags else "high",
        flags=flags,
        suite_verified=(accuracy == "unit") if parsed["suite"] else None,
        point=view(chosen),
    )


def meters(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    half = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371008.8 * math.asin(math.sqrt(half))


def baseline(prev: dict, changed: bool):
    """Recover a position for comparison only, never for export."""
    review = prev.get("correction")
    if isinstance(review, dict) and in_region(review.get("lat"), review.get("lon")):
        pin = {"lat": review["lat"], "lon": review["lon"]}
        if review.get("decision") == "correct":
            return pin
        if review.get("decision") == "confirm" and type(review.get("objectid")) is int:
            return {**pin, "objectid": review["objectid"]}
    prior = prev.get("last_position")
    if isinstance(prior, dict) and in_region(prior.get("lat"), prior.get("lon")):
        return {key: prior[key] for key in ("lat", "lon", "objectid", "held") if key in prior}
    # A discarded automatic result from the same extract cannot establish a move.
    auto = prev.get("automatic")
    if changed and isinstance(auto, dict):
        if in_region(auto.get("lat"), auto.get("lon")):
            return {"lat": auto["lat"], "lon": auto["lon"]}
        # Earlier files kept a quarantined position only in moved_from.
        moved = auto.get("moved_from")
        if isinstance(moved, dict) and in_region(moved.get("lat"), moved.get("lon")):
            return {"lat": moved["lat"], "lon": moved["lon"], "held": True}
    return None


def moved_check(auto: dict, base: dict, as_of: str) -> dict:
    """Keep a moved or previously confirmed point on hold until reviewed."""
    if auto["status"] != "exact":
        return auto
    gap = meters(base["lat"], base["lon"], auto["lat"], auto["lon"])
    if "objectid" in base:
        unchanged = base["objectid"] == auto["point"]["objectid"] and gap <= CONFIRM_METERS
    else:
        unchanged = gap <= MOVED_METERS
    if unchanged and not base.get("held"):
        return auto
    return blank(
        "disputed",
        "point_moved",
        as_of,
        candidates=[auto["point"]],
        moved_from={"lat": base["lat"], "lon": base["lon"]},
        moved_m=round(gap),
    )


def reusable(prev: dict, parsed: dict, form, index: dict):
    """Return the previous automatic result when it is safe to carry over.

    A result without a position only needs the expected shape. An exact
    result must be reproduced from the current extract for this address. Its
    source object must exist under the same county and house number, on the
    same street and postal locality, and every cached field must equal what
    that object gives now. Anything else is discarded.
    """
    auto = prev.get("automatic")
    if not isinstance(auto, dict) or not AUTO_KEYS <= set(auto):
        return None
    if not all(isinstance(auto[name], str) for name in ("status", "reason", "method", "confidence")):
        return None
    if auto["status"] not in ("exact", "disputed", "missing") or not valid_day(auto["matched_on"]):
        return None
    if not isinstance(auto["flags"], list) or not all(isinstance(x, str) for x in auto["flags"]):
        return None
    if not isinstance(auto["candidates"], list) or not all(
        isinstance(x, dict) for x in auto["candidates"]
    ):
        return None
    if auto["status"] != "exact":
        blank_fields = (auto["lat"], auto["lon"], auto["point"], auto["accuracy"])
        return auto if all(value is None for value in blank_fields) else None
    fips = parsed["county_fips"]
    if fips is None or parsed["number"] is None or form is None:
        return None
    if coordinate_problem(auto["lon"], auto["lat"], fips) or not isinstance(auto["point"], dict):
        return None
    rows = index.get((fips, parsed["number"]), [])
    if not any(row["objectid"] == auto["point"].get("objectid") for row in rows):
        return None
    fits = [(row_fit(row, form, parsed["locality"]), row) for row in rows]
    place = max((fit[1] for fit, _ in fits if fit[0] == 2), default=0)
    if not place:
        return None
    group = [row for fit, row in fits if fit == (2, place)]
    return auto if auto == settle(group, place, parsed, auto["matched_on"]) else None


# -------------------------------------------------------------- reviews


def _review_text(row, name: str, cap: int, where: str, *, empty: bool = False) -> str:
    value = row[name]
    if not isinstance(value, str) or len(value) > cap:
        fail(f"{where} has a bad {name}")
    if any(unicodedata.category(char).startswith("C") for char in value):
        fail(f"{where} has a bad {name}")
    if not value.strip() and not empty:
        fail(f"{where} has an empty {name}")
    return value.strip()


def load_reviews(raw: bytes, as_of: str) -> dict:
    """Validate the review file. Returns reviews by address key."""
    data = load_json(raw, "reviews")
    rows = data.get("reviews") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        fail("reviews file needs a reviews list")
    out = {}
    for number, row in enumerate(rows, 1):
        where = f"review {number}"
        if not isinstance(row, dict):
            fail(f"{where} is not an object")
        decision = row.get("decision")
        if not isinstance(decision, str) or decision not in REVIEW_KEYS:
            fail(f"{where} has an unknown decision")
        if set(row) != REVIEW_KEYS[decision]:
            fail(f"{where} has missing or extra fields")
        clean = {
            "street": _review_text(row, "street", MAX_NOTE_CHARS, where, empty=True),
            "city": _review_text(row, "city", MAX_NAME_CHARS, where),
            "decision": decision,
            "reviewer": _review_text(row, "reviewer", MAX_NAME_CHARS, where),
            "note": _review_text(row, "note", MAX_NOTE_CHARS, where),
            "date": row["date"],
        }
        if not valid_day(row["date"]) or row["date"] > as_of:
            fail(f"{where} has a bad or future date")
        if decision == "confirm":
            objectid = row["objectid"]
            if isinstance(objectid, bool) or not isinstance(objectid, int):
                fail(f"{where} has a bad objectid")
            clean["objectid"] = objectid
        if decision in ("confirm", "correct"):
            if not in_region(row["lat"], row["lon"]):
                fail(f"{where} has coordinates outside the region")
            clean["lat"] = round(float(row["lat"]), 7)
            clean["lon"] = round(float(row["lon"]), 7)
        if decision == "correct":
            if not isinstance(row["accuracy"], str) or row["accuracy"] not in MANUAL_ACCURACY:
                fail(f"{where} has an unknown accuracy")
            clean["accuracy"] = row["accuracy"]
            clean["source"] = _review_text(row, "source", MAX_NOTE_CHARS, where)
            clean["benchmark"] = _review_text(row, "benchmark", MAX_NOTE_CHARS, where)
        key = address_key(clean["street"], clean["city"])
        if key in out:
            fail(f"{where} repeats an address")
        out[key] = clean
    return out


def apply_review(review: dict, parsed: dict, form, index: dict):
    """Return (final fields, "") or (None, reason) when it cannot apply.

    A position is only ever attached to a complete street address in a known
    city. A confirmed point must pass the same street, locality and unit
    checks as an automatic match, and must still be where the reviewer saw it.
    """
    manual = {"status": "missing", "accuracy": None, "lat": None, "lon": None, "point": None}
    if review["decision"] == "reject":
        return {**manual, "method": "manual_rejection"}, ""
    fips = parsed["county_fips"]
    if fips is None or parsed["number"] is None or form is None:
        return None, "address_incomplete"
    if review["decision"] == "correct":
        if coordinate_problem(review["lon"], review["lat"], fips):
            return None, "outside_county"
        return {
            **manual,
            "status": "approximate",
            "accuracy": review["accuracy"],
            "lat": review["lat"],
            "lon": review["lon"],
            "method": "manual_estimate",
        }, ""
    suite_key = unit_key(parsed["suite"] or "")
    for row in index.get((fips, parsed["number"]), []):
        if row["objectid"] != review["objectid"]:
            continue
        level, place = row_fit(row, form, parsed["locality"])
        if not level:
            return None, "street_mismatch"
        if not place:
            return None, "locality_mismatch"
        if row["problem"]:
            return None, "point_invalid"
        # A unit point stands only for that suite, also when the catalog
        # names no suite. It is never turned into a shared site.
        if row["unit"] and (not suite_key or row["unit_key"] != suite_key):
            return None, "unit_mismatch"
        if meters(review["lat"], review["lon"], row["lat"], row["lon"]) > CONFIRM_METERS:
            return None, "point_changed"
        unit = bool(suite_key) and row["unit_key"] == suite_key
        return {
            "status": "exact",
            "accuracy": "unit" if unit else "site",
            "lat": row["lat"],
            "lon": row["lon"],
            "method": "manual_confirmation",
            "point": view(row),
        }, ""
    return None, "objectid_not_found"


# ---------------------------------------------------------------- build


def load_catalog(raw: bytes) -> list[dict]:
    data = load_json(raw, "catalog")
    rows = data.get("restaurants") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        fail("catalog has no restaurants")
    out, seen = [], set()
    for number, row in enumerate(rows, 1):
        rid = row.get("id") if isinstance(row, dict) else None
        if not isinstance(rid, str) or not ID_RE.fullmatch(rid) or rid in seen:
            fail(f"catalog restaurant {number} has a missing or repeated id")
        seen.add(rid)
        street, city = row.get("street"), row.get("city")
        out.append(
            {
                "id": rid,
                "street": street if isinstance(street, str) else "",
                "city": city if isinstance(city, str) else "",
            }
        )
    return out


def load_previous(raw: bytes) -> dict:
    data = load_json(raw, "previous results")
    if (
        not isinstance(data, dict)
        or data.get("format") != FORMAT
        or not isinstance(data.get("addresses"), list)
        or not isinstance(data.get("locations"), list)
    ):
        fail("previous results are not a geocode results file")
    return data


def rules_id() -> str:
    """Version plus a digest of this file, so any rule change voids reuse."""
    digest = hashlib.sha256(pathlib.Path(__file__).read_bytes()).hexdigest()
    return f"{RULES_VERSION}:{digest[:16]}"


def build(restaurants, index, info, as_of, *, reviews=None, previous=None, edition=None):
    """Match every distinct address and reconcile every restaurant id."""
    reviews = reviews or {}
    rules = rules_id()
    prev_by_key, prev_loc, cache = {}, {}, "none"
    if previous is not None:
        for row in previous["addresses"]:
            if isinstance(row, dict) and isinstance(row.get("key"), str):
                prev_by_key[row["key"]] = row
        for row in previous["locations"]:
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                prev_loc[row["id"]] = row.get("key")
        source = previous.get("source") if isinstance(previous.get("source"), dict) else {}
        if source.get("points_sha256") != info["points_sha256"]:
            cache = "stale_points"
        elif previous.get("rules") != rules:
            cache = "stale_rules"
        else:
            cache = "valid"

    groups: dict = {}
    for row in restaurants:
        key = address_key(row["street"], row["city"])
        group = groups.setdefault(
            key,
            {
                "key": key,
                "street": row["street"].strip(),
                "city": row["city"].strip(),
                "restaurant_ids": [],
            },
        )
        group["restaurant_ids"].append(row["id"])

    unapplied = []
    reused_count = reviewed = 0
    for key, group in groups.items():
        parsed, form = parse_address(group["street"], group["city"])
        prev = prev_by_key.get(key)
        auto = None
        if cache == "valid" and prev is not None:
            auto = reusable(prev, parsed, form, index)
        reused = auto is not None
        if reused:
            reused_count += 1
        else:
            auto = match_address(parsed, form, index, as_of)
        review = reviews.get(key)
        manual = None
        if review is not None:
            manual, why = apply_review(review, parsed, form, index)
            if manual is None:
                unapplied.append({"street": review["street"], "city": review["city"], "why": why})
        # A cached match can be for a different point than the one confirmed.
        # Check that fallback too if no review supplies a position this time.
        base = baseline(prev, cache != "valid") if prev else None
        reviewed_position = manual is not None and manual["lat"] is not None
        if base and (cache != "valid" or not reviewed_position):
            auto = moved_check(auto, base, as_of)
        if manual is not None:
            reviewed += 1
            final = {**manual, "confidence": "reviewed", "date": review["date"]}
            correction = review
        else:
            final = {name: auto[name] for name in ("status", "accuracy", "lat", "lon", "method", "confidence", "point")}
            final["date"] = auto["matched_on"]
            correction = None
        final["needs_review"] = manual is None and (
            final["status"] == "disputed"
            or (final["status"] == "exact" and final["confidence"] != "high")
        )
        # A gap must not erase a position or lift a hold. An applied review
        # with a position supplies the next baseline through its correction.
        if base and not reviewed_position:
            if auto["reason"] == "point_moved":
                base = {**base, "held": True}
            if auto["status"] != "exact" or "objectid" in base:
                group["last_position"] = base
        group.update(parsed=parsed, automatic=auto, correction=correction, reused=reused, **final)
    for key, review in reviews.items():
        if key not in groups:
            unapplied.append(
                {"street": review["street"], "city": review["city"], "why": "address_not_in_catalog"}
            )

    locations = []
    by_location = dict.fromkeys(STATUSES, 0)
    changed, added = [], []
    for row in restaurants:
        key = address_key(row["street"], row["city"])
        group = groups[key]
        moved = previous is not None and row["id"] in prev_loc and prev_loc[row["id"]] != key
        if moved:
            changed.append(row["id"])
        if previous is not None and row["id"] not in prev_loc:
            added.append(row["id"])
        by_location[group["status"]] += 1
        locations.append(
            {
                "id": row["id"],
                "street": row["street"],
                "city": row["city"],
                "key": key,
                "status": group["status"],
                "accuracy": group["accuracy"],
                "lat": group["lat"],
                "lon": group["lon"],
                "address_changed": moved,
            }
        )

    addresses = list(groups.values())
    by_address = dict.fromkeys(STATUSES, 0)
    for group in addresses:
        by_address[group["status"]] += 1
    located = by_location["exact"] + by_location["approximate"]
    summary = {
        "locations": len(locations),
        "distinct_addresses": len(addresses),
        "shared_addresses": sum(len(g["restaurant_ids"]) > 1 for g in addresses),
        "locations_by_status": by_location,
        "addresses_by_status": by_address,
        "match_rate": round(located / len(locations), 4),
        "exact_site_with_unverified_suite": sum(
            g["status"] == "exact" and g["accuracy"] == "site" and bool(g["parsed"]["suite"])
            for g in addresses
        ),
        "review_load": sum(g["needs_review"] for g in addresses),
        "exportable": sum(
            row["lat"] is not None and not groups[row["key"]]["needs_review"]
            for row in locations
        ),
        "reviews_applied": reviewed,
        "reviews_unapplied": unapplied,
        "cache": cache,
        "reused": reused_count,
        "matched_this_run": len(addresses) - reused_count,
        "changed_locations": changed,
        "new_locations": added,
        "points": {
            name: info[name]
            for name in ("features", "indexed", "duplicates", "skipped", "invalid", "counties")
        },
    }
    inferred = "extract sha256 {}, acquired {}".format(
        info["points_sha256"][:16], info["acquired_latest"] or "unknown"
    )
    source = {
        "name": SOURCE_NAME,
        "license": SOURCE_LICENSE,
        "attribution": ATTRIBUTION,
        "edition": edition or inferred,
        "edition_inferred": not edition,
        "points_sha256": info["points_sha256"],
        "acquired_earliest": info["acquired_earliest"],
        "acquired_latest": info["acquired_latest"],
        "updated_earliest": info["updated_earliest"],
        "updated_latest": info["updated_latest"],
    }
    return {
        "format": FORMAT,
        "as_of": as_of,
        "rules": rules,
        "source": source,
        "reviews_sha256": None,
        "summary": summary,
        "addresses": addresses,
        "locations": locations,
    }


def export_view(results: dict) -> dict:
    """The only fields meant for a shared catalog.

    A branch is exported only when it has a position and nothing is waiting
    for review. An exact row is always a TxGIO address point. A manual
    estimate is approximate and carries the provenance its reviewer gave.
    """
    by_key = {row["key"]: row for row in results["addresses"]}
    rows = []
    for location in results["locations"]:
        address = by_key[location["key"]]
        if address["needs_review"] or not in_region(address["lat"], address["lon"]):
            continue
        point, correction = address["point"], address["correction"]
        if address["status"] == "exact" and isinstance(point, dict):
            basis, provenance = "txgio_address_point", None
            dates = [point.get("source_updated"), point.get("source_acquired")]
        elif address["status"] == "approximate" and point is None and correction:
            basis = "manual_" + correction["accuracy"]
            provenance = {name: correction[name] for name in ("source", "benchmark")}
            dates = [None, None]
        else:
            continue
        rows.append(
            {
                "id": location["id"],
                "lat": round(address["lat"], 6),
                "lon": round(address["lon"], 6),
                "status": address["status"],
                "accuracy": address["accuracy"],
                "basis": basis,
                "provenance": provenance,
                "checked": address["date"],
                "source_updated": dates[0] if valid_day(dates[0]) else None,
                "source_acquired": dates[1] if valid_day(dates[1]) else None,
            }
        )
    source = results["source"]
    return {
        "format": EXPORT_FORMAT,
        "as_of": results["as_of"],
        "attribution": ATTRIBUTION,
        "manual_note": (
            "Rows with a manual basis are approximate. See each row's "
            "provenance for the source and benchmark."
        ),
        "source": {
            name: source[name] for name in ("name", "license", "edition", "points_sha256")
        },
        "coordinates": rows,
    }


# ------------------------------------------------------------------ run


def write_new(path, payload: bytes, where: str) -> None:
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        fail(f"{where} already exists")
    except OSError:
        fail(f"cannot write {where}")
    with os.fdopen(fd, "wb") as handle:
        handle.write(payload)


def run(catalog, points, out, as_of, *, previous=None, reviews=None, export=None, edition=None):
    """Read the inputs, match, and write new files. Returns the results."""
    if not valid_day(as_of):
        fail("as-of must be a date such as 2026-12-18")
    if edition is not None and (not edition.strip() or len(edition) > MAX_NOTE_CHARS):
        fail("edition must be a short label")
    for path, where in ((out, "output"), (export, "export")):
        if path is not None and os.path.lexists(path):
            fail(f"{where} already exists")
    if export is not None and os.path.abspath(export) == os.path.abspath(out):
        fail("export and output must differ")
    if export is not None and edition is None:
        fail("export needs a source edition")
    restaurants = load_catalog(read_bytes(catalog, MAX_CATALOG_BYTES, "catalog"))
    index, info = load_points(points)
    review_rows, review_digest = None, None
    if reviews is not None:
        raw = read_bytes(reviews, MAX_REVIEWS_BYTES, "reviews")
        review_rows = load_reviews(raw, as_of)
        review_digest = hashlib.sha256(raw).hexdigest()
    prior = None
    if previous is not None:
        prior = load_previous(read_bytes(previous, MAX_PREVIOUS_BYTES, "previous results"))
    results = build(
        restaurants,
        index,
        info,
        as_of,
        reviews=review_rows,
        previous=prior,
        edition=edition.strip() if edition else None,
    )
    results["reviews_sha256"] = review_digest
    write_new(out, dumps(results), "output")
    if export is not None:
        write_new(export, dumps(export_view(results)), "export")
    return results


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Match catalog street addresses to an offline address point extract."
    )
    parser.add_argument("--catalog", required=True, help="public snapshot, site/data.json")
    parser.add_argument("--points", required=True, help="address point extract, one feature per line")
    parser.add_argument("--out", required=True, help="new results file, never overwritten")
    parser.add_argument("--as-of", required=True, help="run date, YYYY-MM-DD")
    parser.add_argument("--previous", help="earlier results to reuse for unchanged addresses")
    parser.add_argument("--reviews", help="manual review decisions")
    parser.add_argument("--export", help="new file holding only the shareable fields")
    parser.add_argument("--edition", help="label for the source edition of the extract")
    args = parser.parse_args(argv)
    try:
        results = run(
            args.catalog,
            args.points,
            args.out,
            args.as_of,
            previous=args.previous,
            reviews=args.reviews,
            export=args.export,
            edition=args.edition,
        )
    except GeocodeError as error:
        print(f"geocode: {error}", file=sys.stderr)
        return 1
    print(json.dumps(results["summary"], ensure_ascii=False, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
