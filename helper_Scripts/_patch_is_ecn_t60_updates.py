#!/usr/bin/env python3
"""Add is_ecn='Y' to trace_trades_athena UPDATE statements in T60 JSON files."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRS = [
    ROOT / "json" / "Business_Fields" / "tm_Execution" / "TS",
    ROOT / "json" / "Business_Fields" / "tm_Execution" / "CA",
]

UPDATE_RE = re.compile(
    r"UPDATE trace_trades_athena SET[^\"]+ WHERE stars_trade_id=",
)


def patch_updates(text: str) -> str:
    def repl(m: re.Match[str]) -> str:
        stmt = m.group(0)
        if "is_ecn=" in stmt:
            return stmt
        return stmt.replace(" WHERE ", ", is_ecn='Y' WHERE ", 1)

    return UPDATE_RE.sub(repl, text)


def main() -> None:
    for folder in DIRS:
        if not folder.is_dir():
            print("skip missing", folder)
            continue
        for path in sorted(folder.glob("*_T60_*.json")):
            before = path.read_text(encoding="utf-8")
            after = patch_updates(before)
            if after != before:
                path.write_text(after, encoding="utf-8")
            json.loads(path.read_text(encoding="utf-8"))
            added = after.count("is_ecn='Y'") - before.count("is_ecn='Y'")
            print(f"{path.name}: +{added} is_ecn in UPDATEs")


if __name__ == "__main__":
    main()
