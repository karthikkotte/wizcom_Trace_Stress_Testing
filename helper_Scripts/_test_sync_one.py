import json
import re
from pathlib import Path

p = Path(
    "json/Comission_Norem/NoRem_Cases-FUSION-TS/Agency/Ag-FUS-Sec-N-T-014.json"
)
data = json.loads(p.read_text(encoding="utf-8"))
MARKET_RE = re.compile(r"market_type='([^']*)'", re.IGNORECASE)
for step in data.get("steps") or []:
    for action in step.get("actions") or []:
        if action.get("type") != "sql":
            continue
        stmt = action.get("statement") or ""
        if "UPDATE trace_trades_athena" not in stmt.upper():
            continue
        print("found update, snip:", stmt[40:120])
        m = MARKET_RE.search(stmt)
        print("match", m)
        if m:
            print("group1 repr", repr(m.group(1)))
        break
    else:
        continue
    break
