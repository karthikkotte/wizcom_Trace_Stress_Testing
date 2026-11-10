#!/usr/bin/env python3
"""Fix corrupted TranID=2 fetch SQL (stars_id was wrongly set to steps list)."""
import json
import re
import sys
from pathlib import Path

root = Path(r"d:\Wizcom\pythonPrograms\trace_StressTesting\json")
FETCH_TRAN2_TITLE = "Fetch FixTradeReportID for TranID = 2"
CORRUPT_MARK = "StarsReferenceID='[{"


def stars_id_from_step6(steps: list) -> str | None:
    for s in steps:
        if str(s.get("step_id")) == "6" and "TranID" in (s.get("title") or ""):
            for a in s.get("actions") or []:
                stmt = a.get("statement") or ""
                m = re.search(r"StarsReferenceID\s*=\s*'([^']+)'", stmt, re.I)
                if m:
                    return m.group(1)
    return None


def correct_statement(stars_id: str) -> str:
    return (
        f"SELECT TOP 1 FixTradeReportID FROM TRACE_DETAILS "
        f"WHERE StarsReferenceID='{stars_id}' AND TranID=2 "
        f"ORDER BY PreparationDateTime DESC"
    )


def repair_file(path: Path) -> bool:
    raw = path.read_text(encoding="utf-8")
    if CORRUPT_MARK not in raw:
        return False
    data = json.loads(raw)
    steps = data.get("steps") or []
    stars_id = data.get("testcase_id") or path.stem
    sid6 = stars_id_from_step6(steps)
    if sid6:
        stars_id = sid6
    fixed = False
    for s in steps:
        if s.get("title") != FETCH_TRAN2_TITLE:
            continue
        for a in s.get("actions") or []:
            stmt = a.get("statement") or ""
            if CORRUPT_MARK in stmt or "TranID=2" not in stmt.replace(" ", ""):
                a["statement"] = correct_statement(stars_id)
                fixed = True
    if not fixed:
        return False
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def main() -> None:
    n = 0
    for p in root.rglob("*.json"):
        try:
            if repair_file(p):
                n += 1
        except (json.JSONDecodeError, OSError) as e:
            print(f"{p}: {e}", file=sys.stderr)
    print(f"Repaired: {n}")


if __name__ == "__main__":
    main()
