"""Rename HouseKeeping OnBehalfOf JSONs: AE-NN -> HouseKeeping-NN and update IDs."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "OnBehalfOf"
MARKETS = ("CA", "SP", "TS")
PAT = re.compile(r"^(CA|SP|TS)_OnBehalfOf_AE-(\d{2})\.json$", re.IGNORECASE)


def new_id(market: str, num: str) -> str:
    return f"{market.upper()}_OnBehalfOf_HouseKeeping-{num}"


def main() -> None:
    renamed = 0
    for market in MARKETS:
        folder = ROOT / market / "HouseKeeping"
        if not folder.is_dir():
            print(f"skip missing {folder}")
            continue
        for old_path in sorted(folder.glob(f"{market}_OnBehalfOf_AE-*.json")):
            m = PAT.match(old_path.name)
            if not m:
                continue
            mkt, num = m.group(1).upper(), m.group(2)
            old_tc = f"{mkt}_OnBehalfOf_AE-{num}"
            new_tc = new_id(mkt, num)
            new_path = folder / f"{new_tc}.json"
            text = old_path.read_text(encoding="utf-8")
            if old_tc in text:
                text = text.replace(old_tc, new_tc)
            data = json.loads(text)
            data["testcase_id"] = new_tc
            new_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            if new_path.resolve() != old_path.resolve():
                old_path.unlink()
            print(f"{old_path.name} -> {new_path.name}")
            renamed += 1
    print(f"Done: {renamed} files")


if __name__ == "__main__":
    main()
