"""Write TOE Excel columns J (DB Status) and K (Log Verification).

Gated to JSONs that live under:
  json/WithOUT_Start_Stop_Scripts/Business_Fields/TOE_Change/SP_CA_TS

Column J = AsOf, FixTransactTime, TradeExecutionDateTime from TRACE_DETAILS.
Column K = FIX tags 1015 and 60 from the gateway log, scoped by FixTradeReportID.
On rerun, J and K for that case's rows are cleared then re-inserted.
Does not run for GEM / Nemo / Rates JSONs outside that folder.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

TOE_SHEET = "TOE"
COL_J = 10  # DB Status
COL_K = 11  # Log Verification

_REPO_ROOT = Path(__file__).resolve().parents[1]
TOE_JSON_DIR = (
    _REPO_ROOT
    / "json"
    / "WithOUT_Start_Stop_Scripts"
    / "Business_Fields"
    / "TOE_Change"
    / "SP_CA_TS"
)
_DEFAULT_XLSX = _REPO_ROOT / "app_Input" / "testcases" / "Trace_TOE_Change.xlsx"
_REL_CANDIDATES = (Path("app_Input/testcases/Trace_TOE_Change.xlsx"),)

_CANCEL_TYPES = {"X", "C"}
_CANCEL_STATUS = {"C", "CANCACK", "CAHX", "CACX"}


def resolve_toe_xlsx() -> Path:
    env = os.environ.get("TRACE_TOE_CHANGE_XLSX", "").strip()
    if env:
        return Path(env)
    for rel in _REL_CANDIDATES:
        p = Path.cwd() / rel
        if p.is_file():
            return p.resolve()
    return _DEFAULT_XLSX


def is_toe_sp_ca_ts_json(json_path: Optional[Path], testcase_id: Optional[str] = None) -> bool:
    """True only when this file belongs to the SP_CA_TS TOE folder (also after drop into input/)."""
    folder = TOE_JSON_DIR
    if not folder.is_dir():
        return False
    names = {p.name.lower() for p in folder.glob("*.json")}
    stems = {p.stem.lower() for p in folder.glob("*.json")}
    if json_path is not None:
        try:
            resolved = Path(json_path).resolve()
            if resolved.parent == folder.resolve():
                return True
        except OSError:
            pass
        if Path(json_path).name.lower() in names:
            return True
        if Path(json_path).stem.lower() in stems:
            return True
    tid = str(testcase_id or "").strip()
    if tid and tid.lower() in stems:
        return True
    return False


def begin_toe_excel_run(
    run_state: Optional[Dict[str, Any]],
    json_path: Path,
    testcase_id: str,
    logger: Any = None,
    sanitize_for_logging=None,
) -> bool:
    if run_state is None:
        return False
    ok = is_toe_sp_ca_ts_json(json_path, testcase_id)
    run_state["is_toe_json"] = ok
    if not ok:
        return False
    run_state.setdefault("toe_details", [])
    run_state.setdefault("toe_log_tags", [])
    clear_toe_jk_for_case(
        testcase_id,
        logger=logger,
        log_prefix=f"[{testcase_id}]",
        sanitize_for_logging=sanitize_for_logging,
    )
    return True


def _col(row: Dict[str, Any], *names: str) -> Any:
    lower = {str(k).lower(): k for k in row}
    for name in names:
        key = lower.get(name.lower())
        if key is not None:
            return row.get(key)
    return None


def _fmt_cell(value: Any) -> str:
    if value is None:
        return "BLANK"
    if hasattr(value, "strftime"):
        try:
            micro = getattr(value, "microsecond", None)
            if micro:
                return value.strftime("%Y-%m-%d %H:%M:%S.%f")
            return value.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass
    text = str(value).strip()
    if text == "" or text.upper() in {"NONE", "NULL", "NAN"}:
        return "BLANK"
    return text


def _fmt_asof(value: Any) -> str:
    text = _fmt_cell(value)
    if text in {"BLANK", "N", "0"}:
        return "Blank"
    return text


def _norm_id(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        return text[:-2]
    return text


def _seq_int(value: Any) -> Optional[int]:
    if value is None or str(value).strip() == "":
        return None
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def record_toe_details_from_select(
    run_state: Optional[Dict[str, Any]],
    results: Optional[Sequence[Any]],
) -> None:
    if not run_state or not run_state.get("is_toe_json"):
        return
    rows = results or []
    bucket: List[Dict[str, Any]] = run_state.setdefault("toe_details", [])
    for row in rows:
        if not isinstance(row, dict):
            continue
        asof = _col(row, "AsOf")
        ftt = _col(row, "FixTransactTime")
        tedt = _col(row, "TradeExecutionDateTime")
        fix_id = _col(row, "FixTradeReportID")
        if asof is None and ftt is None and tedt is None and not _norm_id(fix_id):
            continue
        rec = {
            "tran_id": _norm_id(_col(row, "TranID", "id_ver_fo")),
            "fix_id": _norm_id(fix_id),
            "asof": asof,
            "fix_transact_time": ftt,
            "trade_execution_datetime": tedt,
            "trade_type": _norm_id(_col(row, "TradeType")),
            "message_type": _norm_id(_col(row, "MessageType")),
            "trade_status": _norm_id(_col(row, "TradeStatus")),
        }
        key = (rec["tran_id"], rec["fix_id"])
        replaced = False
        if rec["tran_id"] or rec["fix_id"]:
            for i, prev in enumerate(bucket):
                if (prev.get("tran_id"), prev.get("fix_id")) == key and key != ("", ""):
                    bucket[i] = rec
                    replaced = True
                    break
        if not replaced:
            bucket.append(rec)


def record_toe_log_tags(
    run_state: Optional[Dict[str, Any]],
    *,
    tran_id: Any = None,
    fix_trade_report_id: Any = None,
    tag60: Any = None,
    tag1015: Any = None,
) -> None:
    if not run_state or not run_state.get("is_toe_json"):
        return
    rec = {
        "tran_id": _norm_id(tran_id),
        "fix_id": _norm_id(fix_trade_report_id),
        "tag60": tag60,
        "tag1015": tag1015,
    }
    if not rec["tran_id"] and not rec["fix_id"] and tag60 is None and tag1015 is None:
        return
    bucket: List[Dict[str, Any]] = run_state.setdefault("toe_log_tags", [])
    key = (rec["tran_id"], rec["fix_id"])
    for i, prev in enumerate(bucket):
        if (prev.get("tran_id"), prev.get("fix_id")) == key and key != ("", ""):
            bucket[i] = rec
            return
    bucket.append(rec)


TOE_J_TEMPLATE = "FixTransactTime : \nTradeExecutionDateTime : \nAs-OF :"
TOE_K_TEMPLATE = "As of :: 1015=\n\n60=\nFixTradeReportID="


def format_toe_j_value(asof: Any, fix_transact_time: Any, trade_execution_datetime: Any) -> str:
    """Match Trace_TOE_Change.xlsx column J (DB Status) layout."""
    return (
        f"FixTransactTime : {_fmt_cell(fix_transact_time)}\n"
        f"TradeExecutionDateTime : {_fmt_cell(trade_execution_datetime)}\n"
        f"As-OF : {_fmt_asof(asof)}"
    )


def format_toe_k_value(fix_id: Any, tag1015: Any, tag60: Any) -> str:
    """Match Trace_TOE_Change.xlsx column K (Log Verification) layout."""
    rid = _fmt_cell(fix_id) if _norm_id(fix_id) else "NOT found"
    return (
        f"As of :: 1015={_fmt_cell(tag1015)}\n"
        f"\n"
        f"60={_fmt_cell(tag60)}\n"
        f"FixTradeReportID={rid}"
    )


def _log(logger: Any, level: str, msg: str, sanitize_for_logging=None) -> None:
    text = sanitize_for_logging(msg) if sanitize_for_logging else msg
    if logger is not None:
        getattr(logger, level, logger.info)(text)
    print(msg)


def _is_cancel_detail(detail: Dict[str, Any]) -> bool:
    tt = str(detail.get("trade_type") or "").upper()
    mt = str(detail.get("message_type") or "").upper()
    st = str(detail.get("trade_status") or "").upper()
    return tt in _CANCEL_TYPES or mt in _CANCEL_TYPES or st in _CANCEL_STATUS


def _collect_case_rows(ws, testcase_id: str) -> List[Tuple[int, Optional[int], str]]:
    """Excel data rows for this TC ID (first col-A hit, then blank-A continuation until next TC ID)."""
    want = str(testcase_id or "").strip()
    if not want:
        return []
    out: List[Tuple[int, Optional[int], str]] = []
    collecting = False
    max_row = min(int(ws.max_row or 1), 400)
    for row in range(2, max_row + 1):
        raw_a = ws.cell(row, 1).value
        a = str(raw_a).strip() if raw_a is not None and str(raw_a).strip() else ""
        seq = _seq_int(ws.cell(row, 2).value)
        action = str(ws.cell(row, 4).value or "").strip()
        if a:
            if collecting:
                break
            if a == want:
                collecting = True
            else:
                continue
        if not collecting:
            continue
        if seq is None and not action:
            continue
        out.append((row, seq, action))
    return out


def _clear_jk_cells(ws, rows: Iterable[int]) -> List[int]:
    from openpyxl.styles import Font, PatternFill

    cleared: List[int] = []
    for row in rows:
        r = int(row)
        if r < 2:
            continue
        for col in (COL_J, COL_K):
            cell = ws.cell(r, col)
            cell.value = None
            cell.fill = PatternFill()
            cell.font = Font()
        cleared.append(r)
    return cleared


def clear_toe_jk_for_case(
    testcase_id: str,
    logger: Any = None,
    log_prefix: str = "",
    sanitize_for_logging=None,
) -> Dict[str, Any]:
    empty: Dict[str, Any] = {"ok": False, "cleared": []}
    path = resolve_toe_xlsx()
    if not path.is_file():
        _log(logger, "warning", f"{log_prefix} TOE Excel not found: {path}", sanitize_for_logging)
        return dict(empty, reason="xlsx missing")
    try:
        from openpyxl import load_workbook
    except ImportError as e:
        _log(logger, "warning", f"{log_prefix} openpyxl required to clear columns J/K: {e}", sanitize_for_logging)
        return dict(empty, reason="openpyxl missing")
    try:
        wb = load_workbook(path)
        if TOE_SHEET not in wb.sheetnames:
            _log(logger, "warning", f"{log_prefix} Sheet '{TOE_SHEET}' not in {path.name}", sanitize_for_logging)
            return dict(empty, reason="sheet missing")
        ws = wb[TOE_SHEET]
        rows = [r for r, _s, _a in _collect_case_rows(ws, testcase_id)]
        if not rows:
            return {"ok": True, "cleared": [], "reason": "no Excel rows"}
        cleared = _clear_jk_cells(ws, rows)
        wb.save(path)
        _log(
            logger,
            "info",
            f"{log_prefix} Excel columns J and K cleared for rerun ({path.name} {TOE_SHEET}): "
            + ", ".join(f"J{r}/K{r}" for r in cleared),
            sanitize_for_logging,
        )
        return {"ok": True, "cleared": cleared, "path": str(path)}
    except PermissionError:
        _log(
            logger,
            "warning",
            f"{log_prefix} Could not clear columns J/K - close '{path.name}' in Excel and re-run.",
            sanitize_for_logging,
        )
        return dict(empty, reason="xlsx locked")
    except Exception as e:
        _log(logger, "warning", f"{log_prefix} Failed to clear Excel columns J/K: {e}", sanitize_for_logging)
        return dict(empty, reason=str(e))


def _attach_logs(details: List[Dict[str, Any]], logs: List[Dict[str, Any]]) -> None:
    by_fix: Dict[str, Dict[str, Any]] = {}
    by_tran: Dict[str, List[Dict[str, Any]]] = {}
    for lg in logs:
        fid = lg.get("fix_id") or ""
        tid = lg.get("tran_id") or ""
        if fid:
            by_fix[fid] = lg
        if tid:
            by_tran.setdefault(tid, []).append(lg)
    used_fix = set()
    for d in details:
        lg = None
        fid = d.get("fix_id") or ""
        tid = d.get("tran_id") or ""
        if fid and fid in by_fix:
            lg = by_fix[fid]
            used_fix.add(fid)
        elif tid:
            candidates = [x for x in by_tran.get(tid, []) if (x.get("fix_id") or "") not in used_fix]
            if len(candidates) == 1:
                lg = candidates[0]
            elif candidates:
                lg = candidates[0]
            elif by_tran.get(tid):
                lg = by_tran[tid][-1]
        if lg:
            d["tag60"] = lg.get("tag60")
            d["tag1015"] = lg.get("tag1015")
            if not d.get("fix_id") and lg.get("fix_id"):
                d["fix_id"] = lg["fix_id"]


def _pick_detail(remaining: List[Dict[str, Any]], seq: Optional[int], action: str) -> Optional[Dict[str, Any]]:
    act = (action or "").lower()
    if seq is not None:
        for i, d in enumerate(remaining):
            if _seq_int(d.get("tran_id")) == seq:
                return remaining.pop(i)
    if "historic cancel" in act:
        for i, d in enumerate(remaining):
            if _is_cancel_detail(d):
                return remaining.pop(i)
    if re.search(r"\bnew\b", act) and "cancel" not in act and "modify" not in act:
        for i, d in enumerate(remaining):
            if str(d.get("trade_type") or "").upper() == "N":
                return remaining.pop(i)
    if "cancel" in act:
        for i, d in enumerate(remaining):
            if _is_cancel_detail(d):
                return remaining.pop(i)
    return None


def write_toe_excel_jk(
    json_path: Optional[Path],
    testcase_id: str,
    run_state: Optional[Dict[str, Any]],
    logger: Any = None,
    log_prefix: str = "",
    sanitize_for_logging=None,
) -> Dict[str, Any]:
    empty: Dict[str, Any] = {"ok": False, "excel_updated": False, "written": []}
    if not is_toe_sp_ca_ts_json(json_path, testcase_id):
        return dict(empty, reason="not TOE SP_CA_TS")
    rs = run_state or {}
    details = list(rs.get("toe_details") or [])
    logs = list(rs.get("toe_log_tags") or [])
    if not details and not logs:
        return dict(empty, ok=True, reason="no TOE snapshots")

    path = resolve_toe_xlsx()
    if not path.is_file():
        _log(logger, "warning", f"{log_prefix} TOE Excel not found: {path}", sanitize_for_logging)
        return dict(empty, reason="xlsx missing")
    try:
        from openpyxl import load_workbook
        from openpyxl.styles import Alignment
    except ImportError as e:
        _log(logger, "warning", f"{log_prefix} openpyxl required to write columns J/K: {e}", sanitize_for_logging)
        return dict(empty, reason="openpyxl missing")

    _attach_logs(details, logs)
    remaining = list(details)
    wrap = Alignment(horizontal="left", vertical="center", wrap_text=True)

    try:
        wb = load_workbook(path)
        if TOE_SHEET not in wb.sheetnames:
            _log(logger, "warning", f"{log_prefix} Sheet '{TOE_SHEET}' not in {path.name}", sanitize_for_logging)
            return dict(empty, reason="sheet missing")
        ws = wb[TOE_SHEET]
        excel_rows = _collect_case_rows(ws, testcase_id)
        if not excel_rows:
            _log(
                logger,
                "info",
                f"{log_prefix} TOE Excel has no rows for {testcase_id} (JSON-only case); skip J/K",
                sanitize_for_logging,
            )
            return dict(empty, ok=True, reason="no Excel rows")

        row_nums = [r for r, _s, _a in excel_rows]
        _clear_jk_cells(ws, row_nums)
        written: List[str] = []
        for row, seq, action in excel_rows:
            chosen = _pick_detail(remaining, seq, action)
            if chosen is None:
                written.append(f"J{row}/K{row}=<cleared>")
                continue
            j_val = format_toe_j_value(
                chosen.get("asof"),
                chosen.get("fix_transact_time"),
                chosen.get("trade_execution_datetime"),
            )
            k_val = format_toe_k_value(
                chosen.get("fix_id"),
                chosen.get("tag1015"),
                chosen.get("tag60"),
            )
            cell_j = ws.cell(row, COL_J)
            cell_j.value = j_val
            cell_j.alignment = wrap
            cell_k = ws.cell(row, COL_K)
            cell_k.value = k_val
            cell_k.alignment = wrap
            written.append(f"J{row}={j_val} K{row}={k_val}")
        wb.save(path)
        _log(
            logger,
            "info",
            f"{log_prefix} Excel columns J and K updated ({path.name} {TOE_SHEET}): " + "; ".join(written),
            sanitize_for_logging,
        )
        return {"ok": True, "excel_updated": True, "written": written, "path": str(path)}
    except PermissionError:
        _log(
            logger,
            "warning",
            f"{log_prefix} Could not save columns J/K - close '{path.name}' in Excel and re-run.",
            sanitize_for_logging,
        )
        return dict(empty, reason="xlsx locked")
    except Exception as e:
        _log(logger, "warning", f"{log_prefix} Failed to write Excel columns J/K: {e}", sanitize_for_logging)
        return dict(empty, reason=str(e))


def write_toe_excel_jk_once(
    json_path: Optional[Path],
    testcase_id: str,
    run_state: Optional[Dict[str, Any]],
    logger: Any = None,
    log_prefix: str = "",
    sanitize_for_logging=None,
) -> Dict[str, Any]:
    """Write J/K at most once per JSON so master can report after the runner emit."""
    rs = run_state if isinstance(run_state, dict) else None
    if rs and rs.get("toe_excel_written"):
        return rs.get("toe_excel_write") or {"ok": True, "excel_updated": False, "written": []}
    result = write_toe_excel_jk(
        json_path,
        testcase_id,
        run_state,
        logger=logger,
        log_prefix=log_prefix,
        sanitize_for_logging=sanitize_for_logging,
    )
    if rs is not None:
        rs["toe_excel_write"] = result
        rs["toe_excel_written"] = True
    return result or {}
