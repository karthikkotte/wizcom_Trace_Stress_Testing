"""Generate FINRA TRACE DR testcase JSONs from FINRA_TRACE_DR_Test_Scripts.xlsx.

Writes ONLY under:
  json/WithOUT_Start_Stop_Scripts/JPM_Finra_Testing_Scripts/{CA,SP,TS}/
Does not modify any other JSON files.
"""
from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path

import openpyxl

ROOT = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json"
    r"\WithOUT_Start_Stop_Scripts\JPM_Finra_Testing_Scripts"
)
XLSX = ROOT / "FINRA_TRACE_DR_Test_Scripts.xlsx"

# Insert shell templates (stars_trade_id placeholder __TID__)
INSERT_ATHENA = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json"
    r"\WithOUT_Start_Stop_Scripts\Business_Fields\tm_Execution\CA\CA_T60_001.json"
)
INSERT_SP = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json"
    r"\WithOUT_Start_Stop_Scripts\Business_Fields\tm_Execution\SP\SP_T60_001.json"
)

CREDENTIALS = {
    "database_credentials": {
        "database_name": "trace_fix",
        "connection_url": (
            "jdbc:sqlserver://192.168.1.14:1433;databaseName=trace_fix;"
            "integratedSecurity=false;encrypt=false;trustServerCertificate=false"
        ),
        "driver_name": "com.microsoft.sqlserver.jdbc.SQLServerDriver",
        "username": "sa",
        "password": "System@123",
    },
    "linux_credentials": {
        "host": "192.168.1.14",
        "port": 22,
        "username": "wizcom",
        "password": "mytrace2025",
    },
    "ollama": {
        "model": "deepseek-r1:14b",
        "base_url": "http://192.168.1.43:11434",
        "timeout": 300,
        "quickfixj_spec_path": "md_Files_LLM/Tag60_TransactTime.md",
        "quickfixj_developer_spec_path": "md_Files_LLM/Tag60_TransactTime.md",
    },
}

SHEET_META = {
    "Corp & Agency Debt": {
        "prefix": "CA_DR",
        "folder": "CA",
        "log": "logs/CA",
        "table": "trace_trades_athena",
        "insert_src": INSERT_ATHENA,
        "insert_old_tid": "CA_T60_001",
    },
    "Securitized Products": {
        "prefix": "SP_DR",
        "folder": "SP",
        "log": "logs/SP",
        "table": "trace_trades",
        "insert_src": INSERT_SP,
        "insert_old_tid": "SP_T60_001",
    },
    "Treasury Securities": {
        "prefix": "TS_DR",
        "folder": "TS",
        "log": "logs/TS",
        "table": "trace_trades_athena",
        "insert_src": INSERT_ATHENA,
        "insert_old_tid": "CA_T60_001",
    },
}

SP_PRODUCT = {
    "ABS": ("ABS", "ABS"),
    "ABSX": ("ABSX", "ABSX"),
    "CMO": ("CMO", "CMO"),
    "MBS": ("MBS-POOL", "MBS"),
    "TBA": ("TBA", "TBA"),
}

TS_PRODUCT_INDICATOR = "UST-BOND"


def sql_str(v) -> str:
    if v is None:
        return "NULL"
    s = str(v).replace("'", "''")
    return f"'{s}'"


def sql_num(v) -> str:
    if v is None:
        return "NULL"
    return str(v)


def norm_field(name: str | None) -> str:
    if not name:
        return ""
    # strip BOM / weird dashes
    return re.sub(r"\s+", " ", str(name)).strip()


def parse_sheet(ws) -> tuple[dict[int, dict], list[dict], list[dict]]:
    """Return entry_cases[1..12], cancels[], corrections[]."""
    rows: dict[int, dict] = {}
    for r in range(1, ws.max_row + 1):
        field = norm_field(ws.cell(r, 1).value)
        vals = [ws.cell(r, c).value for c in range(2, 14)]
        rows[r] = {"field": field, "vals": vals}

    # ENTRY block: find Field row with TEST CASE 1
    entry: dict[int, dict] = {i: {} for i in range(1, 13)}
    entry_start = None
    for r, row in rows.items():
        if row["field"] == "Field" and row["vals"] and row["vals"][0] == "TEST CASE 1":
            entry_start = r
            break
    if entry_start is None:
        raise RuntimeError(f"ENTRY header not found in {ws.title}")

    for r in range(entry_start + 1, ws.max_row + 1):
        field = rows[r]["field"]
        if not field or field in (
            "TRADE CANCELS",
            "TRADE CORRECTIONS",
        ) or field.startswith("Note:"):
            if field in ("TRADE CANCELS", "TRADE CORRECTIONS"):
                break
            continue
        if field.startswith("RESULT") or field in ("Control Number (if accepted)", "Comments"):
            continue
        for i in range(12):
            entry[i + 1][field] = rows[r]["vals"][i]

    # CANCELS
    cancels: list[dict] = []
    cancel_header = None
    for r, row in rows.items():
        if row["field"] == "TRADE CANCELS":
            cancel_header = r
            break
    if cancel_header:
        # next Field row
        for r in range(cancel_header + 1, ws.max_row + 1):
            if rows[r]["field"] == "Field":
                labels = rows[r]["vals"]
                desc_row = None
                for rr in range(r + 1, ws.max_row + 1):
                    if rows[rr]["field"] == "Description":
                        desc_row = rr
                        break
                for i, lab in enumerate(labels):
                    if not lab:
                        continue
                    m = re.search(r"TEST CASE\s+(\d+)", str(lab), re.I)
                    tc = int(m.group(1)) if m else None
                    desc = rows[desc_row]["vals"][i] if desc_row else None
                    ref = None
                    if desc:
                        m2 = re.search(r"Test Case\s+(\d+)", str(desc), re.I)
                        if m2:
                            ref = int(m2.group(1))
                    cancels.append({"tc": tc, "desc": desc, "ref": ref})
                break

    # CORRECTIONS
    corrections: list[dict] = []
    corr_header = None
    for r, row in rows.items():
        if row["field"] == "TRADE CORRECTIONS":
            corr_header = r
            break
    if corr_header:
        for r in range(corr_header + 1, ws.max_row + 1):
            if rows[r]["field"] == "Field":
                labels = rows[r]["vals"]
                field_map: dict[str, list] = {}
                for rr in range(r + 1, ws.max_row + 1):
                    f = rows[rr]["field"]
                    if not f or f.startswith("RESULT") or f.startswith("New Control") or f == "Comments":
                        if f and f.startswith("RESULT"):
                            continue
                        if f in ("Comments",) or (f and f.startswith("New Control")):
                            continue
                        if not f:
                            break
                        continue
                    field_map[f] = rows[rr]["vals"]
                for i, lab in enumerate(labels):
                    if not lab:
                        continue
                    m = re.search(r"TEST CASE\s+(\d+)", str(lab), re.I)
                    tc = int(m.group(1)) if m else None
                    desc = (field_map.get("Description") or [None] * 12)[i]
                    ref = None
                    if desc:
                        m2 = re.search(r"Test Case\s+(\d+)", str(desc), re.I)
                        if m2:
                            ref = int(m2.group(1))
                    corrections.append(
                        {
                            "tc": tc,
                            "desc": desc,
                            "ref": ref,
                            "Trade Quantity": (field_map.get("Trade Quantity") or [None] * 12)[i],
                            "Trade Price": (field_map.get("Trade Price") or [None] * 12)[i],
                            "Trade Modifier 4": (field_map.get("Trade Modifier 4") or [None] * 12)[i],
                        }
                    )
                break

    return entry, cancels, corrections


def product_pair(sheet_name: str, subprod: str) -> tuple[str, str]:
    sub = (subprod or "").strip()
    if sheet_name == "Securitized Products":
        return SP_PRODUCT.get(sub, (sub, sub))
    if sheet_name == "Treasury Securities":
        return TS_PRODUCT_INDICATOR, sub
    # Corp & Agency
    return sub, sub


def map_side(side) -> str:
    s = (str(side) if side else "SELL").upper()
    return "B" if s.startswith("BUY") else "S"


def map_capacity(cap) -> str:
    c = (str(cap) if cap else "Principal").upper()
    return "A" if "AGENT" in c else "P"


def map_contra(v) -> str:
    if v is None:
        return "C"
    s = str(v).strip()
    if s.upper().startswith("ANY"):
        return "C"
    return s[:4] if s else "C"


def map_price_type(v) -> str | None:
    if v is None:
        return None
    s = str(v).upper()
    if s.startswith("Y"):
        return "Y"
    if s.startswith("D"):
        return "D"
    return str(v)[0]


def build_update_sets(
    sheet_name: str,
    fields: dict,
    *,
    id_sts: str,
    id_ver_fo: int | None,
    overrides: dict | None = None,
) -> str:
    f = dict(fields)
    if overrides:
        for k, v in overrides.items():
            if v is not None:
                f[k] = v

    sub = f.get("Sub-Product")
    prod, subprod = product_pair(sheet_name, sub)
    side = map_side(f.get("Side"))
    capacity = map_capacity(f.get("Reporting Capacity"))
    contra = map_contra(f.get("Contra Party"))
    qty = f.get("Trade Quantity")
    price = f.get("Trade Price")
    market = f.get("Trading Market Indicator") or ("P1" if sheet_name == "Securitized Products" else "S1")
    rem = f.get("No Remuneration Indicator")
    rem_sql = sql_str(rem) if rem is not None else "''"
    commission = f.get("Commission")
    buy_c = commission if commission is not None else 0
    sell_c = commission if commission is not None else 0
    cusip = f.get("CUSIP")
    symbol = f.get("Symbol")
    mod4 = f.get("Trade Modifier 4")
    mod2 = f.get("Trade Modifier 2")
    spec = mod4 if mod4 is not None else mod2
    factor = f.get("Factor")
    spl = f.get("Special Processing Flag")
    price_type = map_price_type(f.get("Price Type"))
    asof = f.get("As Of Indicator")

    parts = [
        "trace_status=null",
        f"id_sts_trd='{id_sts}'",
        "id_firm=1",
        "id_ofc=1",
        "is_ecn='Y'",
        "id_jpm_mpid='JPMD'",
        f"product_indicator={sql_str(prod)}",
        f"subprod_type={sql_str(subprod)}",
        f"id_typ_trd_stars={sql_str(side)}",
        f"id_cpcty_trd={sql_str(capacity)}",
        f"id_cpty_mpid={sql_str(contra)}",
        f"market_type={sql_str(market)}",
        f"ind_no_remuneration={rem_sql}",
        f"buyer_commission={sql_num(buy_c)}",
        f"seller_commission={sql_num(sell_c)}",
        "dt_entr_trd='2026-04-15 00:00:00.0000000'",
        "tm_execution='14:30:45.1234567'",
    ]
    if id_ver_fo is not None:
        parts.insert(0, f"id_ver_fo={id_ver_fo}")
    if qty is not None:
        parts.append(f"ct_unt_scty_trd={sql_num(qty)}")
    if price is not None:
        parts.append(f"pr_imnt_trd_trcy={sql_num(price)}")
    if cusip is not None:
        parts.append(f"id_scty_jpm={sql_str(cusip)}")
    if symbol is not None:
        parts.append(f"security_symbol={sql_str(symbol)}")
    if spec is not None:
        parts.append(f"id_spec_trade={sql_str(spec)}")
    if factor is not None:
        parts.append(f"rt_factor={sql_num(factor)}")
    if spl is not None:
        parts.append(f"spl_proc_flag={sql_str(spl)}")
    if price_type is not None:
        parts.append(f"price_type={sql_str(price_type)}")
    if asof is not None and str(asof).upper() == "Y":
        parts.append("late_ind='Y'")
        parts = [p if not p.startswith("dt_entr_trd=") else "dt_entr_trd='2026-04-14 00:00:00.0000000'" for p in parts]

    return ", ".join(parts)


def extract_insert_sql(src: Path, old_tid: str, new_tid: str) -> str:
    data = json.loads(src.read_text(encoding="utf-8"))
    for step in data["steps"]:
        for a in step.get("actions") or []:
            st = a.get("statement") or ""
            if st.upper().startswith("INSERT INTO"):
                return st.replace(old_tid, new_tid)
    raise RuntimeError(f"No INSERT in {src}")


def make_cleanup(tid: str, table: str, step_id: int) -> dict:
    return {
        "step_id": str(step_id),
        "title": "Cleanup Existing Trades",
        "actions": [
            {"print": f"\n\nStep {step_id}: Cleaning existing data..."},
            {"type": "sql", "statement": f"DELETE FROM {table} WHERE stars_trade_id='{tid}'"},
            {"type": "commit"},
            {
                "type": "sql",
                "statement": f"DELETE FROM TRACE_DETAILS WHERE StarsReferenceID='{tid}'",
            },
            {"type": "commit"},
            {"type": "sleep", "seconds": 5},
        ],
    }


def make_insert(tid: str, insert_sql: str, step_id: int, title: str = "Insert NEW Trade") -> dict:
    return {
        "step_id": str(step_id),
        "title": title,
        "actions": [
            {"print": f"\n\nStep {step_id}: {title}..."},
            {"type": "sql", "statement": insert_sql},
            {"type": "commit"},
            {"type": "sleep", "seconds": 2},
        ],
    }


def make_trigger(
    tid: str,
    table: str,
    set_clause: str,
    step_id: int,
    title: str,
    where_extra: str = " AND id_ver_fo=1",
) -> dict:
    # For CORR/CANC shells, where targets DNR id_ver_fo=1 row before bumping ver
    stmt = f"UPDATE {table} SET {set_clause} WHERE stars_trade_id='{tid}'{where_extra}"
    return {
        "step_id": str(step_id),
        "title": title,
        "actions": [
            {"print": f"\n\nStep {step_id}: {title}..."},
            {"type": "sql", "statement": stmt},
            {"type": "commit"},
            {"type": "sleep", "seconds": 12},
        ],
    }


def make_validate_rt(tid: str, table: str, ver: int, step_id: int) -> dict:
    return {
        "step_id": str(step_id),
        "title": f"Validate id_ver_fo={ver} → SENT (RT)",
        "actions": [
            {"print": f"\n\nStep {step_id}: Validating SENT (RT) for id_ver_fo={ver}..."},
            {
                "type": "select",
                "statement": (
                    f"SELECT trace_status FROM {table} "
                    f"WHERE stars_trade_id='{tid}' AND id_ver_fo={ver}"
                ),
            },
            {"type": "assert", "column": "trace_status", "expected": "RT"},
            {"type": "sleep", "seconds": 5},
        ],
    }


def build_entry_json(
    *,
    tid: str,
    desc: str,
    sheet_name: str,
    meta: dict,
    fields: dict,
    insert_sql: str,
) -> dict:
    table = meta["table"]
    set_new = build_update_sets(sheet_name, fields, id_sts="NEW", id_ver_fo=None)
    steps = [
        make_cleanup(tid, table, 1),
        make_insert(tid, insert_sql, 2),
        make_trigger(tid, table, set_new, 3, "Trigger NEW Processing"),
        make_validate_rt(tid, table, 1, 4),
    ]
    out = {
        "testcase_id": tid,
        "description": desc,
        **deepcopy(CREDENTIALS),
        "analysis_log_dir": meta["log"],
        "steps": steps,
    }
    return out


def build_cancel_json(
    *,
    tid: str,
    desc: str,
    sheet_name: str,
    meta: dict,
    entry_fields: dict,
    insert_sql: str,
) -> dict:
    table = meta["table"]
    set_new = build_update_sets(sheet_name, entry_fields, id_sts="NEW", id_ver_fo=None)
    set_canc = build_update_sets(
        sheet_name, entry_fields, id_sts="CANC", id_ver_fo=2
    )
    # CANC where: bump DNR shell
    set_canc_stmt = set_canc
    steps = [
        make_cleanup(tid, table, 1),
        make_insert(tid, insert_sql, 2, "Insert NEW Trade"),
        make_trigger(tid, table, set_new, 3, "Trigger NEW Processing"),
        make_validate_rt(tid, table, 1, 4),
        make_insert(tid, insert_sql, 5, "Insert CANC Trade"),
        make_trigger(
            tid,
            table,
            set_canc_stmt,
            6,
            "Trigger CANC Processing",
            where_extra=" AND id_ver_fo=1 AND trace_status='DNR'",
        ),
        make_validate_rt(tid, table, 2, 7),
    ]
    return {
        "testcase_id": tid,
        "description": desc,
        **deepcopy(CREDENTIALS),
        "analysis_log_dir": meta["log"],
        "steps": steps,
    }


def build_corr_json(
    *,
    tid: str,
    desc: str,
    sheet_name: str,
    meta: dict,
    entry_fields: dict,
    corr: dict,
    insert_sql: str,
) -> dict:
    table = meta["table"]
    overrides = {
        "Trade Quantity": corr.get("Trade Quantity"),
        "Trade Price": corr.get("Trade Price"),
        "Trade Modifier 4": corr.get("Trade Modifier 4"),
    }
    set_new = build_update_sets(sheet_name, entry_fields, id_sts="NEW", id_ver_fo=None)
    set_corr = build_update_sets(
        sheet_name, entry_fields, id_sts="CORR", id_ver_fo=2, overrides=overrides
    )
    steps = [
        make_cleanup(tid, table, 1),
        make_insert(tid, insert_sql, 2, "Insert NEW Trade"),
        make_trigger(tid, table, set_new, 3, "Trigger NEW Processing"),
        make_validate_rt(tid, table, 1, 4),
        make_insert(tid, insert_sql, 5, "Insert CORR Trade"),
        make_trigger(
            tid,
            table,
            set_corr,
            6,
            "Trigger CORR Processing",
            where_extra=" AND id_ver_fo=1 AND trace_status='DNR'",
        ),
        make_validate_rt(tid, table, 2, 7),
    ]
    return {
        "testcase_id": tid,
        "description": desc,
        **deepcopy(CREDENTIALS),
        "analysis_log_dir": meta["log"],
        "steps": steps,
    }


def main() -> None:
    wb = openpyxl.load_workbook(XLSX, data_only=True)
    written = []

    for sheet_name, meta in SHEET_META.items():
        ws = wb[sheet_name]
        entry, cancels, corrections = parse_sheet(ws)
        out_dir = ROOT / meta["folder"]
        out_dir.mkdir(parents=True, exist_ok=True)

        # ENTRY 1-12
        for i in range(1, 13):
            fields = entry[i]
            if not fields.get("Sub-Product"):
                continue
            tid = f"{meta['prefix']}_TC_{i:02d}"
            insert_sql = extract_insert_sql(
                meta["insert_src"], meta["insert_old_tid"], tid
            )
            desc = (
                f"FINRA DR {sheet_name} ENTRY TC{i}: "
                f"subprod={fields.get('Sub-Product')} side={fields.get('Side')} "
                f"CUSIP={fields.get('CUSIP')} qty={fields.get('Trade Quantity')} "
                f"price={fields.get('Trade Price')}"
            )
            data = build_entry_json(
                tid=tid,
                desc=desc,
                sheet_name=sheet_name,
                meta=meta,
                fields=fields,
                insert_sql=insert_sql,
            )
            path = out_dir / f"{tid}.json"
            path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            written.append(str(path.relative_to(ROOT)))

        # CANCELS
        for c in cancels:
            tc = c["tc"]
            ref = c["ref"]
            if not tc or not ref or ref not in entry:
                continue
            tid = f"{meta['prefix']}_TC_{tc:02d}"
            insert_sql = extract_insert_sql(
                meta["insert_src"], meta["insert_old_tid"], tid
            )
            desc = f"FINRA DR {sheet_name} CANCEL TC{tc}: {c.get('desc')}"
            data = build_cancel_json(
                tid=tid,
                desc=desc,
                sheet_name=sheet_name,
                meta=meta,
                entry_fields=entry[ref],
                insert_sql=insert_sql,
            )
            path = out_dir / f"{tid}.json"
            path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            written.append(str(path.relative_to(ROOT)))

        # CORRECTIONS
        for c in corrections:
            tc = c["tc"]
            ref = c["ref"]
            if not tc or not ref or ref not in entry:
                continue
            tid = f"{meta['prefix']}_TC_{tc:02d}"
            insert_sql = extract_insert_sql(
                meta["insert_src"], meta["insert_old_tid"], tid
            )
            desc = f"FINRA DR {sheet_name} CORR TC{tc}: {c.get('desc')}"
            data = build_corr_json(
                tid=tid,
                desc=desc,
                sheet_name=sheet_name,
                meta=meta,
                entry_fields=entry[ref],
                corr=c,
                insert_sql=insert_sql,
            )
            path = out_dir / f"{tid}.json"
            path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            written.append(str(path.relative_to(ROOT)))

    print(f"wrote {len(written)} files")
    for w in written:
        print(" ", w)


if __name__ == "__main__":
    main()
