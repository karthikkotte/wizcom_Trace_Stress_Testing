"""Rename Gem_* -> nemo_* and enhance as Nemo (WithOUT Nemo folder only)."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

DIR = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json"
    r"\WithOUT_Start_Stop_Scripts\Business_Fields\Regression\Nemo\Rej"
)

# Canonical Nemo INSERT template (from enhanced nemo_Regression_001; no dt_eff_price)
TEMPLATE_INSERT = (
    "INSERT INTO trace_trades (id_firm,id_ofc,id_ctrl_tran_stars,id_tran_stars,stars_trade_id,"
    "id_sts_trd,id_ver_fo,trace_status,adapter_comments,id_brkr_jpmsi,id_acc_cpty,id_scty_jpm,"
    "id_cpty_mpid,id_jpm_mpid,id_ind_td_ms_sl_il,id_sts_cp_trd,pr_imnt_trd_trcy,pr_imnt_trd_ent,"
    "ct_unt_scty_trd,am_cfv,id_prtf_stars,id_oper_aprv_trd,id_typ_trd_stars,id_trade_rel,"
    "rt_int_ctrt,id_typ_imnt_trd,id_oper_upd,tx_mnem_trdr,tx_desc_trd_it_sh,id_agency,"
    "product_indicator,reportable,id_cpcty_trd,rt_factor,id_spec_trade,memo,price_override,"
    "trace_error_codes,late_ind,id_ver_trace,id_process,id_feed,trace_trd_id,special_price_ind,"
    "special_price_memo,counterparty_name,is_ecn,subprod_type,trade_activity_code,trade_resp_code,"
    "trade_cancel_type,trade_amend_type,trade_comments,market_type,yield_to_worst,muni_ref,"
    "spl_proc_flag,ind_no_remuneration,ats_execution_mpid,price_type,when_issued_indicator,"
    "ext_trd_id,branch_seq_code,trader_desk,trade_source,security_symbol,fix_rp_executing_firm,"
    "fix_rp_entering_firm,fix_rp_giveup_firm,fix_rp_clearing_firm_number,fix_cp_executing_firm,"
    "fix_cp_entering_firm,fix_cp_giveup_firm,fix_cp_clearing_firm_number,process_code,id_isin,"
    "trader_region,sales_region,ust_primary_hedge,hold_trade,athena_trd_id,tm_execution,fnra_ctrl_num,"
    "dt_entr_tran,dt_entr_trd,dt_chng_oper,dt_creation,trade_execution_datetime,dt_ctrl_trace,"
    "dt_preparation,dt_sett_ctrt,trade_activity_date,buyer_commission,seller_commission) VALUES "
    "(1,1,'C',{id_tran_stars},{stars_trade_id},{id_sts_trd},{id_ver_fo},{trace_status},NULL,"
    "'brokerte','946671','826802KL6','BCAP','JPMS','R','WIZU',100,'00',100000.0,17250.0,'portf',"
    "'Testing','S','N',0.956,99,'web_ope','CABM1002','CABM','P','MBS-POOL','Y','P',1.0,'W','UBS',"
    "'N',NULL,NULL,0,281,'STARS',NULL,NULL,NULL,'cpname','Y','MBS',4568,'Groputest','testingca',"
    "'testingca',NULL,NULL,0.0,NULL,NULL,NULL,'BCAP','B',NULL,NULL,'T','tradedesk','tradesource',"
    "'SYMBOL',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,0,"
    "'00:48:05.523523',NULL,'2026-01-15 00:00:00.0000000','2026-01-15 00:00:00.0000000',"
    "'2026-01-15 00:00:00.0000000','2026-01-15 00:00:00.0000000','2026-01-16 00:31:19.674',"
    "'2026-01-16 00:31:19.674','2026-01-16 00:31:19.674','2026-01-16 00:31:19.674',"
    "'2026-01-16 00:31:19.674',0,0);"
)

PRESERVE_COLS = (
    "stars_trade_id",
    "id_sts_trd",
    "id_ver_fo",
    "trace_status",
    "id_tran_stars",
)


def split_sql_list(raw: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    in_str = False
    i = 0
    while i < len(raw):
        ch = raw[i]
        if in_str:
            buf.append(ch)
            if ch == "'":
                if i + 1 < len(raw) and raw[i + 1] == "'":
                    buf.append("'")
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if ch == "'":
            in_str = True
            buf.append(ch)
            i += 1
            continue
        if ch in "([{":
            depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch in ")]}":
            depth = max(0, depth - 1)
            buf.append(ch)
            i += 1
            continue
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        parts.append("".join(buf).strip())
    return parts


def parse_insert_fields(stmt: str) -> dict[str, str]:
    m = re.search(
        r"(?is)INSERT\s+INTO\s+\w+\s*\(([^)]+)\)\s*VALUES\s*\((.*)\)\s*;?\s*$",
        stmt.strip(),
    )
    if not m:
        return {}
    cols = [c.strip().strip("[]") for c in split_sql_list(m.group(1))]
    vals = split_sql_list(m.group(2).rstrip(";").strip())
    if len(cols) != len(vals):
        return {}
    return dict(zip(cols, vals))


def build_insert_from_old(old_stmt: str, testcase_id: str) -> str:
    fields = parse_insert_fields(old_stmt)
    stars = fields.get("stars_trade_id") or f"'{testcase_id}'"
    # force Nemo id if Gem leftover
    if "Gem_" in stars or "GEM_" in stars:
        stars = f"'{testcase_id}'"
    if stars.strip("'") != testcase_id and re.fullmatch(r"'[^']*'", stars or ""):
        # keep versioned ids only if already Nemo_Regression_NNN
        if not stars.strip("'").startswith("Nemo_Regression_"):
            stars = f"'{testcase_id}'"
    id_sts = fields.get("id_sts_trd") or "'NEW'"
    id_ver = fields.get("id_ver_fo") or "1"
    status = fields.get("trace_status") or "'DNR'"
    id_tran = fields.get("id_tran_stars") or "1"
    return TEMPLATE_INSERT.format(
        id_tran_stars=id_tran,
        stars_trade_id=stars,
        id_sts_trd=id_sts,
        id_ver_fo=id_ver,
        trace_status=status,
    )


def transform_text(text: str, testcase_id: str) -> str:
    # table
    text = text.replace("trace_trades_athena", "trace_trades")
    # ids
    text = text.replace("Gem_Regression_", "Nemo_Regression_")
    text = re.sub(r"\bGem_Regression\b", "Nemo_Regression", text)
    # product fields in SQL literals / assignments
    text = re.sub(
        r"product_indicator\s*=\s*'[^']*'",
        "product_indicator='MBS-POOL'",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"subprod_type\s*=\s*'[^']*'",
        "subprod_type='MBS'",
        text,
        flags=re.IGNORECASE,
    )
    # INSERT value positions for product_indicator/subprod_type are handled by template
    return text


def enhance_file(path: Path) -> list[str]:
    notes: list[str] = []
    # derive target name
    name = path.name
    if name.startswith("Gem_"):
        new_name = "nemo_" + name[len("Gem_") :]
        new_path = path.with_name(new_name)
        if new_path.exists():
            notes.append(f"skip rename, target exists: {new_name}")
            path = new_path
        else:
            path.rename(new_path)
            notes.append(f"renamed -> {new_name}")
            path = new_path
    elif not name.startswith("nemo_") and name != "case0.json":
        notes.append("skip (not Gem_/nemo_)")
        return notes

    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw)
    stem = path.stem  # nemo_Regression_015
    # testcase_id: Nemo_Regression_015
    m = re.match(r"nemo_Regression_(\d+)$", stem, re.I)
    if m:
        testcase_id = f"Nemo_Regression_{m.group(1)}"
    else:
        testcase_id = str(data.get("testcase_id") or stem).replace("Gem_", "Nemo_")

    data["testcase_id"] = testcase_id
    # description gem refs
    if isinstance(data.get("description"), str):
        data["description"] = data["description"].replace("Gem_", "Nemo_").replace("GEM ", "Nemo ")

    insert_count = 0
    for step in data.get("steps") or []:
        for action in step.get("actions") or []:
            if not isinstance(action, dict):
                continue
            for key in ("statement", "print", "linux_command", "message"):
                if key not in action or not isinstance(action[key], str):
                    continue
                val = action[key]
                if key == "statement" and re.search(r"(?i)INSERT\s+INTO\s+\w+", val):
                    action[key] = build_insert_from_old(val, testcase_id)
                    insert_count += 1
                else:
                    action[key] = transform_text(val, testcase_id)

    # Drop gateway/secondary start steps (WithOUT_Start_Stop_Scripts)
    def _is_start_step(step: dict) -> bool:
        title = str(step.get("title") or "")
        if "Start trace_gateway" in title or "Start Secondary Simulator" in title:
            return True
        for a in step.get("actions") or []:
            cmd = str(a.get("linux_command") or "")
            if "start_secondary.sh" in cmd:
                return True
            if "start.sh" in cmd and "trace_gateway" in cmd:
                return True
        return False

    kept = []
    removed_starts = []
    for s in data.get("steps") or []:
        if _is_start_step(s):
            removed_starts.append(str(s.get("step_id")))
            continue
        kept.append(s)
    if removed_starts:
        for i, s in enumerate(kept, start=1):
            s["step_id"] = str(i)
        data["steps"] = kept
        notes.append("removed start steps " + ",".join(removed_starts))

    # also transform top-level string fields already covered; dump and text-pass for safety
    text = json.dumps(data, indent=2, ensure_ascii=False)
    text = transform_text(text, testcase_id)
    # ensure testcase_id not mangled by transform
    data = json.loads(text)
    data["testcase_id"] = testcase_id
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    notes.append(f"enhanced inserts={insert_count} tid={testcase_id}")
    return notes


def main() -> None:
    # Only top-level Gem_*.json (rename + enhance). Existing nemo_* already done.
    files = sorted(DIR.glob("Gem_*.json"))
    print("dir=", DIR)
    print("Gem_files=", len(files))
    if not files:
        print("No Gem_*.json found")
    for path in files:
        notes = enhance_file(path)
        print(path.name + ": " + " | ".join(notes))

    left = list(DIR.glob("Gem_*.json"))
    print("remaining Gem_ files=", len(left), [p.name for p in left])
    athena = 0
    gem = 0
    for p in DIR.glob("nemo_Regression_*.json"):
        t = p.read_text(encoding="utf-8")
        athena += t.count("trace_trades_athena")
        gem += len(re.findall(r"Gem_Regression_", t))
    print("verify athena_refs=", athena, "Gem_Regression_refs=", gem)
    for p in sorted(DIR.glob("nemo_Regression_*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        print("ok", p.name, "tid=", d.get("testcase_id"), "steps=", len(d.get("steps") or []))


if __name__ == "__main__":
    main()
