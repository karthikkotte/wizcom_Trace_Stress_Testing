"""
Real-time trading orchestrator (standalone).

Reads ONLY: json/JPM_Real_Trading/RealTime_Trade.json

Does NOT use process_json_testcases_Gem / Nemo / Rates.

Executes RealTime_Trade.json steps. When it hits type=run_adapter_trade_jsons,
adapter dirs are taken from that action in RealTime_Trade.json (not hardcoded).
"""

from __future__ import annotations

import atexit
import heapq
import json
import logging
import os
import queue
import random
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import pyodbc

try:
    import paramiko

    HAS_PARAMIKO = True
except ImportError:
    HAS_PARAMIKO = False

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_HELPER = ROOT / "helper_Scripts"
if _HELPER.is_dir() and str(_HELPER) not in sys.path:
    sys.path.insert(0, str(_HELPER))

try:
    from trace_stress_logging import TeeStdout, ensure_console_utf8, register_session_tee
except ImportError:

    def ensure_console_utf8() -> None:
        return None

    class TeeStdout:  # type: ignore[no-redef]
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
            path.parent.mkdir(parents=True, exist_ok=True)
            if self.file_handle is not None:
                try:
                    self.file_handle.close()
                except Exception:
                    pass
            self.file_handle = open(path, "w" if truncate else "a", encoding="utf-8")

        def _stamp(self, data: str) -> str:
            if not data:
                return data
            parts = data.splitlines(keepends=True)
            out = []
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
                    self.original_stdout.write(chunk)
                    self.original_stdout.flush()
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
                self._console_q.put_nowait(stamped)
            except queue.Full:
                pass
            return len(data) if isinstance(data, str) else 0

        def flush(self) -> None:
            if self.file_handle is not None:
                try:
                    self.file_handle.flush()
                except Exception:
                    pass

    def register_session_tee(tee) -> None:
        return None


REALTIME_JSON = (
    ROOT
    / "json"
    / "WithOUT_Start_Stop_Scripts"
    / "JPM_Real_Trading"
    / "RealTime_Trade.json"
)
LOG_ROOT = ROOT / "logs" / "realTimeTrading"

logger = logging.getLogger("realTime_Trading")

# Background python jobs started with background=true (e.g. session switch)
_BACKGROUND_PROCS: Dict[str, subprocess.Popen] = {}
_BACKGROUND_META: Dict[str, Dict[str, Any]] = {}
_CLEANUP_DONE = False

# Default: allow DELETE SQL and linux mv/cp.
# Use --safe to skip DELETE, block mv/cp, and skip temp JSON writes.
_SKIP_DELETES = False
_WRITE_TEMP = False


def _is_delete_sql(statement: str) -> bool:
    return bool(re.match(r"^\s*DELETE\b", statement or "", flags=re.IGNORECASE))


def _is_file_move_or_copy_command(command: str) -> bool:
    """True for shell mv/cp file ops (not substrings inside longer words)."""
    return bool(
        re.search(
            r"(^|[;&|\n]\s*|^\s*)(mv|cp)\b",
            command or "",
            flags=re.IGNORECASE | re.MULTILINE,
        )
    )


def _stop_background_job(
    *,
    name: Optional[str] = None,
    script_hint: Optional[str] = None,
    testcase_id: str = "",
    step_id: str = "",
) -> bool:
    """Terminate a background python job by name and/or script path hint."""
    prefix = f"[{testcase_id}] Step {step_id}: " if testcase_id or step_id else ""
    stopped_any = False

    targets: List[str] = []
    if name and name in _BACKGROUND_PROCS:
        targets.append(name)
    elif name:
        for k in list(_BACKGROUND_PROCS.keys()):
            if k == name or name.lower() in k.lower():
                targets.append(k)
    if script_hint:
        hint = script_hint.replace("\\", "/").lower()
        for k, meta in list(_BACKGROUND_META.items()):
            script = str(meta.get("script") or "").replace("\\", "/").lower()
            if hint in script or Path(script).name.lower() == Path(hint).name.lower():
                if k not in targets:
                    targets.append(k)

    if not targets and not name and not script_hint:
        targets = list(_BACKGROUND_PROCS.keys())

    for job in targets:
        proc = _BACKGROUND_PROCS.get(job)
        meta = _BACKGROUND_META.get(job) or {}
        if proc is None:
            continue
        pid = proc.pid
        print(f"{prefix}stopping background job name={job!r} pid={pid}")
        try:
            if proc.poll() is None:
                if sys.platform == "win32":
                    subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    try:
                        proc.wait(timeout=10)
                    except Exception:
                        pass
                else:
                    proc.terminate()
                    try:
                        proc.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        print(f"{prefix}terminate timed out — killing pid={pid}")
                        proc.kill()
                        proc.wait(timeout=10)
            else:
                print(f"{prefix}job {job!r} already exited code={proc.returncode}")
        except Exception as exc:
            print(f"{prefix}WARNING stop via Popen failed: {exc}")
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T", "/F"],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
            except Exception as exc2:
                print(f"{prefix}WARNING taskkill failed: {exc2}")
        finally:
            log_fh = meta.get("log_fh")
            if log_fh is not None:
                try:
                    log_fh.close()
                except Exception:
                    pass
            _BACKGROUND_PROCS.pop(job, None)
            _BACKGROUND_META.pop(job, None)
            stopped_any = True
            print(f"{prefix}stopped background job name={job!r}")

    if script_hint or name:
        needle = (script_hint or name or "").replace("\\", "/").lower()
        if needle:
            try:
                if sys.platform == "win32":
                    safe = needle.replace("'", "")
                    ps = (
                        "Get-CimInstance Win32_Process -Filter \"Name = 'python.exe' OR Name = 'pythonw.exe'\" | "
                        f"Where-Object {{ $_.CommandLine -and $_.CommandLine.ToLower().Contains('{safe}') }} | "
                        "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; "
                        "Write-Output $_.ProcessId }"
                    )
                    completed = subprocess.run(
                        ["powershell", "-NoProfile", "-Command", ps],
                        capture_output=True,
                        text=True,
                        timeout=60,
                    )
                    pids = [
                        ln.strip()
                        for ln in (completed.stdout or "").splitlines()
                        if ln.strip().isdigit()
                    ]
                else:
                    # Linux/Docker: find python processes by command line, skip our own PID
                    completed = subprocess.run(
                        ["ps", "-eo", "pid=,args="],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    pids = []
                    me = str(os.getpid())
                    for ln in (completed.stdout or "").splitlines():
                        parts = ln.strip().split(None, 1)
                        if len(parts) < 2:
                            continue
                        pid, args = parts[0], parts[1].lower()
                        if pid == me:
                            continue
                        if "python" in args and needle in args.replace("\\", "/"):
                            pids.append(pid)
                            try:
                                os.kill(int(pid), signal.SIGTERM)
                            except ProcessLookupError:
                                pass
                if pids:
                    print(f"{prefix}killed stray python pid(s): {', '.join(pids)}")
                    stopped_any = True
            except Exception as exc:
                print(f"{prefix}WARNING stray process scan failed: {exc}")

    if not stopped_any:
        print(f"{prefix}no matching background session-switch process found to stop")
    return stopped_any


def cleanup_background_jobs(reason: str = "exit") -> None:
    """Stop all tracked background jobs + gateway_session_test.py (Ctrl+C / exit)."""
    global _CLEANUP_DONE
    if _CLEANUP_DONE:
        return
    _CLEANUP_DONE = True
    try:
        print(f"\n[cleanup:{reason}] stopping background jobs (incl. session switch)...")
    except Exception:
        pass
    try:
        _stop_background_job(testcase_id="cleanup", step_id=reason)
    except Exception as exc:
        try:
            print(f"[cleanup:{reason}] WARNING tracked stop failed: {exc}")
        except Exception:
            pass
    try:
        _stop_background_job(
            name="session_switch",
            script_hint="gateway_session_test.py",
            testcase_id="cleanup",
            step_id=reason,
        )
    except Exception as exc:
        try:
            print(f"[cleanup:{reason}] WARNING session_switch stop failed: {exc}")
        except Exception:
            pass


def _install_signal_handlers() -> None:
    """Ensure Ctrl+C / terminate also kills gateway_session_test.py."""

    def _handler(signum, frame) -> None:  # type: ignore[no-untyped-def]
        try:
            sig_name = signal.Signals(signum).name
        except Exception:
            sig_name = str(signum)
        cleanup_background_jobs(reason=f"signal_{sig_name}")
        if signum == getattr(signal, "SIGINT", None):
            raise KeyboardInterrupt
        raise SystemExit(128 + int(signum))

    for sig_name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _handler)
        except Exception:
            pass

    atexit.register(lambda: cleanup_background_jobs("atexit"))


def _emit(msg: str) -> None:
    """Console + file logger (stdout is also tee'd to console log)."""
    print(msg)
    logger.info(msg)


def setup_run_logging():
    """
    Create logs/realTimeTrading/<run_id>/ with:
      - details.log  (logging module)
      - console.log  (all stdout tee)
      - runtime/     (temp prepared JSONs)
    """
    LOG_ROOT.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    run_dir = LOG_ROOT / f"run_{run_id}"
    run_dir.mkdir(parents=True, exist_ok=True)
    runtime_dir = run_dir / "runtime"
    runtime_dir.mkdir(parents=True, exist_ok=True)

    details_log = run_dir / "details.log"
    console_log = run_dir / "console.log"

    logger.setLevel(logging.INFO)
    for h in list(logger.handlers):
        logger.removeHandler(h)
        try:
            h.close()
        except Exception:
            pass

    fmt = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    fh = logging.FileHandler(details_log, mode="w", encoding="utf-8")
    fh.setLevel(logging.INFO)
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    original_stdout = sys.stdout
    tee = TeeStdout(original_stdout, None)
    tee.bind_console_path(console_log, truncate=True)
    register_session_tee(tee)
    sys.stdout = tee

    banner = (
        f"{'=' * 70}\n"
        f"realTime_Trading run_id={run_id}\n"
        f"log_dir={run_dir}\n"
        f"details={details_log}\n"
        f"console={console_log}\n"
        f"{'=' * 70}\n"
    )
    print(banner)
    logger.info("Logging initialized under %s", run_dir)
    return run_dir, runtime_dir, details_log, tee


# ---------------------------------------------------------------------------
# dates / id helpers
# ---------------------------------------------------------------------------

_FUTURE_TM_MAX_PER_HOUR = 10
_future_tm_by_hour: Dict[str, int] = {}
_last_tm_execution = "00:00:00.0000000"


def _pick_tm_execution(now: Optional[datetime] = None) -> str:
    """Most trades: 00:00:00-00:30:00. At most 10/hour use a time after now."""
    global _last_tm_execution
    now = now or datetime.now()
    hour_key = now.strftime("%Y%m%d%H")
    used = _future_tm_by_hour.get(hour_key, 0)
    if used < _FUTURE_TM_MAX_PER_HOUR and random.random() < 0.02:
        _future_tm_by_hour[hour_key] = used + 1
        future = now + timedelta(seconds=random.randint(60, 1800))
        value = future.strftime("%H:%M:%S.%f")[:-3] + "0"
        _last_tm_execution = value
        _emit(
            f"  tm_execution FUTURE ({used + 1}/{_FUTURE_TM_MAX_PER_HOUR} this hour): {value}"
        )
        return value
    secs = random.randint(0, 30 * 60)
    mm, ss = divmod(secs, 60)
    frac = random.randint(0, 9_999_999)
    value = f"00:{mm:02d}:{ss:02d}.{frac:07d}"
    _last_tm_execution = value
    return value


def _now_parts() -> Tuple[str, str, str, str, datetime]:
    now = datetime.now()
    id_stamp = now.strftime("%Y%m%d%H%M%S%f")[:-3]
    current_timestamp = now.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    yesterday = now - timedelta(days=1)
    midnight_yesterday = yesterday.strftime("%Y-%m-%d") + " 00:00:00.0000000"
    tm_execution = "00:00:00.0000000"
    return id_stamp, current_timestamp, midnight_yesterday, tm_execution, now


def _make_stars_id(adapter_name: str, when: datetime, seq: int = 0) -> str:
    """
    stars_trade_id / testcase_id: up to 20 chars (column varchar(25)).

    Format: {A}{YYYYMMDDHHMMSSmmm}{NN}  (1 + 17 + 2 = 20)
      A    = first letter of adapter (G/N/R/...)
      body = full date-time to millis
      NN   = seq % 100 (extra uniqueness within the same ms window)
    seq also bumps millis so high-volume runs stay unique.
    """
    letter = re.sub(r"[^A-Za-z0-9]", "", adapter_name or "X")[:1].upper() or "X"
    when2 = when + timedelta(milliseconds=seq)
    body = when2.strftime("%Y%m%d%H%M%S%f")[:-3]  # YYYYMMDDHHMMSSmmm = 17
    suffix = f"{seq % 100:02d}"
    stars_id = f"{letter}{body}{suffix}"
    return stars_id[:20]


def _pick_jsons(folder: Path) -> List[Path]:
    if not folder.is_dir():
        return []
    # Adapter folders contain dedicated NEW/CORR/CANC templates. Generic runs
    # start from NEW; lifecycle scheduling resolves the sibling templates.
    new_templates = sorted(folder.glob("*_New.json"))
    return new_templates or sorted(folder.glob("*.json"))


def _replace_trade_id(data: Dict[str, Any], old_id: str, new_id: str) -> Dict[str, Any]:
    data = deepcopy(data)
    data["testcase_id"] = new_id
    blob = json.dumps(data, ensure_ascii=False)
    if old_id:
        blob = blob.replace(old_id, new_id)
    return json.loads(blob)


def _stamp_sql_datetimes(
    statement: str,
    midnight_yesterday: str,
    current_timestamp: str,
    tm_execution: str,
) -> str:
    date_only = current_timestamp.split(" ")[0] + " 00:00:00.0000000"
    stmt = statement
    stmt = re.sub(
        r"dt_entr_trd\s*=\s*'[^']*'",
        f"dt_entr_trd='{date_only}'",
        stmt,
        flags=re.IGNORECASE,
    )
    stmt = re.sub(
        r"tm_execution\s*=\s*'[^']*'",
        f"tm_execution='{tm_execution}'",
        stmt,
        flags=re.IGNORECASE,
    )
    stmt = re.sub(
        r"dt_chng_oper\s*=\s*'[^']*'",
        f"dt_chng_oper='{midnight_yesterday}'",
        stmt,
        flags=re.IGNORECASE,
    )
    return stmt


_EXTREME_REJECT_RATE = 0.10
_EXTREME_NOT_REPORTABLE_RATE = 0.10


def _extremes_from_action(action: Dict[str, Any]) -> Tuple[float, float]:
    cfg = action.get("random_extremes") or {}
    reject_rate = float(cfg.get("reject_price_rate", _EXTREME_REJECT_RATE))
    not_reportable_rate = float(
        cfg.get("not_reportable_rate", _EXTREME_NOT_REPORTABLE_RATE)
    )
    return max(0.0, reject_rate), max(0.0, not_reportable_rate)


def _pick_transaction_extreme(
    reject_rate: float,
    not_reportable_rate: float,
) -> Optional[str]:
    """Pick at most one extreme per transaction. Never 555 and reportable=N together."""
    want_reject = reject_rate > 0 and random.random() < reject_rate
    want_nr = not_reportable_rate > 0 and random.random() < not_reportable_rate
    if want_reject and want_nr:
        return random.choice(["reject_price", "not_reportable"])
    if want_reject:
        return "reject_price"
    if want_nr:
        return "not_reportable"
    return None


def _set_insert_column(stmt: str, column: str, value: str) -> str:
    stripped = stmt.lstrip()
    if not stripped.upper().startswith("INSERT"):
        return stmt
    cols_open = stmt.find("(")
    cols_close = stmt.find(")", cols_open)
    upper = stmt.upper()
    values_kw = upper.find("VALUES", cols_close)
    if cols_open < 0 or cols_close < 0 or values_kw < 0:
        return stmt
    vals_open = stmt.find("(", values_kw)
    vals_close = stmt.rfind(")")
    if vals_open < 0 or vals_close < 0:
        return stmt
    cols = [c.strip() for c in stmt[cols_open + 1 : cols_close].split(",")]
    try:
        idx = [c.lower() for c in cols].index(column.lower())
    except ValueError:
        return stmt
    raw = stmt[vals_open + 1 : vals_close]
    vals = re.split(r",(?=(?:[^']*'[^']*')*[^']*$)", raw)
    if idx >= len(vals):
        return stmt
    vals[idx] = value
    return stmt[: vals_open + 1] + ",".join(vals) + stmt[vals_close:]


def _set_update_column(stmt: str, column: str, value: str) -> str:
    stripped = stmt.lstrip()
    if not stripped.upper().startswith("UPDATE"):
        return stmt
    pat = re.compile(
        rf"(?i)\b{re.escape(column)}\s*=\s*(?:'[^']*'|[^\s,]+)"
    )
    if pat.search(stmt):
        return pat.sub(f"{column}={value}", stmt, count=1)
    return re.sub(r"(?i)\s+WHERE\s+", f",{column}={value} WHERE ", stmt, count=1)


def _rewrite_sql_extreme(stmt: str, extreme: str) -> str:
    if extreme == "reject_price":
        stmt = _set_insert_column(stmt, "pr_imnt_trd_trcy", "555")
        stmt = _set_update_column(stmt, "pr_imnt_trd_trcy", "555")
    elif extreme == "not_reportable":
        stmt = _set_insert_column(stmt, "reportable", "'N'")
        stmt = _set_update_column(stmt, "reportable", "'N'")
    return stmt


def _apply_transaction_extreme(data: Dict[str, Any], extreme: Optional[str]) -> Optional[str]:
    if not extreme:
        return None
    for step in data.get("steps") or []:
        for action in step.get("actions") or []:
            if (
                isinstance(action, dict)
                and str(action.get("type") or "").lower() == "sql"
                and action.get("statement")
            ):
                action["statement"] = _rewrite_sql_extreme(action["statement"], extreme)
    data["extreme"] = extreme
    return extreme


def _prepare_adapter_testcase(
    src: Path,
    new_id: str,
    midnight_yesterday: str,
    current_timestamp: str,
    tm_execution: str,
) -> Dict[str, Any]:
    data = json.loads(src.read_text(encoding="utf-8"))
    old_id = str(data.get("testcase_id") or "")
    data = _replace_trade_id(data, old_id, new_id)
    tm_execution = _pick_tm_execution()
    quoted_tm = f"'{tm_execution}'"
    for step in data.get("steps") or []:
        for action in step.get("actions") or []:
            if not isinstance(action, dict):
                continue
            if action.get("type", "").lower() in ("sql", "select") and action.get("statement"):
                stmt = _stamp_sql_datetimes(
                    action["statement"],
                    midnight_yesterday,
                    current_timestamp,
                    tm_execution,
                )
                stmt = _set_insert_column(stmt, "tm_execution", quoted_tm)
                action["statement"] = stmt
    return data


_LIFECYCLE_MESSAGE_COUNTS = {
    "new_modify": 2,
    "new_modify_cancel": 3,
    "new_cancel": 2,
}

# Gap between legs of the *same* trade: NEW → +5 min CORR → +5 min CANC.
# Follow-ups are scheduled; other NEWs keep sending during that wait.
_LIFECYCLE_LEG_SETTLE_SECONDS = 300.0
_LIFECYCLE_NEW_GAP_SECONDS = 1.0


def _allocate_equal_lifecycle_mix(total_messages: int) -> Dict[str, int]:
    """Return the most even lifecycle counts that exactly use the message budget."""
    if total_messages < 2:
        raise ValueError("lifecycle total_messages must be >= 2")

    names = list(_LIFECYCLE_MESSAGE_COUNTS)
    best: Optional[Tuple[Tuple[int, int, int], Dict[str, int]]] = None
    for modify_cancel_count in range((total_messages // 3) + 1):
        remaining = total_messages - (3 * modify_cancel_count)
        if remaining < 0 or remaining % 2:
            continue
        two_message_flows = remaining // 2
        new_modify_count = two_message_flows // 2
        new_cancel_count = two_message_flows - new_modify_count
        counts = {
            "new_modify": new_modify_count,
            "new_modify_cancel": modify_cancel_count,
            "new_cancel": new_cancel_count,
        }
        values = [counts[name] for name in names]
        score = (
            max(values) - min(values),
            sum(abs(values[i] - values[(i + 1) % len(values)]) for i in range(len(values))),
            -sum(values),
        )
        if best is None or score < best[0]:
            best = (score, counts)

    if best is None:
        raise ValueError(
            f"total_messages={total_messages} cannot be composed from 2/3-message lifecycles"
        )
    return best[1]


def _interleave_lifecycle_mix(counts: Dict[str, int]) -> List[str]:
    """Interleave lifecycle names so one flow is not sent in a large block."""
    remaining = dict(counts)
    ordered: List[str] = []
    names = list(_LIFECYCLE_MESSAGE_COUNTS)
    while any(remaining.get(name, 0) > 0 for name in names):
        for name in names:
            if remaining.get(name, 0) > 0:
                ordered.append(name)
                remaining[name] -= 1
    return ordered


def _lifecycle_followup_kinds(lifecycle: str) -> List[str]:
    if lifecycle == "new_modify":
        return ["Corr"]
    if lifecycle == "new_modify_cancel":
        return ["Corr", "Canc"]
    if lifecycle == "new_cancel":
        return ["Canc"]
    raise ValueError(f"Unsupported lifecycle: {lifecycle}")


def _prepare_leg_testcase(
    new_template: Path,
    kind: str,
    new_id: str,
    midnight_yesterday: str,
    current_timestamp: str,
    tm_execution: str,
) -> Dict[str, Any]:
    src = (
        new_template
        if kind == "New"
        else _lifecycle_template_path(new_template, kind)
    )
    return _prepare_adapter_testcase(
        src,
        new_id,
        midnight_yesterday,
        current_timestamp,
        tm_execution,
    )


def _lifecycle_template_path(new_template: Path, kind: str) -> Path:
    suffix = "_New"
    if not new_template.stem.endswith(suffix):
        raise ValueError(f"Expected *_New.json lifecycle template, got {new_template.name}")
    path = new_template.with_name(
        new_template.stem[: -len(suffix)] + f"_{kind}.json"
    )
    if not path.is_file():
        raise FileNotFoundError(f"Missing {kind} lifecycle template: {path}")
    return path


def _append_template_steps(
    target: Dict[str, Any],
    source: Dict[str, Any],
    settle_seconds: float = 0.0,
) -> None:
    steps = target.setdefault("steps", [])
    if settle_seconds > 0 and steps:
        steps.append(
            {
                "step_id": str(len(steps) + 1),
                "title": "Settle previous lifecycle leg",
                "actions": [
                    {
                        "type": "sleep",
                        "seconds": settle_seconds,
                        "lifecycle_settle": True,
                    }
                ],
            }
        )
    for source_step in source.get("steps") or []:
        step = deepcopy(source_step)
        step["step_id"] = str(len(steps) + 1)
        steps.append(step)


def _prepare_lifecycle_testcase(
    new_template: Path,
    new_id: str,
    midnight_yesterday: str,
    current_timestamp: str,
    tm_execution: str,
    lifecycle: str,
    settle_seconds: float = 0.0,
) -> Dict[str, Any]:
    """Compose a lifecycle from the adapter's dedicated New/Corr/Canc JSONs.

    One stars_trade_id / testcase_id (new_id) is shared by every message in the
    flow: NEW+CORR, NEW+CORR+CANC, or NEW+CANC.
    """
    if lifecycle not in _LIFECYCLE_MESSAGE_COUNTS:
        raise ValueError(f"Unsupported lifecycle: {lifecycle}")

    data = _prepare_adapter_testcase(
        new_template,
        new_id,
        midnight_yesterday,
        current_timestamp,
        tm_execution,
    )
    kinds: List[str]
    if lifecycle == "new_modify":
        kinds = ["Corr"]
    elif lifecycle == "new_modify_cancel":
        kinds = ["Corr", "Canc"]
    else:
        kinds = ["Canc"]

    for kind in kinds:
        template = _lifecycle_template_path(new_template, kind)
        # Same new_id on Corr/Canc so the whole lifecycle shares stars_trade_id.
        part = _prepare_adapter_testcase(
            template,
            new_id,
            midnight_yesterday,
            current_timestamp,
            tm_execution,
        )
        _append_template_steps(data, part, settle_seconds=settle_seconds)

    data["lifecycle"] = lifecycle
    data["message_count"] = _LIFECYCLE_MESSAGE_COUNTS[lifecycle]
    return data


def _write_temp_json(data: Dict[str, Any], work_dir: Path, name: str) -> Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    out = work_dir / name
    out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


# ---------------------------------------------------------------------------
# DB / SSH
# ---------------------------------------------------------------------------

def get_database_connection(credentials: Dict[str, Any]) -> pyodbc.Connection:
    connection_url = credentials.get("connection_url", "")
    server = credentials.get("server", "192.168.1.14")
    port = str(credentials.get("port", "1433"))
    database = credentials.get("database_name", "trace_fix")
    username = credentials.get("username", "sa")
    password = credentials.get("password", "")

    if connection_url and "jdbc:sqlserver://" in connection_url:
        url_part = connection_url.split("jdbc:sqlserver://", 1)[1]
        server_port = url_part.split(";", 1)[0]
        if ":" in server_port:
            server, port = server_port.split(":", 1)
        else:
            server = server_port
        if "databaseName=" in connection_url:
            database = connection_url.split("databaseName=", 1)[1].split(";", 1)[0]

    conn_str = (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};"
        f"SERVER={server};"
        f"DATABASE={database};"
        f"UID={username};"
        f"PWD={password};"
        f"PORT={port};"
        f"TrustServerCertificate=yes"
    )
    # Fresh connection per open; autocommit off so commit/close lifecycle is explicit.
    conn = pyodbc.connect(conn_str, autocommit=False)
    return conn


class DbConnectionManager:
    """
    Open connection only when SQL/SELECT needs it.
    After COMMIT (or ROLLBACK), close that connection immediately.
    Guarantees no leftover live connections after close_all().
    """

    def __init__(
        self,
        creds_by_name: Dict[str, Dict[str, Any]],
        *,
        log_fn: Any = print,
        tag: str = "",
    ) -> None:
        self.creds_by_name = creds_by_name
        self.log_fn = log_fn
        self.tag = tag
        self._conns: Dict[str, pyodbc.Connection] = {}
        self._cursors: Dict[str, pyodbc.Cursor] = {}

    def _prefix(self) -> str:
        return f"[{self.tag}] " if self.tag else ""

    def has_open(self, db_name: str) -> bool:
        return db_name in self._conns

    def open_names(self) -> List[str]:
        return list(self._conns.keys())

    def get_cursor(self, db_name: str) -> pyodbc.Cursor:
        if db_name not in self.creds_by_name:
            raise ValueError(
                f"Unknown database '{db_name}'. Available: {list(self.creds_by_name)}"
            )
        if db_name not in self._conns:
            self.log_fn(f"{self._prefix()}Connecting to '{db_name}'...")
            self._conns[db_name] = get_database_connection(self.creds_by_name[db_name])
            self._cursors[db_name] = self._conns[db_name].cursor()
            self.log_fn(f"{self._prefix()}opened db '{db_name}'")
        elif db_name not in self._cursors:
            self._cursors[db_name] = self._conns[db_name].cursor()
        return self._cursors[db_name]

    def commit_and_close(self, db_name: str) -> bool:
        """Commit+close if open. Returns False when there was nothing to commit."""
        if db_name not in self._conns:
            return False
        try:
            self._conns[db_name].commit()
            self.log_fn(f"{self._prefix()}commit OK on '{db_name}'")
        finally:
            self.close_one(db_name)
        return True

    def rollback_and_close(self, db_name: Optional[str] = None) -> None:
        names = [db_name] if db_name else list(self._conns.keys())
        for name in names:
            conn = self._conns.get(name)
            if conn is None:
                continue
            try:
                conn.rollback()
                self.log_fn(f"{self._prefix()}rollback on '{name}'")
            except Exception:
                pass
            self.close_one(name)

    def close_one(self, db_name: str) -> None:
        cur = self._cursors.pop(db_name, None)
        if cur is not None:
            try:
                cur.close()
            except Exception:
                pass
        conn = self._conns.pop(db_name, None)
        if conn is not None:
            try:
                conn.close()
                self.log_fn(f"{self._prefix()}closed db '{db_name}'")
            except Exception:
                pass

    def close_all(self) -> None:
        for name in list(self._conns.keys()):
            self.close_one(name)


def _script_workdir_from_command(command: str) -> Optional[str]:
    """If command runs a start*.sh by absolute path, return that script's directory."""
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    for tok in tokens:
        lower = tok.lower().replace("\\", "/")
        if lower.endswith(("/start.sh", "/start_secondary.sh", "/start_primary.sh")) or lower in (
            "start.sh",
            "start_secondary.sh",
            "start_primary.sh",
        ):
            # Unix path on remote host
            path = tok.replace("\\", "/")
            if "/" not in path:
                return None
            return path.rsplit("/", 1)[0] or "/"
    return None


def run_linux_command(
    linux_credentials: Dict[str, Any],
    command: str,
    timeout: Optional[int] = 120,
) -> Tuple[str, str, int]:
    """
    Run remote SSH command with a hard deadline.

    Start scripts (start_*.sh) are launched in the background on the remote host
    so the SSH session returns instead of hanging on long-lived processes.
    For start.sh, cd into the script directory first (gateway needs ./config).
    On timeout, returns exit_code=-1 with partial output (does not raise).
    """
    if not HAS_PARAMIKO:
        raise RuntimeError("paramiko is required for linux_command actions")
    host = linux_credentials.get("host", "")
    port = int(linux_credentials.get("port", 22))
    username = linux_credentials.get("username", "")
    password = linux_credentials.get("password", "")
    if not host or not username:
        raise ValueError("linux_credentials must include host and username")

    timeout_sec = float(timeout or 120)
    remote_cmd = command
    lower = command.lower()
    # start_*.sh often never closes stdout (java/nohup child); force detach
    if any(tok in lower for tok in ("start_secondary.sh", "start_primary.sh", "start.sh")):
        workdir = _script_workdir_from_command(command)
        out_file = "/tmp/realtime_trading_start.out"
        # Gateway start.sh does NOT cd itself; it needs CWD=APP_DIR for ./config/gateway.xml.
        # Keep cd + nohup + checks in one shell group so CWD applies correctly.
        if workdir:
            inner = (
                f"cd {shlex.quote(workdir)} || {{ echo START_FAILED: cannot cd {shlex.quote(workdir)}; exit 1; }}; "
                f"echo START_CWD:$(pwd); "
                f"nohup {command} >{out_file} 2>&1 & "
                f"echo STARTED_PID:$!; "
                f"sleep 8; "
                f"echo '---- start.out (tail) ----'; "
                f"tail -80 {out_file} 2>/dev/null || true; "
                f"if grep -qiE 'FileNotFoundException|Unable To Load File|Exception in thread' {out_file} 2>/dev/null; then "
                f"  echo START_FAILED: errors in {out_file}; exit 1; "
                f"fi; "
                f"exit 0"
            )
        else:
            inner = (
                f"nohup {command} >{out_file} 2>&1 & "
                f"echo STARTED_PID:$!; "
                f"sleep 8; "
                f"echo '---- start.out (tail) ----'; "
                f"tail -80 {out_file} 2>/dev/null || true; "
                f"exit 0"
            )
        remote_cmd = f"bash -lc {shlex.quote(inner)}"

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(
            hostname=host,
            port=port,
            username=username,
            password=password or None,
            timeout=min(30.0, timeout_sec),
            banner_timeout=min(30.0, timeout_sec),
            auth_timeout=min(30.0, timeout_sec),
        )
        transport = client.get_transport()
        if transport is None:
            return "", "SSH transport unavailable", -1
        chan = transport.open_session()
        chan.settimeout(1.0)
        chan.exec_command(remote_cmd)

        out_chunks: List[bytes] = []
        err_chunks: List[bytes] = []
        deadline = time.time() + timeout_sec
        timed_out = False

        while True:
            if chan.recv_ready():
                try:
                    chunk = chan.recv(65535)
                    if chunk:
                        out_chunks.append(chunk)
                except Exception:
                    pass
            if chan.recv_stderr_ready():
                try:
                    chunk = chan.recv_stderr(65535)
                    if chunk:
                        err_chunks.append(chunk)
                except Exception:
                    pass
            if chan.exit_status_ready():
                # drain remaining
                while chan.recv_ready():
                    out_chunks.append(chan.recv(65535))
                while chan.recv_stderr_ready():
                    err_chunks.append(chan.recv_stderr(65535))
                break
            if time.time() >= deadline:
                timed_out = True
                try:
                    chan.close()
                except Exception:
                    pass
                break
            time.sleep(0.2)

        out = b"".join(out_chunks).decode("utf-8", errors="replace")
        err = b"".join(err_chunks).decode("utf-8", errors="replace")
        if timed_out:
            err = (err + f"\n[SSH timeout after {int(timeout_sec)}s] cmd={command}").strip()
            return out, err, -1
        exit_code = chan.recv_exit_status()
        return out, err, exit_code
    except Exception as exc:
        return "", f"[SSH error] {exc}", -1
    finally:
        try:
            client.close()
        except Exception:
            pass


def _normalize_creds(raw: Any) -> Dict[str, Dict[str, Any]]:
    creds_by_name: Dict[str, Dict[str, Any]] = {}
    if isinstance(raw, list):
        for c in raw:
            if isinstance(c, dict):
                name = c.get("database_name") or "default"
                creds_by_name.setdefault(name, c)
    elif isinstance(raw, dict):
        name = raw.get("database_name", "default")
        creds_by_name[name] = raw
    return creds_by_name


# ---------------------------------------------------------------------------
# action / step executor
# ---------------------------------------------------------------------------

def _resolve_linux_credentials(
    data: Dict[str, Any],
    step: Dict[str, Any],
    action: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Resolve SSH creds from action.server / step.server / linux_servers / linux_credentials."""
    servers = data.get("linux_servers") or {}
    key = None
    if action and action.get("server"):
        key = str(action.get("server"))
    elif step.get("server"):
        key = str(step.get("server"))
    if key:
        if key not in servers:
            raise ValueError(
                f"Unknown linux server '{key}'. Available: {list(servers.keys())}"
            )
        return servers[key]
    return data.get("linux_credentials") or {}


def _step_needs_db(actions: List[Any]) -> bool:
    for a in actions:
        if not isinstance(a, dict):
            continue
        t = str(a.get("type") or "").lower()
        if t in ("sql", "commit", "select", "rollback"):
            return True  # INSERT/UPDATE/DELETE/SELECT share connect→work→commit/close
    return False


def execute_action(
    action: Dict[str, Any],
    cursor: Optional[pyodbc.Cursor] = None,
    *,
    testcase_id: str,
    step_id: str,
    linux_credentials: Dict[str, Any],
    query_results: Dict[str, Any],
    db: Optional[DbConnectionManager] = None,
    db_name: Optional[str] = None,
    quiet: bool = False,
) -> Any:
    if "print" in action and "type" not in action:
        if not quiet:
            msg = action.get("print", "")
            print(msg)
        return None

    if "linux_command" in action and not action.get("type"):
        cmd = action["linux_command"]
        if _SKIP_DELETES and _is_file_move_or_copy_command(cmd):
            print(
                f"[{testcase_id}] Step {step_id}: SKIP linux mv/cp "
                f"(safe-run): {cmd}"
            )
            return None
        host = linux_credentials.get("host", "?")
        default_timeout = 180 if "start_" in cmd.lower() else 120
        timeout_sec = int(action.get("timeout") or default_timeout)
        print(f"[{testcase_id}] Step {step_id}: linux_command @{host}: {cmd}")
        out, err, code = run_linux_command(linux_credentials, cmd, timeout=timeout_sec)
        if out.strip():
            print(out.strip())
        if err.strip():
            print(err.strip())
        print(f"[{testcase_id}] Step {step_id}: linux exit={code}")
        if code != 0:
            print(
                f"[{testcase_id}] Step {step_id}: WARNING linux command returned {code} "
                f"(continuing)"
            )
        return code

    action_type = str(action.get("type") or "").lower().strip()

    if action_type in ("print", "log"):
        if not quiet:
            print(action.get("message") or action.get("print") or "")
        return None

    if action_type == "sleep":
        seconds = float(action.get("seconds") or 0)
        if not quiet:
            print(f"[{testcase_id}] Step {step_id}: sleep {seconds}s")
        if seconds > 0:
            time.sleep(seconds)
        return None

    if action_type == "sql":
        # INSERT / UPDATE / DELETE: open connection if needed, keep until commit.
        statement = action.get("statement") or ""
        if _SKIP_DELETES and _is_delete_sql(statement):
            if not quiet:
                print(
                    f"[{testcase_id}] Step {step_id}: SKIP DELETE "
                    f"(safe-run): {statement[:180]}{'...' if len(statement) > 180 else ''}"
                )
            return None
        if db is not None and db_name:
            cursor = db.get_cursor(db_name)
        if cursor is None:
            raise RuntimeError("sql action requires a database connection")
        if not quiet:
            print(f"[{testcase_id}] Step {step_id}: SQL: {statement[:180]}{'...' if len(statement) > 180 else ''}")
        cursor.execute(statement)
        return None

    if action_type == "commit":
        # Commit then immediately close — no connection left alive.
        # After skipped DELETEs (safe-run), there may be no open connection.
        if db is not None and db_name:
            committed = db.commit_and_close(db_name)
            if not quiet:
                if committed:
                    print(f"[{testcase_id}] Step {step_id}: commit OK (connection closed)")
                else:
                    print(
                        f"[{testcase_id}] Step {step_id}: commit skipped "
                        f"(no open connection)"
                    )
            return None
        if cursor is None:
            if not quiet:
                print(
                    f"[{testcase_id}] Step {step_id}: commit skipped "
                    f"(no open connection)"
                )
            return None
        cursor.connection.commit()
        if not quiet:
            print(f"[{testcase_id}] Step {step_id}: commit OK")
        return None

    if action_type == "rollback":
        if db is not None and db_name:
            db.rollback_and_close(db_name)
            if not quiet:
                print(f"[{testcase_id}] Step {step_id}: rollback OK (connection closed)")
            return None
        if cursor is None:
            raise RuntimeError("rollback requires a database connection")
        cursor.connection.rollback()
        if not quiet:
            print(f"[{testcase_id}] Step {step_id}: rollback OK")
        return None

    if action_type == "select":
        if db is not None and db_name:
            cursor = db.get_cursor(db_name)
        if cursor is None:
            raise RuntimeError("select requires a database connection")
        statement = action.get("statement") or ""
        if not quiet:
            print(f"[{testcase_id}] Step {step_id}: SELECT: {statement}")
        cursor.execute(statement)
        columns = [c[0] for c in cursor.description] if cursor.description else []
        rows = cursor.fetchall()
        results = [{columns[i]: row[i] for i in range(len(columns))} for row in rows]
        query_results[step_id] = results
        if not quiet:
            print(f"[{testcase_id}] Step {step_id}: SELECT rows={len(results)}")
            for i, row in enumerate(results, 1):
                print(f"  Row {i}: {row}")
        return results

    if action_type == "run_adapter_trade_jsons":
        print(f"[{testcase_id}] Step {step_id}: run_adapter_trade_jsons (handled by orchestrator)")
        return None

    if action_type == "run_adapter_trade_schedule":
        print(f"[{testcase_id}] Step {step_id}: run_adapter_trade_schedule (handled by orchestrator)")
        return None

    if action_type in ("run_python", "python", "python_script") or (
        "python_script" in action and not action.get("type")
    ):
        script = (
            action.get("script")
            or action.get("python_script")
            or action.get("path")
            or action.get("command")
            or ""
        ).strip()
        if not script:
            raise RuntimeError("run_python requires script / python_script path")
        script_path = _resolve_path(script)
        if not script_path.is_file():
            optional = bool(
                action.get("optional")
                or action.get("continue_on_error")
                or action.get("background")
            )
            msg = f"Python script not found: {script_path}"
            if optional:
                print(f"[{testcase_id}] Step {step_id}: SKIP {msg}")
                return None
            raise FileNotFoundError(msg)

        args = action.get("args") or []
        if isinstance(args, str):
            args = shlex.split(args)
        cwd = action.get("cwd") or str(script_path.parent)
        timeout_sec = action.get("timeout")
        timeout_sec = float(timeout_sec) if timeout_sec is not None else None
        continue_on_error = bool(action.get("continue_on_error", False))
        background = bool(action.get("background", False))
        job_name = str(action.get("name") or script_path.stem).strip() or script_path.stem

        cmd = [sys.executable, str(script_path), *[str(a) for a in args]]
        print(f"[{testcase_id}] Step {step_id}: run_python: {' '.join(cmd)}")
        print(f"[{testcase_id}] Step {step_id}: cwd={cwd} background={background}")

        if background:
            log_path = LOG_ROOT / "background" / f"{job_name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_fh = open(log_path, "w", encoding="utf-8", errors="replace")
            popen_kwargs: Dict[str, Any] = {
                "cwd": cwd,
                "stdout": log_fh,
                "stderr": subprocess.STDOUT,
                "stdin": subprocess.DEVNULL,
            }
            # Own process group so parent Ctrl+C does not auto-kill it —
            # we explicitly kill on cleanup / signal instead.
            if sys.platform == "win32":
                popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
            proc = subprocess.Popen(cmd, **popen_kwargs)
            _BACKGROUND_PROCS[job_name] = proc
            _BACKGROUND_META[job_name] = {
                "pid": proc.pid,
                "script": str(script_path),
                "log": str(log_path),
                "cwd": cwd,
                "log_fh": log_fh,
            }
            print(
                f"[{testcase_id}] Step {step_id}: started background job "
                f"name={job_name!r} pid={proc.pid} log={log_path}"
            )
            return proc.pid

        try:
            # Stream child output live into our tee'd stdout/stderr (no capture buffer).
            completed = subprocess.run(
                cmd,
                cwd=cwd,
                timeout=timeout_sec,
            )
        except subprocess.TimeoutExpired as exc:
            msg = f"Python script timed out after {timeout_sec}s: {script_path}"
            print(f"[{testcase_id}] Step {step_id}: {msg}")
            if continue_on_error:
                return -1
            raise TimeoutError(msg) from exc

        print(f"[{testcase_id}] Step {step_id}: python exit={completed.returncode}")
        if completed.returncode != 0:
            msg = f"Python script exited {completed.returncode}: {script_path}"
            if continue_on_error:
                print(f"[{testcase_id}] Step {step_id}: WARNING {msg} (continuing)")
            else:
                raise RuntimeError(msg)
        return completed.returncode

    if action_type in ("stop_python", "stop_background", "kill_python"):
        job_name = str(
            action.get("name")
            or action.get("job")
            or action.get("script_name")
            or ""
        ).strip()
        script_hint = str(action.get("script") or action.get("match") or "").strip()
        continue_on_error = bool(action.get("continue_on_error", True))

        stopped = _stop_background_job(
            name=job_name or None,
            script_hint=script_hint or None,
            testcase_id=testcase_id,
            step_id=step_id,
        )
        if not stopped and not continue_on_error:
            raise RuntimeError(
                f"No background python job stopped "
                f"(name={job_name!r} script={script_hint!r})"
            )
        return stopped

    if action_type in ("linux", "ssh", "linux_command"):
        cmd = (action.get("command") or action.get("linux_command") or "").strip()
        if _SKIP_DELETES and _is_file_move_or_copy_command(cmd):
            print(
                f"[{testcase_id}] Step {step_id}: SKIP linux mv/cp "
                f"(safe-run): {cmd}"
            )
            return None
        host = linux_credentials.get("host", "?")
        # start scripts need more time; still backgrounded in run_linux_command
        default_timeout = 180 if "start_" in cmd.lower() else 120
        timeout_sec = int(action.get("timeout") or default_timeout)
        print(f"[{testcase_id}] Step {step_id}: linux @{host}: {cmd}")
        out, err, code = run_linux_command(
            linux_credentials, cmd, timeout=timeout_sec
        )
        if out.strip():
            print(out.strip())
        if err.strip():
            print(err.strip())
        print(f"[{testcase_id}] Step {step_id}: linux exit={code}")
        if code != 0:
            # do not abort the whole run on SSH timeout/non-zero for start/stop scripts
            print(
                f"[{testcase_id}] Step {step_id}: WARNING linux command returned {code} "
                f"(continuing)"
            )
        return code

    print(f"[{testcase_id}] Step {step_id}: skip unsupported action type={action_type!r} keys={list(action.keys())}")
    return None


def execute_testcase(
    data: Dict[str, Any], *, label: str = "", quiet: bool = False
) -> Dict[str, Any]:
    testcase_id = str(data.get("testcase_id") or "Unknown")
    linux_credentials = data.get("linux_credentials") or {}
    creds_by_name = _normalize_creds(data.get("database_credentials"))
    if not creds_by_name:
        raise ValueError(f"[{testcase_id}] No database_credentials")

    default_db = next(iter(creds_by_name))
    db = DbConnectionManager(
        creds_by_name,
        log_fn=(lambda m: None) if quiet else print,
        tag=testcase_id,
    )
    query_results: Dict[str, Any] = {}
    tag = label or testcase_id

    if not quiet:
        print(f"\n{'=' * 70}")
        print(f"EXECUTE: {tag}  testcase_id={testcase_id}")
        print(f"{'=' * 70}")

    try:
        for step in data.get("steps") or []:
            step_id = str(step.get("step_id"))
            title = step.get("title") or ""
            actions = step.get("actions") or []
            if any(
                isinstance(a, dict) and str(a.get("type", "")).lower() == "run_adapter_trade_jsons"
                for a in actions
            ):
                if not quiet:
                    print(f"[{testcase_id}] Step {step_id}: {title} — deferred to orchestrator step-7")
                continue

            db_name = step.get("database") or default_db
            needs_db = _step_needs_db(actions)
            if not quiet:
                print(
                    f"\n[{testcase_id}] Step {step_id}: {title}  "
                    f"(db={db_name if needs_db else 'n/a'})"
                )
            try:
                for action in actions:
                    if not isinstance(action, dict):
                        continue
                    # Skip noisy prints in quiet high-volume schedule mode
                    if quiet and (
                        "print" in action
                        or str(action.get("type") or "").lower() in ("print", "log")
                    ):
                        continue
                    if (
                        quiet
                        and str(action.get("type") or "").lower() == "sleep"
                        and not action.get("lifecycle_settle")
                    ):
                        # Skip adapter-template sleeps — schedule uses its own pacing.
                        # lifecycle_settle sleeps are required for CORR/CANC targeting.
                        continue
                    execute_action(
                        action,
                        None,
                        testcase_id=testcase_id,
                        step_id=step_id,
                        linux_credentials=linux_credentials,
                        query_results=query_results,
                        db=db if needs_db else None,
                        db_name=db_name if needs_db else None,
                        quiet=quiet,
                    )
            finally:
                if needs_db and db.has_open(db_name):
                    if not quiet:
                        print(
                            f"[{testcase_id}] Step {step_id}: closing leftover connection "
                            f"on '{db_name}' after step"
                        )
                    db.close_one(db_name)

        if not quiet:
            print(f"[{testcase_id}] completed OK")
        return {"testcase_id": testcase_id, "ok": True, "query_results": query_results}
    except Exception as exc:
        print(f"[{testcase_id}] FAILED: {exc}")
        db.rollback_and_close()
        raise
    finally:
        db.close_all()
        if not quiet:
            print(f"[{testcase_id}] all db connections closed")


# ---------------------------------------------------------------------------
# orchestration — driven only by RealTime_Trade.json
# ---------------------------------------------------------------------------

def _resolve_path(raw: str) -> Path:
    """Resolve a path relative to the app root; remap Windows absolute project paths on Linux."""
    text = (raw or "").strip().replace("\\", "/")
    if not text:
        return ROOT
    # Docker/Linux: "D:/.../trace_StressTesting/json/..." is not absolute → would become /app/D:/...
    m = re.match(r"^[A-Za-z]:/(?:.*/)?trace_StressTesting/(.+)$", text)
    if m:
        return (ROOT / m.group(1)).resolve()
    # Strip a leading "D:/Wizcom/.../trace_StressTesting/" style prefix if present without drive
    marker = "/trace_StressTesting/"
    if marker in text and not text.startswith("/"):
        return (ROOT / text.split(marker, 1)[1]).resolve()
    p = Path(text)
    if p.is_absolute():
        return p
    return (ROOT / text).resolve()


def _adapters_from_action(action: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build adapter specs from run_adapter_trade_jsons action in RealTime_Trade.json."""
    specs: List[Dict[str, Any]] = []
    for a in action.get("adapters") or []:
        if not isinstance(a, dict):
            continue
        name = str(a.get("name") or "").strip() or "Adapter"
        folder = _resolve_path(str(a.get("dir") or ""))
        prefix = str(a.get("id_prefix") or name).upper().replace(" ", "_")
        specs.append(
            {
                "name": name,
                "dir": folder,
                "id_prefix": prefix,
                "trades": a.get("trades", a.get("trade_count")),
            }
        )
    return specs


def _resolve_trade_count(
    action: Dict[str, Any],
    adapter_spec: Dict[str, Any],
    trades_override: Optional[int] = None,
) -> int:
    """CLI override > per-adapter trades > action trades_per_adapter > 1."""
    if trades_override is not None:
        n = int(trades_override)
    elif adapter_spec.get("trades") is not None:
        n = int(adapter_spec["trades"])
    else:
        n = int(action.get("trades_per_adapter") or action.get("trade_count") or 1)
    if n < 1:
        raise ValueError(f"trade count must be >= 1, got {n}")
    return n


def _plan_adapter_templates(
    action: Dict[str, Any],
    *,
    trades_per_adapter: int,
    require_jsons: bool = True,
) -> List[Tuple[Dict[str, Any], Path, int]]:
    """Return [(spec, json_path, trade_count), ...] for round-robin dispatch."""
    specs = _adapters_from_action(action)
    if not specs:
        raise RuntimeError("No adapters listed in action")

    planned: List[Tuple[Dict[str, Any], Path, int]] = []
    for spec in specs:
        folder: Path = spec["dir"]
        _emit(
            f"  [{spec['name']}] dir={folder} exists={folder.is_dir()} "
            f"trades={trades_per_adapter}"
        )
        if not folder.is_dir():
            msg = f"adapter folder missing: {folder}"
            if require_jsons:
                raise FileNotFoundError(msg)
            _emit(f"  WARNING: {msg}")
            continue
        files = _pick_jsons(folder)
        if not files:
            msg = f"no *.json under {folder}"
            if require_jsons:
                raise FileNotFoundError(msg)
            _emit(f"  WARNING: {msg}")
            continue
        for src in files:
            _emit(f"  [{spec['name']}] template x{trades_per_adapter}: {src.name}")
            planned.append((spec, src, trades_per_adapter))
    if not planned:
        raise RuntimeError("nothing to run — no adapter JSONs found in Gem/Nemo/Rates")
    return planned


def _run_round_robin_trades(
    planned: List[Tuple[Dict[str, Any], Path, int]],
    work_dir: Path,
    *,
    phase_label: str = "",
    sleep_between: float = 0.0,
    pace_window_seconds: Optional[float] = None,
    quiet_log_every: int = 1,
    write_temp: bool = True,
    seq_start: int = 0,
    reject_rate: float = 0.0,
    not_reportable_rate: float = 0.0,
) -> Tuple[List[Dict[str, Any]], int]:
    """
    Round-robin Gem→Nemo→Rates.

    If pace_window_seconds is set, deadline-pace trades evenly across that window
    (balanced flow). Otherwise use fixed sleep_between between sends.
    Returns (results, next_seq).
    """
    id_stamp, current_timestamp, midnight_yesterday, tm_execution, now = _now_parts()
    max_trades = max(tc for _, _, tc in planned)
    total_trades = sum(tc for _, _, tc in planned)
    tag = f"[{phase_label}] " if phase_label else ""

    _emit(f"\n{tag}=== round-robin trades ===")
    _emit(f"  current_datetime(ms): {current_timestamp}")
    _emit(f"  yesterday(dt_chng_oper): {midnight_yesterday}")
    _emit(
        f"  tm_execution: 00:00:00-00:30:00 "
        f"(max {_FUTURE_TM_MAX_PER_HOUR}/hour after now)"
    )
    _emit(f"  templates: {len(planned)}  total_trades: {total_trades}")
    if pace_window_seconds and pace_window_seconds > 0 and total_trades > 0:
        interval = pace_window_seconds / total_trades
        _emit(
            f"  pacing: even across {pace_window_seconds:.0f}s "
            f"(~{interval:.3f}s / trade, round-robin)"
        )
    else:
        _emit(f"  sleep_between_trades_seconds: {sleep_between}")
    if reject_rate or not_reportable_rate:
        _emit(
            f"  random extremes (per transaction, never both): "
            f"555={reject_rate:.0%}  reportable=N={not_reportable_rate:.0%}"
        )

    results: List[Dict[str, Any]] = []
    seq = seq_start
    sent = 0
    phase_start = time.monotonic()
    log_every = max(1, int(quiet_log_every or 1))

    for trade_i in range(1, max_trades + 1):
        for spec, src, trade_count in planned:
            if trade_i > trade_count:
                continue

            if pace_window_seconds and pace_window_seconds > 0 and total_trades > 0:
                target = phase_start + (sent / total_trades) * pace_window_seconds
                delay = target - time.monotonic()
                if delay > 0:
                    time.sleep(delay)

            new_id = _make_stars_id(spec["name"], now, seq=seq)
            seq += 1
            prepared = _prepare_adapter_testcase(
                src,
                new_id,
                midnight_yesterday,
                current_timestamp,
                tm_execution,
            )
            extreme = _pick_transaction_extreme(reject_rate, not_reportable_rate)
            _apply_transaction_extreme(prepared, extreme)
            temp_path = None
            if write_temp:
                temp_path = _write_temp_json(
                    prepared,
                    work_dir / spec["name"],
                    f"{src.stem}__{new_id}_t{trade_i}.json",
                )

            verbose = (sent % log_every == 0) or (sent + 1 == total_trades) or trade_i == 1
            if verbose:
                _emit(
                    f"\n  {tag}[{spec['name']}] {src.name} trade {trade_i}/{trade_count} "
                    f"id={new_id} tm={_last_tm_execution} ({sent + 1}/{total_trades})"
                    + (f" extreme={extreme}" if extreme else "")
                )
                if temp_path:
                    _emit(f"    temp = {temp_path}")
            elif extreme:
                _emit(
                    f"  {tag}[{spec['name']}] id={new_id} extreme={extreme}"
                )

            try:
                summary = execute_testcase(
                    prepared,
                    label=f"{spec['name']}/{src.name}#{trade_i}",
                    quiet=(log_every > 1),
                )
                ok = True
                if verbose:
                    _emit("    RESULT: OK")
            except Exception as exc:
                summary = {"testcase_id": new_id, "ok": False, "error": str(exc)}
                ok = False
                _emit(f"    RESULT: FAIL — {exc}")
                logger.exception(
                    "Adapter run failed: %s / %s trade %s",
                    spec["name"],
                    src.name,
                    trade_i,
                )

            results.append(
                {
                    "phase": phase_label,
                    "adapter": spec["name"],
                    "source": str(src),
                    "trade_index": trade_i,
                    "trade_count": trade_count,
                    "testcase_id": new_id,
                    "ok": ok,
                    "extreme": extreme,
                    "summary": summary,
                    "temp": str(temp_path) if temp_path else None,
                }
            )
            sent += 1

            if not pace_window_seconds and sleep_between > 0 and sent < total_trades:
                if verbose:
                    _emit(f"    sleep {sleep_between}s before next adapter trade...")
                time.sleep(sleep_between)

    # Hold until end of paced window so next phase starts on schedule
    if pace_window_seconds and pace_window_seconds > 0:
        remaining = phase_start + pace_window_seconds - time.monotonic()
        if remaining > 1:
            _emit(f"  {tag}phase finished early — waiting {remaining:.1f}s until window end")
            time.sleep(remaining)
        elif remaining < -1:
            _emit(
                f"  {tag}WARNING: phase overran window by {-remaining:.1f}s "
                f"(trade work slower than target rate)"
            )

    ok_n = sum(1 for r in results if r["ok"])
    fail_n = len(results) - ok_n
    elapsed = time.monotonic() - phase_start
    _emit(f"\n  {tag}done: sent={len(results)} ok={ok_n} fail={fail_n} elapsed={elapsed:.1f}s")
    return results, seq


def _run_lifecycle_message_phase(
    templates: List[Tuple[Dict[str, Any], Path, int]],
    work_dir: Path,
    *,
    phase_label: str,
    total_messages: int,
    pace_window_seconds: float,
    quiet_log_every: int,
    write_temp: bool,
    seq_start: int,
    leg_settle_seconds: float = _LIFECYCLE_LEG_SETTLE_SECONDS,
    new_gap_seconds: float = _LIFECYCLE_NEW_GAP_SECONDS,
    reject_rate: float = 0.0,
    not_reportable_rate: float = 0.0,
) -> Tuple[List[Dict[str, Any]], int]:
    """Send mixed NEW/CORR/CANC with a gap between legs of the same trade.

    NEWs are paced in the front of the hour. CORR/CANC for that same
    stars_trade_id fire later (default 5 min after the previous leg) while
    other NEWs keep going. Phase waits until follow-ups drain.
    """
    counts = _allocate_equal_lifecycle_mix(total_messages)
    lifecycles = _interleave_lifecycle_mix(counts)
    if not templates:
        raise RuntimeError("No adapter templates available for lifecycle phase")

    followup_span = 0.0
    if counts.get("new_modify_cancel"):
        followup_span = 2.0 * leg_settle_seconds
    elif counts.get("new_modify") or counts.get("new_cancel"):
        followup_span = 1.0 * leg_settle_seconds
    new_window = max(1.0, pace_window_seconds - followup_span)

    _emit(f"\n[{phase_label}] === mixed lifecycle messages ===")
    _emit(
        f"  total_messages={total_messages}  lifecycles={len(lifecycles)}  "
        f"mix={counts}"
    )
    _emit(
        f"  same-trade gap={leg_settle_seconds:.0f}s  "
        f"new_gap={new_gap_seconds:.0f}s  "
        f"NEW paced over {new_window:.0f}s of {pace_window_seconds:.0f}s"
    )
    if reject_rate or not_reportable_rate:
        _emit(
            f"  random extremes (per transaction, never both): "
            f"555={reject_rate:.0%}  reportable=N={not_reportable_rate:.0%}"
        )

    seq = seq_start
    log_every = max(1, int(quiet_log_every or 1))
    phase_start = time.monotonic()
    news_due: List[Tuple[float, int, str, Dict[str, Any], Path]] = []
    n_news = len(lifecycles)
    for lifecycle_index, lifecycle in enumerate(lifecycles, 1):
        position = lifecycle_index - 1
        template_index = (position + position // len(templates)) % len(templates)
        spec, src, _ = templates[template_index]
        due = phase_start + (
            0.0 if n_news <= 1 else (position / n_news) * new_window
        )
        news_due.append((due, lifecycle_index, lifecycle, spec, src))

    follow_q: List[Tuple[float, int, Dict[str, Any]]] = []
    follow_order = 0
    news_i = 0
    last_new_at = 0.0
    sent_messages = 0
    lifecycle_ok: Dict[int, bool] = {}
    lifecycle_meta: Dict[int, Dict[str, Any]] = {}
    results: List[Dict[str, Any]] = []

    def _send_leg(
        *,
        spec: Dict[str, Any],
        src: Path,
        new_id: str,
        kind: str,
        lifecycle: str,
        lifecycle_index: int,
    ) -> bool:
        nonlocal sent_messages
        _, current_timestamp, midnight_yesterday, tm_execution, _ = _now_parts()
        prepared = _prepare_leg_testcase(
            src,
            kind,
            new_id,
            midnight_yesterday,
            current_timestamp,
            tm_execution,
        )
        extreme = _pick_transaction_extreme(reject_rate, not_reportable_rate)
        _apply_transaction_extreme(prepared, extreme)
        if write_temp:
            _write_temp_json(
                prepared,
                work_dir / spec["name"],
                f"{src.stem}__{new_id}_{lifecycle}_{kind}.json",
            )
        verbose = (
            sent_messages % log_every == 0
            or sent_messages + 1 == total_messages
            or lifecycle_index == 1
        )
        extra = f" extreme={extreme}" if extreme else ""
        if verbose:
            _emit(
                f"\n  [{phase_label}] [{spec['name']}] "
                f"lifecycle {lifecycle_index}/{n_news} "
                f"flow={lifecycle} leg={kind} id={new_id} "
                f"messages={sent_messages + 1}/{total_messages}{extra}"
            )
        elif extreme:
            _emit(
                f"  [{phase_label}] [{spec['name']}] "
                f"leg={kind} id={new_id}{extra}"
            )
        try:
            execute_testcase(
                prepared,
                label=f"{spec['name']}/{src.name}#{lifecycle_index}:{lifecycle}:{kind}",
                quiet=(log_every > 1),
            )
            if verbose:
                _emit("    RESULT: OK")
            sent_messages += 1
            return True
        except Exception as exc:
            _emit(f"    RESULT: FAIL — {exc}")
            logger.exception(
                "Lifecycle leg failed: %s / %s %s %s",
                spec["name"],
                src.name,
                lifecycle,
                kind,
            )
            sent_messages += 1
            return False

    while news_i < len(news_due) or follow_q:
        now = time.monotonic()
        next_new = news_due[news_i][0] if news_i < len(news_due) else None
        if next_new is not None and last_new_at and new_gap_seconds > 0:
            next_new = max(next_new, last_new_at + new_gap_seconds)
        next_fu = follow_q[0][0] if follow_q else None
        fu_ready = next_fu is not None and next_fu <= now
        new_ready = next_new is not None and next_new <= now

        if not fu_ready and not new_ready:
            nxt = min(x for x in (next_new, next_fu) if x is not None)
            time.sleep(max(0.0, nxt - time.monotonic()))
            continue

        if fu_ready and (not new_ready or next_fu <= (next_new or next_fu)):
            _, _, payload = heapq.heappop(follow_q)
            kind = payload["kinds"][0]
            rest = payload["kinds"][1:]
            ok = _send_leg(
                spec=payload["spec"],
                src=payload["src"],
                new_id=payload["new_id"],
                kind=kind,
                lifecycle=payload["lifecycle"],
                lifecycle_index=payload["lifecycle_index"],
            )
            lifecycle_ok[payload["lifecycle_index"]] = (
                lifecycle_ok.get(payload["lifecycle_index"], True) and ok
            )
            if ok and rest:
                follow_order += 1
                heapq.heappush(
                    follow_q,
                    (
                        time.monotonic() + leg_settle_seconds,
                        follow_order,
                        {**payload, "kinds": rest},
                    ),
                )
            else:
                meta = lifecycle_meta[payload["lifecycle_index"]]
                results.append(
                    {
                        **meta,
                        "ok": lifecycle_ok[payload["lifecycle_index"]],
                    }
                )
            continue

        _due, lifecycle_index, lifecycle, spec, src = news_due[news_i]
        news_i += 1
        _, _, _, _, now_dt = _now_parts()
        new_id = _make_stars_id(spec["name"], now_dt, seq=seq)
        seq += 1
        last_new_at = time.monotonic()
        ok = _send_leg(
            spec=spec,
            src=src,
            new_id=new_id,
            kind="New",
            lifecycle=lifecycle,
            lifecycle_index=lifecycle_index,
        )
        lifecycle_ok[lifecycle_index] = ok
        followups = _lifecycle_followup_kinds(lifecycle)
        meta = {
            "phase": phase_label,
            "adapter": spec["name"],
            "source": str(src),
            "trade_index": lifecycle_index,
            "trade_count": n_news,
            "testcase_id": new_id,
            "lifecycle": lifecycle,
            "message_count": _LIFECYCLE_MESSAGE_COUNTS[lifecycle],
            "temp": None,
        }
        lifecycle_meta[lifecycle_index] = meta
        if ok and followups:
            follow_order += 1
            heapq.heappush(
                follow_q,
                (
                    time.monotonic() + leg_settle_seconds,
                    follow_order,
                    {
                        "spec": spec,
                        "src": src,
                        "new_id": new_id,
                        "kinds": followups,
                        "lifecycle": lifecycle,
                        "lifecycle_index": lifecycle_index,
                    },
                ),
            )
        else:
            results.append({**meta, "ok": ok})

    remaining = phase_start + pace_window_seconds - time.monotonic()
    if remaining > 1:
        _emit(
            f"  [{phase_label}] phase finished early — "
            f"waiting {remaining:.1f}s until window end"
        )
        time.sleep(remaining)
    elif remaining < -1:
        _emit(
            f"  [{phase_label}] WARNING: phase overran window by {-remaining:.1f}s"
        )

    results.sort(key=lambda r: int(r.get("trade_index") or 0))
    ok_n = sum(1 for result in results if result["ok"])
    _emit(
        f"\n  [{phase_label}] done: messages={sent_messages} "
        f"lifecycles={len(results)} ok={ok_n} fail={len(results) - ok_n}"
    )
    return results, seq


def run_adapter_trade_jsons_from_action(
    action: Dict[str, Any],
    work_dir: Path,
    *,
    trades_override: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Step-7 body: for each adapter JSON, send N trades (unique ≤20-char stars ids).

    Trade count resolution:
      1) CLI --trades N  (trades_override)
      2) adapter.trades / adapter.trade_count
      3) action.trades_per_adapter / action.trade_count
      4) default 1
    """
    assign = action.get("assign") or {}
    require_jsons = bool(action.get("require_jsons", True))
    sleep_between = float(action.get("sleep_between_trades_seconds") or 0)
    quiet_every = int(action.get("quiet_log_every") or 100)

    # Resolve count from first adapter path (same count applied to all via override)
    specs = _adapters_from_action(action)
    if not specs:
        raise RuntimeError("Step 7: no adapters listed in RealTime_Trade.json run_adapter_trade_jsons")
    trade_count = _resolve_trade_count(action, specs[0], trades_override)

    _emit("\n=== Step 7: run_adapter_trade_jsons ===")
    _emit(f"  assign: {assign}")
    if trades_override is not None:
        _emit(f"  trades_override (CLI): {trades_override}")
    _emit(f"  trades_per_adapter: {trade_count}")
    _emit(f"  sleep_between_trades_seconds: {sleep_between}")
    _emit(f"  quiet_log_every: {quiet_every}")
    _emit("  Dispatch mode: round-robin across adapters (1 each, then repeat)")

    planned = _plan_adapter_templates(
        action, trades_per_adapter=trade_count, require_jsons=require_jsons
    )
    write_temp = bool(_WRITE_TEMP and action.get("write_temp", False))
    reject_rate, not_reportable_rate = _extremes_from_action(action)
    results, _ = _run_round_robin_trades(
        planned,
        work_dir,
        phase_label="step7",
        sleep_between=sleep_between,
        quiet_log_every=quiet_every,
        write_temp=write_temp,
        reject_rate=reject_rate,
        not_reportable_rate=not_reportable_rate,
    )
    return results


def run_adapter_trade_schedule_from_action(
    action: Dict[str, Any],
    work_dir: Path,
) -> List[Dict[str, Any]]:
    """
    Step-12: optional wait, then hourly (or custom) paced trade phases.

    A phase with total_messages sends an exact, mixed NEW/MODIFY/CANCEL message
    budget across every adapter. Legacy trades_per_adapter phases remain supported.
    """
    require_jsons = bool(action.get("require_jsons", True))
    quiet_every = int(action.get("quiet_log_every") or 100)
    write_temp = bool(_WRITE_TEMP and action.get("write_temp", False))
    if action.get("leg_settle_seconds") is not None:
        leg_settle = float(action["leg_settle_seconds"])
    elif action.get("leg_gap_minutes") is not None:
        leg_settle = float(action["leg_gap_minutes"]) * 60.0
    else:
        leg_settle = _LIFECYCLE_LEG_SETTLE_SECONDS
    new_gap = float(
        action.get("sleep_between_news_seconds", _LIFECYCLE_NEW_GAP_SECONDS)
    )
    wait_before = float(
        action.get("wait_before_seconds")
        or (float(action.get("wait_before_minutes") or 0) * 60.0)
        or 0
    )
    phases = action.get("phases") or []
    if not phases:
        raise RuntimeError("run_adapter_trade_schedule requires non-empty phases[]")

    _emit("\n=== Step 12: run_adapter_trade_schedule ===")
    _emit(f"  assign: {action.get('assign')}")
    _emit(f"  wait_before_seconds: {wait_before}")
    _emit(f"  phases: {len(phases)}")
    _emit(f"  quiet_log_every: {quiet_every}  write_temp: {write_temp}")
    _emit(
        f"  same-trade gap: {leg_settle:.0f}s  "
        f"sleep_between_news: {new_gap:.0f}s"
    )
    reject_rate, not_reportable_rate = _extremes_from_action(action)
    _emit(
        f"  random extremes (per transaction, never both): "
        f"555={reject_rate:.0%}  reportable=N={not_reportable_rate:.0%}"
    )

    if wait_before > 0:
        _emit(
            f"\n  Waiting {wait_before:.0f}s "
            f"({wait_before / 60.0:.1f} min) before first load phase..."
        )
        time.sleep(wait_before)
        _emit("  Wait complete — starting schedule")

    all_results: List[Dict[str, Any]] = []
    seq = 0
    for idx, phase in enumerate(phases, 1):
        if not isinstance(phase, dict):
            continue
        name = str(phase.get("name") or f"phase{idx}")
        total_messages = int(phase.get("total_messages") or 0)
        trades = int(phase.get("trades_per_adapter") or phase.get("trades") or 0)
        duration = float(
            phase.get("duration_seconds")
            or (float(phase.get("duration_minutes") or 60) * 60.0)
        )
        if total_messages < 1 and trades < 1:
            raise ValueError(f"phase {name}: trades_per_adapter must be >= 1")
        if duration <= 0:
            raise ValueError(f"phase {name}: duration_seconds must be > 0")

        total = total_messages or (
            trades * max(1, len(_adapters_from_action(action)))
        )
        interval = duration / total if total else 0
        _emit(
            f"\n{'=' * 70}\n"
            f"  PHASE {idx}/{len(phases)}: {name}\n"
            f"  total_messages={total}  duration={duration:.0f}s  "
            f"~{interval:.3f}s/trade (round-robin)\n"
            f"{'=' * 70}"
        )

        planned = _plan_adapter_templates(
            action,
            trades_per_adapter=(1 if total_messages else trades),
            require_jsons=require_jsons,
        )
        if total_messages:
            phase_results, seq = _run_lifecycle_message_phase(
                planned,
                work_dir / "schedule" / name,
                phase_label=name,
                total_messages=total_messages,
                pace_window_seconds=duration,
                quiet_log_every=quiet_every,
                write_temp=write_temp,
                seq_start=seq,
                leg_settle_seconds=leg_settle,
                new_gap_seconds=new_gap,
                reject_rate=reject_rate,
                not_reportable_rate=not_reportable_rate,
            )
        else:
            phase_results, seq = _run_round_robin_trades(
                planned,
                work_dir / "schedule" / name,
                phase_label=name,
                pace_window_seconds=duration,
                quiet_log_every=quiet_every,
                write_temp=write_temp,
                seq_start=seq,
                reject_rate=reject_rate,
                not_reportable_rate=not_reportable_rate,
            )
        all_results.extend(phase_results)

    ok_n = sum(1 for r in all_results if r["ok"])
    fail_n = len(all_results) - ok_n
    sent_messages = sum(int(r.get("message_count") or 1) for r in all_results)
    _emit(
        f"\n  Step 12 schedule done: messages={sent_messages} "
        f"lifecycles={len(all_results)} ok={ok_n} fail={fail_n}"
    )
    return all_results


def execute_realtime_trade_json(
    data: Dict[str, Any],
    runtime_dir: Path,
    *,
    trades_override: Optional[int] = None,
) -> List[Dict[str, Any]]:
    """
    Execute RealTime_Trade.json only:
      - normal steps run here
      - run_adapter_trade_jsons / run_adapter_trade_schedule for adapter load
      - step.server / action.server selects linux_servers entry for SSH
      - trades_override: CLI --trades N applied to step-7 adapter sends
      - DB: connect for INSERT/UPDATE/SELECT, commit+close immediately; no leftover conns
    """
    testcase_id = str(data.get("testcase_id") or "Unknown")
    creds_by_name = _normalize_creds(data.get("database_credentials"))
    if not creds_by_name:
        raise ValueError(f"[{testcase_id}] No database_credentials in RealTime_Trade.json")

    default_db = next(iter(creds_by_name))
    db = DbConnectionManager(creds_by_name, log_fn=_emit, tag=testcase_id)
    query_results: Dict[str, Any] = {}
    adapter_results: List[Dict[str, Any]] = []

    _emit(f"\n=== Executing RealTime_Trade.json only: {REALTIME_JSON} ===")
    _emit(f"testcase_id={testcase_id}")
    if data.get("linux_servers"):
        _emit(f"linux_servers: {list((data.get('linux_servers') or {}).keys())}")
    if trades_override is not None:
        _emit(f"CLI trades_per_adapter override: {trades_override}")

    try:
        for step in data.get("steps") or []:
            step_id = str(step.get("step_id"))
            title = step.get("title") or ""
            actions = step.get("actions") or []

            schedule_action = next(
                (
                    a
                    for a in actions
                    if isinstance(a, dict)
                    and str(a.get("type", "")).lower() == "run_adapter_trade_schedule"
                ),
                None,
            )
            if schedule_action is not None:
                db.close_all()
                _emit(f"\n[{testcase_id}] Step {step_id}: {title}")
                for a in actions:
                    if isinstance(a, dict) and "print" in a and a is not schedule_action:
                        print(a.get("print", ""))
                    if isinstance(a, dict) and a.get("type") in ("log", "print") and a is not schedule_action:
                        if a.get("type") == "log":
                            print(a.get("message") or "")
                adapter_results.extend(
                    run_adapter_trade_schedule_from_action(schedule_action, runtime_dir)
                )
                continue

            run_action = next(
                (
                    a
                    for a in actions
                    if isinstance(a, dict)
                    and str(a.get("type", "")).lower() == "run_adapter_trade_jsons"
                ),
                None,
            )
            if run_action is not None:
                # Parent orchestrator must not hold DB conns while adapter trades run.
                db.close_all()
                _emit(f"\n[{testcase_id}] Step {step_id}: {title}")
                for a in actions:
                    if isinstance(a, dict) and "print" in a and a is not run_action:
                        print(a.get("print", ""))
                adapter_results.extend(
                    run_adapter_trade_jsons_from_action(
                        run_action,
                        runtime_dir,
                        trades_override=trades_override,
                    )
                )
                continue

            needs_db = _step_needs_db(actions)
            db_name = step.get("database") or default_db
            if needs_db and db_name not in creds_by_name:
                raise ValueError(
                    f"Unknown database '{db_name}'. Available: {list(creds_by_name)}"
                )

            step_server = step.get("server") or "-"
            _emit(
                f"\n[{testcase_id}] Step {step_id}: {title}  "
                f"(db={db_name if needs_db else 'n/a'}, server={step_server})"
            )
            try:
                for action in actions:
                    if not isinstance(action, dict):
                        continue
                    linux_creds = _resolve_linux_credentials(data, step, action)
                    execute_action(
                        action,
                        None,
                        testcase_id=testcase_id,
                        step_id=step_id,
                        linux_credentials=linux_creds,
                        query_results=query_results,
                        db=db if needs_db else None,
                        db_name=db_name if needs_db else None,
                    )
            finally:
                if needs_db and db.has_open(db_name):
                    _emit(
                        f"[{testcase_id}] Step {step_id}: closing leftover connection "
                        f"on '{db_name}' after step"
                    )
                    db.close_one(db_name)

        _emit(f"[{testcase_id}] RealTime_Trade.json completed")
        return adapter_results
    except Exception:
        db.rollback_and_close()
        raise
    finally:
        db.close_all()
        _emit(f"[{testcase_id}] all db connections closed")


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        description="Standalone real-time trading runner (reads RealTime_Trade.json only)."
    )
    parser.add_argument(
        "--trades",
        type=int,
        default=None,
        metavar="N",
        help="Trades per adapter JSON in step 7 (overrides JSON trades_per_adapter).",
    )
    parser.add_argument(
        "--sleep-between-trades",
        type=float,
        default=None,
        metavar="SEC",
        help="Optional sleep seconds between trades (overrides JSON).",
    )
    parser.add_argument(
        "--safe",
        action="store_true",
        help="Skip DELETE SQL, block linux mv/cp, and skip temp JSON writes.",
    )
    parser.add_argument(
        "--write-temp",
        action="store_true",
        help="Write temp lifecycle JSON copies under runtime/.",
    )
    args = parser.parse_args()

    global _SKIP_DELETES, _WRITE_TEMP
    _SKIP_DELETES = bool(args.safe)
    _WRITE_TEMP = bool(args.write_temp)

    ensure_console_utf8()
    _install_signal_handlers()
    if not REALTIME_JSON.is_file():
        raise SystemExit(f"Missing {REALTIME_JSON}")

    run_dir, runtime_dir, details_log, tee = setup_run_logging()
    original_stdout = tee.original_stdout

    try:
        _emit(f"Config (only): {REALTIME_JSON}")
        _emit(f"Work/runtime dir: {runtime_dir}")
        _emit(f"All logs stored under: {run_dir}")
        if _SKIP_DELETES:
            _emit(
                "SAFE MODE ACTIVE: skip DELETE SQL | no temp JSON writes | "
                "block linux mv/cp | no source JSON edits"
            )
        else:
            _emit(
                "FULL MODE: DELETE SQL allowed | linux mv/cp allowed | "
                f"write_temp={_WRITE_TEMP}"
            )
        if args.trades is not None:
            _emit(f"CLI --trades={args.trades}")

        data = json.loads(REALTIME_JSON.read_text(encoding="utf-8"))

        # Optional CLI override for sleep_between_trades on the step-7 action
        if args.sleep_between_trades is not None:
            for step in data.get("steps") or []:
                for a in step.get("actions") or []:
                    if (
                        isinstance(a, dict)
                        and str(a.get("type", "")).lower() == "run_adapter_trade_jsons"
                    ):
                        a["sleep_between_trades_seconds"] = args.sleep_between_trades

        results = execute_realtime_trade_json(
            data, runtime_dir, trades_override=args.trades
        )

        summary_lines = [
            "",
            "=" * 70,
            "REALTIME SUMMARY",
            "=" * 70,
            f"Source JSON: {REALTIME_JSON}",
            f"Messages sent: {sum(int(r.get('message_count') or 1) for r in results)}",
            f"Lifecycles executed: {len(results)}",
        ]
        for r in results:
            ti = r.get("trade_index")
            tc = r.get("trade_count")
            trade_lbl = f" [{ti}/{tc}]" if ti is not None else ""
            lifecycle = r.get("lifecycle")
            lifecycle_lbl = f" {lifecycle}" if lifecycle else ""
            summary_lines.append(
                f"  {r['adapter']}{trade_lbl}{lifecycle_lbl}: {r['testcase_id']} -> "
                f"{'OK' if r['ok'] else 'FAIL'}"
            )
        if not results:
            summary_lines.append("  (no adapter JSON runs)")
        summary_lines.append("=" * 70)
        summary_lines.append(f"Log directory: {run_dir}")
        summary_lines.append(f"  details: {details_log}")
        summary_lines.append(f"  console: {run_dir / 'console.log'}")
        summary_lines.append(f"  runtime: {runtime_dir}")
        _emit("\n".join(summary_lines))

        summary_path = run_dir / "summary.json"
        summary_path.write_text(
            json.dumps(
                {
                    "source_json": str(REALTIME_JSON),
                    "run_dir": str(run_dir),
                    "trades_override": args.trades,
                    "results": [
                        {
                            "adapter": r["adapter"],
                            "trade_index": r.get("trade_index"),
                            "trade_count": r.get("trade_count"),
                            "lifecycle": r.get("lifecycle"),
                            "message_count": int(r.get("message_count") or 1),
                            "testcase_id": r["testcase_id"],
                            "ok": r["ok"],
                            "source": r["source"],
                            "temp": r["temp"],
                            "error": (r.get("summary") or {}).get("error"),
                        }
                        for r in results
                    ],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        _emit(f"Wrote {summary_path}")
    except KeyboardInterrupt:
        _emit("\nInterrupted (Ctrl+C) — cleaning up background session switch...")
        cleanup_background_jobs("KeyboardInterrupt")
        raise SystemExit(130)
    finally:
        cleanup_background_jobs("main_finally")
        try:
            sys.stdout.flush()
        except Exception:
            pass
        sys.stdout = original_stdout
        if getattr(tee, "file_handle", None) is not None:
            try:
                tee.file_handle.flush()
                tee.file_handle.close()
            except Exception:
                pass
        register_session_tee(None)
        print(f"Logs saved to: {run_dir}")


if __name__ == "__main__":
    main()
