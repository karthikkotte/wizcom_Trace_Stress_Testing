"""Write GEM regression Excel columns L (field details) and P (Pass/Fail).

Column L = Python Verification - DB -- Actual -- Automated
  Pass, or which field(s) failed (not a bare Fail).
Column P = Results
  Pass or Fail, derived from column L.
On rerun, previous L and P values for the case's K rows are cleared then re-inserted.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

EXCEL_K_ROW_RE = re.compile(r"Excel\s+K(\d+)", re.I)
GEM_SHEET = "Gem_Regression"
COL_L = 12  # Python Verification - DB -- Actual -- Automated
COL_P = 16  # Results

_DEFAULT_XLSX = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\app_Input\testcases"
    r"\Gem_Regression - Native Trace.xlsx"
)
_REL_CANDIDATES = (
    Path("app_Input/testcases/Gem_Regression - Native Trace.xlsx"),
)


def resolve_gem_regression_xlsx() -> Path:
    env = os.environ.get("TRACE_GEM_REGRESSION_XLSX", "").strip()
    if env:
        return Path(env)
    for rel in _REL_CANDIDATES:
        p = Path.cwd() / rel
        if p.is_file():
            return p.resolve()
    return _DEFAULT_XLSX


def parse_excel_k_row(title: str) -> Optional[int]:
    """Return Excel row N from a title like 'Python Verification (Excel K4) NEW'."""
    m = EXCEL_K_ROW_RE.search(title or "")
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


def collect_excel_k_rows_from_steps(steps: Optional[Sequence[Any]]) -> List[int]:
    """Excel K rows referenced by JSON step titles (unique, first-seen order)."""
    rows: List[int] = []
    seen = set()
    for step in steps or []:
        if not isinstance(step, dict):
            continue
        title = step.get("title") or step.get("description") or ""
        row = parse_excel_k_row(str(title))
        if row and row >= 2 and row not in seen:
            seen.add(row)
            rows.append(row)
    return rows


def begin_excel_k_step(run_state: Optional[Dict[str, Any]], title: str) -> Optional[int]:
    if run_state is None:
        return None
    row = parse_excel_k_row(title)
    run_state["current_excel_k_row"] = row
    run_state["excel_k_had_assert"] = False
    return row


def record_excel_k_assert(
    run_state: Optional[Dict[str, Any]],
    passed: bool,
    detail: Optional[str] = None,
) -> None:
    if not run_state:
        return
    row = run_state.get("current_excel_k_row")
    if not row:
        return
    run_state["excel_k_had_assert"] = True
    results = run_state.setdefault("excel_k_results", {})
    key = int(row)
    if not passed:
        results[key] = False
        text = str(detail).strip() if detail else ""
        if text:
            details = run_state.setdefault("excel_k_fail_details", {})
            lst = details.setdefault(key, [])
            if text not in lst:
                lst.append(text)
    else:
        results.setdefault(key, True)


def finish_excel_k_step(run_state: Optional[Dict[str, Any]], *, failed: bool = False) -> None:
    if not run_state:
        return
    row = run_state.get("current_excel_k_row")
    results = run_state.setdefault("excel_k_results", {})
    if row:
        key = int(row)
        if failed:
            results[key] = False
            details = run_state.setdefault("excel_k_fail_details", {})
            if not details.get(key):
                details.setdefault(key, []).append("step failed")
        elif run_state.get("excel_k_had_assert"):
            results.setdefault(key, True)
    run_state["current_excel_k_row"] = None
    run_state["excel_k_had_assert"] = False


def excel_k_pass_fail_counts(run_state: Optional[Dict[str, Any]]) -> tuple[int, int]:
    results = (run_state or {}).get("excel_k_results") or {}
    passed = 0
    failed = 0
    for ok in results.values():
        if ok:
            passed += 1
        else:
            failed += 1
    return passed, failed


def format_excel_l_value(ok: bool, details: Optional[Iterable[str]] = None) -> str:
    if ok:
        return "Pass"
    parts = [str(d).strip() for d in (details or []) if str(d).strip()]
    if parts:
        return " | ".join(parts)
    return "Fail"


def _log(logger: Any, level: str, msg: str, sanitize_for_logging=None) -> None:
    text = sanitize_for_logging(msg) if sanitize_for_logging else msg
    if logger is not None:
        getattr(logger, level, logger.info)(text)
    print(msg)


def _clear_lp_cells(ws, rows: Iterable[int]) -> List[int]:
    """Blank L and P (and fills) for data rows. Returns rows actually cleared."""
    from openpyxl.styles import Font, PatternFill

    cleared: List[int] = []
    for row in rows:
        r = int(row)
        if r < 2:
            continue
        for col in (COL_L, COL_P):
            cell = ws.cell(r, col)
            cell.value = None
            cell.fill = PatternFill()
            cell.font = Font()
        cleared.append(r)
    return cleared


def clear_gem_regression_lp_rows(
    rows: Sequence[int],
    logger: Any = None,
    log_prefix: str = "",
    sanitize_for_logging=None,
) -> Dict[str, Any]:
    """Remove previous Column L and P values for the given Excel K rows before a rerun."""
    empty = {"ok": False, "cleared": []}
    unique_rows = sorted({int(r) for r in rows if int(r) >= 2})
    if not unique_rows:
        return {"ok": True, "cleared": [], "reason": "no K rows"}

    path = resolve_gem_regression_xlsx()
    if not path.is_file():
        _log(logger, "warning", f"{log_prefix} Gem Regression Excel not found: {path}", sanitize_for_logging)
        return dict(empty, reason="xlsx missing")

    try:
        from openpyxl import load_workbook
        from openpyxl.styles import Font, PatternFill
    except ImportError as e:
        _log(logger, "warning", f"{log_prefix} openpyxl required to clear columns L/P: {e}", sanitize_for_logging)
        return dict(empty, reason="openpyxl missing")

    try:
        wb = load_workbook(path)
        if GEM_SHEET not in wb.sheetnames:
            _log(logger, "warning", f"{log_prefix} Sheet '{GEM_SHEET}' not in {path.name}", sanitize_for_logging)
            return dict(empty, reason="sheet missing")
        ws = wb[GEM_SHEET]
        cleared = _clear_lp_cells(ws, unique_rows)
        wb.save(path)
        _log(
            logger,
            "info",
            f"{log_prefix} Excel columns L and P cleared for rerun ({path.name}): "
            + ", ".join(f"L{r}/P{r}" for r in cleared),
            sanitize_for_logging,
        )
        return {"ok": True, "cleared": cleared, "path": str(path)}
    except PermissionError:
        _log(
            logger,
            "warning",
            f"{log_prefix} Could not clear columns L/P - close '{path.name}' in Excel and re-run.",
            sanitize_for_logging,
        )
        return dict(empty, reason="xlsx locked")
    except Exception as e:
        _log(logger, "warning", f"{log_prefix} Failed to clear Excel columns L/P: {e}", sanitize_for_logging)
        return dict(empty, reason=str(e))


def write_gem_regression_k_results(
    run_state: Optional[Dict[str, Any]],
    logger: Any = None,
    log_prefix: str = "",
    sanitize_for_logging=None,
) -> Dict[str, Any]:
    """Clear then write column L (Pass or failed-field details) and column P (Pass/Fail)."""
    empty = {"ok": False, "excel_updated": False, "excel_pass": 0, "excel_fail": 0, "written": []}
    if not run_state:
        return dict(empty, reason="no run_state")
    results = run_state.get("excel_k_results") or {}
    fail_details = run_state.get("excel_k_fail_details") or {}
    planned = [int(r) for r in (run_state.get("excel_k_planned_rows") or []) if int(r) >= 2]
    excel_pass, excel_fail = excel_k_pass_fail_counts(run_state)
    rows_to_touch = sorted(set(int(r) for r in results) | set(planned))
    if not rows_to_touch:
        return {
            "ok": True,
            "excel_updated": False,
            "excel_pass": 0,
            "excel_fail": 0,
            "written": [],
            "reason": "no K rows",
        }

    path = resolve_gem_regression_xlsx()
    if not path.is_file():
        _log(logger, "warning", f"{log_prefix} Gem Regression Excel not found: {path}", sanitize_for_logging)
        return dict(empty, excel_pass=excel_pass, excel_fail=excel_fail, reason="xlsx missing")

    try:
        from openpyxl import load_workbook
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError as e:
        _log(logger, "warning", f"{log_prefix} openpyxl required to write columns L/P: {e}", sanitize_for_logging)
        return dict(empty, excel_pass=excel_pass, excel_fail=excel_fail, reason="openpyxl missing")

    pass_font = Font(color="006100", bold=True)
    fail_font = Font(color="9C0006", bold=True)
    pass_fill = PatternFill("solid", fgColor="C6EFCE")
    fail_fill = PatternFill("solid", fgColor="FFC7CE")
    pass_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
    fail_align_l = Alignment(horizontal="left", vertical="center", wrap_text=True)
    fail_align_p = Alignment(horizontal="center", vertical="center", wrap_text=True)

    try:
        wb = load_workbook(path)
        if GEM_SHEET not in wb.sheetnames:
            _log(logger, "warning", f"{log_prefix} Sheet '{GEM_SHEET}' not in {path.name}", sanitize_for_logging)
            return dict(empty, excel_pass=excel_pass, excel_fail=excel_fail, reason="sheet missing")
        ws = wb[GEM_SHEET]
        _clear_lp_cells(ws, rows_to_touch)
        written = []
        for row in rows_to_touch:
            if row not in results:
                written.append(f"L{row}=<cleared> P{row}=<cleared>")
                continue
            ok = bool(results[row])
            l_value = format_excel_l_value(ok, fail_details.get(row) or [])
            p_value = "Pass" if ok else "Fail"

            cell_l = ws.cell(row, COL_L)
            cell_l.value = l_value
            cell_l.font = pass_font if ok else fail_font
            cell_l.fill = pass_fill if ok else fail_fill
            cell_l.alignment = pass_align if ok else fail_align_l

            cell_p = ws.cell(row, COL_P)
            cell_p.value = p_value
            cell_p.font = pass_font if ok else fail_font
            cell_p.fill = pass_fill if ok else fail_fill
            cell_p.alignment = fail_align_p

            written.append(f"L{row}={l_value} P{row}={p_value}")
        wb.save(path)
        _log(
            logger,
            "info",
            f"{log_prefix} Excel columns L and P updated ({path.name}): " + ", ".join(written),
            sanitize_for_logging,
        )
        return {
            "ok": True,
            "excel_updated": True,
            "excel_pass": excel_pass,
            "excel_fail": excel_fail,
            "written": written,
            "path": str(path),
        }
    except PermissionError:
        _log(
            logger,
            "warning",
            f"{log_prefix} Could not save columns L/P - close '{path.name}' in Excel and re-run.",
            sanitize_for_logging,
        )
        return dict(empty, excel_pass=excel_pass, excel_fail=excel_fail, reason="xlsx locked")
    except Exception as e:
        _log(logger, "warning", f"{log_prefix} Failed to write Excel columns L/P: {e}", sanitize_for_logging)
        return dict(empty, excel_pass=excel_pass, excel_fail=excel_fail, reason=str(e))
