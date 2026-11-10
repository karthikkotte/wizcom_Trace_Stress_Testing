"""
Log scoping for ``verify_fix_tags``:

- Ignore lines that are part of a **Received response message** block (case-insensitive).
- Prefer outbound validation on lines containing **TradeCaptureReport to be sent is** whose FIX
  payload includes **56=FNRA** (FINRA as tag 56 / CompID on the wire).
- **571** and **572** are both treated as carrying ``FixTradeReportID`` when matching log text to a DB id.

The Rates runner can read the log from the start (``head -n log_head_max_lines``), find the first line
where ``571=<id>`` or ``572=<id>``, and verify on lines ``1 .. anchor + log_lines_after_fix_report_id_anchor``.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

# Defaults for ``verify_fix_tags`` (can override per JSON action).
DEFAULT_VERIFY_TAIL_LINES = 12000
# When scoping by FixTradeReportID: read from start of file with ``head -n …``, find first ``571=`` / ``572=`` match.
DEFAULT_LOG_HEAD_MAX_LINES = 400000
DEFAULT_LOG_LINES_AFTER_FIX_REPORT_ANCHOR = 50
DEFAULT_TRADE_CAPTURE_ANCHOR_RADIUS_LINES = 120
DEFAULT_REQUIRED_SUBSTRING_CONTEXT_LINES_BEFORE = 80
DEFAULT_REQUIRED_SUBSTRING_CONTEXT_LINES_AFTER = 45
DEFAULT_TAG_EXTRACTION_WINDOW_LINES_BEFORE = 250
DEFAULT_TAG_EXTRACTION_WINDOW_LINES_AFTER = 45


def resolve_strict_trade_capture_fnra(
    action: Dict[str, Any],
    log_file: str,
    search_text: str,
) -> bool:
    """
    JSON ``verify_trade_capture_outbound_fnra_only`` when present wins.

    When **unset**, ``trace-gateway.log`` + search text containing **Trade Response** uses non-strict
    matching (lines containing ``search_text``). Strict FNRA TradeCapture mode would miss TRADE RESPONSE
    lines and yields empty candidates / TranID tags NOT found.
    """
    raw = action.get("verify_trade_capture_outbound_fnra_only")
    if raw is not None:
        return bool(raw)
    lg = str(log_file or "").replace("\\", "/").lower()
    st = str(search_text or "").lower()
    if "trace-gateway.log" in lg and "trade response" in st:
        return False
    return True

RECEIVED_RESPONSE_MARKER = "received response message"
DEFAULT_TRADE_CAPTURE_SENTINEL = "TradeCaptureReport to be sent is"
DEFAULT_FNRA_DEST_SUBSTRING = "56=FNRA"


def _iter_571_values_in_text(s: str) -> List[str]:
    """Parse ``571=<value>`` fields from SOH-, pipe-, or bracket-framed log text."""
    return [m.group(1).strip() for m in re.finditer(r"571=([^\x01|\]\r\n]+)", s or "")]


def _iter_572_values_in_text(s: str) -> List[str]:
    """Parse ``572=<value>`` fields (same framing rules as ``571``). Some gateways log report id on 572."""
    return [m.group(1).strip() for m in re.finditer(r"572=([^\x01|\]\r\n]+)", s or "")]


def trade_capture_chunk_matches_fix_report_id(chunk: str, fix_trade_report_id: str) -> bool:
    """True if ``chunk`` carries FIX **571** or **572** equal to ``fix_trade_report_id`` (unique id on wire)."""
    rid = (fix_trade_report_id or "").strip()
    if not rid or not (chunk or "").strip():
        return False
    if f"571={rid}" in chunk or f"572={rid}" in chunk:
        return True
    vals = _iter_571_values_in_text(chunk) + _iter_572_values_in_text(chunk)
    return any(v == rid for v in vals)


def trade_capture_line_matches_fix_report_id(line: str, fix_trade_report_id: str) -> bool:
    """Backward-compatible: treat ``line`` as the full chunk (single physical line)."""
    return trade_capture_chunk_matches_fix_report_id(line or "", fix_trade_report_id)


def find_first_line_index_matching_fix_report_id(
    lines: List[str],
    fix_trade_report_id: str,
) -> Optional[int]:
    """First physical line index (0-based) where ``571`` or ``572`` equals ``fix_trade_report_id`` (with optional next-line join)."""
    rid = str(fix_trade_report_id or "").strip()
    if not rid or not lines:
        return None
    for i, ln in enumerate(lines):
        if line_is_received_response_message(ln):
            continue
        parts: List[str] = [ln]
        if i + 1 < len(lines):
            nxt = lines[i + 1]
            if (
                "TradeCaptureReport to be sent" not in nxt
                and not line_is_received_response_message(nxt)
            ):
                parts.append(nxt)
        if trade_capture_chunk_matches_fix_report_id("\n".join(parts), rid):
            return i
    return None


def slice_log_lines_from_start_through_fix_report_anchor(
    lines: List[str],
    fix_trade_report_id: str,
    *,
    lines_after_anchor: int = DEFAULT_LOG_LINES_AFTER_FIX_REPORT_ANCHOR,
) -> Optional[List[str]]:
    """Return ``lines[0 : anchor + 1 + N]`` when anchor found; else ``None`` (caller may fall back to tail)."""
    idx = find_first_line_index_matching_fix_report_id(lines, fix_trade_report_id)
    if idx is None:
        return None
    n = max(0, int(lines_after_anchor))
    end = min(len(lines), idx + 1 + n)
    return lines[:end]


def trade_capture_candidate_matches_fix_report_id(
    lines: List[str],
    line_index: int,
    fix_trade_report_id: str,
) -> bool:
    """Like ``trade_capture_line_matches_fix_report_id`` but allows FIX ``571`` / ``572`` on the next log line.

    Some gateways split ``TradeCaptureReport to be sent`` and the bracketed FIX across two lines.
    """
    rid = (fix_trade_report_id or "").strip()
    if not rid or not lines or line_index < 0 or line_index >= len(lines):
        return False
    parts: List[str] = [lines[line_index]]
    if line_index + 1 < len(lines):
        nxt = lines[line_index + 1]
        if (
            "TradeCaptureReport to be sent" not in nxt
            and not line_is_received_response_message(nxt)
        ):
            parts.append(nxt)
    return trade_capture_chunk_matches_fix_report_id("\n".join(parts), rid)


def line_is_received_response_message(line: str) -> bool:
    return RECEIVED_RESPONSE_MARKER in (line or "").lower()


def join_log_window_excluding_received(lines: List[str], start: int, end: int) -> str:
    """Concatenate ``lines[start:end]``, dropping any line that looks like a received-response log."""
    parts: List[str] = []
    for j in range(start, end):
        if 0 <= j < len(lines) and not line_is_received_response_message(lines[j]):
            parts.append(lines[j])
    return "\n".join(parts)


def collect_trade_capture_fnra_candidates(
    lines: List[str],
    *,
    trade_capture_sentinel: str,
    dest_compid_substring: str,
    anchor_search_text: Optional[str] = None,
    anchor_radius_lines: int = DEFAULT_TRADE_CAPTURE_ANCHOR_RADIUS_LINES,
) -> List[Tuple[int, str]]:
    """
    Candidate (index, line) pairs: ``trade_capture_sentinel`` and ``dest_compid_substring`` both
    appear on the same physical line, and the line is not a received-response line.

    If ``anchor_search_text`` is set, keep only candidates within ``anchor_radius_lines`` of some
    non–received-response line that contains that substring (e.g. ``FIXTransformation:192``). If
    that narrows to nothing, fall back to the un-narrowed list.
    """
    tc = (trade_capture_sentinel or DEFAULT_TRADE_CAPTURE_SENTINEL).strip()
    dest = (dest_compid_substring or DEFAULT_FNRA_DEST_SUBSTRING).strip()
    base: List[Tuple[int, str]] = [
        (i, ln)
        for i, ln in enumerate(lines)
        if tc in ln and dest in ln and not line_is_received_response_message(ln)
    ]
    ast = (anchor_search_text or "").strip()
    if not ast:
        return base
    anchors = [
        i
        for i, ln in enumerate(lines)
        if ast in ln and not line_is_received_response_message(ln)
    ]
    if not anchors:
        return base
    r = max(0, int(anchor_radius_lines))
    narrowed = [(i, ln) for i, ln in base if any(abs(i - a) <= r for a in anchors)]
    return narrowed if narrowed else base
