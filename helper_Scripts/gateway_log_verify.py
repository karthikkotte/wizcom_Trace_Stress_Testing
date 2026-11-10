"""Shared trace-gateway.log pattern verification and Ollama summary for JSON testcase runners."""

from __future__ import annotations

import logging
import re
import shlex
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_GATEWAY_LOG = (
    "/home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/logs/trace-gateway.log"
)

DEFAULT_SERVICE_LOG = (
    "/home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/logs/trace-service.log"
)

DEFAULT_LOGS_ROOT = (
    "/home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/logs"
)

DEFAULT_FIX_LOG_ROOT = f"{DEFAULT_LOGS_ROOT}/fix"

DEFAULT_FIX_LOG_SUBDIRS: Tuple[str, ...] = ("logs", "sessioninfo")

# Forbidden substrings; java.lang./javax. use smart matching (Exception types only).
DEFAULT_FORBIDDEN_KEYWORDS: Tuple[str, ...] = (
    "exception",
    "java.lang.",
    "javax.",
    "stacktrace",
    "stack trace",
    "outofmemoryerror",
    "fatal error",
    "caused by:",
    "email error",
    "error sending email",
    "failed to send email",
    "smtp error",
    "mail exception",
    "messagingexception",
)

# Lines matching these are not counted as failures (benign wording).
_DEFAULT_IGNORE_LINE_RES: Tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bno\s+exception",
        r"\bwithout\s+exception",
        r"\b0\s+errors?\b",
        r"error\s*code\s*=\s*0",
        r"error\s*=\s*0",
        r"no\s+errors?\s+found",
        # Benign JMS/JNDI startup (not javax.*Exception)
        r"javax\.naming\.InitialContext",
        r"Received\s+Initial\s+Context\s*=\s*javax\.naming",
        r"\[DEBUG\].*JMSMessage(?:Sender|Receiver)",
        # QuickFIX/J socket connect retries (not a fatal application error)
        r"java\.net\.ConnectException during connection to\b.*Next retry in \d+ milliseconds",
        r"ConnectException:\s*Connection refused\s*\(Next retry",
    )
)

_JAVA_LANG_EXCEPTION_RE = re.compile(
    r"java\.lang\.(?:\w+Exception|\w+Error)\b",
    re.IGNORECASE,
)
_JAVAX_EXCEPTION_RE = re.compile(
    r"javax\.[A-Za-z0-9_.]*Exception\b",
    re.IGNORECASE,
)

DEEPSEEK_SUMMARY_HEADING = "DeepSeek Summery"
PYTHON_ANALYSIS_HEADING = "Python Analysis"

_FIX_SESSION_LOG_FILTER_RE = re.compile(
    r"PRIMARY|SECONDARY|LOGON|LOGOUT|Logout|Logon|"
    r"Sending LOGON|Received LOGON|Sending LOGOUT|Received LOGOUT|"
    r"Heartbeat|TestRequest|Test Request|Resend|ResendRequest|SequenceReset|Sequence Reset|"
    r"GapFill|MsgSeqNum|MsgType|toAdmin|fromAdmin|onLogon|onLogout|onCreate|"
    r"NOT Attempting|Primary Connection|SessionQualifier|Session created|"
    r"logged on|Logged out|Initiator|Acceptor|QuickFIX|FIX\.|JPMS|FNRA|admin|"
    r"Reject|Sequence Reset",
    re.IGNORECASE,
)

DEFAULT_QUICKFIXJ_SPEC_PATH = Path("docs/quickfixj_gateway.md")
DEFAULT_QUICKFIXJ_DEVELOPER_SPEC_PATH = Path("docs/quickfixj_developer.md")
_QUICKFIXJ_TUTORIALS_URL = "https://quickfixj.org/docs/tutorials"
_QUICKFIXJ_DEVELOPER_DOCS_URL = "https://quickfixj.org/docs/developer-docs"
_ADMIN_MSGTYPE_CODES = frozenset("A501234")
_MAX_SPEC_CHARS = 28_000
_MAX_LLM_LOG_CHARS = 120_000
_MAX_LLM_LOG_CHARS_PER_FILE = 55_000
_MAX_LLM_FIX_ENGINE_CHARS_PER_FILE = 18_000
_MAX_SEQUENCE_REPORT_CHARS = 45_000
_MAX_WIRE_SEQUENCE_REPORT_CHARS = 40_000
_MAX_FIX_FILES = 32
_MAX_LOG_DIR_FILES = 48
_MAX_FIX_FILE_TAIL_LINES = 12_000
_MAX_FIX_PARALLEL_WORKERS = 10

# trace-gateway: PRIMARY-[JPMS|CA] --> Sending LOGON message
_FIX_ARROW_MSG_RE = re.compile(
    r"(?P<qual>PRIMARY|SECONDARY)[^\n]*?"
    r"(?:\[JPMS\|(?P<product>CA|TS|SP)\])[^\n]*?"
    r"-->\s*(?P<direction>Sending|Received)\s+(?P<message>.+?)\s*$",
    re.IGNORECASE,
)
# Broader: Sending/Received + message name (service log or alternate formatting)
_FIX_DIRECTION_MSG_RE = re.compile(
    r"(?P<direction>Sending|Received)\s+"
    r"(?P<message>LOGON(?:\s+message)?|LOGOUT(?:\s+message)?|Heartbeat|"
    r"Test\s*Request|Resend(?:\s*Request)?|Sequence\s*Reset|Reject|Gap\s*Fill)",
    re.IGNORECASE,
)
_TIMESTAMP_PREFIX_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[T\s]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?)"
)
_QFJ_TIMESTAMP_RE = re.compile(
    r"(\d{8}-\d{2}:\d{2}:\d{2}(?:\.\d+)?)"
)
# QuickFIX/J file log: 8=FIX.4.4|35=A|34=1|49=...|56=...
_FIX_WIRE_BODY_RE = re.compile(r"8=FIX[^\n]*", re.IGNORECASE)
_FIX_TAG_RE = re.compile(r"(?:\x01|\|)(\d+)=([^|\x01\n]*)")
_FIX_WIRE_FILTER_RE = re.compile(
    r"8=FIX|35=|\|35=|\x0135=|MsgSeqNum|\b34=|\b49=|\b56=|"
    r"Logon|Logout|Heartbeat|Resend|SequenceReset|"
    r"PRIMARY|SECONDARY|session|Session",
    re.IGNORECASE,
)

RunLinuxCommand = Callable[..., Tuple[str, str, int]]
SanitizeFn = Callable[[str], str]

try:
    from llm_commission_validation import call_ollama, OLLAMA_BASE_URL, MODEL_STAGE1

    HAS_OLLAMA = True
except ImportError:
    HAS_OLLAMA = False
    OLLAMA_BASE_URL = "http://localhost:11434"
    MODEL_STAGE1 = "llama3.1:8b"

try:
    from trace_stress_logging import (
        StressAnalysisLogPaths,
        resolve_stress_analysis_log_paths,
        safe_stars_id_for_log_filename,
        write_stress_analysis_log,
    )

    HAS_STRESS_ANALYSIS_LOGS = True
except ImportError:
    HAS_STRESS_ANALYSIS_LOGS = False
    StressAnalysisLogPaths = None  # type: ignore[misc, assignment]


def fetch_remote_gateway_log(
    run_linux_command: RunLinuxCommand,
    linux_credentials: Dict[str, Any],
    log_file: str,
    *,
    tail_lines: int = 100000,
    timeout: int = 120,
) -> str:
    """Read gateway log from remote host via SSH (tail for large files)."""
    command = f"tail -n {int(tail_lines)} {log_file}"
    stdout, stderr, exit_code = run_linux_command(
        linux_credentials, command, timeout=timeout
    )
    if exit_code != 0:
        raise RuntimeError(
            f"Failed to read log {log_file} (exit_code={exit_code}): {stderr[:500]}"
        )
    return stdout


def _line_ignored_for_forbidden_scan(line: str, ignore_res: Tuple[re.Pattern[str], ...]) -> bool:
    return any(r.search(line) for r in ignore_res)


def _keyword_matches_forbidden_line(line: str, keyword: str) -> bool:
    """
    Match forbidden keywords with context to avoid false positives.

    e.g. javax.naming.InitialContext @ DEBUG is normal JMS, not javax.*Exception.
    """
    if not keyword:
        return False
    lower = line.lower()
    kw = keyword.lower()
    if kw == "javax.":
        if _JAVAX_EXCEPTION_RE.search(line):
            return True
        return "exception" in lower and "javax." in lower
    if kw == "java.lang.":
        if _JAVA_LANG_EXCEPTION_RE.search(line):
            return True
        return "exception" in lower and "java.lang." in lower
    if kw == "exception":
        # Avoid matching class names like InitialContext when another rule already skipped
        if re.search(r"\b(?:InitialContext|NamingContext)\b", line, re.IGNORECASE):
            return False
    return kw in lower


def find_forbidden_log_hits(
    log_text: str,
    *,
    forbidden_keywords: Optional[List[str]] = None,
    ignore_line_patterns: Optional[List[str]] = None,
    max_report: int = 25,
) -> List[Dict[str, Any]]:
    """
    Scan log lines for forbidden error/exception/email-failure keywords.
    Returns list of hits: {line_no, keyword, excerpt}.
    """
    keywords = list(forbidden_keywords or DEFAULT_FORBIDDEN_KEYWORDS)
    ignore_res: Tuple[re.Pattern[str], ...] = _DEFAULT_IGNORE_LINE_RES
    if ignore_line_patterns:
        ignore_res = ignore_res + tuple(
            re.compile(p, re.IGNORECASE) for p in ignore_line_patterns
        )

    hits: List[Dict[str, Any]] = []
    if not log_text:
        return hits

    for line_no, line in enumerate(log_text.splitlines(), start=1):
        if not line.strip():
            continue
        if _line_ignored_for_forbidden_scan(line, ignore_res):
            continue
        for kw in keywords:
            if _keyword_matches_forbidden_line(line, kw):
                hits.append(
                    {
                        "line_no": line_no,
                        "keyword": kw,
                        "excerpt": line.strip()[:300],
                    }
                )
                break
        if len(hits) >= max_report:
            break
    return hits


def patterns_missing_from_log(log_text: str, patterns: List[str]) -> List[str]:
    """Return patterns not found as substrings in log_text."""
    if not log_text:
        return list(patterns)
    return [p for p in patterns if p and p not in log_text]


def verify_gateway_logon_patterns(
    log_text: str,
    sending_patterns: List[str],
    received_patterns: List[str],
) -> Tuple[List[str], List[str]]:
    """Check Sending/Received LOGON lines; returns (missing_sending, missing_received)."""
    return (
        patterns_missing_from_log(log_text, sending_patterns),
        patterns_missing_from_log(log_text, received_patterns),
    )


def _normalize_line_patterns(raw: Any) -> List[Tuple[str, List[str]]]:
    """Normalize JSON line_patterns to (label, parts) pairs."""
    if not raw:
        return []
    if not isinstance(raw, list):
        raw = [raw]
    out: List[Tuple[str, List[str]]] = []
    for item in raw:
        if isinstance(item, dict):
            parts = item.get("parts") or item.get("must_contain") or []
            if not isinstance(parts, list):
                parts = [parts]
            parts = [str(p).strip() for p in parts if str(p).strip()]
            if not parts:
                continue
            label = str(item.get("label") or " + ".join(parts)).strip()
            out.append((label, parts))
        elif isinstance(item, (list, tuple)):
            parts = [str(p).strip() for p in item if str(p).strip()]
            if parts:
                out.append((" + ".join(parts), parts))
        else:
            s = str(item).strip()
            if s:
                out.append((s, [s]))
    return out


def line_patterns_missing_from_log(
    log_text: str, line_patterns: List[Tuple[str, List[str]]]
) -> List[str]:
    """Return labels for patterns where no log line contains all parts (order-free gap allowed)."""
    if not line_patterns:
        return []
    lines = log_text.splitlines() if log_text else []
    missing: List[str] = []
    for label, parts in line_patterns:
        if not parts:
            continue
        if not any(all(part in line for part in parts) for line in lines):
            missing.append(label)
    return missing


def _load_spec_file(path: Path, *, fallback_url: str, fallback_text: str) -> str:
    if not path.is_file():
        return f"(Spec file not found: {path}. See {fallback_url})\n{fallback_text}"
    text = path.read_text(encoding="utf-8", errors="replace").strip()
    if len(text) > _MAX_SPEC_CHARS:
        text = text[:_MAX_SPEC_CHARS] + f"\n\n... (spec truncated at {_MAX_SPEC_CHARS} chars)"
    return text


def load_quickfixj_spec(spec_path: Optional[Path] = None) -> str:
    """Load gateway log analysis spec (for DeepSeek)."""
    path = Path(spec_path) if spec_path else DEFAULT_QUICKFIXJ_SPEC_PATH
    return _load_spec_file(
        path,
        fallback_url=_QUICKFIXJ_TUTORIALS_URL,
        fallback_text=(
            "QuickFIX/J: Initiator dials out; Acceptor listens. "
            "Admin: Logon(A), Logout(5), Heartbeat(0), Resend(2), SequenceReset(4)."
        ),
    )


def load_quickfixj_developer_spec(spec_path: Optional[Path] = None) -> str:
    """Load developer-docs spec for Python protocol validation."""
    path = Path(spec_path) if spec_path else DEFAULT_QUICKFIXJ_DEVELOPER_SPEC_PATH
    return _load_spec_file(
        path,
        fallback_url=_QUICKFIXJ_DEVELOPER_DOCS_URL,
        fallback_text=(
            "Application: onCreate, toAdmin, fromAdmin, onLogon, toApp, fromApp, onLogout. "
            "Initiator order: Sending Logon(A) -> Received Logon(A) -> Heartbeat/App."
        ),
    )


def load_quickfixj_specs_for_deepseek(
    gateway_spec_path: Optional[Path] = None,
    developer_spec_path: Optional[Path] = None,
) -> str:
    """Gateway + developer docs for DeepSeek (Python analysis is separate)."""
    return (
        f"=== Gateway log spec ===\n{load_quickfixj_spec(gateway_spec_path)}\n\n"
        f"=== Developer docs spec ({_QUICKFIXJ_DEVELOPER_DOCS_URL}) ===\n"
        f"{load_quickfixj_developer_spec(developer_spec_path)}"
    )


def _short_log_name(path: str) -> str:
    p = str(path).replace("\\", "/")
    return p.rsplit("/", 1)[-1] if "/" in p else p


def _categorize_log_path(path: str) -> str:
    """Classify paths under trace_gateway/logs and logs/fix (logs + sessioninfo)."""
    p = str(path).replace("\\", "/").lower()
    if "/logs/fix/sessioninfo" in p:
        return "fix_sessioninfo"
    if "/logs/fix/logs" in p:
        return "fix_engine"
    if "/logs/fix/" in p:
        return "fix_engine"
    base = _short_log_name(path).lower()
    if base == "trace-gateway.log":
        return "gateway"
    if base == "trace-service.log":
        return "service"
    if base.startswith("trace-gateway.log.") or base.startswith("trace-service.log."):
        return "logs_rotated"
    if ".log" in base and "/logs/" in p:
        return "logs_rotated"
    return "other"


def _is_narrative_log_category(cat: str) -> bool:
    return cat in ("gateway", "service", "logs_rotated", "other")


def resolve_logs_root(action: Dict[str, Any]) -> str:
    return str(
        action.get("logs_root")
        or action.get("logs_directory")
        or DEFAULT_LOGS_ROOT
    )


def _sort_log_paths(paths: List[str]) -> List[str]:
    """Primary gateway/service first, then fix/logs, fix/sessioninfo, then other .log files."""

    def sort_key(path: str) -> Tuple[int, str]:
        pl = path.replace("\\", "/").lower()
        if pl.endswith("/trace-gateway.log") or pl.endswith("trace-gateway.log"):
            return (0, path)
        if pl.endswith("/trace-service.log") or pl.endswith("trace-service.log"):
            return (1, path)
        if "/logs/fix/logs" in pl:
            return (2, path)
        if "/logs/fix/sessioninfo" in pl:
            return (3, path)
        if "/logs/fix/" in pl:
            return (4, path)
        if ".log" in pl:
            return (5, path)
        return (6, path)

    return sorted(paths, key=sort_key)


def list_remote_logs_directory(
    run_linux_command: RunLinuxCommand,
    linux_credentials: Dict[str, Any],
    logs_root: str,
    *,
    max_files: int = _MAX_LOG_DIR_FILES,
    timeout: int = 90,
) -> List[str]:
    """
    Discover all log files under trace_gateway/logs (includes fix/logs and fix/sessioninfo).
    """
    quoted = shlex.quote(logs_root.rstrip("/"))
    command = (
        f"find {quoted} -type f ! -empty -size -20M 2>/dev/null | sort -u | "
        f"head -n {int(max_files)}"
    )
    stdout, stderr, exit_code = run_linux_command(
        linux_credentials, command, timeout=timeout
    )
    if exit_code != 0 and not stdout.strip():
        return []
    files = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
    return _sort_log_paths(files[:max_files])


def resolve_all_log_paths_for_analysis(
    action: Dict[str, Any],
    *,
    run_linux_command: Optional[RunLinuxCommand] = None,
    linux_credentials: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """
    Paths for Python/LLM analysis: full logs/ tree when enabled, else explicit log_files only.
    """
    explicit = resolve_llm_log_files(action)
    include_all = action.get(
        "include_all_logs_directory",
        action.get("scan_all_logs_directory", True),
    )
    if not include_all:
        return explicit

    if run_linux_command and linux_credentials:
        root = resolve_logs_root(action)
        discovered = list_remote_logs_directory(
            run_linux_command,
            linux_credentials,
            root,
            max_files=int(action.get("max_log_dir_files", _MAX_LOG_DIR_FILES)),
            timeout=int(action.get("discover_timeout", 90)),
        )
        seen: set[str] = set()
        merged: List[str] = []
        for path in _sort_log_paths(list(explicit) + discovered):
            if path not in seen:
                seen.add(path)
                merged.append(path)
        return merged

    return explicit


def _msgtype_label(tag: str) -> str:
    t = (tag or "").strip().upper()
    mapping = {
        "A": "A (Logon)",
        "5": "5 (Logout)",
        "0": "0 (Heartbeat)",
        "1": "1 (TestRequest)",
        "2": "2 (ResendRequest)",
        "3": "3 (Reject)",
        "4": "4 (SequenceReset)",
    }
    return mapping.get(t, f"{t} (App/other)")


def _parse_fix_tags(fix_body: str) -> Dict[str, str]:
    tags: Dict[str, str] = {}
    for m in _FIX_TAG_RE.finditer(fix_body):
        tags[m.group(1)] = m.group(2)
    return tags


def _infer_wire_direction(line: str) -> str:
    if re.search(r"(?:^|\s)<-\s", line) or line.strip().startswith("<-"):
        return "Received"
    if re.search(r"(?:^|\s)->\s", line) or line.strip().startswith("->"):
        return "Sending"
    low = line.lower()
    if any(k in low for k in ("inbound", "incoming", "received")):
        return "Received"
    if any(k in low for k in ("outbound", "outgoing", "sending")):
        return "Sending"
    if line.strip().startswith("<"):
        return "Received"
    if line.strip().startswith(">"):
        return "Sending"
    return ""


def _infer_session_from_path(path: str) -> Tuple[str, str]:
    """Guess PRIMARY/SECONDARY and CA/TS/SP from QuickFIX log filename."""
    name = _short_log_name(path).upper()
    qual = "PRIMARY" if "PRIMARY" in name else ("SECONDARY" if "SECONDARY" in name else "")
    product = ""
    for prod in ("CA", "TS", "SP"):
        if prod in name:
            product = prod
            break
    return qual, product


def _msgtype_from_message_phrase(message: str) -> str:
    m = (message or "").upper()
    if "LOGON" in m:
        return "A (Logon)"
    if "LOGOUT" in m:
        return "5 (Logout)"
    if "HEARTBEAT" in m:
        return "0 (Heartbeat)"
    if "TEST" in m and "REQUEST" in m:
        return "1 (TestRequest)"
    if "RESEND" in m:
        return "2 (ResendRequest)"
    if "SEQUENCE" in m and "RESET" in m:
        return "4 (SequenceReset)"
    if "REJECT" in m:
        return "3 (Reject)"
    if "GAP" in m:
        return "4 (GapFill/SequenceReset)"
    return message.strip()[:40] if message else "?"


def extract_fix_events_from_log(
    log_text: str,
    *,
    source: str,
) -> List[Dict[str, Any]]:
    """Parse chronological Sending/Received FIX admin lines from one log file."""
    events: List[Dict[str, Any]] = []
    if not log_text:
        return events
    seq = 0
    for line_no, line in enumerate(log_text.splitlines(), start=1):
        if not line.strip():
            continue
        ts_m = _TIMESTAMP_PREFIX_RE.search(line.strip())
        timestamp = ts_m.group(1) if ts_m else ""

        arrow = _FIX_ARROW_MSG_RE.search(line)
        if arrow:
            seq += 1
            events.append(
                {
                    "seq": seq,
                    "line_no": line_no,
                    "source": source,
                    "timestamp": timestamp,
                    "qualifier": arrow.group("qual").upper(),
                    "product": (arrow.group("product") or "").upper(),
                    "direction": arrow.group("direction").capitalize(),
                    "message": arrow.group("message").strip(),
                    "msgtype": _msgtype_from_message_phrase(arrow.group("message")),
                    "excerpt": line.strip()[:280],
                }
            )
            continue

        for m in _FIX_DIRECTION_MSG_RE.finditer(line):
            qual = "PRIMARY" if "PRIMARY" in line.upper() else (
                "SECONDARY" if "SECONDARY" in line.upper() else ""
            )
            product = ""
            for prod in ("CA", "TS", "SP"):
                if prod in line.upper() and ("JPMS" in line.upper() or f"|{prod}" in line):
                    product = prod
                    break
            seq += 1
            events.append(
                {
                    "seq": seq,
                    "line_no": line_no,
                    "source": source,
                    "timestamp": timestamp,
                    "qualifier": qual,
                    "product": product,
                    "direction": m.group("direction").capitalize(),
                    "message": m.group("message").strip(),
                    "msgtype": _msgtype_from_message_phrase(m.group("message")),
                    "excerpt": line.strip()[:280],
                }
            )
    return events


def extract_wire_fix_events_from_log(
    log_text: str,
    *,
    source: str,
    file_path: str = "",
) -> List[Dict[str, Any]]:
    """Parse QuickFIX/J engine file logs (8=FIX.4.4|35=... wire format)."""
    events: List[Dict[str, Any]] = []
    if not log_text or not _is_probably_text(log_text):
        return events
    path_qual, path_prod = _infer_session_from_path(file_path or source)
    seq = 0
    for line_no, line in enumerate(log_text.splitlines(), start=1):
        wire_m = _FIX_WIRE_BODY_RE.search(line)
        if not wire_m:
            continue
        body = wire_m.group(0)
        tags = _parse_fix_tags(body)
        msg_tag = tags.get("35", "")
        if not msg_tag:
            continue
        ts_m = _QFJ_TIMESTAMP_RE.search(line) or _TIMESTAMP_PREFIX_RE.search(line.strip())
        direction = _infer_wire_direction(line) or ""
        qual = path_qual
        product = path_prod
        sender = tags.get("49", "")
        target = tags.get("56", "")
        combined = f"{sender}|{target}".upper()
        if not qual:
            qual = "PRIMARY" if "PRIMARY" in combined else (
                "SECONDARY" if "SECONDARY" in combined else ""
            )
        if not product:
            for prod in ("CA", "TS", "SP"):
                if prod in combined:
                    product = prod
                    break
        seq += 1
        wire_ev: Dict[str, Any] = {
                "seq": seq,
                "line_no": line_no,
                "source": source,
                "file_path": file_path,
                "timestamp": ts_m.group(1) if ts_m else "",
                "qualifier": qual,
                "product": product,
                "direction": direction,
                "msgtype": _msgtype_label(msg_tag),
                "msg_seq": tags.get("34", ""),
                "sender": sender,
                "target": target,
                "message": f"35={msg_tag}",
                "excerpt": line.strip()[:220],
            }
        if not wire_ev.get("direction"):
            wire_ev["direction"] = _resolve_event_direction(wire_ev)
        events.append(wire_ev)
    return events


def _is_probably_text(text: str) -> bool:
    if not text:
        return False
    sample = text[:4000]
    if "\x00" in sample:
        return False
    if len(sample) > 50 and sum(1 for c in sample if c.isprintable() or c in "\n\r\t") < len(
        sample
    ) * 0.7:
        return False
    return True


def list_remote_fix_log_files(
    run_linux_command: RunLinuxCommand,
    linux_credentials: Dict[str, Any],
    fix_root: str,
    *,
    subdirs: Tuple[str, ...] = DEFAULT_FIX_LOG_SUBDIRS,
    max_files: int = _MAX_FIX_FILES,
    timeout: int = 60,
) -> List[str]:
    """Discover non-empty files under logs/fix/logs and logs/fix/sessioninfo via SSH."""
    quoted_root = shlex.quote(fix_root.rstrip("/"))
    search_paths = " ".join(
        shlex.quote(f"{quoted_root}/{s}") for s in subdirs
    )
    command = (
        f"find {search_paths} -type f ! -empty -size -20M 2>/dev/null | sort -u | head -n {int(max_files)}"
    )
    stdout, stderr, exit_code = run_linux_command(
        linux_credentials, command, timeout=timeout
    )
    if exit_code != 0 and not stdout.strip():
        return []
    files = [ln.strip() for ln in stdout.splitlines() if ln.strip()]
    return files[:max_files]


def _fetch_one_log_file(
    run_linux_command: RunLinuxCommand,
    linux_credentials: Dict[str, Any],
    log_file: str,
    *,
    tail_lines: int,
    timeout: int,
) -> Tuple[str, str]:
    try:
        body = fetch_remote_gateway_log(
            run_linux_command,
            linux_credentials,
            log_file,
            tail_lines=tail_lines,
            timeout=timeout,
        )
        return log_file, body
    except Exception as exc:
        return log_file, f"(read failed: {exc})"


def load_log_files_parallel(
    paths: List[str],
    *,
    run_linux_command: RunLinuxCommand,
    linux_credentials: Dict[str, Any],
    tail_lines: int,
    timeout_read: int,
    cached: Optional[Dict[str, str]] = None,
    log_prefix: str = "",
    step_id: str = "",
    logger: Optional[logging.Logger] = None,
    sanitize_for_logging: Optional[SanitizeFn] = None,
) -> Dict[str, str]:
    """Parallel SSH read of many log files (logs/, fix/logs, fix/sessioninfo)."""
    cached = dict(cached or {})
    texts: Dict[str, str] = {p: cached[p] for p in paths if cached.get(p)}
    to_fetch = [p for p in paths if p not in texts]
    if not to_fetch:
        return texts

    if log_prefix and step_id:
        print(
            f"{log_prefix} Step {step_id}: Loading {len(to_fetch)} log file(s) "
            f"from trace_gateway/logs (parallel)..."
        )

    workers = min(_MAX_FIX_PARALLEL_WORKERS, max(1, len(to_fetch)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(
                _fetch_one_log_file,
                run_linux_command,
                linux_credentials,
                path,
                tail_lines=tail_lines,
                timeout=timeout_read,
            ): path
            for path in to_fetch
        }
        for fut in as_completed(futures):
            path, body = fut.result()
            cat = _categorize_log_path(path)
            max_chars = (
                _MAX_LLM_FIX_ENGINE_CHARS_PER_FILE
                if cat in ("fix_engine", "fix_sessioninfo")
                else _MAX_LLM_LOG_CHARS_PER_FILE
            )
            if _is_probably_text(body):
                if len(body) > max_chars:
                    body = body[-max_chars:]
                    body = f"(tail truncated to {max_chars} chars)\n" + body
                texts[path] = body
            else:
                texts[path] = f"(skipped: non-text or binary, {len(body)} bytes)"
            if logger and sanitize_for_logging:
                logger.info(
                    sanitize_for_logging(
                        f"{log_prefix} Step {step_id}: loaded [{cat}] "
                        f"{_short_log_name(path)} ({len(texts[path])} chars)"
                    )
                )
    return texts


def load_all_logs_for_llm(
    action: Dict[str, Any],
    *,
    run_linux_command: RunLinuxCommand,
    linux_credentials: Optional[Dict[str, Any]],
    run_state: Optional[Dict[str, Any]],
    tail_lines: int,
    timeout_read: int,
    log_prefix: str,
    step_id: str,
    logger: logging.Logger,
    sanitize_for_logging: SanitizeFn,
) -> Dict[str, str]:
    """Load entire trace_gateway/logs tree (gateway, service, fix/logs, fix/sessioninfo)."""
    if not linux_credentials:
        cached = dict((run_state or {}).get("gateway_log_texts") or {})
        paths = resolve_all_log_paths_for_analysis(action)
        return {p: cached[p] for p in paths if cached.get(p)}

    paths = resolve_all_log_paths_for_analysis(
        action,
        run_linux_command=run_linux_command,
        linux_credentials=linux_credentials,
    )
    cached = dict((run_state or {}).get("gateway_log_texts") or {})
    tail = int(action.get("fix_tail_lines", action.get("tail_lines", tail_lines)))
    texts = load_log_files_parallel(
        paths,
        run_linux_command=run_linux_command,
        linux_credentials=linux_credentials,
        tail_lines=tail,
        timeout_read=timeout_read,
        cached=cached,
        log_prefix=log_prefix,
        step_id=step_id,
        logger=logger,
        sanitize_for_logging=sanitize_for_logging,
    )

    by_cat: Dict[str, int] = {}
    for path in texts:
        by_cat[_categorize_log_path(path)] = by_cat.get(_categorize_log_path(path), 0) + 1

    fix_paths = [
        p for p in texts if _categorize_log_path(p) in ("fix_engine", "fix_sessioninfo")
    ]
    print(
        f"{log_prefix} Step {step_id}: Python loaded {len(texts)} file(s) under "
        f"{resolve_logs_root(action)} — "
        + ", ".join(f"{k}={v}" for k, v in sorted(by_cat.items()))
    )

    if run_state is not None:
        run_state["gateway_log_texts"] = {**cached, **texts}
        run_state["all_logs_paths"] = paths
        run_state["fix_engine_log_paths"] = fix_paths
        run_state["fix_engine_log_texts"] = {p: texts[p] for p in fix_paths}
        gw = DEFAULT_GATEWAY_LOG
        for p in paths:
            if _categorize_log_path(p) == "gateway":
                gw = p
                break
        run_state["last_gateway_log_text"] = texts.get(gw, "")
        run_state["last_gateway_log_file"] = gw

    return texts


def build_fix_engine_wire_report(
    log_texts: Dict[str, str],
    *,
    max_chars: int = _MAX_WIRE_SEQUENCE_REPORT_CHARS,
) -> str:
    """Timeline from QuickFIX/J logs/fix wire messages (35=, 34=) per session file."""
    engine_paths = [
        p for p in log_texts if _categorize_log_path(p) in ("fix_engine", "fix_sessioninfo")
    ]
    lines: List[str] = [
        "Python QuickFIX/J engine wire sequence (logs/fix — parallel read):",
        "Format: # | file | line | time | dir | session | prod | SeqNo(34) | MsgType(35) | 49->56",
        "",
    ]
    if not engine_paths:
        lines.append("  (no logs/fix files available — engine-level wire analysis skipped)")
        return "\n".join(lines)

    global_n = 0
    per_file_events: Dict[str, List[Dict[str, Any]]] = {}
    for path in sorted(engine_paths):
        name = _short_log_name(path)
        cat = _categorize_log_path(path)
        evs = extract_wire_fix_events_from_log(
            log_texts[path], source=name, file_path=path
        )
        if not evs and cat == "fix_sessioninfo":
            # sessioninfo may be metadata only — show last few non-empty lines
            body = log_texts.get(path) or ""
            snippet = "\n".join(ln for ln in body.splitlines()[-15:] if ln.strip())
            if snippet:
                lines.append(f"--- {name} (sessioninfo metadata, no wire 35= tags) ---")
                for sl in snippet.splitlines()[:12]:
                    lines.append(f"    | {sl[:200]}")
                lines.append("")
            continue
        per_file_events[path] = evs
        if not evs:
            continue
        evs_sorted = sorted(evs, key=_event_sort_key)
        lines.append(
            f"--- {name} [{cat}] ({len(evs)} wire events, time-ordered) ---"
        )
        for ev in evs_sorted:
            global_n += 1
            lines.append(
                f"  {global_n:4d} | {name:22s} | L{ev['line_no']:5d} | "
                f"{ev['timestamp'] or '-':20s} | {ev['direction']:8s} | "
                f"{(ev['qualifier'] or '?'):9s} | {(ev['product'] or '-'):2s} | "
                f"seq={ev['msg_seq'] or '?':>4s} | {ev['msgtype']:18s} | "
                f"{ev['sender']}->{ev['target']}"
            )
        lines.append("")

    lines.append("--- Wire-level session summary (MsgSeqNum progression) ---")
    for path, evs in per_file_events.items():
        if not evs:
            continue
        seqs = [e["msg_seq"] for e in evs if e.get("msg_seq")]
        types = [e["msgtype"].split()[0] for e in evs[:20]]
        lines.append(
            f"  {_short_log_name(path)}: events={len(evs)} "
            f"seq_range={seqs[0] if seqs else '?'}-{seqs[-1] if seqs else '?'} "
            f"flow={' -> '.join(types)}"
        )

    report = "\n".join(lines)
    if len(report) > max_chars:
        report = report[:max_chars] + f"\n... (wire report truncated at {max_chars} chars)"
    return report


def build_correlation_hints(
    narrative_texts: Dict[str, str],
    all_texts: Dict[str, str],
) -> str:
    """Hints linking trace-gateway narrative lines to logs/fix wire events."""
    narr_events: List[Dict[str, Any]] = []
    wire_events: List[Dict[str, Any]] = []
    for path, body in narrative_texts.items():
        narr_events.extend(
            extract_fix_events_from_log(body, source=_short_log_name(path))
        )
    for path, body in all_texts.items():
        if _categorize_log_path(path) == "fix_engine":
            wire_events.extend(
                extract_wire_fix_events_from_log(
                    body, source=_short_log_name(path), file_path=path
                )
            )

    lines = [
        "Tri-source correlation hints (gateway/service narrative <-> logs/fix wire):",
        "",
    ]
    if not wire_events:
        lines.append("  No wire events in logs/fix — correlate using gateway/service only.")
        return "\n".join(lines)

    for qual in ("PRIMARY", "SECONDARY"):
        for prod in ("CA", "TS", "SP"):
            n_sub = [e for e in narr_events if e.get("qualifier") == qual and e.get("product") == prod]
            w_sub = [e for e in wire_events if e.get("qualifier") == qual and e.get("product") == prod]
            if not n_sub and not w_sub:
                continue
            n_logon = sum(1 for e in n_sub if "Logon" in e.get("msgtype", ""))
            w_logon = sum(1 for e in w_sub if "Logon" in e.get("msgtype", ""))
            lines.append(
                f"  {qual}-{prod}: narrative_events={len(n_sub)} (logon={n_logon}) | "
                f"wire_events={len(w_sub)} (35=A count={w_logon}) | "
                f"{'ALIGNED' if n_logon and w_logon else 'CHECK' if n_sub or w_sub else '—'}"
            )
    return "\n".join(lines)


def _msgtype_code_from_event(ev: Dict[str, Any]) -> str:
    mt = str(ev.get("msgtype", ""))
    m = re.match(r"^([A-Za-z0-9])", mt)
    if m:
        return m.group(1).upper()
    msg = str(ev.get("message", "")).upper()
    if "LOGON" in msg:
        return "A"
    if "LOGOUT" in msg:
        return "5"
    if "HEARTBEAT" in msg:
        return "0"
    if "TEST" in msg and "REQUEST" in msg:
        return "1"
    if "RESEND" in msg:
        return "2"
    if "REJECT" in msg:
        return "3"
    if "SEQUENCE" in msg and "RESET" in msg:
        return "4"
    return "APP"


# TRACE gateway initiator CompID (49= on outbound Logon in PRIMARY wire logs).
_INITIATOR_SENDER_HINTS: Tuple[str, ...] = ("JPMS",)


def _resolve_event_direction(ev: Dict[str, Any]) -> str:
    """Sending/Received from log text, or 49/56 on wire (JPMS = initiator)."""
    d = (ev.get("direction") or "").strip()
    if d in ("Sending", "Received"):
        return d
    sender = (ev.get("sender") or "").upper()
    target = (ev.get("target") or "").upper()
    if sender and target:
        if any(h in sender for h in _INITIATOR_SENDER_HINTS):
            return "Sending"
        if any(h in target for h in _INITIATOR_SENDER_HINTS):
            return "Received"
    return "Sending"


def _event_sort_key(ev: Dict[str, Any]) -> Tuple[str, int, int, int]:
    """Chronological order: timestamp, then narrative before wire, then line_no."""
    ts = str(ev.get("timestamp") or "")
    src = str(ev.get("source") or "").lower()
    if "trace-gateway" in src or "trace-service" in src:
        src_prio = 0
    elif ".messages." in src or ".event." in src:
        src_prio = 1
    else:
        src_prio = 2
    return (ts, src_prio, int(ev.get("line_no") or 0), int(ev.get("seq") or 0))


def _is_new_fix_session_boundary(state: str, ev: Dict[str, Any]) -> bool:
    """
    New TCP/session cycle after teardown: Logon with MsgSeqNum(34)=1 or narrative Sending LOGON.
    """
    if state not in ("TEARDOWN", "LOGGED_ON", "GAP_RECOVERY", "AWAIT_RECV_LOGON"):
        return False
    code = _msgtype_code_from_event(ev)
    msg_seq = str(ev.get("msg_seq") or "").strip()
    if code == "A" and msg_seq == "1":
        return True
    msg = str(ev.get("message", "")).upper()
    if code == "A" and "LOGON" in msg and _resolve_event_direction(ev) == "Sending":
        return True
    return False


# (state, direction, msgtype_code) -> next_state — from quickfixj_developer.md
_PROTOCOL_TRANSITIONS: Dict[Tuple[str, str, str], str] = {
    ("INIT", "Sending", "A"): "AWAIT_RECV_LOGON",
    ("INIT", "Sending", "5"): "TEARDOWN",
    ("INIT", "Received", "3"): "INIT",
    ("INIT", "Received", "5"): "TEARDOWN",
    ("AWAIT_RECV_LOGON", "Received", "A"): "LOGGED_ON",
    ("AWAIT_RECV_LOGON", "Received", "3"): "TEARDOWN",
    ("AWAIT_RECV_LOGON", "Sending", "5"): "TEARDOWN",
    ("LOGGED_ON", "Sending", "0"): "LOGGED_ON",
    ("LOGGED_ON", "Received", "0"): "LOGGED_ON",
    ("LOGGED_ON", "Sending", "1"): "LOGGED_ON",
    ("LOGGED_ON", "Received", "1"): "LOGGED_ON",
    ("LOGGED_ON", "Sending", "2"): "GAP_RECOVERY",
    ("LOGGED_ON", "Received", "2"): "GAP_RECOVERY",
    ("LOGGED_ON", "Sending", "4"): "LOGGED_ON",
    ("LOGGED_ON", "Received", "4"): "LOGGED_ON",
    ("LOGGED_ON", "Sending", "3"): "LOGGED_ON",
    ("LOGGED_ON", "Received", "3"): "LOGGED_ON",
    ("LOGGED_ON", "Sending", "5"): "TEARDOWN",
    ("LOGGED_ON", "Received", "5"): "TEARDOWN",
    ("GAP_RECOVERY", "Sending", "2"): "GAP_RECOVERY",
    ("GAP_RECOVERY", "Received", "2"): "GAP_RECOVERY",
    ("GAP_RECOVERY", "Sending", "4"): "LOGGED_ON",
    ("GAP_RECOVERY", "Received", "4"): "LOGGED_ON",
    ("GAP_RECOVERY", "Sending", "0"): "GAP_RECOVERY",
    ("GAP_RECOVERY", "Received", "0"): "GAP_RECOVERY",
    ("GAP_RECOVERY", "Received", "A"): "LOGGED_ON",
    ("GAP_RECOVERY", "Sending", "A"): "AWAIT_RECV_LOGON",
    ("AWAIT_RECV_LOGON", "Received", "5"): "TEARDOWN",
    ("TEARDOWN", "Sending", "5"): "TEARDOWN",
    ("TEARDOWN", "Received", "5"): "TEARDOWN",
    ("TEARDOWN", "Sending", "A"): "AWAIT_RECV_LOGON",
}


def _allowed_events_for_state(state: str) -> List[str]:
    return sorted(
        {
            f"{d} MsgType {c}"
            for (s, d, c) in _PROTOCOL_TRANSITIONS
            if s == state
        }
    )


def _collect_events_by_session(log_texts: Dict[str, str]) -> Dict[str, List[Dict[str, Any]]]:
    """Merge narrative + wire + rotated logs grouped by PRIMARY-CA style session key."""
    by_session: Dict[str, List[Dict[str, Any]]] = {}
    for path, body in log_texts.items():
        cat = _categorize_log_path(path)
        if cat == "fix_engine":
            evs = extract_wire_fix_events_from_log(
                body, source=_short_log_name(path), file_path=path
            )
        elif cat == "fix_sessioninfo":
            continue
        elif _is_narrative_log_category(cat):
            evs = extract_fix_events_from_log(body, source=_short_log_name(path))
        else:
            evs = extract_fix_events_from_log(body, source=_short_log_name(path))
            if not evs:
                evs = extract_wire_fix_events_from_log(
                    body, source=_short_log_name(path), file_path=path
                )
        if not evs:
            continue
        for ev in evs:
            qual = ev.get("qualifier") or "?"
            prod = ev.get("product") or "-"
            key = f"{qual}-{prod}" if prod != "-" else f"{qual}-{_short_log_name(path)}"
            by_session.setdefault(key, []).append(ev)
    for key in by_session:
        by_session[key].sort(key=_event_sort_key)
    return by_session


def validate_protocol_per_developer_docs(
    log_texts: Dict[str, str],
    *,
    require_logged_on: bool = True,
) -> Tuple[str, bool, List[str]]:
    """
    Validate each message against expected next state (quickfixj_developer.md).
    Returns (report_text, passed, violation_messages).
    """
    sessions = _collect_events_by_session(log_texts)
    lines: List[str] = [
        "Python protocol validation (QuickFIX/J developer docs state machine):",
        f"Reference: {_QUICKFIXJ_DEVELOPER_DOCS_URL}",
        "",
    ]
    violations: List[str] = []
    if not sessions:
        lines.append("  (no FIX admin events parsed — cannot validate protocol)")
        return "\n".join(lines), True, []

    for session_key in sorted(sessions.keys()):
        events = sessions[session_key]
        lines.append(f"--- Session {session_key} ({len(events)} events) ---")
        state = "INIT"
        ever_logged_on = False
        for idx, ev in enumerate(events, start=1):
            if _is_new_fix_session_boundary(state, ev):
                lines.append(
                    f"  step {idx}: CYCLE - new session (MsgSeq 1 / Sending Logon) "
                    f"-> INIT before evaluating event "
                    f"L{ev.get('line_no')} [{ev.get('source')}]"
                )
                state = "INIT"

            direction = _resolve_event_direction(ev)
            code = _msgtype_code_from_event(ev)
            if code not in _ADMIN_MSGTYPE_CODES:
                if state != "LOGGED_ON":
                    msg = (
                        f"{session_key} step {idx}: App/non-admin MsgType {code} "
                        f"before onLogon (state={state})"
                    )
                    violations.append(msg)
                    lines.append(f"  step {idx}: VIOLATION - {msg}")
                    continue
                code = "APP"
                key = (state, direction, "APP")
            else:
                key = (state, direction, code)

            if code == "APP":
                if state == "LOGGED_ON":
                    lines.append(
                        f"  step {idx}: OK - {direction} App (LOGGED_ON) "
                        f"L{ev.get('line_no')} [{ev.get('source')}]"
                    )
                    continue
                key = (state, direction, code)

            next_state = _PROTOCOL_TRANSITIONS.get(key)
            if code == "APP" and state == "LOGGED_ON":
                next_state = "LOGGED_ON"

            if not next_state:
                allowed = _allowed_events_for_state(state)
                msg = (
                    f"{session_key} step {idx}: {direction} MsgType {code} "
                    f"invalid in state={state} (L{ev.get('line_no')} {ev.get('source')})"
                )
                violations.append(msg)
                lines.append(f"  step {idx}: VIOLATION - {msg}")
                lines.append(f"           expected next: {allowed or ['Sending A (Logon)']}")
                if state == "INIT" and direction == "Received" and code == "A":
                    lines.append(
                        "           hint: Initiator must Sending Logon (toAdmin) before Received"
                    )
                continue

            lines.append(
                f"  step {idx}: OK - {state} + {direction} {code} -> {next_state} "
                f"L{ev.get('line_no')} [{ev.get('source')}]"
                + (
                    f" seq={ev.get('msg_seq')}"
                    if ev.get("msg_seq")
                    else ""
                )
            )
            state = next_state
            if state == "LOGGED_ON":
                ever_logged_on = True

        if require_logged_on and session_key.startswith("PRIMARY"):
            if not ever_logged_on:
                msg = (
                    f"{session_key}: never reached LOGGED_ON "
                    f"(final state {state}; PRIMARY success requires onLogon)"
                )
                violations.append(msg)
                lines.append(f"  session end: VIOLATION - {msg}")
            elif state in ("LOGGED_ON", "GAP_RECOVERY"):
                lines.append(f"  session end: OK - final state {state} (logged on)")
            elif state == "TEARDOWN":
                lines.append(
                    f"  session end: OK - final state TEARDOWN after successful LOGGED_ON"
                )
            else:
                msg = f"{session_key}: ended in state {state} (expected LOGGED_ON or TEARDOWN)"
                violations.append(msg)
                lines.append(f"  session end: VIOLATION - {msg}")
        else:
            lines.append(f"  session end: final state {state}")
        lines.append("")

    passed = not violations
    lines.append(
        f"Protocol overall: {'PASS' if passed else 'FAIL'} "
        f"({len(violations)} violation(s))"
    )
    return "\n".join(lines), passed, violations


def build_logs_directory_inventory_report(log_texts: Dict[str, str]) -> str:
    """Inventory of every file Python loaded under trace_gateway/logs."""
    lines = [
        "Python logs directory inventory (trace_gateway/logs + logs/fix):",
        f"Root: {DEFAULT_LOGS_ROOT}",
        "",
    ]
    if not log_texts:
        lines.append("  (no files loaded)")
        return "\n".join(lines)

    by_cat: Dict[str, List[str]] = {}
    for path in sorted(log_texts.keys()):
        cat = _categorize_log_path(path)
        by_cat.setdefault(cat, []).append(path)

    for cat in (
        "gateway",
        "service",
        "logs_rotated",
        "fix_engine",
        "fix_sessioninfo",
        "other",
    ):
        paths = by_cat.get(cat) or []
        if not paths:
            continue
        lines.append(f"  [{cat}] ({len(paths)} file(s)):")
        for path in paths:
            body = log_texts[path]
            status = "empty" if not body else f"{len(body)} chars"
            if body.startswith("(skipped") or body.startswith("(read failed"):
                status = body[:60]
            lines.append(f"    - {_short_log_name(path)} ({status})")
        lines.append("")

    lines.append(
        f"Total: {len(log_texts)} files "
        f"(fix/logs + fix/sessioninfo: "
        f"{len(by_cat.get('fix_engine', [])) + len(by_cat.get('fix_sessioninfo', []))})"
    )
    return "\n".join(lines)


def build_sessioninfo_report(log_texts: Dict[str, str]) -> str:
    """Summarize QuickFIX/J sessioninfo files (per-session store metadata)."""
    paths = sorted(
        p for p in log_texts if _categorize_log_path(p) == "fix_sessioninfo"
    )
    lines = [
        "Python logs/fix/sessioninfo (QuickFIX/J session store files):",
        "",
    ]
    if not paths:
        lines.append("  (no sessioninfo files found)")
        return "\n".join(lines)

    for path in paths:
        body = log_texts.get(path) or ""
        lines.append(f"--- {_short_log_name(path)} ---")
        if not body or body.startswith("("):
            lines.append(f"  {body or '(empty)'}")
            lines.append("")
            continue
        snippet_lines = [ln for ln in body.splitlines() if ln.strip()][-20:]
        for sl in snippet_lines:
            lines.append(f"  | {sl[:240]}")
        lines.append("")
    return "\n".join(lines)


def build_python_analysis_report(
    *,
    logs_inventory: str,
    log_pattern_summary: str,
    narrative_sequence: str,
    wire_sequence: str,
    sessioninfo_report: str,
    correlation: str,
    protocol_validation: str,
) -> str:
    """Single Python-only report (never sent as raw dump to DeepSeek)."""
    sections = [
        ("0. Logs directory inventory (all files under logs/)", logs_inventory),
        ("1. LOGON pattern & log cleanliness", log_pattern_summary),
        ("2. Narrative FIX sequence (gateway + service + rotated .log)", narrative_sequence),
        ("3. QuickFIX/J wire sequence (logs/fix/logs)", wire_sequence),
        ("4. Sessioninfo (logs/fix/sessioninfo)", sessioninfo_report),
        ("5. Tri-source correlation", correlation),
        ("6. Protocol validation vs developer docs", protocol_validation),
    ]
    parts = [PYTHON_ANALYSIS_HEADING, "=" * 72, ""]
    for title, body in sections:
        parts.append(f"### {title}")
        parts.append(body or "(empty)")
        parts.append("")
    parts.append("=" * 72)
    return "\n".join(parts)


def _python_verdict_summary_for_deepseek(
    *,
    log_pattern_summary: str,
    protocol_passed: bool,
    protocol_violation_count: int,
) -> str:
    """Brief pointer for DeepSeek — full detail is in Python Analysis block only."""
    first_line = (log_pattern_summary or "").splitlines()[0] if log_pattern_summary else ""
    return (
        "Python Analysis was run separately (see console/log block 'Python Analysis'). "
        "Do NOT repeat Python tables. Use this verdict only for alignment:\n"
        f"  - {first_line}\n"
        f"  - Protocol validation (developer docs): "
        f"{'PASS' if protocol_passed else 'FAIL'} "
        f"({protocol_violation_count} violation(s))\n"
        "Provide your own independent DeepSeek assessment from raw log excerpts below."
    )


def resolve_analysis_log_paths(
    testcase_id: str,
    action: Optional[Dict[str, Any]] = None,
    run_state: Optional[Dict[str, Any]] = None,
    ollama_config: Optional[Dict[str, Any]] = None,
) -> Optional["StressAnalysisLogPaths"]:
    """Dedicated python/deepseek log paths (logs/CA Gem, logs/SP Nemo, logs/TS Rates)."""
    if not HAS_STRESS_ANALYSIS_LOGS:
        return None
    action = action or {}
    rs = run_state or {}
    _ollama = ollama_config or {}
    if action.get("write_dedicated_analysis_logs") is False:
        return None
    log_dir = (
        action.get("analysis_log_dir")
        or rs.get("analysis_log_dir")
        or _ollama.get("analysis_log_dir")
    )
    if not log_dir:
        return None
    stem = (
        action.get("analysis_log_stem")
        or rs.get("analysis_log_stem")
        or testcase_id
    )
    security_type = (
        action.get("security_type")
        or rs.get("security_type")
        or _ollama.get("security_type")
        or ""
    )
    paths = resolve_stress_analysis_log_paths(log_dir, str(stem), str(security_type))
    if run_state is not None:
        run_state["analysis_log_paths"] = {
            "suite_python": str(paths.suite_python),
            "suite_deepseek": str(paths.suite_deepseek),
            "short_python": str(paths.short_python),
            "short_deepseek": str(paths.short_deepseek),
            "suite_main": str(paths.suite_main),
            "suite_console": str(paths.suite_console),
        }
    return paths


def _emit_python_analysis_block(
    report: str,
    *,
    log_prefix: str,
    step_id: str,
    testcase_id: str,
    logger: logging.Logger,
    sanitize_for_logging: SanitizeFn,
    analysis_paths: Optional["StressAnalysisLogPaths"] = None,
) -> List[str]:
    """Write Python Analysis only to python-named logs; main run log gets pointers."""
    written_paths: List[str] = []
    if analysis_paths and HAS_STRESS_ANALYSIS_LOGS:
        targets = write_stress_analysis_log(
            analysis_paths,
            analyzer="python",
            heading=PYTHON_ANALYSIS_HEADING,
            body=report,
            testcase_id=testcase_id,
            step_id=step_id,
            mode="w",
        )
        written_paths = [str(p) for p in targets]
        print(f"\n{'=' * 88}")
        print(f"{PYTHON_ANALYSIS_HEADING}  ->  dedicated log file(s) (not main run log)")
        for p in written_paths:
            print(f"  [python] {p}")
        print("=" * 88)
        logger.info(
            sanitize_for_logging(
                f"{log_prefix} Step {step_id}: {PYTHON_ANALYSIS_HEADING} written to "
                f"{', '.join(written_paths)}"
            )
        )
        return written_paths

    border = "=" * 88
    print(f"\n{border}")
    print(PYTHON_ANALYSIS_HEADING)
    print(border)
    print(report)
    print(border)
    logger.info(
        sanitize_for_logging(f"{log_prefix} Step {step_id}: {PYTHON_ANALYSIS_HEADING} BEGIN")
    )
    for line in report.splitlines():
        logger.info(
            sanitize_for_logging(f"{log_prefix} Step {step_id}: {PYTHON_ANALYSIS_HEADING} | {line}")
        )
    logger.info(
        sanitize_for_logging(f"{log_prefix} Step {step_id}: {PYTHON_ANALYSIS_HEADING} END")
    )
    return written_paths


def build_fix_sequence_report(
    log_texts: Dict[str, str],
    *,
    max_chars: int = _MAX_SEQUENCE_REPORT_CHARS,
) -> str:
    """
    Deterministic timeline of FIX Sending/Received events across all logs.
    DeepSeek uses this to validate message order (Logon before Heartbeat, etc.).
    """
    all_events: List[Dict[str, Any]] = []
    per_source: Dict[str, List[Dict[str, Any]]] = {}

    for path, body in log_texts.items():
        cat = _categorize_log_path(path)
        if cat in ("fix_engine", "fix_sessioninfo"):
            continue
        name = _short_log_name(path)
        evs = extract_fix_events_from_log(body, source=name)
        if not evs and cat == "other":
            evs = extract_wire_fix_events_from_log(body, source=name, file_path=path)
        per_source[name] = evs
        all_events.extend(evs)

    narrative_paths = [
        p
        for p in log_texts
        if _categorize_log_path(p) not in ("fix_engine", "fix_sessioninfo")
    ]
    scan_paths = narrative_paths or list(log_texts.keys())

    lines: List[str] = [
        "Python FIX message sequence (all narrative logs under trace_gateway/logs/):",
        "Format: # | log | line | time | session | product | direction | MsgType | message",
        "",
    ]

    if not all_events:
        lines.append(
            "  (no Sending/Received FIX admin lines in gateway/service — "
            "see logs/fix wire report and raw excerpts)"
        )
        return "\n".join(lines)

    global_seq = 0
    for path in scan_paths:
        name = _short_log_name(path)
        evs = per_source.get(name) or []
        if not evs:
            continue
        lines.append(f"--- {_short_log_name(path)} ({len(evs)} events) ---")
        for ev in evs:
            global_seq += 1
            session = ev["qualifier"] or "?"
            prod = ev["product"] or "-"
            lines.append(
                f"  {global_seq:4d} | {ev['source']:18s} | L{ev['line_no']:5d} | "
                f"{ev['timestamp'] or '-':23s} | {session:9s} | {prod:2s} | "
                f"{ev['direction']:8s} | {ev['msgtype']:18s} | {ev['message']}"
            )
        lines.append("")

    lines.append("--- Expected order per PRIMARY session (QuickFIX/J) ---")
    lines.append("  1. Sending Logon (A)  2. Received Logon (A)  3. Heartbeat/TestRequest  4. App traffic")
    lines.append("  Logout (5) only on disconnect; Resend (2) / SequenceReset (4) only on gap recovery")
    lines.append("")

    for qual in ("PRIMARY", "SECONDARY"):
        for prod in ("CA", "TS", "SP"):
            subset = [
                e for e in all_events
                if e.get("qualifier") == qual and e.get("product") == prod
            ]
            if not subset:
                continue
            order = " -> ".join(
                f"{e['direction'][0]}/{e['msgtype'].split()[0]}"
                for e in subset[:24]
            )
            if len(subset) > 24:
                order += f" ... (+{len(subset) - 24} more)"
            lines.append(f"  {qual}-{prod}: {order}")

    report = "\n".join(lines)
    if len(report) > max_chars:
        report = report[:max_chars] + f"\n... (sequence report truncated at {max_chars} chars)"
    return report


def resolve_llm_log_files(action: Dict[str, Any]) -> List[str]:
    """Default: both trace-gateway.log and trace-service.log."""
    log_files = action.get("log_files")
    if log_files:
        return list(log_files) if isinstance(log_files, list) else [str(log_files)]
    gateway = action.get("log_file") or DEFAULT_GATEWAY_LOG
    service = action.get("service_log_file") or DEFAULT_SERVICE_LOG
    return [str(gateway), str(service)]


def load_logs_for_llm(
    action: Dict[str, Any],
    *,
    run_linux_command: RunLinuxCommand,
    linux_credentials: Optional[Dict[str, Any]],
    run_state: Optional[Dict[str, Any]],
    tail_lines: int,
    timeout_read: int,
    log_prefix: str,
    step_id: str,
    logger: logging.Logger,
    sanitize_for_logging: SanitizeFn,
) -> Dict[str, str]:
    """Load gateway + service logs from run_state cache or SSH."""
    paths = resolve_llm_log_files(action)
    cached = dict((run_state or {}).get("gateway_log_texts") or {})
    texts: Dict[str, str] = {}

    for log_file in paths:
        if cached.get(log_file):
            texts[log_file] = cached[log_file]
            logger.info(
                sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: using cached log {_short_log_name(log_file)} "
                    f"({len(cached[log_file])} chars)"
                )
            )

    to_fetch = [p for p in paths if p not in texts]
    if to_fetch and not linux_credentials:
        raise ValueError(
            f"{log_prefix} Step {step_id}: logs {[ _short_log_name(p) for p in to_fetch ]} "
            f"not cached and linux_credentials missing — run verify_gateway_logs_clean first"
        )
    if to_fetch:
        print(
            f"{log_prefix} Step {step_id}: Reading {len(to_fetch)} narrative log(s) for DeepSeek..."
        )
        workers = min(4, len(to_fetch))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(
                    _fetch_one_log_file,
                    run_linux_command,
                    linux_credentials,
                    log_file,
                    tail_lines=tail_lines,
                    timeout=timeout_read,
                ): log_file
                for log_file in to_fetch
            }
            for fut in as_completed(futures):
                log_file, body = fut.result()
                texts[log_file] = body
                logger.info(
                    sanitize_for_logging(
                        f"{log_prefix} Step {step_id}: fetched {_short_log_name(log_file)} "
                        f"({len(body)} chars)"
                    )
                )

    if run_state is not None:
        run_state["gateway_log_texts"] = {**cached, **texts}
        gateway_path = paths[0] if paths else DEFAULT_GATEWAY_LOG
        run_state["last_gateway_log_text"] = texts.get(gateway_path, "")
        run_state["last_gateway_log_file"] = gateway_path

    return texts


def _combined_logs_for_llm(log_texts: Dict[str, str]) -> str:
    """Merge both log files with clear section headers for the LLM."""
    parts: List[str] = []
    for path, body in log_texts.items():
        parts.append(f"=== {_short_log_name(path)} (full path: {path}) ===\n{body or ''}")
    return "\n\n".join(parts)


def filter_log_for_llm_summary(
    log_text: str,
    *,
    max_chars: int = _MAX_LLM_LOG_CHARS,
    label: str = "",
) -> str:
    """Keep FIX session / admin / LOGON lines; fall back to tail if filter is empty."""
    if not log_text:
        return ""
    lines = log_text.splitlines()
    picked = [ln for ln in lines if _FIX_SESSION_LOG_FILTER_RE.search(ln)]
    excerpt = "\n".join(picked) if picked else "\n".join(lines[-2000:])
    if len(excerpt) > max_chars:
        excerpt = excerpt[-max_chars:]
        prefix = f"({label} truncated to last {max_chars} chars)\n" if label else (
            f"(truncated to last {max_chars} chars)\n"
        )
        excerpt = prefix + excerpt
    return excerpt


def _filter_fix_engine_log(body: str, *, max_chars: int, label: str) -> str:
    if not body:
        return ""
    lines = body.splitlines()
    picked = [ln for ln in lines if _FIX_WIRE_FILTER_RE.search(ln) or _FIX_WIRE_BODY_RE.search(ln)]
    excerpt = "\n".join(picked) if picked else "\n".join(lines[-1500:])
    if len(excerpt) > max_chars:
        excerpt = excerpt[-max_chars:]
        excerpt = f"({label} wire log truncated to last {max_chars} chars)\n" + excerpt
    return excerpt


def filter_logs_for_llm(log_texts: Dict[str, str]) -> str:
    """Filter FIX-related lines from gateway, service, and logs/fix engine files."""
    sections: List[str] = []
    for path in sorted(log_texts.keys()):
        body = log_texts[path]
        name = _short_log_name(path)
        cat = _categorize_log_path(path)
        if cat == "fix_sessioninfo":
            snippet = "\n".join(
                ln for ln in (body or "").splitlines()[-80:] if ln.strip()
            )[:8000]
            sections.append(
                f"--- sessioninfo [{cat}]: {name} ---\n{snippet or '(empty)'}"
            )
        elif cat in ("fix_engine",):
            filtered = _filter_fix_engine_log(
                body,
                max_chars=_MAX_LLM_FIX_ENGINE_CHARS_PER_FILE,
                label=name,
            )
            sections.append(
                f"--- QuickFIX/J engine [{cat}]: {name} ---\n{filtered}"
            )
        else:
            filtered = filter_log_for_llm_summary(
                body,
                max_chars=_MAX_LLM_LOG_CHARS_PER_FILE,
                label=name,
            )
            sections.append(f"--- Narrative log [{cat}]: {name} ---\n{filtered}")
    combined = "\n\n".join(sections)
    if len(combined) > _MAX_LLM_LOG_CHARS + 40_000:
        combined = combined[-(_MAX_LLM_LOG_CHARS + 40_000):]
        combined = "(combined multi-source excerpt truncated)\n" + combined
    return combined


def filter_both_logs_for_llm(log_texts: Dict[str, str]) -> str:
    """Backward-compatible alias."""
    return filter_logs_for_llm(log_texts)


def _python_log_clean_summary_text(
    per_file_hits: Dict[str, List[Dict[str, Any]]],
) -> str:
    lines = ["Python log cleanliness (no exception / java.lang / email errors):"]
    for path, hits in per_file_hits.items():
        short = path.rsplit("/", 1)[-1]
        if not hits:
            lines.append(f"  [{short}] PASS - no forbidden keywords")
        else:
            lines.append(f"  [{short}] FAIL - {len(hits)} hit(s)")
            for h in hits[:10]:
                lines.append(
                    f"    line {h['line_no']}: keyword={h['keyword']!r} | {h['excerpt']}"
                )
    failed = [_short_log_name(p) for p, h in per_file_hits.items() if h]
    clean = [_short_log_name(p) for p, h in per_file_hits.items() if not h]
    if not failed:
        lines.append("  Overall: PASS — all scanned logs clean")
    else:
        lines.append(
            f"  Overall: FAIL — real errors in: {', '.join(failed)}"
        )
        if clean:
            lines.append(f"  (also clean: {', '.join(clean)})")
    return "\n".join(lines)


def _python_verify_summary_text(
    sending_patterns: List[str],
    received_patterns: List[str],
    missing_sending: List[str],
    missing_received: List[str],
    log_clean_summary: Optional[str] = None,
) -> str:
    lines = ["Python pattern verification (substring match in trace-gateway.log):"]
    for label, patterns, missing in (
        ("Sending LOGON", sending_patterns, missing_sending),
        ("Received LOGON", received_patterns, missing_received),
    ):
        lines.append(f"  {label}:")
        for pat in patterns:
            st = "MISSING" if pat in missing else "FOUND"
            lines.append(f"    [{st}] {pat}")
    if missing_sending or missing_received:
        lines.append("  Overall: FAIL (one or more patterns missing)")
    else:
        lines.append("  Overall: PASS (all patterns found)")
    if log_clean_summary:
        lines.append("")
        lines.append(log_clean_summary)
    return "\n".join(lines)


def execute_verify_gateway_logs_clean(
    action: Dict[str, Any],
    *,
    linux_credentials: Optional[Dict[str, Any]],
    log_prefix: str,
    step_id: str,
    logger: logging.Logger,
    sanitize_for_logging: SanitizeFn,
    run_linux_command: RunLinuxCommand,
    run_state: Optional[Dict[str, Any]] = None,
) -> None:
    """Ensure gateway + service logs contain no exception/java.lang/email-error keywords."""
    if not linux_credentials:
        error_msg = (
            f"{log_prefix} Step {step_id}: verify_gateway_logs_clean "
            f"requires linux_credentials in JSON"
        )
        logger.error(sanitize_for_logging(error_msg))
        print(f"❌ {error_msg}")
        raise ValueError(error_msg)

    log_files = resolve_all_log_paths_for_analysis(
        action,
        run_linux_command=run_linux_command,
        linux_credentials=linux_credentials,
    )

    tail_lines = int(action.get("tail_lines", 100000))
    timeout_sec = int(action.get("timeout", 120))
    fail_on_hit = bool(action.get("fail_on_hit", action.get("fail_on_missing", True)))
    forbidden_keywords = action.get("forbidden_keywords") or action.get("prohibited_keywords")

    per_file_hits: Dict[str, List[Dict[str, Any]]] = {}
    per_file_text: Dict[str, str] = {}

    for log_file in log_files:
        logger.info(
            sanitize_for_logging(
                f"{log_prefix} Step {step_id}: verify_gateway_logs_clean scanning {log_file}"
            )
        )
        print(
            f"{log_prefix} Step {step_id}: Scanning [{_categorize_log_path(log_file)}] "
            f"{_short_log_name(log_file)} for forbidden keywords..."
        )
        text = fetch_remote_gateway_log(
            run_linux_command,
            linux_credentials,
            str(log_file),
            tail_lines=tail_lines,
            timeout=timeout_sec,
        )
        per_file_text[str(log_file)] = text
        hits = find_forbidden_log_hits(
            text,
            forbidden_keywords=forbidden_keywords,
            ignore_line_patterns=action.get("ignore_line_patterns"),
            max_report=int(action.get("max_report", 25)),
        )
        per_file_hits[str(log_file)] = hits

    if run_state is not None:
        run_state["gateway_log_texts"] = per_file_text
        run_state["last_gateway_log_text"] = per_file_text.get(
            str(log_files[0]), (run_state.get("last_gateway_log_text") or "")
        )
        run_state["last_log_clean_verify"] = per_file_hits

    clean_summary = _python_log_clean_summary_text(per_file_hits)
    print(f"\n{log_prefix} Step {step_id}: {clean_summary.split(chr(10))[0]}")
    for line in clean_summary.splitlines():
        print(f"{log_prefix} Step {step_id}: {line}")
        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: {line}"))

    any_hits = any(per_file_hits.values())
    if run_state is not None:
        if any_hits:
            run_state["has_failures"] = True
            run_state.setdefault("python_failed", []).append(
                f"step {step_id} verify_gateway_logs_clean: {per_file_hits}"
            )
        else:
            run_state.setdefault("python_passed", []).append(
                f"step {step_id} verify_gateway_logs_clean: no forbidden keywords in logs"
            )

    if fail_on_hit and any_hits:
        err = (
            f"{log_prefix} Step {step_id}: FAIL - verify_gateway_logs_clean -> "
            f"forbidden keywords found: {per_file_hits}"
        )
        logger.error(sanitize_for_logging(err))
        print(f"❌ {err}")
        raise AssertionError(err)

    scanned = ", ".join(_short_log_name(p) for p in per_file_hits)
    ok_msg = (
        f"{log_prefix} Step {step_id}: PASS - no real exception/error/email failures "
        f"in scanned logs ({scanned})"
    )
    logger.info(sanitize_for_logging(ok_msg))
    print(ok_msg)


def _emit_deepseek_summary_block(
    response: str,
    *,
    log_prefix: str,
    step_id: str,
    testcase_id: str,
    logger: logging.Logger,
    sanitize_for_logging: SanitizeFn,
    analysis_paths: Optional["StressAnalysisLogPaths"] = None,
) -> List[str]:
    """Write DeepSeek Summery only to deepseek-named logs; main run log gets pointers."""
    written_paths: List[str] = []
    if analysis_paths and HAS_STRESS_ANALYSIS_LOGS:
        targets = write_stress_analysis_log(
            analysis_paths,
            analyzer="deepseek",
            heading=DEEPSEEK_SUMMARY_HEADING,
            body=response or "",
            testcase_id=testcase_id,
            step_id=step_id,
            mode="w",
        )
        written_paths = [str(p) for p in targets]
        print(f"\n{'=' * 88}")
        print(f"{DEEPSEEK_SUMMARY_HEADING}  ->  dedicated log file(s) (not main run log)")
        for p in written_paths:
            print(f"  [deepseek] {p}")
        print("=" * 88)
        logger.info(
            sanitize_for_logging(
                f"{log_prefix} Step {step_id}: {DEEPSEEK_SUMMARY_HEADING} written to "
                f"{', '.join(written_paths)}"
            )
        )
        return written_paths

    border = "=" * 88
    print(f"\n{border}")
    print(DEEPSEEK_SUMMARY_HEADING)
    print(border)
    print(response)
    print(border)
    logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: {DEEPSEEK_SUMMARY_HEADING} BEGIN"))
    for line in (response or "").splitlines():
        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: {DEEPSEEK_SUMMARY_HEADING} | {line}"))
    logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: {DEEPSEEK_SUMMARY_HEADING} END"))
    return written_paths


def summarize_gateway_log_with_ollama(
    log_texts: Dict[str, str],
    *,
    testcase_id: str,
    python_verdict_brief: str,
    model: str,
    base_url: str,
    timeout: int,
    logger: logging.Logger,
    log_prefix: str,
    step_id: str,
    quickfixj_spec: str = "",
) -> Tuple[bool, str]:
    """
    DeepSeek-only analysis (independent from Python Analysis block).
    Raw log excerpts only — no Python sequence tables mixed in.
    """
    log_excerpt = filter_logs_for_llm(log_texts)
    narrative = [
        _short_log_name(p) for p in log_texts if _categorize_log_path(p) in ("gateway", "service")
    ]
    fix_files = [
        _short_log_name(p)
        for p in log_texts
        if _categorize_log_path(p) in ("fix_engine", "fix_sessioninfo")
    ]
    log_list = (
        f"narrative=[{', '.join(narrative)}]; "
        f"quickfix_engine=[{', '.join(fix_files) or 'none'}]"
    )
    spec_block = quickfixj_spec or load_quickfixj_specs_for_deepseek()
    system = (
        "You are a senior QuickFIX/J engineer (developer docs + TRACE gateway). "
        "Python Analysis already ran in a SEPARATE block — do NOT copy or repeat its tables. "
        "Read raw logs and produce your own DeepSeek Summery. "
        "Apply Application callbacks: onCreate, toAdmin, fromAdmin, onLogon, toApp, fromApp, onLogout. "
        "Initiator: Sending Logon (toAdmin) before Received Logon (fromAdmin). "
        "Cite file names and log lines. Start with heading exactly: DeepSeek Summery"
    )
    user_prompt = (
        f"Testcase ID: {testcase_id}\n"
        f"Sources: {log_list}\n\n"
        f"=== QUICKFIX/J REFERENCE (developer docs + gateway) ===\n"
        f"{spec_block}\n\n"
        f"=== PYTHON VERDICT (brief — full detail in separate Python Analysis log) ===\n"
        f"{python_verdict_brief}\n\n"
        f"=== RAW LOG EXCERPTS (your primary evidence) ===\n"
        f"{log_excerpt}\n\n"
        "Produce **DeepSeek Summery** (independent of Python):\n"
        "1. **Sources read**\n"
        "2. **Your FIX timeline** per session (Sending/Received, MsgType, toAdmin/fromAdmin)\n"
        "3. **Expected next message** per step (per developer docs)\n"
        "4. **Wire vs narrative** (logs/fix)\n"
        "5. **Agreement with Python verdict** — same PASS/FAIL or explain difference\n"
        "6. **VERDICT: PASS** or **VERDICT: FAIL**\n"
    )
    return call_ollama(
        user_prompt,
        model=model,
        base_url=base_url,
        system=system,
        timeout=timeout,
        micro_log=logger,
        micro_prefix=f"{log_prefix} Step {step_id}: llm_gateway_log_summary",
    )


def execute_verify_gateway_log_patterns(
    action: Dict[str, Any],
    *,
    linux_credentials: Optional[Dict[str, Any]],
    log_prefix: str,
    step_id: str,
    logger: logging.Logger,
    sanitize_for_logging: SanitizeFn,
    run_linux_command: RunLinuxCommand,
    run_state: Optional[Dict[str, Any]] = None,
) -> None:
    """Run verify_gateway_log_patterns action from JSON."""
    if not linux_credentials:
        error_msg = (
            f"{log_prefix} Step {step_id}: verify_gateway_log_patterns "
            f"requires linux_credentials in JSON"
        )
        logger.error(sanitize_for_logging(error_msg))
        print(f"❌ {error_msg}")
        raise ValueError(error_msg)

    log_file = action.get("log_file") or DEFAULT_GATEWAY_LOG
    tail_lines = int(action.get("tail_lines", 100000))
    timeout_sec = int(action.get("timeout", 120))
    fail_on_missing = bool(action.get("fail_on_missing", True))

    sending_patterns = (
        action.get("sending_logon")
        or action.get("sending_patterns")
        or action.get("sending_logon_patterns")
        or []
    )
    received_patterns = (
        action.get("received_logon")
        or action.get("received_patterns")
        or action.get("received_logon_patterns")
        or []
    )
    if not isinstance(sending_patterns, list):
        sending_patterns = [sending_patterns]
    if not isinstance(received_patterns, list):
        received_patterns = [received_patterns]

    line_patterns_raw = (
        action.get("line_patterns")
        or action.get("line_must_contain_all")
        or action.get("received_heartbeat")
        or []
    )
    line_patterns = _normalize_line_patterns(line_patterns_raw)

    logger.info(
        sanitize_for_logging(
            f"{log_prefix} Step {step_id}: verify_gateway_log_patterns reading {log_file} "
            f"(tail_lines={tail_lines})"
        )
    )
    print(f"{log_prefix} Step {step_id}: Reading {log_file}")

    log_text = fetch_remote_gateway_log(
        run_linux_command,
        linux_credentials,
        log_file,
        tail_lines=tail_lines,
        timeout=timeout_sec,
    )
    line_count = len(log_text.splitlines())
    logger.info(
        sanitize_for_logging(f"{log_prefix} Step {step_id}: Loaded {line_count} log line(s)")
    )
    print(f"{log_prefix} Step {step_id}: Loaded {line_count} log line(s)")

    missing_sending, missing_received = verify_gateway_logon_patterns(
        log_text, sending_patterns, received_patterns
    )
    missing_line_patterns = line_patterns_missing_from_log(log_text, line_patterns)

    poll_timeout = int(
        action.get("poll_timeout_seconds")
        or action.get("poll_for_line_patterns_seconds")
        or 0
    )
    poll_interval = max(1, int(action.get("poll_interval_seconds") or 5))
    if line_patterns and poll_timeout > 0 and missing_line_patterns:
        deadline = time.monotonic() + poll_timeout
        attempt = 1
        logger.info(
            sanitize_for_logging(
                f"{log_prefix} Step {step_id}: Polling up to {poll_timeout}s "
                f"(every {poll_interval}s) for line_patterns in {log_file}"
            )
        )
        print(
            f"{log_prefix} Step {step_id}: Waiting for line patterns "
            f"(poll {poll_interval}s, timeout {poll_timeout}s)..."
        )
        while missing_line_patterns and time.monotonic() < deadline:
            time.sleep(poll_interval)
            attempt += 1
            log_text = fetch_remote_gateway_log(
                run_linux_command,
                linux_credentials,
                log_file,
                tail_lines=tail_lines,
                timeout=timeout_sec,
            )
            line_count = len(log_text.splitlines())
            missing_line_patterns = line_patterns_missing_from_log(
                log_text, line_patterns
            )
            logger.info(
                sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: Poll attempt {attempt}: "
                    f"{line_count} line(s), missing line_patterns={missing_line_patterns}"
                )
            )
            print(
                f"{log_prefix} Step {step_id}: Poll {attempt}: "
                f"{line_count} lines, still missing: {missing_line_patterns or 'none'}"
            )

    if run_state is not None:
        run_state["last_gateway_log_text"] = log_text
        run_state["last_gateway_log_file"] = log_file
        run_state["last_gateway_log_verify"] = {
            "sending_patterns": list(sending_patterns),
            "received_patterns": list(received_patterns),
            "missing_sending": list(missing_sending),
            "missing_received": list(missing_received),
            "line_patterns": [label for label, _ in line_patterns],
            "missing_line_patterns": list(missing_line_patterns),
        }

    def _report_group(label: str, patterns: List[str], missing: List[str]) -> None:
        print(f"\n{log_prefix} Step {step_id}: {label}")
        print("-" * 80)
        for pat in patterns:
            status = "MISSING" if pat in missing else "FOUND"
            print(f"  [{status}] {pat}")
            logger.info(
                sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: {label} [{status}] {pat}"
                )
            )
        print("-" * 80)

    _report_group(
        "Sending LOGON (expected in trace-gateway.log)", sending_patterns, missing_sending
    )
    _report_group(
        "Received LOGON (expected in trace-gateway.log)", received_patterns, missing_received
    )
    if line_patterns:
        line_labels = [label for label, _ in line_patterns]
        _report_group(
            "Line patterns (all parts on same log line)", line_labels, missing_line_patterns
        )

    any_missing = bool(missing_sending or missing_received or missing_line_patterns)
    if run_state is not None:
        if any_missing:
            run_state["has_failures"] = True
            run_state.setdefault("python_failed", []).append(
                f"step {step_id} verify_gateway_log_patterns: "
                f"missing sending={missing_sending}, missing received={missing_received}, "
                f"missing line_patterns={missing_line_patterns}"
            )
        else:
            run_state.setdefault("python_passed", []).append(
                f"step {step_id} verify_gateway_log_patterns: "
                f"all gateway log patterns found"
            )

    if fail_on_missing and any_missing:
        detail_parts = []
        if missing_sending:
            detail_parts.append(
                f"Sending LOGON missing ({len(missing_sending)}): {missing_sending}"
            )
        if missing_received:
            detail_parts.append(
                f"Received LOGON missing ({len(missing_received)}): {missing_received}"
            )
        if missing_line_patterns:
            detail_parts.append(
                f"Line patterns missing ({len(missing_line_patterns)}): {missing_line_patterns}"
            )
        error_msg = (
            f"{log_prefix} Step {step_id}: FAIL - verify_gateway_log_patterns -> "
            + "; ".join(detail_parts)
        )
        logger.error(sanitize_for_logging(error_msg))
        print(f"❌ {error_msg}")
        raise AssertionError(error_msg)

    ok_msg = (
        f"{log_prefix} Step {step_id}: PASS - All gateway log patterns "
        f"found in {log_file}"
    )
    logger.info(sanitize_for_logging(ok_msg))
    print(ok_msg)


def _announce_analysis_log_targets(
    analysis_paths: Optional["StressAnalysisLogPaths"],
    *,
    log_prefix: str,
    step_id: str,
    analyzer: str,
) -> None:
    if not analysis_paths:
        print(
            f"{log_prefix} Step {step_id}: WARNING - no dedicated {analyzer} log file "
            f"(set analysis_log_dir in run_state: logs/CA Gem, logs/SP Nemo, logs/TS Rates)"
        )
        return
    for p in analysis_paths.paths_for(analyzer):
        print(f"{log_prefix} Step {step_id}: [{analyzer}] will write -> {p}")


def execute_python_gateway_log_summary(
    action: Dict[str, Any],
    *,
    testcase_id: str,
    linux_credentials: Optional[Dict[str, Any]],
    log_prefix: str,
    step_id: str,
    logger: logging.Logger,
    sanitize_for_logging: SanitizeFn,
    run_linux_command: RunLinuxCommand,
    ollama_config: Optional[Dict[str, Any]] = None,
    run_state: Optional[Dict[str, Any]] = None,
) -> None:
    """
    Deterministic Python analysis only -> trace-StressTesting-python_*_PYTHON.log
    (and <testcase>-python.log). Run before verify_gateway_logs_clean so PYTHON
    logs exist even if clean-check fails.
    """
    _ollama = ollama_config or {}
    tail_lines = int(action.get("tail_lines", 100000))
    timeout_read = int(action.get("read_timeout", 120))

    analysis_paths = resolve_analysis_log_paths(
        testcase_id, action, run_state, ollama_config=_ollama
    )
    _announce_analysis_log_targets(analysis_paths, log_prefix=log_prefix, step_id=step_id, analyzer="python")

    if not linux_credentials:
        cached = (run_state or {}).get("gateway_log_texts") or {}
        if not cached and not (run_state or {}).get("last_gateway_log_text"):
            raise ValueError(
                f"{log_prefix} Step {step_id}: python_gateway_log_summary needs linux_credentials "
                f"or prior verify_gateway_log_patterns in the same step"
            )

    log_texts = load_all_logs_for_llm(
        action,
        run_linux_command=run_linux_command,
        linux_credentials=linux_credentials,
        run_state=run_state,
        tail_lines=tail_lines,
        timeout_read=timeout_read,
        log_prefix=log_prefix,
        step_id=step_id,
        logger=logger,
        sanitize_for_logging=sanitize_for_logging,
    )

    narrative_texts = {
        p: v for p, v in log_texts.items() if _is_narrative_log_category(_categorize_log_path(p))
    }
    logs_inventory = build_logs_directory_inventory_report(log_texts)
    fix_sequence_report = build_fix_sequence_report(narrative_texts or log_texts)
    fix_engine_wire_report = build_fix_engine_wire_report(log_texts)
    sessioninfo_report = build_sessioninfo_report(log_texts)
    correlation_hints = build_correlation_hints(narrative_texts or log_texts, log_texts)

    verify_snap = (run_state or {}).get("last_gateway_log_verify") or {}
    clean_snap = (run_state or {}).get("last_log_clean_verify")
    log_clean_summary = (
        _python_log_clean_summary_text(clean_snap) if clean_snap else None
    )
    py_logon_summary = _python_verify_summary_text(
        verify_snap.get("sending_patterns")
        or action.get("sending_logon")
        or [],
        verify_snap.get("received_patterns")
        or action.get("received_logon")
        or [],
        verify_snap.get("missing_sending") or [],
        verify_snap.get("missing_received") or [],
        log_clean_summary=log_clean_summary,
    )

    dev_spec_path = action.get("quickfixj_developer_spec_path") or _ollama.get(
        "quickfixj_developer_spec_path"
    )
    load_quickfixj_developer_spec(Path(dev_spec_path) if dev_spec_path else None)

    protocol_report, protocol_passed, protocol_violations = validate_protocol_per_developer_docs(
        log_texts,
        require_logged_on=bool(action.get("require_logged_on", True)),
    )

    python_report = build_python_analysis_report(
        logs_inventory=logs_inventory,
        log_pattern_summary=py_logon_summary,
        narrative_sequence=fix_sequence_report,
        wire_sequence=fix_engine_wire_report,
        sessioninfo_report=sessioninfo_report,
        correlation=correlation_hints,
        protocol_validation=protocol_report,
    )

    written = _emit_python_analysis_block(
        python_report,
        log_prefix=log_prefix,
        step_id=step_id,
        testcase_id=testcase_id,
        logger=logger,
        sanitize_for_logging=sanitize_for_logging,
        analysis_paths=analysis_paths,
    )

    if run_state is not None:
        run_state["python_analysis_done"] = True
        run_state["python_analysis_report"] = python_report
        run_state["python_protocol_passed"] = protocol_passed
        run_state["python_protocol_violations"] = protocol_violations
        run_state["python_verdict_brief"] = _python_verdict_summary_for_deepseek(
            log_pattern_summary=py_logon_summary,
            protocol_passed=protocol_passed,
            protocol_violation_count=len(protocol_violations),
        )
        run_state["python_analysis_log_files"] = written

    fail_on_protocol = bool(
        action.get("fail_on_protocol_violation", action.get("fail_on_protocol_error", False))
    )
    if fail_on_protocol and not protocol_passed:
        err = (
            f"{log_prefix} Step {step_id}: FAIL - Python protocol validation "
            f"({len(protocol_violations)} violation(s))"
        )
        logger.error(sanitize_for_logging(err))
        print(f"❌ {err}")
        if run_state is not None:
            run_state["has_failures"] = True
            run_state.setdefault("python_failed", []).append(err)
        raise AssertionError(err)

    if written:
        print(f"{log_prefix} Step {step_id}: PASS - Python logs written ({len(written)} file(s))")
    else:
        print(
            f"{log_prefix} Step {step_id}: Python analysis ran but dedicated PYTHON log "
            f"files were not created (see main log)"
        )


def execute_llm_gateway_log_summary(
    action: Dict[str, Any],
    *,
    testcase_id: str,
    linux_credentials: Optional[Dict[str, Any]],
    log_prefix: str,
    step_id: str,
    logger: logging.Logger,
    sanitize_for_logging: SanitizeFn,
    run_linux_command: RunLinuxCommand,
    ollama_config: Optional[Dict[str, Any]] = None,
    run_state: Optional[Dict[str, Any]] = None,
) -> None:
    """DeepSeek summary -> trace-StressTesting-deepseek_*_DeepSeek.log (Ollama)."""
    if not HAS_OLLAMA:
        err = f"{log_prefix} Step {step_id}: llm_gateway_log_summary requires llm_commission_validation"
        logger.error(sanitize_for_logging(err))
        print(f"❌ {err}")
        raise ImportError(err)

    _ollama = ollama_config or {}
    model = action.get("model", _ollama.get("model", MODEL_STAGE1))
    base_url = action.get("ollama_base_url", _ollama.get("base_url", OLLAMA_BASE_URL))
    timeout_sec = int(action.get("timeout", _ollama.get("timeout", 300)))
    fail_on_error = bool(action.get("fail_on_error", False))
    deepseek_only = bool(action.get("deepseek_only", False))

    tail_lines = int(action.get("tail_lines", 100000))
    timeout_read = int(action.get("read_timeout", 120))

    if not deepseek_only and not (run_state or {}).get("python_analysis_done"):
        execute_python_gateway_log_summary(
            action,
            testcase_id=testcase_id,
            linux_credentials=linux_credentials,
            log_prefix=log_prefix,
            step_id=step_id,
            logger=logger,
            sanitize_for_logging=sanitize_for_logging,
            run_linux_command=run_linux_command,
            ollama_config=ollama_config,
            run_state=run_state,
        )

    analysis_paths = resolve_analysis_log_paths(
        testcase_id, action, run_state, ollama_config=_ollama
    )
    _announce_analysis_log_targets(analysis_paths, log_prefix=log_prefix, step_id=step_id, analyzer="deepseek")

    log_texts = (run_state or {}).get("gateway_log_texts") or {}
    if not log_texts:
        if not linux_credentials:
            raise ValueError(
                f"{log_prefix} Step {step_id}: llm_gateway_log_summary needs logs in run_state "
                f"(run python_gateway_log_summary first) or linux_credentials"
            )
        log_texts = load_all_logs_for_llm(
            action,
            run_linux_command=run_linux_command,
            linux_credentials=linux_credentials,
            run_state=run_state,
            tail_lines=tail_lines,
            timeout_read=timeout_read,
            log_prefix=log_prefix,
            step_id=step_id,
            logger=logger,
            sanitize_for_logging=sanitize_for_logging,
        )

    python_verdict_brief = (run_state or {}).get("python_verdict_brief") or ""
    if not python_verdict_brief:
        verify_snap = (run_state or {}).get("last_gateway_log_verify") or {}
        clean_snap = (run_state or {}).get("last_log_clean_verify")
        log_clean_summary = (
            _python_log_clean_summary_text(clean_snap) if clean_snap else None
        )
        py_logon_summary = _python_verify_summary_text(
            verify_snap.get("sending_patterns") or action.get("sending_logon") or [],
            verify_snap.get("received_patterns") or action.get("received_logon") or [],
            verify_snap.get("missing_sending") or [],
            verify_snap.get("missing_received") or [],
            log_clean_summary=log_clean_summary,
        )
        python_verdict_brief = _python_verdict_summary_for_deepseek(
            log_pattern_summary=py_logon_summary,
            protocol_passed=(run_state or {}).get("python_protocol_passed", True),
            protocol_violation_count=len((run_state or {}).get("python_protocol_violations") or []),
        )

    gateway_spec = action.get("quickfixj_spec_path") or action.get("spec_path")
    if not gateway_spec and _ollama.get("quickfixj_spec_path"):
        gateway_spec = _ollama.get("quickfixj_spec_path")
    developer_spec = action.get("quickfixj_developer_spec_path") or _ollama.get(
        "quickfixj_developer_spec_path"
    )
    qfj_spec = load_quickfixj_specs_for_deepseek(
        Path(gateway_spec) if gateway_spec else None,
        Path(developer_spec) if developer_spec else None,
    )

    logger.info(
        sanitize_for_logging(
            f"{log_prefix} Step {step_id}: Ollama DeepSeek model={model} "
            f"(separate from {PYTHON_ANALYSIS_HEADING})"
        )
    )
    if analysis_paths:
        logger.info(
            sanitize_for_logging(
                f"{log_prefix} Step {step_id}: Log layout: main={analysis_paths.suite_main.name}, "
                f"console={analysis_paths.suite_console.name}, "
                f"python={analysis_paths.suite_python.name}, "
                f"deepseek={analysis_paths.suite_deepseek.name}"
            )
        )
    print(
        f"\n{log_prefix} Step {step_id}: Starting {DEEPSEEK_SUMMARY_HEADING} "
        f"(Ollama {model}) -> trace-StressTesting-deepseek_<testcase>_DeepSeek.log"
    )

    ok, response = summarize_gateway_log_with_ollama(
        log_texts,
        testcase_id=testcase_id,
        python_verdict_brief=python_verdict_brief,
        model=str(model),
        base_url=str(base_url),
        timeout=timeout_sec,
        logger=logger,
        log_prefix=log_prefix,
        step_id=step_id,
        quickfixj_spec=qfj_spec,
    )

    if not ok:
        err = f"{log_prefix} Step {step_id}: {DEEPSEEK_SUMMARY_HEADING} Ollama call failed: {response}"
        logger.error(sanitize_for_logging(err))
        print(f"❌ {err}")
        failure_body = (
            f"{DEEPSEEK_SUMMARY_HEADING}\n"
            f"STATUS: Ollama call failed (dedicated log still written for review)\n"
            f"model={model} base_url={base_url}\n\n"
            f"Error:\n{response}\n"
        )
        _emit_deepseek_summary_block(
            failure_body,
            log_prefix=log_prefix,
            step_id=step_id,
            testcase_id=testcase_id,
            logger=logger,
            sanitize_for_logging=sanitize_for_logging,
            analysis_paths=analysis_paths,
        )
        if run_state is not None:
            run_state["has_failures"] = True
            run_state.setdefault("python_failed", []).append(
                f"step {step_id} llm_gateway_log_summary: {response}"
            )
        if fail_on_error:
            raise RuntimeError(err)
        return

    _emit_deepseek_summary_block(
        response,
        log_prefix=log_prefix,
        step_id=step_id,
        testcase_id=testcase_id,
        logger=logger,
        sanitize_for_logging=sanitize_for_logging,
        analysis_paths=analysis_paths,
    )

    if run_state is not None:
        run_state.setdefault("llm_runs", []).append(
            {
                "step_id": step_id,
                "type": "llm_gateway_log_summary",
                "passed": True,
                "model": model,
                "response_preview": (response or "")[:500],
            }
        )
        run_state.setdefault("python_passed", []).append(
            f"step {step_id} llm_gateway_log_summary: {DEEPSEEK_SUMMARY_HEADING} completed"
        )
