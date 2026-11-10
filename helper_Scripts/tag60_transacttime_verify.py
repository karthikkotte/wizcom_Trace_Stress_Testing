"""Tag 60 TransactTime: ET (tm_execution) -> UTC wire format helpers."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple
from zoneinfo import ZoneInfo

ET_ZONE = ZoneInfo("America/New_York")
UTC_ZONE = ZoneInfo("UTC")

TM_EXEC_BY_NUM = {
    "001": "14:30:45",
    "002": "14:30:45.123",
    "003": "14:30:45.123456",
    "004": "14:30:45.000",
    "005": "14:30:45.000000",
    "006": "",
    "007": "00:00:00",
    "008": "00:00:00",
    "009": "23:59:59",
    "010": "14:30:45.999",
    "011": "14:30:45.999999",
}

DEFAULT_TRADE_DATE = "20260415"

_TIME_PART = re.compile(
    r"^(?P<h>\d{2}):(?P<m>\d{2}):(?P<s>\d{2})(?:\.(?P<frac>\d+))?$"
)


def product_from_path_or_id(path_or_id: str) -> str:
    s = str(path_or_id or "").upper()
    if "_TS_" in s or s.startswith("TS_"):
        return "TS"
    if "_SP_" in s or s.startswith("SP_"):
        return "SP"
    return "CA"


def tm_execution_for_file_stem(stem: str) -> str:
    m = re.search(r"_T60_(\d{3})$", stem)
    if not m:
        return ""
    return TM_EXEC_BY_NUM.get(m.group(1), "")


def resolve_trade_date_token(trade_date: str) -> str:
    """Resolve TODAY / YESTERDAY / TOMORROW (+ optional +/-N days) to YYYYMMDD."""
    raw = str(trade_date or "").strip()
    key = raw.upper().replace("{", "").replace("}", "")
    if key in ("TODAY",):
        return datetime.now().strftime("%Y%m%d")
    if key in ("YESTERDAY", "PREV_DAY", "PREVDAY"):
        return (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")
    if key in ("TOMORROW", "NEXT_DAY", "NEXTDAY"):
        return (datetime.now() + timedelta(days=1)).strftime("%Y%m%d")
    # e.g. YESTERDAY-20, TODAY-21, TOMORROW+1
    m = re.match(r"^(TODAY|YESTERDAY|TOMORROW|PREV_DAY|PREVDAY|NEXT_DAY|NEXTDAY)([+-]\d+)$", key)
    if m:
        base = m.group(1)
        offset = int(m.group(2))
        if base in ("YESTERDAY", "PREV_DAY", "PREVDAY"):
            days = -1 + offset
        elif base in ("TOMORROW", "NEXT_DAY", "NEXTDAY"):
            days = 1 + offset
        else:
            days = offset
        return (datetime.now() + timedelta(days=days)).strftime("%Y%m%d")
    return raw


def _parse_trade_date(trade_date: str) -> Tuple[int, int, int]:
    d = re.sub(r"\D", "", resolve_trade_date_token(trade_date))[:8]
    if len(d) != 8:
        raise ValueError(f"trade_date must be YYYYMMDD, got {trade_date!r}")
    return int(d[0:4]), int(d[4:6]), int(d[6:8])


def _parse_tm_execution_time(tm_execution_et: str) -> Tuple[int, int, int, int]:
    raw = str(tm_execution_et or "").strip()
    if not raw:
        return 0, 0, 0, 0
    if raw.startswith("00000000-"):
        raw = raw.split("-", 1)[1]
    m = _TIME_PART.match(raw)
    if not m:
        raise ValueError(f"tm_execution time not HH:MM:SS[.frac]: {tm_execution_et!r}")
    frac = m.group("frac") or ""
    micro = int((frac + "000000")[:6]) if frac else 0
    return int(m.group("h")), int(m.group("m")), int(m.group("s")), micro


def format_tag60_utc(dt_utc: datetime, product: str) -> str:
    prod = (product or "CA").upper()
    d = dt_utc.strftime("%Y%m%d")
    if prod == "TS":
        micro = dt_utc.microsecond
        ms = micro // 1000
        return f"{d}-{dt_utc.strftime('%H:%M:%S')}.{micro:06d}.{ms:03d}"
    return f"{d}-{dt_utc.strftime('%H:%M:%S')}"


def compute_tag60_utc_from_et(
    trade_date: str,
    tm_execution_et: str,
    product: str = "CA",
) -> str:
    """Convert Eastern Time tm_execution + trade date to UTC Tag 60 wire string."""
    if not str(tm_execution_et or "").strip():
        return ""
    y, mo, d = _parse_trade_date(trade_date)
    h, mi, s, micro = _parse_tm_execution_time(tm_execution_et)
    local_dt = datetime(y, mo, d, h, mi, s, micro, tzinfo=ET_ZONE)
    utc_dt = local_dt.astimezone(UTC_ZONE)
    return format_tag60_utc(utc_dt, product)


def tag60_wire_matches_expected(actual: Optional[str], expected_utc: str, product: str = "CA") -> bool:
    if expected_utc == "":
        act = "" if actual is None else str(actual).strip()
        return act == ""
    if actual is None:
        return False
    act = str(actual).strip()
    exp = str(expected_utc).strip()
    if act == exp:
        return True
    prod = (product or "CA").upper()
    if prod in ("CA", "SP"):
        # Wire may omit fractional seconds; compare through second precision.
        act_base = act.split(".", 1)[0] if "." in act[9:] else act
        exp_base = exp.split(".", 1)[0] if "." in exp[9:] else exp
        return act_base == exp_base
    if prod == "TS":
        # TS expected is often YYYYMMDD-HH:MM:SS.ffffff.mmm; wire may be
        # YYYYMMDD-HH:MM:SS.ffffff (no trailing .mmm). Compare through micros.
        def _ts_core(s: str) -> str:
            # Keep date-time + first fractional block only.
            if "-" not in s:
                return s
            d, rest = s.split("-", 1)
            if "." not in rest:
                return f"{d}-{rest}"
            time_part, frac = rest.split(".", 1)
            first_frac = frac.split(".", 1)[0]
            return f"{d}-{time_part}.{first_frac}"

        return _ts_core(act) == _ts_core(exp)
    return act == exp


def resolve_tm_execution_token(tm_execution: str) -> str:
    """Resolve NOW / NOW+N(ms|s|min|h) tokens to HH:MM:SS[.fff] in America/New_York."""
    raw = str(tm_execution or "").strip()
    key = raw.upper().replace("{", "").replace("}", "").replace(" ", "")
    if key in ("NOW", "SYSDATETIME", "SYSTEMTIME"):
        et = datetime.now(ET_ZONE)
        return et.strftime("%H:%M:%S.") + f"{int(et.microsecond / 1000):03d}"
    m = re.match(
        r"^(?:NOW|SYSDATETIME|SYSTEMTIME)([+-]\d+)"
        r"(MILLISECONDS|MILLIS|MS|SECONDS|SECOND|SECS|SEC|S|"
        r"MINUTES|MINUTE|MINS|MIN|M|HOURS|HOUR|HRS|HR|H)?$",
        key,
    )
    if m:
        n = int(m.group(1))
        unit = (m.group(2) or "MS").upper()
        if unit in ("H", "HR", "HRS", "HOUR", "HOURS"):
            et = datetime.now(ET_ZONE) + timedelta(hours=n)
            return et.strftime("%H:%M:%S")
        if unit in ("M", "MIN", "MINS", "MINUTE", "MINUTES"):
            et = datetime.now(ET_ZONE) + timedelta(minutes=n)
            return et.strftime("%H:%M:%S")
        if unit in ("S", "SEC", "SECS", "SECOND", "SECONDS"):
            et = datetime.now(ET_ZONE) + timedelta(seconds=n)
            return et.strftime("%H:%M:%S")
        et = datetime.now(ET_ZONE) + timedelta(milliseconds=n)
        return et.strftime("%H:%M:%S.") + f"{int(et.microsecond / 1000):03d}"
    return raw


def format_tm_execution_db_value(value: Any) -> str:
    """Normalize DB tm_execution (time / datetime / str) to HH:MM:SS[.fff]."""
    if value is None:
        return ""
    if hasattr(value, "hour") and hasattr(value, "minute") and hasattr(value, "second"):
        micro = int(getattr(value, "microsecond", 0) or 0)
        base = f"{int(value.hour):02d}:{int(value.minute):02d}:{int(value.second):02d}"
        if micro:
            return f"{base}.{micro // 1000:03d}"
        return base
    s = str(value).strip()
    if " " in s and len(s) > 10:
        s = s.split(" ", 1)[-1]
    if "." in s:
        head, frac = s.split(".", 1)
        frac = re.sub(r"\D", "", frac)[:3].ljust(3, "0")
        return f"{head}.{frac}"
    return s


def apply_tm_execution_from_query_results(
    action: Dict[str, Any],
    query_results: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    When ``use_tm_execution_from_query`` is true, replace ``tm_execution`` with the
    value from the SELECT step (``tm_execution_from_query_step_id`` or ``query_step_id``).
    Use this for NEW/Mod/Cancel TOE that was stored earlier (avoids NOW+* drift after sleeps).
    """
    out = dict(action)
    if not out.get("use_tm_execution_from_query"):
        return out
    if query_results is None:
        return out
    qsid = out.get("tm_execution_from_query_step_id") or out.get("query_step_id")
    if qsid is None:
        return out
    sid = str(qsid)
    rows = query_results.get(sid)
    if rows is None:
        try:
            rows = query_results.get(int(sid))
        except (TypeError, ValueError):
            rows = None
    if not rows:
        return out
    row = rows[0] if isinstance(rows, list) else rows
    if not isinstance(row, dict):
        return out
    raw = None
    for key in ("tm_execution", "TM_EXECUTION", "Tm_Execution"):
        if key in row and row[key] is not None:
            raw = row[key]
            break
    if raw is None:
        for k, v in row.items():
            if str(k).lower() == "tm_execution":
                raw = v
                break
    if raw is None:
        return out
    out["tm_execution"] = format_tm_execution_db_value(raw)
    return out


def resolve_tag60_verify_action(action: Dict[str, Any]) -> Dict[str, Any]:
    """Fill tag60_* fields and UTC expected Tag 60 from action JSON."""
    out = dict(action)
    if not out.get("tag60_et_to_utc"):
        return out
    product = str(out.get("tag60_product") or "CA").upper()
    trade_date = resolve_trade_date_token(str(out.get("trade_date") or DEFAULT_TRADE_DATE))
    out["trade_date"] = trade_date
    tm_et = resolve_tm_execution_token(str(out.get("tm_execution") or ""))
    out["tm_execution"] = tm_et
    utc_val = compute_tag60_utc_from_et(trade_date, tm_et, product)
    expected = dict(out.get("expected_tags") or {})
    expected["60"] = utc_val
    out["expected_tags"] = expected
    out["tag60_expected_utc"] = utc_val
    out["tm_execution_et"] = tm_et
    return out


def enrich_trade_context_tag60_utc(tc: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize trade_context: ET tm_execution + trade_date -> UTC Tag 60 for LLM and verify."""
    out = dict(tc or {})
    testcase = str(out.get("testcase_id") or "")
    product = str(out.get("tag60_product") or product_from_path_or_id(testcase)).upper()
    trade_date = resolve_trade_date_token(
        str(out.get("trade_date") or out.get("trade_date_et") or DEFAULT_TRADE_DATE)
    )
    tm_raw = out.get("tm_execution_et") if out.get("tm_execution_et") is not None else out.get("tm_execution")
    tm_time = str(tm_raw or "").strip()
    if tm_time and len(tm_time) >= 17 and tm_time[8:9] == "-" and tm_time[:8].isdigit():
        trade_date = tm_time[:8]
        tm_time = tm_time[9:]
    out["tm_execution_et"] = tm_time
    out["trade_date"] = trade_date
    out["timezone_storage"] = "America/New_York"
    out["tag60_product"] = product
    utc = compute_tag60_utc_from_et(trade_date, tm_time, product)
    out["tag60_expected_utc"] = utc
    ftv = dict(out.get("fix_tag_values") or {})
    ftv["60"] = utc
    out["fix_tag_values"] = ftv
    out["outbound_fix_tag_requirements"] = (
        f"STRICT: outbound FIX Tag 60 must be UTC {utc!r} "
        f"(from ET {trade_date} {tm_time or '(empty)'} America/New_York). "
        "Tag 22007 must NOT appear."
    )
    out["reporting_rule_tag60_storage_vs_wire"] = (
        "Database tm_execution is stored in Eastern Time (America/New_York); "
        "outbound Tag 60 TransactTime on the FIX wire is UTC/GMT per spec §4.1."
    )
    return out


def expected_tag_matches_wire(expected: Any, actual: Optional[str], *, product: str = "CA") -> bool:
    exp_s = str(expected).strip()
    act_s = "" if actual is None else str(actual).strip()
    if exp_s.upper() == "BLANK" and act_s == "":
        return True
    if act_s == exp_s:
        return True
    return tag60_wire_matches_expected(actual, exp_s, product)


def parse_tag60_wire_to_utc(wire: Optional[str]) -> Optional[datetime]:
    """Parse FIX Tag 60 wire (YYYYMMDD-HH:MM:SS[.frac...]) as UTC datetime."""
    s = "" if wire is None else str(wire).strip()
    if not s:
        return None
    m = re.match(
        r"^(?P<d>\d{8})-(?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})(?:\.(?P<frac>\d+))?",
        s,
    )
    if not m:
        return None
    frac = m.group("frac") or ""
    # TS may append .mmm after micros (e.g. .320000.320) — only first frac block used above
    # because regex stops at non-digit; if wire has two blocks, first group is micros only when
    # pattern is .ffffff.mmm — actually \d+ greedily takes 320000 then stops before second dot.
    micro = int((frac + "000000")[:6]) if frac else 0
    d = m.group("d")
    try:
        return datetime(
            int(d[0:4]),
            int(d[4:6]),
            int(d[6:8]),
            int(m.group("h")),
            int(m.group("mi")),
            int(m.group("s")),
            micro,
            tzinfo=UTC_ZONE,
        )
    except ValueError:
        return None


def _tag60_compare_mode(action: Dict[str, Any]) -> str:
    return str(action.get("tag60_compare_mode") or "").strip().lower().replace("-", "_")


def compare_tag60_gt_sys(
    action: Dict[str, Any],
    wire60: Optional[str],
) -> Tuple[bool, list, str]:
    """
    Soft Tag 60 check: wire TransactTime must be greater than (system UTC - grace).

    Used for future TOE (e.g. SYSDATETIME()+800ms) where exact equality is not required.
    Grace (``tag60_gt_sys_grace_seconds``, default 60) absorbs sleep/processing delay so
    wire written as now+800ms still passes when verified ~N seconds later.
    """
    product = str(action.get("tag60_product") or "CA").upper()
    trade_date = str(action.get("trade_date") or DEFAULT_TRADE_DATE)
    tm_et = str(action.get("tm_execution_et") or action.get("tm_execution") or "")
    try:
        grace = float(action.get("tag60_gt_sys_grace_seconds", 60))
    except (TypeError, ValueError):
        grace = 60.0
    now_utc = datetime.now(UTC_ZONE)
    threshold = now_utc - timedelta(seconds=max(0.0, grace))
    wire_dt = parse_tag60_wire_to_utc(wire60)
    mismatches: list = []
    if wire_dt is None:
        mismatches.append(("60", f"> sysUTC-{grace:.0f}s", wire60))
        reason = f"Tag 60: cannot parse wire={wire60!r}; need UTC datetime > system time"
        passed = False
    elif wire_dt > threshold:
        passed = True
        reason = ""
    else:
        mismatches.append(("60", f"> {threshold.isoformat()}", wire60))
        reason = (
            f"Tag 60: wire={wire60!r} ({wire_dt.isoformat()}) "
            f"not > system time (threshold={threshold.isoformat()}, "
            f"now={now_utc.isoformat()}, grace_s={grace})"
        )
        passed = False
    expected_utc = f"gt_sys (>{threshold.strftime('%Y%m%d-%H:%M:%S')} UTC, grace={grace:.0f}s)"
    verdict = format_tag60_verdict_message(
        passed=passed,
        tm_execution_et=tm_et or "NOW+800MS (soft gt_sys)",
        trade_date=trade_date,
        expected_utc=expected_utc,
        actual=wire60,
        product=product,
        reason=reason,
    )
    return passed, mismatches, verdict


def compare_tag60_lt_sys(
    action: Dict[str, Any],
    wire60: Optional[str],
) -> Tuple[bool, list, str]:
    """
    Soft Tag 60 check: wire TransactTime must be less than system UTC (past TOE).

    Used for past TOE (e.g. SYSDATETIME()-800ms / -5s / -1min / -1h).
    Optional ``tag60_lt_sys_grace_seconds`` (default 0) widens to wire < now+grace.
    """
    product = str(action.get("tag60_product") or "CA").upper()
    trade_date = str(action.get("trade_date") or DEFAULT_TRADE_DATE)
    tm_et = str(action.get("tm_execution_et") or action.get("tm_execution") or "")
    try:
        grace = float(
            action.get(
                "tag60_lt_sys_grace_seconds",
                action.get("tag60_gt_sys_grace_seconds", 0),
            )
        )
    except (TypeError, ValueError):
        grace = 0.0
    now_utc = datetime.now(UTC_ZONE)
    threshold = now_utc + timedelta(seconds=max(0.0, grace))
    wire_dt = parse_tag60_wire_to_utc(wire60)
    mismatches: list = []
    if wire_dt is None:
        mismatches.append(("60", f"< sysUTC", wire60))
        reason = f"Tag 60: cannot parse wire={wire60!r}; need UTC datetime < system time"
        passed = False
    elif wire_dt < threshold:
        passed = True
        reason = ""
    else:
        mismatches.append(("60", f"< {threshold.isoformat()}", wire60))
        reason = (
            f"Tag 60: wire={wire60!r} ({wire_dt.isoformat()}) "
            f"not < system time (threshold={threshold.isoformat()}, "
            f"now={now_utc.isoformat()}, grace_s={grace})"
        )
        passed = False
    expected_utc = f"lt_sys (<{threshold.strftime('%Y%m%d-%H:%M:%S')} UTC, grace={grace:.0f}s)"
    verdict = format_tag60_verdict_message(
        passed=passed,
        tm_execution_et=tm_et or "NOW-offset (soft lt_sys)",
        trade_date=trade_date,
        expected_utc=expected_utc,
        actual=wire60,
        product=product,
        reason=reason,
    )
    return passed, mismatches, verdict


def compare_tag60_expected_tags(
    action: Dict[str, Any],
    exp_compare: Dict[str, Optional[str]],
) -> Tuple[bool, list, str]:
    """Compare expected_tags (Tag 60 UTC) vs wire; return (passed, mismatches, verdict_message)."""
    actual60 = exp_compare.get("60")
    mode = _tag60_compare_mode(action)
    if mode in ("gt_sys", "gt_sysdatetime", "after_sys", "greater_than_sys", "gt_now"):
        return compare_tag60_gt_sys(action, actual60)
    if mode in ("lt_sys", "lt_sysdatetime", "before_sys", "less_than_sys", "lt_now"):
        return compare_tag60_lt_sys(action, actual60)

    expected_tags = action.get("expected_tags") or {}
    if not isinstance(expected_tags, dict) or not expected_tags:
        return True, [], ""
    product = str(action.get("tag60_product") or "CA").upper()
    trade_date = str(action.get("trade_date") or DEFAULT_TRADE_DATE)
    tm_et = str(action.get("tm_execution_et") or action.get("tm_execution") or "")
    expected_utc = str(action.get("tag60_expected_utc") or expected_tags.get("60", ""))
    mismatches: list = []
    for k, expected in expected_tags.items():
        key = str(k)
        actual = exp_compare.get(key)
        exp_s = str(expected).strip()
        if action.get("tag60_et_to_utc") and key == "60":
            if expected_tag_matches_wire(exp_s, actual, product=product):
                continue
        elif exp_s.upper() == "BLANK":
            act_s = "" if actual is None else str(actual).strip()
            if act_s == "":
                continue
        elif actual is not None and str(actual).strip() == exp_s:
            continue
        mismatches.append((key, exp_s if key == "60" else expected, actual))
    passed = len(mismatches) == 0
    reason = ""
    if not passed:
        reason = "; ".join(
            f"Tag {k}: expected={exp!r}, wire={act!r}" for k, exp, act in mismatches
        )
    verdict = format_tag60_verdict_message(
        passed=passed,
        tm_execution_et=tm_et,
        trade_date=trade_date,
        expected_utc=expected_utc,
        actual=actual60,
        product=product,
        reason=reason,
    )
    return passed, mismatches, verdict


def format_tag60_verdict_message(
    *,
    passed: bool,
    tm_execution_et: str,
    trade_date: str,
    expected_utc: str,
    actual: Optional[str],
    product: str,
    reason: str = "",
) -> str:
    status = "PASS" if passed else "FAIL"
    lines = [
        f"tm_execution Tag 60: {status}",
        f"  ET source: {trade_date} {tm_execution_et} (America/New_York)",
        f"  Expected UTC ({product}): {expected_utc or '(empty)'}",
        f"  Wire Tag 60: {actual if actual is not None else 'NOT FOUND'}",
    ]
    if not passed and reason:
        lines.append(f"  Reason: {reason}")
    return "\n".join(lines)
