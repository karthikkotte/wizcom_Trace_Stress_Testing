import json
import os
import sys
import pyodbc
import logging
import re
import time
import traceback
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
    PYTHON_ANALYSIS_HEADING,
    execute_llm_gateway_log_summary,
    execute_python_gateway_log_summary,
    execute_verify_gateway_log_patterns,
    execute_verify_gateway_logs_clean,
    resolve_analysis_log_paths,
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
    make_stars_run_id,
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
    write_stress_analysis_log,
    STRESS_INPUT_DIR,
    STRESS_LOG_DIR_SP,
    json_file_log_stem,
    per_json_case_log_dir,
)

_SECURITY_TYPE_SP = "SP"

try:
    from llm_commission_validation import (
        validate_commission_with_llm,
        validate_transacttime_with_llm,
        classify_commission_llm_verdict,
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
            
            if col_clean in date_columns_midnight:
                updated_values.append(f"'{midnight_yesterday}'")
            elif col_clean in date_columns_current:
                updated_values.append(f"'{current_timestamp}'")
            else:
                updated_values.append(val)
        
        # Reconstruct SQL: find VALUES ( and the matching closing paren (nested parens allowed)
        values_start = re.search(r'VALUES\s*\(', sql_statement, re.IGNORECASE)
        if not values_start:
            return sql_statement
        paren_start = values_start.end() - 1  # index of opening (
        depth = 0
        in_quotes = False
        quote_char = None
        i = paren_start
        while i < len(sql_statement):
            c = sql_statement[i]
            if not in_quotes:
                if c == '(':
                    depth += 1
                elif c == ')':
                    depth -= 1
                    if depth == 0:
                        break
            if c in ("'", '"') and (i == 0 or sql_statement[i - 1] != '\\'):
                if not in_quotes:
                    in_quotes = True
                    quote_char = c
                elif c == quote_char:
                    in_quotes = False
            i += 1
        values_end = i + 1  # past the closing )
        new_sql = (
            sql_statement[:values_start.start()]
            + f'VALUES ({", ".join(updated_values)})'
            + sql_statement[values_end:]
        )
        return new_sql
    
    except Exception as e:
        logger.warning(f"Error updating SQL with dates: {e}. Using original SQL.")
        return sql_statement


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
    """Builds INSERT INTO trace_trades statement from step metadata using cursor data template."""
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
    
    # Build the INSERT statement using the template format
    insert_sql = f"""INSERT INTO trace_trades (id_firm,id_ofc,id_ctrl_tran_stars,id_tran_stars,stars_trade_id,id_sts_trd,id_ver_fo,trace_status,adapter_comments,id_brkr_jpmsi,id_acc_cpty,id_scty_jpm,id_cpty_mpid,id_jpm_mpid,id_ind_td_ms_sl_il,id_sts_cp_trd,pr_imnt_trd_trcy,pr_imnt_trd_ent,ct_unt_scty_trd,am_cfv,id_prtf_stars,id_oper_aprv_trd,id_typ_trd_stars,id_trade_rel,rt_int_ctrt,id_typ_imnt_trd,id_oper_upd,tx_mnem_trdr,tx_desc_trd_it_sh,id_agency,product_indicator,reportable,id_cpcty_trd,rt_factor,id_spec_trade,memo,price_override,trace_error_codes,late_ind,id_ver_trace,id_process,id_feed,trace_trd_id,special_price_ind,special_price_memo,counterparty_name,is_ecn,subprod_type,trade_activity_code,trade_resp_code,trade_cancel_type,trade_amend_type,trade_comments,market_type,yield_to_worst,muni_ref,spl_proc_flag,ind_no_remuneration,ats_execution_mpid,price_type,when_issued_indicator,ext_trd_id,branch_seq_code,trader_desk,trade_source,security_symbol,fix_rp_executing_firm,fix_rp_entering_firm,fix_rp_giveup_firm,fix_rp_clearing_firm_number,fix_cp_executing_firm,fix_cp_entering_firm,fix_cp_giveup_firm,fix_cp_clearing_firm_number,process_code,id_isin,trader_region,sales_region,ust_primary_hedge,hold_trade,athena_trd_id,tm_execution,fnra_ctrl_num,dt_entr_tran,dt_entr_trd,dt_chng_oper,dt_creation,dt_eff_factor,trade_execution_datetime,dt_ctrl_trace,dt_preparation,dt_sett_ctrt,trade_activity_date) VALUES (6,1,'C',1,'{stars_trade_id}','{id_sts_trd}',{id_ver_fo},'DNR',NULL,'brokerte','946671','826802KL6','BCAP','JPMS','R','WIZU',{pr_imnt_trd_trcy},'00',100000.0,17250.0,'portf','Testing','S','N',0.956,99,'web_ope','CABM1002','CABM','P','ABSX','Y','P',1.0,'W','UBS','N',NULL,NULL,0,281,'STARS',NULL,NULL,NULL,'cpname','Y','ABSX',4568,'Groputest','testingca','testingca',NULL,NULL,0.0,NULL,NULL,NULL,'BCAP','B',NULL,NULL,'T','tradedesk','tradesource','SYMBOl',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'00:48:05.523523',NULL,'{midnight_yesterday}','{midnight_yesterday}','{midnight_yesterday}','{midnight_yesterday}','{current_timestamp}','{current_timestamp}','{current_timestamp}','{current_timestamp}','{current_timestamp}','{current_timestamp}')"""
    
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
        
        # Prefer modern drivers; fall back to whatever SQL Server ODBC is installed.
        preferred = [
            "ODBC Driver 18 for SQL Server",
            "ODBC Driver 17 for SQL Server",
            "ODBC Driver 13 for SQL Server",
            "SQL Server",
        ]
        installed = set(pyodbc.drivers())
        driver = next((d for d in preferred if d in installed), None)
        if not driver:
            raise pyodbc.Error(
                f"No SQL Server ODBC driver found. Installed: {sorted(installed)}"
            )

        server_spec = f"{server},{port}" if port else server
        conn_str = (
            f"DRIVER={{{driver}}};"
            f"SERVER={server_spec};"
            f"DATABASE={database};"
            f"UID={username};"
            f"PWD={password};"
        )
        if "ODBC Driver" in driver:
            conn_str += "TrustServerCertificate=yes;"

        logger.info(f"Connecting with ODBC driver '{driver}' to {server_spec}/{database}")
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


def _fix_expected_tag_value_matches_wire(expected: Any, actual: Optional[str]) -> bool:
    """JSON ``expected_tags`` / TRACE_DETAILS→FIX: ``Blank`` means absent or empty on wire."""
    exp_s = str(expected).strip()
    act_s = "" if actual is None else str(actual).strip()
    if act_s == exp_s:
        return True
    if exp_s.upper() == "BLANK" and act_s == "":
        return True
    # Numeric soft-match (Quantity/Price/Factor formatting differences)
    try:
        if exp_s.upper() != "BLANK" and act_s != "" and float(exp_s) == float(act_s):
            return True
    except (TypeError, ValueError):
        pass
    return False


def _trace_details_cell_to_fix_expected(col: str, raw: Any) -> Optional[str]:
    """Map a TRACE_DETAILS select cell to the expected FIX wire string (or None to skip)."""
    col_u = str(col).strip()
    if raw is None:
        blank_ok = {
            "PriceOverride", "FixRPGiveUpFirmID", "ExecutionTime", "AsOf",
            "NoRemunerationIndicator", "ATSExecutionMPID", "SpecialPriceIndicator",
            "SpecialPriceMemo", "TradeModifier2", "TradeModifier4", "Factor",
            "SpecialProcessingFlag", "ControlNumber",
        }
        if col_u in blank_ok:
            return "Blank"
        return None
    s = str(raw).strip()
    if s == "" or s.lower() == "none":
        return "Blank"
    if col_u == "BSIndicator":
        side = s.upper()
        if side == "B":
            return "1"
        if side == "S":
            return "2"
        return s
    if col_u in ("SellerCommission", "BuyerCommission"):
        try:
            if float(s) == 0.0:
                return "Blank"
        except (TypeError, ValueError):
            pass
        return s
    if col_u == "NoRemunerationIndicator":
        return s if s else "Blank"
    return s


# TRACE_DETAILS → FIX tags for SP NativeFix outbound TradeCapture (validated vs wire).
# SP uses LastPx (31) not Price (44); SecurityID (48) carries Symbol when 22=8 (not CUSIP);
# Symbol tag 55 is typically omitted on that path.
# TradeModifier2=22002 (ABS P/S); TradeModifier4=22004 (O=Specified Pool); SpecialProcessingFlag=22005.
_TRACE_DETAILS_COL_TO_FIX_TAG: Dict[str, str] = {
    "FixTradeReportID": "571",
    "Quantity": "32",
    "Price": "31",
    "BSIndicator": "54",
    "ReportingPartyCapacity": "528",
    "NoRemunerationIndicator": "22034",
    "Factor": "228",
    "TradeModifier2": "22002",
    "TradeModifier4": "22004",
    "SpecialProcessingFlag": "22005",
    "PriceType": "423",
}


def _query_results_rows_for_step(
    query_results: Optional[Dict[str, Any]], qsid: Any
) -> Optional[List[Any]]:
    if query_results is None or qsid is None:
        return None
    sid = str(qsid)
    rows = query_results.get(sid)
    if rows is None:
        try:
            rows = query_results.get(int(sid))
        except (TypeError, ValueError):
            rows = None
    if isinstance(rows, list):
        return rows
    return None


def _row_get_ci(row: Dict[str, Any], name: str) -> Any:
    if not isinstance(row, dict):
        return None
    if name in row:
        return row.get(name)
    want = str(name).lower()
    for ck, cv in row.items():
        if str(ck).lower() == want:
            return cv
    return None


def _control_date_yyyymmdd(raw: Any) -> str:
    """Normalize TRACE_DETAILS ControlDate to FIX LocalMktDate YYYYMMDD."""
    if raw is None:
        return ""
    if hasattr(raw, "strftime"):
        try:
            return raw.strftime("%Y%m%d")
        except Exception:
            pass
    s = str(raw).strip()
    if not s or s.lower() in ("none", "null"):
        return ""
    digits = re.sub(r"\D", "", s)
    if len(digits) >= 8:
        return digits[:8]
    return s


def _control_date_iso(raw: Any) -> str:
    """Normalize ControlDate to YYYY-MM-DD for SQL date compares."""
    ymd = _control_date_yyyymmdd(raw)
    if len(ymd) == 8 and ymd.isdigit():
        return f"{ymd[0:4]}-{ymd[4:6]}-{ymd[6:8]}"
    return ""


def _format_text_from_query(
    text: str,
    query_results: Optional[Dict[str, Any]],
    action: Dict[str, Any],
) -> str:
    """
    Substitute ``{ColumnName}`` placeholders from a prior SELECT row.

    Optional action keys:
      - query_step_id: step whose last SELECT row supplies values
      - query_step_row: row index (default 0)

    Special aliases:
      - {ControlDate_YYYYMMDD} / {ControlDate} → YYYYMMDD (FIX tag 22011 / CONVERT 112)
      - {ControlDate_ISO} → YYYY-MM-DD for SQL ``ControlDate='…'``
      - {ControlNumber} → ControlNumber (or NoControlNumber fallback)
      - {FixTradeReportID} → FixTradeReportID
    """
    if not text or "{" not in text:
        return text
    qsid = action.get("query_step_id")
    rows = _query_results_rows_for_step(query_results, qsid)
    if not rows:
        return text
    ri = _query_step_row_index(action, len(rows))
    row = rows[ri]
    if not isinstance(row, dict):
        return text

    values: Dict[str, str] = {}
    for ck, cv in row.items():
        key = str(ck)
        if cv is None:
            values[key] = ""
            values[key.lower()] = ""
        else:
            cell = str(cv).strip()
            values[key] = cell
            values[key.lower()] = cell

    ctrl_num = _row_get_ci(row, "ControlNumber")
    if ctrl_num is None or str(ctrl_num).strip() == "":
        ctrl_num = _row_get_ci(row, "NoControlNumber")
    ctrl_date = _row_get_ci(row, "ControlDate")
    if ctrl_date is None or str(ctrl_date).strip() == "":
        ctrl_date = _row_get_ci(row, "NoControlDate")
    ymd = _control_date_yyyymmdd(ctrl_date)
    iso = _control_date_iso(ctrl_date)
    values["ControlNumber"] = "" if ctrl_num is None else str(ctrl_num).strip()
    values["controlnumber"] = values["ControlNumber"]
    values["ControlDate_YYYYMMDD"] = ymd
    values["controldate_yyyymmdd"] = ymd
    values["ControlDate_ISO"] = iso
    values["controldate_iso"] = iso
    # Prefer YYYYMMDD in {ControlDate} for log greps (tag 22011) and CONVERT(...,112).
    values["ControlDate"] = ymd or ("" if ctrl_date is None else str(ctrl_date).strip())
    values["controldate"] = values["ControlDate"]
    ftr = _row_get_ci(row, "FixTradeReportID")
    values["FixTradeReportID"] = "" if ftr is None else str(ftr).strip()
    values["fixtradereportid"] = values["FixTradeReportID"]

    def _repl(match: re.Match) -> str:
        name = match.group(1)
        if name in values:
            return values[name]
        low = name.lower()
        if low in values:
            return values[low]
        return match.group(0)

    return re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)\}", _repl, text)


def _format_linux_command_from_query(
    command: str,
    query_results: Optional[Dict[str, Any]],
    action: Dict[str, Any],
) -> str:
    """Alias for linux commands — same placeholder rules as SQL SELECT."""
    return _format_text_from_query(command, query_results, action)


def _expected_tags_from_trace_details_row(row: Dict[str, Any]) -> Dict[str, str]:
    """Build expected_tags dict from a TRACE_DETAILS select row for FIX wire compare (SP)."""
    out: Dict[str, str] = {}
    if not isinstance(row, dict):
        return out

    def _row_get(name: str) -> Any:
        if name in row:
            return row.get(name)
        for ck, cv in row.items():
            if str(ck).lower() == name.lower():
                return cv
        return None

    # Prefer Seller/Buyer commission → Tag 12 (non-zero wins; else Blank)
    buy = _row_get("BuyerCommission")
    sell = _row_get("SellerCommission")
    tag12 = "Blank"
    for cand in (sell, buy):
        if cand is None:
            continue
        try:
            if float(str(cand).strip()) != 0.0:
                tag12 = str(cand).strip()
                break
        except (TypeError, ValueError):
            if str(cand).strip() and str(cand).strip().lower() != "none":
                tag12 = str(cand).strip()
                break
    out["12"] = tag12
    out["13"] = "3" if tag12 != "Blank" else "Blank"

    for col, tag in _TRACE_DETAILS_COL_TO_FIX_TAG.items():
        raw = _row_get(col)
        # SpecialProcessingFlag blank → FINRA default N on wire (Excel Actual / NativeFix)
        if col == "SpecialProcessingFlag":
            s = "" if raw is None else str(raw).strip()
            out[str(tag)] = s if s and s.lower() != "none" else "N"
            continue
        exp = _trace_details_cell_to_fix_expected(col, raw)
        if exp is not None:
            out[str(tag)] = exp

    # PriceOverride blank/null → FIX 9854=N (Excel Actual on SP DR)
    po = _row_get("PriceOverride")
    po_s = "" if po is None else str(po).strip()
    if not po_s or po_s.lower() in ("none", "n"):
        out["9854"] = "N"
    else:
        out["9854"] = po_s

    # SP wire: 48=Symbol (SecurityIDSource 22=8); 55 omitted; CUSIP stays in XML/DB only.
    symbol = _row_get("Symbol")
    cusip = _row_get("CUSIP")
    sym_s = "" if symbol is None else str(symbol).strip()
    cus_s = "" if cusip is None else str(cusip).strip()
    if sym_s and sym_s.lower() != "none":
        out["48"] = sym_s
        out["55"] = "Blank"
        out["22"] = "8"
    elif cus_s and cus_s.lower() != "none":
        out["48"] = cus_s
        out["55"] = "Blank"
        out["22"] = "1"
    else:
        out["48"] = "Blank"
        out["55"] = "Blank"

    # Price is LastPx (31) on SP outbound — never expect classic Price tag 44.
    out["44"] = "Blank"
    return out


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


def _ensure_match_evidence(run_state: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Compact DB + log evidence pack for Match Logic Ollama skill audit."""
    if run_state is None:
        return None
    pack = run_state.setdefault(
        "match_evidence",
        {"db": [], "logs": [], "testcase_id": run_state.get("testcase_id")},
    )
    if not isinstance(pack, dict):
        pack = {"db": [], "logs": []}
        run_state["match_evidence"] = pack
    pack.setdefault("db", [])
    pack.setdefault("logs", [])
    return pack


def _stars_id_from_select_sql(sql: str) -> str:
    """Best-effort stars_trade_id / StarsReferenceID from a SELECT WHERE clause."""
    if not sql:
        return ""
    m = re.search(
        r"(?:stars_trade_id|StarsReferenceID)\s*=\s*'([^']+)'",
        sql,
        flags=re.IGNORECASE,
    )
    return m.group(1) if m else ""


def _append_match_evidence_db(
    run_state: Optional[Dict[str, Any]],
    *,
    step_id: str,
    column: str,
    expected: Any,
    actual: Any,
    passed: bool,
    stars_trade_id: str = "",
) -> None:
    pack = _ensure_match_evidence(run_state)
    if pack is None:
        return
    pack["db"].append(
        {
            "step_id": str(step_id),
            "stars_trade_id": stars_trade_id or "",
            "column": column,
            "expected": "" if expected is None else str(expected),
            "actual": "" if actual is None else str(actual),
            "result": "PASS" if passed else "FAIL",
        }
    )


def _append_match_evidence_log(
    run_state: Optional[Dict[str, Any]],
    *,
    step_id: str,
    kind: str,
    command: str = "",
    stdout_snippet: str = "",
    passed: Optional[bool] = None,
    operator: str = "",
    expected: Any = None,
    actual: Any = None,
    message: str = "",
) -> None:
    pack = _ensure_match_evidence(run_state)
    if pack is None:
        return
    entry: Dict[str, Any] = {
        "step_id": str(step_id),
        "kind": kind,
        "command": (command or "")[:240],
        "stdout_snippet": (stdout_snippet or "")[:1200],
    }
    if passed is not None:
        entry["result"] = "PASS" if passed else "FAIL"
    if operator:
        entry["operator"] = operator
    if expected is not None:
        entry["expected"] = expected
    if actual is not None:
        entry["actual"] = actual
    if message:
        entry["message"] = message[:300]
    pack["logs"].append(entry)


def _build_concise_python_verification_report(
    run_state: Optional[Dict[str, Any]],
    *,
    testcase_id: str,
) -> str:
    """Short PASS/FAIL checklist for the dedicated PYTHON log (no row dumps)."""
    rs = run_state or {}
    pack = rs.get("match_evidence") or {}
    lines: List[str] = [
        "Python Verification Summary (Match Logic)",
        f"testcase_id={testcase_id}",
        "",
        "What was verified → result",
        "-" * 56,
    ]

    for row in pack.get("db") or []:
        lines.append(
            f"[{row.get('result')}] DB step={row.get('step_id')} "
            f"id={row.get('stars_trade_id') or '-'} "
            f"{row.get('column')} expected={row.get('expected')} actual={row.get('actual')}"
        )

    for row in pack.get("logs") or []:
        if row.get("result") in (None, "", "sample"):
            continue
        lines.append(
            f"[{row.get('result')}] LOG step={row.get('step_id')} "
            f"{row.get('kind')} "
            f"op={row.get('operator') or '-'} expected={row.get('expected')} actual={row.get('actual')}"
        )

    for row in pack.get("match_audit") or rs.get("match_audit_legs") or []:
        lines.append(
            f"[{row.get('result')}] MATCH_AUDIT StarsID={row.get('stars_trade_id') or '-'} "
            f"leg={row.get('label')} "
            f"TRACE_DETAILS(ControlDate={row.get('ControlDate')},"
            f"ControlNumber={row.get('ControlNumber')}) "
            f"MATCH_AUDIT(ControlDate={row.get('dashboard_ControlDate') or '-'},"
            f"ControlNumber={row.get('dashboard_ControlNumber') or '-'},"
            f"ReceivedDateTime={row.get('ReceivedDateTime') or '-'},"
            f"MatchControlNumber={row.get('MatchControlNumber') or '-'}) "
            f"cnt={row.get('cnt', '-')} FixTradeReportID={row.get('FixTradeReportID') or '-'}"
            + (f" reason={row.get('reason')}" if row.get("reason") else "")
        )

    for row in pack.get("timings") or rs.get("request_response_timings") or []:
        lines.append(
            f"[{row.get('result')}] TIMING leg={row.get('label')} "
            f"FixTradeReportID={row.get('FixTradeReportID') or '-'} "
            f"RequestTime={row.get('RequestTime') or '-'} "
            f"ResponseTime={row.get('ResponseTime') or '-'} "
            f"elapsed_ms={row.get('elapsed_ms') or '-'}"
            + (f" reason={row.get('reason')}" if row.get("reason") else "")
        )

    passed = [str(x) for x in (rs.get("python_passed") or [])]
    failed = [str(x) for x in (rs.get("python_failed") or [])]
    lines.append("")
    lines.append("Passed checks")
    lines.append("-" * 56)
    if passed:
        lines.extend(f"  + {p}" for p in passed)
    else:
        lines.append("  (none recorded)")
    lines.append("")
    lines.append("Failed checks")
    lines.append("-" * 56)
    if failed:
        lines.extend(f"  - {f}" for f in failed)
    else:
        lines.append("  (none)")

    audit_ok = rs.get("match_audit_passed")
    overall = "PASS" if (audit_ok is True and not rs.get("has_failures")) else (
        "PASS (MATCH_AUDIT ok; other failures earlier)" if audit_ok is True else "FAIL"
    )
    if rs.get("has_failures"):
        overall = "FAIL"
    elif audit_ok is True:
        overall = "PASS"
    elif audit_ok is False:
        overall = "FAIL"
    else:
        overall = "INCOMPLETE"

    lines.extend(
        [
            "",
            "=" * 56,
            f"OVERALL: {overall}",
            f"match_audit_passed={audit_ok}",
            f"has_failures={bool(rs.get('has_failures'))}",
            "JSON PASSED only when MATCH_AUDIT both legs PASS and no earlier failures.",
            "=" * 56,
        ]
    )
    return "\n".join(lines) + "\n"


def _write_python_verification_log(
    run_state: Optional[Dict[str, Any]],
    *,
    testcase_id: str,
    step_id: str,
    logger: logging.Logger,
    sanitize_for_logging: Any,
    log_prefix: str,
) -> None:
    """Write concise verification summary to trace-StressTesting-python_*_PYTHON.log."""
    report = _build_concise_python_verification_report(run_state, testcase_id=testcase_id)
    print(f"\n{log_prefix} Step {step_id}: Python verification summary:\n{report}")
    logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Python verification summary\n{report}"))
    paths = resolve_analysis_log_paths(testcase_id, {}, run_state)
    if not paths:
        return
    written = write_stress_analysis_log(
        paths,
        analyzer="python",
        heading=PYTHON_ANALYSIS_HEADING,
        body=report,
        testcase_id=testcase_id,
        step_id=step_id,
        mode="w",
    )
    for p in written:
        msg = f"{log_prefix} Step {step_id}: Python verification log -> {p}"
        print(msg)
        logger.info(sanitize_for_logging(msg))


def execute_action(action: Dict[str, Any], cursor: pyodbc.Cursor, testcase_id: str, step_id: str,
                   midnight_yesterday: str = None, current_timestamp: str = None,
                   query_results: Optional[Dict] = None, json_filename: str = '',
                   linux_credentials: Optional[Dict[str, Any]] = None,
                   linux_output: Optional[Dict[str, Dict[str, Any]]] = None,
                   run_state: Optional[Dict[str, Any]] = None,
                   ollama_config: Optional[Dict[str, Any]] = None) -> Optional[List[Dict]]:
    """Executes a single action from the JSON. Returns query results for SELECT statements."""
    action_type = action.get('type', '')
    # Normalize alternate JSON keys for Linux/print (e.g. "print": "msg" or "linux_command": "cmd")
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
                if action.get("query_step_id") is not None and "{" in statement:
                    before = statement
                    statement = _format_text_from_query(statement, query_results, action)
                    if statement != before:
                        logger.info(
                            sanitize_for_logging(
                                f"{log_prefix} Step {step_id}: SELECT placeholders from "
                                f"query_step_id={action.get('query_step_id')} -> {statement[:400]}"
                            )
                        )
                        print(
                            f"{log_prefix} Step {step_id}: SELECT after DB placeholders "
                            f"(query_step_id={action.get('query_step_id')}): {statement[:400]}"
                        )
                    if re.search(r"\{[A-Za-z_][A-Za-z0-9_]*\}", statement):
                        err = (
                            f"{log_prefix} Step {step_id}: unresolved SELECT placeholders "
                            f"(need FixTradeReportID/ControlDate/ControlNumber on "
                            f"query_step_id={action.get('query_step_id')}): {statement[:300]}"
                        )
                        logger.error(sanitize_for_logging(err))
                        print(f"❌ {err}")
                        if run_state is not None:
                            run_state["has_failures"] = True
                        raise ValueError(err)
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
                if run_state is not None:
                    run_state["last_select_sql"] = statement
                    run_state["last_select_step_id"] = str(step_id)

                record_toe_details_from_select(run_state, results)

                # Capture FixTradeReportID / ControlDate / ControlNumber for Match Logic evidence.
                if run_state is not None and results:
                    row0 = results[0] if isinstance(results[0], dict) else {}
                    ftr = _row_get_ci(row0, "FixTradeReportID")
                    cd = _row_get_ci(row0, "ControlDate")
                    cn = _row_get_ci(row0, "ControlNumber")
                    if ftr is not None or cd is not None or cn is not None:
                        pack = _ensure_match_evidence(run_state)
                        if pack is not None:
                            stars = (
                                _row_get_ci(row0, "StarsReferenceID")
                                or _stars_id_from_select_sql(statement)
                                or ""
                            )
                            pack.setdefault("fix_keys", []).append(
                                {
                                    "step_id": str(step_id),
                                    "stars_trade_id": str(stars or ""),
                                    "FixTradeReportID": (
                                        "" if ftr is None else str(ftr).strip()
                                    ),
                                    "ControlDate": _control_date_yyyymmdd(cd),
                                    "ControlNumber": (
                                        "" if cn is None else str(cn).strip()
                                    ),
                                }
                            )
                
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
        
        if not query_results or step_id not in query_results:
            error_msg = f"{log_prefix} Step {step_id}: No query results available for assertion"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            if run_state is not None:
                run_state['has_failures'] = True
            _append_match_evidence_db(
                run_state,
                step_id=step_id,
                column=column,
                expected=expected,
                actual="(no query results)",
                passed=False,
            )
            return None
        
        results = query_results[step_id]
        
        if not results:
            error_msg = f"{log_prefix} Step {step_id}: No rows returned for assertion on column '{column}'"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            if run_state is not None:
                run_state['has_failures'] = True
            _append_match_evidence_db(
                run_state,
                step_id=step_id,
                column=column,
                expected=expected,
                actual="(no rows)",
                passed=False,
                stars_trade_id=_stars_id_from_select_sql(
                    str((run_state or {}).get("last_select_sql") or "")
                ),
            )
            return None
        
        # Check first row (or all rows if needed)
        passed = False
        actual_values = []
        stars_from_row = ""
        
        for row in results:
            if not stars_from_row:
                for key in ("stars_trade_id", "StarsReferenceID", "StarsTradeId"):
                    if key in row and row[key] is not None:
                        stars_from_row = str(row[key]).strip()
                        break
            if column in row:
                actual_value = row[column]
                actual_values.append(actual_value)
                # Convert to string for comparison if needed
                act_s = "None" if actual_value is None else str(actual_value).strip()
                exp_s = str(expected).strip()
                if act_s == exp_s:
                    passed = True
                    break
                # TRACE_DETAILS often stores blanks as '' — treat as None / Blank
                if act_s == "" and exp_s.lower() in ("none", "blank", ""):
                    passed = True
                    break
                if act_s.lower() in ("none",) and exp_s == "":
                    passed = True
                    break
                # Numeric soft-match (TRACE_DETAILS Quantity/Price decimal formatting)
                try:
                    if exp_s.lower() not in ("none", "blank", "") and act_s not in ("",) and float(act_s) == float(exp_s):
                        passed = True
                        break
                except (TypeError, ValueError):
                    pass
        
        actual_str = ', '.join([str(v) for v in actual_values]) if actual_values else 'N/A'
        stars_id = stars_from_row or _stars_id_from_select_sql(
            str((run_state or {}).get("last_select_sql") or "")
        )
        if passed:
            success_msg = f"{log_prefix} Step {step_id}: PASS - Column '{column}' matched expected '{expected}'"
            logger.info(sanitize_for_logging(success_msg))
            print(success_msg)
        else:
            error_msg = f"{log_prefix} Step {step_id}: FAIL - Column '{column}' expected '{expected}' but got '{actual_str}'"
            logger.error(sanitize_for_logging(error_msg))
            print(error_msg)
            if run_state is not None:
                run_state['has_failures'] = True
        _append_match_evidence_db(
            run_state,
            step_id=step_id,
            column=column,
            expected=expected,
            actual=actual_str,
            passed=passed,
            stars_trade_id=stars_id,
        )
        
        return None
    
    elif action_type in ('sleep', 'wait'):
        seconds = action.get('seconds', action.get('duration', 0))
        try:
            seconds = float(seconds)
            if seconds > 0:
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Sleeping for {seconds} seconds"))
                print(f"{log_prefix} Step {step_id}: Sleeping for {seconds} seconds...")
                time.sleep(seconds)
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Sleep completed"))
            else:
                logger.warning(sanitize_for_logging(f"{log_prefix} Step {step_id}: Invalid sleep duration: {seconds}"))
        except (ValueError, TypeError) as e:
            logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: Invalid sleep duration: {e}"))
        return None
    
    elif action_type == 'print':
        message = action.get('message') or action.get('print', '')
        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: {message}"))
        print(f"{log_prefix} Step {step_id}: {message}")
        return None

    elif action_type == 'linux':
        command = (action.get('command') or action.get('linux_command') or '').strip()
        if not command:
            logger.warning(sanitize_for_logging(f"{log_prefix} Step {step_id}: Linux action has no 'command', skipping"))
            return None
        if not linux_credentials:
            error_msg = f"{log_prefix} Step {step_id}: 'linux' action requires linux_credentials in JSON"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            raise ValueError(error_msg)
        if action.get("query_step_id") is not None:
            before = command
            command = _format_linux_command_from_query(command, query_results, action)
            if command != before:
                logger.info(
                    sanitize_for_logging(
                        f"{log_prefix} Step {step_id}: linux placeholders from "
                        f"query_step_id={action.get('query_step_id')} -> {command[:400]}"
                    )
                )
                print(
                    f"{log_prefix} Step {step_id}: linux after DB placeholders "
                    f"(query_step_id={action.get('query_step_id')}): {command[:400]}"
                )
            if re.search(r"\{[A-Za-z_][A-Za-z0-9_]*\}", command):
                err = (
                    f"{log_prefix} Step {step_id}: unresolved linux placeholders remain "
                    f"in command (need SELECT with FixTradeReportID/ControlDate/ControlNumber "
                    f"on query_step_id={action.get('query_step_id')}): {command[:300]}"
                )
                logger.error(sanitize_for_logging(err))
                print(f"❌ {err}")
                if run_state is not None:
                    run_state["has_failures"] = True
                raise ValueError(err)
        background = action.get('background', False)
        timeout_sec = action.get('timeout')
        if background:
            # Run in background so SSH returns immediately (no wait for long-running process)
            command = f"nohup {command} > /dev/null 2>&1 &"
            # Short timeout: we only wait for the shell to start the job
            if timeout_sec is None:
                timeout_sec = 15
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Running in background (start-and-exit)"))
        if timeout_sec is None and any(
            tok in command.lower()
            for tok in ("start.sh", "start_secondary.sh", "start_primary.sh")
        ):
            timeout_sec = 120
        try:
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Running on host: {command}"))
            print(f"{log_prefix} Step {step_id}: Running: {command}")
            stdout, stderr, exit_code = run_linux_command(linux_credentials, command, timeout=timeout_sec or 60)
            if linux_output is not None:
                linux_output[step_id] = {'stdout': stdout, 'stderr': stderr, 'exit_code': exit_code}
            if stdout.strip():
                print(f"{log_prefix} Step {step_id}: stdout: {stdout.strip()[:500]}")
            if stderr.strip():
                logger.warning(sanitize_for_logging(f"{log_prefix} Step {step_id}: stderr: {stderr.strip()[:500]}"))
            # Capture SPMA / Match Status samples for Qwen evidence pack (not start/stop noise).
            cmd_l = command.lower()
            if any(
                tok in cmd_l
                for tok in ("1011=spma", "1011=cama", "1011=tsma", "573=0", "22028=", "matchstatus")
            ) or "grep" in cmd_l:
                _append_match_evidence_log(
                    run_state,
                    step_id=step_id,
                    kind="linux_sample",
                    command=command,
                    stdout_snippet=stdout.strip(),
                )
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
                logger.warning(sanitize_for_logging(f"{log_prefix} Step {step_id}: exit_code={exit_code}"))
        except Exception as e:
            err_msg = str(e).strip() or repr(e) or getattr(e, 'message', 'Unknown error')
            tb = traceback.format_exc()
            logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: Linux command failed: {err_msg}"))
            logger.error(sanitize_for_logging(tb))
            if not err_msg or err_msg == 'None':
                err_msg = f"{type(e).__name__}: {e.args}" if e.args else type(e).__name__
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
        from tag60_transacttime_verify import compare_tag60_expected_tags, resolve_tag60_verify_action

        tag60_only = bool(action.get("tag60_only"))
        if tag60_only or action.get("tag60_et_to_utc"):
            action = resolve_tag60_verify_action(action)
        if not linux_credentials:
            error_msg = f"{log_prefix} Step {step_id}: verify_fix_tags requires linux_credentials in JSON"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            raise ValueError(error_msg)
        log_file = action.get('log_file') or "/home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/logs/trace-service.log"
        search_text = action.get('search_text') or "FIXTransformation:192"
        required_substrings = action.get('required_substrings') or []
        compare_trace_to_fix = bool(action.get("compare_trace_details_to_fix"))
        tags = list(action.get('tags') or (["60"] if tag60_only else ["80", "32"]))
        if compare_trace_to_fix:
            for _t in (
                "12", "13", "22", "31", "32", "44", "48", "54", "55", "228", "423", "528",
                "571", "9854", "22002", "22004", "22005", "22034",
            ):
                if _t not in tags:
                    tags.append(_t)
        et_pre = action.get("expected_tags") or {}
        if isinstance(et_pre, dict):
            for _ek in et_pre:
                sk = str(_ek).strip()
                if sk and sk not in tags:
                    tags.append(sk)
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
        timeout_sec = int(action.get('timeout', 60))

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
        stdout, stderr, exit_code = run_linux_command(linux_credentials, command, timeout=timeout_sec)
        if exit_code != 0:
            err = f"{log_prefix} Step {step_id}: Failed to read log file {log_file} (exit_code={exit_code}) {stderr[:300]}"
            logger.error(sanitize_for_logging(err))
            print(f"❌ {err}")
            raise RuntimeError(err)

        lines = stdout.splitlines()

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

        logger.info(
            sanitize_for_logging(
                f"{log_prefix} Step {step_id}: verify_fix_tags candidates={len(indexed_candidates)} search={search_text!r}"
            )
        )
        if not indexed_candidates:
            logger.warning(
                sanitize_for_logging(
                    f"{log_prefix} Step {step_id}: verify_fix_tags no matching lines "
                    f"(strict_fnra={strict_trade_capture_fnra}, tail_lines={tail_lines}). "
                    f"trace-gateway.log + TRADE RESPONSE: use verify_trade_capture_outbound_fnra_only=false "
                    f"or leave unset for auto-detect; increase tail_lines if needed."
                )
            )

        extracted = {str(tag): None for tag in tags}
        fix_line = ""
        window = ""
        if indexed_candidates:
            line_index, fix_line = indexed_candidates[-1]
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
            for t in tags:
                k = str(t)
                extracted[k] = _extract_fix_tag_value(fix_line, k)
            start = max(0, line_index - win_b)
            end = min(len(lines), line_index + win_a)
            window = join_log_window_excluding_received(lines, start, end)
            for t in tags:
                k = str(t)
                if extracted.get(k) is None:
                    extracted[k] = _extract_fix_tag_value_last(window, k)
            if not strict_trade_capture_fnra:
                for t in tags:
                    k = str(t)
                    if extracted.get(k) is None:
                        extracted[k] = _extract_fix_tag_value_last(stdout, k)
            if not fix_trade_report_id:
                fix_trade_report_id = _extract_fix_tag_value_last(fix_line, "571") or _extract_fix_tag_value_last(
                    window, "571"
                )
        else:
            print(f"{log_prefix} Step {step_id}: No matching line found, continuing with NOT found values")

        tags_msg = ", ".join([f"{k}={v if v is not None else 'NOT found'}" for k, v in extracted.items()])
        print(f"{log_prefix} Step {step_id}: FixTradeReportID={fix_trade_report_id or 'NOT found'} | {tags_msg}")
        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: verify_fix_tags -> FixTradeReportID={fix_trade_report_id or 'NOT found'} | {tags_msg}"))
        exp_compare = {str(k): v for k, v in extracted.items()}
        # Ensure every expected_tags / TRACE_DETAILS-mapped key is present for compare
        if indexed_candidates:
            for _ek in list((action.get("expected_tags") or {}).keys()):
                sk = str(_ek).strip()
                if sk and (exp_compare.get(sk) is None or str(exp_compare.get(sk) or "").strip() == ""):
                    exp_compare[sk] = _extract_fix_tag_value_last(window, sk) or _extract_fix_tag_value(
                        fix_line, sk
                    )
        if tag60_only and action.get("tag60_et_to_utc") and action.get("expected_tags"):
            _t60_pass, _t60_mis, verdict_msg = compare_tag60_expected_tags(action, exp_compare)
            print(verdict_msg)
            logger.info(sanitize_for_logging(verdict_msg))
            if _t60_mis and run_state is not None:
                detail = "; ".join(f"{k}: expected={exp}, actual={act}" for k, exp, act in _t60_mis)
                run_state["has_failures"] = True
                run_state.setdefault("python_failed", []).append(
                    f"step {step_id} verify_fix_tags: FIX tag mismatch -> {detail}"
                )
            elif run_state is not None:
                run_state.setdefault("python_passed", []).append(
                    f"step {step_id} verify_fix_tags: tm_execution Tag 60 PASS"
                )

        expected_tags: Dict[str, Any] = {}
        if isinstance(action.get("expected_tags"), dict):
            expected_tags.update({str(k): v for k, v in action["expected_tags"].items()})
        if compare_trace_to_fix:
            rows = _query_results_rows_for_step(query_results, action.get("query_step_id") or step_id)
            if rows:
                ri = _query_step_row_index(action, len(rows))
                qrow = rows[ri]
                if isinstance(qrow, dict):
                    from_db = _expected_tags_from_trace_details_row(qrow)
                    # TRACE_DETAILS row is source of truth; explicit expected_tags win on conflict
                    expected_tags = {**from_db, **expected_tags}
                    print(
                        f"{log_prefix} Step {step_id}: compare_trace_details_to_fix "
                        f"built {len(from_db)} expected FIX tags from TRACE_DETAILS row[{ri}]"
                    )
                    logger.info(
                        sanitize_for_logging(
                            f"{log_prefix} Step {step_id}: compare_trace_details_to_fix "
                            f"from_db_tags={from_db}"
                        )
                    )
            else:
                logger.warning(
                    sanitize_for_logging(
                        f"{log_prefix} Step {step_id}: compare_trace_details_to_fix set but "
                        f"no query rows for query_step_id={action.get('query_step_id') or step_id}"
                    )
                )

        if expected_tags and not (tag60_only and action.get("tag60_et_to_utc")):
            for sk in list(expected_tags.keys()):
                if sk not in exp_compare or exp_compare.get(sk) is None:
                    if indexed_candidates:
                        exp_compare[sk] = _extract_fix_tag_value_last(window, sk) or _extract_fix_tag_value(
                            fix_line, sk
                        )
                    else:
                        exp_compare.setdefault(sk, None)
            mismatches = []
            for k, expected in expected_tags.items():
                key = str(k)
                actual = exp_compare.get(key)
                if _fix_expected_tag_value_matches_wire(expected, actual):
                    continue
                mismatches.append((key, expected, actual))
            if mismatches:
                detail = "; ".join(
                    f"{k}: expected={exp}, actual={act}" for k, exp, act in mismatches
                )
                err = f"{log_prefix} Step {step_id}: FAIL - FIX tag expectation mismatch -> {detail}"
                logger.error(sanitize_for_logging(err))
                print(err)
                if run_state is not None:
                    run_state["has_failures"] = True
                    run_state.setdefault("python_failed", []).append(
                        f"step {step_id} verify_fix_tags: FIX tag mismatch -> {detail}"
                    )
            else:
                ok_msg = (
                    f"{log_prefix} Step {step_id}: PASS - Expected FIX tags matched "
                    f"({', '.join(sorted(expected_tags.keys(), key=lambda z: (int(z) if str(z).isdigit() else 999, str(z))))})"
                )
                logger.info(sanitize_for_logging(ok_msg))
                print(ok_msg)
                if run_state is not None:
                    run_state.setdefault("python_passed", []).append(
                        f"step {step_id} verify_fix_tags: expected_tags matched "
                        f"({', '.join(sorted(expected_tags.keys()))})"
                    )
        record_toe_log_tags(
            run_state,
            tran_id=action.get("id_ver_fo"),
            fix_trade_report_id=str(fix_trade_report_id).strip() if fix_trade_report_id else None,
            tag60=extracted.get("60") if isinstance(extracted, dict) else None,
            tag1015=extracted.get("1015") if isinstance(extracted, dict) else None,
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
        if action.get('query_step_id') and query_results is not None:
            step_id_for_query = str(action.get('query_step_id'))
            if step_id_for_query in query_results and query_results[step_id_for_query]:
                rows = query_results[step_id_for_query]
                if isinstance(rows, list) and rows:
                    ri = _query_step_row_index(action, len(rows))
                    qrow = rows[ri]
                    if isinstance(qrow, dict):
                        trade_context = {**dict(qrow), **trade_context}
        if is_transacttime:
            from tag60_transacttime_verify import enrich_trade_context_tag60_utc

            trade_context = enrich_trade_context_tag60_utc(trade_context)
        spec_path = action.get('spec_path')
        path = Path(spec_path) if spec_path else DEFAULT_SPEC_PATH
        _ollama = ollama_config or {}
        model = action.get('model', _ollama.get('model', MODEL_STAGE1))
        base_url = action.get('ollama_base_url', _ollama.get('base_url', OLLAMA_BASE_URL))
        timeout_sec = int(action.get('timeout', _ollama.get('timeout', 120)))
        llm_label = "tm_execution / Tag 60 TransactTime" if is_transacttime else "commission"
        logger.info(sanitize_for_logging(
            f"{log_prefix} Step {step_id}: {action_type} — LLM {llm_label} validation "
            f"(Ollama {base_url}, model {model})"
        ))
        print(f"{log_prefix} Step {step_id}: {action_type} — validating {llm_label} with LLM...")
        _validate_llm = validate_transacttime_with_llm if is_transacttime else validate_commission_with_llm
        ok, response = _validate_llm(
            trade_context=trade_context,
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
                else STRESS_LOG_DIR_SP
            ),
        )
        verdict_ok, verdict_reason = classify_commission_llm_verdict(ok, response)
        if is_transacttime:
            llm_line = f"{log_prefix} Step {step_id}: tm_execution Tag 60 LLM: {'PASS' if verdict_ok else 'FAIL'} — {verdict_reason}"
            print(llm_line)
            logger.info(sanitize_for_logging(llm_line))
        else:
            print(f"{log_prefix} Step {step_id}: LLM response:\n{response}")
            logger.info(sanitize_for_logging(
                f"{log_prefix} Step {step_id}: LLM validation completed "
                f"(call_ok={ok}, verdict_pass={verdict_ok}, {verdict_reason})"
            ))
        if action.get('fail_on_reject') and ok and response and 'reject' in response.lower():
            err = f"{log_prefix} Step {step_id}: LLM indicated REJECT - {response[:300]}"
            logger.error(sanitize_for_logging(err))
            raise AssertionError(err)
        if not ok:
            logger.warning(sanitize_for_logging(
                f"{log_prefix} Step {step_id}: Ollama call failed: {(response or '')[:500]}"
            ))
        return None

    elif action_type == 'extract_request_response_times':
        """
        From gateway logger: for each leg FixTradeReportID, fetch RequestTime
        (Sending message for Transformation / Sending N messages) and ResponseTime
        (Received response message with 572=FixTradeReportID).
        """
        if not linux_credentials:
            err = (
                f"{log_prefix} Step {step_id}: extract_request_response_times "
                f"requires linux_credentials in JSON"
            )
            logger.error(sanitize_for_logging(err))
            print(f"❌ {err}")
            raise ValueError(err)

        legs = action.get("legs") or []
        if not legs:
            err = (
                f"{log_prefix} Step {step_id}: extract_request_response_times requires "
                f"'legs' [{{query_step_id, label}}, ...]"
            )
            logger.error(sanitize_for_logging(err))
            print(f"❌ {err}")
            raise ValueError(err)

        log_file = str(
            action.get("log_file")
            or "/home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/"
            "trace_gateway_NativeFix/logs/trace-service.log"
        )
        timeout_sec = int(action.get("timeout", 90))
        fail_on_missing = bool(action.get("fail_on_missing", False))
        ts_re = re.compile(r"\[(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\.\d+)\]")

        print(
            f"\n{log_prefix} Step {step_id}: Extract RequestTime / ResponseTime "
            f"from logger ({Path(log_file).name}) for each leg..."
        )

        timing_rows: List[Dict[str, Any]] = []
        all_ok = True
        for leg in legs:
            if not isinstance(leg, dict):
                continue
            qsid = leg.get("query_step_id")
            label = str(leg.get("label") or f"step_{qsid}")
            stars_id = str(leg.get("stars_trade_id") or "").strip()
            rows = _query_results_rows_for_step(query_results, qsid)
            ftr = ""
            if rows:
                ri = _query_step_row_index(leg, len(rows))
                src = rows[ri] if isinstance(rows[ri], dict) else {}
                ftr_raw = _row_get_ci(src, "FixTradeReportID")
                ftr = "" if ftr_raw is None else str(ftr_raw).strip()
                if not stars_id:
                    stars_id = str(_row_get_ci(src, "StarsReferenceID") or "").strip()

            if not ftr:
                all_ok = False
                msg = f"[FAIL] TIMING {label}: no FixTradeReportID (query_step_id={qsid})"
                print(msg)
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: {msg}"))
                timing_rows.append(
                    {
                        "label": label,
                        "stars_trade_id": stars_id,
                        "query_step_id": str(qsid),
                        "FixTradeReportID": "",
                        "RequestTime": "",
                        "ResponseTime": "",
                        "result": "FAIL",
                        "reason": "missing FixTradeReportID",
                    }
                )
                continue

            # Pull a log window around the first FixTradeReportID hit.
            remote_cmd = (
                f"LOG={json.dumps(log_file)}; ID={json.dumps(ftr)}; "
                f'N=$(grep -n -F "$ID" "$LOG" 2>/dev/null | tail -1 | cut -d: -f1); '
                f'if [ -z "$N" ]; then echo "__NOT_FOUND__"; exit 0; fi; '
                f"START=$((N>50 ? N-50 : 1)); END=$((N+80)); "
                f'sed -n "${{START}},${{END}}p" "$LOG"'
            )
            try:
                stdout, stderr, exit_code = run_linux_command(
                    linux_credentials,
                    remote_cmd,
                    timeout=timeout_sec,
                )
                window = str(stdout or "")
                if exit_code not in (0, None) and not window.strip() and stderr:
                    raise RuntimeError(str(stderr).strip()[:300])
            except Exception as exc:
                all_ok = False
                msg = f"[FAIL] TIMING {label}: log fetch error ({exc})"
                print(msg)
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: {msg}"))
                timing_rows.append(
                    {
                        "label": label,
                        "FixTradeReportID": ftr,
                        "RequestTime": "",
                        "ResponseTime": "",
                        "result": "FAIL",
                        "reason": str(exc)[:300],
                    }
                )
                continue

            if "__NOT_FOUND__" in window or not window.strip():
                all_ok = False
                msg = (
                    f"[FAIL] TIMING {label}: FixTradeReportID={ftr} not found in "
                    f"{Path(log_file).name}"
                )
                print(msg)
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: {msg}"))
                timing_rows.append(
                    {
                        "label": label,
                        "FixTradeReportID": ftr,
                        "RequestTime": "",
                        "ResponseTime": "",
                        "result": "FAIL",
                        "reason": "not in log",
                    }
                )
                continue

            lines = window.splitlines()
            req_ts = ""
            resp_ts = ""
            # Prefer Sending markers that appear before the TEACK response for this FTR.
            for i, line in enumerate(lines):
                if (
                    "Sending message for Transformation" in line
                    or re.search(r"Sending\s+\d+\s+messages", line)
                ):
                    # Only keep if a response for this FTR appears later in the window.
                    later = "\n".join(lines[i:])
                    if ftr in later and "Received response message" in later:
                        m = ts_re.search(line)
                        if m:
                            req_ts = m.group(1)

                if "Received response message" in line and ftr in line:
                    # Prefer TEACK/SPEN (572=FTR) as the trade response.
                    m = ts_re.search(line)
                    if m and (not resp_ts or "572=" + ftr in line.replace("\x01", "") or f"572={ftr}" in line):
                        if "1011=SPEN" in line or "572=" in line or ftr in line:
                            if not resp_ts or "1011=SPEN" in line or f"572={ftr}" in line:
                                resp_ts = m.group(1)
                                if "1011=SPEN" in line or f"572={ftr}" in line:
                                    # lock in TEACK response; keep scanning only if empty
                                    pass

            # Second pass: if response still blank, first Received response containing FTR.
            if not resp_ts:
                for line in lines:
                    if "Received response message" in line and ftr in line:
                        m = ts_re.search(line)
                        if m:
                            resp_ts = m.group(1)
                            break

            # If request blank, take last Sending before first response line with FTR.
            if not req_ts:
                resp_idx = None
                for i, line in enumerate(lines):
                    if "Received response message" in line and ftr in line:
                        resp_idx = i
                        break
                if resp_idx is not None:
                    for line in reversed(lines[:resp_idx]):
                        if (
                            "Sending message for Transformation" in line
                            or re.search(r"Sending\s+\d+\s+messages", line)
                        ):
                            m = ts_re.search(line)
                            if m:
                                req_ts = m.group(1)
                                break

            elapsed_ms = ""
            if req_ts and resp_ts:
                try:
                    fmt = "%Y-%m-%d %H:%M:%S.%f"
                    # timestamps may have 3-digit millis
                    def _parse_ts(s: str) -> datetime:
                        s2 = s
                        if "." in s2:
                            head, frac = s2.split(".", 1)
                            frac = (frac + "000000")[:6]
                            s2 = f"{head}.{frac}"
                        return datetime.strptime(s2, fmt)

                    elapsed_ms = str(
                        int((_parse_ts(resp_ts) - _parse_ts(req_ts)).total_seconds() * 1000)
                    )
                except Exception:
                    elapsed_ms = ""

            passed = bool(req_ts and resp_ts)
            if not passed:
                all_ok = False
            status = "PASS" if passed else "FAIL"
            msg = (
                f"[{status}] TIMING {label}: StarsID={stars_id or '-'} "
                f"FixTradeReportID={ftr} "
                f"RequestTime={req_ts or '-'} ResponseTime={resp_ts or '-'} "
                f"elapsed_ms={elapsed_ms or '-'}"
            )
            print(msg)
            if passed:
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: {msg}"))
            else:
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: {msg}"))
            timing_rows.append(
                {
                    "label": label,
                    "stars_trade_id": stars_id,
                    "query_step_id": str(qsid),
                    "FixTradeReportID": ftr,
                    "RequestTime": req_ts,
                    "ResponseTime": resp_ts,
                    "elapsed_ms": elapsed_ms,
                    "result": status,
                    "reason": None if passed else "missing RequestTime and/or ResponseTime",
                }
            )

        if run_state is not None:
            pack = _ensure_match_evidence(run_state)
            if pack is not None:
                pack["timings"] = timing_rows
            run_state["request_response_timings"] = timing_rows
            if all_ok:
                run_state.setdefault("python_passed", []).append(
                    f"step {step_id} extract_request_response_times: all legs have Request/Response times"
                )
            else:
                run_state.setdefault("python_failed", []).append(
                    f"step {step_id} extract_request_response_times: missing Request/Response times"
                )
                if fail_on_missing:
                    run_state["has_failures"] = True

        if not all_ok and fail_on_missing:
            raise AssertionError(
                f"{log_prefix} Step {step_id}: RequestTime/ResponseTime extraction FAILED "
                f"for one or more legs"
            )
        return None

    elif action_type == 'verify_finra_match_audit':
        """
        Python hard gate: for each leg, fetch ControlDate/ControlNumber from TRACE_DETAILS,
        then fetch the matching dashboard row from FINRA_TRACE_MATCH_AUDIT and require
        dashboard ControlNumber + control date (TradeReportDate / MatchControlDate) to
        match TRACE_DETAILS for the same trade. JSON pass requires all listed legs.
        """
        legs = action.get("legs") or []
        if not legs:
            err = (
                f"{log_prefix} Step {step_id}: verify_finra_match_audit requires "
                f"'legs' [{{query_step_id, label}}, ...]"
            )
            logger.error(sanitize_for_logging(err))
            print(f"❌ {err}")
            if run_state is not None:
                run_state["has_failures"] = True
                run_state["match_audit_passed"] = False
            raise ValueError(err)

        table = str(action.get("table") or "dbo.FINRA_TRACE_MATCH_AUDIT")
        min_rows = int(action.get("min_rows", 1))
        print(
            f"\n{log_prefix} Step {step_id}: PYTHON VERIFICATION — "
            f"FINRA_TRACE_MATCH_AUDIT dashboard ControlDate/ControlNumber "
            f"must match TRACE_DETAILS (both legs; JSON pass gate)"
        )
        logger.info(
            sanitize_for_logging(
                f"{log_prefix} Step {step_id}: PYTHON VERIFICATION FINRA_TRACE_MATCH_AUDIT start "
                f"(dashboard vs TRACE_DETAILS)"
            )
        )

        all_ok = True
        audit_rows: List[Dict[str, Any]] = []
        for leg in legs:
            if not isinstance(leg, dict):
                continue
            qsid = leg.get("query_step_id")
            label = str(leg.get("label") or f"step_{qsid}")
            rows = _query_results_rows_for_step(query_results, qsid)
            if not rows:
                all_ok = False
                msg = f"[FAIL] MATCH_AUDIT {label}: no TRACE_DETAILS keys (query_step_id={qsid})"
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: {msg}"))
                print(msg)
                audit_rows.append(
                    {
                        "label": label,
                        "query_step_id": str(qsid),
                        "result": "FAIL",
                        "reason": "missing TRACE_DETAILS keys",
                    }
                )
                continue

            ri = _query_step_row_index(leg, len(rows))
            src = rows[ri] if isinstance(rows[ri], dict) else {}
            ph_action = {"query_step_id": qsid, "query_step_row": ri}
            ctrl_num = _row_get_ci(src, "ControlNumber")
            ctrl_date = _row_get_ci(src, "ControlDate")
            ftr = _row_get_ci(src, "FixTradeReportID")
            ymd = _control_date_yyyymmdd(ctrl_date)
            iso = _control_date_iso(ctrl_date)
            cn = "" if ctrl_num is None else str(ctrl_num).strip()
            ftr_s = "" if ftr is None else str(ftr).strip()
            if not cn or not (ymd or iso):
                all_ok = False
                msg = (
                    f"[FAIL] MATCH_AUDIT {label}: blank TRACE_DETAILS "
                    f"ControlDate/ControlNumber (FixTradeReportID={ftr_s})"
                )
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: {msg}"))
                print(msg)
                audit_rows.append(
                    {
                        "label": label,
                        "query_step_id": str(qsid),
                        "FixTradeReportID": ftr_s,
                        "ControlDate": ymd or iso,
                        "ControlNumber": cn,
                        "result": "FAIL",
                        "reason": "blank TRACE_DETAILS control keys",
                    }
                )
                continue

            # Dashboard table has ControlNumber + TradeReportDate / MatchControlDate
            # (no ControlDate column). Fetch the record(s) for this trade.
            sql = (
                f"SELECT TOP 20 MatchControlDate, MatchControlNumber, TradeReportDate, "
                f"ControlNumber, Cusip, MatchStatus, ReceivedDateTime "
                f"FROM {table} WHERE CAST(ControlNumber AS varchar(64))='{{ControlNumber}}' AND ("
                f"CONVERT(varchar(8), TradeReportDate, 112)='{{ControlDate}}' OR "
                f"CONVERT(date, TradeReportDate)=CONVERT(date, '{{ControlDate_ISO}}') OR "
                f"CAST(MatchControlDate AS varchar(32))='{{ControlDate}}' OR "
                f"CAST(MatchControlDate AS varchar(32)) LIKE '{{ControlDate_ISO}}%'"
                f") ORDER BY ReceivedDateTime DESC"
            )
            sql = _format_text_from_query(sql, query_results, ph_action)

            try:
                cursor.execute(sql)
                dash_cols = [d[0] for d in (cursor.description or [])]
                dash_raw = cursor.fetchall() or []
            except Exception as exc:
                all_ok = False
                msg = f"[FAIL] MATCH_AUDIT {label}: dashboard query error ({exc})"
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: {msg}"))
                print(msg)
                audit_rows.append(
                    {
                        "label": label,
                        "query_step_id": str(qsid),
                        "ControlDate": ymd or iso,
                        "ControlNumber": cn,
                        "FixTradeReportID": ftr_s,
                        "result": "FAIL",
                        "reason": str(exc)[:300],
                    }
                )
                continue

            dash_dicts: List[Dict[str, Any]] = []
            for raw in dash_raw:
                if isinstance(raw, dict):
                    dash_dicts.append(raw)
                else:
                    dash_dicts.append(
                        {dash_cols[i]: raw[i] for i in range(min(len(dash_cols), len(raw)))}
                    )
            cnt = len(dash_dicts)

            print(
                f"  TRACE_DETAILS {label}: ControlDate={ymd or iso} "
                f"ControlNumber={cn} FixTradeReportID={ftr_s or '-'}"
            )

            if cnt < min_rows:
                all_ok = False
                msg = (
                    f"[FAIL] MATCH_AUDIT {label}: no dashboard row for "
                    f"ControlDate={ymd or iso} ControlNumber={cn} (rows={cnt})"
                )
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: {msg}"))
                print(msg)
                audit_rows.append(
                    {
                        "label": label,
                        "query_step_id": str(qsid),
                        "ControlDate": ymd or iso,
                        "ControlNumber": cn,
                        "FixTradeReportID": ftr_s,
                        "dashboard_ControlDate": "",
                        "dashboard_ControlNumber": "",
                        "cnt": cnt,
                        "min_rows": min_rows,
                        "result": "FAIL",
                        "reason": "no MATCH_AUDIT dashboard row",
                    }
                )
                continue

            # Compare dashboard ControlNumber + control date to TRACE_DETAILS.
            best: Optional[Dict[str, Any]] = None
            for drow in dash_dicts:
                d_cn_raw = _row_get_ci(drow, "ControlNumber")
                d_cn = "" if d_cn_raw is None else str(d_cn_raw).strip()
                trd = _row_get_ci(drow, "TradeReportDate")
                mcd = _row_get_ci(drow, "MatchControlDate")
                d_ymd = _control_date_yyyymmdd(trd) or _control_date_yyyymmdd(mcd)
                num_ok = d_cn == cn
                date_ok = bool(d_ymd) and d_ymd == (ymd or "")
                if not date_ok and iso:
                    d_iso = _control_date_iso(trd) or _control_date_iso(mcd)
                    date_ok = bool(d_iso) and d_iso == iso
                rcv = _row_get_ci(drow, "ReceivedDateTime")
                cusip = _row_get_ci(drow, "Cusip")
                mcn_raw = _row_get_ci(drow, "MatchControlNumber")
                mcn = "" if mcn_raw is None else str(mcn_raw).strip()
                dash_fields = {
                    "dashboard_ControlNumber": d_cn,
                    "dashboard_ControlDate": d_ymd
                    or _control_date_yyyymmdd(mcd)
                    or ("" if mcd is None else str(mcd).strip()),
                    "TradeReportDate": "" if trd is None else str(trd).strip(),
                    "MatchControlDate": "" if mcd is None else str(mcd).strip(),
                    "MatchControlNumber": mcn,
                    "MatchStatus": (
                        ""
                        if _row_get_ci(drow, "MatchStatus") is None
                        else str(_row_get_ci(drow, "MatchStatus")).strip()
                    ),
                    "ReceivedDateTime": "" if rcv is None else str(rcv).strip(),
                    "Cusip": "" if cusip is None else str(cusip).strip(),
                }
                if num_ok and date_ok:
                    # Prefer true SPMA rows: MatchControlNumber != ControlNumber
                    # (shared 22028). Skip stale rows where they were equal.
                    distinct_mcn = bool(mcn) and mcn != d_cn
                    if distinct_mcn:
                        best = {**dash_fields, "keys_match": True}
                        break
                    if best is None or not best.get("keys_match"):
                        best = {**dash_fields, "keys_match": True}
                    continue
                if best is None:
                    best = {
                        **dash_fields,
                        "keys_match": False,
                        "num_ok": num_ok,
                        "date_ok": date_ok,
                    }

            passed = bool(best and best.get("keys_match"))
            if not passed:
                all_ok = False
            status = "PASS" if passed else "FAIL"
            d_cn_out = (best or {}).get("dashboard_ControlNumber", "")
            d_cd_out = (best or {}).get("dashboard_ControlDate", "")
            # Prefer explicit JSON leg stars_trade_id; else prior TRACE_DETAILS evidence.
            stars_id = str(leg.get("stars_trade_id") or "").strip()
            if not stars_id and run_state is not None:
                for fk in ((_ensure_match_evidence(run_state) or {}).get("fix_keys") or []):
                    if str(fk.get("step_id")) == str(qsid) and fk.get("stars_trade_id"):
                        stars_id = str(fk.get("stars_trade_id")).strip()
                        break
            print(
                f"  DASHBOARD(MATCH_AUDIT) {label}: StarsID={stars_id or '-'} "
                f"ControlDate={d_cd_out} ControlNumber={d_cn_out} "
                f"ReceivedDateTime={(best or {}).get('ReceivedDateTime', '')} "
                f"TradeReportDate={(best or {}).get('TradeReportDate', '')} "
                f"MatchControlDate={(best or {}).get('MatchControlDate', '')}"
            )
            msg = (
                f"[{status}] MATCH_AUDIT {label}: StarsID={stars_id or '-'} "
                f"details(ControlDate={ymd or iso},ControlNumber={cn}) "
                f"dashboard(ControlDate={d_cd_out},ControlNumber={d_cn_out},"
                f"ReceivedDateTime={(best or {}).get('ReceivedDateTime', '')}) "
                f"rows={cnt}"
            )
            if passed:
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: {msg}"))
            else:
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: {msg}"))
            print(msg)
            audit_rows.append(
                {
                    "label": label,
                    "stars_trade_id": stars_id,
                    "query_step_id": str(qsid),
                    "ControlDate": ymd or iso,
                    "ControlNumber": cn,
                    "FixTradeReportID": ftr_s,
                    "dashboard_ControlDate": d_cd_out,
                    "dashboard_ControlNumber": d_cn_out,
                    "TradeReportDate": (best or {}).get("TradeReportDate", ""),
                    "MatchControlDate": (best or {}).get("MatchControlDate", ""),
                    "MatchControlNumber": (best or {}).get("MatchControlNumber", ""),
                    "ReceivedDateTime": (best or {}).get("ReceivedDateTime", ""),
                    "Cusip": (best or {}).get("Cusip", ""),
                    "MatchStatus": (best or {}).get("MatchStatus", ""),
                    "cnt": cnt,
                    "min_rows": min_rows,
                    "result": status,
                    "reason": (
                        None
                        if passed
                        else "dashboard ControlDate/ControlNumber != TRACE_DETAILS"
                    ),
                }
            )

        if run_state is not None:
            pack = _ensure_match_evidence(run_state)
            if pack is not None:
                pack["match_audit"] = audit_rows
            run_state["match_audit_passed"] = bool(all_ok)
            run_state["match_audit_legs"] = audit_rows
            if not all_ok:
                run_state["has_failures"] = True
                run_state.setdefault("python_failed", []).append(
                    f"step {step_id} verify_finra_match_audit: dashboard "
                    f"ControlDate/ControlNumber mismatch vs TRACE_DETAILS"
                )
            else:
                run_state.setdefault("python_passed", []).append(
                    f"step {step_id} verify_finra_match_audit: dashboard "
                    f"ControlDate/ControlNumber match TRACE_DETAILS (all legs)"
                )

        _write_python_verification_log(
            run_state,
            testcase_id=testcase_id,
            step_id=step_id,
            logger=logger,
            sanitize_for_logging=sanitize_for_logging,
            log_prefix=log_prefix,
        )

        overall = "PASS" if all_ok and not (run_state or {}).get("has_failures") else (
            "PASS (MATCH_AUDIT)" if all_ok else "FAIL"
        )
        if (run_state or {}).get("has_failures") and not all_ok:
            overall = "FAIL"
        elif all_ok and (run_state or {}).get("has_failures"):
            overall = "FAIL (earlier steps)"
        elif all_ok:
            overall = "PASS"

        print(
            f"{log_prefix} Step {step_id}: PYTHON VERIFICATION OVERALL={overall} "
            f"match_audit_passed={all_ok}"
        )
        logger.info(
            sanitize_for_logging(
                f"{log_prefix} Step {step_id}: PYTHON VERIFICATION OVERALL={overall} "
                f"match_audit_passed={all_ok}"
            )
        )
        if not all_ok and bool(action.get("fail_on_error", True)):
            raise AssertionError(
                f"{log_prefix} Step {step_id}: FINRA_TRACE_MATCH_AUDIT Python verification FAILED "
                f"— dashboard ControlDate/ControlNumber must match TRACE_DETAILS for both legs"
            )
        return None

    elif action_type == 'assert_linux_output':
        if not linux_output or step_id not in linux_output:
            error_msg = f"{log_prefix} Step {step_id}: No linux command output available for assertion (run a 'linux' action first in this step)"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            _append_match_evidence_log(
                run_state,
                step_id=step_id,
                kind="assert_linux_output",
                passed=False,
                operator=str(action.get("operator") or ""),
                expected=action.get("expected"),
                actual="(no linux output)",
                message=str(action.get("message") or "")[:300],
            )
            if run_state is not None:
                run_state["has_failures"] = True
            raise AssertionError(error_msg)
        data = linux_output[step_id]
        stdout = data.get('stdout', '')
        operator = (action.get('operator') or '').strip().lower()
        expected = action.get('expected')
        message = action.get('message', '')
        output_stripped = stdout.strip()
        passed = False
        if operator == 'not_empty':
            passed = bool(output_stripped)
        elif operator in ('==', '!=', '>', '<', '>=', '<='):
            try:
                actual_val = int(output_stripped.split()[0]) if output_stripped.split() else 0
            except (ValueError, IndexError):
                actual_val = output_stripped
            try:
                exp_val = int(expected) if expected is not None else 0
            except (TypeError, ValueError):
                exp_val = expected
            if operator == '==':
                passed = actual_val == exp_val
            elif operator == '!=':
                passed = actual_val != exp_val
            elif operator == '>':
                passed = actual_val > exp_val
            elif operator == '<':
                passed = actual_val < exp_val
            elif operator == '>=':
                passed = actual_val >= exp_val
            elif operator == '<=':
                passed = actual_val <= exp_val
        else:
            logger.warning(sanitize_for_logging(f"{log_prefix} Step {step_id}: Unknown assert_linux_output operator '{operator}', treating as not_empty"))
            passed = bool(output_stripped)
        try:
            actual_for_pack: Any = int(output_stripped.split()[0]) if output_stripped.split() else 0
        except (ValueError, IndexError):
            actual_for_pack = output_stripped[:200]
        _append_match_evidence_log(
            run_state,
            step_id=step_id,
            kind="assert_linux_output",
            command="",
            stdout_snippet=output_stripped[:400],
            passed=passed,
            operator=operator,
            expected=expected,
            actual=actual_for_pack,
            message=message,
        )
        if passed:
            success_msg = f"{log_prefix} Step {step_id}: ✅ ASSERT_LINUX_OUTPUT PASSED - operator={operator}"
            logger.info(sanitize_for_logging(success_msg))
            print(success_msg)
        else:
            err_detail = message or f"operator={operator}, expected={expected}, got stdout={repr(stdout[:200])}"
            error_msg = f"{log_prefix} Step {step_id}: ❌ ASSERT_LINUX_OUTPUT FAILED - {err_detail}"
            logger.error(sanitize_for_logging(error_msg))
            print(error_msg)
            if run_state is not None:
                run_state["has_failures"] = True
            raise AssertionError(error_msg)
        return None

    else:
        # Provide helpful error message with supported action types
        supported_types = [
            'sql', 'commit', 'rollback', 'select', 'assert', 'compare', 'sleep', 'wait', 'print',
            'linux', 'windows', 'assert_linux_output', 'verify_finra_match_audit',
            'extract_request_response_times', 'verify_fix_tags',
            'llm_validate_commission', 'llm_validate_transacttime',
            'verify_gateway_log_patterns',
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
                 linux_credentials: Optional[Dict[str, Any]] = None,
                 linux_output: Optional[Dict[str, Dict[str, Any]]] = None,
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
                cursor.execute(insert_sql)
                logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: INSERT executed successfully from cursor"))
            except pyodbc.Error as e:
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: INSERT execution failed: {e}"))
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
            linux_credentials, linux_output, run_state, ollama_config,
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


def process_json_file(json_file_path: Path) -> None:
    """Processes a single JSON testcase file."""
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
        case_log_dir = per_json_case_log_dir(_SECURITY_TYPE_SP, json_file_path)
        json_stem = json_file_log_stem(json_file_path)
        description = testcase.get('description', 'No description')
        raw_db_creds = testcase.get('database_credentials', {})
        linux_credentials = testcase.get('linux_credentials') or {}
        steps = _sort_steps_for_execution(testcase.get('steps', []))

        logger.info(sanitize_for_logging(f"Testcase ID: {testcase_id}"))
        logger.info(sanitize_for_logging(f"Description: {description}"))
        plan = summarize_json_testcase(testcase, str(testcase_id))
        for line in format_json_run_plan_lines(plan, json_file_path.name):
            logger.info(sanitize_for_logging(line))
            print(line)
        print(f"Testcase ID: {testcase_id}")
        print(f"Description: {description}")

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
            return

        # Optional: linux output storage for assert_linux_output (keyed by step_id)
        linux_output = {}

        # Cache of open connections by database name (multiple DBs supported)
        connections: Dict[str, pyodbc.Connection] = {}
        try:
            # Dictionary to store query results for assertions
            query_results = {}
            safe_tid = json_stem
            run_state = {
                'has_failures': False,
                'llm_runs': [],
                'case_log_dir': str(case_log_dir),
                'analysis_log_dir': str(case_log_dir),
                'analysis_log_stem': json_stem,
                'security_type': _SECURITY_TYPE_SP,
                'testcase_id': str(testcase_id),
                'match_evidence': {'db': [], 'logs': [], 'testcase_id': str(testcase_id)},
            }
            begin_toe_excel_run(
                run_state,
                json_file_path,
                str(testcase_id),
                logger=logger,
                sanitize_for_logging=sanitize_for_logging,
            )
            json_filename = json_file_path.name
            default_db_name = next(iter(creds_by_name))
            ollama_config = dict(testcase.get('ollama') or {})
            # Always use the per-testcase folder (ignore JSON analysis_log_dir=logs/SP).
            ollama_config['analysis_log_dir'] = str(case_log_dir)
            ollama_config['security_type'] = _SECURITY_TYPE_SP
            run_state['analysis_log_dir'] = str(case_log_dir)
            run_state['case_log_dir'] = str(case_log_dir)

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

                execute_step(
                    step_copy, cursor, testcase_id,
                    midnight_yesterday, current_timestamp, query_results, json_filename,
                    all_steps=steps, linux_credentials=linux_credentials,
                    linux_output=linux_output, run_state=run_state, ollama_config=ollama_config,
                )
                cursor.close()

            logger.info(sanitize_for_logging(f"[{testcase_id}] All steps completed successfully"))
            print(f"[{testcase_id}] All steps completed successfully")

        except Exception as e:
            err_msg = str(e).strip() or repr(e) or getattr(e, 'message', 'Unknown error')
            if not err_msg or err_msg == 'None':
                err_msg = f"{type(e).__name__}: {e.args}" if e.args else type(e).__name__
            logger.error(sanitize_for_logging(f"[{testcase_id}] Error during execution: {err_msg}"))
            logger.error(sanitize_for_logging(traceback.format_exc()))
            print(f"[{testcase_id}] Error during execution: {err_msg}")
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
            if 'run_state' in locals() and run_state.get('has_failures'):
                logger.warning(
                    sanitize_for_logging(
                        f"[{testcase_id}] Comparison failures recorded (log folder will be renamed _Fail after close)"
                    )
                )
                print(
                    f"[{testcase_id}] Comparison failures recorded (log folder will be renamed _Fail after close)"
                )
            try:
                write_toe_excel_jk_once(
                    json_file_path,
                    str(testcase_id),
                    locals().get("run_state"),
                    logger=logger,
                    log_prefix=f"[{testcase_id}]",
                    sanitize_for_logging=sanitize_for_logging,
                )
            except Exception as _toe_ex:
                logger.warning(
                    sanitize_for_logging(f"[{testcase_id}] TOE Excel columns J/K: {_toe_ex}")
                )

        llm_runs = (run_state.get('llm_runs') or []) if isinstance(locals().get('run_state'), dict) else []
        if not llm_runs:
            llm_overall = 'N/A'
        elif all(r.get('passed') for r in llm_runs):
            llm_overall = 'PASS'
        else:
            llm_overall = 'FAIL'
        py_fail = bool(run_state.get('has_failures')) if isinstance(locals().get('run_state'), dict) else False
        toe_write = ((locals().get("run_state") or {}).get("toe_excel_write") if isinstance(locals().get("run_state"), dict) else None) or {}
        emit_runner_result(
            file=json_file_path.name,
            testcase_id=str(testcase_id),
            python_has_failures=py_fail,
            excel_write={"toe_excel_updated": bool(toe_write.get("excel_updated"))},
            runner="nemo",
        )
        return {
            'json_file': json_file_path.name,
            'testcase_id': testcase_id,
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
            runner="nemo",
        )
        return None

    except Exception as e:
        logger.error(f"Error processing {json_file_path.name}: {e}")
        print(f"Error processing {json_file_path.name}: {e}")
        toe_write = {}
        rs = locals().get("run_state") if isinstance(locals().get("run_state"), dict) else {}
        if isinstance(rs, dict):
            toe_write = rs.get("toe_excel_write") or {}
        emit_runner_result(
            file=json_file_path.name,
            testcase_id=json_file_path.stem,
            python_has_failures=True,
            excel_write={"toe_excel_updated": bool(toe_write.get("excel_updated"))},
            error=str(e),
            runner="nemo",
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

    for json_file in json_files:
        case_dir, json_stem = begin_per_json_case_log_session(
            logger, _SECURITY_TYPE_SP, json_file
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
    
    logger.info("All JSON files processed")
    print(f"\n{'='*60}")
    print("All JSON files processed")
    print(f"{'='*60}")


if __name__ == "__main__":
    ensure_console_utf8()
    log_dir = STRESS_LOG_DIR_SP
    log_dir.mkdir(parents=True, exist_ok=True)
    json_folder = STRESS_INPUT_DIR
    jfiles = resolve_testcase_files_from_cli()
    stars0 = json_file_log_stem(jfiles[0]) if jfiles else "no_json"
    bootstrap_dir = per_json_case_log_dir(_SECURITY_TYPE_SP, jfiles[0]) if jfiles else STRESS_LOG_DIR_SP
    log_file = bootstrap_dir / suite_complete_details_log_name(stars0, _SECURITY_TYPE_SP)
    console_log_file = bootstrap_dir / suite_console_log_name(stars0, _SECURITY_TYPE_SP)
    _run_id = make_stars_run_id()
    set_trace_run_id(_run_id)
    logger = setup_logger(str(log_file))
    emit_session_banner(
        logger,
        sanitize_for_logging,
        suite_label="Nemo (SP)",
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

