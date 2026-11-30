import json
import os
import sys
import pyodbc
import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple, Optional
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

_HELPER_SCRIPTS_DIR = Path(__file__).resolve().parent / "helper_Scripts"
if _HELPER_SCRIPTS_DIR.is_dir() and str(_HELPER_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_HELPER_SCRIPTS_DIR))

try:
    import paramiko
    HAS_PARAMIKO = True
except ImportError:
    HAS_PARAMIKO = False

from gateway_log_verify import (
    execute_llm_gateway_log_summary,
    execute_python_gateway_log_summary,
    execute_verify_gateway_log_patterns,
    execute_verify_gateway_logs_clean,
)
from linux_ssh import run_linux_command
from windows_local_commands import execute_windows_local_command
from gem_regression_excel_result import (
    begin_excel_k_step,
    clear_gem_regression_lp_rows,
    collect_excel_k_rows_from_steps,
    finish_excel_k_step,
    record_excel_k_assert,
    write_gem_regression_k_results,
)
from toe_excel_result import (
    begin_toe_excel_run,
    record_toe_details_from_select,
    record_toe_log_tags,
    write_toe_excel_jk_once,
)
from notify_trace_testing_bot import emit_runner_result
from trace_stress_logging import (
    TeeStdout,
    bind_session_console_log,
    configure_dual_handlers,
    emit_session_banner,
    log_step_frame,
    log_chunked as trace_log_chunked,
    make_stars_run_id,
    make_trace_formatter,
    discover_json_testcase_files,
    discover_input_testcase_files,
    resolve_testcase_files_from_cli,
    describe_step_actions,
    format_json_run_plan_lines,
    summarize_json_testcase,
    archive_processed_testcase,
    ensure_input_dirs,
    peek_testcase_stars_id,
    register_session_tee,
    remove_stale_per_json_case_logs,
    ensure_console_utf8,
    safe_stars_id_for_log_filename,
    set_trace_run_id,
    suite_complete_details_log_name,
    suite_console_log_name,
    per_json_case_log_dir,
    json_file_log_stem,
    STRESS_INPUT_DIR,
    STRESS_LOG_DIR_CA,
)

try:
    from llm_commission_validation import (
        validate_commission_with_llm,
        classify_commission_llm_verdict,
        format_verification_run_summary,
        apply_llm_pass_fail_log_suffix,
        remove_stale_llm_commission_sidecar,
        load_spec,
        OLLAMA_BASE_URL,
        MODEL_STAGE1,
        DEFAULT_SPEC_PATH,
    )
    HAS_LLM_COMMISSION = True
except ImportError:
    HAS_LLM_COMMISSION = False
    validate_commission_with_llm = None  # type: ignore[assignment]
    classify_commission_llm_verdict = None  # type: ignore[assignment]
    format_verification_run_summary = None  # type: ignore[assignment]
    apply_llm_pass_fail_log_suffix = None  # type: ignore[assignment]
    remove_stale_llm_commission_sidecar = None  # type: ignore[assignment]
    load_spec = None  # type: ignore[assignment]


def sanitize_for_logging(text: str) -> str:
    """Removes or replaces Unicode characters that may cause encoding issues in log files."""
    # Replace common Unicode characters with ASCII equivalents
    replacements = {
        '✅': '[PASS]',
        '❌': '[FAIL]',
        '🕒': '[TIME]',
        '→': '->',
        '←': '<-',
        '↑': '^',
        '↓': 'v',
    }
    result = text
    for unicode_char, ascii_replacement in replacements.items():
        result = result.replace(unicode_char, ascii_replacement)
    return result


def setup_logger(log_file_path: str) -> logging.Logger:
    """Structured log file + console, with ***_<run_id>_*** prefix (run id from set_trace_run_id)."""
    logger = logging.getLogger(__name__)
    logger.setLevel(logging.INFO)
    configure_dual_handlers(logger, log_file_path)
    return logger


_LOG_LINE_MAX = 10000


def _log_chunked(log: logging.Logger, prefix: str, text: str, level: int = logging.INFO) -> None:
    """Write long strings to the log in chunks with clear BEGIN/END borders."""
    trace_log_chunked(log, sanitize_for_logging, prefix, text or "", level=level, max_chunk=_LOG_LINE_MAX)


def _safe_log_stem(path: Path) -> str:
    stem = path.stem if path.suffix else path.name
    return re.sub(r'[^A-Za-z0-9._-]+', '_', stem).strip('_') or 'Unknown'


_FIX_TAGS_FOR_LLM = ("54", "12", "13", "22034", "22016")
_FIX_TAG_LABELS = {
    "54": "Side (Buy/Sell indicator)",
    "12": "Commission",
    "13": "CommType",
    "22034": "NoRemunerationIndicator",
    "22016": "TradingMarketIndicator",
}


def _log_fix_tag_trade_context_for_llm(
    log: logging.Logger, log_prefix: str, step_id: str, trade_context: Dict[str, Any]
) -> None:
    """
    When JSON trade_context uses FIX-focused validation (fix_tag_values, validation_scope),
    emit clear log + console lines for tags 54, 12, 13, 22034, 22016 — flat or per-message nested maps.
    If reporting_rule_zero_commission is set, missing Tag 12 is logged as omitted-when-zero (no missing-tag warning).
    If reporting_rule_ts_no_22016 is set, missing Tag 22016 in fix_tag_values is logged as omitted for TS (no 22016 warning).
    """
    scope = trade_context.get("validation_scope")
    if isinstance(scope, str) and scope.strip():
        line = f"{log_prefix} Step {step_id}: LLM validation_scope: {scope.strip()}"
        log.info(sanitize_for_logging(line))
        print(line)
    zero_comm_rule = trade_context.get("reporting_rule_zero_commission")
    if isinstance(zero_comm_rule, str) and zero_comm_rule.strip():
        zline = f"{log_prefix} Step {step_id}: reporting_rule_zero_commission: {zero_comm_rule.strip()}"
        log.info(sanitize_for_logging(zline))
        print(zline)
    omit_zero_tag12 = bool(zero_comm_rule and str(zero_comm_rule).strip())
    omit_ts_22016 = bool(str(trade_context.get("reporting_rule_ts_no_22016") or "").strip())
    ofr = trade_context.get("outbound_fix_tag_requirements")
    if isinstance(ofr, str) and ofr.strip():
        oline = f"{log_prefix} Step {step_id}: outbound_fix_tag_requirements: {ofr.strip()}"
        log.info(sanitize_for_logging(oline))
        print(oline)
    ts_no = trade_context.get("reporting_rule_ts_no_22016")
    if isinstance(ts_no, str) and ts_no.strip():
        tline = f"{log_prefix} Step {step_id}: reporting_rule_ts_no_22016: {ts_no.strip()}"
        log.info(sanitize_for_logging(tline))
        print(tline)
    outbound = trade_context.get("fix_outbound_context")
    if isinstance(outbound, str) and outbound.strip():
        log.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: fix_outbound_context: {outbound.strip()}"))
    ftv = trade_context.get("fix_tag_values")
    if not isinstance(ftv, dict) or not ftv:
        line = (
            f"{log_prefix} Step {step_id}: fix_tag_values missing or empty — "
            "cannot list JSON-declared values for tags 54 / 12 / 13 / 22034 / 22016 "
            "(see llm_validate_commission MICRO block for JSON tag summary)"
        )
        log.info(sanitize_for_logging(line))
        print(line)
        return

    def _emit(group: str, m: Dict[str, Any]) -> None:
        parts = []
        missing = []
        for tid in _FIX_TAGS_FOR_LLM:
            v = m.get(tid)
            if v is None:
                v = m.get(str(tid))
            label = _FIX_TAG_LABELS[tid]
            if v is None:
                if omit_zero_tag12 and tid == "12":
                    parts.append(f"{tid} ({label})=<omitted when zero>")
                    continue
                if omit_ts_22016 and tid == "22016":
                    parts.append(f"{tid} ({label})=<omitted TS (no TradingMarketIndicator on wire)>")
                    continue
                missing.append(tid)
                parts.append(f"{tid} ({label})=<missing>")
            else:
                parts.append(f"{tid} ({label})={v}")
        msg = f"{log_prefix} Step {step_id}: LLM FIX focus [{group}]: " + " | ".join(parts)
        log.info(sanitize_for_logging(msg))
        print(msg)
        v13 = m.get("13")
        if v13 is None or (isinstance(v13, str) and not str(v13).strip()):
            t13 = (
                f"{log_prefix} Step {step_id}: Tag 13 (CommType) in [{group}]: NOT built in JSON map "
                "(key missing or empty) — does not assert a CommType outbound from testcase JSON"
            )
        else:
            t13 = (
                f"{log_prefix} Step {step_id}: Tag 13 (CommType) in [{group}]: built in JSON — "
                f"value={str(v13).strip()!r}"
            )
        log.info(sanitize_for_logging(t13))
        print(t13)
        if missing:
            log.warning(
                sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: fix_tag_values missing tags {missing} in [{group}]"
                )
            )

    sample_val = next(iter(ftv.values()), None)
    if isinstance(sample_val, dict) and any(
        k in sample_val for k in _FIX_TAGS_FOR_LLM
    ):
        for group_name, tag_map in ftv.items():
            if isinstance(tag_map, dict):
                _emit(str(group_name), tag_map)
    else:
        _emit("outbound", ftv)


def _sleep_with_minute_heartbeats(seconds: float, log_prefix: str, step_id: str) -> None:
    """Sleep in segments and log at least once per minute of wall time (activity heartbeat)."""
    log = logging.getLogger(__name__)
    total = float(seconds)
    if total <= 0:
        return
    if total < 60:
        time.sleep(total)
        log.info(
            sanitize_for_logging(
                f'{log_prefix} Step {step_id}: sleep {total:.0f}s completed (no intermediate minute ticks)'
            )
        )
        return
    end = time.monotonic() + total
    interval = 60.0
    tick = 0
    while True:
        now = time.monotonic()
        remaining = end - now
        if remaining <= 0:
            break
        nap = min(interval, remaining)
        time.sleep(nap)
        tick += 1
        elapsed = total - max(0.0, end - time.monotonic())
        log.info(
            sanitize_for_logging(
                f'{log_prefix} Step {step_id}: sleep heartbeat tick {tick} '
                f'(~{elapsed:.0f}s of {total:.0f}s elapsed, ~{max(0.0, end - time.monotonic()):.0f}s left)'
            )
        )


def _sanitize_filename(name: str) -> str:
    """Make safe filename from testcase/stars id."""
    value = (name or "Unknown").strip()
    value = re.sub(r'[\\/:*?"<>|]+', "_", value)
    return value or "Unknown"


def calculate_dates() -> Tuple[str, str]:
    """Calculates yesterday midnight and current timestamp."""
    today = datetime.now()
    yesterday = today - timedelta(days=1)
    yesterday_str = yesterday.strftime("%Y-%m-%d")
    midnight_yesterday = f"{yesterday_str} 00:00:00.0000000"
    current_timestamp = today.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    
    print(f"🕒 Core Dates -> Yesterday (Midnight): {midnight_yesterday}")
    logger.info(sanitize_for_logging(f"Core Dates -> Yesterday (Midnight): {midnight_yesterday}"))
    
    return midnight_yesterday, current_timestamp


def parse_sql_values(values_str: str) -> List[str]:
    """Parses comma-separated values from SQL VALUES clause, handling quotes and nested structures."""
    values = []
    current_value = ""
    in_quotes = False
    quote_char = None
    paren_depth = 0
    i = 0
    
    while i < len(values_str):
        char = values_str[i]
        
        # Handle quote characters
        if char in ("'", '"'):
            # Check for escaped quote
            if i > 0 and values_str[i-1] == '\\':
                current_value += char
            elif not in_quotes:
                in_quotes = True
                quote_char = char
                current_value += char
            elif char == quote_char:
                in_quotes = False
                quote_char = None
                current_value += char
            else:
                current_value += char
        
        # Handle parentheses
        elif char == '(' and not in_quotes:
            paren_depth += 1
            current_value += char
        elif char == ')' and not in_quotes:
            paren_depth -= 1
            current_value += char
        
        # Handle comma (value separator)
        elif char == ',' and not in_quotes and paren_depth == 0:
            values.append(current_value.strip())
            current_value = ""
        
        else:
            current_value += char
        
        i += 1
    
    # Add the last value
    if current_value.strip():
        values.append(current_value.strip())
    
    return values


def strip_invalid_trade_insert_columns(sql_statement: str) -> str:
    """Drop columns not on trade tables (e.g. leftover template fields like dt_eff_price)."""
    drop = {"dt_eff_price"}
    table_match = re.search(
        r"\bINSERT\s+INTO\s+(trace_trades(?:_athena)?)\b",
        sql_statement,
        re.IGNORECASE,
    )
    if not table_match:
        return sql_statement
    table_name = table_match.group(1)
    col_match = re.search(
        rf"INSERT\s+INTO\s+{re.escape(table_name)}\s*\(([^)]+)\)\s*VALUES",
        sql_statement,
        re.IGNORECASE | re.DOTALL,
    )
    values_match = re.search(r"VALUES\s*\((.+)\)\s*;?\s*$", sql_statement, re.IGNORECASE | re.DOTALL)
    if not col_match or not values_match:
        return sql_statement
    columns = [c.strip() for c in col_match.group(1).split(",")]
    values = parse_sql_values(values_match.group(1).rstrip(";").strip())
    if len(columns) != len(values):
        return sql_statement
    kept_cols: List[str] = []
    kept_vals: List[str] = []
    removed: List[str] = []
    for col, val in zip(columns, values):
        name = col.strip().strip('"').strip("'").strip("`").strip("[]")
        if name.lower() in drop:
            removed.append(name)
            continue
        kept_cols.append(col.strip())
        kept_vals.append(val)
    if not removed:
        return sql_statement
    logger.warning(
        sanitize_for_logging(
            f"Stripped invalid INSERT column(s) from {table_name} SQL: {', '.join(removed)}"
        )
    )
    return (
        f"INSERT INTO {table_name} ("
        + ",".join(kept_cols)
        + ") VALUES ("
        + ", ".join(kept_vals)
        + ");"
    )


def fix_athena_trd_id_null(sql_statement: str) -> str:
    """Fixes NULL values for athena_trd_id column in INSERT statements since it doesn't allow NULLs."""
    # Check if this is an INSERT into trace_trades_athena
    if not re.search(r'\bINSERT\s+INTO\s+trace_trades_athena\b', sql_statement, re.IGNORECASE):
        return sql_statement
    
    try:
        # Find the column list and VALUES clause
        col_match = re.search(r'INSERT\s+INTO\s+\w+\s*\(([^)]+)\)\s*VALUES', sql_statement, re.IGNORECASE | re.DOTALL)
        if not col_match:
            return sql_statement
        
        columns_str = col_match.group(1)
        
        # Find the VALUES clause content
        values_match = re.search(r'VALUES\s*\((.+)\)', sql_statement, re.IGNORECASE | re.DOTALL)
        if not values_match:
            return sql_statement
        
        values_str = values_match.group(1)
        
        # Parse columns
        columns = [col.strip().strip('"').strip("'").strip('`') for col in columns_str.split(',')]
        
        # Parse values using improved parser
        values = parse_sql_values(values_str)
        
        # Ensure we have matching counts
        if len(columns) != len(values):
            logger.warning(f"Column count ({len(columns)}) doesn't match value count ({len(values)}). Using original SQL.")
            return sql_statement
        
        # Find athena_trd_id column index and replace NULL with empty string
        updated_values = []
        for col, val in zip(columns, values):
            col_clean = col.strip().strip('"').strip("'").strip('`')
            
            # Replace NULL for athena_trd_id with empty string (NOT NULL column)
            # Only replace actual NULL, not empty strings which are valid
            if col_clean == 'athena_trd_id' and val.strip().upper() == 'NULL':
                updated_values.append("''")
            else:
                updated_values.append(val)
        
        # Reconstruct SQL statement by replacing the VALUES clause
        # Find the position of VALUES and replace everything from VALUES to the matching closing paren
        values_start = values_match.start()
        # Find the matching closing parenthesis for VALUES
        paren_count = 0
        paren_start = values_match.end() - len(values_match.group(1)) - 1  # Position of opening (
        i = paren_start
        while i < len(sql_statement):
            if sql_statement[i] == '(':
                paren_count += 1
            elif sql_statement[i] == ')':
                paren_count -= 1
                if paren_count == 0:
                    # Found matching closing paren
                    # Join values with comma and space, ensuring proper formatting
                    values_str = ", ".join(updated_values)
                    new_sql = sql_statement[:values_start] + f'VALUES ({values_str})' + sql_statement[i+1:]
                    return new_sql
            i += 1
        
        # Fallback: use regex replacement (may not work for complex nested cases)
        values_str = ", ".join(updated_values)
        new_sql = re.sub(
            r'VALUES\s*\(.+?\)',
            f'VALUES ({values_str})',
            sql_statement,
            flags=re.IGNORECASE | re.DOTALL,
            count=1
        )
        
        return new_sql
    
    except Exception as e:
        logger.warning(f"Error fixing athena_trd_id NULL: {e}. Using original SQL.")
        return sql_statement


def update_sql_with_dates(sql_statement: str, midnight_yesterday: str, current_timestamp: str) -> str:
    """Updates SQL INSERT statements to replace date column values dynamically."""
    # Date columns that should use midnight_yesterday
    date_columns_midnight = {"dt_entr_tran", "dt_entr_trd", "dt_chng_oper", "dt_creation"}
    
    # Date columns that should use current_timestamp
    date_columns_current = {
        "dt_sett_ctrt", "dt_preparation", "dt_eff_factor",
        "dt_ctrl_trace", "trade_activity_date", "trade_execution_datetime"
    }
    
    # Check if this is an INSERT statement
    if not re.search(r'\bINSERT\s+INTO\b', sql_statement, re.IGNORECASE):
        return sql_statement
    
    try:
        # Find the column list and VALUES clause
        # Pattern: INSERT INTO table (col1, col2, ...) VALUES (val1, val2, ...)
        # Match the column list in parentheses before VALUES
        col_match = re.search(r'INSERT\s+INTO\s+\w+\s*\(([^)]+)\)\s*VALUES', sql_statement, re.IGNORECASE | re.DOTALL)
        if not col_match:
            return sql_statement
        
        columns_str = col_match.group(1)
        
        # Find the VALUES clause content
        values_match = re.search(r'VALUES\s*\((.+)\)', sql_statement, re.IGNORECASE | re.DOTALL)
        if not values_match:
            return sql_statement
        
        values_str = values_match.group(1)
        
        # Parse columns
        columns = [col.strip().strip('"').strip("'").strip('`') for col in columns_str.split(',')]
        
        # Find the VALUES clause content - need to handle nested parentheses in CAST statements
        values_start_match = re.search(r'VALUES\s*\(', sql_statement, re.IGNORECASE | re.DOTALL)
        if not values_start_match:
            return sql_statement
        
        values_start_pos = values_start_match.end() - 1  # Position of opening (
        # Find the matching closing parenthesis
        paren_count = 0
        values_end_pos = -1
        i = values_start_pos
        while i < len(sql_statement):
            if sql_statement[i] == '(':
                paren_count += 1
            elif sql_statement[i] == ')':
                paren_count -= 1
                if paren_count == 0:
                    values_end_pos = i
                    break
            i += 1
        
        if values_end_pos == -1:
            return sql_statement
        
        # Extract the VALUES clause content (without the parentheses)
        values_str = sql_statement[values_start_pos + 1:values_end_pos]
        
        # Parse values using improved parser
        values = parse_sql_values(values_str)
        
        # Ensure we have matching counts
        if len(columns) != len(values):
            logger.warning(f"Column count ({len(columns)}) doesn't match value count ({len(values)}). Using original SQL.")
            return sql_statement
        
        # Update values based on column names
        updated_values = []
        for col, val in zip(columns, values):
            col_clean = col.strip().strip('"').strip("'").strip('`')
            
            # Check if value is a CAST statement and update the date inside it
            if col_clean in date_columns_midnight:
                # Check if value is CAST('...' AS datetime2) or CAST('...' AS time)
                cast_match = re.search(r"CAST\s*\(\s*'([^']+)'\s+AS\s+\w+\)", val, re.IGNORECASE)
                if cast_match:
                    # Replace the date inside CAST
                    cast_type = re.search(r"AS\s+(\w+)", val, re.IGNORECASE)
                    cast_type_str = cast_type.group(1) if cast_type else 'datetime2'
                    updated_values.append(f"CAST('{midnight_yesterday}' AS {cast_type_str})")
                else:
                    # Simple quoted value
                    updated_values.append(f"'{midnight_yesterday}'")
            elif col_clean in date_columns_current:
                # Check if value is CAST('...' AS datetime2) or CAST('...' AS time)
                cast_match = re.search(r"CAST\s*\(\s*'([^']+)'\s+AS\s+\w+\)", val, re.IGNORECASE)
                if cast_match:
                    # Replace the date inside CAST
                    cast_type = re.search(r"AS\s+(\w+)", val, re.IGNORECASE)
                    cast_type_str = cast_type.group(1) if cast_type else 'datetime2'
                    updated_values.append(f"CAST('{current_timestamp}' AS {cast_type_str})")
                else:
                    # Simple quoted value
                    updated_values.append(f"'{current_timestamp}'")
            else:
                updated_values.append(val)
        
        # Reconstruct SQL statement by replacing the VALUES clause
        values_str_joined = ", ".join(updated_values)
        new_sql = sql_statement[:values_start_pos + 1] + values_str_joined + sql_statement[values_end_pos:]
        
        return new_sql
    
    except Exception as e:
        logger.warning(f"Error updating SQL with dates: {e}. Using original SQL.")
        return sql_statement


def extract_stars_trade_id(step: Dict[str, Any], all_steps: List[Dict[str, Any]], testcase_id: str) -> str:
    """Extracts stars_trade_id from step metadata, other steps, or derives from testcase_id."""
    # Priority 1: Check if stars_trade_id is specified in step metadata
    if 'stars_trade_id' in step:
        return step['stars_trade_id']
    
    # Priority 2: Try to extract from DELETE/UPDATE/SELECT statements in all steps
    for s in all_steps:
        actions = s.get('actions', [])
        for action in actions:
            if action.get('type', '').lower() == 'sql':
                statement = action.get('statement', '')
                # Look for stars_trade_id in SQL statements
                # Pattern: stars_trade_id='STARS-NEMO-...' or stars_trade_id='STARS-NEMO-...'
                match = re.search(r"stars_trade_id\s*=\s*['\"]([^'\"]+)['\"]", statement, re.IGNORECASE)
                if match:
                    return match.group(1)
    
    # Priority 3: Check if testcase_id is already in STARS-NEMO-... format (e.g., "STARS-NEMO-5.1.2-001")
    if testcase_id and testcase_id.startswith('STARS-NEMO-'):
        return testcase_id
    
    # Priority 4: Derive from testcase_id old format (e.g., "TestCase:5.3.1" -> "STARS-NEMO-5.3.1-001")
    if ':' in testcase_id:
        return f"STARS-NEMO-{testcase_id.split(':')[-1]}-001"
    
    # Fallback: if testcase_id doesn't match any pattern, use it as-is
    return testcase_id


def build_insert_from_cursor(step: Dict[str, Any], all_steps: List[Dict[str, Any]], testcase_id: str, midnight_yesterday: str, current_timestamp: str) -> str:
    """Builds INSERT INTO trace_trades_athena statement from step metadata using cursor data template."""
    title = step.get('title', '')
    
    # Extract parameters from title
    id_ver_fo = 1
    id_sts_trd = 'NEW'
    pr_imnt_trd_trcy = 101
    
    # Parse id_ver_fo from title (e.g., "id_ver_fo=1" or "id_ver_fo=2")
    ver_fo_match = re.search(r'id_ver_fo\s*=\s*(\d+)', title, re.IGNORECASE)
    if ver_fo_match:
        id_ver_fo = int(ver_fo_match.group(1))
    
    # Parse id_sts_trd from title (NEW, CORR, etc.)
    if 'NEW' in title.upper():
        id_sts_trd = 'NEW'
    elif 'CORR' in title.upper():
        id_sts_trd = 'CORR'
        pr_imnt_trd_trcy = 102  # CORR trades use 102
    
    # Extract stars_trade_id using the enhanced extraction function
    stars_trade_id = extract_stars_trade_id(step, all_steps, testcase_id)
    
    # Ensure all numeric variables are integers/floats (not strings)
    # This prevents any string values from being inserted into numeric columns
    id_ver_fo = int(id_ver_fo) if id_ver_fo is not None else 1
    pr_imnt_trd_trcy = int(pr_imnt_trd_trcy) if pr_imnt_trd_trcy is not None else 101
    
    # Ensure string variables are not None (use empty string if None)
    stars_trade_id = stars_trade_id if stars_trade_id is not None else ''
    id_sts_trd = id_sts_trd if id_sts_trd is not None else 'NEW'
    midnight_yesterday = midnight_yesterday if midnight_yesterday is not None else ''
    current_timestamp = current_timestamp if current_timestamp is not None else ''
    
    # Build the INSERT statement using the template format
    # IMPORTANT: Numeric columns (int, numeric) must have unquoted values
    # String columns (varchar, char) must have quoted values
    # DateTime and Time columns use CAST for proper type conversion
    insert_sql = f"""INSERT INTO trace_trades_athena (
    id_firm,
    id_ofc,
    id_ctrl_tran_stars,
    dt_entr_tran,
    athena_trd_id,
    id_tran_stars,
    id_ver_fo,
    stars_trade_id,
    id_scty_jpm,
    id_acc_cpty,
    id_cpty_mpid,
    id_jpm_mpid,
    id_ind_td_ms_sl_il,
    id_sts_trd,
    id_sts_cp_trd,
    pr_imnt_trd_trcy,
    pr_imnt_trd_ent,
    ct_unt_scty_trd,
    am_cfv,
    id_typ_trd_stars,
    id_trade_rel,
    rt_int_ctrt,
    id_typ_imnt_trd,
    id_oper_upd,
    dt_entr_trd,
    dt_sett_ctrt,
    dt_chng_oper,
    reportable,
    id_cpcty_trd,
    product_indicator,
    dt_eff_factor,
    id_spec_trade,
    memo,
    late_ind,
    trace_status,
    id_process,
    tm_execution,
    counterparty_name,
    is_ecn,
    trade_activity_code,
    trade_activity_date,
    trade_comments,
    market_type,
    yield_to_worst,
    spl_proc_flag,
    branch_seq_code,
    ind_no_remuneration,
    trader_desk,
    trade_source,
    security_symbol,
    dt_creation,
    trade_execution_datetime,
    trace_status_dnr
)
VALUES (
    1,
    1,
    'C',
    CAST('{midnight_yesterday}' AS datetime2),
    '',
    1,
    {id_ver_fo},
    '{stars_trade_id}',
    '826802KL6',
    946671,
    'BCAP',
    'JPMS',
    'R',
    '{id_sts_trd}',
    'WIZU',
    {pr_imnt_trd_trcy},
    '00',
    100000.0,
    17250.0,
    'S',
    'N',
    0.956,
    99,
    'web_ope',
    CAST('{midnight_yesterday}' AS datetime2),
    CAST('{current_timestamp}' AS datetime2),
    CAST('{midnight_yesterday}' AS datetime2),
    'Y',
    'P',
    1.0,
    CAST('{current_timestamp}' AS datetime2),
    NULL,
    NULL,
    NULL,
    'DNR',
    281,
    CAST('00:48:05.523523' AS time),
    'cpname',
    'Y',
    4568,
    CAST('{current_timestamp}' AS datetime2),
    'testingca',
    'P1',
    0.0,
    'B',
    NULL,
    'T',
    'tradedesk',
    'tradesource',
    'SYMBOl',
    CAST('{midnight_yesterday}' AS datetime2),
    CAST('{current_timestamp}' AS datetime2),
    NULL
)"""
    
    return insert_sql


def get_database_connection(credentials: Dict[str, str]) -> pyodbc.Connection:
    """Creates a database connection using the provided credentials."""
    try:
        # Extract connection details from credentials
        # Parse the connection URL to extract server and port
        connection_url = credentials.get('connection_url', '')
        
        # Extract server and port from URL or use defaults
        server = credentials.get('server', '192.168.1.14')
        port = credentials.get('port', '1433')
        database = credentials.get('database_name', 'trace_fix')
        username = credentials.get('username', 'sa')
        password = credentials.get('password', '')
        
        # Try to extract from connection_url if it exists
        if connection_url:
            # Parse jdbc URL format: jdbc:sqlserver://server:port;databaseName=dbname
            if 'jdbc:sqlserver://' in connection_url:
                url_part = connection_url.split('jdbc:sqlserver://')[1]
                if ';' in url_part:
                    server_port = url_part.split(';')[0]
                    if ':' in server_port:
                        server, port = server_port.split(':')
                    else:
                        server = server_port
                    
                    # Extract database name
                    if 'databaseName=' in connection_url:
                        db_part = connection_url.split('databaseName=')[1].split(';')[0]
                        database = db_part
        
        # Build connection string
        conn_str = (
            f'DRIVER={{ODBC Driver 18 for SQL Server}};'
            f'SERVER={server};'
            f'DATABASE={database};'
            f'UID={username};'
            f'PWD={password};'
            f'PORT={port};'
            f'TrustServerCertificate=yes'
        )
        
        conn = pyodbc.connect(conn_str)
        return conn
    except pyodbc.Error as e:
        logger.error(f"Error connecting to the database: {e}")
        raise


def _iter_fix_fields_delimited(message: str):
    """Yield (tag_str, value_str) for FIX fields separated by SOH (^A or \\x01).

    Parsing rule: split on ``^A`` (normalized from ``\\x01``). Each segment is exactly
    one ``<tag>=<value>`` pair — i.e. every tag is preceded by a delimiter except the
    first segment (beginning of payload), which may start with optional ``[`` from log
    framing. This avoids false matches like ``12`` inside ``22012=``.
    """
    normalized = message.replace('\x01', '^A')
    for part in normalized.split('^A'):
        if not part.strip():
            continue
        seg = part.lstrip('[').lstrip()
        m = re.match(r'^(\d+)=(.*)$', seg, re.DOTALL)
        if m:
            yield m.group(1), m.group(2)


def _extract_fix_tag_value(message: str, tag: str) -> Optional[str]:
    """Extract FIX tag value from a message with SOH/^A-delimited fields."""
    tag = str(tag)
    for t, v in _iter_fix_fields_delimited(message):
        if t == tag:
            return v.strip()
    return None


def _extract_fix_tag_value_last(message: str, tag: str) -> Optional[str]:
    """Extract last occurrence of FIX tag from a larger text block/window."""
    tag = str(tag)
    last: Optional[str] = None
    for t, v in _iter_fix_fields_delimited(message):
        if t == tag:
            last = v.strip()
    return last


def _assert_values_match(
    expected: Any,
    actual: Any,
    *,
    compare_mode: str = "",
    column: str = "",
) -> bool:
    """String match, or numeric match so Price 110 == 110.00000000000 counts as Pass."""
    exp_s = "" if expected is None else str(expected).strip()
    if actual is None:
        return exp_s.lower() in ("", "none", "null", "blank")
    act_s = str(actual).strip()
    if act_s == exp_s:
        return True
    if exp_s.lower() in ("", "none", "null", "blank") or act_s == "":
        return False
    mode = (compare_mode or "").strip().lower()
    if mode in ("exact", "string"):
        return False
    price_col = str(column).strip().lower() in {"price", "pr_imnt_trd_trcy"}
    use_numeric = mode in ("numeric", "number", "decimal", "price") or price_col or mode in ("", "auto")
    if not use_numeric:
        return False
    try:
        return Decimal(exp_s) == Decimal(act_s)
    except (InvalidOperation, ValueError, TypeError):
        return False


def _fix_expected_tag_value_matches_wire(expected: Any, actual: Optional[str]) -> bool:
    """
    JSON ``expected_tags`` values are compared to extracted FIX wire strings.
    ``Blank`` (case-insensitive) means the tag must be absent or empty on the wire (not built / omitted).
    """
    exp_s = str(expected).strip()
    act_s = "" if actual is None else str(actual).strip()
    if act_s == exp_s:
        return True
    if exp_s.upper() == "BLANK" and act_s == "":
        return True
    return False


def _log_expected_tags_json_vs_wire(
    logger: logging.Logger,
    sanitize_for_logging_fn: Any,
    log_prefix: str,
    step_id: str,
    expected_tags: Dict[str, Any],
    extracted: Dict[str, Optional[str]],
    fix_line: str,
    window: str,
) -> None:
    """
    Log each JSON ``expected_tags`` entry vs the wire (same FIX scope as ``fix_line`` / ``window``).
    Printed right after tag extraction so it appears under the TradeCapture FIX line in logs.
    """
    banner = "*** expected_tags (JSON) vs wire ***"
    print(f"{log_prefix} Step {step_id}: {banner}")
    logger.info(sanitize_for_logging_fn(f"{log_prefix} Step {step_id}: {banner}"))

    def _sort_tag(k: Any) -> Tuple[int, str]:
        sk = str(k).strip()
        try:
            return (int(sk), sk)
        except ValueError:
            return (999999, sk)

    for k in sorted(expected_tags.keys(), key=_sort_tag):
        key = str(k).strip()
        exp_raw = expected_tags[k]
        exp_s = str(exp_raw).strip()
        act = extracted.get(key)
        if act is None or (isinstance(act, str) and act.strip() == ""):
            act = _extract_fix_tag_value_last(window, key) or _extract_fix_tag_value(fix_line, key)
        if act is None or (isinstance(act, str) and str(act).strip() == ""):
            wire_s = "NOT on wire"
        else:
            wire_s = str(act).strip()
        line = f"  Tag {key}:  JSON expected={exp_s!r}  wire={wire_s!r}"
        print(f"{log_prefix} Step {step_id}: {line}")
        logger.info(sanitize_for_logging_fn(f"{log_prefix} Step {step_id}: {line}"))


def _log_wire_fix_commission_tags_gem(
    logger: logging.Logger,
    sanitize_for_logging_fn: Any,
    log_prefix: str,
    step_id: str,
    fix_line: str,
    extracted: Dict[str, Any],
    bs_indicator: Optional[str],
    fix_tag_12_value: Optional[str],
    fix_22016: Optional[str],
) -> None:
    """
    After tag extraction, print FIX-side values for 54, 12, 13, 22034, 22016 (wire / window),
    distinct from JSON ``fix_tag_values``.
    """
    banner = f"{log_prefix} Step {step_id}: *** FIX message (wire) — tags 54, 12, 13, 22034, 22016 ***"
    print(banner)
    logger.info(sanitize_for_logging_fn(banner))
    fl = fix_line or ""
    v54 = _extract_fix_tag_value(fl, "54")
    if v54 is None or (isinstance(v54, str) and not str(v54).strip()):
        v54 = bs_indicator
    ext = extracted if isinstance(extracted, dict) else {}
    v12 = fix_tag_12_value if fix_tag_12_value is not None else ext.get("12")
    v13 = ext.get("13")
    v22034 = ext.get("22034")
    v22016 = fix_22016

    def _one(tag: str, label: str, val: Optional[Any]) -> None:
        s = None if val is None else str(val).strip()
        if not s:
            line = f"{log_prefix} Step {step_id}:   Tag {tag} ({label}): NOT on wire (absent or empty in FIX line / window)"
        else:
            line = f"{log_prefix} Step {step_id}:   Tag {tag} ({label}): on wire value={s!r}"
        print(line)
        logger.info(sanitize_for_logging_fn(line))

    _one("54", "Side / BSIndicator", v54)
    _one("12", "Commission", v12)
    _one("13", "CommType", v13)
    _one("22034", "NoRemunerationIndicator", v22034)
    _one("22016", "TradingMarketIndicator", v22016)


def _fix_wire_value_empty_or_zero(val: Optional[str]) -> bool:
    """True if FIX/XML commission field is absent, blank, or numerically zero."""
    if val is None:
        return True
    s = str(val).strip()
    if not s or s.upper() in ("NOT FOUND", "N/A", "-"):
        return True
    try:
        return abs(float(s.replace(",", ""))) < 1e-12
    except ValueError:
        return False


def _fix_commission_tag_12_not_reported_to_finra(
    fix_tag_12: Optional[str],
    buyer_commission_xml: Optional[str],
    seller_commission_xml: Optional[str],
) -> bool:
    """
    When Commission (FIX Tag 12) is not on the wire (omitted / zero) and XML
    Buyer/Seller commission are also absent/zero, gateways often omit CommType
    (Tag 13). That is not a validation failure vs an expected CommType.
    """
    if not _fix_wire_value_empty_or_zero(fix_tag_12):
        return False
    if not _fix_wire_value_empty_or_zero(buyer_commission_xml):
        return False
    if not _fix_wire_value_empty_or_zero(seller_commission_xml):
        return False
    return True


def _extract_tran_id_from_xml(message: str) -> Optional[str]:
    # Supports both plain XML and encoded XML fragments in logs.
    m = re.search(
        r"(?:<|&lt;)TranID(?:>|&gt;)\s*([^<>&]+?)\s*(?:</|&lt;/)TranID(?:>|&gt;)",
        message,
        re.IGNORECASE,
    )
    if not m:
        # Fallback for partially formatted logs
        m = re.search(r"TranID\s*>\s*([^<\s]+)\s*<\s*/\s*TranID", message, re.IGNORECASE)
    return m.group(1).strip() if m else None


def _extract_bs_indicator_from_xml(message: str) -> Optional[str]:
    m = re.search(
        r"(?:<|&lt;)BSIndicator(?:>|&gt;)\s*([^<>&]+?)\s*(?:</|&lt;/)BSIndicator(?:>|&gt;)",
        message,
        re.IGNORECASE,
    )
    if not m:
        m = re.search(r"BSIndicator\s*>\s*([^<\s]+)\s*<\s*/\s*BSIndicator", message, re.IGNORECASE)
    return m.group(1).strip() if m else None


def _extract_xml_field(message: str, field_name: str) -> Optional[str]:
    m = re.search(
        rf"(?:<|&lt;){re.escape(field_name)}(?:>|&gt;)\s*([^<>&]*?)\s*(?:</|&lt;/){re.escape(field_name)}(?:>|&gt;)",
        message,
        re.IGNORECASE,
    )
    if not m:
        m = re.search(
            rf"{re.escape(field_name)}\s*>\s*([^<\s]+)\s*<\s*/\s*{re.escape(field_name)}",
            message,
            re.IGNORECASE,
        )
    return m.group(1).strip() if m else None


def _fetch_fix_trade_report_id(cursor: pyodbc.Cursor, stars_reference_id: str, tran_id: Any) -> Optional[str]:
    """Fetch FixTradeReportID from TRACE_DETAILS for given StarsReferenceID + TranID."""
    candidate_queries = [
        "SELECT TOP 1 FixTradeReportID FROM TRACE_DETAILS WHERE StarsReferenceID=? AND TranID=? ORDER BY FixTradeReportID DESC",
        "SELECT TOP 1 fix_trade_report_id FROM TRACE_DETAILS WHERE StarsReferenceID=? AND TranID=? ORDER BY fix_trade_report_id DESC",
        "SELECT TOP 1 FixTradeReportID FROM TRACE_DETAILS WHERE starsreferenceid=? AND tranid=? ORDER BY FixTradeReportID DESC",
        "SELECT TOP 1 fix_trade_report_id FROM TRACE_DETAILS WHERE starsreferenceid=? AND tranid=? ORDER BY fix_trade_report_id DESC",
    ]
    for q in candidate_queries:
        try:
            cursor.execute(q, stars_reference_id, tran_id)
            row = cursor.fetchone()
            if row and row[0] is not None:
                return str(row[0]).strip()
        except Exception:
            continue
    return None


def _fix_trade_report_id_from_query_row(row: Any) -> Optional[str]:
    if not isinstance(row, dict):
        return None
    for k in ("FixTradeReportID", "fix_trade_report_id"):
        v = row.get(k)
        if v is not None and str(v).strip():
            return str(v).strip()
    for ck, cv in row.items():
        if str(ck).lower().replace("_", "") == "fixtradereportid":
            if cv is not None and str(cv).strip():
                return str(cv).strip()
    return None


def _query_step_row_index(action: Dict[str, Any], n_rows: int) -> int:
    if n_rows <= 0:
        return 0
    try:
        ri = int(action.get("query_step_row", 0) or 0)
    except (TypeError, ValueError):
        ri = 0
    return max(0, min(ri, n_rows - 1))


def _resolve_fix_trade_report_id_for_verify(
    action: Dict[str, Any],
    cursor: pyodbc.Cursor,
    query_results: Optional[Dict[str, Any]],
    *,
    stars_reference_id: str,
    id_ver_fo: Any,
    use_fix_trade_report_id: bool,
) -> Optional[str]:
    raw = action.get("fix_trade_report_id")
    if raw is not None and str(raw).strip():
        return str(raw).strip()
    qsid = action.get("query_step_id")
    if qsid is not None and query_results is not None:
        sid = str(qsid)
        rows = query_results.get(sid)
        if rows is None:
            try:
                rows = query_results.get(int(sid))
            except (TypeError, ValueError):
                rows = None
        if isinstance(rows, list) and rows:
            ri = _query_step_row_index(action, len(rows))
            got = _fix_trade_report_id_from_query_row(rows[ri])
            if got:
                return got
    if use_fix_trade_report_id and id_ver_fo is not None:
        return _fetch_fix_trade_report_id(cursor, str(stars_reference_id), id_ver_fo)
    return None


def _sort_steps_for_execution(steps: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Sort steps for execution when any step defines ``execution_order``; else preserve JSON order."""

    def _rank(step: Dict[str, Any]) -> int:
        eo = step.get("execution_order")
        if eo is not None and str(eo).strip() != "":
            try:
                return int(eo)
            except (TypeError, ValueError):
                pass
        raw = step.get("step_id")
        if raw is None or str(raw).strip() == "":
            return 1 << 30
        s = str(raw).strip()
        if s.isdigit():
            return int(s)
        m = re.match(r"^(\d+)", s)
        if m:
            return int(m.group(1))
        return 1 << 29

    if not isinstance(steps, list):
        return []
    if not any(isinstance(s, dict) and "execution_order" in s for s in steps):
        return list(steps)
    return sorted(steps, key=lambda s: (_rank(s), str(s.get("step_id") or "")))


def execute_action(action: Dict[str, Any], cursor: pyodbc.Cursor, testcase_id: str, step_id: str,
                   midnight_yesterday: str = None, current_timestamp: str = None,
                   query_results: Optional[Dict] = None, json_filename: str = '',
                   ollama_config: Optional[Dict[str, Any]] = None,
                   linux_credentials: Optional[Dict[str, Any]] = None,
                   run_state: Optional[Dict[str, Any]] = None) -> Optional[List[Dict]]:
    """Executes a single action from the JSON. Returns query results for SELECT statements."""
    action_type = action.get('type', '')
    # Shorthand: { "print": "..." } or { "linux_command": "..." } without explicit "type"
    if not (action_type and str(action_type).strip()):
        if 'print' in action and isinstance(action.get('print'), str):
            action_type = 'print'
        elif 'linux_command' in action:
            cmd = action.get('linux_command')
            if isinstance(cmd, str) and cmd.strip():
                action_type = 'linux'
        elif action.get('windows_command') or action.get('windows_bat'):
            action_type = 'windows'

    # Create prefix for log messages with JSON filename
    log_prefix = f"[{json_filename} - {testcase_id}]" if json_filename else f"[{testcase_id}]"
    
    # Handle missing or empty action type
    if not action_type:
        error_msg = f"{log_prefix} Step {step_id}: Action type is missing or empty"
        logger.error(sanitize_for_logging(error_msg))
        print(f"❌ {error_msg}")
        raise ValueError(error_msg)
    
    action_type = str(action_type).lower().strip()
    
    if action_type == 'sql':
        statement = action.get('statement', '')
        if statement:
            try:
                # Update SQL statement with dynamic dates if provided
                if midnight_yesterday and current_timestamp:
                    statement = update_sql_with_dates(statement, midnight_yesterday, current_timestamp)
                statement = strip_invalid_trade_insert_columns(statement)
                
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Executing SQL: {statement}"))
                cursor.execute(statement)
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: SQL executed successfully"))
            except pyodbc.Error as e:
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: SQL execution failed: {e}"))
                raise
        return None
    
    elif action_type == 'commit':
        try:
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Committing transaction"))
            cursor.connection.commit()
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Transaction committed successfully"))
        except pyodbc.Error as e:
            logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: Commit failed: {e}"))
            raise
        return None
    
    elif action_type == 'rollback':
        try:
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Rolling back transaction"))
            cursor.connection.rollback()
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Transaction rolled back successfully"))
            print(f"{log_prefix} Step {step_id}: Transaction rolled back")
        except pyodbc.Error as e:
            logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: Rollback failed: {e}"))
            raise
        return None
    
    elif action_type == 'select':
        statement = action.get('statement', '')
        if statement:
            try:
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Executing SELECT: {statement}"))
                cursor.execute(statement)
                
                # Fetch column names
                columns = [column[0] for column in cursor.description] if cursor.description else []
                
                # Fetch all rows
                rows = cursor.fetchall()
                
                # Convert to list of dictionaries
                results = []
                for row in rows:
                    row_dict = {}
                    for i, col in enumerate(columns):
                        row_dict[col] = row[i]
                    results.append(row_dict)
                
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: SELECT returned {len(results)} row(s)"))
                print(f"{log_prefix} Step {step_id}: SELECT returned {len(results)} row(s)")
                
                # Store results for assert to use
                if query_results is not None:
                    query_results[step_id] = results
                
                if run_state is not None and results:
                    from commission_cases_workbook import store_commission_workbook_select_snapshot

                    store_commission_workbook_select_snapshot(run_state, results[0])
                    record_toe_details_from_select(run_state, results)

                # Print results for visibility
                if results:
                    print(f"{log_prefix} Step {step_id}: Results:")
                    for i, row in enumerate(results, 1):
                        print(f"  Row {i}: {row}")
                        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Row {i}: {row}"))
                else:
                    print(f"{log_prefix} Step {step_id}: Results: (no records)")
                    if columns:
                        print(f"  Columns: {columns}")
                        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Columns: {columns}"))
                
                return results
            except pyodbc.Error as e:
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: SELECT execution failed: {e}"))
                raise
        return None
    
    elif action_type in ('assert', 'compare'):
        column = action.get('column', '')
        expected = action.get('expected', '')
        result_type = action.get('result', 'PASS_IF_MATCH_ELSE_FAIL')
        compare_mode = str(action.get('compare_mode') or action.get('normalize') or '').strip().lower()
        
        if not query_results or step_id not in query_results:
            error_msg = f"{log_prefix} Step {step_id}: No query results available for assertion"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            if run_state is not None:
                run_state['has_failures'] = True
                run_state.setdefault("python_failed", []).append(
                    f"step {step_id} assert/compare: no query results for assertion"
                )
                record_excel_k_assert(run_state, False, "no query results")
            return None
        
        results = query_results[step_id]
        
        if not results:
            error_msg = f"{log_prefix} Step {step_id}: No rows returned for assertion on column '{column}'"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            if run_state is not None:
                run_state['has_failures'] = True
                run_state.setdefault("python_failed", []).append(
                    f"step {step_id} assert/compare: no rows for column '{column}'"
                )
                field = column or "query"
                record_excel_k_assert(run_state, False, f"{field}: no rows")
            return None
        
        # Check first row (or all rows if needed)
        passed = False
        actual_values = []
        
        for row in results:
            if column in row:
                actual_value = row[column]
                actual_values.append(actual_value)
                if _assert_values_match(
                    expected,
                    actual_value,
                    compare_mode=compare_mode,
                    column=column,
                ):
                    passed = True
                    break
        
        if passed:
            success_msg = f"{log_prefix} Step {step_id}: PASS - Column '{column}' matched expected '{expected}'"
            logger.info(sanitize_for_logging(success_msg))
            print(success_msg)
            if run_state is not None:
                run_state.setdefault("python_passed", []).append(
                    f"step {step_id} assert/compare: column '{column}' == '{expected}'"
                )
                record_excel_k_assert(run_state, True)
        else:
            if actual_values:
                actual_str = ', '.join([str(v) for v in actual_values])
                fail_detail = f"{column}: expected '{expected}' got '{actual_str}'"
            else:
                actual_str = 'N/A'
                fail_detail = f"{column}: not in query result (expected '{expected}')"
            error_msg = f"{log_prefix} Step {step_id}: FAIL - Column '{column}' expected '{expected}' but got '{actual_str}'"
            logger.error(sanitize_for_logging(error_msg))
            print(error_msg)
            if run_state is not None:
                run_state['has_failures'] = True
                run_state.setdefault("python_failed", []).append(
                    f"step {step_id} assert/compare: column '{column}' expected '{expected}' got '{actual_str}'"
                )
                record_excel_k_assert(run_state, False, fail_detail)
        
        return None
    
    elif action_type in ('sleep', 'wait'):
        seconds = action.get('seconds', action.get('duration', 0))
        try:
            seconds = float(seconds)
            if seconds > 0:
                logger.info(sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: Sleeping for {seconds} seconds "
                    f"(minute heartbeats if >= 60s)"
                ))
                print(f"{log_prefix} Step {step_id}: Sleeping for {seconds} seconds...")
                _sleep_with_minute_heartbeats(seconds, log_prefix, step_id)
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Sleep completed"))
            else:
                logger.warning(sanitize_for_logging(f"{log_prefix} Step {step_id}: Invalid sleep duration: {seconds}"))
        except (ValueError, TypeError) as e:
            logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: Invalid sleep duration: {e}"))
        return None
    
    elif action_type == 'print':
        message = action.get('message', action.get('print', ''))
        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: {message}"))
        print(f"{log_prefix} Step {step_id}: {message}")
        return None
    
    elif action_type == 'llm_validate_commission':
        if not HAS_LLM_COMMISSION:
            error_msg = f"{log_prefix} Step {step_id}: llm_validate_commission requires llm_commission_validation module"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            raise ImportError(error_msg)
        # Resolve trade context: merge TRACE_DETAILS row from query_step_id (query_step_row), explicit keys win
        trade_context = action.get('trade_context')
        if isinstance(trade_context, dict):
            trade_context = dict(trade_context)
        else:
            trade_context = {}
        if action.get('query_step_id') and query_results is not None:
            step_id_for_query = str(action.get('query_step_id'))
            if step_id_for_query in query_results and query_results[step_id_for_query]:
                rows = query_results[step_id_for_query]
                if isinstance(rows, list) and rows:
                    ri = _query_step_row_index(action, len(rows))
                    qrow = rows[ri]
                    if isinstance(qrow, dict):
                        trade_context = {**dict(qrow), **trade_context}
        _log_fix_tag_trade_context_for_llm(logger, log_prefix, step_id, trade_context)
        spec_path = action.get('spec_path')
        path = Path(spec_path) if spec_path else DEFAULT_SPEC_PATH
        _ollama = ollama_config or {}
        model = action.get('model', _ollama.get('model', MODEL_STAGE1))
        base_url = action.get('ollama_base_url', _ollama.get('base_url', OLLAMA_BASE_URL))
        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: LLM commission validation (Ollama {base_url}, model {model})"))
        print(f"{log_prefix} Step {step_id}: Validating commission logic with LLM (comission.md)...")
        timeout_sec = int(action.get('timeout', _ollama.get('timeout', 120)))
        try:
            ctx_json = json.dumps(trade_context, indent=2, default=str)
        except (TypeError, ValueError):
            ctx_json = str(trade_context)
        _log_chunked(logger, f"{log_prefix} Step {step_id}: llm_validate_commission trade_context", ctx_json)
        ok, response = validate_commission_with_llm(
            trade_context=trade_context,
            spec_path=path,
            model=model,
            base_url=base_url,
            log_prefix=log_prefix,
            timeout=timeout_sec,
            logger=logger,
            step_id=str(step_id),
            llm_sidecar_log_dir=STRESS_LOG_DIR_CA,
        )
        print(f"{log_prefix} Step {step_id}: LLM response:\n{response}")
        verdict_ok, verdict_reason = classify_commission_llm_verdict(ok, response)
        logger.info(
            sanitize_for_logging(
                f"{log_prefix} Step {step_id}: LLM validation completed (call_ok={ok}, verdict_pass={verdict_ok}, {verdict_reason})"
            )
        )
        if run_state is not None:
            from commission_cases_workbook import (
                resolve_tran_id_for_llm_workbook,
                resolve_workbook_snapshot_for_tran,
            )

            _tid = resolve_tran_id_for_llm_workbook(action, trade_context)
            _snap_copy = resolve_workbook_snapshot_for_tran(run_state, _tid)
            _ftv = trade_context.get("fix_tag_values") if isinstance(trade_context, dict) else None
            _ht = {str(x).strip() for x in (_snap_copy.get("highlight_tags") or []) if str(x).strip()}
            if isinstance(_ftv, dict) and _ftv:
                _ht |= {str(k).strip() for k in _ftv if str(k).strip()}
            _ht.update({"54", "22034"})
            _snap_copy["highlight_tags"] = sorted(
                _ht, key=lambda z: (int(z) if str(z).isdigit() else 999, str(z))
            )
            run_state.setdefault("llm_runs", []).append(
                {
                    "step_id": step_id,
                    "passed": verdict_ok,
                    "detail": verdict_reason,
                    "call_ok": ok,
                    "response_excerpt": (response or "")[:5000],
                    "tran_id": _tid,
                    "workbook_snapshot": _snap_copy,
                }
            )
        if action.get('fail_on_reject') and ok and response and 'reject' in response.lower():
            err = f"{log_prefix} Step {step_id}: LLM indicated REJECT - {response[:300]}"
            logger.error(sanitize_for_logging(err))
            raise AssertionError(err)
        if not ok:
            logger.warning(sanitize_for_logging(f"{log_prefix} Step {step_id}: Ollama call failed: {(response or '')[:500]}"))
        return None

    elif action_type == 'linux':
        command = (action.get('command') or action.get('linux_command') or '').strip()
        if not command:
            logger.warning(sanitize_for_logging(f"{log_prefix} Step {step_id}: Linux action has no command, skipping"))
            return None
        if not linux_credentials:
            error_msg = f"{log_prefix} Step {step_id}: 'linux' action requires linux_credentials in JSON"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            raise ValueError(error_msg)
        background = action.get('background', False)
        timeout_sec = action.get('timeout')
        if background:
            command = f"nohup {command} > /dev/null 2>&1 &"
            if timeout_sec is None:
                timeout_sec = 15
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Running linux in background (start-and-exit)"))
        # start.sh needs cd + nohup (handled in linux_ssh) and a longer SSH budget
        if timeout_sec is None and any(
            tok in command.lower()
            for tok in ("start.sh", "start_secondary.sh", "start_primary.sh")
        ):
            timeout_sec = 120
        try:
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Running on host: {command}"))
            print(f"{log_prefix} Step {step_id}: Running: {command}")
            stdout, stderr, exit_code = run_linux_command(linux_credentials, command, timeout=timeout_sec or 60)
            if stdout.strip():
                out_preview = stdout.strip()
                print(f"{log_prefix} Step {step_id}: stdout: {out_preview[:500]}")
                _log_chunked(logger, f"{log_prefix} Step {step_id}: linux stdout (full)", out_preview)
            if stderr.strip():
                eprev = stderr.strip()
                logger.warning(sanitize_for_logging(f"{log_prefix} Step {step_id}: stderr (preview 500): {eprev[:500]}"))
                _log_chunked(logger, f"{log_prefix} Step {step_id}: linux stderr (full)", eprev)
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: linux exit_code={exit_code}"))
            combined = f"{stdout}\n{stderr}"
            is_start = any(
                tok in command.lower()
                for tok in ("start.sh", "start_secondary.sh", "start_primary.sh")
            )
            if is_start and ("START_FAILED" in combined or exit_code != 0):
                msg = (
                    f"{log_prefix} Step {step_id}: linux start failed "
                    f"exit_code={exit_code}"
                )
                logger.error(sanitize_for_logging(msg))
                raise RuntimeError(msg + f"\nstdout/stderr:\n{combined[:2000]}")
            if exit_code != 0:
                logger.warning(sanitize_for_logging(f"{log_prefix} Step {step_id}: linux non-zero exit_code={exit_code}"))
        except Exception as e:
            err_msg = str(e).strip() or repr(e)
            logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: Linux command failed: {err_msg}"))
            print(f"❌ {log_prefix} Step {step_id}: Linux command failed: {err_msg}")
            raise
        return None

    elif action_type == 'windows':
        execute_windows_local_command(
            action,
            log_prefix=log_prefix,
            step_id=step_id,
            logger=logger,
            sanitize_for_logging=sanitize_for_logging,
        )
        return None

    elif action_type == 'verify_fix_tags':
        if not linux_credentials:
            error_msg = f"{log_prefix} Step {step_id}: verify_fix_tags requires linux_credentials in JSON"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            raise ValueError(error_msg)
        log_file = action.get('log_file') or "/home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway/logs/trace-gateway.log"
        search_text = action.get('search_text') or "Sending Trace Request message TRADE RESPONSE message"
        required_substrings = action.get('required_substrings') or []
        tags = action.get('tags') or ["12", "13", "22034", "528"]
        sender_tag = str(action.get('sender_tag', '49'))
        sender_not_equals = str(action.get('sender_not_equals', 'FNRA'))
        use_fix_trade_report_id = bool(action.get('use_fix_trade_report_id', False))
        from verify_fix_log_scope import (
            DEFAULT_REQUIRED_SUBSTRING_CONTEXT_LINES_AFTER,
            DEFAULT_REQUIRED_SUBSTRING_CONTEXT_LINES_BEFORE,
            DEFAULT_TAG_EXTRACTION_WINDOW_LINES_AFTER,
            DEFAULT_TAG_EXTRACTION_WINDOW_LINES_BEFORE,
            DEFAULT_TRADE_CAPTURE_ANCHOR_RADIUS_LINES,
            DEFAULT_VERIFY_TAIL_LINES,
            collect_trade_capture_fnra_candidates,
            join_log_window_excluding_received,
            line_is_received_response_message,
            resolve_strict_trade_capture_fnra,
            trade_capture_candidate_matches_fix_report_id,
        )

        tail_lines = int(action.get('tail_lines', DEFAULT_VERIFY_TAIL_LINES))
        fail_on_missing = bool(action.get('fail_on_missing', True))
        timeout_sec = int(action.get('timeout', 60))
        relax_tag13_when_no_commission = bool(action.get('relax_tag13_when_no_commission', True))

        id_ver_fo = action.get('id_ver_fo')
        stars_reference_id = action.get('stars_reference_id', testcase_id)
        fix_trade_report_id = _resolve_fix_trade_report_id_for_verify(
            action,
            cursor,
            query_results,
            stars_reference_id=str(stars_reference_id),
            id_ver_fo=id_ver_fo,
            use_fix_trade_report_id=use_fix_trade_report_id,
        )
        if fix_trade_report_id:
            required_substrings = list(required_substrings) + [fix_trade_report_id]

        command = f"tail -n {tail_lines} {log_file}"
        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Reading log via SSH: {command}"))
        stdout, stderr, exit_code = run_linux_command(linux_credentials, command, timeout=timeout_sec)
        if exit_code != 0:
            err = f"{log_prefix} Step {step_id}: Failed to read log file {log_file} (exit_code={exit_code}) {stderr[:300]}"
            logger.error(sanitize_for_logging(err))
            print(f"❌ {err}")
            raise RuntimeError(err)

        lines = stdout.splitlines()
        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: verify_fix_tags read {len(lines)} lines from {log_file}"))

        strict_trade_capture_fnra = resolve_strict_trade_capture_fnra(action, log_file, search_text)

        req_ctx_before = int(
            action.get(
                "required_substring_context_lines_before",
                DEFAULT_REQUIRED_SUBSTRING_CONTEXT_LINES_BEFORE,
            )
        )
        req_ctx_after = int(
            action.get(
                "required_substring_context_lines_after",
                DEFAULT_REQUIRED_SUBSTRING_CONTEXT_LINES_AFTER,
            )
        )
        win_b = int(
            action.get("log_window_lines_before", DEFAULT_TAG_EXTRACTION_WINDOW_LINES_BEFORE)
        )
        win_a = int(
            action.get("log_window_lines_after", DEFAULT_TAG_EXTRACTION_WINDOW_LINES_AFTER)
        )

        if strict_trade_capture_fnra:
            trade_sentinel = str(
                action.get("trade_capture_sentinel") or "TradeCaptureReport to be sent is"
            )
            dest_substr = str(action.get("fix_dest_compid_substring") or "56=FNRA")
            anchor_radius = int(
                action.get(
                    "trade_capture_anchor_radius_lines",
                    DEFAULT_TRADE_CAPTURE_ANCHOR_RADIUS_LINES,
                )
            )
            indexed_candidates = collect_trade_capture_fnra_candidates(
                lines,
                trade_capture_sentinel=trade_sentinel,
                dest_compid_substring=dest_substr,
                anchor_search_text=str(search_text).strip() or None,
                anchor_radius_lines=anchor_radius,
            )
        else:
            indexed_candidates = [
                (i, ln)
                for i, ln in enumerate(lines)
                if search_text in ln and not line_is_received_response_message(ln)
            ]
            if not indexed_candidates:
                fallback_search = str(
                    action.get("fallback_search_text", "TradeCaptureReport to be sent is")
                )
                indexed_candidates = [
                    (i, ln)
                    for i, ln in enumerate(lines)
                    if fallback_search in ln and not line_is_received_response_message(ln)
                ]
        if required_substrings:
            filtered_candidates = []
            for i, ln in indexed_candidates:
                start = max(0, i - req_ctx_before)
                end = min(len(lines), i + req_ctx_after)
                ctx = join_log_window_excluding_received(lines, start, end)
                if all(str(sub) in ctx for sub in required_substrings):
                    filtered_candidates.append((i, ln))
            indexed_candidates = filtered_candidates
        indexed_candidates = [
            (i, ln)
            for i, ln in indexed_candidates
            if not line_is_received_response_message(ln)
            and (_extract_fix_tag_value(ln, sender_tag) or "").strip().upper()
            != sender_not_equals.upper()
        ]
        if fix_trade_report_id:
            rid_s = str(fix_trade_report_id).strip()
            if rid_s:
                narrowed_571 = [
                    (i, ln)
                    for i, ln in indexed_candidates
                    if trade_capture_candidate_matches_fix_report_id(lines, i, rid_s)
                ]
                if narrowed_571:
                    indexed_candidates = narrowed_571
        logger.info(sanitize_for_logging(
            f"{log_prefix} Step {step_id}: verify_fix_tags candidates={len(indexed_candidates)} search={search_text!r}"
        ))
        if not indexed_candidates:
            logger.warning(
                sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: verify_fix_tags no matching lines "
                    f"(strict_fnra={strict_trade_capture_fnra}, tail_lines={tail_lines}). "
                    f"For trace-gateway.log + TRADE RESPONSE use non-strict mode (auto when unset) "
                    f"or verify_trade_capture_outbound_fnra_only=false."
                )
            )

        window = ""
        fix_line = ""
        extracted = {str(tag): None for tag in tags}
        no_remuneration_indicator = None
        reporting_party_capacity = None
        fix_528_value = None
        bs_indicator = None
        seller_commission = None
        buyer_commission = None
        fix_tag_12_value: Optional[str] = None
        fix_22016: Optional[str] = None
        fix_log_line_for_workbook = ""

        if indexed_candidates:
            line_index, fix_line = indexed_candidates[-1]
            orig_marker_line = lines[line_index]
            if (not strict_trade_capture_fnra) and "TradeCaptureReport to be sent is" not in fix_line:
                start = max(0, line_index - 2)
                end = min(len(lines), line_index + 8)
                for j in range(start, end):
                    if (
                        "TradeCaptureReport to be sent is" in lines[j]
                        and not line_is_received_response_message(lines[j])
                    ):
                        line_index, fix_line = j, lines[j]
                        break
            fix_log_line_for_workbook = fix_line.rstrip()
            if orig_marker_line.rstrip() != fix_line.rstrip():
                fix_log_line_for_workbook = orig_marker_line.rstrip() + "\n" + fix_line.rstrip()
            print(f"{log_prefix} Step {step_id}: Matched log line for tag extraction:")
            print(f"{log_prefix} Step {step_id}: {fix_line}")
            extracted = {str(tag): _extract_fix_tag_value(fix_line, str(tag)) for tag in tags}
            no_remuneration_indicator = _extract_xml_field(fix_line, "NoRemunerationIndicator")
            reporting_party_capacity = _extract_xml_field(fix_line, "ReportingPartyCapacity")
            fix_528_value = _extract_fix_tag_value(fix_line, "528")
            bs_indicator = _extract_fix_tag_value(fix_line, "54")
            if bs_indicator is None:
                bs_indicator = _extract_bs_indicator_from_xml(fix_line)
            if (
                bs_indicator is None
                or no_remuneration_indicator is None
                or reporting_party_capacity is None
                or fix_528_value is None
            ):
                start = max(0, line_index - win_b)
                window = join_log_window_excluding_received(lines, start, line_index + 1)
                if bs_indicator is None:
                    bs_indicator = _extract_bs_indicator_from_xml(window)
                if no_remuneration_indicator is None:
                    no_remuneration_indicator = _extract_xml_field(window, "NoRemunerationIndicator")
                if reporting_party_capacity is None:
                    reporting_party_capacity = _extract_xml_field(window, "ReportingPartyCapacity")
                if fix_528_value is None:
                    fix_528_value = _extract_fix_tag_value(window, "528")
            seller_commission = _extract_xml_field(fix_line, "SellerCommission")
            buyer_commission = _extract_xml_field(fix_line, "BuyerCommission")
            if seller_commission is None or buyer_commission is None:
                start = max(0, line_index - win_b)
                window = join_log_window_excluding_received(lines, start, line_index + 1)
                if seller_commission is None:
                    seller_commission = _extract_xml_field(window, "SellerCommission")
                if buyer_commission is None:
                    buyer_commission = _extract_xml_field(window, "BuyerCommission")
            # Tag fallback: if any FIX tag missing on matched line, scan nearby window
            start = max(0, line_index - win_b)
            end = min(len(lines), line_index + win_a)
            window = join_log_window_excluding_received(lines, start, end)
            fix_22016 = _extract_fix_tag_value_last(window, "22016") or _extract_fix_tag_value_last(
                fix_line, "22016"
            )
            if not strict_trade_capture_fnra:
                fix_22016 = fix_22016 or _extract_fix_tag_value_last(stdout, "22016")
            window_for_comm_12 = window
            _log_chunked(logger, f"{log_prefix} Step {step_id}: verify_fix_tags log_window", window)
            for t in tags:
                k = str(t)
                if extracted.get(k) is None:
                    extracted[k] = _extract_fix_tag_value_last(window, k)
            if not strict_trade_capture_fnra:
                for t in tags:
                    k = str(t)
                    if extracted.get(k) is None:
                        extracted[k] = _extract_fix_tag_value_last(stdout, k)
            fix_tag_12_value = extracted.get("12")
            if fix_tag_12_value is None:
                fix_tag_12_value = _extract_fix_tag_value_last(window_for_comm_12, "12")
            if fix_tag_12_value is None and not strict_trade_capture_fnra:
                fix_tag_12_value = _extract_fix_tag_value_last(stdout, "12")
            # Prefer TranID from XML near the matched FIX line (often appears above it)
            tran_from_xml = _extract_tran_id_from_xml(fix_line)
            if tran_from_xml is None:
                start = max(0, line_index - win_b)
                window = join_log_window_excluding_received(lines, start, line_index + 1)
                tran_from_xml = _extract_tran_id_from_xml(window)
            if tran_from_xml is None:
                # Last fallback: search full stdout up to matched FIX location for nearest TranID
                all_text = "\n".join(
                    ln for ln in lines if not line_is_received_response_message(ln)
                )
                fix_pos = all_text.rfind(fix_line)
                pre_text = all_text[:fix_pos if fix_pos >= 0 else len(all_text)]
                hits = re.findall(
                    r"(?:<|&lt;)TranID(?:>|&gt;)\s*([^<>&]+?)\s*(?:</|&lt;/)TranID(?:>|&gt;)",
                    pre_text,
                    flags=re.IGNORECASE,
                )
                if hits:
                    tran_from_xml = hits[-1].strip()
                if bs_indicator is None:
                    bs_hits = re.findall(
                        r"(?:<|&lt;)BSIndicator(?:>|&gt;)\s*([^<>&]+?)\s*(?:</|&lt;/)BSIndicator(?:>|&gt;)",
                        pre_text,
                        flags=re.IGNORECASE,
                    )
                    if bs_hits:
                        bs_indicator = bs_hits[-1].strip()
                if no_remuneration_indicator is None:
                    nr_hits = re.findall(
                        r"(?:<|&lt;)NoRemunerationIndicator(?:>|&gt;)\s*([^<>&]*?)\s*(?:</|&lt;/)NoRemunerationIndicator(?:>|&gt;)",
                        pre_text,
                        flags=re.IGNORECASE,
                    )
                    if nr_hits:
                        no_remuneration_indicator = nr_hits[-1].strip()
                if reporting_party_capacity is None:
                    rpc_hits = re.findall(
                        r"(?:<|&lt;)ReportingPartyCapacity(?:>|&gt;)\s*([^<>&]*?)\s*(?:</|&lt;/)ReportingPartyCapacity(?:>|&gt;)",
                        pre_text,
                        flags=re.IGNORECASE,
                    )
                    if rpc_hits:
                        reporting_party_capacity = rpc_hits[-1].strip()
                if fix_528_value is None:
                    fix_528_value = _extract_fix_tag_value(pre_text, "528")
                if seller_commission is None:
                    sc_hits = re.findall(
                        r"(?:<|&lt;)SellerCommission(?:>|&gt;)\s*([^<>&]+?)\s*(?:</|&lt;/)SellerCommission(?:>|&gt;)",
                        pre_text,
                        flags=re.IGNORECASE,
                    )
                    if sc_hits:
                        seller_commission = sc_hits[-1].strip()
                if buyer_commission is None:
                    bc_hits = re.findall(
                        r"(?:<|&lt;)BuyerCommission(?:>|&gt;)\s*([^<>&]+?)\s*(?:</|&lt;/)BuyerCommission(?:>|&gt;)",
                        pre_text,
                        flags=re.IGNORECASE,
                    )
                    if bc_hits:
                        buyer_commission = bc_hits[-1].strip()
            if tran_from_xml:
                id_ver_fo = tran_from_xml
            # If DB lookup missed, derive FixTradeReportID from FIX(571) or XML near matched content.
            if not fix_trade_report_id:
                fix_trade_report_id = (
                    _extract_fix_tag_value_last(fix_line, "571")
                    or _extract_fix_tag_value_last(window, "571")
                    or _extract_xml_field(window, "FixTradeReportID")
                    or _extract_xml_field(fix_line, "FixTradeReportID")
                )
            # Merge wire lookups for every expected_tags key (e.g. 22016) even when not listed in ``tags``.
            exp_compare: Dict[str, Optional[str]] = {str(k): v for k, v in extracted.items()}
            et_log = action.get("expected_tags") or {}
            if isinstance(et_log, dict) and window:
                for _ek in et_log:
                    sk = str(_ek).strip()
                    cur = exp_compare.get(sk)
                    if cur is None or (isinstance(cur, str) and not str(cur).strip()):
                        exp_compare[sk] = _extract_fix_tag_value_last(window, sk) or _extract_fix_tag_value(
                            fix_line, sk
                        )
            if isinstance(et_log, dict) and et_log:
                _log_expected_tags_json_vs_wire(
                    logger,
                    sanitize_for_logging,
                    log_prefix,
                    str(step_id),
                    et_log,
                    exp_compare,
                    fix_line,
                    window,
                )
            _log_wire_fix_commission_tags_gem(
                logger,
                sanitize_for_logging,
                log_prefix,
                str(step_id),
                fix_line,
                extracted,
                bs_indicator,
                fix_tag_12_value,
                fix_22016,
            )
        else:
            if strict_trade_capture_fnra:
                warn = (
                    f"{log_prefix} Step {step_id}: No outbound line matching "
                    f"TradeCaptureReport to be sent is + 56=FNRA (Received response message lines ignored). "
                    f"Printing NOT found table and continuing."
                )
            else:
                warn = (
                    f"{log_prefix} Step {step_id}: No log line found with text '{search_text}' "
                    f"where {sender_tag}!={sender_not_equals}. Printing NOT found table and continuing."
                )
            logger.warning(sanitize_for_logging(warn))
            print(f"⚠️ {warn}")
            exp_compare = {str(k): v for k, v in extracted.items()}

        if id_ver_fo is None:
            id_ver_fo = "NOT found"
        rows = [
            ("TranID", id_ver_fo if id_ver_fo is not None else "NOT found"),
            ("StarsReferenceID", stars_reference_id if stars_reference_id else "NOT found"),
            ("FixTradeReportID", fix_trade_report_id if fix_trade_report_id else "NOT found"),
            (
                "NoRemunerationIndicator",
                "Blank" if no_remuneration_indicator == "" else (
                    no_remuneration_indicator if no_remuneration_indicator is not None else "NOT found"
                ),
            ),
            (
                "ReportingPartyCapacity",
                "Blank" if reporting_party_capacity == "" else (
                    reporting_party_capacity if reporting_party_capacity is not None else "NOT found"
                ),
            ),
            ("528", fix_528_value if fix_528_value is not None else "NOT found"),
            ("BSIndicator", bs_indicator if bs_indicator is not None else "NOT found"),
            ("SellerCommission", seller_commission if seller_commission is not None else "NOT found"),
            ("BuyerCommission", buyer_commission if buyer_commission is not None else "NOT found"),
        ] + [(k, v if v is not None else "NOT found") for k, v in extracted.items()]
        col1 = max(len("Tag"), max(len(r[0]) for r in rows)) if rows else len("Tag")
        col2 = max(len("Value"), max(len(str(r[1])) for r in rows)) if rows else len("Value")
        border = f"+-{'-' * col1}-+-{'-' * col2}-+"
        print(f"{log_prefix} Step {step_id}: Extracted FINRA tags table")
        print(border)
        print(f"| {'Tag'.ljust(col1)} | {'Value'.ljust(col2)} |")
        print(border)
        for tag, value in rows:
            print(f"| {tag.ljust(col1)} | {str(value).ljust(col2)} |")
        print(border)
        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Extracted FINRA tags table"))
        logger.info(sanitize_for_logging(border))
        logger.info(sanitize_for_logging(f"| {'Tag'.ljust(col1)} | {'Value'.ljust(col2)} |"))
        logger.info(sanitize_for_logging(border))
        for tag, value in rows:
            logger.info(sanitize_for_logging(f"| {tag.ljust(col1)} | {str(value).ljust(col2)} |"))
        logger.info(sanitize_for_logging(border))
        tags_msg = ", ".join([f"{k}={v if v is not None else 'NOT found'}" for k, v in extracted.items()])
        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Extracted tags from FIX line -> {tags_msg}"))
        print(f"{log_prefix} Step {step_id}: Post-tag verification pause (10s, logged)...")
        _sleep_with_minute_heartbeats(10.0, log_prefix, step_id)

        missing = [k for k, v in extracted.items() if v is None]
        et_blank = action.get("expected_tags") or {}
        if isinstance(et_blank, dict):
            missing = [
                m
                for m in missing
                if str(et_blank.get(m, et_blank.get(str(m))) or "").strip().upper() != "BLANK"
            ]
        if (
            relax_tag13_when_no_commission
            and indexed_candidates
            and "13" in missing
            and _fix_commission_tag_12_not_reported_to_finra(
                fix_tag_12_value, buyer_commission, seller_commission
            )
        ):
            missing = [m for m in missing if m != "13"]
            print(
                f"{log_prefix} Step {step_id}: tag 13 absent with no Commission (12) on wire — "
                "not treating as missing required tag"
            )
            logger.info(
                sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: tag 13 skipped in missing-required check "
                    "(CommType omitted when Tag 12 not reported)"
                )
            )
        for k in missing:
            print(f"{log_prefix} Step {step_id}: tag {k} NOT found")
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: tag {k} NOT found"))
        expected_tags = action.get('expected_tags') or {}
        if isinstance(expected_tags, dict) and expected_tags:
            mismatches = []
            for k, expected in expected_tags.items():
                key = str(k)
                actual = exp_compare.get(key)
                exp_s = str(expected).strip()
                act_s = "" if actual is None else str(actual).strip()
                if _fix_expected_tag_value_matches_wire(expected, actual):
                    continue
                if (
                    relax_tag13_when_no_commission
                    and indexed_candidates
                    and key == "13"
                    and act_s == ""
                    and _fix_commission_tag_12_not_reported_to_finra(
                        fix_tag_12_value, buyer_commission, seller_commission
                    )
                ):
                    info = (
                        f"{log_prefix} Step {step_id}: CommType (Tag 13) not on wire with Commission "
                        f"(Tag 12) omitted — not a failure vs expected {expected!r} (TRACE/FINRA build rule)"
                    )
                    logger.info(sanitize_for_logging(info))
                    print(info)
                    continue
                mismatches.append((key, expected, actual))
            if mismatches:
                detail = "; ".join([f"{k}: expected={exp}, actual={act}" for k, exp, act in mismatches])
                err = f"{log_prefix} Step {step_id}: FAIL - FIX tag expectation mismatch -> {detail}"
                logger.error(sanitize_for_logging(err))
                print(err)
                if run_state is not None:
                    run_state['has_failures'] = True
                    run_state.setdefault("python_failed", []).append(
                        f"step {step_id} verify_fix_tags: FIX tag mismatch -> {detail}"
                    )
            else:
                ok_msg = f"{log_prefix} Step {step_id}: PASS - Expected FIX tags matched ({', '.join(sorted(expected_tags.keys()))})"
                logger.info(sanitize_for_logging(ok_msg))
                print(ok_msg)
                if run_state is not None:
                    run_state.setdefault("python_passed", []).append(
                        f"step {step_id} verify_fix_tags: expected_tags matched ({', '.join(sorted(expected_tags.keys()))})"
                    )
        if run_state is not None:
            from commission_cases_workbook import store_commission_workbook_verify_snapshot

            _wb_tran = action.get("id_ver_fo")
            _wb_tran_s = str(_wb_tran).strip() if _wb_tran is not None and str(_wb_tran).strip() != "" else None
            store_commission_workbook_verify_snapshot(
                run_state,
                fix_log_line=fix_log_line_for_workbook,
                extracted=extracted,
                fix_22016=fix_22016,
                tags=tags,
                expected_tags=expected_tags,
                tran_id=_wb_tran_s,
                append_fix_log=bool(action.get("workbook_append_fix_log")),
                fix_log_q_row_below=bool(action.get("workbook_fix_log_q_row_below")),
                fix_trade_report_id=str(fix_trade_report_id).strip() if fix_trade_report_id else None,
            )
            record_toe_log_tags(
                run_state,
                tran_id=_wb_tran_s,
                fix_trade_report_id=str(fix_trade_report_id).strip() if fix_trade_report_id else None,
                tag60=extracted.get("60") if isinstance(extracted, dict) else None,
                tag1015=extracted.get("1015") if isinstance(extracted, dict) else None,
            )
        if missing and fail_on_missing and indexed_candidates:
            err = f"{log_prefix} Step {step_id}: Missing required FIX tags in TRADE RESPONSE log: {', '.join(missing)}"
            logger.error(sanitize_for_logging(err))
            print(f"❌ {err}")
            if run_state is not None:
                run_state.setdefault("python_failed", []).append(
                    f"step {step_id} verify_fix_tags: missing required tags {', '.join(missing)}"
                )
            raise AssertionError(err)
        return None

    elif action_type == 'verify_gateway_log_patterns':
        execute_verify_gateway_log_patterns(
            action,
            linux_credentials=linux_credentials,
            log_prefix=log_prefix,
            step_id=step_id,
            logger=logger,
            sanitize_for_logging=sanitize_for_logging,
            run_linux_command=run_linux_command,
            run_state=run_state,
        )
        return None

    elif action_type == 'verify_gateway_logs_clean':
        execute_verify_gateway_logs_clean(
            action,
            linux_credentials=linux_credentials,
            log_prefix=log_prefix,
            step_id=step_id,
            logger=logger,
            sanitize_for_logging=sanitize_for_logging,
            run_linux_command=run_linux_command,
            run_state=run_state,
            testcase_id=testcase_id,
        )
        return None

    elif action_type == 'python_gateway_log_summary':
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
        return None

    elif action_type == 'llm_gateway_log_summary':
        execute_llm_gateway_log_summary(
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
        return None
    
    else:
        # Provide helpful error message with supported action types
        supported_types = [
            'sql', 'commit', 'rollback', 'select', 'assert', 'compare', 'sleep', 'wait', 'print',
            'llm_validate_commission', 'linux', 'windows', 'verify_fix_tags', 'verify_gateway_log_patterns',
            'verify_gateway_logs_clean', 'python_gateway_log_summary', 'llm_gateway_log_summary',
        ]
        error_msg = (
            f"{log_prefix} Step {step_id}: Unknown action type '{action_type}'. "
            f"Supported types: {', '.join(supported_types)}"
        )
        logger.error(sanitize_for_logging(error_msg))
        print(f"❌ {error_msg}")
        raise ValueError(error_msg)


def execute_step(step: Dict[str, Any], cursor: pyodbc.Cursor, testcase_id: str,
                 midnight_yesterday: str = None, current_timestamp: str = None,
                 query_results: Optional[Dict] = None, json_filename: str = '',
                 all_steps: List[Dict[str, Any]] = None,
                 ollama_config: Optional[Dict[str, Any]] = None,
                 linux_credentials: Optional[Dict[str, Any]] = None,
                 run_state: Optional[Dict[str, Any]] = None) -> None:
    """Executes a single step from the JSON."""
    step_id = step.get('step_id', 'unknown')
    title = step.get('title', 'Untitled Step')
    actions = step.get('actions', [])
    
    # Create prefix for log messages with JSON filename
    log_prefix = f"[{json_filename} - {testcase_id}]" if json_filename else f"[{testcase_id}]"
    
    logger.info(sanitize_for_logging(f"{log_prefix} Starting Step {step_id}: {title}"))
    action_list = describe_step_actions(actions)
    logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id} actions: {action_list}"))
    print(f"{log_prefix} Step {step_id} actions: {action_list}")
    log_step_frame(
        logger,
        sanitize_for_logging,
        log_prefix=log_prefix,
        step_id=str(step_id),
        title=str(title),
        phase="STEP_START",
    )
    print("\n" + "=" * 100)
    print(f"{log_prefix} | STEP {step_id} START")
    print(f"{log_prefix} | Title: {title}")
    print("=" * 100)

    begin_excel_k_step(run_state, title)
    step_failed = False
    try:
        _execute_step_body(
            step, cursor, testcase_id, step_id, title, actions, log_prefix,
            midnight_yesterday, current_timestamp, query_results, json_filename,
            all_steps, ollama_config, linux_credentials, run_state,
        )
    except Exception:
        step_failed = True
        raise
    finally:
        finish_excel_k_step(run_state, failed=step_failed)

    logger.info(sanitize_for_logging(f"{log_prefix} Completed Step {step_id}: {title}"))
    log_step_frame(
        logger,
        sanitize_for_logging,
        log_prefix=log_prefix,
        step_id=str(step_id),
        title=str(title),
        phase="STEP_END",
    )
    print(f"{log_prefix} | STEP {step_id} COMPLETED: {title}")
    print("-" * 100)
    print()
    print()


def _execute_step_body(
    step: Dict[str, Any], cursor: pyodbc.Cursor, testcase_id: str, step_id: str,
    title: str, actions: list, log_prefix: str,
    midnight_yesterday: str = None, current_timestamp: str = None,
    query_results: Optional[Dict] = None, json_filename: str = '',
    all_steps: List[Dict[str, Any]] = None,
    ollama_config: Optional[Dict[str, Any]] = None,
    linux_credentials: Optional[Dict[str, Any]] = None,
    run_state: Optional[Dict[str, Any]] = None,
) -> None:
    # Prefer INSERT from JSON (trace_trades or trace_trades_athena) — never invent via cursor when present
    _INSERT_TRADE_RE = re.compile(
        r"\bINSERT\s+INTO\s+(?:trace_trades_athena|trace_trades)\b",
        re.IGNORECASE,
    )
    has_insert_in_json = False
    insert_statement_from_json = None
    
    for action in actions:
        action_type = action.get('type', '').lower()
        statement = action.get('statement', '')
        if action_type == 'sql' and statement and _INSERT_TRADE_RE.search(statement):
            has_insert_in_json = True
            insert_statement_from_json = statement
            break
    
    # If INSERT statement exists in JSON, use it (with date updates)
    if has_insert_in_json and insert_statement_from_json:
        try:
            insert_statement_from_json = fix_athena_trd_id_null(insert_statement_from_json)
            # Update SQL statement with dynamic dates if provided
            if midnight_yesterday and current_timestamp:
                insert_statement_from_json = update_sql_with_dates(insert_statement_from_json, midnight_yesterday, current_timestamp)
            insert_statement_from_json = strip_invalid_trade_insert_columns(insert_statement_from_json)

            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Executing INSERT FROM JSON: {insert_statement_from_json[:200]}..."))
            print(f"{log_prefix} Step {step_id}: Executing INSERT FROM JSON")
            cursor.execute(insert_statement_from_json)
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: INSERT executed successfully from JSON"))
        except pyodbc.Error as e:
            logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: INSERT execution failed: {e}"))
            logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: Full INSERT SQL that failed: {insert_statement_from_json}"))
            raise
    # If no INSERT in JSON but title contains "Insert", use cursor-based approach
    elif 'insert' in title.lower():
        if midnight_yesterday and current_timestamp:
            try:
                # Use all_steps if provided, otherwise use empty list
                steps_list = all_steps if all_steps is not None else []
                insert_sql = build_insert_from_cursor(step, steps_list, testcase_id, midnight_yesterday, current_timestamp)
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Executing INSERT FROM CURSOR: {insert_sql[:200]}..."))
                print(f"{log_prefix} Step {step_id}: Executing INSERT FROM CURSOR")
                # Log full SQL for debugging (truncated to avoid huge logs, but log full on error)
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Full INSERT SQL (first 500 chars): {insert_sql[:500]}..."))
                cursor.execute(insert_sql)
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: INSERT executed successfully from cursor"))
            except pyodbc.Error as e:
                # Log full SQL on error to help debug
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: INSERT execution failed: {e}"))
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: Full INSERT SQL that failed: {insert_sql}"))
                raise
    
    # Execute other actions (skip INSERT SQL actions from JSON if already executed above)
    for action in actions:
        action_type = action.get('type', '').lower()
        statement = action.get('statement', '')
        
        # Skip trade INSERT statements from JSON (already executed above)
        if action_type == 'sql' and statement and _INSERT_TRADE_RE.search(statement):
            continue
        
        execute_action(
            action, cursor, testcase_id, step_id,
            midnight_yesterday, current_timestamp, query_results, json_filename,
            ollama_config=ollama_config,
            linux_credentials=linux_credentials,
            run_state=run_state,
        )


def process_json_file(json_file_path: Path) -> Optional[Dict[str, Any]]:
    """Processes a single JSON testcase file. Returns a summary dict on success, else None."""
    per_json_log_result: Dict[str, Path] = {}
    try:
        logger.info(f"Processing JSON file: {json_file_path.name}")
        print(f"\n{'='*60}")
        print(f"Processing: {json_file_path.name}")
        print(f"{'='*60}")
        
        # Calculate dates before processing testcase
        midnight_yesterday, current_timestamp = calculate_dates()
        
        # Read and parse JSON file
        with open(json_file_path, 'r', encoding='utf-8') as f:
            testcase = json.load(f)
        
        testcase_id = testcase.get('testcase_id', 'Unknown')
        remove_stale_per_json_case_logs(STRESS_LOG_DIR_CA, _safe_log_stem(json_file_path))
        if remove_stale_llm_commission_sidecar is not None:
            remove_stale_llm_commission_sidecar(str(testcase_id), STRESS_LOG_DIR_CA)
        testcase_file_handler = None
        try:
            testcase_log_file = STRESS_LOG_DIR_CA / f"{_safe_log_stem(json_file_path)}.log"
            testcase_log_file.parent.mkdir(parents=True, exist_ok=True)
            testcase_file_handler = logging.FileHandler(str(testcase_log_file), encoding='utf-8')
            testcase_file_handler.setLevel(logging.INFO)
            testcase_file_handler.setFormatter(make_trace_formatter())
            logger.addHandler(testcase_file_handler)
            logger.info(
                sanitize_for_logging(
                    f"=== Per-JSON log: {testcase_log_file} (testcase_id={testcase_id}, file={json_file_path.name}) ==="
                )
            )
        except Exception as ex:
            logger.warning(sanitize_for_logging(f"Unable to create testcase log handler for {json_file_path.name}: {ex}"))

        description = testcase.get('description', 'No description')
        raw_db_creds = testcase.get('database_credentials', {})
        steps = _sort_steps_for_execution(testcase.get('steps', []))
        linux_credentials = testcase.get('linux_credentials') or {}
        
        logger.info(sanitize_for_logging(f"Testcase ID: {testcase_id}"))
        logger.info(sanitize_for_logging(f"Description: {description}"))
        print(f"Testcase ID: {testcase_id}")
        print(f"Description: {description}")
        plan = summarize_json_testcase(testcase, str(testcase_id))
        for line in format_json_run_plan_lines(plan, json_file_path.name):
            logger.info(sanitize_for_logging(line))
            print(line)
        
        # Normalize database_credentials: support both list (multiple DBs) and single dict
        creds_by_name: Dict[str, Dict[str, Any]] = {}
        if isinstance(raw_db_creds, list):
            for c in raw_db_creds:
                if isinstance(c, dict):
                    name = c.get('database_name') or 'default'
                    if name not in creds_by_name:
                        creds_by_name[name] = c
        elif isinstance(raw_db_creds, dict):
            name = raw_db_creds.get('database_name', 'default')
            creds_by_name[name] = raw_db_creds
        
        if not creds_by_name:
            logger.warning(sanitize_for_logging(f"[{testcase_id}] No database credentials found, skipping database operations"))
            print(f"[{testcase_id}] Warning: No database credentials found")
            return None
        
        # Cache of open connections by database name (multiple DBs supported)
        connections: Dict[str, pyodbc.Connection] = {}
        try:
            # Dictionary to store query results for assertions
            query_results = {}
            case_log_dir = per_json_case_log_dir("CA", json_file_path)
            json_stem = json_file_log_stem(json_file_path)
            run_state: Dict[str, Any] = {
                'has_failures': False,
                'python_passed': [],
                'python_failed': [],
                'llm_runs': [],
                'case_log_dir': str(case_log_dir),
                'analysis_log_dir': str(case_log_dir),
                'analysis_log_stem': json_stem,
                'security_type': 'CA',
                'excel_k_planned_rows': collect_excel_k_rows_from_steps(steps),
            }
            begin_toe_excel_run(
                run_state,
                json_file_path,
                str(testcase_id),
                logger=logger,
                sanitize_for_logging=sanitize_for_logging,
            )
            try:
                clear_gem_regression_lp_rows(
                    run_state['excel_k_planned_rows'],
                    logger=logger,
                    log_prefix=f"[{testcase_id}]",
                    sanitize_for_logging=sanitize_for_logging,
                )
            except Exception as _clr_ex:
                logger.warning(
                    sanitize_for_logging(
                        f"[{testcase_id}] Gem Regression Excel clear columns L/P: {_clr_ex}"
                    )
                )
            json_filename = json_file_path.name
            default_db_name = next(iter(creds_by_name))
            
            for step in steps:
                # Resolve which database this step uses
                db_name = step.get('database') or default_db_name
                if db_name not in creds_by_name:
                    raise ValueError(f"Step references unknown database '{db_name}'. Available: {list(creds_by_name.keys())}")
                cred = creds_by_name[db_name]
                conn = connections.get(db_name)
                if conn is None:
                    logger.info(sanitize_for_logging(f"[{testcase_id}] Connecting to database '{db_name}'..."))
                    print(f"[{testcase_id}] Connecting to database '{db_name}'...")
                    conn = get_database_connection(cred)
                    connections[db_name] = conn
                    logger.info(sanitize_for_logging(f"[{testcase_id}] Database connection '{db_name}' established"))
                cursor = conn.cursor()
                
                # Support step format: type="database_query", query="...", database="..." (no nested actions)
                step_copy = dict(step)
                if not step_copy.get('actions') and step_copy.get('type') == 'database_query' and step_copy.get('query'):
                    # Use 'select' so results are fetched and displayed (not just executed like 'sql')
                    step_copy['actions'] = [{'type': 'select', 'statement': step_copy['query']}]
                if not step_copy.get('title') and step_copy.get('description'):
                    step_copy['title'] = step_copy['description']
                
                ollama_config = dict(testcase.get('ollama') or {})
                # Always use the per-testcase folder (ignore JSON analysis_log_dir=logs/CA).
                ollama_config['analysis_log_dir'] = str(case_log_dir)
                ollama_config['security_type'] = 'CA'
                execute_step(
                    step_copy, cursor, testcase_id,
                    midnight_yesterday, current_timestamp, query_results, json_filename,
                    all_steps=steps, ollama_config=ollama_config, linux_credentials=linux_credentials,
                    run_state=run_state,
                )
                cursor.close()
            
            logger.info(sanitize_for_logging(f"[{testcase_id}] All steps completed successfully"))
            print(f"[{testcase_id}] All steps completed successfully")
        
        except Exception as e:
            logger.error(sanitize_for_logging(f"[{testcase_id}] Error during execution: {e}"))
            print(f"[{testcase_id}] Error during execution: {e}")
            for conn in connections.values():
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        
        finally:
            for db_name, conn in connections.items():
                try:
                    conn.close()
                    logger.info(sanitize_for_logging(f"[{testcase_id}] Database connection '{db_name}' closed"))
                except Exception as ex:
                    logger.warning(sanitize_for_logging(f"[{testcase_id}] Error closing connection '{db_name}': {ex}"))
            rs = locals().get('run_state')
            jfn = locals().get('json_filename', json_file_path.name)
            if testcase_file_handler is not None:
                try:
                    if format_verification_run_summary is not None:
                        summary = format_verification_run_summary(rs, testcase_id, jfn)
                        for line in summary.splitlines():
                            logger.info(sanitize_for_logging(line))
                        print(summary)
                    if 'testcase_log_file' in locals() and testcase_log_file is not None:
                        logger.info(
                            sanitize_for_logging(
                                f"=== Per-JSON log end: {testcase_log_file.name} (testcase_id={testcase_id}) ==="
                            )
                        )
                    logger.removeHandler(testcase_file_handler)
                    testcase_file_handler.close()
                    tlf = locals().get('testcase_log_file')
                    if (
                        isinstance(tlf, Path)
                        and tlf.is_file()
                        and apply_llm_pass_fail_log_suffix is not None
                    ):
                        newp = apply_llm_pass_fail_log_suffix(tlf, rs or {})
                        if newp is not None:
                            per_json_log_result['path'] = newp
                            msg = f"[{testcase_id}] Per-JSON log renamed (LLM aggregate): {newp.name}"
                            logger.info(sanitize_for_logging(msg))
                            print(msg)
                        else:
                            per_json_log_result['path'] = tlf
                except Exception:
                    pass

            try:
                from commission_cases_workbook import write_commission_cases_llm_runs_to_workbook

                _rs_wb = locals().get("run_state")
                write_commission_cases_llm_runs_to_workbook(
                    json_file_path, testcase_id, _rs_wb, logger, f"[{testcase_id}]"
                )
            except Exception as _wb_ex:
                logger.warning(
                    sanitize_for_logging(
                        f"[{testcase_id}] Commission_Cases.xlsx LLM Analysis column: {_wb_ex}"
                    )
                )

            excel_write: Dict[str, Any] = {}
            try:
                excel_write = write_gem_regression_k_results(
                    locals().get("run_state"),
                    logger=logger,
                    log_prefix=f"[{testcase_id}]",
                    sanitize_for_logging=sanitize_for_logging,
                ) or {}
            except Exception as _k_ex:
                logger.warning(
                    sanitize_for_logging(
                        f"[{testcase_id}] Gem Regression Excel columns L/P: {_k_ex}"
                    )
                )
            try:
                toe_write = write_toe_excel_jk_once(
                    json_file_path,
                    str(testcase_id),
                    locals().get("run_state"),
                    logger=logger,
                    log_prefix=f"[{testcase_id}]",
                    sanitize_for_logging=sanitize_for_logging,
                ) or {}
                if toe_write.get("excel_updated"):
                    excel_write = {
                        **excel_write,
                        "toe": toe_write,
                        "toe_excel_updated": True,
                    }
            except Exception as _toe_ex:
                logger.warning(
                    sanitize_for_logging(
                        f"[{testcase_id}] TOE Excel columns J/K: {_toe_ex}"
                    )
                )
            if isinstance(locals().get("run_state"), dict):
                run_state["excel_write"] = excel_write

        llm_runs = (run_state.get('llm_runs') or []) if isinstance(locals().get('run_state'), dict) else []
        if not llm_runs:
            llm_overall = 'N/A'
        elif all(r.get('passed') for r in llm_runs):
            llm_overall = 'PASS'
        else:
            llm_overall = 'FAIL'
        tlf_out = per_json_log_result.get('path') or locals().get('testcase_log_file')
        rs_out = locals().get('run_state') if isinstance(locals().get('run_state'), dict) else {}
        excel_write = (rs_out.get('excel_write') if isinstance(rs_out, dict) else None) or {}
        emit_runner_result(
            file=json_file_path.name,
            testcase_id=str(testcase_id),
            python_has_failures=bool(rs_out.get('has_failures')) if isinstance(rs_out, dict) else True,
            excel_write=excel_write,
            runner="gem",
        )
        return {
            'json_file': json_file_path.name,
            'testcase_id': testcase_id,
            'per_case_log': str(tlf_out) if tlf_out else '',
            'llm_overall': llm_overall,
            'python_has_failures': bool(run_state.get('has_failures')) if isinstance(locals().get('run_state'), dict) else False,
        }
    except json.JSONDecodeError as e:
        logger.error(f"Error parsing JSON file {json_file_path.name}: {e}")
        print(f"Error: Invalid JSON in {json_file_path.name}: {e}")
        rs = locals().get("run_state") if isinstance(locals().get("run_state"), dict) else {}
        emit_runner_result(
            file=json_file_path.name,
            testcase_id=str(locals().get("testcase_id") or json_file_path.stem),
            python_has_failures=True,
            excel_write=(rs.get("excel_write") if isinstance(rs, dict) else None) or {},
            error=f"invalid JSON: {e}",
            runner="gem",
        )
        return None

    except Exception as e:
        logger.error(f"Error processing {json_file_path.name}: {e}")
        print(f"Error processing {json_file_path.name}: {e}")
        rs = locals().get("run_state") if isinstance(locals().get("run_state"), dict) else {}
        emit_runner_result(
            file=json_file_path.name,
            testcase_id=str(locals().get("testcase_id") or json_file_path.stem),
            python_has_failures=True,
            excel_write=(rs.get("excel_write") if isinstance(rs, dict) else None) or {},
            error=str(e),
            runner="gem",
        )
        return None


def main():
    """Main function to process all JSON files in the input folder."""
    ensure_input_dirs()
    json_folder = STRESS_INPUT_DIR

    if not json_folder.exists():
        logger.error(f"Input folder not found: {json_folder}")
        print(f"Error: Input folder not found at {json_folder}")
        return

    json_files = resolve_testcase_files_from_cli()

    if not json_files:
        logger.warning(f"No JSON files found in {json_folder}")
        print(f"No JSON files found in {json_folder}")
        print("Copy JSON testcases into input/ (flat folder), then run again.")
        return

    logger.info(f"Found {len(json_files)} JSON file(s) to run (order preserved, not a folder dump)")
    print(f"\nFound {len(json_files)} JSON file(s) to run (order preserved, not a folder dump)")

    summaries: List[Optional[Dict[str, Any]]] = []
    _last_trace_stars: Optional[str] = None
    for json_file in json_files:
        stars_safe = safe_stars_id_for_log_filename(peek_testcase_stars_id(json_file))
        if stars_safe != _last_trace_stars:
            log_dir = STRESS_LOG_DIR_CA
            log_dir.mkdir(parents=True, exist_ok=True)
            configure_dual_handlers(
                logger, str(log_dir / suite_complete_details_log_name(stars_safe))
            )
            bind_session_console_log(
                log_dir / suite_console_log_name(stars_safe)
            )
            _last_trace_stars = stars_safe
        summaries.append(process_json_file(json_file))
        # Always archive after a run attempt (pass or fail) so input/ is consumed.
        try:
            if json_file.is_file():
                archived = archive_processed_testcase(json_file)
                logger.info(f"Archived processed file to {archived}")
                print(f"Archived to {archived}")
        except Exception as arch_exc:
            logger.error(f"Could not archive {json_file.name}: {arch_exc}")
            print(f"Warning: could not archive {json_file.name}: {arch_exc}")

    batch_lines = [
        "",
        "=" * 80,
        "BATCH SUMMARY (all JSON files in this run)",
        "=" * 80,
    ]
    for s in summaries:
        if not s:
            batch_lines.append("  (file skipped or error - see logs above)")
        else:
            batch_lines.append(
                f"  {s.get('json_file')}: testcase_id={s.get('testcase_id')} | "
                f"LLM={s.get('llm_overall')} | python_has_failures={s.get('python_has_failures')} | "
                f"log={s.get('per_case_log')}"
            )
    batch_lines.append("=" * 80)
    batch_text = "\n".join(batch_lines)
    logger.info(sanitize_for_logging(batch_text))
    print(batch_text)

    logger.info("All JSON files processed")
    print(f"\n{'='*60}")
    print("All JSON files processed")
    print(f"{'='*60}")


if __name__ == "__main__":
    ensure_console_utf8()
    # Setup logging (CA folder for GEM runs); filenames include StarsID (testcase_id).
    log_dir = STRESS_LOG_DIR_CA
    log_dir.mkdir(parents=True, exist_ok=True)
    json_folder = STRESS_INPUT_DIR
    jfiles = resolve_testcase_files_from_cli()
    stars0 = (
        safe_stars_id_for_log_filename(peek_testcase_stars_id(jfiles[0]))
        if jfiles
        else "no_json"
    )
    log_file = log_dir / suite_complete_details_log_name(stars0)
    console_log_file = log_dir / suite_console_log_name(stars0)
    _run_id = make_stars_run_id()
    set_trace_run_id(_run_id)
    logger = setup_logger(str(log_file))
    emit_session_banner(
        logger,
        sanitize_for_logging,
        suite_label="GEM (CA)",
        run_id=_run_id,
        main_log=log_file,
        console_log=console_log_file,
    )

    original_stdout = sys.stdout
    tee = TeeStdout(original_stdout, None)
    tee.bind_console_path(console_log_file)
    register_session_tee(tee)
    sys.stdout = tee
    try:
        main()
    finally:
        sys.stdout = original_stdout
        register_session_tee(None)
        if tee.file_handle is not None:
            try:
                tee.file_handle.close()
            except Exception:
                pass

