#!/usr/bin/env python3
"""Add TRACE_DETAILS select + FIX wire verify as last step(s) on all SP_DR_TC_*.json."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

BASE = Path(__file__).resolve().parent
LOG = (
    "/home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/"
    "trace_gateway_NativeFix/logs/trace-service.log"
)

SELECT_SQL = (
    "SELECT TranID,TradeType,MessageType,TradeStatus,FixTradeReportID, "
    "Note21 as 'SubProductType',BSIndicator, CUSIP, Symbol, Quantity, Price, "
    "PriceType, PriceOverride, CPID, RPID, ReportingPartyCapacity, FixRPGiveUpFirmID,"
    "CONVERT(varchar(10), TradeExecutionDateTime, 23) AS TradeDate, ExecutionTime, "
    "SUBSTRING(SettlementDate,5,4)+'-'+SUBSTRING(SettlementDate,1,2)+'-'+SUBSTRING(SettlementDate,3,2) "
    "AS SettlementDate, AsOf, "
    "CASE WHEN CONVERT(date, SUBSTRING(SettlementDate,5,4)+SUBSTRING(SettlementDate,1,2)"
    "+SUBSTRING(SettlementDate,3,2), 112) = DATEADD(day, 1, CONVERT(date, TradeExecutionDateTime)) "
    "THEN 'Y' ELSE 'N' END AS SettlementIsTradeDatePlus1, "
    "SellerCommission, BuyerCommission, NoRemunerationIndicator, ATSExecutionMPID, "
    "SpecialPriceIndicator, SpecialPriceMemo,TradeModifier2, TradeModifier4,Factor, "
    "SpecialProcessingFlag, TradeStatus, ControlNumber, ProductIndicator,RequestDateTime "
    "FROM TRACE_DETAILS WHERE StarsReferenceID='{tid}' AND TranID={tran}"
)


def _unquote(v: str | None) -> str | None:
    if v is None:
        return None
    s = v.strip()
    if s.lower() in ("null",):
        return None
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1]
    return s


def parse_update_fields(upd: str) -> dict[str, str | None]:
    fields: dict[str, str | None] = {}
    for m in re.finditer(r"(\w+)=('(?:[^']*)'|null|NULL|[0-9.]+)", upd):
        fields[m.group(1)] = _unquote(m.group(2))
    return fields


def last_trigger_update(steps: list) -> str | None:
    upd = None
    for s in steps:
        for a in s.get("actions") or []:
            st = a.get("statement") or ""
            if isinstance(st, str) and st.upper().startswith("UPDATE TRACE_TRADES"):
                upd = st
    return upd


def stars_and_ver_from_last_validate(steps: list) -> tuple[str, int]:
    """Parse stars_trade_id and id_ver_fo from the last RT/CANCACK validate select."""
    tid = None
    ver = 1
    for s in reversed(steps):
        for a in s.get("actions") or []:
            st = a.get("statement") or ""
            if not isinstance(st, str):
                continue
            m = re.search(
                r"stars_trade_id='([^']+)'\s+AND\s+id_ver_fo=(\d+)",
                st,
                flags=re.I,
            )
            if m:
                return m.group(1), int(m.group(2))
    # fallback: testcase file name handled by caller
    return tid or "", ver


def none_str(v: str | None) -> str:
    if v is None or v == "":
        return "None"
    return v


def trade_date_from_dt(dt_entr: str | None) -> str | None:
    if not dt_entr:
        return None
    return dt_entr[:10]


def settle_plus1(dt_entr: str | None, dt_sett: str | None) -> str | None:
    if not dt_entr or not dt_sett:
        return None
    try:
        t = datetime.strptime(dt_entr[:10], "%Y-%m-%d").date()
        s = datetime.strptime(dt_sett[:10], "%Y-%m-%d").date()
        return "Y" if s == t + timedelta(days=1) else "N"
    except ValueError:
        return None


def build_asserts(fields: dict[str, str | None], *, trade_status: str) -> list[dict]:
    asserts: list[dict] = []

    def add(col: str, exp: str | None) -> None:
        if exp is None:
            return
        asserts.append({"type": "assert", "column": col, "expected": exp})

    add("BSIndicator", fields.get("id_typ_trd_stars"))
    add("CUSIP", fields.get("id_scty_jpm"))
    add("Symbol", fields.get("security_symbol"))
    qty = fields.get("ct_unt_scty_trd")
    if qty is not None:
        add("Quantity", qty)
    price = fields.get("pr_imnt_trd_trcy")
    if price is not None:
        add("Price", price)
    add("CPID", fields.get("id_cpty_mpid"))
    add("RPID", fields.get("id_jpm_mpid") or "JPMD")
    add("ReportingPartyCapacity", fields.get("id_cpcty_trd"))
    add("ProductIndicator", fields.get("product_indicator"))
    add("SubProductType", fields.get("subprod_type"))
    add("TradeStatus", trade_status)
    add("SpecialPriceMemo", none_str(fields.get("special_price_memo")))
    add("TradeModifier4", none_str(fields.get("id_spec_trade")))
    add("SpecialProcessingFlag", none_str(fields.get("spl_proc_flag")))
    add("Factor", none_str(fields.get("rt_factor")))
    # ABS Trade Modifier 2 (P/S market) is driven by special_price_ind / market_type → TradeModifier2.
    # SpecialPriceIndicator is a separate TRACE_DETAILS column (usually blank for DR ABS P/S cases).
    spi = fields.get("special_price_ind")
    mt = fields.get("market_type")
    if spi in ("P", "S"):
        add("TradeModifier2", spi)
        add("SpecialPriceIndicator", "None")
    elif mt in ("P", "S"):
        add("TradeModifier2", mt)
        add("SpecialPriceIndicator", none_str(spi))
    else:
        add("TradeModifier2", "None")
        add("SpecialPriceIndicator", none_str(spi))
    norem = fields.get("ind_no_remuneration")
    add("NoRemunerationIndicator", none_str(norem if norem not in (None, "") else None))
    buy = fields.get("buyer_commission")
    sell = fields.get("seller_commission")
    if buy is not None:
        add("BuyerCommission", buy)
    if sell is not None:
        add("SellerCommission", sell)
    td = trade_date_from_dt(fields.get("dt_entr_trd"))
    if td:
        add("TradeDate", td)
    sip1 = settle_plus1(fields.get("dt_entr_trd"), fields.get("dt_sett_ctrt"))
    if sip1:
        add("SettlementIsTradeDatePlus1", sip1)
    pt = fields.get("price_type")
    if pt:
        add("PriceType", pt)
    return asserts


def make_last_steps(
    *,
    fetch_step_id: str,
    verify_step_id: str,
    tid: str,
    tran: int,
    fields: dict[str, str | None],
    trade_status: str,
) -> list[dict]:
    select_stmt = SELECT_SQL.format(tid=tid, tran=tran)
    actions_fetch = [
        {"type": "sleep", "seconds": 10},
        {
            "print": (
                f"\n\nStep {fetch_step_id}: TRACE_DETAILS full row "
                f"(StarsReferenceID={tid}, TranID={tran})..."
            )
        },
        {"type": "select", "statement": select_stmt},
    ]
    actions_fetch.extend(build_asserts(fields, trade_status=trade_status))
    actions_fetch.append({"type": "sleep", "seconds": 2})

    fetch_step = {
        "step_id": fetch_step_id,
        "title": f"Fetch TRACE_DETAILS + assert columns (TranID={tran})",
        "actions": actions_fetch,
    }
    verify_step = {
        "step_id": verify_step_id,
        "title": "Python FIX log verification (FixTradeReportID / tag 571)",
        "actions": [
            {
                "type": "print",
                "message": (
                    f"Python log check: scope outbound FIX by FixTradeReportID from step "
                    f"{fetch_step_id} (FIX tag 571), compare TRACE_DETAILS columns to wire tags"
                ),
            },
            {
                "type": "verify_fix_tags",
                "log_file": LOG,
                "search_text": "FIXTransformation:192",
                "required_substrings": [],
                "tags": [
                    "12",
                    "13",
                    "22",
                    "31",
                    "32",
                    "44",
                    "48",
                    "54",
                    "55",
                    "228",
                    "423",
                    "528",
                    "571",
                    "9854",
                    "22002",
                    "22004",
                    "22005",
                    "22034",
                ],
                "sender_tag": "49",
                "sender_not_equals": "FNRA",
                "tail_lines": 5000,
                "fail_on_missing": False,
                "stars_reference_id": tid,
                "id_ver_fo": str(tran),
                "use_fix_trade_report_id": True,
                "query_step_id": fetch_step_id,
                "compare_trace_details_to_fix": True,
                "relax_tag13_when_no_commission": True,
            },
        ],
    }
    return [fetch_step, verify_step]


def process_file(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    steps = data.get("steps") or []
    # Drop prior auto-added TRACE/FIX steps (idempotent)
    steps = [
        s
        for s in steps
        if "TRACE_DETAILS" not in str(s.get("title") or "")
        and "FIX log verification" not in str(s.get("title") or "")
        and "FixTradeReportID" not in str(s.get("title") or "")
    ]
    data["steps"] = steps

    tid, tran = stars_and_ver_from_last_validate(steps)
    if not tid:
        tid = data.get("testcase_id") or path.stem

    upd = last_trigger_update(steps) or ""
    fields = parse_update_fields(upd)

    # TradeStatus on TRACE_DETAILS: Cancel ACK → C, else NEW ACK → T
    trade_status = "T"
    last_title = str(steps[-1].get("title") or "") if steps else ""
    last_expected = None
    for a in (steps[-1].get("actions") or []) if steps else []:
        if a.get("type") == "assert" and a.get("column") == "trace_status":
            last_expected = a.get("expected")
    if last_expected in ("CANCACK", "C") or "CANC" in last_title.upper():
        trade_status = "C"
    elif last_expected in ("MODACK", "W"):
        trade_status = "W"

    # Next step ids
    max_id = 0
    for s in steps:
        try:
            max_id = max(max_id, int(str(s.get("step_id"))))
        except (TypeError, ValueError):
            pass
    fetch_id = str(max_id + 1)
    verify_id = str(max_id + 2)

    data["steps"] = steps + make_last_steps(
        fetch_step_id=fetch_id,
        verify_step_id=verify_id,
        tid=tid,
        tran=tran,
        fields=fields,
        trade_status=trade_status,
    )
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"updated {path.name}: StarsReferenceID={tid} TranID={tran} TradeStatus={trade_status}")


def main() -> None:
    for p in sorted(BASE.glob("SP_DR_TC_*.json")):
        process_file(p)


if __name__ == "__main__":
    main()
