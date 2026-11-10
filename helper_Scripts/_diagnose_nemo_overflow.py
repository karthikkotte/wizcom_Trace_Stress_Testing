"""Diagnose numeric overflow in TS_Nemo INSERT vs working Gem INSERT."""
import json
import re
from pathlib import Path


def parse_insert(statement: str):
    cols = [c.strip() for c in re.search(r"\((.*?)\)\s*VALUES", statement, re.S).group(1).split(",")]
    body = re.search(r"VALUES\s*(\(.*\))\s*;?\s*$", statement, re.S).group(1)
    b = body.strip()
    if b.startswith("("):
        b = b[1:]
    if b.endswith(";"):
        b = b[:-1]
    if b.endswith(")"):
        b = b[:-1]
    vals = []
    cur = ""
    in_q = False
    for ch in b:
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
    return dict(zip(cols, vals))


def first_insert(path: Path) -> str:
    data = json.loads(path.read_text(encoding="utf-8"))

    def walk(o):
        if isinstance(o, dict):
            s = o.get("statement")
            if isinstance(s, str) and s.upper().startswith("INSERT"):
                yield s
            for v in o.values():
                yield from walk(v)
        elif isinstance(o, list):
            for v in o:
                yield from walk(v)

    return next(walk(data))


nemo = parse_insert(
    first_insert(
        Path(
            r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\tm_Execution\TS_Nemo\TS_T60_031.json"
        )
    )
)
gem = parse_insert(
    first_insert(
        Path(
            r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\tm_Execution\TS_Gem\TS_T60_021.json"
        )
    )
)

numeric_cols = [
    "id_firm",
    "id_ofc",
    "id_tran_stars",
    "id_ver_fo",
    "pr_imnt_trd_trcy",
    "ct_unt_scty_trd",
    "am_cfv",
    "rt_int_ctrt",
    "id_typ_imnt_trd",
    "rt_factor",
    "id_ver_trace",
    "id_process",
    "trade_activity_code",
    "yield_to_worst",
    "hold_trade",
    "athena_trd_id",
    "buyer_commission",
    "seller_commission",
]
print("col | Nemo | Gem")
for c in numeric_cols:
    print(f"{c}: {nemo.get(c)} | {gem.get(c)}")

print("\nFull Nemo rt_factor / trade_activity_code / id_process:")
print("rt_factor", nemo["rt_factor"])
print("trade_activity_code", nemo["trade_activity_code"])
print("id_process", nemo["id_process"])
print("id_typ_imnt_trd", nemo["id_typ_imnt_trd"])
