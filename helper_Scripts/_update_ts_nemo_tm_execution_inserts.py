"""Replace INSERT statements in tm_Execution/TS_Nemo only.

Uses the provided trace_trades INSERT template, preserving per-file
stars_trade_id and per-step id_sts_trd / id_ver_fo.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

FOLDER = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\tm_Execution\TS_Nemo"
)

COLS = (
    "id_firm,id_ofc,id_ctrl_tran_stars,id_tran_stars,stars_trade_id,id_sts_trd,"
    "id_ver_fo,trace_status,adapter_comments,id_brkr_jpmsi,id_acc_cpty,id_scty_jpm,"
    "id_cpty_mpid,id_jpm_mpid,id_ind_td_ms_sl_il,id_sts_cp_trd,pr_imnt_trd_trcy,"
    "pr_imnt_trd_ent,ct_unt_scty_trd,am_cfv,id_prtf_stars,id_oper_aprv_trd,"
    "id_typ_trd_stars,id_trade_rel,rt_int_ctrt,id_typ_imnt_trd,id_oper_upd,"
    "tx_mnem_trdr,tx_desc_trd_it_sh,id_agency,product_indicator,reportable,"
    "id_cpcty_trd,rt_factor,id_spec_trade,memo,price_override,trace_error_codes,"
    "late_ind,id_ver_trace,id_process,id_feed,trace_trd_id,special_price_ind,"
    "special_price_memo,counterparty_name,is_ecn,subprod_type,trade_activity_code,"
    "trade_resp_code,trade_cancel_type,trade_amend_type,trade_comments,market_type,"
    "yield_to_worst,muni_ref,spl_proc_flag,ind_no_remuneration,ats_execution_mpid,"
    "price_type,when_issued_indicator,ext_trd_id,branch_seq_code,trader_desk,"
    "trade_source,security_symbol,fix_rp_executing_firm,fix_rp_entering_firm,"
    "fix_rp_giveup_firm,fix_rp_clearing_firm_number,fix_cp_executing_firm,"
    "fix_cp_entering_firm,fix_cp_giveup_firm,fix_cp_clearing_firm_number,"
    "process_code,id_isin,trader_region,sales_region,ust_primary_hedge,hold_trade,"
    "athena_trd_id,tm_execution,fnra_ctrl_num,dt_entr_tran,dt_entr_trd,dt_chng_oper,"
    "dt_creation,dt_eff_factor,trade_execution_datetime,dt_ctrl_trace,dt_preparation,"
    "dt_sett_ctrt,trade_activity_date,buyer_commission,seller_commission"
)

# Template VALUES with placeholders for stars_trade_id, id_sts_trd, id_ver_fo
VALUES_TMPL = (
    "(1,1,'C',1,'{stars_trade_id}','{id_sts_trd}',{id_ver_fo},'DNR',NULL,'brokerte',"
    "'946671','826802KL6','BCAP','JPMS','R','WIZU',100,'00',100000.0,17250.0,'portf',"
    "'Testing','S','N',0.956,99,'web_ope','CABM1002','CABM','P','MBS-POOL','Y','P',"
    "1.0,'W','UBS','N',NULL,NULL,0,281,'STARS',NULL,NULL,NULL,'cpname','Y',
    "'MBS',4568,'Groputest','testingca','testingca',NULL,NULL,0.0,NULL,NULL,NULL,"
    "'BCAP','B',NULL,NULL,'T','tradedesk','tradesource','SYMBOL',NULL,NULL,NULL,NULL,"
    "NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,0,'00:48:05.523523',NULL,"
    "'2026-01-15 00:00:00.0000000','2026-01-15 00:00:00.0000000',"
    "'2026-01-15 00:00:00.0000000','2026-01-15 00:00:00.0000000',"
    "'2026-01-16 00:31:19.674','2026-01-16 00:31:19.674',"
    "'2026-01-16 00:31:19.674','2026-01-16 00:31:19.674',"
    "'2026-01-16 00:31:19.674','2026-01-16 00:31:19.674',0,0);"
)


def parse_sql_values(values_part: str) -> list[str]:
    body = values_part.strip()
    if body.startswith("("):
        body = body[1:]
    if body.endswith(";"):
        body = body[:-1]
    if body.endswith(")"):
        body = body[:-1]
    vals: list[str] = []
    cur = ""
    in_q = False
    for ch in body:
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
    return vals


def extract_insert_keys(statement: str) -> tuple[str, str, str]:
    """Return (stars_trade_id, id_sts_trd, id_ver_fo) from existing INSERT."""
    cols_m = re.search(r"INSERT INTO \w+\s*\((.*?)\)\s*VALUES", statement, re.I | re.S)
    vals_m = re.search(r"VALUES\s*(\(.*\))\s*;?\s*$", statement, re.I | re.S)
    if not cols_m or not vals_m:
        raise ValueError("Cannot parse INSERT")
    cols = [c.strip() for c in cols_m.group(1).split(",")]
    vals = parse_sql_values(vals_m.group(1))
    if len(cols) != len(vals):
        raise ValueError(f"col/val mismatch {len(cols)} vs {len(vals)}")

    def get(name: str) -> str:
        return vals[cols.index(name)]

    stars = get("stars_trade_id").strip("'")
    sts = get("id_sts_trd").strip("'")
    ver = get("id_ver_fo")
    return stars, sts, ver


def build_insert(stars_trade_id: str, id_sts_trd: str, id_ver_fo: str) -> str:
    values = VALUES_TMPL.format(
        stars_trade_id=stars_trade_id,
        id_sts_trd=id_sts_trd,
        id_ver_fo=id_ver_fo,
    )
    return f"INSERT INTO trace_trades ({COLS}) VALUES {values}"


def replace_inserts(obj, default_stars: str) -> int:
    count = 0
    if isinstance(obj, dict):
        s = obj.get("statement")
        if isinstance(s, str) and re.match(r"^\s*INSERT\s+INTO\s+", s, re.I):
            try:
                stars, sts, ver = extract_insert_keys(s)
            except Exception:
                stars, sts, ver = default_stars, "NEW", "1"
            if not stars:
                stars = default_stars
            obj["statement"] = build_insert(stars, sts, ver)
            count += 1
        for v in obj.values():
            count += replace_inserts(v, default_stars)
    elif isinstance(obj, list):
        for v in obj:
            count += replace_inserts(v, default_stars)
    return count


def main() -> None:
    files = sorted(FOLDER.glob("*.json"))
    total = 0
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        stars = data.get("testcase_id") or path.stem
        n = replace_inserts(data, stars)
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"{path.name}: replaced {n} INSERT(s), stars_trade_id={stars}")
        total += n
    print(f"Done. files={len(files)} inserts={total}")


if __name__ == "__main__":
    main()
