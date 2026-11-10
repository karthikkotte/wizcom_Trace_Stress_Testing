"""Add tag60 ET->UTC flags and UTC expected values to tm_Execution JSON testcases."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HELPER_DIR = Path(__file__).resolve().parent
ROOT = HELPER_DIR.parent
TM_DIR = ROOT / "json" / "Business_Fields" / "tm_Execution"
sys.path.insert(0, str(HELPER_DIR))

from tag60_transacttime_verify import (  # noqa: E402
    DEFAULT_TRADE_DATE,
    TM_EXEC_BY_NUM,
    compute_tag60_utc_from_et,
    enrich_trade_context_tag60_utc,
    product_from_path_or_id,
    tm_execution_for_file_stem,
)

TRADE_DATE = DEFAULT_TRADE_DATE


def _tm_from_stem(stem: str) -> str:
    return TM_EXEC_BY_NUM.get(
        (m.group(1) if (m := re.search(r"_T60_(\d{3})$", stem)) else ""),
        tm_execution_for_file_stem(stem),
    )


def _patch_verify_action(action: dict, product: str, tm_et: str) -> bool:
    if action.get("type") != "verify_fix_tags":
        return False
    utc = compute_tag60_utc_from_et(TRADE_DATE, tm_et, product)
    action["tag60_only"] = True
    action["tag60_et_to_utc"] = True
    action["tag60_product"] = product
    action["trade_date"] = TRADE_DATE
    action["tm_execution"] = tm_et
    action["relax_tag13_when_no_commission"] = False
    et = action.setdefault("expected_tags", {})
    if not isinstance(et, dict):
        et = {}
        action["expected_tags"] = et
    et["60"] = utc
    tags = action.get("tags")
    if not tags or tags == ["60"]:
        action["tags"] = ["60"]
    return True


def _patch_llm_action(action: dict, product: str, tm_et: str) -> bool:
    if action.get("type") != "llm_validate_transacttime":
        return False
    tc = action.setdefault("trade_context", {})
    if not isinstance(tc, dict):
        tc = {}
        action["trade_context"] = tc
    tc["tm_execution"] = tm_et
    tc["trade_date"] = TRADE_DATE
    tc["tag60_product"] = product
    enriched = enrich_trade_context_tag60_utc(tc)
    action["trade_context"] = enriched
    utc = enriched.get("tag60_expected_utc", "")
    prod_label = {"CA": "CA", "SP": "SP", "TS": "TS"}[product]
    enriched["reporting_rule_ca_transacttime_format"] = (
        f"{prod_label} outbound Tag 60 UTC format per §2 "
        f"({'YYYYMMDD-HH:MM:SS.ssssss.mmm' if product == 'TS' else 'YYYYMMDD-HH:MM:SS'})."
    )
    enriched["reporting_rule_ca_new_trade"] = (
        "Trade Entry: Tag 60 = Execution Time in UTC/GMT on the wire (§4.1); "
        f"DB tm_execution is ET {TRADE_DATE} {tm_et or '(empty)'}."
    )
    enriched["notes"] = (
        "Validate tm_execution (ET) converts to FIX Tag 60 UTC per Tag60_TransactTime.md §4.1a. "
        "No commission or NoRemunerationIndicator checks."
    )
    enriched["outbound_fix_tag_requirements"] = (
        f"STRICT: Tag 60 must be UTC {utc!r}. Tag 22007 must NOT appear."
    )
    return True


def patch_file(path: Path) -> tuple[int, int]:
    stem = path.stem
    product = product_from_path_or_id(stem)
    tm_et = _tm_from_stem(stem)
    data = json.loads(path.read_text(encoding="utf-8"))
    v_count = 0
    l_count = 0
    for step in data.get("steps") or []:
        for action in step.get("actions") or []:
            if _patch_verify_action(action, product, tm_et):
                v_count += 1
            if _patch_llm_action(action, product, tm_et):
                l_count += 1
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return v_count, l_count


def main() -> None:
    files = sorted(
        p
        for p in TM_DIR.rglob("*.json")
        if re.search(r"_T60_\d{3}\.json$", p.name, re.I)
    )
    total_v = total_l = 0
    for p in files:
        v, l = patch_file(p)
        total_v += v
        total_l += l
        print(f"{p.relative_to(ROOT)}: verify={v} llm={l} tm={_tm_from_stem(p.stem)!r}")
    print(f"Done: {len(files)} files, verify_actions={total_v}, llm_actions={total_l}")


if __name__ == "__main__":
    main()
