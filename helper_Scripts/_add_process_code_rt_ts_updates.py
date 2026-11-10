"""Add process_code='RT' to UPDATE trace_trades_athena in TS tm_Execution JSONs."""
import json
from pathlib import Path

TS_DIR = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "tm_Execution" / "TS"
OLD = "is_ecn='Y' WHERE"
NEW = "is_ecn='Y', process_code='RT' WHERE"


def main() -> None:
    seen: set[Path] = set()
    files = updates = 0
    for p in sorted(TS_DIR.glob("TS_T60_*.json")):
        key = p.resolve()
        if key in seen:
            continue
        seen.add(key)
        data = json.loads(p.read_text(encoding="utf-8"))
        changed = 0
        for step in data.get("steps") or []:
            for action in step.get("actions") or []:
                stmt = action.get("statement")
                if not isinstance(stmt, str):
                    continue
                if "UPDATE TRACE_TRADES_ATHENA" not in stmt.upper():
                    continue
                if "process_code='RT'" in stmt:
                    continue
                if OLD not in stmt:
                    continue
                action["statement"] = stmt.replace(OLD, NEW)
                changed += 1
        if changed:
            p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            files += 1
            updates += changed
            print(f"{p.name}: {changed} UPDATE(s)")
    print(f"Done: {files} files, {updates} UPDATE statements")


if __name__ == "__main__":
    main()
