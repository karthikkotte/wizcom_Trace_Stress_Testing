"""
Write LLM run summaries into Commission_Cases.xlsx (sheet Commission - FUSION - Treasury), column T (LLM Analysis).

When a testcase has multiple Tran IDs, the workbook is **opened once**, rows are written **in Tran numeric order**
(1 then 2), then **saved once**. A separate open/save per Tran can reload the xlsx and **strip ``CellRichText``**
(red/bold FIX tags in column Q) for the first Tran row.

Lookup row by StarsID (or JSON file / first-row headers) matching testcase_id or JSON stem.
When ``llm_runs`` include ``tran_id`` (same as TRACE ``id_ver_fo`` / workbook Tran ID in column C),
writes column T on the row where StarsID matches **and** column C equals that Tran ID.

SELECT / verify snapshots are stored under ``run_state["commission_workbook_snapshots_by_tran"][tran_id]`` so
TranID=1 and TranID=2 each keep their own column P–W data through the testcase; ``resolve_workbook_snapshot_for_tran``
returns a deep copy for embedding in each LLM run.

For two outbound FIX lines on the same Tran (e.g. historic cancel then new), JSON may set
``workbook_fix_log_q_row_below`` on the **second** verify. When the sheet has a **FixTradeReportID** (or
571) column, each leg is written to the row whose that cell contains the matching id (e.g. row 35 for
``TS20260513000003:3``, row 36 for ``TS20260513000004:3``). If the stored snapshot id is missing, tag
**571** is parsed from the FIX text so a TradeCapture on ``...04:3`` still targets the row whose template
shows ``04:3``, not the first Tran row.

For **TS-Agency-Fusion-001** with workbook **Tran ID = 3**, row selection also follows ``TRACE_DETAILS.TradeType``
from the SELECT snapshot: **X** → row **35**, **N** → row **36** (override with
``TRACE_COMMISSION_AF001_T3_ROW_X`` / ``TRACE_COMMISSION_AF001_T3_ROW_N``). When both outbound legs are
present (``fix_log_line_row_below``), rows **35** and **36** are used for the first and second FIX when both
rows match Stars + testcase + Tran 3.

Otherwise the second FIX falls back to column Q on **row+1** below the primary Tran row.

Override path with env TRACE_COMMISSION_CASES_XLSX.

For sheet ``Commission - FUSION - Treasury``, rows are updated only when the Stars ID cell matches the
configured allowlist (Prin/Agency Fusion TS rows). Override list via env
``TRACE_COMMISSION_FUSION_TREASURY_STARS_IDS`` (comma-separated); set
``TRACE_COMMISSION_FUSION_TREASURY_DISABLE_STARS_FILTER=1`` to disable filtering.
"""
from __future__ import annotations

import copy
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple, Union

EXCEL_MAX_CELL = 32767
SHEET_NAME = "Commission - FUSION - Treasury"

# Rows on Commission - FUSION - Treasury are written only when Stars ID equals one of these (unless disabled via env).
COMMISSION_FUSION_TREASURY_STARS_IDS_DEFAULT: FrozenSet[str] = frozenset(
    {
        "TS-Prin-Fusion-001",
        "TS-Prin-Fusion-002",
        "TS-Prin-Fusion-003",
        "TS-Agency-Fusion-001",
        "TS-Agency-Fusion-002",
        "TS-Agency-Fusion-003",
    }
)
LLM_ANALYSIS_COL = 20  # Column T
COL_P_SQL = 16  # TRACE_DETAILS-style fields
COL_Q_FIX_LOG = 17
COL_U_TAGS_12_13 = 21
COL_V_TAG_22034 = 22
COL_W_TAG_22016 = 23
COL_X_LLM_PASS = 24
TRAN_ID_COL_DEFAULT = 3  # Column C (Tran ID) when header map has no Tran column

# First-row SELECT keys pushed to column P (workbook)
SQL_SNAPSHOT_KEYS = (
    "CPID",
    "ReportingPartyCapacity",
    "BuyerCommission",
    "SellerCommission",
    "NoRemunerationIndicator",
    "TradeType",
    "FixTradeReportID",
)

# ``Commission - FUSION - Treasury`` template for TS-Agency-Fusion-001, Tran ID 3: TradeType X → physical row
# 35, TradeType N → row 36; dual outbound (cancel + new) uses rows 35 and 36 when both rows match the testcase.
# Override with env ``TRACE_COMMISSION_AF001_T3_ROW_X`` / ``TRACE_COMMISSION_AF001_T3_ROW_N`` (integers).
AGENCY_FUSION_001_TRAN3_STARS_ID = "TS-Agency-Fusion-001"


def _agency_fusion_001_tran3_row_x_n() -> Tuple[int, int]:
    def _one(name: str, default: int) -> int:
        raw = os.environ.get(name, "").strip()
        if not raw:
            return default
        try:
            return int(raw)
        except ValueError:
            return default

    return _one("TRACE_COMMISSION_AF001_T3_ROW_X", 35), _one("TRACE_COMMISSION_AF001_T3_ROW_N", 36)

_DEFAULT_ABS = Path(r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Comission_Norem\Commission_Cases.xlsx")
_REL_CANDIDATES = (Path("json/Comission_Norem/Commission_Cases.xlsx"),)


def resolve_commission_cases_workbook_path() -> Path:
    env = os.environ.get("TRACE_COMMISSION_CASES_XLSX", "").strip()
    if env:
        return Path(env)
    for rel in _REL_CANDIDATES:
        p = Path.cwd() / rel
        if p.is_file():
            return p.resolve()
    return _DEFAULT_ABS


def _norm_header(h: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(h or "").lower())


def _header_map_row1(ws) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for cell in ws[1]:
        if cell.value is None:
            continue
        key = _norm_header(cell.value)
        if key and key not in out:
            out[key] = int(cell.column)
    return out


def _pick_stars_column(hmap: Dict[str, int]) -> Optional[int]:
    for k, col in hmap.items():
        if k in ("starsid", "starsreferenceid", "starstradeid", "starsreference"):
            return col
        if "stars" in k and "id" in k:
            return col
    return None


def _pick_json_file_column(hmap: Dict[str, int]) -> Optional[int]:
    for k, col in hmap.items():
        if "json" in k and ("file" in k or "name" in k or "path" in k):
            return col
    return None


def _candidate_keys(testcase_id: str, json_file_path: Path) -> Set[str]:
    stem = json_file_path.stem if json_file_path.suffix else json_file_path.name
    fn = json_file_path.name
    s: Set[str] = set()
    for x in (testcase_id, stem, fn, f"{stem}.json"):
        t = str(x).strip()
        if t:
            s.add(t)
            s.add(t.lower())
    return s


def _cell_matches(val: Any, candidates_lc: Set[str]) -> bool:
    if val is None:
        return False
    t = str(val).strip()
    if not t:
        return False
    return t in candidates_lc or t.lower() in candidates_lc


def _pick_tran_id_column(hmap: Dict[str, int]) -> int:
    """Workbook Tran ID (id_ver_fo) column — prefer header match, else column C."""
    for k, col in hmap.items():
        if k in ("tranid", "trannumber", "idverfo", "verfo"):
            return col
        if "tran" in k and "id" in k:
            return col
    return TRAN_ID_COL_DEFAULT


def _env_flag_disabled(name: str) -> bool:
    v = os.environ.get(name, "").strip().lower()
    return v in ("1", "true", "yes", "on")


def fusion_treasury_stars_allowlist() -> Optional[Set[str]]:
    """
    Stars IDs permitted for updates on ``Commission - FUSION - Treasury``.

    Returns ``None`` when filtering is disabled (all matching rows may be updated, legacy behavior).
    """
    if _env_flag_disabled("TRACE_COMMISSION_FUSION_TREASURY_DISABLE_STARS_FILTER"):
        return None
    raw = os.environ.get("TRACE_COMMISSION_FUSION_TREASURY_STARS_IDS", "").strip()
    if raw:
        return {p.strip() for p in raw.split(",") if p.strip()}
    return set(COMMISSION_FUSION_TREASURY_STARS_IDS_DEFAULT)


def row_stars_allowed_for_fusion_treasury_update(
    ws,
    row: int,
    stars_col: Optional[int],
    allowlist: Optional[Set[str]],
) -> bool:
    """If ``allowlist`` is set, require Stars column (with merge-up inherit) to be in that set."""
    if allowlist is None:
        return True
    if not stars_col:
        return True
    sv = ws.cell(row=row, column=stars_col).value
    if sv is None or (isinstance(sv, str) and not str(sv).strip()):
        sv = _inherit_cell_up(ws, row, stars_col)
    s = str(sv).strip() if sv is not None else ""
    return s in allowlist


def resolve_tran_id_for_llm_workbook(
    action: Dict[str, Any],
    trade_context: Dict[str, Any],
) -> Optional[str]:
    """
    Tran ID for workbook column C = TRACE id_ver_fo for this LLM step.
    JSON may set trade_context.id_ver_fo / tran_id, action.xlsx_tran_id, or embed id_ver_fo=N in phase text.
    """
    ac = action if isinstance(action, dict) else {}
    tc = trade_context if isinstance(trade_context, dict) else {}
    for v in (
        ac.get("xlsx_tran_id"),
        ac.get("workbook_tran_id"),
        tc.get("id_ver_fo"),
        tc.get("tran_id"),
        tc.get("TranID"),
    ):
        if v is None:
            continue
        s = str(v).strip()
        if s:
            return s
    for txt in (tc.get("phase"), tc.get("checkpoint"), tc.get("description"), tc.get("notes")):
        if not txt:
            continue
        s = str(txt)
        m = re.search(r"id_ver_fo\s*=\s*(\d+)", s, re.IGNORECASE)
        if m:
            return m.group(1)
        m = re.search(r"\bTranID\s*=\s*(\d+)", s, re.IGNORECASE)
        if m:
            return m.group(1)
    return None


def _tran_cell_matches(cell_val: Any, tran_id: str) -> bool:
    want = str(tran_id).strip()
    if not want:
        return False
    if cell_val is None:
        return False
    try:
        if int(float(str(cell_val).strip())) == int(float(want)):
            return True
    except (TypeError, ValueError):
        pass
    return str(cell_val).strip() == want


# Workbook row scans: many sheets place StarsID / JSON path past column 20 (e.g. row 252).
_SCAN_COLS_CAP = 200


def _scan_col_limit(ws) -> int:
    return min(max(int(ws.max_column or 1), 1), _SCAN_COLS_CAP)


def _inherit_cell_up(ws, row: int, col: Optional[int], max_up: int = 30) -> Any:
    """If ``row,col`` is empty (e.g. merged-down from a header row), return first non-empty value walking upward."""
    if not col or row < 2:
        return None
    low = max(2, row - max_up)
    for r in range(row, low - 1, -1):
        v = ws.cell(row=r, column=col).value
        if v is not None and str(v).strip():
            return v
    return None


def _row_matches_testcase_keys(
    ws,
    row: int,
    stars_col: Optional[int],
    json_col: Optional[int],
    candidates_lc: Set[str],
    scan_cols: int,
) -> bool:
    if stars_col:
        sv = ws.cell(row=row, column=stars_col).value
        if sv is None or (isinstance(sv, str) and not str(sv).strip()):
            sv = _inherit_cell_up(ws, row, stars_col)
        if _cell_matches(sv, candidates_lc):
            return True
    if json_col:
        jv = ws.cell(row=row, column=json_col).value
        if jv is None or (isinstance(jv, str) and not str(jv).strip()):
            jv = _inherit_cell_up(ws, row, json_col)
        if _cell_matches(jv, candidates_lc):
            return True
    for c in range(1, scan_cols + 1):
        if _cell_matches(ws.cell(row=row, column=c).value, candidates_lc):
            return True
    return False


def _find_row_by_stars_and_tran(
    ws,
    testcase_id: str,
    json_file_path: Path,
    tran_id: str,
    *,
    fusion_stars_allowlist: Optional[Set[str]] = None,
) -> Optional[int]:
    """Row where testcase matches (Stars / JSON / scan) AND Tran ID column equals ``tran_id``."""
    al = fusion_stars_allowlist if fusion_stars_allowlist is not None else fusion_treasury_stars_allowlist()
    hmap = _header_map_row1(ws)
    stars_col = _pick_stars_column(hmap)
    json_col = _pick_json_file_column(hmap)
    tran_col = _pick_tran_id_column(hmap)
    raw = _candidate_keys(testcase_id, json_file_path)
    candidates_lc = {x.lower() for x in raw if x}
    scan_cols = _scan_col_limit(ws)
    max_row = ws.max_row or 1
    for row in range(2, max_row + 1):
        if not _row_matches_testcase_keys(ws, row, stars_col, json_col, candidates_lc, scan_cols):
            continue
        if _tran_cell_matches(ws.cell(row=row, column=tran_col).value, tran_id):
            if not row_stars_allowed_for_fusion_treasury_update(ws, row, stars_col, al):
                continue
            return row
    return None


def _normalize_tran_id_key(tid: Any) -> Optional[str]:
    """Excel / JSON may use 2, '2', or 2.0 — normalize to canonical digit string for grouping and row lookup."""
    if tid is None:
        return None
    s = str(tid).strip()
    if not s:
        return None
    try:
        return str(int(float(s)))
    except (ValueError, TypeError):
        return s


def _find_row_by_stars_and_tran_with_sibling_fallback(
    ws,
    testcase_id: str,
    json_file_path: Path,
    tran_id: str,
    *,
    fusion_stars_allowlist: Optional[Set[str]] = None,
) -> Optional[int]:
    """
    Like ``_find_row_by_stars_and_tran``, but if no exact Tran match and ``tran_id`` is an integer > 1,
    search rows below the row for ``tran_id - 1`` that still belong to the same testcase (and same StarsID
    when that column is present) and have Tran column equal to ``tran_id``.
    """
    al = fusion_stars_allowlist if fusion_stars_allowlist is not None else fusion_treasury_stars_allowlist()
    want = _normalize_tran_id_key(tran_id)
    if not want:
        return None
    direct = _find_row_by_stars_and_tran(
        ws, testcase_id, json_file_path, want, fusion_stars_allowlist=al
    )
    if direct is not None:
        return direct
    try:
        n = int(want)
    except ValueError:
        return None
    if n <= 1:
        return None
    prev = str(n - 1)
    anchor = _find_row_by_stars_and_tran(
        ws, testcase_id, json_file_path, prev, fusion_stars_allowlist=al
    )
    if anchor is None:
        return None
    hmap = _header_map_row1(ws)
    stars_col = _pick_stars_column(hmap)
    json_col = _pick_json_file_column(hmap)
    tran_col = _pick_tran_id_column(hmap)
    raw = _candidate_keys(testcase_id, json_file_path)
    candidates_lc = {x.lower() for x in raw if x}
    scan_cols = _scan_col_limit(ws)
    max_row = ws.max_row or 1
    anchor_stars = ws.cell(row=anchor, column=stars_col).value if stars_col else None
    anchor_stars_s = str(anchor_stars).strip() if anchor_stars is not None else ""

    for row in range(anchor + 1, min(anchor + 60, max_row) + 1):
        if row > max_row:
            break
        if not _row_matches_testcase_keys(ws, row, stars_col, json_col, candidates_lc, scan_cols):
            continue
        if stars_col and anchor_stars_s:
            cur = ws.cell(row=row, column=stars_col).value
            if cur is None or (isinstance(cur, str) and not str(cur).strip()):
                cur = _inherit_cell_up(ws, row, stars_col)
            cur_s = str(cur).strip() if cur is not None else ""
            if cur_s and cur_s != anchor_stars_s:
                continue
        if _tran_cell_matches(ws.cell(row=row, column=tran_col).value, want):
            if not row_stars_allowed_for_fusion_treasury_update(ws, row, stars_col, al):
                continue
            return row
    return None


def _find_row_on_sheet(
    ws,
    testcase_id: str,
    json_file_path: Path,
    *,
    fusion_stars_allowlist: Optional[Set[str]] = None,
) -> Optional[int]:
    al = fusion_stars_allowlist if fusion_stars_allowlist is not None else fusion_treasury_stars_allowlist()
    hmap = _header_map_row1(ws)
    stars_col = _pick_stars_column(hmap)
    json_col = _pick_json_file_column(hmap)
    raw = _candidate_keys(testcase_id, json_file_path)
    candidates_lc = {x.lower() for x in raw if x}

    max_row = ws.max_row or 1
    for row in range(2, max_row + 1):
        if stars_col and _cell_matches(ws.cell(row=row, column=stars_col).value, candidates_lc):
            if row_stars_allowed_for_fusion_treasury_update(ws, row, stars_col, al):
                return row
            continue
        if json_col and _cell_matches(ws.cell(row=row, column=json_col).value, candidates_lc):
            if row_stars_allowed_for_fusion_treasury_update(ws, row, stars_col, al):
                return row
            continue

    scan_cols = _scan_col_limit(ws)
    for row in range(2, max_row + 1):
        for c in range(1, scan_cols + 1):
            if _cell_matches(ws.cell(row=row, column=c).value, candidates_lc):
                if row_stars_allowed_for_fusion_treasury_update(ws, row, stars_col, al):
                    return row
                break
    return None


def _pick_workbook_fix_trade_report_column(hmap: Dict[str, int]) -> Optional[int]:
    """Column used to map each outbound leg to a physical row (e.g. ``FixTradeReportID``, ``571``)."""
    for k, col in hmap.items():
        if k == "571" or k.startswith("571"):
            return col
        if "fixtradereportid" in k:
            return col
        if "fixtrade" in k and "report" in k:
            return col
    return None


def _workbook_cell_matches_fix_report_id(cell_val: Any, fix_report_id: str) -> bool:
    fid = (fix_report_id or "").strip()
    if not fid:
        return False
    s = str(cell_val or "").strip()
    if not s:
        return False
    return fid in s


def _extract_571_fix_trade_report_id_from_text(text: str) -> Optional[str]:
    """Last ``571=`` in ``text`` (handles multi-line workbook excerpts). Used to map Q to the correct sheet row."""
    if not (text or "").strip():
        return None
    found = re.findall(r"(?:^|\|)571=([^|\]\r\n]+)", text)
    if not found:
        return None
    v = str(found[-1]).strip()
    return v or None


def _is_ts_agency_fusion_001_case(testcase_id: str, json_file_path: Path) -> bool:
    keys = {str(k).lower() for k in _candidate_keys(testcase_id, json_file_path)}
    return "ts-agency-fusion-001" in keys


def _sql_trade_type_letter_x_or_n(snap: Dict[str, Any]) -> Optional[str]:
    """TRACE ``TradeType`` for workbook row choice: ``X`` / ``x`` → row 35 leg; ``N`` → row 36 leg."""
    row = snap.get("sql_row") if isinstance(snap.get("sql_row"), dict) else {}
    tt = _row_get_ci(row, "TradeType")
    if tt is None:
        return None
    s = str(tt).strip().upper()
    if not s:
        return None
    if s in ("X", "N"):
        return s
    if s[0] in ("X", "N"):
        return s[0]
    return None


def _workbook_row_matches_fusion_case_tran_and_stars(
    ws,
    row: int,
    testcase_id: str,
    json_file_path: Path,
    tran_id: str,
    stars_id_required: str,
) -> bool:
    al = fusion_treasury_stars_allowlist()
    hmap = _header_map_row1(ws)
    stars_col = _pick_stars_column(hmap)
    json_col = _pick_json_file_column(hmap)
    tran_col = _pick_tran_id_column(hmap)
    raw = _candidate_keys(testcase_id, json_file_path)
    candidates_lc = {x.lower() for x in raw if x}
    scan_cols = _scan_col_limit(ws)
    if not _row_matches_testcase_keys(ws, row, stars_col, json_col, candidates_lc, scan_cols):
        return False
    if not _tran_cell_matches(ws.cell(row=row, column=tran_col).value, tran_id):
        return False
    if not row_stars_allowed_for_fusion_treasury_update(ws, row, stars_col, al):
        return False
    if stars_col:
        sid = ws.cell(row=row, column=stars_col).value
        if sid is None or (isinstance(sid, str) and not str(sid).strip()):
            sid = _inherit_cell_up(ws, row, stars_col)
        if str(sid or "").strip() != stars_id_required:
            return False
    return True


def _find_row_by_stars_tran_and_fix_report_id(
    ws,
    testcase_id: str,
    json_file_path: Path,
    tran_id: str,
    fix_report_id: str,
    *,
    fusion_stars_allowlist: Optional[Set[str]] = None,
) -> Optional[int]:
    """Like ``_find_row_by_stars_and_tran`` but requires workbook FixTradeReportID / 571 column to contain ``fix_report_id``."""
    al = fusion_stars_allowlist if fusion_stars_allowlist is not None else fusion_treasury_stars_allowlist()
    hmap = _header_map_row1(ws)
    stars_col = _pick_stars_column(hmap)
    json_col = _pick_json_file_column(hmap)
    tran_col = _pick_tran_id_column(hmap)
    fix_col = _pick_workbook_fix_trade_report_column(hmap)
    if not fix_col:
        return None
    raw = _candidate_keys(testcase_id, json_file_path)
    candidates_lc = {x.lower() for x in raw if x}
    scan_cols = _scan_col_limit(ws)
    max_row = ws.max_row or 1
    for row in range(2, max_row + 1):
        if not _row_matches_testcase_keys(ws, row, stars_col, json_col, candidates_lc, scan_cols):
            continue
        if not _tran_cell_matches(ws.cell(row=row, column=tran_col).value, tran_id):
            continue
        if not row_stars_allowed_for_fusion_treasury_update(ws, row, stars_col, al):
            continue
        fv = ws.cell(row=row, column=fix_col).value
        if _workbook_cell_matches_fix_report_id(fv, fix_report_id):
            return row
    return None


def resolve_workbook_dual_fix_write_rows(
    ws,
    testcase_id: str,
    json_file_path: Path,
    tran_id: str,
    snap: Dict[str, Any],
) -> Tuple[Optional[int], Optional[int]]:
    """
    Primary Tran row for column T + first FIX in Q, and optional second row for ``fix_log_line_row_below``.

    When ``snap`` includes ``workbook_fix_trade_report_id_main`` / ``workbook_fix_trade_report_id_row_below``
    and the sheet has a FixTradeReportID (or 571) column, each leg targets the row whose that cell contains
    the id (so cancel vs new can land on rows 35 and 36 even if Tran ID repeats). Parsed ``571`` from the
    FIX excerpt wins over a stale snapshot id so the row matches the wire. For **TS-Agency-Fusion-001** with
    Tran ID **3**, rows follow ``TRACE_DETAILS.TradeType``: **X** → template row 35, **N** → row 36; dual
    outbound (``fix_log_line_row_below``) forces rows **35** then **36** when both rows match the testcase.
    Otherwise the second leg uses ``main_row + 1``.
    """
    al = fusion_treasury_stars_allowlist()
    hmap = _header_map_row1(ws)
    fix_col = _pick_workbook_fix_trade_report_column(hmap)
    base = _find_row_by_stars_and_tran_with_sibling_fallback(
        ws, testcase_id, json_file_path, tran_id, fusion_stars_allowlist=al
    )
    if base is None:
        return None, None
    fl_main = str(snap.get("fix_log_line") or "")
    rb = str(snap.get("fix_log_line_row_below") or "").strip()
    main_from_log = _extract_571_fix_trade_report_id_from_text(fl_main)
    row2_from_log = _extract_571_fix_trade_report_id_from_text(rb) if rb else None
    main_id_snap = str(snap.get("workbook_fix_trade_report_id_main") or "").strip()
    row2_id_snap = str(snap.get("workbook_fix_trade_report_id_row_below") or "").strip()
    # Prefer 571 from the actual FIX text so column Q lands on the template row for that report id.
    main_id = (main_from_log or main_id_snap).strip()
    row2_id = (row2_from_log or row2_id_snap).strip()

    main_row = base
    if fix_col and main_id:
        hit = _find_row_by_stars_tran_and_fix_report_id(
            ws, testcase_id, json_file_path, tran_id, main_id, fusion_stars_allowlist=al
        )
        if hit is not None:
            main_row = hit

    second_row: Optional[int] = None
    if rb:
        if fix_col and row2_id:
            hit2 = _find_row_by_stars_tran_and_fix_report_id(
                ws, testcase_id, json_file_path, tran_id, row2_id, fusion_stars_allowlist=al
            )
            if hit2 is not None and hit2 != main_row:
                second_row = hit2
        if second_row is None:
            second_row = main_row + 1

    # TS-Agency-Fusion-001 + Tran 3: template rows 35 (TradeType X) and 36 (N); dual outbound uses 35 then 36.
    if _is_ts_agency_fusion_001_case(testcase_id, json_file_path) and (_normalize_tran_id_key(tran_id) or "") == "3":
        r_x, r_n = _agency_fusion_001_tran3_row_x_n()
        stars_req = AGENCY_FUSION_001_TRAN3_STARS_ID
        if rb:
            ok_x = _workbook_row_matches_fusion_case_tran_and_stars(
                ws, r_x, testcase_id, json_file_path, tran_id, stars_req
            )
            ok_n = _workbook_row_matches_fusion_case_tran_and_stars(
                ws, r_n, testcase_id, json_file_path, tran_id, stars_req
            )
            if ok_x and ok_n:
                main_row, second_row = r_x, r_n
        else:
            letter = _sql_trade_type_letter_x_or_n(snap)
            if letter == "X" and _workbook_row_matches_fusion_case_tran_and_stars(
                ws, r_x, testcase_id, json_file_path, tran_id, stars_req
            ):
                main_row = r_x
            elif letter == "N" and _workbook_row_matches_fusion_case_tran_and_stars(
                ws, r_n, testcase_id, json_file_path, tran_id, stars_req
            ):
                main_row = r_n

    return main_row, second_row


def _row_get_ci(row: Dict[str, Any], key: str) -> Any:
    """Case-insensitive key lookup for pyodbc row dicts."""
    if not row:
        return None
    if key in row:
        return row[key]
    lk = key.lower()
    for k, v in row.items():
        if str(k).lower() == lk:
            return v
    return None


def _tran_id_from_trace_select_row(first_row: Dict[str, Any]) -> Optional[str]:
    v = _row_get_ci(first_row, "TranID")
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def store_commission_workbook_select_snapshot(
    run_state: Optional[Dict[str, Any]],
    first_row: Optional[Dict[str, Any]],
    tran_id: Optional[str] = None,
) -> None:
    """Store first SELECT row fields used for Commission_Cases column P, keyed by TRACE TranID / id_ver_fo."""
    if run_state is None or not first_row:
        return
    tid = None
    if tran_id is not None and str(tran_id).strip():
        tid = _normalize_tran_id_key(tran_id)
    if not tid:
        tid = _tran_id_from_trace_select_row(first_row)
    sql_row = {k: _row_get_ci(first_row, k) for k in SQL_SNAPSHOT_KEYS}
    if tid:
        by = run_state.setdefault("commission_workbook_snapshots_by_tran", {})
        ent = by.setdefault(str(tid), {})
        ent["sql_row"] = sql_row
        run_state["commission_workbook_snapshot"] = copy.deepcopy(ent)
    else:
        snap = run_state.setdefault("commission_workbook_snapshot", {})
        snap["sql_row"] = sql_row


def resolve_workbook_snapshot_for_tran(
    run_state: Optional[Dict[str, Any]],
    tran_id: Optional[str],
) -> Dict[str, Any]:
    """
    Deep copy of the workbook snapshot for this Tran ID (id_ver_fo) for embedding in ``llm_runs`` / xlsx P–W.
    Prefers ``commission_workbook_snapshots_by_tran[tid]``; falls back to legacy ``commission_workbook_snapshot``.
    """
    rs = run_state or {}
    nk = _normalize_tran_id_key(tran_id) if tran_id is not None else None
    tid = nk if nk else (str(tran_id).strip() if tran_id is not None and str(tran_id).strip() else "")
    by = rs.get("commission_workbook_snapshots_by_tran")
    if tid and isinstance(by, dict):
        ent = by.get(tid)
        if isinstance(ent, dict) and ent:
            return copy.deepcopy(ent)
    snap = rs.get("commission_workbook_snapshot")
    return copy.deepcopy(snap) if isinstance(snap, dict) else {}


# Between two FIX log excerpts in the same workbook column Q cell (optional; prefer ``workbook_fix_log_q_row_below``).
WORKBOOK_FIX_LOG_BLANK_LINES_BETWEEN_EXCERPTS = 3


def store_commission_workbook_verify_snapshot(
    run_state: Optional[Dict[str, Any]],
    *,
    fix_log_line: str,
    extracted: Dict[str, Optional[str]],
    fix_22016: Optional[str],
    tags: Any,
    expected_tags: Any,
    tran_id: Optional[str] = None,
    append_fix_log: bool = False,
    fix_log_q_row_below: bool = False,
    fix_trade_report_id: Optional[str] = None,
) -> None:
    """Store FIX log line + parsed tags for columns Q and U–W (after verify_fix_tags), keyed by Tran ID when set.

    When ``fix_log_q_row_below`` is true (second verify, e.g. New after Cancel), the excerpt is stored in
    ``fix_log_line_row_below`` / ``fix_extracted_row_below`` and written to column **Q** on **row+1** below the
    Tran row; the main ``fix_log_line`` is left unchanged (first verify = cancel).

    When ``append_fix_log`` is true and a prior ``fix_log_line`` exists for the same Tran ID, the new excerpt is
    appended after ``WORKBOOK_FIX_LOG_BLANK_LINES_BETWEEN_EXCERPTS`` blank lines in the **same** cell (legacy).
    If both flags were set, ``fix_log_q_row_below`` wins and ``append_fix_log`` is ignored.
    """
    if run_state is None:
        return
    if fix_log_q_row_below:
        append_fix_log = False
    fe = {
        "12": extracted.get("12") if isinstance(extracted, dict) else None,
        "13": extracted.get("13") if isinstance(extracted, dict) else None,
        "22034": extracted.get("22034") if isinstance(extracted, dict) else None,
        "22016": fix_22016,
    }
    ht: Set[str] = set()
    if isinstance(expected_tags, dict):
        ht |= {str(k).strip() for k in expected_tags if str(k).strip()}
    if isinstance(tags, (list, tuple)):
        ht |= {str(t).strip() for t in tags if str(t).strip()}
    # Side (54) + NoRem (22034) are always emphasized in column Q when present on the wire;
    # verify ``tags`` lists sometimes omit 54 even though the log contains it.
    ht.update({"54", "22034"})
    tid = _normalize_tran_id_key(tran_id) if tran_id is not None and str(tran_id).strip() else ""

    spacer = "\n" * (WORKBOOK_FIX_LOG_BLANK_LINES_BETWEEN_EXCERPTS + 1)
    ht_sorted = sorted(ht, key=lambda z: (int(z) if str(z).isdigit() else 999, str(z)))

    def _apply_row_below(ent: Dict[str, Any]) -> None:
        nv = (fix_log_line or "").strip()
        if not nv:
            return
        ent["fix_log_line_row_below"] = nv
        ent["fix_extracted_row_below"] = fe
        ent["highlight_tags_row_below"] = list(ht_sorted)
        fid2 = str(fix_trade_report_id or "").strip()
        if fid2:
            ent["workbook_fix_trade_report_id_row_below"] = fid2

    def _apply_to(ent: Dict[str, Any]) -> None:
        ent.pop("fix_log_line_row_below", None)
        ent.pop("fix_extracted_row_below", None)
        ent.pop("highlight_tags_row_below", None)
        ent.pop("workbook_fix_trade_report_id_row_below", None)
        prev = str(ent.get("fix_log_line") or "").strip()
        new = (fix_log_line or "").strip()
        if append_fix_log and prev and new:
            merged = prev + spacer + new
        elif append_fix_log and new and not prev:
            merged = new
        elif append_fix_log and prev and not new:
            merged = prev
        else:
            merged = fix_log_line or ""
        ent["fix_log_line"] = merged
        ent["fix_extracted"] = fe
        ent["highlight_tags"] = list(ht_sorted)
        fid_m = str(fix_trade_report_id or "").strip()
        if fid_m:
            ent["workbook_fix_trade_report_id_main"] = fid_m
        elif not append_fix_log:
            ent.pop("workbook_fix_trade_report_id_main", None)

    if tid:
        by = run_state.setdefault("commission_workbook_snapshots_by_tran", {})
        ent = by.setdefault(tid, {})
        if fix_log_q_row_below:
            _apply_row_below(ent)
        else:
            _apply_to(ent)
        run_state["commission_workbook_snapshot"] = copy.deepcopy(ent)
    else:
        snap = run_state.setdefault("commission_workbook_snapshot", {})
        if fix_log_q_row_below:
            _apply_row_below(snap)
        else:
            _apply_to(snap)


def _fmt_na(val: Any) -> str:
    if val is None:
        return "NA"
    s = str(val).strip()
    return s if s else "NA"


def format_commission_column_p(snapshot: Optional[Dict[str, Any]]) -> str:
    row = (snapshot or {}).get("sql_row") or {}
    lines = [
        f"CPID={_fmt_na(_row_get_ci(row, 'CPID'))}",
        f"ReportingPartyCapacity={_fmt_na(_row_get_ci(row, 'ReportingPartyCapacity'))}",
        f"BuyerCommission={_fmt_na(_row_get_ci(row, 'BuyerCommission'))}",
        f"SellerCommission={_fmt_na(_row_get_ci(row, 'SellerCommission'))}",
        f"NoRemunerationIndicator={_fmt_na(_row_get_ci(row, 'NoRemunerationIndicator'))}",
        f"TradeType={_fmt_na(_row_get_ci(row, 'TradeType'))}",
        f"FixTradeReportID={_fmt_na(_row_get_ci(row, 'FixTradeReportID'))}",
    ]
    return "\n".join(lines)


def format_commission_column_u(fix_extracted: Optional[Dict[str, Any]]) -> str:
    ex = fix_extracted or {}
    return f"12 = {_fmt_na(ex.get('12'))}   ;    13 = {_fmt_na(ex.get('13'))}"


def format_commission_column_v(fix_extracted: Optional[Dict[str, Any]]) -> str:
    ex = fix_extracted or {}
    v = ex.get("22034")
    if v is None or str(v).strip() == "":
        return "NA"
    return f"22034={str(v).strip()}"


def format_commission_column_w(fix_extracted: Optional[Dict[str, Any]]) -> str:
    ex = fix_extracted or {}
    v = ex.get("22016")
    if v is None or str(v).strip() == "":
        return "NA"
    return f"22016={str(v).strip()}"


def format_commission_column_x_llm(all_pass: bool) -> str:
    return "Pass" if all_pass else "Fail"


def _fix_log_display_for_excel_cell(text: str) -> str:
    """
    Excel XML rejects ASCII control characters (e.g. FIX SOH ``\\x01``).
    Replace SOH with ``|`` for display; strip other C0 controls except tab/newline/CR.

    Normalize common Unicode stand-ins for FIX separators so tag highlighting regexes match
    (some gateways/logs use fullwidth ``｜`` / ``＝``).
    """
    t = text.replace("\x01", "|")
    t = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", t)
    # Fullwidth / box-drawing variants → ASCII for ``|tag=value`` parsing
    t = t.replace("\uff5c", "|").replace("\u2502", "|")
    t = t.replace("\uff1d", "=")
    return t


def _fix_tag_pattern_pipe() -> re.Pattern:
    """
    Tag=value segments after SOH was replaced by ``|``.

    Also match tags at **start of a line** (common when the workbook stores
    ``<marker line>\\n<FIX body>`` and the FIX body begins with ``54=`` without a
    leading pipe). ``re.MULTILINE`` makes ``^`` match after each newline.
    """
    return re.compile(r"(?:^|\|)(\d+)=([^|\r\n]*)", re.MULTILINE)


def build_column_q_rich_or_plain(
    fix_log_line: str,
    highlight_tags: Any,
) -> Union[str, Any]:
    """
    Rich text: bold red for each ``|tag=value`` segment (FIX SOH shown as ``|``) whose tag is in
    ``highlight_tags``. Falls back to plain string if openpyxl rich text is unavailable.
    """
    raw = (fix_log_line or "").strip()
    if not raw:
        return "(no FIX log line captured)"
    text = _fix_log_display_for_excel_cell(raw)
    if len(text) > EXCEL_MAX_CELL - 500:
        text = text[: EXCEL_MAX_CELL - 520] + "\n... (truncated)"
    ht: Set[str] = set()
    if isinstance(highlight_tags, (list, tuple)):
        ht = {str(x).strip() for x in highlight_tags if str(x).strip()}
    if not ht:
        return text
    try:
        from openpyxl.cell.rich_text import CellRichText, TextBlock
        from openpyxl.cell.text import InlineFont
    except ImportError:
        return text
    # Explicit fonts + colors: some Excel builds render rich runs invisible if defaults are missing.
    normal = InlineFont(rFont="Calibri", sz=11)
    hi = InlineFont(rFont="Calibri", sz=11, b=True, color="FF0000")
    pat = _fix_tag_pattern_pipe()
    parts: List[Any] = []
    pos = 0
    for m in pat.finditer(text):
        if m.start() > pos:
            parts.append(TextBlock(normal, text[pos : m.start()]))
        chunk = m.group(0)
        tag = m.group(1)
        if tag in ht:
            parts.append(TextBlock(hi, chunk))
        else:
            parts.append(TextBlock(normal, chunk))
        pos = m.end()
    if pos < len(text):
        parts.append(TextBlock(normal, text[pos:]))
    if not parts:
        return text
    return CellRichText(*parts)


def write_commission_workbook_trace_columns(
    ws,
    row: int,
    snapshot: Optional[Dict[str, Any]],
    llm_all_pass: bool,
    *,
    second_fix_row: Optional[int] = None,
) -> None:
    """Columns P, Q, U, V, W, X from snapshot + aggregate LLM pass for the row.

    When ``second_fix_row`` is set (dual outbound FIX with FixTradeReportID row mapping), column Q for the
    second leg is written there instead of ``row + 1``. Column P (SQL snapshot) is copied to that row when
    it differs from ``row`` so the second physical line matches the first row's layout.
    """
    snap = snapshot if isinstance(snapshot, dict) else {}
    ws.cell(row=row, column=COL_P_SQL, value=format_commission_column_p(snap))
    qval = build_column_q_rich_or_plain(
        str(snap.get("fix_log_line") or ""),
        snap.get("highlight_tags") or [],
    )
    cell_q = ws.cell(row=row, column=COL_Q_FIX_LOG)
    cell_q.value = qval
    fe = snap.get("fix_extracted") if isinstance(snap.get("fix_extracted"), dict) else {}
    ws.cell(row=row, column=COL_U_TAGS_12_13, value=format_commission_column_u(fe))
    ws.cell(row=row, column=COL_V_TAG_22034, value=format_commission_column_v(fe))
    ws.cell(row=row, column=COL_W_TAG_22016, value=format_commission_column_w(fe))
    ws.cell(row=row, column=COL_X_LLM_PASS, value=format_commission_column_x_llm(llm_all_pass))

    rb = str(snap.get("fix_log_line_row_below") or "").strip()
    if rb:
        row_q2 = second_fix_row if second_fix_row is not None else row + 1
        # Twin Tran rows (e.g. 35 + 36): second leg gets Q/U–W for the new FIX; mirror P + same SQL snapshot
        # and LLM column T are applied from the caller so row 36 matches the filled layout of row 35.
        if row_q2 != row:
            ws.cell(row=row_q2, column=COL_P_SQL, value=format_commission_column_p(snap))
        ht2 = snap.get("highlight_tags_row_below") or snap.get("highlight_tags") or []
        q2 = build_column_q_rich_or_plain(rb, ht2)
        ws.cell(row=row_q2, column=COL_Q_FIX_LOG, value=q2)
        fe2 = snap.get("fix_extracted_row_below") if isinstance(snap.get("fix_extracted_row_below"), dict) else {}
        ws.cell(row=row_q2, column=COL_U_TAGS_12_13, value=format_commission_column_u(fe2))
        ws.cell(row=row_q2, column=COL_V_TAG_22034, value=format_commission_column_v(fe2))
        ws.cell(row=row_q2, column=COL_W_TAG_22016, value=format_commission_column_w(fe2))
        ws.cell(row=row_q2, column=COL_X_LLM_PASS, value=format_commission_column_x_llm(llm_all_pass))


def _write_agency_fusion_001_tran3_fix_report_id_column(
    ws,
    testcase_id: str,
    json_file_path: Path,
    tid: str,
    main_row: int,
    second_fix_row: Optional[int],
    snap: Dict[str, Any],
) -> None:
    """Fill workbook FixTradeReportID / 571 column for TS-Agency-Fusion-001 Tran 3 from SQL or FIX ``571``."""
    if not _is_ts_agency_fusion_001_case(testcase_id, json_file_path):
        return
    if (_normalize_tran_id_key(tid) or "") != "3":
        return
    fc = _pick_workbook_fix_trade_report_column(_header_map_row1(ws))
    if not fc:
        return
    sql = snap.get("sql_row") if isinstance(snap.get("sql_row"), dict) else {}
    fl = str(snap.get("fix_log_line") or "")
    rb = str(snap.get("fix_log_line_row_below") or "").strip()
    if second_fix_row is not None and second_fix_row != main_row and rb:
        v1 = _extract_571_fix_trade_report_id_from_text(fl) or _row_get_ci(sql, "FixTradeReportID")
        v2 = _extract_571_fix_trade_report_id_from_text(rb) or _row_get_ci(sql, "FixTradeReportID")
        if v1 and str(v1).strip():
            ws.cell(row=main_row, column=fc, value=str(v1).strip())
        if v2 and str(v2).strip():
            ws.cell(row=second_fix_row, column=fc, value=str(v2).strip())
        return
    v = _row_get_ci(sql, "FixTradeReportID") or _extract_571_fix_trade_report_id_from_text(fl)
    if v and str(v).strip():
        ws.cell(row=main_row, column=fc, value=str(v).strip())


def _write_llm_tran_group_to_workbook_row(
    ws,
    rs: Dict[str, Any],
    testcase_id: str,
    json_file_path: Path,
    tid: str,
    group: List[Dict[str, Any]],
    log: logging.Logger,
    log_prefix: str,
    path: Path,
) -> bool:
    """Write column T + trace columns P–X for one Tran ID row. Returns False if no row matched."""
    tran_col = _pick_tran_id_column(_header_map_row1(ws))
    stub = dict(rs)
    stub["llm_runs"] = group
    text = build_llm_analysis_text(stub, testcase_id, json_file_path.name)
    text = f"Tran ID (id_ver_fo): {tid}\n\n" + text
    if len(text) > EXCEL_MAX_CELL:
        text = text[: EXCEL_MAX_CELL - 40] + "\n... (truncated for Excel cell limit)"
    llm_all_pass = all(r.get("passed") for r in group)
    snap_merged = _workbook_snapshot_for_llm_group(rs, group)
    main_row, second_fix_row = resolve_workbook_dual_fix_write_rows(
        ws, testcase_id, json_file_path, tid, snap_merged
    )
    if main_row is None:
        hint = (
            f"(add a row: same StarsID as this testcase, Tran ID column = {tid!r}; "
            f"often the row immediately under Tran {int(tid) - 1})"
            if str(tid).isdigit() and int(tid) > 1
            else f"(add a row with StarsID + Tran ID={tid!r})"
        )
        al = fusion_treasury_stars_allowlist()
        if al:
            hint += (
                " Stars ID must match Fusion Treasury allowlist (TS-Prin-Fusion-00[1-3], TS-Agency-Fusion-00[1-3]) "
                "or set TRACE_COMMISSION_FUSION_TREASURY_DISABLE_STARS_FILTER=1."
            )
        log.info(
            sanitize_optional(
                f"{log_prefix} No workbook row for testcase_id={testcase_id!r} "
                f"Tran ID (col {tran_col})={tid!r} in {path.name}. {hint}"
            )
        )
        return False
    ws.cell(row=main_row, column=LLM_ANALYSIS_COL, value=text)
    write_commission_workbook_trace_columns(
        ws, main_row, snap_merged, llm_all_pass, second_fix_row=second_fix_row
    )
    _write_agency_fusion_001_tran3_fix_report_id_column(
        ws, testcase_id, json_file_path, tid, main_row, second_fix_row, snap_merged
    )
    if (
        second_fix_row is not None
        and second_fix_row != main_row
        and str(snap_merged.get("fix_log_line_row_below") or "").strip()
    ):
        ws.cell(row=second_fix_row, column=LLM_ANALYSIS_COL, value=text)
    used_fallback = _find_row_by_stars_and_tran(ws, testcase_id, json_file_path, tid) is None
    fb = " (sibling row below Tran " + str(int(tid) - 1) + ")" if used_fallback and str(tid).isdigit() else ""
    q_extra = ""
    if str(snap_merged.get("fix_log_line_row_below") or "").strip():
        r2 = second_fix_row if second_fix_row is not None else main_row + 1
        q_extra = f"; column Q second FIX row {r2}"
    log.info(
        sanitize_optional(
            f"{log_prefix} Queued row {main_row} Tran ID={tid} (col {tran_col}){fb}{q_extra} for single workbook save"
        )
    )
    print(
        f"{log_prefix} Commission_Cases.xlsx: row {main_row} Tran ID={tid} (column {tran_col}){fb}{q_extra} — staged (batch save)"
    )
    return True


def _workbook_snapshot_for_llm_group(
    rs: Dict[str, Any],
    group: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Prefer snapshot from the last LLM run in the group; merge highlight tag lists from all runs."""
    tid_key: Optional[str] = _normalize_tran_id_key(group[0].get("tran_id")) if group else None

    snap: Dict[str, Any] = {}
    for r in reversed(group):
        ws = r.get("workbook_snapshot")
        if isinstance(ws, dict) and ws:
            snap = dict(ws)
            break
    if not snap:
        g = rs.get("commission_workbook_snapshot")
        snap = dict(g) if isinstance(g, dict) else {}

    # Embedded LLM snapshots can miss ``fix_log_line`` (e.g. ``resolve_workbook_snapshot_for_tran`` fell
    # back to an empty global copy). Prefer canonical verify data for this Tran ID.
    canon: Optional[Dict[str, Any]] = None
    if tid_key:
        by = rs.get("commission_workbook_snapshots_by_tran")
        if isinstance(by, dict):
            c = by.get(tid_key)
            if isinstance(c, dict) and c:
                canon = c
    if canon:
        cl = str(canon.get("fix_log_line") or "").strip()
        if cl:
            snap["fix_log_line"] = str(canon.get("fix_log_line") or "")
        crb = str(canon.get("fix_log_line_row_below") or "").strip()
        if crb:
            snap["fix_log_line_row_below"] = str(canon.get("fix_log_line_row_below") or "")
        fe0 = snap.get("fix_extracted")
        if not isinstance(fe0, dict) or not fe0:
            fe1 = canon.get("fix_extracted")
            if isinstance(fe1, dict) and fe1:
                snap["fix_extracted"] = copy.deepcopy(fe1)
        feb0 = snap.get("fix_extracted_row_below")
        if not isinstance(feb0, dict) or not feb0:
            feb1 = canon.get("fix_extracted_row_below")
            if isinstance(feb1, dict) and feb1:
                snap["fix_extracted_row_below"] = copy.deepcopy(feb1)
        h2c = canon.get("highlight_tags_row_below")
        if isinstance(h2c, (list, tuple)) and h2c:
            snap["highlight_tags_row_below"] = [str(x).strip() for x in h2c if str(x).strip()]
        wbm = str(canon.get("workbook_fix_trade_report_id_main") or "").strip()
        if wbm:
            snap["workbook_fix_trade_report_id_main"] = wbm
        wbr = str(canon.get("workbook_fix_trade_report_id_row_below") or "").strip()
        if wbr:
            snap["workbook_fix_trade_report_id_row_below"] = wbr
        csr = canon.get("sql_row")
        if isinstance(csr, dict) and csr:
            prev = snap.get("sql_row") if isinstance(snap.get("sql_row"), dict) else {}
            snap["sql_row"] = {**dict(prev), **csr}

    ht: Set[str] = {str(x).strip() for x in (snap.get("highlight_tags") or []) if str(x).strip()}
    if canon:
        ht |= {str(x).strip() for x in (canon.get("highlight_tags") or []) if str(x).strip()}
    for r in group:
        ws = r.get("workbook_snapshot")
        if isinstance(ws, dict):
            ht |= {str(x).strip() for x in (ws.get("highlight_tags") or []) if str(x).strip()}
            wl = str(ws.get("fix_log_line") or "").strip()
            if wl and not str(snap.get("fix_log_line") or "").strip():
                snap["fix_log_line"] = wl
    ht.update({"54", "22034"})
    if ht:
        snap["highlight_tags"] = sorted(ht, key=lambda z: (int(z) if str(z).isdigit() else 999, str(z)))
    return snap


def _find_sheet(wb) -> Optional[Any]:
    want = SHEET_NAME.strip().lower()
    for name in wb.sheetnames:
        if str(name).strip().lower() == want:
            return wb[name]
    return None


def build_llm_analysis_text(
    run_state: Optional[Dict[str, Any]],
    testcase_id: str,
    json_filename: str,
) -> str:
    """LLM response excerpts only for Excel column T (no RUN SUMMARY). ``testcase_id`` / ``json_filename`` for future use."""
    _ = testcase_id, json_filename
    rs = run_state or {}
    excerpts = [
        (r.get("response_excerpt") or "").strip()
        for r in rs.get("llm_runs") or []
        if (r.get("response_excerpt") or "").strip()
    ]
    out = "\n\n".join(excerpts) if excerpts else "(no LLM validation output)"
    if len(out) > EXCEL_MAX_CELL:
        out = out[: EXCEL_MAX_CELL - 40] + "\n... (truncated for Excel cell limit)"
    return out


def _open_apply_save_close_commission_workbook(
    path: Path,
    log: logging.Logger,
    log_prefix: str,
    apply_fn,
) -> bool:
    """
    One LLM xlsx transaction: open workbook, run ``apply_fn(ws)`` (return True if cells changed),
    save to ``path``, then close. For multiple Tran IDs, ``apply_fn`` should update all rows in one pass
    so column Q ``CellRichText`` survives a single save.
    """
    wb = None
    try:
        from openpyxl import load_workbook
    except ImportError:
        log.warning(
            sanitize_optional(
                f"{log_prefix} openpyxl not installed; skip Commission_Cases.xlsx update "
                "(pip install openpyxl)"
            )
        )
        return False

    try:
        wb = load_workbook(path, read_only=False, keep_vba=False)
        ws = _find_sheet(wb)
        if ws is None:
            log.warning(
                sanitize_optional(
                    f"{log_prefix} Sheet {SHEET_NAME!r} not found in {path.name}; sheets={wb.sheetnames!r}"
                )
            )
            return False
        if not apply_fn(ws):
            return False
        wb.save(path)
        return True
    except PermissionError as e:
        log.warning(sanitize_optional(f"{log_prefix} Cannot save workbook (file in use?): {e}"))
        return False
    except Exception as e:
        log.warning(sanitize_optional(f"{log_prefix} Commission_Cases.xlsx update failed: {e}"))
        return False
    finally:
        if wb is not None:
            try:
                wb.close()
            except Exception:
                pass


def write_commission_cases_llm_runs_to_workbook(
    json_file_path: Path,
    testcase_id: str,
    run_state: Optional[Dict[str, Any]],
    log: logging.Logger,
    log_prefix: str = "",
) -> bool:
    """
    For each Tran ID group in ``llm_runs``, write columns T and P–X on the matching workbook row.

    All Tran rows for this testcase are written in **one** workbook session (Tran 1, then Tran 2, …) and the file
    is saved once, so Excel/openpyxl does not reload and lose ``CellRichText`` on column Q for earlier Tran rows.

    If no run has ``tran_id``, falls back to a single row update (same as ``write_commission_cases_llm_analysis``).
    """
    rs = run_state or {}
    runs = list(rs.get("llm_runs") or [])
    if not runs:
        return False

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for r in runs:
        tid = r.get("tran_id")
        nk = _normalize_tran_id_key(tid)
        if nk is None:
            continue
        grouped.setdefault(nk, []).append(r)

    if not grouped:
        full = build_llm_analysis_text(rs, testcase_id, json_file_path.name)
        return write_commission_cases_llm_analysis(
            json_file_path, testcase_id, full, log, log_prefix, run_state=rs
        )

    path = resolve_commission_cases_workbook_path()
    if not path.is_file():
        log.info(
            sanitize_optional(
                f"{log_prefix} Commission cases workbook not found at {path}; skip LLM Analysis column update"
            )
        )
        return False

    tids_sorted = sorted(grouped.keys(), key=lambda x: (int(x) if str(x).isdigit() else 999, str(x)))

    def _apply_all_tran_rows(ws) -> bool:
        wrote_any = False
        for tid in tids_sorted:
            grp = grouped[tid]
            if _write_llm_tran_group_to_workbook_row(
                ws, rs, testcase_id, json_file_path, tid, grp, log, log_prefix, path
            ):
                wrote_any = True
        if wrote_any:
            log.info(
                sanitize_optional(
                    f"{log_prefix} Saving {path.name} after Tran ID row(s): {', '.join(tids_sorted)} "
                    f"(one workbook open, writes in Tran order, one save — keeps column Q rich text for all)"
                )
            )
            print(
                f"{log_prefix} Commission_Cases.xlsx: Tran order [{', '.join(tids_sorted)}] → single save"
            )
        return wrote_any

    return _open_apply_save_close_commission_workbook(path, log, log_prefix, _apply_all_tran_rows)


def write_commission_cases_llm_analysis(
    json_file_path: Path,
    testcase_id: str,
    llm_analysis_text: str,
    log: logging.Logger,
    log_prefix: str = "",
    run_state: Optional[Dict[str, Any]] = None,
) -> bool:
    """
    Update column T (LLM Analysis) on the matched row: open workbook, update cell, save, close.
    When ``run_state`` is provided, also writes columns P, Q, U, V, W, X (TRACE + FIX + LLM pass).
    """
    path = resolve_commission_cases_workbook_path()
    if not path.is_file():
        log.info(
            sanitize_optional(
                f"{log_prefix} Commission cases workbook not found at {path}; skip LLM Analysis column update"
            )
        )
        return False

    text = (llm_analysis_text or "").strip()
    if len(text) > EXCEL_MAX_CELL:
        text = text[: EXCEL_MAX_CELL - 40] + "\n... (truncated for Excel cell limit)"

    def _apply(ws) -> bool:
        row = _find_row_on_sheet(ws, testcase_id, json_file_path)
        if row is None:
            extra = ""
            al = fusion_treasury_stars_allowlist()
            if al:
                extra = (
                    " Row Stars ID must be on Fusion Treasury allowlist "
                    "(TS-Prin-Fusion-001..003, TS-Agency-Fusion-001..003), "
                    "or set TRACE_COMMISSION_FUSION_TREASURY_DISABLE_STARS_FILTER=1."
                )
            log.info(
                sanitize_optional(
                    f"{log_prefix} No row matched StarsID/JSON columns for testcase_id={testcase_id!r} "
                    f"file={json_file_path.name!r} in {path.name}.{extra}"
                )
            )
            return False
        ws.cell(row=row, column=LLM_ANALYSIS_COL, value=text)
        rs_opt = run_state or {}
        runs = list(rs_opt.get("llm_runs") or [])
        llm_all_pass = all(r.get("passed") for r in runs) if runs else False
        snap = rs_opt.get("commission_workbook_snapshot")
        write_commission_workbook_trace_columns(
            ws, row, snap if isinstance(snap, dict) else {}, llm_all_pass
        )
        log.info(
            sanitize_optional(
                f"{log_prefix} Wrote LLM Analysis (column T) row {row} in {path.name} "
                f"for testcase_id={testcase_id!r} — workbook saved and closed"
            )
        )
        print(
            f"{log_prefix} Commission_Cases.xlsx: LLM Analysis updated row {row} ({path}); file saved and closed"
        )
        return True

    return _open_apply_save_close_commission_workbook(path, log, log_prefix, _apply)


def sanitize_optional(text: str) -> str:
    """ASCII-safe for loggers that dislike emoji."""
    rep = {"✅": "[PASS]", "❌": "[FAIL]", "🕒": "[TIME]", "→": "->"}
    out = text
    for a, b in rep.items():
        out = out.replace(a, b)
    return out
