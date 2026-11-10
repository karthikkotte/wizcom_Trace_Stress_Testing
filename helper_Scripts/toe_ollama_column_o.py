"""Fill Trace_TOE_Change.xlsx column O from TOE_Change.md via Ollama.

Ollama does not fine-tune from the markdown. This script sends TOE_Change.md (no mermaid)
as the chat SYSTEM prompt and columns J/K (plus As-Of / expected action) as the user message,
then writes the model verdict into column O on sheet TOE.

Close Trace_TOE_Change.xlsx before running.

  ollama create toe-change-logic -f Original_Testcases\\Logic_and_md_files\\TOE_Change\\Modelfile
  python helper_Scripts\\toe_ollama_column_o.py

Env: TRACE_TOE_OLLAMA_MODEL, TRACE_TOE_CHANGE_XLSX, TRACE_LLM_ANALYSIS_LOG_DIR
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

_HELPER = Path(__file__).resolve().parent
_REPO = _HELPER.parent
if str(_HELPER) not in sys.path:
    sys.path.insert(0, str(_HELPER))

from llm_commission_validation import (  # noqa: E402
    MODEL_STAGE1,
    OLLAMA_BASE_URL,
    _get_llm_sidecar_logger,
    call_ollama,
)
from toe_excel_result import resolve_toe_xlsx  # noqa: E402

TOE_SHEET = "TOE"
COL_O = 15
O_HEADER = "LLM Verification (Correction vs Rebook)"
CUSTOM_MODEL = "toe-change-logic"
TOE_MD = _REPO / "Original_Testcases" / "Logic_and_md_files" / "TOE_Change" / "TOE_Change.md"
TC_ID_RE = re.compile(r"^DT-[\w.]+$", re.I)
MERMAID_RE = re.compile(r"```mermaid.*?```", re.S)

USER_TASK = (
    "Score this TRACE TOE run against the SYSTEM TOE Change rules (T / T-1 / T-2 / T+1). "
    "Decide CORRECTION vs REBOOK for this action. Compare expected As-Of (column C) and "
    "Expected Gateway Action with observed column J (As-Of / FixTransactTime / "
    "TradeExecutionDateTime) and column K (1015 / 60 / FixTradeReportID). "
    "First line MUST be: VERDICT: MATCH   or   VERDICT: MISMATCH "
    "Then 3-6 short lines: expected outcome, observed As-Of vs 1015, CORRECTION or REBOOK, reason. "
    "If J and K are empty, say VERDICT: MISMATCH and that Python did not fill J/K."
)


def spec_without_mermaid(text: str) -> str:
    return MERMAID_RE.sub("", text or "").strip()


def load_spec() -> str:
    if not TOE_MD.is_file():
        raise FileNotFoundError(f"TOE spec not found: {TOE_MD}")
    return spec_without_mermaid(TOE_MD.read_text(encoding="utf-8"))


def ollama_tags(base_url: str, timeout: int = 8) -> List[str]:
    url = f"{base_url.rstrip('/')}/api/tags"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as e:
        raise SystemExit(
            f"Ollama is not reachable at {base_url} ({e}). Start Ollama, then retry."
        ) from e
    names: List[str] = []
    for m in body.get("models") or []:
        name = str((m or {}).get("name") or "").strip()
        if name:
            names.append(name)
    return names


def pick_model(requested: Optional[str], tags: List[str]) -> str:
    env = (os.environ.get("TRACE_TOE_OLLAMA_MODEL") or "").strip()
    want = (requested or env or "").strip()
    if want:
        return want
    stems = {t.split(":")[0] for t in tags}
    full = set(tags)
    if CUSTOM_MODEL in full or f"{CUSTOM_MODEL}:latest" in full or CUSTOM_MODEL in stems:
        for t in tags:
            if t == CUSTOM_MODEL or t.startswith(CUSTOM_MODEL + ":"):
                return t
        return CUSTOM_MODEL
    return MODEL_STAGE1


def _cell(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def iter_case_rows(ws) -> Iterator[Dict[str, Any]]:
    """Yield NEW/CORR/CANCEL-style rows for each DT-* testcase id (same grouping as J/K)."""
    current_id: Optional[str] = None
    for row in ws.iter_rows(min_row=2, max_col=15):
        excel_row = row[0].row
        a = _cell(row[0].value)
        seq = row[1].value
        action = _cell(row[3].value)
        if a:
            if TC_ID_RE.match(a):
                current_id = a
            else:
                current_id = None
                continue
        if not current_id:
            continue
        if seq is None and not action:
            continue
        yield {
            "excel_row": excel_row,
            "testcase_id": current_id,
            "seq": seq,
            "as_of": _cell(row[2].value),
            "action": action,
            "trade_date": _cell(row[4].value) if len(row) > 4 else "",
            "exec_time": _cell(row[5].value) if len(row) > 5 else "",
            "scenario": _cell(row[6].value) if len(row) > 6 else "",
            "expected_gateway": _cell(row[7].value) if len(row) > 7 else "",
            "column_J": _cell(row[9].value) if len(row) > 9 else "",
            "column_K": _cell(row[10].value) if len(row) > 10 else "",
        }


def build_user_prompt(case: Dict[str, Any]) -> str:
    context = {
        "testcase_id": case["testcase_id"],
        "seq": case["seq"],
        "action": case["action"],
        "expected_as_of": case["as_of"],
        "trade_date": case["trade_date"],
        "transaction_execution_time": case["exec_time"],
        "scenario": case["scenario"],
        "expected_gateway_action": case["expected_gateway"],
        "column_J": case["column_J"],
        "column_K": case["column_K"],
    }
    return (
        "## Python run to score\n\n"
        f"```json\n{json.dumps(context, indent=2, default=str)}\n```\n\n"
        + USER_TASK
    )


def score_one(
    case: Dict[str, Any],
    *,
    spec: str,
    model: str,
    base_url: str,
    timeout: int,
    use_system: bool,
    log: logging.Logger,
) -> str:
    prompt = build_user_prompt(case)
    sidecar, side_path = _get_llm_sidecar_logger(
        str(case["testcase_id"]),
        log_stem="llm_toe",
    )
    if side_path:
        log.info("sidecar %s row=%s", side_path.name, case["excel_row"])
    if sidecar:
        sidecar.info("=" * 78)
        sidecar.info(
            "BEGIN testcase_id=%s seq=%s action=%s excel_row=%s",
            case["testcase_id"],
            case["seq"],
            case["action"],
            case["excel_row"],
        )
        sidecar.info(prompt)
    ok, text = call_ollama(
        prompt,
        model=model,
        base_url=base_url,
        system=spec if use_system else None,
        timeout=timeout,
        micro_log=log,
        micro_prefix=f"[TOE-O {case['testcase_id']} r{case['excel_row']}]",
    )
    if sidecar:
        sidecar.info("--- LLM response ---")
        sidecar.info(text or "")
        sidecar.info("END ok=%s", ok)
    if not ok:
        return f"VERDICT: MISMATCH\nOllama error: {text}"
    cleaned = (text or "").strip()
    if not cleaned:
        return "VERDICT: MISMATCH\nEmpty model response."
    return cleaned[:8000]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fill TOE Excel column O via Ollama.")
    parser.add_argument("--model", default=None, help="Ollama model (default: toe-change-logic or llama3.1:8b)")
    parser.add_argument("--xlsx", default=None, help="Path to Trace_TOE_Change.xlsx")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--limit", type=int, default=0, help="Score at most N rows (0 = all)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    log = logging.getLogger("toe_ollama_column_o")

    spec = load_spec()
    xlsx = Path(args.xlsx) if args.xlsx else resolve_toe_xlsx()
    if not xlsx.is_file():
        log.error("Excel not found: %s", xlsx)
        return 1

    tags = ollama_tags(OLLAMA_BASE_URL)
    model = pick_model(args.model, tags)
    use_system = not (
        model == CUSTOM_MODEL or model.startswith(CUSTOM_MODEL + ":")
    )
    log.info("xlsx=%s sheet=%s model=%s system_from_md=%s spec_chars=%s", xlsx, TOE_SHEET, model, use_system, len(spec))

    try:
        from openpyxl import load_workbook
        from openpyxl.styles import Alignment
    except ImportError as e:
        log.error("openpyxl required: %s", e)
        return 1

    wb = load_workbook(xlsx)
    if TOE_SHEET not in wb.sheetnames:
        log.error("Sheet %r missing in %s", TOE_SHEET, xlsx.name)
        return 1
    ws = wb[TOE_SHEET]
    cases = list(iter_case_rows(ws))
    if args.limit and args.limit > 0:
        cases = cases[: args.limit]
    if not cases:
        log.error("No DT-* case rows found on sheet %s", TOE_SHEET)
        return 1

    wrap = Alignment(horizontal="left", vertical="center", wrap_text=True)
    header = _cell(ws.cell(1, COL_O).value)
    if not header:
        ws.cell(1, COL_O).value = O_HEADER
        ws.cell(1, COL_O).alignment = wrap

    written = 0
    errors = 0
    for i, case in enumerate(cases, 1):
        log.info(
            "(%s/%s) %s seq=%s action=%s row=%s",
            i,
            len(cases),
            case["testcase_id"],
            case["seq"],
            case["action"],
            case["excel_row"],
        )
        try:
            verdict = score_one(
                case,
                spec=spec,
                model=model,
                base_url=OLLAMA_BASE_URL,
                timeout=args.timeout,
                use_system=use_system,
                log=log,
            )
        except Exception as e:
            errors += 1
            verdict = f"VERDICT: MISMATCH\nScript error: {e}"
            log.warning("row %s failed: %s", case["excel_row"], e)
        cell = ws.cell(int(case["excel_row"]), COL_O)
        cell.value = verdict
        cell.alignment = wrap
        written += 1
        if written % 5 == 0 or i == len(cases):
            try:
                wb.save(xlsx)
                log.info("saved column O through %s/%s", i, len(cases))
            except PermissionError:
                log.error("Could not save — close '%s' in Excel and re-run.", xlsx.name)
                return 1

    log.info("Wrote column O on %s rows (%s errors) -> %s", written, errors, xlsx)
    return 0 if errors == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
