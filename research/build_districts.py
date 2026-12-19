"""Copy the reviewed district labels and address guards into the existing list script."""
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
LIST = HERE.parent / "site" / "list.js"


def main():
    districts = json.loads((HERE / "districts.json").read_text(encoding="utf-8"))["districts"]
    rows = []
    for district in districts:
        label = {key: district[key] for key in ("id", "name", "city")}
        rows.append("    " + json.dumps(label, ensure_ascii=False)[:-1] + ', "branches": [')
        for branch in district["branches"]:
            pair = [branch["id"], branch["street"]]
            rows.append("      " + json.dumps(pair, ensure_ascii=False) + ",")
        rows.append("    ]},")

    script = LIST.read_text(encoding="utf-8")
    marker = "  const districts = [\n"
    start = script.index(marker) + len(marker)
    end = script.index("  ];\n", start)
    LIST.write_text(script[:start] + "\n".join(rows) + "\n" + script[end:], encoding="utf-8")


if __name__ == "__main__":
    main()
