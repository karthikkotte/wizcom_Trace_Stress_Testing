#!/usr/bin/env python3
"""Add Ollama deepseek-r1:14b + llm_validate_commission after each verify_fix_tags step."""
import copy
import json
from pathlib import Path

PATH = Path(r"d:\Wizcom\pythonPrograms\trace_StressTesting\json\Ag-FUS-Sec-N-C-007.json")
TC = "Ag-FUS-Sec-N-C-007"
SPEC = "docs/comission.md"


def llm_print(step_id: str, id_ver_fo: str) -> dict:
    return {
        "type": "print",
        "message": f"LLM: Fusion CA Agency commission validation after step {step_id} (id_ver_fo={id_ver_fo}) — comission.md",
    }


def llm_action(
    *,
    checkpoint_step: str,
    id_ver_fo: str,
    phase: str,
    validation_scope: str,
    outbound_fix_tag_requirements: str,
    fix_tag_values: dict,
    notes: str,
    query_step_id: str | None = None,
    query_step_row: int | None = None,
    extra: dict | None = None,
) -> dict:
    ctx = {
        "checkpoint": f"after_step_{checkpoint_step}",
        "testcase_id": TC,
        "id_ver_fo": str(id_ver_fo),
        "phase": phase,
        "validation_scope": validation_scope,
        "reporting_rule_agency_capacity_a_commission": (
            "When id_cpcty_trd='A' (Agency) and id_typ_trd_stars='B': "
            "Tag 12 = buyer_commission (10.99); Tag 13 = 3 when Tag 12 is present. "
            "Tag 22034 must be Blank/omitted when Tag 12 is present (§2.2 comission.md)."
        ),
        "reporting_rule_zero_commission": (
            "When buyer_commission and seller_commission are 0.00 (CANC), "
            "Tags 12 and 13 must be omitted on the outbound FINRA message."
        ),
        "reporting_rule_fusion_ca_market_type": (
            "Fusion CA: market_type from athena maps to FIX Tag 22016 "
            "(e.g. S -> S1 on wire for this case)."
        ),
        "outbound_fix_tag_requirements": outbound_fix_tag_requirements,
        "fix_tag_values": fix_tag_values,
        "notes": notes,
    }
    if extra:
        ctx.update(extra)
    act = {
        "type": "llm_validate_commission",
        "model": "deepseek-r1:14b",
        "timeout": 300,
        "spec_path": SPEC,
        "fail_on_reject": False,
        "trade_context": ctx,
    }
    if query_step_id is not None:
        act["query_step_id"] = str(query_step_id)
    if query_step_row is not None:
        act["query_step_row"] = int(query_step_row)
    return act


# Per checkpoint definitions
LLM_AFTER = {
    "7": [
        llm_print("7", "1"),
        llm_action(
            checkpoint_step="7",
            id_ver_fo="1",
            phase="After step 7 verify_fix_tags (NEW, id_ver_fo=1) on trace-service.log",
            validation_scope=(
                "Fusion CA Agency NEW (TranID=1): id_cpcty_trd=A, id_typ_trd_stars=B, "
                "buyer_commission=10.99, seller_commission=20.99, market_type=S, ind_no_remuneration blank. "
                "Validate outbound Tags 12, 13, 22034, 22016 vs docs/comission.md."
            ),
            outbound_fix_tag_requirements=(
                "STRICT: Tag 12=10.99, Tag 13=3, Tag 22034 omitted/blank, Tag 22016=S1 (market_type Secondary)."
            ),
            fix_tag_values={"12": "10.99", "13": "3", "22034": "", "22016": "S1"},
            notes="Python verify used FixTradeReportID from step 6. LLM cross-checks wire against comission.md Agency rules.",
            query_step_id="6",
        ),
    ],
    "11": [
        llm_print("11", "2"),
        llm_action(
            checkpoint_step="11",
            id_ver_fo="2",
            phase="After step 11 verify_fix_tags (CORR, id_ver_fo=2) on trace-service.log",
            validation_scope=(
                "Fusion CA Agency CORR modify (TranID=2 / id_ver_fo=2): same Agency A + B commission "
                "reporting as NEW; market_type=S."
            ),
            outbound_fix_tag_requirements=(
                "STRICT: Tag 12=10.99, Tag 13=3, Tag 22034 blank, Tag 22016=S1."
            ),
            fix_tag_values={"12": "10.99", "13": "3", "22034": "", "22016": "S1"},
            notes="FixTradeReportID from step 10 SELECT.",
            query_step_id="10",
        ),
    ],
    "16": [
        llm_print("16", "3"),
        llm_action(
            checkpoint_step="16",
            id_ver_fo="3",
            phase="After step 16 verify_fix_tags leg 1/2 (CORR reversal id_ver_fo=3); row 0 from step 15",
            validation_scope=(
                "Fusion CA reversal leg 1 (TranID=3): scope by FixTradeReportID row 0; "
                "Agency A + B with buyer_commission 10.99; validate vs comission.md."
            ),
            outbound_fix_tag_requirements="STRICT: Tag 12=10.99, Tag 13=3, Tag 22034 blank, Tag 22016=S1.",
            fix_tag_values={"12": "10.99", "13": "3", "22034": "", "22016": "S1"},
            notes="Dual-leg reversal: this LLM pass is for query_step_row 0 only.",
            query_step_id="15",
            query_step_row=0,
        ),
        llm_print("16", "3"),
        llm_action(
            checkpoint_step="16",
            id_ver_fo="3",
            phase="After step 16 verify_fix_tags leg 2/2 (CORR reversal id_ver_fo=3); row 1 from step 15",
            validation_scope=(
                "Fusion CA reversal leg 2 (TranID=3): scope by FixTradeReportID row 1; "
                "same commission rules as leg 1."
            ),
            outbound_fix_tag_requirements="STRICT: Tag 12=10.99, Tag 13=3, Tag 22034 blank, Tag 22016=S1.",
            fix_tag_values={"12": "10.99", "13": "3", "22034": "", "22016": "S1"},
            notes="Dual-leg reversal: this LLM pass is for query_step_row 1 only.",
            query_step_id="15",
            query_step_row=1,
        ),
    ],
    "20": [
        llm_print("20", "4"),
        llm_action(
            checkpoint_step="20",
            id_ver_fo="4",
            phase="After step 20 verify_fix_tags (CANC, id_ver_fo=4) on trace-service.log",
            validation_scope=(
                "Fusion CA CANC (TranID=4): buyer_commission=0, seller_commission=0, market_type=S1. "
                "Tags 12, 13, 22034, 22016 must be absent/blank on wire per zero-commission rules."
            ),
            outbound_fix_tag_requirements=(
                "STRICT: Tags 12, 13, 22034, 22016 must NOT be present (empty expected_tags in Python verify)."
            ),
            fix_tag_values={"12": "", "13": "", "22034": "", "22016": ""},
            notes="Cancel leg; FixTradeReportID from step 19.",
            query_step_id="19",
        ),
    ],
}


def inject_llm_after_verify(step: dict) -> dict:
    sid = str(step.get("step_id"))
    if sid not in LLM_AFTER:
        return step
    step = copy.deepcopy(step)
    actions = list(step.get("actions") or [])
    # Skip if already has llm_validate_commission
    if any(a.get("type") == "llm_validate_commission" for a in actions):
        return step
    step["actions"] = actions + LLM_AFTER[sid]
    return step


def main() -> None:
    data = json.loads(PATH.read_text(encoding="utf-8"))
    data["ollama"] = {
        "model": "deepseek-r1:14b",
        "base_url": "http://localhost:11434",
        "timeout": 300,
    }
    data["steps"] = [inject_llm_after_verify(s) for s in data["steps"]]
    PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Updated {PATH}")


if __name__ == "__main__":
    main()
