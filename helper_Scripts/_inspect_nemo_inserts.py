"""Inspect INSERT VALUES differences in TS_Nemo sample file."""
import json
import re
from pathlib import Path

p = Path(r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\tm_Execution\TS_Nemo\TS_T60_021.json")
data = json.loads(p.read_text(encoding="utf-8"))


def walk(obj):
    if isinstance(obj, dict):
        s = obj.get("statement")
        if isinstance(s, str) and s.upper().startswith("INSERT"):
            yield s
        for v in obj.values():
            yield from walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk(v)


inserts = list(walk(data))
print(f"INSERT count: {len(inserts)}")
for i, s in enumerate(inserts, 1):
    # column list
    cols = s[s.find("(") + 1 : s.find(") VALUES")].split(",")
    vals_part = s.split("VALUES", 1)[1].strip()
    # crude: show id_tran_stars, stars_trade_id, id_sts_trd, id_ver_fo, tm_execution if present
    print(f"\n--- INSERT #{i} ---")
    print("table:", s.split()[2])
    print("ncol:", len(cols))
    # find quoted/unquoted key values by position for first few
    # extract stars_trade_id position = index of stars_trade_id in cols
    def get(colname):
        try:
            idx = cols.index(colname)
        except ValueError:
            return "(missing)"
        # parse values - use regex for SQL literals is hard; show slice of VALUES
        return idx

    for c in [
        "id_tran_stars",
        "stars_trade_id",
        "id_sts_trd",
        "id_ver_fo",
        "tm_execution",
        "product_indicator",
        "is_ecn",
    ]:
        print(f"  {c} col_idx={get(c)}")
    # show VALUES head
    print("VALUES head:", vals_part[:180])
    # try extract with simple split respecting quotes
    vals = []
    cur = ""
    in_q = False
    for ch in vals_part.strip().lstrip("(").rstrip(");"):
        if ch == "'":
            in_q = not in_q
            cur += ch
        elif ch == "," and not in_q:
            vals.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        vals.append(cur.strip())
    print("nvals:", len(vals))
    for c in ["id_tran_stars", "stars_trade_id", "id_sts_trd", "id_ver_fo"]:
        idx = cols.index(c)
        print(f"  {c}={vals[idx]}")
