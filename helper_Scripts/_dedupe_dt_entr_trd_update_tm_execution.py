#!/usr/bin/env python3
"""Remove duplicate dt_entr_trd assignments in UPDATE SQL statements (tm_Execution JSON)."""
import json
import re
from pathlib import Path

TM_DIR = Path(__file__).resolve().parents[1] / "json" / "Business_Fields" / "tm_Execution"

# dt_entr_trd='...',dt_entr_trd='...' -> keep first only
DUP_DT_ENTR_TRD = re.compile(r"(dt_entr_trd='[^']*'),\s*dt_entr_trd='[^']*'")


def dedupe_update_statement(statement: str) -> str:
    if not statement.strip().upper().startswith("UPDATE"):
        return statement
    prev = None
    cur = statement
    while prev != cur:
        prev = cur
        cur = DUP_DT_ENTR_TRD.sub(r"\1", cur)
    return cur


def patch_file(path: Path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    n = 0

    def walk(obj):
        nonlocal n
        if isinstance(obj, dict):
            if obj.get("type") == "sql" and isinstance(obj.get("statement"), str):
                stmt = obj["statement"]
                new_stmt = dedupe_update_statement(stmt)
                if new_stmt != stmt:
                    obj["statement"] = new_stmt
                    n += 1
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(data)
    if n:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return n


def main() -> None:
    files = sorted({p.resolve() for p in TM_DIR.rglob("*.json")})
    total = sum(patch_file(p) for p in files)
    print(f"Deduped dt_entr_trd in {total} UPDATE statements across {len(files)} files")


if __name__ == "__main__":
    main()
