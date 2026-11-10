import json
import re
from pathlib import Path

ROOT = Path("json/Comission_Norem/NoRem_Cases-FUSION-TS")


def market_types_in_trace_updates(data):
    out = []
    for step in data.get("steps") or []:
        for action in step.get("actions") or []:
            if action.get("type") != "sql":
                continue
            stmt = action.get("statement") or ""
            if "UPDATE TRACE_TRADES_ATHENA" not in stmt.upper():
                continue
            for m in re.finditer(r"market_type='([^']*)'", stmt, re.IGNORECASE):
                out.append(m.group(1))
    return out


def main():
    for folder in ["Agency", "Prin"]:
        d = ROOT / folder
        for p in sorted(d.rglob("*.json")):
            data = json.loads(p.read_text(encoding="utf-8"))
            vals = market_types_in_trace_updates(data)
            if len(set(vals)) > 1:
                print(p.relative_to(ROOT), set(vals), vals)


if __name__ == "__main__":
    main()
