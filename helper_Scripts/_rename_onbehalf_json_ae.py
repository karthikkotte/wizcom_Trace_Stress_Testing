"""Rename OnBehalfOf JSONs: {MKT}_T60_{NNN} -> {MKT}_AE-{NN} and update IDs inside."""
from __future__ import annotations

import json
import re
from pathlib import Path

OBO_ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "OnBehalfOf"
MARKETS = ("CA", "TS", "SP")
PAT = re.compile(r"^(CA|TS|SP)_T60_(\d+)\.json$", re.IGNORECASE)


def ae_suffix(num: int) -> str:
    return f"AE-{num:02d}"


def main() -> None:
    renamed = 0
    for market in MARKETS:
        folder = OBO_ROOT / market
        if not folder.is_dir():
            continue
        for old_path in sorted(folder.glob(f"{market}_T60_*.json")):
            m = PAT.match(old_path.name)
            if not m:
                print(f"skip {old_path.name}")
                continue
            num = int(m.group(2))
            new_id = f"{market}_{ae_suffix(num)}"
            new_path = folder / f"{new_id}.json"
            old_id = f"{market}_T60_{num:03d}"

            text = old_path.read_text(encoding="utf-8")
            text = text.replace(old_id, new_id)
            data = json.loads(text)
            data["testcase_id"] = new_id
            new_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            if new_path.resolve() != old_path.resolve():
                old_path.unlink()
            print(f"{old_path.name} -> {new_path.name}")
            renamed += 1
    print(f"Done: {renamed} files")


if __name__ == "__main__":
    main()
