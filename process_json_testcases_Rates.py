import json
import os
import sys
import pyodbc
import logging
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, List, Any, Tuple, Optional
from datetime import datetime, timedelta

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
from notify_trace_testing_bot import emit_runner_result
from toe_excel_result import (
    begin_toe_excel_run,
    record_toe_details_from_select,
    record_toe_log_tags,
    write_toe_excel_jk_once,
)
from trace_stress_logging import (
    TeeStdout,
    begin_per_json_case_log_session,
    bind_session_console_log,
    configure_dual_handlers,
    finalize_json_case_log_folder_after_run,
    json_testcase_run_failed,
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
    safe_stars_id_for_log_filename,
    ensure_console_utf8,
    set_trace_run_id,
    suite_complete_details_log_name,
    suite_console_log_name,
    STRESS_INPUT_DIR,
    STRESS_LOG_DIR_TS,
    json_file_log_stem,
    per_json_case_log_dir,
)

_SECURITY_TYPE_TS = "TS"

try:
    from llm_commission_validation import (
        validate_commission_with_llm,
        validate_transacttime_with_llm,
        classify_commission_llm_verdict,
        format_verification_run_summary,
        apply_llm_pass_fail_log_suffix,
        OLLAMA_BASE_URL,
        MODEL_STAGE1,
        DEFAULT_SPEC_PATH,
    )
    HAS_LLM_COMMISSION = True
except ImportError:
    HAS_LLM_COMMISSION = False
    validate_commission_with_llm = None  # type: ignore[assignment]
    validate_transacttime_with_llm = None  # type: ignore[assignment]
    classify_commission_llm_verdict = None  # type: ignore[assignment]
    format_verification_run_summary = None  # type: ignore[assignment]
    apply_llm_pass_fail_log_suffix = None  # type: ignore[assignment]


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


@contextmanager
def per_json_file_logging(json_file_path: Path):
    """
    Attach a second file handler so everything logged during this testcase also
    lands in logs/TS/{json_stem}/{json_stem}.log alongside the master log.
    """
    log = logging.getLogger(__name__)
    case_dir = per_json_case_log_dir(_SECURITY_TYPE_TS, json_file_path)
    json_stem = json_file_log_stem(json_file_path)
    per_path = case_dir / f'{json_stem}.log'
    fh = logging.FileHandler(per_path, mode='w', encoding='utf-8')
    fh.setLevel(logging.INFO)
    fh.setFormatter(make_trace_formatter())
    log.addHandler(fh)
    started = datetime.now().isoformat(timespec='seconds')
    log.info(sanitize_for_logging(f'=== Testcase log file: {per_path} (started {started}) JSON={json_file_path.name} ==='))
    try:
        yield per_path
    finally:
        ended = datetime.now().isoformat(timespec='seconds')
        log.info(sanitize_for_logging(f'=== Testcase log end: {per_path.name} (ended {ended}) ==='))
        log.removeHandler(fh)
        fh.flush()
        fh.close()


def _rates_finalize_per_case_log(
    per_case_log: Optional[Path],
    run_state: Dict[str, Any],
    testcase_id: str,
    json_file_path: Path,
) -> None:
    """Append short LLM excerpt block to the per-JSON log, print, then rename with _Pass/_Fail from LLM aggregate."""
    if format_verification_run_summary is None or apply_llm_pass_fail_log_suffix is None:
        return
    if not isinstance(per_case_log, Path) or not per_case_log.is_file():
        return
    rs = run_state or {}
    summary = format_verification_run_summary(rs, testcase_id, json_file_path.name)
    try:
        with open(per_case_log, 'a', encoding='utf-8') as af:
            af.write('\n' + summary + '\n')
    except OSError as ex:
        logging.getLogger(__name__).warning(sanitize_for_logging(f'Could not append summary to {per_case_log}: {ex}'))
    log = logging.getLogger(__name__)
    for line in summary.splitlines():
        log.info(sanitize_for_logging(line))
    print(summary)
    newp = apply_llm_pass_fail_log_suffix(per_case_log, rs)
    if newp is not None:
        msg = f'[{testcase_id}] Per-JSON log renamed (LLM aggregate): {newp.name}'
        log.info(sanitize_for_logging(msg))
        print(msg)

    try:
        from commission_cases_workbook import write_commission_cases_llm_runs_to_workbook

        write_commission_cases_llm_runs_to_workbook(json_file_path, testcase_id, rs, log, f"[{testcase_id}]")
    except Exception as ex:
        log.warning(sanitize_for_logging(f"[{testcase_id}] Commission_Cases.xlsx LLM Analysis column: {ex}"))

    try:
        write_toe_excel_jk_once(
            json_file_path,
            str(testcase_id),
            rs,
            logger=log,
            log_prefix=f"[{testcase_id}]",
            sanitize_for_logging=sanitize_for_logging,
        )
    except Exception as ex:
        log.warning(sanitize_for_logging(f"[{testcase_id}] TOE Excel columns J/K: {ex}"))


def _sleep_with_minute_heartbeats(seconds: float, log_prefix: str, step_id: str) -> None:
    """Sleep in segments and log at least once per minute of wall time (activity heartbeat)."""
    log = logging.getLogger(__name__)
    total = float(seconds)
    if total <= 0:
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
    8,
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


def _fetch_fix_trade_report_id(cursor: pyodbc.Cursor, stars_reference_id: str, tran_id: Any) -> Optional[str]:
    # Prefer newest report id when multiple TRACE_DETAILS rows share StarsReferenceID + TranID (e.g. X vs N).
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


def _extract_fix_tag_delimited_any(message: str, tag: str) -> Optional[str]:
    """SOH/^A parse first; then pipe-style ``12=…|13=…`` fragments common in log lines."""
    v = _extract_fix_tag_value(message, tag)
    if v is not None and str(v).strip():
        return v.strip()
    t = str(tag).strip()
    if not t or not message:
        return None
    norm = message.replace("\x01", "|")
    m = re.search(r"(?:^|[|])(?:\[)?" + re.escape(t) + r"=([^|]+)", norm)
    if m:
        return m.group(1).strip().rstrip("]")
    return None


def _extract_fix_tag_last_delimited_any(block: str, tag: str) -> Optional[str]:
    """Last SOH/^A occurrence, else last pipe-delimited ``tag=value``."""
    last = _extract_fix_tag_value_last(block, tag)
    if last is not None and str(last).strip():
        return last.strip()
    t = str(tag).strip()
    if not t or not block:
        return None
    norm = block.replace("\x01", "|")
    ms = list(re.finditer(r"(?:^|[|])(?:\[)?" + re.escape(t) + r"=([^|]+)", norm))
    if not ms:
        return None
    return ms[-1].group(1).strip().rstrip("]")


def _trace_row_indices_for_verify_fix_tags(
    action: Dict[str, Any],
    query_results: Optional[Dict[str, Any]],
    *,
    wv_trace: bool,
) -> List[int]:
    """Row indices into ``query_results[query_step_id]`` for verify_fix_tags (single or all TRACE_DETAILS rows)."""
    if not wv_trace or not bool(action.get("verify_all_rows_from_trace_select")):
        qsid = action.get("query_step_id")
        n = 1
        if qsid is not None and query_results is not None:
            sid = str(qsid)
            rq = query_results.get(sid)
            if rq is None and sid.isdigit():
                try:
                    rq = query_results.get(int(sid))
                except (TypeError, ValueError):
                    rq = None
            if isinstance(rq, list) and rq:
                n = len(rq)
        return [_query_step_row_index(action, max(1, n))]
    qsid = action.get("query_step_id")
    if qsid is None or query_results is None:
        return [0]
    sid = str(qsid)
    rq = query_results.get(sid)
    if rq is None and sid.isdigit():
        try:
            rq = query_results.get(int(sid))
        except (TypeError, ValueError):
            rq = None
    if not isinstance(rq, list) or not rq:
        return [0]
    return list(range(len(rq)))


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


def execute_action(action: Dict[str, Any], cursor: pyodbc.Cursor, testcase_id: str, step_id: str,
                   midnight_yesterday: str = None, current_timestamp: str = None,
                   query_results: Optional[Dict] = None, json_filename: str = '',
                   linux_credentials: Optional[Dict[str, Any]] = None,
                   run_state: Optional[Dict[str, Any]] = None,
                   ollama_config: Optional[Dict[str, Any]] = None) -> Optional[List[Dict]]:
    """Executes a single action from the JSON. Returns query results for SELECT statements."""
    action_type = action.get('type', '')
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
        match_row = action.get('match_row') or action.get('row_match') or {}
        compare_mode = str(action.get('compare_mode') or action.get('normalize') or 'exact').strip().lower()
        qsid = action.get('query_step_id')
        result_key = step_id
        if qsid is not None and query_results is not None:
            sid = str(qsid)
            if sid in query_results:
                result_key = sid
            elif sid.isdigit() and int(sid) in query_results:
                result_key = int(sid)

        if not query_results or result_key not in query_results:
            error_msg = f"{log_prefix} Step {step_id}: No query results available for assertion"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            if run_state is not None:
                run_state['has_failures'] = True
                run_state.setdefault("python_failed", []).append(
                    f"step {step_id} assert/compare: no query results for assertion"
                )
            return None

        results = list(query_results[result_key] or [])

        def _norm_cell(v: Any) -> str:
            if v is None:
                return ""
            return str(v).strip()

        def _norm_time(v: Any) -> str:
            """Normalize time / datetime strings for TOE compares (HH:MM:SS[.fff])."""
            s = _norm_cell(v)
            if not s:
                return ""
            if " " in s and ":" in s:
                s = s.split(" ", 1)[1]
            s = s.replace("T", " ")
            if " " in s and ":" in s.split(" ", 1)[-1]:
                s = s.split(" ", 1)[-1]
            s = s.rstrip("Z").strip()
            m = re.match(r"^(\d{1,2}:\d{2}:\d{2})(?:\.(\d+))?", s)
            if not m:
                return s
            base, frac = m.group(1), m.group(2) or ""
            if frac:
                frac = frac[:6].ljust(3, "0")[:3]
                frac = frac.rstrip("0")
                return f"{base}.{frac}" if frac else base
            return base

        equals_column = action.get("equals_column") or action.get("match_column")

        def _values_match(actual: Any, exp: Any, row: Optional[Dict[str, Any]] = None) -> bool:
            # Compare two columns on the same TRACE_DETAILS row (TOE vs athena tm_execution)
            if equals_column and row is not None:
                return _norm_time(actual) == _norm_time(row.get(equals_column))
            a_s, e_s = _norm_cell(actual), _norm_cell(exp)
            if compare_mode in ("time", "toe", "execution_time"):
                return _norm_time(actual) == _norm_time(exp)
            if compare_mode in ("startswith", "prefix"):
                return a_s.startswith(e_s)
            if compare_mode in ("contains", "substr"):
                return e_s in a_s
            if compare_mode in ("endswith", "suffix"):
                return a_s.endswith(e_s)
            if e_s.upper() in ("BLANK", "NULL", "NONE", ""):
                return a_s == "" or a_s.upper() in ("NONE", "NULL")
            return a_s == e_s

        def _row_matches_filter(row: Dict[str, Any]) -> bool:
            if not isinstance(match_row, dict) or not match_row:
                return True
            for k, v in match_row.items():
                if k not in row:
                    return False
                if _norm_cell(row.get(k)) != _norm_cell(v):
                    return False
            return True

        if match_row:
            results = [r for r in results if _row_matches_filter(r)]

        if not results:
            error_msg = (
                f"{log_prefix} Step {step_id}: No rows returned for assertion on column '{column}'"
                + (f" with match_row={match_row}" if match_row else "")
            )
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            if run_state is not None:
                run_state['has_failures'] = True
                run_state.setdefault("python_failed", []).append(
                    f"step {step_id} assert/compare: no rows for column '{column}'"
                )
            return None

        passed = False
        actual_values = []

        for row in results:
            if column in row:
                actual_value = row[column]
                actual_values.append(actual_value)
                if _values_match(actual_value, expected, row):
                    passed = True
                    break

        if passed:
            exp_label = (
                f"column '{equals_column}'"
                if equals_column
                else f"expected '{expected}'"
            )
            success_msg = (
                f"{log_prefix} Step {step_id}: PASS - Column '{column}' matched {exp_label}"
                + (f" (mode={compare_mode})" if compare_mode not in ("exact", "") else "")
            )
            logger.info(sanitize_for_logging(success_msg))
            print(success_msg)
            if run_state is not None:
                run_state.setdefault("python_passed", []).append(
                    f"step {step_id} assert/compare: column '{column}' == '{expected}'"
                )
        else:
            actual_str = ', '.join([str(v) for v in actual_values]) if actual_values else 'N/A'
            error_msg = f"{log_prefix} Step {step_id}: FAIL - Column '{column}' expected '{expected}' but got '{actual_str}'"
            logger.error(sanitize_for_logging(error_msg))
            print(error_msg)
            if run_state is not None:
                run_state['has_failures'] = True
                run_state.setdefault("python_failed", []).append(
                    f"step {step_id} assert/compare: column '{column}' expected '{expected}' got '{actual_str}'"
                )
    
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

    elif action_type in ('llm_validate_commission', 'llm_validate_transacttime'):
        if not HAS_LLM_COMMISSION:
            error_msg = f"{log_prefix} Step {step_id}: {action_type} requires llm_commission_validation module"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            raise ImportError(error_msg)
        is_transacttime = action_type == 'llm_validate_transacttime'
        trade_context = action.get('trade_context')
        if isinstance(trade_context, dict):
            trade_context = dict(trade_context)
        else:
            trade_context = {}
        wv_llm_each = bool(action.get("wire_llm_for_each_trace_select_row"))
        qsid_llm = action.get("query_step_id")
        llm_row_indices: List[int] = []
        if wv_llm_each and qsid_llm is not None and query_results is not None:
            sid = str(qsid_llm)
            rq = query_results.get(sid)
            if rq is None and sid.isdigit():
                try:
                    rq = query_results.get(int(sid))
                except (TypeError, ValueError):
                    rq = None
            if isinstance(rq, list) and rq:
                llm_row_indices = list(range(len(rq)))
        if not llm_row_indices:
            llm_row_indices = [None]
        for _llm_ri in llm_row_indices:
            tc = dict(trade_context)
            if _llm_ri is not None and qsid_llm is not None and query_results is not None:
                sid = str(qsid_llm)
                rows = query_results.get(sid)
                if rows is None and sid.isdigit():
                    try:
                        rows = query_results.get(int(sid))
                    except (TypeError, ValueError):
                        rows = None
                if isinstance(rows, list) and rows and 0 <= _llm_ri < len(rows):
                    qrow = rows[_llm_ri]
                    if isinstance(qrow, dict):
                        tc = {**dict(qrow), **tc}
                        tc["query_step_row"] = _llm_ri
            elif action.get('query_step_id') and query_results is not None:
                step_id_for_query = str(action.get('query_step_id'))
                if step_id_for_query in query_results and query_results[step_id_for_query]:
                    rows = query_results[step_id_for_query]
                    if isinstance(rows, list) and rows:
                        ri = _query_step_row_index(action, len(rows))
                        qrow = rows[ri]
                        if isinstance(qrow, dict):
                            tc = {**dict(qrow), **tc}
            row_llm = (
                f" TRACE_DETAILS row[{_llm_ri}]"
                if wv_llm_each and _llm_ri is not None
                else ""
            )
            if is_transacttime:
                from tag60_transacttime_verify import enrich_trade_context_tag60_utc

                tc = enrich_trade_context_tag60_utc(tc)
            spec_path = action.get('spec_path')
            path = Path(spec_path) if spec_path else DEFAULT_SPEC_PATH
            _ollama = ollama_config or {}
            model = action.get('model', _ollama.get('model', MODEL_STAGE1))
            base_url = action.get('ollama_base_url', _ollama.get('base_url', OLLAMA_BASE_URL))
            timeout_sec = int(action.get('timeout', _ollama.get('timeout', 120)))
            llm_label = "tm_execution / Tag 60 TransactTime" if is_transacttime else "commission / NoRem"
            logger.info(sanitize_for_logging(
                f"{log_prefix} Step {step_id}: {action_type}{row_llm} — LLM {llm_label} validation "
                f"(Ollama {base_url}, model {model}, timeout {timeout_sec}s)"
            ))
            try:
                ctx_json = json.dumps(tc, indent=2, default=str)
            except (TypeError, ValueError):
                ctx_json = str(tc)
            _log_chunked(
                logger,
                f"{log_prefix} Step {step_id}: {action_type}{row_llm} trade_context",
                ctx_json,
            )
            print(
                f"{log_prefix} Step {step_id}: {action_type}{row_llm} — validating {llm_label} with Ollama ({model})..."
            )
            _validate_llm = validate_transacttime_with_llm if is_transacttime else validate_commission_with_llm
            ok, response = _validate_llm(
                trade_context=tc,
                spec_path=path,
                model=model,
                base_url=base_url,
                log_prefix=log_prefix,
                timeout=timeout_sec,
                logger=logger,
                step_id=str(step_id),
                llm_sidecar_log_dir=(
                    Path(run_state["case_log_dir"])
                    if isinstance(run_state, dict) and run_state.get("case_log_dir")
                    else STRESS_LOG_DIR_TS
                ),
            )
            if not is_transacttime:
                print(f"{log_prefix} Step {step_id}: LLM response{row_llm}:\n{response}")
            verdict_ok, verdict_reason = classify_commission_llm_verdict(ok, response)
            if is_transacttime:
                llm_line = (
                    f"{log_prefix} Step {step_id}: tm_execution Tag 60 LLM{row_llm}: "
                    f"{'PASS' if verdict_ok else 'FAIL'} — {verdict_reason}"
                )
                print(llm_line)
                logger.info(sanitize_for_logging(llm_line))
            else:
                logger.info(
                    sanitize_for_logging(
                        f"{log_prefix} Step {step_id}: LLM validation{row_llm} completed "
                        f"(call_ok={ok}, verdict_pass={verdict_ok}, {verdict_reason})"
                    )
                )
            if run_state is not None:
                from commission_cases_workbook import (
                    resolve_tran_id_for_llm_workbook,
                    resolve_workbook_snapshot_for_tran,
                )

                _tid = resolve_tran_id_for_llm_workbook(action, tc)
                _snap_copy = resolve_workbook_snapshot_for_tran(run_state, _tid)
                _ftv = tc.get("fix_tag_values") if isinstance(tc, dict) else None
                _ht = {str(x).strip() for x in (_snap_copy.get("highlight_tags") or []) if str(x).strip()}
                if isinstance(_ftv, dict) and _ftv:
                    _ht |= {str(k).strip() for k in _ftv if str(k).strip()}
                _ht.update({"60"} if is_transacttime else {"54", "22034"})
                _snap_copy["highlight_tags"] = sorted(
                    _ht, key=lambda z: (int(z) if str(z).isdigit() else 999, str(z))
                )
                _run_entry: Dict[str, Any] = {
                    "step_id": step_id,
                    "passed": verdict_ok,
                    "detail": verdict_reason,
                    "call_ok": ok,
                    "response_excerpt": (response or "")[:5000],
                    "tran_id": _tid,
                    "workbook_snapshot": _snap_copy,
                }
                if _llm_ri is not None:
                    _run_entry["query_step_row"] = _llm_ri
                run_state.setdefault("llm_runs", []).append(_run_entry)
            if action.get('fail_on_reject') and ok and response and 'reject' in response.lower():
                err = f"{log_prefix} Step {step_id}: LLM indicated REJECT{row_llm} - {response[:300]}"
                logger.error(sanitize_for_logging(err))
                raise AssertionError(err)
            if not ok:
                logger.warning(
                    sanitize_for_logging(
                        f"{log_prefix} Step {step_id}: Ollama call failed{row_llm}: {response[:500]}"
                    )
                )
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
        timeout_sec = action.get('timeout')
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
        from tag60_transacttime_verify import (
            apply_tm_execution_from_query_results,
            compare_tag60_expected_tags,
            resolve_tag60_verify_action,
        )

        tag60_only = bool(action.get("tag60_only"))
        if tag60_only or action.get("tag60_et_to_utc"):
            action = apply_tm_execution_from_query_results(action, query_results)
            action = resolve_tag60_verify_action(action)
        if not linux_credentials:
            error_msg = f"{log_prefix} Step {step_id}: verify_fix_tags requires linux_credentials in JSON"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            raise ValueError(error_msg)
        log_file = action.get('log_file') or "/home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/logs/trace-service.log"
        search_text = action.get('search_text') or "FIXTransformation:192"
        base_required = list(action.get("required_substrings") or [])
        wv_trace = bool(action.get("wire_verify_from_trace_details_select"))
        if wv_trace and not (action.get("tags") or []):
            tags = ["12", "13", "22034", "22016"]
        else:
            tags = action.get("tags") or (["60"] if tag60_only else ["80", "32"])
        # Always extract/print Tag 60 (TransactTime) and Tag 1015 (AsOf) for console visibility
        _tag_list = [str(t) for t in tags]
        for _extra in ("60", "1015"):
            if _extra not in _tag_list:
                _tag_list.append(_extra)
        tags = _tag_list
        sender_tag = str(action.get('sender_tag', '49'))
        sender_not_equals = str(action.get('sender_not_equals', 'FNRA'))
        use_fix_trade_report_id = bool(action.get('use_fix_trade_report_id', False))
        from verify_fix_log_scope import (
            DEFAULT_LOG_HEAD_MAX_LINES,
            DEFAULT_LOG_LINES_AFTER_FIX_REPORT_ANCHOR,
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
            slice_log_lines_from_start_through_fix_report_anchor,
            trade_capture_candidate_matches_fix_report_id,
        )

        tail_lines = int(action.get('tail_lines', DEFAULT_VERIFY_TAIL_LINES))
        timeout_sec = int(action.get('timeout', 60))

        id_ver_fo = action.get('id_ver_fo')
        stars_reference_id = action.get('stars_reference_id', testcase_id)

        tail_command = f"tail -n {tail_lines} {log_file}"
        tail_stdout, tail_stderr, tail_exit = run_linux_command(
            linux_credentials, tail_command, timeout=timeout_sec
        )
        if tail_exit != 0:
            err = (
                f"{log_prefix} Step {step_id}: Failed to read log tail {log_file} "
                f"(exit_code={tail_exit}) {tail_stderr[:300]}"
            )
            logger.error(sanitize_for_logging(err))
            print(f"❌ {err}")
            raise RuntimeError(err)

        tail_lines_buf = tail_stdout.splitlines()
        logger.info(
            sanitize_for_logging(
                f"{log_prefix} Step {step_id}: verify_fix_tags tail read {len(tail_lines_buf)} lines from {log_file}"
            )
        )

        scope_from_start = bool(action.get("verify_fix_log_scope_from_start_until_fix_report_id", True))
        head_max = int(action.get("log_head_max_lines", DEFAULT_LOG_HEAD_MAX_LINES))
        plus_after_anchor = int(
            action.get("log_lines_after_fix_report_id_anchor", DEFAULT_LOG_LINES_AFTER_FIX_REPORT_ANCHOR)
        )
        _may_have_fix_report_id = bool(
            use_fix_trade_report_id
            or action.get("query_step_id")
            or (action.get("fix_trade_report_id") and str(action.get("fix_trade_report_id")).strip())
        )
        head_lines_buf: Optional[List[str]] = None
        if scope_from_start and _may_have_fix_report_id:
            head_command = f"head -n {head_max} {log_file}"
            head_stdout, head_stderr, head_exit = run_linux_command(
                linux_credentials, head_command, timeout=timeout_sec
            )
            if head_exit != 0:
                logger.warning(
                    sanitize_for_logging(
                        f"{log_prefix} Step {step_id}: head read failed (exit_code={head_exit}) "
                        f"{head_stderr[:200]!r}; using tail-only window"
                    )
                )
            else:
                head_lines_buf = head_stdout.splitlines()
                logger.info(
                    sanitize_for_logging(
                        f"{log_prefix} Step {step_id}: verify_fix_tags head read {len(head_lines_buf)} lines "
                        f"(max={head_max}) for FixTradeReportID anchor scan (571/572)"
                    )
                )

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

        trace_row_indices = _trace_row_indices_for_verify_fix_tags(
            action, query_results, wv_trace=wv_trace
        )
        if wv_trace and action.get("query_step_id") is None:
            logger.warning(
                sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: wire_verify_from_trace_details_select is set but "
                    f"query_step_id is missing — cannot scope FIX by TRACE_DETAILS FixTradeReportID per row"
                )
            )

        multi_row = len(trace_row_indices) > 1
        for loop_idx, cycle_ri in enumerate(trace_row_indices):
            sub_action = {**action, "query_step_row": cycle_ri}
            fix_trade_report_id = _resolve_fix_trade_report_id_for_verify(
                sub_action,
                cursor,
                query_results,
                stars_reference_id=str(stars_reference_id),
                id_ver_fo=id_ver_fo,
                use_fix_trade_report_id=use_fix_trade_report_id,
            )
            scope_note = ""
            if scope_from_start and head_lines_buf is not None and fix_trade_report_id:
                rid_anchor = str(fix_trade_report_id).strip()
                sliced = slice_log_lines_from_start_through_fix_report_anchor(
                    head_lines_buf,
                    rid_anchor,
                    lines_after_anchor=plus_after_anchor,
                )
                if sliced is not None:
                    lines = sliced
                    scope_note = (
                        f" (log from line 1 through first 571/572={rid_anchor} + {plus_after_anchor} lines; "
                        f"{len(lines)} lines)"
                    )
                else:
                    lines = tail_lines_buf
                    logger.warning(
                        sanitize_for_logging(
                            f"{log_prefix} Step {step_id}: FixTradeReportID {rid_anchor!r} not found "
                            f"as 571/572 in first {len(head_lines_buf)} lines of {log_file} "
                            f"(log_head_max_lines={head_max}); using tail -n {tail_lines}"
                        )
                    )
            else:
                lines = tail_lines_buf

            active_stdout = "\n".join(lines)
            logger.info(
                sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: verify_fix_tags working set {len(lines)} lines{scope_note}"
                )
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
                indexed_base = collect_trade_capture_fnra_candidates(
                    lines,
                    trade_capture_sentinel=trade_sentinel,
                    dest_compid_substring=dest_substr,
                    anchor_search_text=str(search_text).strip() or None,
                    anchor_radius_lines=anchor_radius,
                )
            else:
                indexed_base = [
                    (i, ln)
                    for i, ln in enumerate(lines)
                    if search_text in ln and not line_is_received_response_message(ln)
                ]
                if not indexed_base:
                    fallback_search = str(
                        action.get("fallback_search_text", "TradeCaptureReport to be sent is")
                    )
                    indexed_base = [
                        (i, ln)
                        for i, ln in enumerate(lines)
                        if fallback_search in ln and not line_is_received_response_message(ln)
                    ]
            required_substrings = list(base_required)
            if fix_trade_report_id:
                required_substrings = required_substrings + [str(fix_trade_report_id).strip()]

            indexed_candidates = list(indexed_base)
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
            row_suffix = (
                f" TRACE_DETAILS row[{cycle_ri}]"
                if multi_row
                else ""
            )
            logger.info(sanitize_for_logging(
                f"{log_prefix} Step {step_id}: verify_fix_tags{row_suffix} candidates={len(indexed_candidates)} "
                f"search={search_text!r}"
            ))
            if not indexed_candidates:
                logger.warning(
                    sanitize_for_logging(
                        f"{log_prefix} Step {step_id}: verify_fix_tags{row_suffix} no matching lines "
                        f"(strict_fnra={strict_trade_capture_fnra}, tail_lines={tail_lines}, "
                        f"log_head_max_lines={head_max if scope_from_start else 'n/a'}). "
                        f"trace-gateway.log + TRADE RESPONSE needs verify_trade_capture_outbound_fnra_only=false "
                        f"(or leave unset; runner infers it). Increase tail_lines / anchor radius if activity is older."
                    )
                )

            extracted = {str(tag): None for tag in tags}
            fix_22016 = None
            fix_log_line_for_workbook = ""
            window = ""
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
                for t in tags:
                    k = str(t)
                    extracted[k] = _extract_fix_tag_delimited_any(fix_line, k)
                start = max(0, line_index - win_b)
                end = min(len(lines), line_index + win_a)
                window = join_log_window_excluding_received(lines, start, end)
                _log_chunked(
                    logger,
                    f"{log_prefix} Step {step_id}: verify_fix_tags{row_suffix} log_window",
                    window,
                )
                for t in tags:
                    k = str(t)
                    if extracted.get(k) is None:
                        extracted[k] = _extract_fix_tag_last_delimited_any(window, k)
                if not strict_trade_capture_fnra:
                    for t in tags:
                        k = str(t)
                        if extracted.get(k) is None:
                            extracted[k] = _extract_fix_tag_last_delimited_any(active_stdout, k)
                if not fix_trade_report_id:
                    fix_trade_report_id = (
                        _extract_fix_tag_last_delimited_any(fix_line, "571")
                        or _extract_fix_tag_last_delimited_any(fix_line, "572")
                        or _extract_fix_tag_last_delimited_any(window, "571")
                        or _extract_fix_tag_last_delimited_any(window, "572")
                    )
                fix_22016 = _extract_fix_tag_last_delimited_any(window, "22016") or _extract_fix_tag_last_delimited_any(
                    fix_line, "22016"
                )
                if not strict_trade_capture_fnra:
                    fix_22016 = fix_22016 or _extract_fix_tag_last_delimited_any(active_stdout, "22016")
                for tk in ("12", "13", "22034"):
                    if extracted.get(tk) is None:
                        extracted[tk] = _extract_fix_tag_last_delimited_any(window, tk) or _extract_fix_tag_last_delimited_any(
                            fix_line, tk
                        )
                        if not strict_trade_capture_fnra:
                            extracted[tk] = extracted[tk] or _extract_fix_tag_last_delimited_any(active_stdout, tk)
            else:
                print(
                    f"{log_prefix} Step {step_id}: No matching line found{row_suffix}, "
                    f"continuing with NOT found values"
                )

            tags_msg = ", ".join([f"{k}={v if v is not None else 'NOT found'}" for k, v in extracted.items()])
            print(
                f"{log_prefix} Step {step_id}: verify_fix_tags{row_suffix} "
                f"FixTradeReportID={fix_trade_report_id or 'NOT found'} | {tags_msg}"
            )
            logger.info(
                sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: verify_fix_tags{row_suffix} -> "
                    f"FixTradeReportID={fix_trade_report_id or 'NOT found'} | {tags_msg}"
                )
            )
            # Always surface Tag 60 (TransactTime) and Tag 1015 (AsOf) on console
            print("")
            print(f"{log_prefix} Step {step_id}: FIX outbound tags from trace-service.log{row_suffix}")
            print(f"  Tag 60   (TransactTime) = {extracted.get('60') if extracted.get('60') is not None else 'NOT found'}")
            print(f"  Tag 1015 (AsOf)         = {extracted.get('1015') if extracted.get('1015') is not None else 'NOT found'}")
            print("")
            logger.info(
                sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: FIX Tag60={extracted.get('60')!r} Tag1015={extracted.get('1015')!r}"
                )
            )
            record_toe_log_tags(
                run_state,
                tran_id=id_ver_fo,
                fix_trade_report_id=str(fix_trade_report_id).strip() if fix_trade_report_id else None,
                tag60=extracted.get("60"),
                tag1015=extracted.get("1015"),
            )

            # Optional exact assert for Tag 1015 (AsOf) from expected_tags
            exp_tags = action.get("expected_tags") or {}
            if "1015" in exp_tags or action.get("expected_1015") is not None:
                exp_1015 = str(action.get("expected_1015") if action.get("expected_1015") is not None else exp_tags.get("1015")).strip()
                act_1015 = extracted.get("1015")
                act_s = "" if act_1015 is None else str(act_1015).strip()
                # Treat missing/blank AsOf as "0" when expected is 0
                if exp_1015 in ("0", "N", "BLANK", "") and act_s in ("", "0", "N", "None", "NULL"):
                    ok_1015 = True
                else:
                    ok_1015 = act_s == exp_1015
                if ok_1015:
                    msg_1015 = f"{log_prefix} Step {step_id}: Tag 1015 (AsOf) PASS — wire={act_s or '0/blank'} expected={exp_1015}"
                    print(msg_1015)
                    logger.info(sanitize_for_logging(msg_1015))
                    if run_state is not None:
                        run_state.setdefault("python_passed", []).append(
                            f"step {step_id} verify_fix_tags{row_suffix}: Tag 1015 PASS"
                        )
                else:
                    msg_1015 = f"{log_prefix} Step {step_id}: Tag 1015 (AsOf) FAIL — wire={act_s!r} expected={exp_1015!r}"
                    print(msg_1015)
                    logger.error(sanitize_for_logging(msg_1015))
                    if run_state is not None:
                        run_state["has_failures"] = True
                        run_state.setdefault("python_failed", []).append(
                            f"step {step_id} verify_fix_tags{row_suffix}: Tag 1015 expected={exp_1015} got={act_s!r}"
                        )

            if tag60_only and (
                action.get("tag60_et_to_utc") or action.get("tag60_compare_mode")
            ) and action.get("expected_tags"):
                # Tag 60 compare only (ignore 1015 in Tag60 UTC matcher)
                # Modes: exact ET→UTC match, or soft gt_sys (wire > system time ± grace)
                exp_compare = {"60": extracted.get("60")}
                action_for_t60 = dict(action)
                et = dict(action.get("expected_tags") or {})
                et.pop("1015", None)
                action_for_t60["expected_tags"] = et
                _t60_pass, _t60_mis, verdict_msg = compare_tag60_expected_tags(action_for_t60, exp_compare)
                print(verdict_msg)
                logger.info(sanitize_for_logging(verdict_msg))
                if _t60_mis and run_state is not None:
                    detail = "; ".join(
                        f"{k}: expected={exp}, actual={act}" for k, exp, act in _t60_mis
                    )
                    run_state["has_failures"] = True
                    run_state.setdefault("python_failed", []).append(
                        f"step {step_id} verify_fix_tags{row_suffix}: FIX tag mismatch -> {detail}"
                    )
                elif run_state is not None:
                    run_state.setdefault("python_passed", []).append(
                        f"step {step_id} verify_fix_tags{row_suffix}: tm_execution Tag 60 PASS"
                    )
            if run_state is not None and not tag60_only:
                from commission_cases_workbook import store_commission_workbook_verify_snapshot

                _wb_tran = action.get("id_ver_fo")
                _wb_tran_s = (
                    str(_wb_tran).strip() if _wb_tran is not None and str(_wb_tran).strip() != "" else None
                )
                append_wb = bool(action.get("workbook_append_fix_log"))
                if multi_row and loop_idx > 0:
                    append_wb = True
                store_commission_workbook_verify_snapshot(
                    run_state,
                    fix_log_line=fix_log_line_for_workbook,
                    extracted=extracted,
                    fix_22016=fix_22016,
                    tags=tags,
                    expected_tags=action.get("expected_tags") or {},
                    tran_id=_wb_tran_s,
                    append_fix_log=append_wb,
                    fix_log_q_row_below=bool(action.get("workbook_fix_log_q_row_below")),
                    fix_trade_report_id=str(fix_trade_report_id).strip() if fix_trade_report_id else None,
                )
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
            'linux', 'windows', 'verify_fix_tags', 'llm_validate_commission', 'llm_validate_transacttime', 'verify_gateway_log_patterns',
            'verify_gateway_logs_clean', 'python_gateway_log_summary', 'llm_gateway_log_summary',
        ]
        error_msg = (
            f"{log_prefix} Step {step_id}: Unknown action type '{action_type}'. "
            f"Supported types: {', '.join(supported_types)}"
        )
        logger.error(sanitize_for_logging(error_msg))
        print(f"❌ {error_msg}")
        raise ValueError(error_msg)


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


def execute_step(step: Dict[str, Any], cursor: pyodbc.Cursor, testcase_id: str,
                 midnight_yesterday: str = None, current_timestamp: str = None,
                 query_results: Optional[Dict] = None, json_filename: str = '',
                 all_steps: List[Dict[str, Any]] = None,
                 linux_credentials: Optional[Dict[str, Any]] = None,
                 run_state: Optional[Dict[str, Any]] = None,
                 ollama_config: Optional[Dict[str, Any]] = None) -> None:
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
    print(f"\n{log_prefix} Starting Step {step_id}: {title}")
    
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
            action, cursor, testcase_id, step_id, midnight_yesterday, current_timestamp,
            query_results, json_filename, linux_credentials, run_state, ollama_config,
        )
    
    logger.info(sanitize_for_logging(f"{log_prefix} Completed Step {step_id}: {title}"))
    log_step_frame(
        logger,
        sanitize_for_logging,
        log_prefix=log_prefix,
        step_id=str(step_id),
        title=str(title),
        phase="STEP_END",
    )
    print(f"{log_prefix} Completed Step {step_id}: {title}\n")


def process_json_file(json_file_path: Path) -> Optional[Dict[str, Any]]:
    """Processes a single JSON testcase file."""
    per_case_log: Optional[Path] = None
    run_state: Dict[str, Any] = {
        'has_failures': False,
        'python_passed': [],
        'python_failed': [],
        'llm_runs': [],
    }
    testcase_id = 'Unknown'
    try:
        with per_json_file_logging(json_file_path) as pcl:
            per_case_log = pcl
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
            case_log_dir = per_json_case_log_dir(_SECURITY_TYPE_TS, json_file_path)
            json_stem = json_file_log_stem(json_file_path)
            run_state['case_log_dir'] = str(case_log_dir)
            run_state['analysis_log_dir'] = str(case_log_dir)
            run_state['analysis_log_stem'] = json_stem
            run_state['security_type'] = _SECURITY_TYPE_TS
            description = testcase.get('description', 'No description')
            raw_db_creds = testcase.get('database_credentials', {})
            linux_credentials = testcase.get('linux_credentials') or {}
            ollama_config = dict(testcase.get('ollama') or {})
            # Always use the per-testcase folder (ignore JSON analysis_log_dir=logs/TS).
            ollama_config['analysis_log_dir'] = str(case_log_dir)
            ollama_config['security_type'] = _SECURITY_TYPE_TS
            steps = _sort_steps_for_execution(testcase.get('steps', []))

            begin_toe_excel_run(
                run_state,
                json_file_path,
                str(testcase_id),
                logger=logger,
                sanitize_for_logging=sanitize_for_logging,
            )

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
                query_results = {}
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
                        step_copy['actions'] = [{'type': 'select', 'statement': step_copy['query']}]
                    if not step_copy.get('title') and step_copy.get('description'):
                        step_copy['title'] = step_copy['description']

                    execute_step(
                        step_copy, cursor, testcase_id, midnight_yesterday, current_timestamp, query_results, json_filename,
                        all_steps=steps, linux_credentials=linux_credentials, run_state=run_state,
                        ollama_config=ollama_config,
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

            llm_runs = run_state.get('llm_runs') or []
            if not llm_runs:
                llm_overall = 'N/A'
            elif all(r.get('passed') for r in llm_runs):
                llm_overall = 'PASS'
            else:
                llm_overall = 'FAIL'
            py_fail = bool(run_state.get('has_failures'))
            toe_write = write_toe_excel_jk_once(
                json_file_path,
                str(testcase_id),
                run_state,
                logger=logger,
                log_prefix=f"[{testcase_id}]",
                sanitize_for_logging=sanitize_for_logging,
            ) or {}
            emit_runner_result(
                file=json_file_path.name,
                testcase_id=str(testcase_id),
                python_has_failures=py_fail,
                excel_write={"toe_excel_updated": bool(toe_write.get("excel_updated"))},
                runner="rates",
            )
            return {
                'json_file': json_file_path.name,
                'testcase_id': testcase_id,
                'per_case_log': str(per_case_log),
                'llm_overall': llm_overall,
                'python_has_failures': py_fail,
            }

    except json.JSONDecodeError as e:
        logger.error(f"Error parsing JSON file {json_file_path.name}: {e}")
        print(f"Error: Invalid JSON in {json_file_path.name}: {e}")
        emit_runner_result(
            file=json_file_path.name,
            testcase_id=json_file_path.stem,
            python_has_failures=True,
            error=f"invalid JSON: {e}",
            runner="rates",
        )
        return None

    except Exception as e:
        logger.error(f"Error processing {json_file_path.name}: {e}")
        print(f"Error processing {json_file_path.name}: {e}")
        toe_write = {}
        try:
            toe_write = write_toe_excel_jk_once(
                json_file_path,
                str(testcase_id),
                run_state,
                logger=logger,
                log_prefix=f"[{testcase_id}]",
                sanitize_for_logging=sanitize_for_logging,
            ) or {}
        except Exception:
            pass
        emit_runner_result(
            file=json_file_path.name,
            testcase_id=json_file_path.stem,
            python_has_failures=True,
            excel_write={"toe_excel_updated": bool(toe_write.get("excel_updated"))},
            error=str(e),
            runner="rates",
        )
        return None

    finally:
        _rates_finalize_per_case_log(per_case_log, run_state, testcase_id, json_file_path)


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
    for json_file in json_files:
        case_dir, json_stem = begin_per_json_case_log_session(
            logger, _SECURITY_TYPE_TS, json_file
        )
        summary = process_json_file(json_file)
        finalize_json_case_log_folder_after_run(
            logger,
            case_dir,
            json_stem,
            failed=json_testcase_run_failed(summary),
        )
        # Always archive after a run attempt (pass or fail) so input/ is consumed.
        try:
            if json_file.is_file():
                archived = archive_processed_testcase(json_file)
                logger.info(f"Archived processed file to {archived}")
                print(f"Archived to {archived}")
        except Exception as arch_exc:
            logger.error(f"Could not archive {json_file.name}: {arch_exc}")
            print(f"Warning: could not archive {json_file.name}: {arch_exc}")
        summaries.append(summary)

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
    log_dir = STRESS_LOG_DIR_TS
    log_dir.mkdir(parents=True, exist_ok=True)
    json_folder = STRESS_INPUT_DIR
    jfiles = resolve_testcase_files_from_cli()
    stars0 = json_file_log_stem(jfiles[0]) if jfiles else "no_json"
    bootstrap_dir = per_json_case_log_dir(_SECURITY_TYPE_TS, jfiles[0]) if jfiles else STRESS_LOG_DIR_TS
    log_file = bootstrap_dir / suite_complete_details_log_name(stars0, _SECURITY_TYPE_TS)
    console_log_file = bootstrap_dir / suite_console_log_name(stars0, _SECURITY_TYPE_TS)
    _run_id = make_stars_run_id()
    set_trace_run_id(_run_id)
    logger = setup_logger(str(log_file))
    emit_session_banner(
        logger,
        sanitize_for_logging,
        suite_label="Rates (TS)",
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

