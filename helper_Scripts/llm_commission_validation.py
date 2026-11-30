"""
Ollama-based Commission validation using docs/comission.md as context.
Used by process_json_testcases_Gem.py (and optionally Rates/Nemo) for llm_validate_commission actions.

Separate readable LLM analysis logs (one append-only file per StarsID):

- Directory: ``llm_sidecar_log_dir`` argument from ``process_json_testcases_*`` (e.g. ``logs/CA``, ``logs/TS``),
  else ``TRACE_LLM_ANALYSIS_LOG_DIR``, else ``logs/llm_analysis`` under cwd.
- File: ``llm_commission_<safeStarsID>.log`` where the stem is from ``trade_context.testcase_id``
  (see ``trace_stress_logging.safe_stars_id_for_log_filename``).
- Disable with ``TRACE_LLM_ANALYSIS_LOG=0`` (or ``false`` / ``no``).
- Prior file for the same StarsID + same directory is removed at testcase start (see ``remove_stale_llm_commission_sidecar``).
"""
import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

# Ollama Configuration
OLLAMA_PATH = Path("F:/Apps/Ollama")
OLLAMA_BASE_URL = "http://localhost:11434"
MODEL_STAGE1 = "llama3.1:8b"

# Default path to Commission spec (relative to project root / cwd)
DEFAULT_SPEC_PATH = Path("docs/comission.md")

logger = logging.getLogger(__name__)

_MICRO_CHUNK = 10000

# Log banner / Ollama user-message tail (shared with prompt body below).
COMMISSION_LLM_RULE_SEPARATOR = "=" * 78

COMMISSION_LLM_USER_TASK_INSTRUCTION = (
    "Validate the above trade's commission / NoRemunerationIndicator logic per the specification. "
    "When trade_context includes fix_tag_values (or per-message maps under fix_tag_values), treat FIX Tag "
    "**54** (Side / Buy-Sell), Tag **13** (CommType), and Tag **22034** (NoRemunerationIndicator) as the primary "
    "outbound values to cross-check against the spec; include Tag **12** (Commission) only when non-zero "
    "commission is expected — when buyer/seller commission is 0 or 0.00, Tag 12 must be absent (not sent as 0.00). "
    "**If fix_tag_values lists Tag 12 and/or Tag 13 with concrete non-Blank values (e.g. 12=10.99, 13=3), the "
    "outbound TradeCapture in the log must show those tags on the wire; do not conclude Tags 12/13 are absent "
    "when JSON fix_tag_values and outbound_fix_tag_requirements require them for this step.** "
    "When trade_context states Treasury (TS) outbound must omit TradingMarketIndicator, Tag **22016** must be "
    "absent on the outbound FINRA TradeCapture (same as no Tag 12/13 when commission is zero). "
    "If trade_context includes reporting_rule_zero_commission, align with that rule only where it does not "
    "contradict explicit fix_tag_values or outbound_fix_tag_requirements for this step. "
    "If trade_context includes outbound_fix_tag_requirements or reporting_rule_ts_no_22016, apply those to Tags "
    "12, 13, 22016, and 22034 as written. "
    "For Treasury (TS): if Agency capacity and commission is charged, require buyer/seller commission in dollars "
    "with format nnnnnn.nn per section 2.8; TS has no market_type — do not validate market_type for TS (CA/SP only). "
    "For CA/SP section 2.5 (primary vs secondary), use TradingMarketIndicator values only: P or P1 = primary, "
    "S or S1 = secondary (commonly FIX Tag 22016); do not infer primary market from unrelated labels such as "
    "stars_trade_id or testcase names containing 'Prim'. "
    "For TS NoRemunerationIndicator (Tag 22034), apply section 2.9: N means no mark-up/down/commission in price; "
    "omission means remuneration is included; 22034 only for Customer or Affiliate contra, not inter-dealer (201). "
    "Reply on the first line as: VERDICT: ACCEPT   or   VERDICT: REJECT  (then details). "
    "If REJECT, cite the rule and reject code."
)

TRANSACTTIME_LLM_USER_TASK_INSTRUCTION = (
    "Validate tm_execution (Eastern Time, America/New_York) converts correctly to outbound FIX Tag 60 UTC. "
    "trade_context.tm_execution_et + trade_context.trade_date are the DB source; "
    "trade_context.tag60_expected_utc and fix_tag_values['60'] are the required UTC wire value. "
    "Compare wire Tag 60 (if provided in trade_context) against tag60_expected_utc per product format "
    "(CA/SP: YYYYMMDD-HH:MM:SS UTC; TS: YYYYMMDD-HH:MM:SS.ssssss.mmm UTC). "
    "Do NOT validate commission, CommType, or NoRemunerationIndicator for this testcase. "
    "Tag 22007 must NOT appear. "
    "Reply on the first line as: VERDICT: ACCEPT   or   VERDICT: REJECT  (then one short reason). "
    "If REJECT, cite Tag60_TransactTime.md section."
)


def _blank_log_lines(log: logging.Logger, n: int) -> None:
    """Emit visually empty lines in log files (single-space records survive most handlers)."""
    for _ in range(max(0, int(n))):
        log.info(" ")


def _stars_id_and_tran_id_for_llm_banner(trade_context: Dict[str, Any]) -> Tuple[str, str]:
    """StarsID + Tran ID (id_ver_fo) for per-testcase log banners."""
    tc = trade_context or {}
    stars = str(tc.get("testcase_id") or tc.get("testcaseId") or "Unknown").strip() or "Unknown"
    tid = tc.get("id_ver_fo")
    if tid is None:
        tid = tc.get("tran_id")
    if tid is None:
        tid = tc.get("TranID")
    if tid is None or str(tid).strip() == "":
        for txt in (tc.get("phase"), tc.get("checkpoint")):
            if not txt:
                continue
            m = re.search(r"id_ver_fo\s*=\s*(\d+)", str(txt), re.IGNORECASE)
            if m:
                tid = m.group(1)
                break
    tran_disp = str(tid).strip() if tid is not None and str(tid).strip() else "?"
    return stars, tran_disp


# FIX tags emphasized for commission / NoRem LLM + logs (JSON fix_tag_values + wire summaries).
_COMMISSION_FIX_TAGS_ORDER = ("54", "12", "13", "22034", "22016")
_COMMISSION_FIX_TAG_LABELS = {
    "54": "Side (Buy/Sell)",
    "12": "Commission",
    "13": "CommType",
    "22034": "NoRemunerationIndicator",
    "22016": "TradingMarketIndicator",
}


def _json_fix_tag_presence(flat: Dict[str, Any], tid: str) -> Tuple[str, Optional[str]]:
    """
    How tag ``tid`` appears in JSON ``fix_tag_values`` map.
    Returns (status, value_or_none) where status is SPECIFIED | KEY_PRESENT_EMPTY | KEY_PRESENT_NULL | NOT_IN_JSON.
    """
    if tid not in flat and str(tid) not in flat:
        return "NOT_IN_JSON", None
    v = flat.get(tid, flat.get(str(tid)))
    if v is None:
        return "KEY_PRESENT_NULL", None
    s = str(v).strip()
    if not s:
        return "KEY_PRESENT_EMPTY", ""
    return "SPECIFIED", s


def mic_fix_tag_json_outbound_summary(
    mic: Callable[..., None],
    micp: str,
    trade_context: Dict[str, Any],
    *,
    also_print: bool = True,
) -> None:
    """
    Log whether tags 54, 12, 13, 22034, 22016 are declared in ``fix_tag_values`` (JSON expected outbound),
    especially whether **Tag 13** is specified vs absent. Nested per-message maps: one block per group (same as Gem).
    """
    banner = (
        f"{micp} *** JSON fix_tag_values — tags 54, 12, 13, 22034, 22016 "
        "(declared expected outbound / NOT in JSON) ***"
    )
    mic(banner)
    if also_print:
        print(banner)
    ftv = trade_context.get("fix_tag_values") if isinstance(trade_context, dict) else None
    if not isinstance(ftv, dict) or not ftv:
        line = f"{micp}   (no fix_tag_values object — cannot tell if 13 etc. were built from JSON)"
        mic(line)
        if also_print:
            print(line)
        return

    def _one_group(group: str, flat: Dict[str, Any]) -> None:
        line_g = f"{micp}   group={group!r} flat_tag_keys={sorted({str(k) for k in flat.keys()})!r}"
        mic(line_g)
        if also_print:
            print(line_g)
        if not flat:
            line = f"{micp}   (empty tag map for group={group!r})"
            mic(line)
            if also_print:
                print(line)
            return
        st13, v13 = _json_fix_tag_presence(flat, "13")
        if st13 == "NOT_IN_JSON":
            t13_msg = (
                f"{micp}   Tag 13 (CommType) [{group}]: NOT specified (no key 13) — "
                "JSON does not declare a CommType; gateway may still emit 13 per TRACE/FINRA rules"
            )
        elif st13 == "KEY_PRESENT_NULL":
            t13_msg = f"{micp}   Tag 13 (CommType) [{group}]: key present, value NULL"
        elif st13 == "KEY_PRESENT_EMPTY":
            t13_msg = f"{micp}   Tag 13 (CommType) [{group}]: key present, empty string"
        else:
            t13_msg = f"{micp}   Tag 13 (CommType) [{group}]: SPECIFIED in JSON — value={v13!r}"
        mic(t13_msg)
        if also_print:
            print(t13_msg)
        parts: List[str] = []
        for tid in _COMMISSION_FIX_TAGS_ORDER:
            label = _COMMISSION_FIX_TAG_LABELS[tid]
            st, val = _json_fix_tag_presence(flat, tid)
            if st == "NOT_IN_JSON":
                parts.append(f"{tid} ({label})=NOT_IN_JSON")
            elif st == "KEY_PRESENT_NULL":
                parts.append(f"{tid} ({label})=KEY_NULL")
            elif st == "KEY_PRESENT_EMPTY":
                parts.append(f"{tid} ({label})=EMPTY")
            else:
                parts.append(f"{tid} ({label})={val!r}")
        compact = f"{micp}   " + "   ;   ".join(parts)
        mic(compact)
        if also_print:
            print(compact)

    sample_val = next(iter(ftv.values()), None)
    nested = isinstance(sample_val, dict) and any(
        str(k) in sample_val for k in _COMMISSION_FIX_TAGS_ORDER
    )
    if nested:
        for group_name, tag_map in ftv.items():
            if not isinstance(tag_map, dict):
                continue
            if not any(str(t) in tag_map for t in _COMMISSION_FIX_TAGS_ORDER):
                continue
            _one_group(str(group_name), tag_map)
        return
    _one_group("outbound", ftv)


def mic_fix_tag60_json_outbound_summary(
    mic: Callable[..., None],
    micp: str,
    trade_context: Dict[str, Any],
    *,
    also_print: bool = True,
) -> None:
    """Log Tag 60 ET source and UTC expected for TransactTime LLM validation."""
    banner = f"{micp} *** tm_execution (ET) -> Tag 60 UTC (wire) ***"
    mic(banner)
    if also_print:
        print(banner)
    tc = trade_context if isinstance(trade_context, dict) else {}
    trade_date = tc.get("trade_date") or "?"
    tm_et = tc.get("tm_execution_et") if tc.get("tm_execution_et") is not None else tc.get("tm_execution")
    utc = tc.get("tag60_expected_utc")
    product = tc.get("tag60_product") or "?"
    for label, val in (
        (f"tm_execution ET ({trade_date})", tm_et),
        (f"Tag 60 expected UTC ({product})", utc),
    ):
        line = f"{micp}   {label}={val!r}"
        mic(line)
        if also_print:
            print(line)
    ftv = tc.get("fix_tag_values")
    if isinstance(ftv, dict):
        tag60 = ftv.get("60", ftv.get(60))
        line = f"{micp}   fix_tag_values[60]={tag60!r}"
        mic(line)
        if also_print:
            print(line)


def _effective_llm_sidecar_log_dir(explicit: Optional[Path]) -> Path:
    """
    Sidecar directory: explicit per-testcase folder from runner (preferred),
    else ``TRACE_LLM_ANALYSIS_LOG_DIR``, else legacy ``logs/llm_analysis``.
    Callers should pass the case folder so logs stay with CompleteDetails/Ollama/Python.
    """
    if explicit is not None:
        return Path(explicit)
    return Path(os.environ.get("TRACE_LLM_ANALYSIS_LOG_DIR", "logs/llm_analysis"))


def _get_llm_sidecar_logger(
    stars_id: str, log_dir: Optional[Path] = None, *, log_stem: str = "llm_commission"
) -> Tuple[Optional[logging.Logger], Optional[Path]]:
    """
    Append-only plain-text log ``<log_stem>_<safeStarsID>.log`` for LLM analysis.
    ``stars_id`` is the raw testcase / Stars identifier; the filename uses ``safe_stars_id_for_log_filename``.
    ``log_dir`` when set (e.g. ``logs/CA``) places the file next to other suite logs.
    Returns (logger_or_none, path_or_none).
    """
    flag = os.environ.get("TRACE_LLM_ANALYSIS_LOG", "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return None, None
    raw = str(stars_id or "").strip() or "Unknown"
    try:
        from trace_stress_logging import safe_stars_id_for_log_filename as _safe_sid
    except ImportError:
        _safe_sid = None  # type: ignore[assignment]
    if _safe_sid is not None:
        safe = _safe_sid(raw)
    else:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("_") or "Unknown"
    log_dir_path = _effective_llm_sidecar_log_dir(log_dir)
    log_dir_path.mkdir(parents=True, exist_ok=True)
    stem = (log_stem or "llm_commission").strip() or "llm_commission"
    log_path = log_dir_path / f"{stem}_{safe}.log"
    name = f"{stem}_sidecar.{safe}"
    lg = logging.getLogger(name)
    target_resolved = log_path.resolve()

    def _handler_matches_target(h: logging.Handler) -> bool:
        if not isinstance(h, logging.FileHandler):
            return False
        try:
            return Path(h.baseFilename).resolve() == target_resolved
        except Exception:
            return False

    if any(_handler_matches_target(h) for h in lg.handlers):
        return lg, target_resolved

    for h in list(lg.handlers):
        lg.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
    lg.setLevel(logging.INFO)
    fh = logging.FileHandler(log_path, encoding="utf-8", mode="a")
    fh.setFormatter(logging.Formatter("%(asctime)s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
    lg.addHandler(fh)
    lg.propagate = False
    return lg, target_resolved


def _sidecar_blank(sidecar: Optional[logging.Logger], n: int) -> None:
    if sidecar is None:
        return
    for _ in range(max(0, int(n))):
        sidecar.info(" ")


def _sidecar_info(sidecar: Optional[logging.Logger], msg: str) -> None:
    if sidecar is None:
        return
    sidecar.info(_sanitize_log_line(msg))


def _emit_verdict_box(sidecar: Optional[logging.Logger], log: logging.Logger, accept: bool) -> None:
    """Print VERDICT: ACCEPT / REJECT framed by rule separator lines (sidecar + main log)."""
    bar = COMMISSION_LLM_RULE_SEPARATOR
    mid = f" VERDICT: {'ACCEPT' if accept else 'REJECT'}"
    for line in (bar, mid, bar):
        _sidecar_info(sidecar, line)
        log.info(_sanitize_log_line(line))


def _emit_tm_execution_verdict(
    sidecar: Optional[logging.Logger],
    log: logging.Logger,
    *,
    passed: bool,
    reason: str,
    verdict_msg: str,
) -> None:
    """Clear one-line tm_execution result for Tag 60 LLM validation."""
    status = "PASS" if passed else "FAIL"
    headline = f"tm_execution Tag 60: {status}"
    if reason:
        headline = f"{headline} — {reason}"
    for line in (headline, verdict_msg):
        _sidecar_info(sidecar, line)
        log.info(_sanitize_log_line(line))
        print(line)


def reset_llm_commission_sidecar_logger(safe_fragment: str) -> None:
    """Detach and close sidecar handlers so the log file can be replaced (e.g. on Windows)."""
    if not safe_fragment:
        return
    lg = logging.getLogger(f"llm_commission_sidecar.{safe_fragment}")
    for h in list(lg.handlers):
        lg.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass


def remove_stale_llm_commission_sidecar(
    stars_id_raw: str, log_dir: Optional[Union[str, Path]] = None
) -> None:
    """
    Remove prior ``llm_commission_<safeStarsID>.log`` and ``llm_transacttime_<safeStarsID>.log``
    for this testcase so the next run starts fresh.
    """
    flag = os.environ.get("TRACE_LLM_ANALYSIS_LOG", "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return
    raw = str(stars_id_raw or "").strip() or "Unknown"
    try:
        from trace_stress_logging import safe_stars_id_for_log_filename as _safe_sid
        from trace_stress_logging import unlink_log_file_quiet as _unlink
    except ImportError:
        _safe_sid = None  # type: ignore[assignment]
        _unlink = None  # type: ignore[assignment]
    if _safe_sid is not None:
        safe = _safe_sid(raw)
    else:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", raw).strip("_") or "Unknown"
    reset_llm_commission_sidecar_logger(safe)
    explicit = Path(log_dir) if log_dir is not None else None
    log_dir_path = _effective_llm_sidecar_log_dir(explicit)
    for stem in ("llm_commission", "llm_transacttime"):
        target = log_dir_path / f"{stem}_{safe}.log"
        if _unlink is not None:
            _unlink(target)
        else:
            try:
                if target.is_file():
                    target.unlink()
            except OSError:
                pass


def _sanitize_log_line(text: str) -> str:
    """ASCII-safe single-line log fragments (file handlers / Windows consoles)."""
    if not text:
        return ""
    repl = {"\u2705": "[PASS]", "\u274c": "[FAIL]", "\u2192": "->", "\u2190": "<-"}
    out = str(text)
    for a, b in repl.items():
        out = out.replace(a, b)
    return out


def _micro_chunked(
    log: Optional[logging.Logger],
    prefix: str,
    label: str,
    text: str,
    level: int = logging.INFO,
) -> None:
    """Write long strings in fixed-size chunks so per-JSON logs retain full LLM output."""
    if log is None:
        return
    if not text:
        log.log(level, _sanitize_log_line(f"{prefix} {label}: (empty)"))
        return
    t = text if isinstance(text, str) else str(text)
    n = len(t)
    if n <= _MICRO_CHUNK:
        log.log(level, _sanitize_log_line(f"{prefix} {label}: {t}"))
        return
    total = (n + _MICRO_CHUNK - 1) // _MICRO_CHUNK
    for i in range(0, n, _MICRO_CHUNK):
        part = i // _MICRO_CHUNK + 1
        chunk = t[i : i + _MICRO_CHUNK]
        log.log(level, _sanitize_log_line(f"{prefix} {label} [part {part}/{total}]: {chunk}"))


def load_spec(spec_path: Optional[Path] = None) -> str:
    """Load TRACE Commission & NoRemunerationIndicator spec from docs/comission.md."""
    path = spec_path or DEFAULT_SPEC_PATH
    if not path.is_absolute():
        path = Path.cwd() / path
    if not path.exists():
        raise FileNotFoundError(f"Commission spec not found: {path}")
    return path.read_text(encoding="utf-8", errors="replace").strip()


def call_ollama(
    prompt: str,
    model: str = MODEL_STAGE1,
    base_url: str = OLLAMA_BASE_URL,
    system: Optional[str] = None,
    timeout: int = 120,
    micro_log: Optional[logging.Logger] = None,
    micro_prefix: str = "",
) -> Tuple[bool, str]:
    """
    Call Ollama API. Returns (success, response_text).
    Uses /api/generate with prompt; if system is provided, uses /api/chat for better instruction following.
    """
    try:
        import urllib.request
        import urllib.error
    except ImportError:
        return False, "urllib not available"

    url = f"{base_url.rstrip('/')}/api/chat" if system else f"{base_url.rstrip('/')}/api/generate"
    if system:
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
        }
    else:
        payload = {"model": model, "prompt": prompt, "stream": False}

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as e:
            if micro_log:
                pv = (raw or "")[:2000]
                micro_log.warning(
                    _sanitize_log_line(
                        f"{micro_prefix} Ollama body not valid JSON: {e} raw_preview_chars={len(pv)} preview={pv!r}"
                    )
                )
            return False, f"Ollama response invalid JSON: {e}"
        if micro_log:
            top_keys = list(body.keys()) if isinstance(body, dict) else []
            micro_log.info(
                _sanitize_log_line(
                    f"{micro_prefix} Ollama HTTP OK: response_json_keys={top_keys} raw_bytes={len(raw.encode('utf-8'))}"
                )
            )
        if system:
            text = (body.get("message") or {}).get("content") or ""
        else:
            text = body.get("response") or ""
        return True, (text or "").strip()
    except urllib.error.URLError as e:
        err = str(e.reason) if getattr(e, "reason", None) else str(e)
        if micro_log:
            micro_log.warning(_sanitize_log_line(f"{micro_prefix} Ollama URLError: {err}"))
        return False, f"Ollama request failed: {err}"
    except Exception as e:
        if micro_log:
            micro_log.warning(_sanitize_log_line(f"{micro_prefix} Ollama unexpected error: {e!r}"))
        return False, f"Ollama error: {e}"


try:
    from trace_stress_logging import BLOCK_SEP as _LOG_BLOCK, LINE_SEP as _LOG_LINE
except ImportError:
    _LOG_BLOCK = "=" * 88
    _LOG_LINE = "-" * 88


def validate_commission_with_llm(
    trade_context: Dict[str, Any],
    spec_path: Optional[Path] = None,
    model: str = MODEL_STAGE1,
    base_url: str = OLLAMA_BASE_URL,
    log_prefix: str = "",
    timeout: int = 120,
    logger: Optional[logging.Logger] = None,
    step_id: str = "?",
    llm_sidecar_log_dir: Optional[Union[str, Path]] = None,
    validation_mode: str = "commission",
) -> Tuple[bool, str]:
    """
    Validate trade commission logic against docs/comission.md using Ollama.
    trade_context: dict of field names to values (e.g. ind_no_remuneration, id_cpcty_trd; use market_type only for CA/SP — TS has no market_type)
    Returns (success, response_text). success is True if the LLM call succeeded; response may still indicate violations.

    When ``logger`` is passed (from process_json_testcases_*), emits micro-level lines to the same log file as the testcase
    (spec/context sizes, Ollama endpoint, chunked full LLM response, line-by-line preview, parsed verdict).

    Additionally appends a human-readable analysis block to
    ``<llm_sidecar_log_dir>/llm_commission_<safeStarsID>.log`` when ``llm_sidecar_log_dir`` is passed
    (same folder as GEM/Rates structured logs), else ``TRACE_LLM_ANALYSIS_LOG_DIR``, else ``logs/llm_analysis``.
    Set ``TRACE_LLM_ANALYSIS_LOG=0`` to disable.
    """
    log = logger or logging.getLogger(__name__)
    is_transacttime = str(validation_mode or "commission").strip().lower() == "transacttime"
    action_label = "llm_validate_transacttime" if is_transacttime else "llm_validate_commission"
    micp = f"{log_prefix} Step {step_id}: {action_label} MICRO"
    tc_dict = trade_context if isinstance(trade_context, dict) else {}
    stars_id, tran_disp = _stars_id_and_tran_id_for_llm_banner(tc_dict)
    side_dir = Path(llm_sidecar_log_dir) if llm_sidecar_log_dir is not None else None
    sidecar_stem = "llm_transacttime" if is_transacttime else "llm_commission"
    sidecar, sidecar_path = _get_llm_sidecar_logger(stars_id, side_dir, log_stem=sidecar_stem)

    def mic(msg: str, level: int = logging.INFO) -> None:
        log.log(level, _sanitize_log_line(msg))

    mic(f"{micp} {_LOG_BLOCK}")
    mic(f"{micp} ========== START ==========")
    mic(f"{micp} {_LOG_LINE}")
    if sidecar_path is not None:
        mic(f"{micp} LLM analysis sidecar -> {sidecar_path}")

    path_arg = spec_path or DEFAULT_SPEC_PATH
    abs_spec = Path(path_arg)
    if not abs_spec.is_absolute():
        abs_spec = Path.cwd() / abs_spec

    spec_text = load_spec(spec_path)
    mic(
        f"{micp} spec resolved={abs_spec} exists={abs_spec.is_file()} "
        f"spec_chars={len(spec_text)} spec_lines={spec_text.count(chr(10)) + 1}"
    )

    if isinstance(trade_context, dict):
        keys = list(trade_context.keys())
        if not is_transacttime:
            mic(f"{micp} trade_context key_count={len(keys)} keys={keys!r}")
            for k in ("checkpoint", "testcase_id", "phase", "validation_scope", "tm_execution",
                      "reporting_rule_zero_commission", "reporting_rule_ts_no_22016",
                      "outbound_fix_tag_requirements", "fix_outbound_context", "notes"):
                if k in trade_context:
                    v = trade_context.get(k)
                    s = repr(v)
                    if len(s) > 1200:
                        s = s[:1200] + "...(trunc)"
                    mic(f"{micp}   trade_context[{k!r}]={s}")
        else:
            for k in ("testcase_id", "id_ver_fo", "tm_execution_et", "tm_execution", "trade_date",
                      "tag60_expected_utc", "tag60_product", "wire_tag60", "outbound_fix_tag_requirements"):
                if k in trade_context:
                    mic(f"{micp}   trade_context[{k!r}]={trade_context.get(k)!r}")
            for k, v in trade_context.items():
                if isinstance(k, str) and k.startswith("reporting_rule_") and "transacttime" in k:
                    mic(f"{micp}   trade_context[{k!r}]={v!r}")
        if not is_transacttime:
            ftv = trade_context.get("fix_tag_values")
            if isinstance(ftv, dict):
                mic(f"{micp} fix_tag_values top-level keys={list(ftv.keys())!r}")
                for gk, gv in ftv.items():
                    mic(f"{micp}   fix_tag_values[{gk!r}]={gv!r}")
            else:
                mic(f"{micp} trade_context type={type(trade_context).__name__!r} (not a dict)")

    if isinstance(trade_context, dict):
        if is_transacttime:
            mic_fix_tag60_json_outbound_summary(mic, micp, trade_context, also_print=True)
        else:
            mic_fix_tag_json_outbound_summary(mic, micp, trade_context, also_print=True)

    context_str = json.dumps(trade_context, indent=2, default=str)
    mic(f"{micp} trade_context_json_chars={len(context_str)}")

    if is_transacttime:
        spec_heading = "## TRACE Tag 60 TransactTime Specification"
        task_instruction = TRANSACTTIME_LLM_USER_TASK_INSTRUCTION
    else:
        spec_heading = "## TRACE Commission & NoRemunerationIndicator Specification"
        task_instruction = COMMISSION_LLM_USER_TASK_INSTRUCTION

    prompt_body = (
        f"{spec_heading}\n\n{spec_text}\n\n"
        "---\n\n"
        "## Trade context to validate\n\n"
        f"```json\n{context_str}\n```\n\n"
    )
    prompt = prompt_body + task_instruction

    if sidecar is not None:
        _sidecar_info(sidecar, COMMISSION_LLM_RULE_SEPARATOR)
        _sidecar_info(sidecar, f"BEGIN step_id={step_id!r} stars_id={stars_id!r} tran_id={tran_disp!r}")
        _sidecar_info(sidecar, COMMISSION_LLM_RULE_SEPARATOR)
    _sidecar_blank(sidecar, 5)
    _blank_log_lines(log, 5)
    log.info(_sanitize_log_line(f"**Analysis For StarsID:  {stars_id}  and TranID = {tran_disp}**"))
    log.info(_sanitize_log_line(COMMISSION_LLM_RULE_SEPARATOR))
    log.info(_sanitize_log_line(task_instruction))
    _sidecar_info(sidecar, f"**Analysis For StarsID:  {stars_id}  and TranID = {tran_disp}**")
    _sidecar_info(sidecar, COMMISSION_LLM_RULE_SEPARATOR)
    _sidecar_info(sidecar, task_instruction)
    _sidecar_info(sidecar, "--- Trade context (JSON) ---")
    for ln in context_str.splitlines():
        _sidecar_info(sidecar, ln)

    tail = prompt_body[-8000:] if len(prompt_body) > 8000 else prompt_body
    if not is_transacttime:
        _micro_chunked(log, micp, "user_message_PREFIX_tail_spec_and_trade_json_only", tail)

    mic(
        f"{micp} Ollama request: model={model!r} base_url={base_url!r} timeout_s={timeout} "
        f"api=/api/chat chat_system_role_chars={len(spec_text)} user_message_chars={len(prompt)}"
    )
    if not is_transacttime:
        mic(
            f"{micp} invoking Ollama (spec is sent as chat system content; trade context + task text as user message)"
        )

    validation_label = "tm_execution / Tag 60 TransactTime" if is_transacttime else "commission"
    action_type_label = "llm_validate_transacttime" if is_transacttime else "llm_validate_commission"
    log.info(
        "%s %s: Calling Ollama (%s) for %s validation...",
        log_prefix,
        action_type_label,
        model,
        validation_label,
    )
    _sidecar_info(
        sidecar,
        f"--- Ollama --- model={model!r} base_url={base_url!r} timeout_s={timeout} spec_chars={len(spec_text)}",
    )
    ok, response = call_ollama(
        prompt,
        model=model,
        base_url=base_url,
        system=spec_text,
        timeout=timeout,
        micro_log=log,
        micro_prefix=micp,
    )

    resp = response or ""
    mic(
        f"{micp} Ollama returned: call_ok={ok} response_chars={len(resp)} "
        f"response_lines={resp.count(chr(10)) + 1 if resp else 0}"
    )

    if ok and resp and not is_transacttime:
        vline = None
        for ln in resp.splitlines():
            tln = ln.strip()
            if tln.upper().startswith("VERDICT:"):
                vline = tln
                break
        if vline:
            mic(f"{micp} verdict_line={vline!r}")
        nonempty = [ln.rstrip() for ln in resp.splitlines() if ln.strip()][:12]
        for i, ln in enumerate(nonempty, 1):
            mic(f"{micp} response_preview_line[{i}]={ln[:800]}")

        codes = re.findall(
            r"\b(?:201|202|203|009|051|095|156|157|4026|4040)\b",
            resp,
        )
        if codes:
            mic(f"{micp} spec_reject_code_tokens_found={sorted(set(codes))}")

    vpass, vwhy = classify_commission_llm_verdict(ok, resp)
    if is_transacttime:
        mic(f"{micp} LLM verdict: {'PASS' if vpass else 'FAIL'} — {vwhy}")
    else:
        mic(f"{micp} classifier: verdict_pass={vpass} detail={vwhy!r}")

    lvl = logging.WARNING if not ok else logging.INFO
    if not is_transacttime:
        _micro_chunked(log, micp, "raw_llm_response_FULL", resp, level=lvl)
    elif resp:
        preview = "\n".join(ln.rstrip() for ln in resp.splitlines() if ln.strip())[:2000]
        mic(f"{micp} LLM response (preview): {preview}")
    _sidecar_info(sidecar, "--- LLM response (full) ---")
    for ln in (resp or "").splitlines():
        _sidecar_info(sidecar, ln)
    _emit_verdict_box(sidecar, log, vpass)

    if not ok:
        mic(f"{micp} Ollama layer FAILED: {resp!r}", level=logging.WARNING)
        mic(f"{micp} {_LOG_LINE}")
        mic(f"{micp} ========== END (call_ok=False) ==========", level=logging.WARNING)
        mic(f"{micp} {_LOG_BLOCK}", level=logging.WARNING)
        log.warning("%s LLM validation call failed: %s", log_prefix, response)
        _sidecar_info(sidecar, "========== END (call_ok=False) ==========")
        _sidecar_blank(sidecar, 10)
        _blank_log_lines(log, 10)
        return False, response

    mic(f"{micp} {_LOG_LINE}")
    mic(f"{micp} ========== END (call_ok=True) ==========")
    mic(f"{micp} {_LOG_BLOCK}")
    _sidecar_info(sidecar, "========== END (call_ok=True) ==========")
    _sidecar_blank(sidecar, 10)
    _blank_log_lines(log, 10)
    return True, response


def validate_transacttime_with_llm(
    trade_context: Dict[str, Any],
    spec_path: Optional[Path] = None,
    model: str = MODEL_STAGE1,
    base_url: str = OLLAMA_BASE_URL,
    log_prefix: str = "",
    timeout: int = 120,
    logger: Optional[logging.Logger] = None,
    step_id: str = "?",
    llm_sidecar_log_dir: Optional[Union[str, Path]] = None,
) -> Tuple[bool, str]:
    """Validate FIX Tag 60 TransactTime (tm_execution ET -> UTC) using Tag60_TransactTime.md."""
    from tag60_transacttime_verify import enrich_trade_context_tag60_utc, format_tag60_verdict_message

    log = logger or logging.getLogger(__name__)
    enriched = enrich_trade_context_tag60_utc(trade_context if isinstance(trade_context, dict) else {})
    log.info(
        "%s llm_validate_transacttime step %s: tm_execution Tag 60 (ET -> UTC)",
        log_prefix,
        step_id,
    )
    ok, response = validate_commission_with_llm(
        trade_context=enriched,
        spec_path=spec_path,
        model=model,
        base_url=base_url,
        log_prefix=log_prefix,
        timeout=timeout,
        logger=logger,
        step_id=step_id,
        llm_sidecar_log_dir=llm_sidecar_log_dir,
        validation_mode="transacttime",
    )
    vpass, vwhy = classify_commission_llm_verdict(ok, response)
    wire60 = enriched.get("wire_tag60")
    if wire60 is not None:
        from tag60_transacttime_verify import tag60_wire_matches_expected

        product = str(enriched.get("tag60_product") or "CA")
        utc_exp = str(enriched.get("tag60_expected_utc") or "")
        det_pass = tag60_wire_matches_expected(wire60, utc_exp, product)
        if not det_pass and vpass:
            vpass = False
            vwhy = f"Wire Tag 60 {wire60!r} does not match expected UTC {utc_exp!r}"
    verdict_msg = format_tag60_verdict_message(
        passed=vpass,
        tm_execution_et=str(enriched.get("tm_execution_et") or ""),
        trade_date=str(enriched.get("trade_date") or ""),
        expected_utc=str(enriched.get("tag60_expected_utc") or ""),
        actual=wire60,
        product=str(enriched.get("tag60_product") or "CA"),
        reason="" if vpass else vwhy,
    )
    _emit_tm_execution_verdict(None, log, passed=vpass, reason=vwhy, verdict_msg=verdict_msg)
    return ok, response


_VERDICT_LINE = re.compile(
    r"^\s*VERDICT\s*:\s*(ACCEPT|REJECT)\b",
    re.IGNORECASE | re.MULTILINE,
)


def classify_commission_llm_verdict(call_ok: bool, response: Optional[str]) -> Tuple[bool, str]:
    """
    Map Ollama output to pass/fail for logging and log-file suffix rules.
    Prompt asks for ACCEPT or REJECT; call_ok is False when the HTTP/Ollama layer failed.
    Returns (passed, short_reason).
    """
    if not call_ok:
        return False, "LLM call failed (Ollama error, timeout, or network)"
    text = (response or "").strip()
    if not text:
        return False, "Empty LLM response"

    m = _VERDICT_LINE.search(text)
    if m:
        v = m.group(1).upper()
        return (True, "LLM verdict ACCEPT") if v == "ACCEPT" else (False, "LLM verdict REJECT")

    head = text[:8000].upper()
    pos_accept = [m.start() for m in re.finditer(r"\bACCEPT\b", head)]
    pos_reject = [m.start() for m in re.finditer(r"\bREJECT\b", head)]
    if pos_reject and (not pos_accept or min(pos_reject) < min(pos_accept)):
        return False, "LLM verdict REJECT (keyword)"
    if pos_accept:
        return True, "LLM verdict ACCEPT (keyword)"
    return False, "No ACCEPT/REJECT verdict found in LLM output"


def format_verification_run_summary(
    run_state: Optional[Dict[str, Any]],
    testcase_id: str,
    json_name: str,
) -> str:
    """
    Short printable block: ``Tran ID (id_ver_fo): …`` when any LLM run carries ``tran_id``,
    then LLM ``response_excerpt`` text only (no RUN SUMMARY / Python checklist).

    ``testcase_id`` and ``json_name`` are kept for call-site compatibility.
    """
    _ = testcase_id, json_name
    rs = run_state or {}
    lines: List[str] = []
    tid: Optional[str] = None
    for r in rs.get("llm_runs") or []:
        t = r.get("tran_id")
        if t is not None and str(t).strip() != "":
            tid = str(t).strip()
            break
    if tid:
        lines.append(f"Tran ID (id_ver_fo): {tid}")
        lines.append("")
        lines.append("")
    excerpts = [
        (r.get("response_excerpt") or "").strip()
        for r in rs.get("llm_runs") or []
        if (r.get("response_excerpt") or "").strip()
    ]
    if excerpts:
        lines.append("\n\n".join(excerpts))
    elif tid:
        lines.append("(no LLM response excerpt)")
    else:
        lines.append("(no LLM validation steps or excerpts in this run)")
    return "\n".join(lines) + "\n"


def apply_llm_pass_fail_log_suffix(log_path: Path, run_state: Optional[Dict[str, Any]]) -> Optional[Path]:
    """
    If at least one llm_validate_commission ran, rename stem.log -> stem_Pass.log or stem_Fail.log
    from aggregate LLM verdict (all steps must pass for Pass).
    Returns new path if renamed, else None.
    """
    rs = run_state or {}
    runs = rs.get("llm_runs") or []
    if not runs or not log_path.is_file():
        return None
    all_pass = all(r.get("passed") for r in runs)
    tag = "Pass" if all_pass else "Fail"
    new_path = log_path.parent / f"{log_path.stem}_{tag}{log_path.suffix}"
    if new_path.resolve() == log_path.resolve():
        return log_path
    if new_path.exists():
        try:
            new_path.unlink()
        except OSError:
            pass
    try:
        log_path.replace(new_path)
    except OSError:
        return None
    return new_path
