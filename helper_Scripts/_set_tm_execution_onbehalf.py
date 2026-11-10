"""Set tm_execution='14:30:45' in all OnBehalfOf CA/SP/TS JSON files."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "OnBehalfOf"
TARGET = "14:30:45"
PATTERN = re.compile(r"tm_execution='[^']*'")


def main() -> None:
    changed = 0
    for market in ("CA", "SP", "TS"):
        for path in sorted((ROOT / market).glob("*.json")):
            text = path.read_text(encoding="utf-8")
            new_text, n = PATTERN.subn(f"tm_execution='{TARGET}'", text)
            if n:
                path.write_text(new_text, encoding="utf-8")
                print(f"{path.name}: {n} replacement(s)")
                changed += n
    print(f"done: {changed} total replacement(s)")


if __name__ == "__main__":
    main()
