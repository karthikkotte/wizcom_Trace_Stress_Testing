"""
Propagate market_type from first UPDATE trace_trades_athena to all such UPDATEs
when the reference value is 'P' or 'P1'.
"""
import json
import re
from pathlib import Path

ROOT = Path(
    r"D:/Wizcom/pythonPrograms/trace_StressTesting/json/Comission_Norem/NoRem_Cases-FUSION-TS"
)
DIRS = [ROOT / "Agency", ROOT / "Prin"]

MARKET_RE = re.compile(r"market_type='([^']*)'", re.IGNORECASE)


def first_reference_market_type(data: dict) -> str | None:
    for step in data.get("steps") or []:
        for action in step.get("actions") or []:
            if action.get("type") != "sql":
                continue
            stmt = action.get("statement") or ""
            if "UPDATE TRACE_TRADES_ATHENA" not in stmt.upper():
                continue
            m = MARKET_RE.search(stmt)
            if m:
                return m.group(1)
    return None


def sync_trace_updates(data: dict, target: str) -> bool:
    changed = False
    repl = f"market_type='{target}'"
    for step in data.get("steps") or []:
        for action in step.get("actions") or []:
            if action.get("type") != "sql":
                continue
            stmt = action.get("statement")
            if not isinstance(stmt, str):
                continue
            if "UPDATE TRACE_TRADES_ATHENA" not in stmt.upper():
                continue
            new_stmt = MARKET_RE.sub(repl, stmt)
            if new_stmt != stmt:
                action["statement"] = new_stmt
                changed = True
    return changed


def process_file(path: Path) -> bool:
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    ref = first_reference_market_type(data)
    if ref not in ("P", "P1"):
        return False
    if not sync_trace_updates(data, ref):
        return False
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return True


def main() -> None:
    n = 0
    for d in DIRS:
        if not d.is_dir():
            continue
        for path in sorted(d.rglob("*.json")):
            if process_file(path):
                print(path.relative_to(ROOT))
                n += 1
    print("updated", n, "files")


if __name__ == "__main__":
    main()
