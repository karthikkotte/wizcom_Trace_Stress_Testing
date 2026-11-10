#!/usr/bin/env python3
"""Generate TS_T60_*.json from CA_T60_*.json in tm_Execution folders."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CA_DIR = ROOT / "json" / "Business_Fields" / "tm_Execution" / "CA"
TS_DIR = ROOT / "json" / "Business_Fields" / "tm_Execution" / "TS"


def tm_from_update_step3(text: str) -> str:
    m = re.search(r"step_id\": \"3\"[\\s\\S]*?tm_execution='([^']*)'", text)
    return m.group(1) if m else "?"


def convert_ca_to_ts(text: str) -> str:
    t = text.replace("CA_T60_", "TS_T60_")
    t = t.replace("CA CORP", "TS UST-BOND/NOTE")
    t = t.replace("Corporates & Agencies", "Treasuries")
    t = t.replace("Corps_Agcys v2.1", "Treasuries v2.1")
    t = t.replace("(subprod_type=CORP)", "(subprod_type=NOTE)")
    t = t.replace("CA CORP spec", "TS Treasuries spec")
    t = t.replace("vs CA CORP spec", "vs TS Treasuries spec")
    t = t.replace("reporting_rule_ca_transacttime_format", "reporting_rule_ts_transacttime_format")
    t = t.replace("reporting_rule_ca_new_trade", "reporting_rule_ts_new_trade")
    t = t.replace("reporting_rule_ca_correction", "reporting_rule_ts_correction")
    t = t.replace("reporting_rule_ca_reversal", "reporting_rule_ts_reversal")
    t = t.replace("reporting_rule_ca_cancel", "reporting_rule_ts_cancel")
    t = re.sub(
        r"CA format YYYYMMDD-HH:MM:SS[^\"]*",
        "TS format YYYYMMDD-HH:MM:SS.ssssss.mmm per Treasuries v2.1 §2.2",
        t,
    )
    t = t.replace("CA CORP Trade", "TS Treasuries Trade")
    t = t.replace(
        "CA Treasuries (subprod_type=NOTE) per FIX_Specification_for_Corps_Agcys_v2.1 and md_Files_LLM/Tag60_TransactTime.md §2.1, §3, §4.1",
        "TS Treasuries (subprod_type=NOTE, product_indicator=UST-BOND) per FIX_Specification_for_Treasuries_v2.1 and md_Files_LLM/Tag60_TransactTime.md §2.2, §3, §4.1",
    )
    t = t.replace(" — CA CORP must truncate or reject per spec", "")
    t = t.replace("second precision only", "TS microsecond format on wire")
    t = t.replace("no fractional seconds", "TS microsecond precision")
    t = t.replace(
        "no milliseconds or microseconds (§2.1 NOTE 2).",
        "microseconds (6) and milliseconds (3) on TS inbound TCR (§2.2).",
    )
    t = t.replace("logs/CA", "logs/TS")
    t = t.replace("VALUES (1,5,", "VALUES (8,1,")
    t = t.replace("product_indicator='CORP'", "product_indicator='UST-BOND'")
    t = t.replace("subprod_type='CORP'", "subprod_type='NOTE'")
    t = t.replace('"product_indicator": "CORP"', '"product_indicator": "UST-BOND"')
    t = t.replace('"subprod_type": "CORP"', '"subprod_type": "NOTE"')
    t = t.replace("'P','ABSX','Y','P',1.0,'W'", "'P','UST-BOND','Y','P',1.0,'W'")
    t = t.replace("'cpname','Y','ABSX',4568", "'cpname','Y','NOTE',4568")
    return patch_trace_trades_updates_is_ecn(t)


def patch_trace_trades_updates_is_ecn(text: str) -> str:
    """Add is_ecn='Y' to all trace_trades_athena UPDATE statements."""
    update_re = re.compile(
        r"UPDATE trace_trades_athena SET[^\"]+ WHERE stars_trade_id=",
    )

    def repl(m: re.Match[str]) -> str:
        stmt = m.group(0)
        if "is_ecn=" in stmt:
            return stmt
        return stmt.replace(" WHERE ", ", is_ecn='Y' WHERE ", 1)

    return update_re.sub(repl, text)


def main() -> None:
    TS_DIR.mkdir(parents=True, exist_ok=True)
    ca_files = sorted(CA_DIR.glob("CA_T60_*.json"))
    if not ca_files:
        raise SystemExit(f"No CA files in {CA_DIR}")

    for ca_path in ca_files:
        num = ca_path.stem.replace("CA_T60_", "")
        ts_id = f"TS_T60_{num}"
        raw = ca_path.read_text(encoding="utf-8")
        out_text = convert_ca_to_ts(raw)
        out_path = TS_DIR / f"{ts_id}.json"
        out_path.write_text(out_text, encoding="utf-8")
        data = json.loads(out_path.read_text(encoding="utf-8"))
        assert data["testcase_id"] == ts_id
        print(f"Wrote {ts_id} tm_execution={tm_from_update_step3(out_text)!r}")

    print(f"Total: {len(list(TS_DIR.glob('TS_T60_*.json')))} files in {TS_DIR}")


if __name__ == "__main__":
    main()
