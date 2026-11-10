#!/usr/bin/env python3
"""TS-Agency-Fusion-001: reversal dual-leg verify like Ag-FUS-Sec-N-C-007."""
import copy
import json
from pathlib import Path

PATHS = [
    Path(r"d:\Wizcom\pythonPrograms\trace_StressTesting\json\TS-Agency-Fusion-001.json"),
    Path(
        r"d:\Wizcom\pythonPrograms\trace_StressTesting\json\Comission_Norem\NoRem_Cases-FUSION-TS\TS-Agency-Fusion-001.json"
    ),
]
STARS = "TS-Agency-Fusion-001"
LOG = "/home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/logs/trace-service.log"

FETCH_STEP = {
    "step_id": "16",
    "title": "Fetch FixTradeReportID for TranID = 3",
    "actions": [
        {
            "type": "select",
            "statement": (
                f"SELECT TOP 2 FixTradeReportID FROM TRACE_DETAILS "
                f"WHERE StarsReferenceID='{STARS}' AND TranID=3 "
                f"ORDER BY PreparationDateTime DESC"
            ),
        }
    ],
}

VERIFY_BASE = {
    "type": "verify_fix_tags",
    "log_file": LOG,
    "search_text": "FIXTransformation:192",
    "required_substrings": [],
    "tags": ["12", "13", "22034", "22016"],
    "expected_tags": {
        "12": "10.99",
        "13": "3",
        "22034": "N",
        "22016": "Blank",
    },
    "sender_tag": "49",
    "sender_not_equals": "FNRA",
    "tail_lines": 5000,
    "fail_on_missing": False,
    "stars_reference_id": STARS,
    "id_ver_fo": "3",
    "use_fix_trade_report_id": True,
    "query_step_id": "16",
    "commission_expected_tags_from_athena": True,
}


def build_verify_step() -> dict:
    v0 = copy.deepcopy(VERIFY_BASE)
    v0["query_step_row"] = 0
    v1 = copy.deepcopy(VERIFY_BASE)
    v1["query_step_row"] = 1
    return {
        "step_id": "17",
        "title": "Python log verification after Reversal (id_ver_fo=3)",
        "actions": [
            {
                "type": "print",
                "message": "Python log check (leg 1/2): scope FIX by FixTradeReportID row 0 from step 16 — verify log 571 matches reference",
            },
            v0,
            {
                "type": "print",
                "message": "Python log check (leg 2/2): scope FIX by FixTradeReportID row 1 from step 16 — verify log 571 matches second reference",
            },
            v1,
            {
                "type": "print",
                "message": "LLM: commission + NoRemunerationIndicator (TS) after step 17 / CORR reversal id_ver_fo=3 (both TranID=3 legs)",
            },
            {
                "type": "llm_validate_commission",
                "model": "deepseek-r1:14b",
                "timeout": 300,
                "spec_path": "docs/comission.md",
                "fail_on_reject": False,
                "query_step_id": "16",
                "wire_llm_for_each_trace_select_row": True,
                "trade_context": {
                    "checkpoint": "after_step_17",
                    "testcase_id": STARS,
                    "id_ver_fo": "3",
                    "phase": "After step 17 dual verify_fix_tags (CORR reversal id_ver_fo=3); FixTradeReportID rows 0/1 from step 16 (TranID=3).",
                    "validation_scope": "TS outbound FINRA (TranID=3 / id_ver_fo=3): Tag 54; Tag 22034=N. With id_cpcty_trd=A and id_typ_trd_stars=S, expect Tag 12 from buyer_commission and Tag 13=3 on each leg. Tag 22016 absent (TS). Scope each leg by FixTradeReportID (571) via query_step_row 0 and 1.",
                    "reporting_rule_agency_capacity_a_commission": "When id_cpcty_trd='A' and id_typ_trd_stars='S': Tag 12 from buyer_commission; Tag 13=3 when Tag 12 is reported.",
                    "reporting_rule_ts_no_22016": "Treasury (TS) has no market_type — FIX Tag 22016 must not appear.",
                    "outbound_fix_tag_requirements": "STRICT: Tag 22034=N; Tags 12 and 13 on wire when Agency A reports commission; Tag 22016 must NOT be present.",
                    "fix_tag_values": {
                        "54": "1",
                        "22034": "N",
                        "12": "10.99",
                        "13": "3",
                    },
                    "notes": "Dual-leg reversal verify matches Ag-FUS-Sec-N-C-007 pattern: one SELECT TOP 2 FixTradeReportID, two verify_fix_tags with query_step_id 16 and query_step_row 0/1.",
                },
            },
        ],
    }


def process(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    steps = data["steps"]
    by_id = {str(s["step_id"]): s for s in steps}

    # Remove old steps 18-21 (extra TranID=3 leg fetches/verifies)
    steps = [s for s in steps if str(s.get("step_id")) not in ("18", "19", "20", "21")]

    # Replace 16 and 17
    out = []
    for s in steps:
        sid = str(s.get("step_id"))
        if sid == "16":
            out.append(copy.deepcopy(FETCH_STEP))
        elif sid == "17":
            out.append(build_verify_step())
        else:
            ns = copy.deepcopy(s)
            ns.pop("execution_order", None)
            out.append(ns)

    # Renumber 22+ -> 18+
    renum = []
    for i, s in enumerate(out, start=1):
        s = copy.deepcopy(s)
        s["step_id"] = str(i)
        renum.append(s)

    data["steps"] = renum
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Updated {path} -> {len(renum)} steps")


def main() -> None:
    for p in PATHS:
        if p.exists():
            process(p)


if __name__ == "__main__":
    main()
