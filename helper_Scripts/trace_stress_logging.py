"""
Shared logging layout for trace stress test runners: run id prefix, readable
separators, dual outputs (structured log file + console capture file).
"""
from __future__ import annotations

import logging
import queue
import secrets
import shutil
import sys
import io
import threading
from datetime import datetime
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Union

import json
import re

# ---------------------------------------------------------------------------
# Optional: stdout tee registered from __main__ for console capture file switches
# ---------------------------------------------------------------------------
_SESSION_TEE: Optional["TeeStdout"] = None
_TRACE_RUN_ID: str = "unset"


def set_trace_run_id(run_id: str) -> None:
    global _TRACE_RUN_ID
    _TRACE_RUN_ID = run_id or "unset"


def get_trace_run_id() -> str:
    return _TRACE_RUN_ID


def make_stars_run_id() -> str:
    """Stable, filesystem-safe id: YYYYMMDD_HHMMSS_xxxx (hex). Log lines wrap as ***_<id>_***."""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{ts}_{secrets.token_hex(2)}"


def stars_line_token(run_id: Optional[str] = None) -> str:
    rid = run_id if run_id is not None else get_trace_run_id()
    return f"***_{rid}_***"


# Project log roots (absolute paths under this repo)
_STRESS_PROJECT_ROOT = Path(__file__).resolve().parent.parent
STRESS_JSON_DIR = _STRESS_PROJECT_ROOT / "json"
STRESS_INPUT_DIR = _STRESS_PROJECT_ROOT / "input"
STRESS_INPUT_PROCESSED_DIR = STRESS_INPUT_DIR / "processed"
STRESS_LOG_DIR_CA = _STRESS_PROJECT_ROOT / "logs" / "CA"
STRESS_LOG_DIR_SP = _STRESS_PROJECT_ROOT / "logs" / "SP"
STRESS_LOG_DIR_TS = _STRESS_PROJECT_ROOT / "logs" / "TS"

_STRESS_LOG_ROOT_BY_TYPE = {
    "CA": STRESS_LOG_DIR_CA,
    "TS": STRESS_LOG_DIR_TS,
    "SP": STRESS_LOG_DIR_SP,
}

# Visual width for ASCII separators (fits most terminals / editors)
BLOCK_WIDTH = 88
LINE_SEP = "-" * BLOCK_WIDTH
BLOCK_SEP = "=" * BLOCK_WIDTH

_CONSOLE_UNICODE_REPLACEMENTS = {
    "\u2705": "[PASS]",  # ✅
    "\u274c": "[FAIL]",  # ❌
    "\U0001f552": "[TIME]",  # 🕒
    "\u2192": "->",  # →
    "\u2190": "<-",  # ←
    "\u2191": "^",  # ↑
    "\u2193": "v",  # ↓
}


def sanitize_console_text(text: str) -> str:
    """ASCII-safe text for legacy Windows console encodings (cp1252, etc.)."""
    if not text:
        return text
    result = text
    for src, dst in _CONSOLE_UNICODE_REPLACEMENTS.items():
        result = result.replace(src, dst)
    return result


def _write_text_safe(stream, data: str) -> None:
    """Write to a text stream without raising on unsupported Unicode."""
    if stream is None:
        return
    try:
        stream.write(data)
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "utf-8"
        stream.write(data.encode(enc, errors="replace").decode(enc, errors="replace"))


def ensure_console_utf8() -> None:
    """Re-wrap stdout/stderr as UTF-8 when the console uses a legacy code page."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None or not hasattr(stream, "buffer"):
            continue
        enc = (getattr(stream, "encoding", None) or "").lower().replace("-", "")
        if enc in ("utf8", "utf_8"):
            continue
        wrapper = io.TextIOWrapper(
            stream.buffer,
            encoding="utf-8",
            errors="replace",
            line_buffering=True,
        )
        setattr(sys, name, wrapper)


class TeeStdout:
    """Mirror stdout to terminal and an optional UTF-8 file (rebind path per testcase).

    Each complete console line is prefixed with a local timestamp. The capture
    file is written and flushed first; the live terminal is fed from a daemon
    thread so a blocked Cursor/pipe cannot stall the test run.
    """

    def __init__(self, original_stdout, file_handle=None):
        self.original_stdout = original_stdout
        self.file_handle = file_handle
        self._at_line_start = True
        self._console_q: queue.Queue = queue.Queue(maxsize=8000)
        self._writer = threading.Thread(
            target=self._drain_console, name="tee-stdout", daemon=True
        )
        self._writer.start()

    def bind_console_path(self, path: Path, *, truncate: bool = False) -> None:
        """Close previous capture file (if any) and write to ``path`` (truncate or append)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        if self.file_handle is not None:
            try:
                self.file_handle.flush()
                self.file_handle.close()
            except Exception:
                pass
        mode = "w" if truncate else "a"
        self.file_handle = open(path, mode, encoding="utf-8")

    def _stamp(self, data: str) -> str:
        if not data:
            return data
        parts = data.splitlines(keepends=True)
        out: List[str] = []
        for part in parts:
            if self._at_line_start and part not in ("\n", "\r\n"):
                ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                out.append(f"{ts} | {part}")
            else:
                out.append(part)
            self._at_line_start = part.endswith("\n")
        return "".join(out)

    def _drain_console(self) -> None:
        while True:
            chunk = self._console_q.get()
            if chunk is None:
                return
            try:
                _write_text_safe(self.original_stdout, chunk)
                flush = getattr(self.original_stdout, "flush", None)
                if callable(flush):
                    flush()
            except Exception:
                pass

    def write(self, data: str) -> int:
        raw = data if isinstance(data, str) else str(data)
        stamped = self._stamp(raw)
        if self.file_handle is not None:
            try:
                self.file_handle.write(stamped)
                self.file_handle.flush()
            except Exception:
                pass
        try:
            self._console_q.put_nowait(sanitize_console_text(stamped))
        except queue.Full:
            pass
        return len(data) if isinstance(data, str) else 0

    def flush(self) -> None:
        if self.file_handle is not None:
            try:
                self.file_handle.flush()
            except Exception:
                pass


def register_session_tee(tee: Optional["TeeStdout"]) -> None:
    global _SESSION_TEE
    _SESSION_TEE = tee


def bind_session_console_log(path: Path, *, truncate: bool = False) -> None:
    """Point session stdout tee at a new console capture file (see ``register_session_tee``)."""
    if _SESSION_TEE is not None:
        _SESSION_TEE.bind_console_path(path, truncate=truncate)


def safe_stars_id_for_log_filename(raw: str) -> str:
    """Filesystem-safe fragment for log filenames (StarsID / testcase_id)."""
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", str(raw or "").strip()).strip("_")
    return s or "Unknown"


def stress_log_root_for_type(security_type: str) -> Path:
    """Root log folder for product/security type: CA, TS, or SP."""
    return _STRESS_LOG_ROOT_BY_TYPE.get((security_type or "CA").upper().strip(), STRESS_LOG_DIR_CA)


def json_file_log_stem(json_path: Path) -> str:
    """Safe folder/file stem from JSON filename (without .json)."""
    stem = json_path.stem if json_path.suffix else json_path.name
    return safe_stars_id_for_log_filename(stem)


def per_json_case_log_dir(security_type: str, json_path: Path) -> Path:
    """
    Per-JSON log directory: ``logs/{CA|TS|SP}/{json_stem}/``.

    **All** artifacts for that testcase belong here only:
    CompleteDetails, Console, Python, Ollama (model-named), master_runner_*, LLM sidecars.
    Do not scatter into ``logs/master/runs`` or ``logs/llm_analysis``.
    """
    case_dir = stress_log_root_for_type(security_type) / json_file_log_stem(json_path)
    case_dir.mkdir(parents=True, exist_ok=True)
    return case_dir


def _suite_log_stem(stem: str, security_type: str = "") -> str:
    """Filename stem with optional security-type prefix (CA_, TS_, SP_)."""
    safe = safe_stars_id_for_log_filename(stem)
    st = (security_type or "").upper().strip()
    if st and not safe.upper().startswith(f"{st}_"):
        return f"{st}_{safe}"
    return safe


def suite_complete_details_log_name(stem: str, security_type: str = "") -> str:
    """Full test run log: trace-StressTesting_{stem}_CompleteDetails.log"""
    safe = _suite_log_stem(stem, security_type)
    return f"trace-StressTesting_{safe}_CompleteDetails.log"


def suite_console_log_name(stem: str, security_type: str = "") -> str:
    """Console capture: trace-StressTesting-console_{stem}_Console.log"""
    safe = _suite_log_stem(stem, security_type)
    return f"trace-StressTesting-console_{safe}_Console.log"


def suite_python_log_name(stem: str, security_type: str = "") -> str:
    """Python analysis (single file): trace-StressTesting-python_{stem}_PYTHON.log"""
    safe = _suite_log_stem(stem, security_type)
    return f"trace-StressTesting-python_{safe}_PYTHON.log"


def sanitize_ollama_model_for_log_filename(model: str = "") -> str:
    """Turn ``qwen2.5:14b`` into a filesystem-safe token ``qwen2.5-14b``."""
    raw = (model or "").strip() or "ollama"
    # Drop scheme/host if a full URL was passed by mistake
    if "://" in raw:
        raw = raw.rsplit("/", 1)[-1] or "ollama"
    safe = re.sub(r"[^\w.\-]+", "-", raw, flags=re.UNICODE)
    safe = re.sub(r"-{2,}", "-", safe).strip("-._")
    return safe or "ollama"


def suite_ollama_log_name(
    stem: str, security_type: str = "", model: str = ""
) -> str:
    """
    Single Ollama analysis log, named with the real model:

    ``trace-StressTesting-ollama_{stem}_{model}.log``
    e.g. ``trace-StressTesting-ollama_SP_001_Match_New_Pair_qwen2.5-14b.log``
    """
    safe = _suite_log_stem(stem, security_type)
    model_part = sanitize_ollama_model_for_log_filename(model)
    return f"trace-StressTesting-ollama_{safe}_{model_part}.log"


def suite_deepseek_log_name(stem: str, security_type: str = "", model: str = "") -> str:
    """Backward-compatible alias → :func:`suite_ollama_log_name`."""
    return suite_ollama_log_name(stem, security_type=security_type, model=model or "ollama")


def unlink_log_file_quiet(path: Path) -> None:
    """Best-effort delete of a single log file (ignore missing / permission errors)."""
    try:
        if path.is_file():
            path.unlink()
    except OSError:
        pass


def reset_per_json_case_log_dir(log_dir: Path) -> None:
    """
    Delete all files in the per-JSON log folder (``logs/{CA|TS|SP}/{json_stem}/``)
    so the next run writes fresh logs only.
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    for child in log_dir.iterdir():
        try:
            if child.is_file():
                child.unlink()
        except OSError:
            pass


def remove_stale_per_json_case_logs(
    log_dir: Path, safe_stem: str, security_type: str = ""
) -> None:
    """
    Remove prior per-JSON stress logs for the same JSON stem so the next run starts clean.
    ``log_dir`` is the per-JSON case folder (``logs/{CA|TS|SP}/{json_stem}/``).
    """
    _ = safe_stem, security_type
    reset_per_json_case_log_dir(log_dir)


def begin_per_json_case_log_session(
    logger: logging.Logger,
    security_type: str,
    json_path: Path,
    *,
    testcase_id: Optional[str] = None,
) -> tuple[Path, str]:
    """
    Prepare per-JSON log folder named after the JSON file, wipe prior files, rebind handlers.

    Layout: ``logs/{CA|TS|SP}/{json_stem}/`` with fresh CompleteDetails + Console capture.
    Returns ``(case_log_dir, json_stem)``.
    """
    case_dir = per_json_case_log_dir(security_type, json_path)
    json_stem = json_file_log_stem(json_path)
    reset_per_json_case_log_dir(case_dir)
    tid = (testcase_id or peek_testcase_stars_id(json_path)).strip() or json_stem
    try:
        from llm_commission_validation import remove_stale_llm_commission_sidecar

        remove_stale_llm_commission_sidecar(tid, case_dir)
    except ImportError:
        pass
    main_log = case_dir / suite_complete_details_log_name(json_stem, security_type)
    console_log = case_dir / suite_console_log_name(json_stem, security_type)
    configure_dual_handlers(logger, str(main_log), file_mode="w")
    bind_session_console_log(console_log, truncate=True)
    return case_dir, json_stem


def release_logger_file_handlers(logger: logging.Logger) -> None:
    """Close and detach file handlers so per-JSON log folders can be renamed."""
    for h in list(logger.handlers):
        if isinstance(h, logging.FileHandler):
            logger.removeHandler(h)
            try:
                h.close()
            except OSError:
                pass


def release_session_console_capture() -> None:
    """Close the stdout tee capture file (see ``register_session_tee``)."""
    if _SESSION_TEE is None or _SESSION_TEE.file_handle is None:
        return
    try:
        _SESSION_TEE.file_handle.flush()
        _SESSION_TEE.file_handle.close()
    except OSError:
        pass
    _SESSION_TEE.file_handle = None


def json_testcase_run_failed(summary: Optional[Dict[str, Any]]) -> bool:
    """True when JSON processing failed, raised an error, or recorded verification failures."""
    if summary is None:
        return True
    if bool(summary.get("python_has_failures")):
        return True
    if str(summary.get("llm_overall", "")).strip().upper() == "FAIL":
        return True
    return False


def finalize_per_json_case_log_dir(case_dir: Path, json_stem: str, *, failed: bool) -> Path:
    """
    When ``failed`` is True, rename ``logs/{type}/{json_stem}/`` to ``{json_stem}_Fail/``.
    """
    src = Path(case_dir)
    if not failed or not src.is_dir():
        return src
    stem = safe_stars_id_for_log_filename(json_stem)
    if not stem:
        return src
    dest = src.parent / f"{stem}_Fail"
    if dest.resolve() == src.resolve():
        return src
    if dest.exists():
        reset_per_json_case_log_dir(dest)
        try:
            dest.rmdir()
        except OSError:
            shutil.rmtree(dest, ignore_errors=True)
    try:
        src.rename(dest)
        return dest
    except OSError:
        return src


def finalize_json_case_log_folder_after_run(
    logger: logging.Logger,
    case_dir: Path,
    json_stem: str,
    *,
    failed: bool,
) -> Path:
    """Release open log handles, then rename folder to ``{json_stem}_Fail`` when failed."""
    release_logger_file_handlers(logger)
    release_session_console_capture()
    final_dir = finalize_per_json_case_log_dir(case_dir, json_stem, failed=failed)
    if failed and final_dir != Path(case_dir):
        print(f"Testcase failed — log folder renamed: {final_dir}")
    return final_dir


@dataclass(frozen=True)
class StressAnalysisLogPaths:
    """
    Dedicated analysis logs (separate from main run + console capture).

    One file per role (no short-name duplicates, no hard-coded DeepSeek branding):

    | File | Purpose |
    |------|---------|
    | trace-StressTesting_{stem}_CompleteDetails.log | Full test run (all steps) |
    | trace-StressTesting-console_{stem}_Console.log | Stdout/console mirror |
    | trace-StressTesting-python_{stem}_PYTHON.log | Python validation only |
    | trace-StressTesting-ollama_{stem}_{model}.log | Single Ollama model analysis |
    """

    stem: str
    log_dir: Path
    suite_main: Path
    suite_console: Path
    suite_python: Path
    suite_ollama: Path
    model: str = ""

    @property
    def suite_deepseek(self) -> Path:
        """Alias for older callers."""
        return self.suite_ollama

    @property
    def short_python(self) -> Path:
        """Deprecated: short twin removed; points at the single python log."""
        return self.suite_python

    @property
    def short_deepseek(self) -> Path:
        """Deprecated: short twin removed; points at the single ollama log."""
        return self.suite_ollama

    def paths_for(self, analyzer: str) -> List[Path]:
        key = (analyzer or "").strip().lower()
        if key == "python":
            return [self.suite_python]
        if key in ("ollama", "deepseek", "llm"):
            return [self.suite_ollama]
        raise ValueError(
            f"analyzer must be 'python' or 'ollama' (alias deepseek/llm), got {analyzer!r}"
        )


def resolve_stress_analysis_log_paths(
    log_dir: Union[str, Path],
    stem: str,
    security_type: str = "",
    model: str = "",
) -> StressAnalysisLogPaths:
    """Build one CompleteDetails + console + python + ollama path set under ``log_dir``."""
    safe = _suite_log_stem(stem, security_type)
    root = Path(log_dir)
    root.mkdir(parents=True, exist_ok=True)
    model_name = (model or "").strip()
    return StressAnalysisLogPaths(
        stem=safe,
        log_dir=root,
        suite_main=root / suite_complete_details_log_name(stem, security_type),
        suite_console=root / suite_console_log_name(stem, security_type),
        suite_python=root / suite_python_log_name(stem, security_type),
        suite_ollama=root / suite_ollama_log_name(stem, security_type, model=model_name),
        model=model_name,
    )


def format_analysis_log_header(
    *,
    analyzer: str,
    heading: str,
    testcase_id: str,
    step_id: str,
    paths: StressAnalysisLogPaths,
    model: str = "",
) -> str:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    sid = stars_line_token()
    model_label = (model or getattr(paths, "model", "") or "").strip()
    analyzer_label = (analyzer or "").strip().upper()
    if analyzer_label in ("DEEPSEEK", "LLM"):
        analyzer_label = "OLLAMA"
    if model_label:
        analyzer_label = f"{analyzer_label}/{model_label}"
    lines = [
        "",
        BLOCK_SEP,
        f"{sid} | {heading} | analyzer={analyzer_label}".center(BLOCK_WIDTH)[:BLOCK_WIDTH],
        f"  testcase_id: {testcase_id}".ljust(BLOCK_WIDTH)[:BLOCK_WIDTH],
        f"  step_id: {step_id}".ljust(BLOCK_WIDTH)[:BLOCK_WIDTH],
        f"  timestamp: {ts}".ljust(BLOCK_WIDTH)[:BLOCK_WIDTH],
        f"  model: {model_label or '(n/a)'}".ljust(BLOCK_WIDTH)[:BLOCK_WIDTH],
        f"  suite log:     {paths.suite_main.name}".ljust(BLOCK_WIDTH)[:BLOCK_WIDTH],
        f"  console log:   {paths.suite_console.name}".ljust(BLOCK_WIDTH)[:BLOCK_WIDTH],
        f"  THIS FILE:     {analyzer} analysis (not mixed with main run log)".ljust(BLOCK_WIDTH)[
            :BLOCK_WIDTH
        ],
        LINE_SEP,
        "",
    ]
    return "\n".join(lines)


def write_stress_analysis_log(
    paths: StressAnalysisLogPaths,
    *,
    analyzer: str,
    heading: str,
    body: str,
    testcase_id: str,
    step_id: str = "",
    mode: str = "w",
    model: str = "",
) -> List[Path]:
    """Write analysis content to a single dedicated file (python or ollama)."""
    header = format_analysis_log_header(
        analyzer=analyzer,
        heading=heading,
        testcase_id=testcase_id,
        step_id=step_id,
        paths=paths,
        model=model or paths.model,
    )
    payload = header + (body or "") + ("\n" if body and not body.endswith("\n") else "")
    written: List[Path] = []
    for target in paths.paths_for(analyzer):
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, mode, encoding="utf-8") as fp:
            fp.write(payload)
        written.append(target)
    return written


def peek_testcase_stars_id(json_path: Path) -> str:
    """Read ``testcase_id`` from JSON if present; else use file stem."""
    try:
        with open(json_path, "r", encoding="utf-8") as fp:
            data = json.load(fp)
        tid = data.get("testcase_id")
        if isinstance(tid, str) and tid.strip():
            return tid.strip()
    except Exception:
        pass
    stem = json_path.stem if json_path.suffix else json_path.name
    return stem or "Unknown"


def discover_json_testcase_files(json_folder: Path) -> List[Path]:
    """
    Discover JSON testcases in ``json_folder`` only (no subdirectories).

    Skips ``*.processed`` archives. When multiple files share the same
    ``testcase_id``, the first file in sorted name order is kept.
    """
    if not json_folder.is_dir():
        return []
    candidates = sorted(json_folder.glob("*.json"), key=lambda p: str(p).replace("\\", "/"))
    seen_ids: dict[str, Path] = {}
    result: List[Path] = []
    for path in candidates:
        if not path.is_file():
            continue
        if path.name.endswith(".processed"):
            continue
        tid = peek_testcase_stars_id(path)
        if tid in seen_ids:
            continue
        seen_ids[tid] = path
        result.append(path)
    return result


def ensure_input_dirs() -> None:
    """Create input queue and processed archive folders."""
    STRESS_INPUT_DIR.mkdir(parents=True, exist_ok=True)
    STRESS_INPUT_PROCESSED_DIR.mkdir(parents=True, exist_ok=True)


def discover_input_testcase_files() -> List[Path]:
    """JSON files waiting in ``input/`` (runners consume from here)."""
    ensure_input_dirs()
    return discover_json_testcase_files(STRESS_INPUT_DIR)


def describe_step_actions(actions: Any) -> str:
    """Compact action list for logs, including sleep seconds."""
    bits: List[str] = []
    for action in actions if isinstance(actions, list) else []:
        if not isinstance(action, dict):
            bits.append("?")
            continue
        kind = str(action.get("type") or "").strip().lower()
        if not kind and isinstance(action.get("print"), str):
            kind = "print"
        if kind in ("sleep", "wait"):
            try:
                sec = float(action.get("seconds") or action.get("duration") or 0)
            except (TypeError, ValueError):
                sec = 0.0
            bits.append(f"{kind}:{sec:g}s")
        else:
            bits.append(kind or "?")
    return ", ".join(bits) if bits else "(no actions)"


def summarize_json_testcase(data: Any, fallback_id: str = "") -> Dict[str, Any]:
    """Parse a testcase dict into steps, sleeps, and titles (JSON order)."""
    plan: Dict[str, Any] = {
        "testcase_id": fallback_id or "Unknown",
        "description": "",
        "n_steps": 0,
        "step_titles": [],
        "step_details": [],
        "sleeps": [],
        "sleep_total": 0.0,
        "error": "",
    }
    if not isinstance(data, dict):
        plan["error"] = "JSON root is not an object"
        return plan
    tid = data.get("testcase_id")
    if isinstance(tid, str) and tid.strip():
        plan["testcase_id"] = tid.strip()
    plan["description"] = str(data.get("description") or "")
    steps = data.get("steps") or []
    if not isinstance(steps, list):
        plan["error"] = "steps is not a list"
        return plan
    plan["n_steps"] = len(steps)
    sleeps: List[float] = []
    titles: List[str] = []
    details: List[str] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        sid = step.get("step_id", "?")
        title = str(step.get("title") or f"step {sid}")
        titles.append(title)
        actions = step.get("actions") or []
        details.append(f"{sid}. {title}  [{describe_step_actions(actions)}]")
        for action in actions if isinstance(actions, list) else []:
            if not isinstance(action, dict):
                continue
            kind = str(action.get("type") or "").lower()
            if kind in ("sleep", "wait"):
                try:
                    sleeps.append(float(action.get("seconds") or action.get("duration") or 0))
                except (TypeError, ValueError):
                    sleeps.append(0.0)
    plan["step_titles"] = titles
    plan["step_details"] = details
    plan["sleeps"] = sleeps
    plan["sleep_total"] = float(sum(sleeps))
    return plan


def format_json_run_plan_lines(plan: Dict[str, Any], filename: str = "") -> List[str]:
    lines = ["JSON RUN PLAN (this file only - sleeps will be waited in full)"]
    if filename:
        lines.append(f"  file         : {filename}")
    lines.append(f"  testcase_id  : {plan.get('testcase_id')}")
    if plan.get("description"):
        lines.append(f"  description  : {plan['description']}")
    if plan.get("error"):
        lines.append(f"  error        : {plan['error']}")
        return lines
    lines.append(f"  steps        : {plan.get('n_steps')}")
    for detail in plan.get("step_details") or []:
        lines.append(f"    {detail}")
    sleeps = plan.get("sleeps") or []
    lines.append(f"  sleep actions: {len(sleeps)}  seconds={sleeps}")
    lines.append(f"  sleep total  : {float(plan.get('sleep_total') or 0):.0f}s")
    return lines


def resolve_testcase_files_from_cli(argv: Optional[List[str]] = None) -> List[Path]:
    """
    If the command line lists ``.json`` paths, run only those files (in order).
    Otherwise scan ``input/*.json`` as before.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    paths: List[Path] = []
    for raw in args:
        if not raw or str(raw).startswith("-"):
            continue
        path = Path(raw)
        if path.suffix.lower() != ".json":
            continue
        if not path.is_absolute():
            path = _STRESS_PROJECT_ROOT / path
        paths.append(path)
    if not paths:
        found = discover_input_testcase_files()
        print(
            f"No CLI .json path — scanning input/ for {len(found)} file(s): "
            f"{[p.name for p in found]}",
            flush=True,
        )
        return found
    found: List[Path] = []
    for path in paths:
        if path.is_file():
            found.append(path)
        else:
            print(f"Warning: JSON not found: {path}", flush=True)
    print(
        f"CLI pinned {len(found)} JSON file(s); extra files in input/ will NOT run this process:",
        flush=True,
    )
    for path in found:
        print(f"  {path}", flush=True)
    return found


def archive_processed_testcase(json_path: Path) -> Path:
    """
    Move a processed testcase from ``input/`` to ``input/processed/``.

    ``Alloc_CA_001.json`` becomes ``input/processed/Alloc_CA_001.json.processed``.
    """
    source = Path(json_path)
    if not source.is_file():
        raise FileNotFoundError(f"Not a file: {source}")
    try:
        source.resolve().relative_to(STRESS_INPUT_DIR.resolve())
    except ValueError as exc:
        raise ValueError(f"File is not under input folder: {source}") from exc
    if source.parent.resolve() == STRESS_INPUT_PROCESSED_DIR.resolve():
        return source

    ensure_input_dirs()
    dest = STRESS_INPUT_PROCESSED_DIR / f"{source.name}.processed"
    if dest.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = STRESS_INPUT_PROCESSED_DIR / f"{source.stem}_{stamp}{source.suffix}.processed"
    shutil.move(str(source), str(dest))
    return dest


# ---------------------------------------------------------------------------
# Run session id (set once from __main__ before handlers are configured)
# ---------------------------------------------------------------------------


class TraceStressFormatter(logging.Formatter):
    """
    One line per record, prefixed with ***_<run_id>_*** for grep-friendly sessions.
    Multiline messages: continuation lines are indented under the timestamp column.
    """

    def format(self, record: logging.LogRecord) -> str:
        sid = stars_line_token()
        ts = self.formatTime(record, "%Y-%m-%d %H:%M:%S")
        level = (record.levelname or "?")[:8].ljust(8)
        func = (record.funcName or "-")[:22].ljust(22)
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)
        base_len = len(sid) + len(ts) + len(level) + len(func) + 12
        if "\n" in msg:
            indent = " " * min(base_len, 72)
            msg = ("\n" + indent).join(msg.splitlines())
        return f"{sid} | {ts} | {level} | {func} | {msg}"


def make_trace_formatter() -> TraceStressFormatter:
    return TraceStressFormatter()


def configure_dual_handlers(
    logger: logging.Logger, file_path: str, *, file_mode: str = "w"
) -> None:
    """File + console handlers, UTF-8, TraceStressFormatter; replaces existing handlers."""
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass
    fmt = make_trace_formatter()
    fh = logging.FileHandler(file_path, mode=file_mode, encoding="utf-8")
    fh.setLevel(logging.INFO)
    fh.setFormatter(fmt)
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)
    _orig_ch_emit = ch.emit

    def _safe_emit(record: logging.LogRecord) -> None:
        try:
            _orig_ch_emit(record)
        except UnicodeEncodeError:
            record.msg = sanitize_console_text(str(record.getMessage()))
            record.args = ()
            _orig_ch_emit(record)

    ch.emit = _safe_emit  # type: ignore[method-assign]
    logger.addHandler(fh)
    logger.addHandler(ch)


def append_text_banner(file_path: Path, text: str) -> None:
    """Append a raw banner to the console-capture file (no logging formatter)."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    with open(file_path, "a", encoding="utf-8") as fp:
        fp.write(text)
        if not text.endswith("\n"):
            fp.write("\n")


def format_session_banner(
    *,
    suite_label: str,
    run_id: str,
    main_log: Path,
    console_log: Optional[Path],
) -> str:
    sid = stars_line_token(run_id)
    lines = [
        "",
        "",
        BLOCK_SEP,
        sid.center(BLOCK_WIDTH)[:BLOCK_WIDTH],
        f"  TRACE STRESS TESTING  |  {suite_label}".ljust(BLOCK_WIDTH)[:BLOCK_WIDTH],
        f"  Structured log:  {main_log}".ljust(BLOCK_WIDTH)[:BLOCK_WIDTH],
    ]
    if console_log is not None:
        lines.append(f"  Console capture:  {console_log}".ljust(BLOCK_WIDTH)[:BLOCK_WIDTH])
    lines.append(BLOCK_SEP)
    lines.extend(["", ""])
    return "\n".join(lines)


def emit_session_banner(
    logger: logging.Logger,
    sanitize: Callable[[str], str],
    *,
    suite_label: str,
    run_id: str,
    main_log: Path,
    console_log: Optional[Path],
) -> None:
    """Write the same visual block to the logger and optionally append to console file."""
    body = format_session_banner(
        suite_label=suite_label,
        run_id=run_id,
        main_log=main_log,
        console_log=console_log,
    )
    for line in body.splitlines():
        logger.info(sanitize(line) if line.strip() else sanitize(" "))
    if console_log is not None:
        append_text_banner(console_log, body)


def log_step_frame(
    logger: logging.Logger,
    sanitize: Callable[[str], str],
    *,
    log_prefix: str,
    step_id: str,
    title: str,
    phase: str,
) -> None:
    """Readable block around step start/end in log files."""
    token = stars_line_token()
    sub = f"{token}  ***_{phase}_***  {log_prefix}  step={step_id}  |  {title}"
    if len(sub) > BLOCK_WIDTH - 4:
        sub = sub[: BLOCK_WIDTH - 7] + "..."
    logger.info(sanitize(" "))
    logger.info(sanitize(BLOCK_SEP))
    logger.info(sanitize(sub))
    logger.info(sanitize(LINE_SEP))
    logger.info(sanitize(" "))


def log_chunked(
    logger: logging.Logger,
    sanitize: Callable[[str], str],
    prefix: str,
    text: str,
    level: int = logging.INFO,
    max_chunk: int = 10000,
) -> None:
    """Chunked payload with clear BEGIN/END borders."""
    logger.log(level, sanitize(LINE_SEP))
    logger.log(level, sanitize(f"  >>> CHUNKED BEGIN  {prefix}"))
    if not text:
        logger.log(level, sanitize(f"  {prefix}: (empty)"))
        logger.log(level, sanitize(f"  <<< CHUNKED END    {prefix}"))
        logger.log(level, sanitize(LINE_SEP))
        return
    t = text if isinstance(text, str) else str(text)
    n = len(t)
    if n <= max_chunk:
        logger.log(level, sanitize(f"  {prefix}: {t}"))
        logger.log(level, sanitize(f"  <<< CHUNKED END    {prefix}"))
        logger.log(level, sanitize(LINE_SEP))
        return
    total = (n + max_chunk - 1) // max_chunk
    for i in range(0, n, max_chunk):
        part = i // max_chunk + 1
        chunk = t[i : i + max_chunk]
        logger.log(level, sanitize(f"  {prefix} [part {part}/{total}]: {chunk}"))
    logger.log(level, sanitize(f"  <<< CHUNKED END    {prefix}  ({total} parts)"))
    logger.log(level, sanitize(LINE_SEP))
