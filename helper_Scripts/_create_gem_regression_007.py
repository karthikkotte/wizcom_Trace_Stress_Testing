"""Create Gem_Regression_007 from 005 with NEW=ACK, CORR1/CORR2=SENT."""
from __future__ import annotations

import json
from pathlib import Path

SRC = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM\Gem_Regression_005.json"
)
DST = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM\Gem_Regression_007.json"
)

data = json.loads(SRC.read_text(encoding="utf-8"))
text = json.dumps(data)
text = text.replace("Gem_Regression_005", "Gem_Regression_007")
data = json.loads(text)

data["testcase_id"] = "Gem_Regression_007"
data["description"] = (
    "NEW → TEACK (ACK); CORR-1 → RT/SENT; CORR-2 → RT/SENT; "
    "OrderCapacity-P ; CPID=C ; product_indicator=ABS ; subprod_type=ABS ; "
    "market_type=P1 ; NoRemunerationIndicator=N"
)

# Map step titles / expected asserts
for step in data["steps"]:
    title = step.get("title") or ""
    actions = step.get("actions") or []

    if title == "Validate NEW → RT":
        step["title"] = "Validate NEW → TEACK (ACK)"
        for a in actions:
            if a.get("type") == "assert" and a.get("column") == "trace_status":
                a["expected"] = "TEACK"
            if a.get("print"):
                a["print"] = "\n\nStep 4: Validating TEACK (ACK)..."

    elif title == "Validate TRACE_DETAILS" and any(
        a.get("column") == "TradeStatus" for a in actions if a.get("type") == "assert"
    ):
        for a in actions:
            if a.get("type") == "assert" and a.get("column") == "TradeStatus":
                a["expected"] = "T"  # ACK TradeStatus

    elif title == "Validate CORR → RT":
        step["title"] = "Validate CORR-1 → SENT"
        for a in actions:
            if a.get("type") == "assert" and a.get("column") == "trace_status":
                a["expected"] = "RT"
            if a.get("print"):
                a["print"] = "\n\nStep 8: Validating CORR-1 SENT (RT)..."

    elif title == "Validate TRACE_DETAILS After CORR":
        step["title"] = "Validate TRACE_DETAILS After CORR-1 (SENT)"
        for a in actions:
            if a.get("type") == "assert" and a.get("column") == "TradeStatus":
                a["expected"] = "S"  # Sent
            if a.get("print"):
                a["print"] = "\n\nStep 9: Validating TRACE_DETAILS after CORR-1 SENT..."

    elif title == "Validate CORR → RT (2nd)":
        step["title"] = "Validate CORR-2 → SENT"
        for a in actions:
            if a.get("type") == "assert" and a.get("column") == "trace_status":
                a["expected"] = "RT"
            if a.get("print"):
                a["print"] = "\n\nStep 8: Validating CORR-2 SENT (RT)..."

    elif title == "Validate TRACE_DETAILS After CORR (2nd)":
        step["title"] = "Validate TRACE_DETAILS After CORR-2 (SENT)"
        for a in actions:
            if a.get("type") == "assert" and a.get("column") == "TradeStatus":
                a["expected"] = "S"  # Sent
            if a.get("print"):
                a["print"] = "\n\nStep 9: Validating TRACE_DETAILS after CORR-2 SENT..."

    elif title == "Insert CORR Trade":
        step["title"] = "Insert CORR-1 Trade"
    elif title == "Trigger CORR Processing":
        step["title"] = "Trigger CORR-1 Processing"
    elif title == "Insert CORR Trade (2nd Modify)":
        step["title"] = "Insert CORR-2 Trade"
    elif title == "Trigger CORR Processing (2nd)":
        step["title"] = "Trigger CORR-2 Processing"

# Use ACK simulator config (same as Gem_Regression_001) so NEW can TEACK
for step in data["steps"]:
    for a in step.get("actions") or []:
        cmd = a.get("linux_command") or ""
        if "quickfixj-server-secondary.cfg_Delay" in cmd:
            a["linux_command"] = cmd.replace(
                "quickfixj-server-secondary.cfg_Delay",
                "quickfixj-server-secondary.cfg_20260727",
            )

# Renumber steps just in case
for i, s in enumerate(data["steps"], start=1):
    s["step_id"] = str(i)

DST.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

# verify
v = json.loads(DST.read_text(encoding="utf-8"))
print(f"Wrote {DST.name}: steps={len(v['steps'])} id={v['testcase_id']}")
for s in v["steps"]:
    t = (s.get("title") or "").encode("ascii", "replace").decode("ascii")
    exps = [
        f"{a.get('column')}={a.get('expected')}"
        for a in (s.get("actions") or [])
        if a.get("type") == "assert"
    ]
    extra = f"  [{', '.join(exps)}]" if exps else ""
    print(f"  {s['step_id']:>2}: {t[:60]}{extra}")
