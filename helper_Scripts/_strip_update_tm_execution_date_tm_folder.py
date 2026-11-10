#!/usr/bin/env python3
"""Strip YYYYMMDD- prefix from tm_execution in UPDATE SQL statements only."""
import json
import re
from pathlib import Path

TM_DIR = Path(__file__).resolve().parents[1] / "json" / "Business_Fields" / "tm_Execution"
TM_EXEC_IN_UPDATE = re.compile(
    r"(tm_execution=')(\d{8})-([^']+)(')",
)


def strip_update_tm_execution(statement: str) -> str:
    if not statement.strip().upper().startswith("UPDATE"):
        return statement
    return TM_EXEC_IN_UPDATE.sub(r"\1\3\4", statement)


def patch_file(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    changed = False

    def walk(obj):
        nonlocal changed
        if isinstance(obj, dict):
            if obj.get("type") == "sql" and isinstance(obj.get("statement"), str):
                stmt = obj["statement"]
                new_stmt = strip_update_tm_execution(stmt)
                if new_stmt != stmt:
                    obj["statement"] = new_stmt
                    changed = True
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    walk(data)
    if changed:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return changed


def main() -> None:
    files = sorted({p.resolve() for p in TM_DIR.rglob("*.json")})
    n = sum(patch_file(p) for p in files)
    print(f"Patched UPDATE tm_execution in {n}/{len(files)} files under {TM_DIR}")


if __name__ == "__main__":
    main()
