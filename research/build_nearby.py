"""Import only the reviewed coordinate export and its original street and city."""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
import re


LIST = Path(__file__).resolve().parents[1] / "site" / "list.js"
# A new review must identify its own eligible subset and corresponding address snapshot.
REVIEWED = {
    "coordinates.json": "cc94679dbb612caebedf6c194877a6ef853cff02f03ce4380e6a159e55f25c6b",
    "branches.csv": "713b2f44bbf996463b623f29403cbe46abd6a247d4d9d9fb724cc234c5fa0a94",
}


def read(folder, name):
    data = (folder / name).read_bytes()
    if hashlib.sha256(data).hexdigest() != REVIEWED[name]:
        raise ValueError(f"unreviewed {name}")
    return data.decode("utf-8")


def source(row):
    """Retain the source-specific fields. Shared dates and benchmarks are in geocoding.md."""
    match row["status"], row["basis"], row["accuracy"]:
        case "exact", "txgio_address_point", "site":
            return ["site", row["source_acquired"], row["source_updated"]]
        case "approximate", "manual_street_range", "street_range":
            ids = re.search(r" row (\d+) segment (\d+)$", row["provenance"]["source"])
            if ids:
                return ["street_range", *ids.groups()]
        case "approximate", "manual_approximate", "approximate":
            point = re.search(r" object (\d+) and ", row["provenance"]["source"])
            if point:
                return ["inferred_city", point[1]]
    raise ValueError("unexpected coordinate source")


def build(folder):
    export = json.loads(read(folder, "coordinates.json"))
    # The CSV also lists held branches. Never take a position from it or from a newer guide.
    addresses = {b["id"]: b for b in csv.DictReader(io.StringIO(read(folder, "branches.csv")))}
    lines = []
    for row in export["coordinates"]:
        branch = addresses.pop(row["id"])
        if branch["status"] != row["status"] or not branch["street"] or not branch["city"]:
            raise ValueError("address snapshot does not match the reviewed export")
        fields = [row["id"], branch["street"], branch["city"], row["lat"], row["lon"], *source(row)]
        lines.append("      " + json.dumps(fields, ensure_ascii=False, separators=(",", ":")) + ",")
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="folder containing the two reviewed inputs")
    parser.add_argument("--check", action="store_true", help="compare with list.js without writing it")
    args = parser.parse_args()
    script = LIST.read_text(encoding="utf-8")
    marker = "  function reviewedPoints() {\n    return [\n"
    start = script.index(marker) + len(marker)
    end = script.index("    ];\n", start)
    generated = build(args.folder)
    if args.check:
        if script[start:end] != generated:
            raise SystemExit("list.js needs a coordinate update")
    else:
        LIST.write_text(script[:start] + generated + script[end:], encoding="utf-8")


if __name__ == "__main__":
    main()
