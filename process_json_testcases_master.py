"""
Long-running master for TRACE JSON runners.

Watches ``input/`` for ``*.json``, routes each file to:
  - process_json_testcases_Gem.py   (CA / GEM / Fusion)
  - process_json_testcases_Nemo.py  (SP / Nemo)
  - process_json_testcases_Rates.py (TS / Rates)

TOE JSONs from ``json/.../TOE_Change/SP_CA_TS`` use that same Gem/Nemo/Rates
pick (UST → Rates, athena → Gem, etc.). All three runners write
``Trace_TOE_Change.xlsx`` columns J/K; master reports that in the end handshake.

Stays up until ``stop_master.bat`` / ``stop_master.ps1`` (or SIGINT/SIGTERM).
On startup (and again before each JSON), checks that TRACE gateway,
FINRA secondary simulator, and Gem/Nemo/Rates adapters are running on the
Linux host; starts any that are down. ``stop_master`` stops those apps too.
Skip start with ``TRACE_MASTER_SKIP_APP_CHECK=1``; skip stop with
``TRACE_MASTER_SKIP_APP_STOP=1``.
Logs every line to the console and to ``logs/master/master.log`` (milliseconds).
Per-JSON runner stdout is written into the **testcase folder**
``logs/{CA|SP|TS}/{json_stem}/master_runner_*.log`` (not ``logs/master/runs``).
Only one JSON is exposed in ``input/`` while a runner is executing so mixed
suites cannot be consumed by the wrong script.
GrokBot (Trace Testing Bot) gets a handshake when a drop starts processing,
again when the last input JSON finishes, and again after Excel testcase
results are written (GEM column L, TOE columns J/K).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

ROOT = Path(__file__).resolve().parent
INPUT_DIR = ROOT / "input"
INBOX_DIR = INPUT_DIR / "master_inbox"
PROCESSED_DIR = INPUT_DIR / "processed"
MASTER_LOG_DIR = ROOT / "logs" / "master"
MASTER_RUNS_DIR = MASTER_LOG_DIR / "runs"  # legacy; new runs go to per-testcase folders
PID_FILE = MASTER_LOG_DIR / "master.pid"
STOP_FILE = MASTER_LOG_DIR / "STOP_REQUESTED"
MASTER_LOG_MAX_BYTES = int(os.environ.get("TRACE_MASTER_LOG_MAX_BYTES", str(20 * 1024 * 1024)))

RUNNERS = {
    "gem": ROOT / "process_json_testcases_Gem.py",
    "nemo": ROOT / "process_json_testcases_Nemo.py",
    "rates": ROOT / "process_json_testcases_Rates.py",
}
RUNNER_SECURITY_TYPE = {
    "gem": "CA",
    "nemo": "SP",
    "rates": "TS",
}

POLL_SEC = float(os.environ.get("TRACE_MASTER_POLL_SEC", "4"))
_STOP = False
_CHILD: Optional[subprocess.Popen] = None

_HELPER_SCRIPTS_DIR = ROOT / "helper_Scripts"
if _HELPER_SCRIPTS_DIR.is_dir() and str(_HELPER_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_HELPER_SCRIPTS_DIR))

from ensure_trace_apps import ensure_trace_apps_started, ensure_trace_apps_stopped  # noqa: E402
from master_verbose_log import MASTER_LOG, log, log_block  # noqa: E402
from notify_trace_testing_bot import (  # noqa: E402
    parse_master_json_result_line,
    send_handshake,
)
from toe_excel_result import is_toe_sp_ca_ts_json  # noqa: E402
from trace_stress_logging import (  # noqa: E402
    format_json_run_plan_lines,
    per_json_case_log_dir,
    summarize_json_testcase,
)


def rotate_master_log_if_needed() -> None:
    try:
        if MASTER_LOG.is_file() and MASTER_LOG.stat().st_size >= MASTER_LOG_MAX_BYTES:
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            archived = MASTER_LOG_DIR / f"master_{stamp}.log"
            MASTER_LOG.rename(archived)
            log(f"rotated previous master.log -> {archived.name}")
    except OSError as exc:
        print(f"WARNING could not rotate master.log: {exc}", flush=True)


def _safe_log_stem(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name or "json")[:80] or "json"


def _tail_file(path: Path, n: int = 40) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-n:])


def _install_excepthook() -> None:
    def _hook(exc_type, exc, tb) -> None:
        log("ERROR uncaught:\n" + "".join(traceback.format_exception(exc_type, exc, tb)))

    sys.excepthook = _hook


def _request_stop(*_args) -> None:
    global _STOP
    _STOP = True
    STOP_FILE.parent.mkdir(parents=True, exist_ok=True)
    STOP_FILE.write_text("stop\n", encoding="utf-8")
    try:
        log(f"stop requested (signal or STOP_REQUESTED) pid={os.getpid()}")
    except Exception:
        pass


def stop_requested() -> bool:
    return _STOP or STOP_FILE.is_file()


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    except SystemError:
        return False
    return True


def write_pid() -> None:
    MASTER_LOG_DIR.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(f"{os.getpid()}\n", encoding="ascii")


def clear_runtime_files() -> None:
    for path in (PID_FILE, STOP_FILE):
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass


def ensure_dirs() -> None:
    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    MASTER_LOG_DIR.mkdir(parents=True, exist_ok=True)
    MASTER_RUNS_DIR.mkdir(parents=True, exist_ok=True)


def _peek_id(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        tid = data.get("testcase_id")
        if isinstance(tid, str) and tid.strip():
            return tid.strip()
    except Exception:
        pass
    return path.stem


def classify_runner(path: Path) -> Tuple[str, str]:
    """
    Return (runner_key, reason).

    Order: explicit JSON field → name/id tokens → SQL table / product_indicator.
    TOE SP_CA_TS files still use that same Gem / Nemo / Rates pick so J/K is
    written by whichever of the three runners executes the JSON.
    """
    raw = ""
    data = {}
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
        data = json.loads(raw)
    except Exception as extra:
        log(f"classify JSON parse failed for {path.name}: {extra}")
        data = {}

    tid = str((data or {}).get("testcase_id") or path.stem)
    toe = is_toe_sp_ca_ts_json(path, tid)

    def _picked(key: str, reason: str) -> Tuple[str, str]:
        if toe:
            return key, f"TOE SP_CA_TS; {reason}"
        return key, reason

    for key in ("runner", "suite", "security_type"):
        val = str((data or {}).get(key) or "").strip().lower()
        if val in ("gem", "ca", "athena-gem", "fusion", "cabriolet"):
            return _picked("gem", f"{key}={val}")
        if val in ("nemo", "sp", "nemo-sp"):
            return _picked("nemo", f"{key}={val}")
        if val in ("rates", "ts", "rates-tsy", "treasury"):
            return _picked("rates", f"{key}={val}")

    blob = f"{path.stem} {tid}".lower()
    if re.search(r"(^|[^a-z])(gem|fusion|alloc_ca)([^a-z]|$)", blob):
        return _picked("gem", "name/id token")
    if re.search(r"(^|[^a-z])(nemo|alloc_sp|spg)([^a-z]|$)", blob):
        return _picked("nemo", "name/id token")
    if re.search(r"(^|[^a-z])(rates|alloc_ts)([^a-z]|$)", blob):
        return _picked("rates", "name/id token")

    if re.search(r"\bINSERT\s+INTO\s+trace_trades\b(?!_athena)", raw, re.IGNORECASE):
        return _picked("nemo", "table trace_trades")
    if re.search(r"product_indicator\s*=\s*'UST", raw, re.IGNORECASE):
        return _picked("rates", "product_indicator UST")
    if re.search(r"product_indicator\s*=\s*'(MBS|CMO)", raw, re.IGNORECASE):
        return _picked("nemo", "product_indicator MBS/CMO")
    if re.search(r"\btrace_trades_athena\b", raw, re.IGNORECASE):
        return _picked("gem", "table trace_trades_athena")
    if toe:
        return _picked("rates", "TOE default Tag 60 TS")
    return "gem", "default"


def list_drop_jsons() -> list[Path]:
    if not INPUT_DIR.is_dir():
        return []
    out = []
    for path in sorted(INPUT_DIR.glob("*.json")):
        if not path.is_file():
            continue
        if path.name.endswith(".processed"):
            continue
        out.append(path)
    return out


def list_inbox_jsons() -> list[Path]:
    if not INBOX_DIR.is_dir():
        return []
    return sorted(p for p in INBOX_DIR.glob("*.json") if p.is_file())


def file_stable(path: Path, wait_sec: float = 1.0) -> bool:
    try:
        a = path.stat().st_size
        log(f"file-stable {path.name} size={a} wait={wait_sec}s")
        time.sleep(wait_sec)
        b = path.stat().st_size
        ok = a == b and b > 0
        log(f"file-stable {path.name} size_after={b} stable={ok}")
        return ok
    except OSError as exc:
        log(f"file-stable {path.name} error={exc}")
        return False


def drain_input_to_inbox() -> int:
    """Move newly dropped input/*.json into inbox so a runner cannot see a mixed batch."""
    drops = list_drop_jsons()
    if drops:
        log(f"drain input/ found {len(drops)} json: {[p.name for p in drops]}")
    moved = 0
    for src in drops:
        dest = INBOX_DIR / src.name
        if dest.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            dest = INBOX_DIR / f"{src.stem}_{stamp}{src.suffix}"
            log(f"inbox name collision, dest={dest.name}")
        try:
            if not file_stable(src, 0.4):
                log(f"drain skip (not stable yet): {src.name}")
                continue
            shutil.move(str(src), str(dest))
            moved += 1
            log(f"queued (waiting, not started) {src.name} -> {dest.relative_to(ROOT)}")
        except OSError as exc:
            log(f"WARNING could not queue {src.name}: {exc}")
    return moved


def json_run_plan(path: Path) -> dict:
    """Read the JSON and list steps + sleep seconds so we honor them in logs."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as extra:
        return {
            "testcase_id": path.stem,
            "description": "",
            "n_steps": 0,
            "step_titles": [],
            "step_details": [],
            "sleeps": [],
            "sleep_total": 0.0,
            "error": str(extra),
        }
    return summarize_json_testcase(data, path.stem)


def log_json_plan(path: Path, queue_len: int) -> dict:
    plan = json_run_plan(path)
    log("=" * 72)
    log(f"NEXT JSON (1 running, {queue_len} still waiting in inbox - not started)")
    for line in format_json_run_plan_lines(plan, path.name):
        log(line)
    log("  other JSONs stay queued until this file finishes (not processed yet)")
    log("=" * 72)
    return plan


def stage_one_for_runner(src: Path) -> Path:
    dest = INPUT_DIR / src.name
    if dest.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = INPUT_DIR / f"{src.stem}_{stamp}{src.suffix}"
        log(f"stage dest exists, using {dest.name}")
    log(f"stage {src} -> {dest}")
    shutil.move(str(src), str(dest))
    log(f"staged {dest.name} bytes={dest.stat().st_size}")
    return dest


def run_runner(key: str, json_path: Path) -> Tuple[int, Optional[dict]]:
    global _CHILD
    script = RUNNERS[key]
    log(f"run_runner key={key} json={json_path.name} script={script}")
    if not script.is_file():
        log(f"ERROR runner missing: {script}")
        return 127, {
            "file": json_path.name,
            "testcase_id": json_path.stem,
            "json_passed": False,
            "error": "runner missing",
            "runner": key,
        }
    log("run_runner: ensure TRACE apps before this JSON")
    if not ensure_trace_apps_started(log):
        log(f"ERROR TRACE apps not running — skipping {json_path.name}")
        return 2, {
            "file": json_path.name,
            "testcase_id": json_path.stem,
            "json_passed": False,
            "error": "TRACE apps not running",
            "runner": key,
        }
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    sec = RUNNER_SECURITY_TYPE.get(key, "SP")
    case_dir = per_json_case_log_dir(sec, json_path)
    case_dir.mkdir(parents=True, exist_ok=True)
    # All case artifacts (CompleteDetails / Python / Ollama / this runner capture) live here.
    run_log = case_dir / f"master_runner_{stamp}_{key}.log"
    log(f"running {script.name} for {json_path.name}")
    log(f"per-JSON case folder: {case_dir}")
    log(f"per-JSON runner capture: {run_log}")
    started = time.time()
    code = 1
    parsed: Optional[dict] = None
    kwargs = {
        "cwd": str(ROOT),
        "args": [sys.executable, "-u", str(script), str(json_path.resolve())],
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "bufsize": 1,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    log(f"Popen python={sys.executable} -u {script.name} {json_path.name} cwd={ROOT}")
    with run_log.open("w", encoding="utf-8", errors="replace") as fh:
        fh.write(
            f"# {stamp} runner={key} file={json_path.name} script={script.name} pid_master={os.getpid()}\n"
        )
        fh.flush()
        _CHILD = subprocess.Popen(**kwargs)
        child_pid = _CHILD.pid
        log(f"runner child pid={child_pid}")
        try:
            assert _CHILD.stdout is not None
            nlines = 0
            for line in _CHILD.stdout:
                fh.write(line)
                fh.flush()
                nlines += 1
                log(f"[runner {key} pid={child_pid}] {line.rstrip()}")
                hit = parse_master_json_result_line(line)
                if hit:
                    parsed = hit
            code = _CHILD.wait()
            log(f"runner wait() exit={code} lines_captured={nlines}")
        finally:
            _CHILD = None
    elapsed = time.time() - started
    log(
        f"finished {script.name} exit={code} file={json_path.name} "
        f"elapsed={elapsed:.1f}s log={run_log.name}"
    )
    if code != 0:
        tail = _tail_file(run_log, 80)
        if tail:
            log_block(f"runner output tail of {run_log.name}", tail)
    if parsed is None:
        parsed = {
            "file": json_path.name,
            "testcase_id": json_path.stem,
            "json_passed": code == 0,
            "excel_updated": False,
            "toe_excel_updated": False,
            "error": "" if code == 0 else f"runner exit {code}",
            "runner": key,
        }
        log(f"no MASTER_JSON_RESULT line; inferred json_passed={parsed['json_passed']}")
    return code, parsed


def _grokbot_handshake(event: str, text: str, extra: Optional[dict] = None) -> None:
    try:
        send_handshake(event, text, log=log, extra=extra)
    except Exception as bot_exc:
        log(f"WARNING GrokBot handshake {event} failed: {bot_exc}\n{traceback.format_exc()}")


def _batch_counts(batch: list) -> tuple[int, int, int, int, bool, bool]:
    passed = sum(1 for rec in batch if rec.get("json_passed") is True)
    failed = len(batch) - passed
    excel_pass = sum(int(rec.get("excel_pass") or 0) for rec in batch)
    excel_fail = sum(int(rec.get("excel_fail") or 0) for rec in batch)
    excel_updated = any(bool(rec.get("excel_updated")) for rec in batch)
    toe_excel_updated = any(bool(rec.get("toe_excel_updated")) for rec in batch)
    return passed, failed, excel_pass, excel_fail, excel_updated, toe_excel_updated


def finish_input_batch(batch: list) -> None:
    """After the last input JSON: handshake all-inputs, then testcases completed."""
    if not batch:
        return
    passed, failed, excel_pass, excel_fail, excel_updated, toe_excel_updated = _batch_counts(batch)
    names = [str(rec.get("file") or rec.get("testcase_id") or "?") for rec in batch]
    log(
        f"GrokBot handshake: all inputs processed files={len(batch)} "
        f"passed={passed} failed={failed}"
    )
    _grokbot_handshake(
        "handshake_all_inputs_processed",
        "\n".join(
            [
                "HANDSHAKE -- From Cursor -- Trace Stress Testing",
                "All inputs are processed.",
                f"JSON files: {len(batch)}  passed={passed}  failed={failed}",
                "Files: " + ", ".join(names),
                "Do not re-run tests.",
            ]
        ),
        extra={
            "files": names,
            "json_passed_count": passed,
            "json_failed_count": failed,
            "json_total": len(batch),
        },
    )
    time.sleep(0.8)
    excel_bits = []
    if excel_updated or excel_pass or excel_fail:
        excel_bits.append(f"Excel column L written: {excel_pass} Pass, {excel_fail} Fail.")
    else:
        excel_bits.append("Excel column L: no Python Verification rows for this drop.")
    if toe_excel_updated:
        excel_bits.append("TOE Excel Trace_TOE_Change.xlsx columns J and K written.")
    excel_line = " ".join(excel_bits)
    log(f"GrokBot handshake: testcases completed {excel_line}")
    _grokbot_handshake(
        "handshake_testcases_completed",
        "\n".join(
            [
                "HANDSHAKE -- From Cursor -- Trace Stress Testing",
                "Testcases are completed.",
                excel_line,
                f"JSON files: {len(batch)}  passed={passed}  failed={failed}",
                "Do not re-run tests.",
            ]
        ),
        extra={
            "files": names,
            "excel_updated": excel_updated,
            "toe_excel_updated": toe_excel_updated,
            "excel_pass": excel_pass,
            "excel_fail": excel_fail,
            "json_passed_count": passed,
            "json_failed_count": failed,
            "json_total": len(batch),
        },
    )


def loop() -> None:
    log(
        f"master watching {INPUT_DIR}  poll={POLL_SEC}s  "
        f"pid={os.getpid()}  stop via stop_master.bat / STOP_REQUESTED"
    )
    log(f"session log: {MASTER_LOG}")
    log(f"per-JSON logs: {MASTER_RUNS_DIR}")
    log("drop JSON into input/ - Gem, Nemo, and Rates are selected automatically")
    log("one JSON at a time: inbox files wait; runner gets that file path; JSON sleeps are waited in full")
    log(
        "GrokBot handshakes: activate when input processing starts; "
        "all-inputs after last file; testcases-completed after Excel L"
    )
    idle_polls = 0
    batch: list = []
    while not stop_requested():
        moved = drain_input_to_inbox()
        pending = list_inbox_jsons()
        if not pending:
            if batch:
                log(f"queue empty after {len(batch)} JSON(s) - GrokBot end handshakes")
                finish_input_batch(batch)
                batch = []
            idle_polls += 1
            log(
                f"poll idle #{idle_polls} inbox=0 moved={moved} "
                f"stop={stop_requested()} sleep={POLL_SEC}s"
            )
            time.sleep(POLL_SEC)
            continue
        idle_polls = 0
        log(f"inbox waiting (not started)={len(pending)} files={[p.name for p in pending]}")
        nxt = pending[0]
        remaining = max(0, len(pending) - 1)
        if not batch:
            queued = [p.name for p in pending]
            log(f"GrokBot handshake ACTIVATE - processing {len(queued)} input JSON(s)")
            _grokbot_handshake(
                "handshake_activate",
                "\n".join(
                    [
                        "HANDSHAKE ACTIVATE -- Hi -- From Cursor -- Trace Stress Testing",
                        f"Processing trades from input now ({len(queued)} JSON file(s)).",
                        "Queued: " + ", ".join(queued),
                        f"First file: {nxt.name}",
                        "Stay active until all-inputs and testcases-completed handshakes.",
                        "Do not re-run tests.",
                    ]
                ),
                extra={
                    "files": queued,
                    "first_file": nxt.name,
                    "queue_len": len(queued),
                },
            )
        log(f"classify {nxt.name} size={nxt.stat().st_size} testcase_id={_peek_id(nxt)}")
        key, reason = classify_runner(nxt)
        log(f"route {nxt.name} -> {key} ({reason})")
        if reason.startswith("TOE SP_CA_TS"):
            log(
                f"TOE JSON: {key} runner will write Trace_TOE_Change.xlsx columns J/K "
                f"(same hook as Gem/Nemo/Rates)"
            )
        plan = log_json_plan(nxt, remaining)
        staged = stage_one_for_runner(nxt)
        started_at = time.time()
        rec = None
        try:
            _code, rec = run_runner(key, staged)
        except Exception as crash:
            log(f"ERROR runner crashed: {crash}\n{traceback.format_exc()}")
            rec = {
                "file": staged.name,
                "testcase_id": staged.stem,
                "json_passed": False,
                "excel_updated": False,
                "toe_excel_updated": False,
                "error": str(crash),
                "runner": key,
            }
        if rec:
            batch.append(rec)
            log(
                f"batch so far {len(batch)} (waiting={remaining}) "
                f"last={rec.get('file')} passed={rec.get('json_passed')}"
            )
        elapsed = time.time() - started_at
        sleep_total = float(plan.get("sleep_total") or 0)
        log(
            f"JSON wall time {elapsed:.1f}s (JSON sleep total {sleep_total:.0f}s) file={staged.name}"
        )
        if sleep_total >= 5 and elapsed < (sleep_total * 0.5):
            log(
                f"WARNING {staged.name} finished faster than half of JSON sleeps "
                f"({elapsed:.1f}s < {sleep_total * 0.5:.1f}s) - sleeps may have been skipped"
            )
        # leftover file (runner failed before archive) — park it so the loop continues
        if staged.is_file():
            parked = INBOX_DIR / f"failed_{staged.name}"
            try:
                shutil.move(str(staged), str(parked))
                log(f"WARNING {staged.name} still in input/; moved to {parked.name}")
            except OSError as exc:
                log(f"WARNING leftover {staged.name}: {exc}")
        else:
            log(f"staged file {staged.name} already consumed/archived by runner")
        drain_input_to_inbox()
        if not list_inbox_jsons() and batch:
            log(f"all queued JSONs finished ({len(batch)}) - GrokBot end handshakes")
            finish_input_batch(batch)
            batch = []
    log("stop requested - exiting after current work")


def main() -> int:
    ensure_dirs()
    log(f"ensure_dirs input={INPUT_DIR} inbox={INBOX_DIR} processed={PROCESSED_DIR} logs={MASTER_LOG_DIR}")
    if PID_FILE.is_file():
        try:
            old = int(PID_FILE.read_text(encoding="utf-8").strip())
        except ValueError:
            old = 0
        if old and old != os.getpid() and pid_alive(old):
            log(f"Master already running pid={old}. Use stop_master.bat first.")
            return 1
        log(f"stale pid file value={old} will be replaced")
    rotate_master_log_if_needed()
    _install_excepthook()
    log("=" * 72)
    log(f"master session start pid={os.getpid()} python={sys.executable} version={sys.version}")
    log(f"cwd={ROOT}")
    log(f"platform={sys.platform} poll={POLL_SEC}s log={MASTER_LOG}")
    if STOP_FILE.is_file():
        log("clearing leftover STOP_REQUESTED")
        STOP_FILE.unlink()
    write_pid()
    log(f"wrote {PID_FILE} pid={os.getpid()}")
    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)
    log("signal handlers installed SIGINT/SIGTERM")
    log("starting TRACE app check")
    if not ensure_trace_apps_started(log):
        log("ERROR TRACE apps are not up — start them or fix SSH, then restart master")
        clear_runtime_files()
        log("cleared pid/stop files after failed app check")
        return 1
    try:
        loop()
    finally:
        log("master shutdown begin")
        try:
            ensure_trace_apps_stopped(log)
        except Exception as extra:
            log(f"ERROR stopping TRACE apps: {extra}\n{traceback.format_exc()}")
        clear_runtime_files()
        log("cleared pid/stop files")
        log("master stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
