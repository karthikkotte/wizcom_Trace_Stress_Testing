"""Ensure TRACE Linux apps (gateway, FINRA simulator, Gem/Nemo/Rates adapters) are running."""
from __future__ import annotations

import os
import re
import shlex
import sys
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from linux_ssh import HAS_PARAMIKO, run_linux_command
from master_verbose_log import log as default_log, log_block

LogFn = Callable[[str], None]

TEST_ROOT = "/home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test"
GATEWAY_DIR = f"{TEST_ROOT}/trace_gateway_NativeFix"
SIMULATOR_DIR = f"{TEST_ROOT}/simulator/finra_Simulator"
GEM_ADAPTER_DIR = f"{TEST_ROOT}/gem_trace_adapter"
NEMO_ADAPTER_DIR = f"{TEST_ROOT}/nemo_trace_adapter"
RATES_ADAPTER_DIR = f"{TEST_ROOT}/rates_trace_adapter"

STOP_ORDER = [
    "nemo_trace_adapter",
    "gem_trace_adapter",
    "rates_trace_adapter",
    "trace_gateway",
    "finra_simulator_secondary",
]
VERIFY_RETRIES = 6
VERIFY_SLEEP_SEC = 3
_STARTED_THIS_SESSION: set[str] = set()

APPS: List[Dict[str, Any]] = [
    {
        "name": "trace_gateway",
        "cwd": GATEWAY_DIR,
        "patterns": ["trace_gateway_NativeFix"],
        "start": f"sh {GATEWAY_DIR}/start.sh",
        "stop": f"sh {GATEWAY_DIR}/stop.sh",
    },
    {
        "name": "finra_simulator_secondary",
        "cwd": SIMULATOR_DIR,
        "patterns": [
            "finra_Simulator",
            "quickfixj-server-secondary",
            "FIX_SIMULATOR",
            "WIZCOM_FIX",
        ],
        "start": f"sh {SIMULATOR_DIR}/start_secondary.sh",
        "stop": f"sh {SIMULATOR_DIR}/stop_secondary.sh",
    },
    {
        "name": "gem_trace_adapter",
        "cwd": GEM_ADAPTER_DIR,
        "patterns": ["gem-trace-adapter", "gem_trace_adapter"],
        "start": f"sh {GEM_ADAPTER_DIR}/start.sh",
        "stop": f"sh {GEM_ADAPTER_DIR}/stop.sh",
    },
    {
        "name": "nemo_trace_adapter",
        "cwd": NEMO_ADAPTER_DIR,
        "patterns": ["nemo-trace-adapter", "nemo_trace_adapter"],
        "start": f"sh {NEMO_ADAPTER_DIR}/start.sh",
        "stop": f"sh {NEMO_ADAPTER_DIR}/stop.sh",
    },
    {
        "name": "rates_trace_adapter",
        "cwd": RATES_ADAPTER_DIR,
        "patterns": ["rates-trace-adapter", "rates_trace_adapter"],
        "start": f"sh {RATES_ADAPTER_DIR}/start.sh",
        "stop": f"sh {RATES_ADAPTER_DIR}/stop.sh",
    },
]


def linux_credentials() -> Dict[str, Any]:
    return {
        "host": os.environ.get("TRACE_LINUX_HOST", "192.168.1.14"),
        "port": int(os.environ.get("TRACE_LINUX_PORT", "22")),
        "username": os.environ.get("TRACE_LINUX_USER", "wizcom"),
        "password": os.environ.get("TRACE_LINUX_PASSWORD", "mytrace2025"),
    }


def _needle(pattern: str) -> str:
    # Character-class trick so grep/pgrep do not match their own command line.
    return f"[{pattern[0]}]{pattern[1:]}"


def _check_cmd(cwd: str, patterns: List[str]) -> str:
    alt = "|".join(_needle(p) for p in patterns if p)
    cwd_q = shlex.quote(cwd)
    alt_q = shlex.quote(alt)
    # Prefer Java whose CWD is the app dir (start.sh cds there; argv often omits the folder).
    # Only Java/jsvc — never match tail/grep on log paths (false APP_RUNNING).
    inner = (
        f"APP_CWD={cwd_q}; "
        f"for pid in $(ps -C java -o pid= 2>/dev/null) $(ps -C jsvc -o pid= 2>/dev/null); do "
        f"  pcwd=$(readlink -f /proc/$pid/cwd 2>/dev/null) || continue; "
        f"  if [ \"$pcwd\" = \"$APP_CWD\" ]; then "
        f"    echo APP_RUNNING; echo pid=$pid cwd=$pcwd; "
        f"    tr '\\0' ' ' < /proc/$pid/cmdline 2>/dev/null | cut -c1-240; echo; exit 0; "
        f"  fi; "
        f"done; "
        f"if ps -C java -o pid=,args= 2>/dev/null | grep -E {alt_q} >/dev/null 2>&1; then "
        f"  echo APP_RUNNING; ps -C java -o pid=,args= | grep -E {alt_q} | head -5; exit 0; "
        f"fi; "
        f"echo APP_DOWN"
    )
    return f"bash -lc {shlex.quote(inner)}"


def _ssh(
    creds: Dict[str, Any],
    command: str,
    timeout: int,
    log: LogFn,
    label: str,
) -> Tuple[str, str, int]:
    log(f"SSH begin {label} timeout={timeout}s")
    log(f"SSH cmd {label}: {command}")
    t0 = time.time()
    try:
        out, err, code = run_linux_command(creds, command, timeout=timeout)
    except Exception as exc:
        log(f"SSH EXCEPTION {label} after {time.time() - t0:.3f}s: {exc}")
        raise
    elapsed = time.time() - t0
    log(
        f"SSH end {label} exit={code} elapsed={elapsed:.3f}s "
        f"stdout_bytes={len(out or '')} stderr_bytes={len(err or '')}"
    )
    if out:
        log_block(f"SSH stdout {label}", out)
    if err:
        log_block(f"SSH stderr {label}", err)
    return out, err, code


def app_is_running(
    creds: Dict[str, Any],
    app: Dict[str, Any],
    log: Optional[LogFn] = None,
) -> Tuple[bool, str]:
    _log = log or default_log
    _log(f"check {app['name']} cwd={app['cwd']} patterns={app['patterns']}")
    out, err, code = _ssh(
        creds,
        _check_cmd(app["cwd"], list(app["patterns"])),
        25,
        _log,
        f"check:{app['name']}",
    )
    text = ((out or "") + "\n" + (err or "")).strip()
    running = "APP_RUNNING" in text
    _log(f"check {app['name']} running={running} ssh_exit={code}")
    return running, text


def start_app(
    creds: Dict[str, Any],
    start_cmd: str,
    log: Optional[LogFn] = None,
    label: str = "start",
) -> Tuple[bool, str]:
    _log = log or default_log
    out, err, code = _ssh(creds, start_cmd, 120, _log, label)
    text = ((out or "") + "\n" + (err or "")).strip()
    failed = code != 0 or "START_FAILED" in text
    _log(f"{label} failed={failed} (exit={code} START_FAILED={'START_FAILED' in text})")
    return (not failed), text


def parse_start_pids(text: str) -> List[int]:
    pids: List[int] = []
    for rx in (r"PID is \[\s*(\d+)\s*\]", r"STARTED_PID:(\d+)"):
        for match in re.finditer(rx, text or ""):
            pid = int(match.group(1))
            if pid > 1:
                pids.append(pid)
    return pids


def pids_alive(
    creds: Dict[str, Any],
    pids: List[int],
    log: Optional[LogFn] = None,
) -> Tuple[bool, str]:
    _log = log or default_log
    if not pids:
        _log("pid-alive skip (no pids parsed from start output)")
        return False, ""
    pid_list = " ".join(str(p) for p in pids)
    _log(f"pid-alive checking pids={pid_list}")
    inner = (
        f"ok=0; for pid in {pid_list}; do "
        f"  if kill -0 $pid 2>/dev/null; then echo PID_ALIVE:$pid; ok=1; fi; "
        f"done; "
        f"if [ $ok -eq 1 ]; then echo APP_RUNNING; else echo APP_DOWN; fi"
    )
    cmd = f"bash -lc {shlex.quote(inner)}"
    out, err, code = _ssh(creds, cmd, 20, _log, f"pid-alive:{pid_list}")
    text = ((out or "") + "\n" + (err or "")).strip()
    alive = "APP_RUNNING" in text
    _log(f"pid-alive result={alive} ssh_exit={code}")
    return alive, text


def _wait_until_running(
    creds: Dict[str, Any],
    app: Dict[str, Any],
    start_detail: str,
    log: LogFn,
) -> bool:
    last = ""
    for attempt in range(1, VERIFY_RETRIES + 1):
        running, detail = app_is_running(creds, app, log)
        last = detail
        if running:
            log(f"{app['name']} started (verify {attempt}/{VERIFY_RETRIES})")
            if detail:
                log_block(f"{app['name']} verify detail", detail)
            return True
        parsed = parse_start_pids(start_detail)
        log(f"{app['name']} verify {attempt}/{VERIFY_RETRIES} not in ps; parsed_start_pids={parsed}")
        alive, alive_detail = pids_alive(creds, parsed, log)
        if alive:
            log(f"{app['name']} started (pid from start.sh still alive)")
            return True
        if attempt < VERIFY_RETRIES:
            log(f"{app['name']} not visible yet — retry {attempt}/{VERIFY_RETRIES}")
            time.sleep(VERIFY_SLEEP_SEC)
        else:
            last = (detail or "") + "\n" + (alive_detail or "")
    log(f"WARNING {app['name']} start.sh returned OK but process not matched")
    if last:
        log_block(f"{app['name']} last verify output", last)
    return False


def ensure_trace_apps_started(
    log: Optional[LogFn] = None,
    *,
    force: bool = False,
) -> bool:
    """
    SSH to the TRACE host, check gateway, secondary simulator, and Gem/Nemo/Rates
    adapters; start any that are down.

    Set TRACE_MASTER_SKIP_APP_CHECK=1 to skip.
    Returns False only when SSH itself fails or a start script reports START_FAILED.
    """
    _log = log or default_log
    if not force and os.environ.get("TRACE_MASTER_SKIP_APP_CHECK", "").strip() in ("1", "true", "yes"):
        _log("app check skipped (TRACE_MASTER_SKIP_APP_CHECK)")
        return True
    if not HAS_PARAMIKO:
        _log("ERROR paramiko is required to check/start TRACE apps (pip install paramiko)")
        return False

    creds = linux_credentials()
    host = creds.get("host")
    _log(
        f"checking TRACE apps on {host}:{creds.get('port')} user={creds.get('username')} "
        f"apps={[a['name'] for a in APPS]}"
    )
    ssh_ok = True
    started_ok = True
    for app in APPS:
        name = app["name"]
        _log(f"---- app {name} ----")
        try:
            running, detail = app_is_running(creds, app, _log)
        except Exception as exc:
            _log(f"ERROR could not check {name}: {exc}")
            ssh_ok = False
            continue
        if running:
            pid_line = next(
                (
                    ln.strip()
                    for ln in (detail or "").splitlines()
                    if ln.strip() and ln.strip() not in ("APP_RUNNING", "APP_DOWN")
                ),
                "",
            )
            _log(f"{name} already running" + (f" ({pid_line})" if pid_line else ""))
            if detail:
                log_block(f"{name} check detail", detail)
            continue
        if name in _STARTED_THIS_SESSION:
            _log(f"{name} already started this master session")
            continue
        _log(f"{name} is down — starting ({app['start']})")
        try:
            started, start_detail = start_app(creds, app["start"], _log, f"start:{name}")
        except Exception as exc:
            _log(f"ERROR start {name} failed: {exc}")
            ssh_ok = False
            started_ok = False
            continue
        if start_detail:
            log_block(f"{name} start output", start_detail)
        if not started:
            _log(f"ERROR start {name} failed")
            started_ok = False
            continue
        _STARTED_THIS_SESSION.add(name)
        _log(f"{name} start.sh returned OK; session_started={sorted(_STARTED_THIS_SESSION)}")
        if not _wait_until_running(creds, app, start_detail, _log):
            # start.sh launched something; keep going so master does not exit.
            _log(f"WARNING treating {name} as started (start.sh succeeded)")
    if ssh_ok and started_ok:
        _log("all TRACE apps are up")
        return True
    if not ssh_ok:
        _log("ERROR TRACE app check could not SSH / start one or more apps")
        return False
    _log("WARNING some TRACE app start scripts reported failure")
    return False


def _apps_by_name() -> Dict[str, Dict[str, Any]]:
    return {a["name"]: a for a in APPS}


def stop_app(
    creds: Dict[str, Any],
    stop_cmd: str,
    log: Optional[LogFn] = None,
    label: str = "stop",
) -> Tuple[bool, str]:
    _log = log or default_log
    out, err, code = _ssh(creds, f"export TERM=xterm; {stop_cmd}", 90, _log, label)
    text = ((out or "") + "\n" + (err or "")).strip()
    _log(f"{label} ssh_exit={code}")
    return code == 0, text


def kill_java_in_cwd(
    creds: Dict[str, Any],
    cwd: str,
    patterns: List[str],
    log: Optional[LogFn] = None,
) -> str:
    _log = log or default_log
    cwd_q = shlex.quote(cwd)
    alt_q = shlex.quote("|".join(_needle(p) for p in patterns if p))
    inner = (
        f"APP_CWD={cwd_q}; "
        f"for pid in $(ps -C java -o pid= 2>/dev/null) $(ps -C jsvc -o pid= 2>/dev/null); do "
        f"  pcwd=$(readlink -f /proc/$pid/cwd 2>/dev/null) || continue; "
        f"  args=$(tr '\\0' ' ' < /proc/$pid/cmdline 2>/dev/null); "
        f"  if [ \"$pcwd\" = \"$APP_CWD\" ] || echo \"$args\" | grep -Eq {alt_q}; then "
        f"    echo KILL_TERM:$pid cwd=$pcwd; /bin/kill $pid 2>/dev/null; "
        f"  fi; "
        f"done; "
        f"sleep 2; "
        f"for pid in $(ps -C java -o pid= 2>/dev/null) $(ps -C jsvc -o pid= 2>/dev/null); do "
        f"  pcwd=$(readlink -f /proc/$pid/cwd 2>/dev/null) || continue; "
        f"  args=$(tr '\\0' ' ' < /proc/$pid/cmdline 2>/dev/null); "
        f"  if [ \"$pcwd\" = \"$APP_CWD\" ] || echo \"$args\" | grep -Eq {alt_q}; then "
        f"    echo KILL_KILL:$pid; /bin/kill -9 $pid 2>/dev/null; "
        f"  fi; "
        f"done; "
        f"echo KILL_DONE"
    )
    out, err, code = _ssh(creds, f"bash -lc {shlex.quote(inner)}", 30, _log, f"kill-java:{cwd}")
    _log(f"kill-java cwd={cwd} ssh_exit={code}")
    return ((out or "") + "\n" + (err or "")).strip()


def ensure_trace_apps_stopped(
    log: Optional[LogFn] = None,
    *,
    force: bool = False,
) -> bool:
    """
    SSH stop adapters, then gateway, then FINRA secondary simulator.

    Set TRACE_MASTER_SKIP_APP_STOP=1 to skip.
    """
    global _STARTED_THIS_SESSION
    _log = log or default_log
    if not force and os.environ.get("TRACE_MASTER_SKIP_APP_STOP", "").strip() in ("1", "true", "yes"):
        _log("app stop skipped (TRACE_MASTER_SKIP_APP_STOP)")
        return True
    if not HAS_PARAMIKO:
        _log("ERROR paramiko is required to stop TRACE apps (pip install paramiko)")
        return False

    creds = linux_credentials()
    host = creds.get("host")
    _log(
        f"stopping TRACE apps on {host}:{creds.get('port')} user={creds.get('username')} "
        f"order={STOP_ORDER}"
    )
    by_name = _apps_by_name()
    all_ok = True
    for name in STOP_ORDER:
        app = by_name.get(name)
        if not app:
            _log(f"WARNING stop order name unknown: {name}")
            continue
        _log(f"---- stop {name} ----")
        try:
            running, detail = app_is_running(creds, app, _log)
        except Exception as exc:
            _log(f"ERROR could not check {name}: {exc}")
            all_ok = False
            continue
        if not running:
            _log(f"{name} already stopped")
            if detail:
                log_block(f"{name} check detail", detail)
            continue
        if detail:
            log_block(f"{name} still-up detail", detail)
        _log(f"{name} is up — stopping ({app['stop']})")
        try:
            ok, stop_detail = stop_app(creds, app["stop"], _log, f"stop:{name}")
        except Exception as exc:
            _log(f"ERROR stop {name} failed: {exc}")
            all_ok = False
            continue
        if stop_detail:
            log_block(f"{name} stop output", stop_detail)
        down = False
        for attempt in range(1, 3):
            _log(f"{name} post-stop wait 2s then re-check ({attempt}/2)")
            time.sleep(2)
            try:
                running, detail = app_is_running(creds, app, _log)
            except Exception as exc:
                _log(f"ERROR could not re-check {name}: {exc}")
                break
            if not running:
                _log(f"{name} stopped")
                down = True
                break
            _log(f"{name} still up — retry {attempt}/2")
        if not down:
            _log(f"{name} still up after stop.sh — killing java in {app['cwd']}")
            kill_detail = kill_java_in_cwd(creds, app["cwd"], list(app["patterns"]), _log)
            if kill_detail:
                log_block(f"{name} kill output", kill_detail)
            time.sleep(2)
            running, detail = app_is_running(creds, app, _log)
            if not running:
                _log(f"{name} stopped")
                down = True
            else:
                _log(f"WARNING {name} still running after kill")
                if detail:
                    log_block(f"{name} still running detail", detail)
                all_ok = False
        if not ok and not down:
            all_ok = False
    _STARTED_THIS_SESSION.clear()
    if all_ok:
        _log("all TRACE apps are stopped")
    else:
        _log("WARNING some TRACE apps may still be running")
    return all_ok


def _cli(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    action = (args[0] if args else "start").strip().lower()
    if action in ("start", "ensure"):
        return 0 if ensure_trace_apps_started() else 1
    if action == "stop":
        return 0 if ensure_trace_apps_stopped() else 1
    print("usage: ensure_trace_apps.py [start|stop]")
    return 2


if __name__ == "__main__":
    raise SystemExit(_cli())
