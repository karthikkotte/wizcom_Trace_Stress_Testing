"""Set is_ecn='N' in UPDATE statements for OnBehalfOf HouseKeeping JSONs."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "OnBehalfOf"
MARKETS = ("CA", "SP", "TS")


def patch_updates(data: dict) -> int:
    changed = 0
    for step in data.get("steps") or []:
        for action in step.get("actions") or []:
            stmt = action.get("statement")
            if not isinstance(stmt, str):
                continue
            if "UPDATE" not in stmt.upper() or "is_ecn='Y'" not in stmt:
                continue
            action["statement"] = stmt.replace("is_ecn='Y'", "is_ecn='N'")
            changed += 1
    return changed


def main() -> None:
    total_files = 0
    total_updates = 0
    for market in MARKETS:
        folder = ROOT / market / "HouseKeeping"
        for path in sorted(folder.glob(f"{market}_OnBehalfOf_HouseKeeping-*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            n = patch_updates(data)
            if n:
                path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
                print(f"{path.name}: {n} UPDATE(s)")
                total_files += 1
                total_updates += n
    print(f"Done: {total_updates} UPDATE(s) in {total_files} files")


if __name__ == "__main__":
    main()
