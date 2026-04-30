import json
import os
import pyodbc
import logging
import re
import time
import traceback
from pathlib import Path
from typing import Dict, List, Any, Tuple, Optional
from datetime import datetime, timedelta

try:
    import paramiko
    HAS_PARAMIKO = True
except ImportError:
    HAS_PARAMIKO = False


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
    """Sets up a logger that writes to a file."""
    logger = logging.getLogger(__name__)
    logger.setLevel(logging.INFO)
    
    # Remove existing handlers to avoid duplicates
    logger.handlers.clear()
    
    # Create a file handler with UTF-8 encoding
    file_handler = logging.FileHandler(log_file_path, encoding='utf-8')
    file_handler.setLevel(logging.INFO)
    
    # Create a console handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    
    # Create a formatter
    formatter = logging.Formatter('%(asctime)s - %(levelname)s - %(funcName)s - %(message)s')
    file_handler.setFormatter(formatter)
    console_handler.setFormatter(formatter)
    
    # Add handlers to the logger
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    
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


def run_linux_command(linux_credentials: Dict[str, Any], command: str, timeout: Optional[int] = 60) -> Tuple[str, str, int]:
    """
    Run a command on a remote Linux host via SSH. Uses paramiko.
    Returns (stdout, stderr, exit_code).
    """
    if not HAS_PARAMIKO:
        raise RuntimeError("paramiko is required for 'linux' actions. Install with: pip install paramiko")
    host = linux_credentials.get('host', '')
    port = int(linux_credentials.get('port', 22))
    username = linux_credentials.get('username', '')
    password = linux_credentials.get('password', '')
    if not host or not username:
        raise ValueError("linux_credentials must include 'host' and 'username'")
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    try:
        client.connect(hostname=host, port=port, username=username, password=password or None, timeout=timeout)
        stdin, stdout, stderr = client.exec_command(command, timeout=timeout)
        out = stdout.read().decode('utf-8', errors='replace')
        err = stderr.read().decode('utf-8', errors='replace')
        exit_code = stdout.channel.recv_exit_status()
        return (out, err, exit_code)
    finally:
        client.close()


def _extract_fix_tag_value(message: str, tag: str) -> Optional[str]:
    normalized = message.replace('\x01', '^A')
    m = re.search(rf"(?:^|\^A){re.escape(tag)}=([^^\]\r\n]+)", normalized)
    if m:
        return m.group(1).strip()
    m2 = re.search(rf"{re.escape(tag)}=(.*?)(?=\d{{2,5}}=|$)", normalized)
    return m2.group(1).strip() if m2 else None


def _extract_fix_tag_value_last(message: str, tag: str) -> Optional[str]:
    normalized = message.replace('\x01', '^A')
    vals = re.findall(rf"(?:\^A|^){re.escape(tag)}=([^^\]\r\n]+)", normalized, flags=re.MULTILINE)
    if vals:
        return vals[-1].strip()
    vals2 = re.findall(rf"{re.escape(tag)}=(.*?)(?=\d{{2,5}}=|$)", normalized, flags=re.DOTALL)
    return vals2[-1].strip() if vals2 else None


def _fetch_fix_trade_report_id(cursor: pyodbc.Cursor, stars_reference_id: str, tran_id: Any) -> Optional[str]:
    candidate_queries = [
        "SELECT TOP 1 FixTradeReportID FROM TRACE_DETAILS WHERE StarsReferenceID=? AND TranID=?",
        "SELECT TOP 1 fix_trade_report_id FROM TRACE_DETAILS WHERE StarsReferenceID=? AND TranID=?",
        "SELECT TOP 1 FixTradeReportID FROM TRACE_DETAILS WHERE starsreferenceid=? AND tranid=?",
        "SELECT TOP 1 fix_trade_report_id FROM TRACE_DETAILS WHERE starsreferenceid=? AND tranid=?",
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


def execute_action(action: Dict[str, Any], cursor: pyodbc.Cursor, testcase_id: str, step_id: str,
                   midnight_yesterday: str = None, current_timestamp: str = None,
                   query_results: Optional[Dict] = None, json_filename: str = '',
                   linux_credentials: Optional[Dict[str, Any]] = None,
                   linux_output: Optional[Dict[str, Dict[str, Any]]] = None) -> Optional[List[Dict]]:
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
                
                # Print results for visibility
                if results:
                    print(f"{log_prefix} Step {step_id}: Results:")
                    for i, row in enumerate(results, 1):
                        print(f"  Row {i}: {row}")
                else:
                    print(f"{log_prefix} Step {step_id}: Results: (no records)")
                    if columns:
                        print(f"  Columns: {columns}")
                
                return results
            except pyodbc.Error as e:
                logger.error(sanitize_for_logging(f"{log_prefix} Step {step_id}: SELECT execution failed: {e}"))
                raise
        return None
    
    elif action_type == 'assert':
        column = action.get('column', '')
        expected = action.get('expected', '')
        result_type = action.get('result', 'PASS_IF_MATCH_ELSE_FAIL')
        
        if not query_results or step_id not in query_results:
            error_msg = f"{log_prefix} Step {step_id}: No query results available for assertion"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            if result_type == 'PASS_IF_MATCH_ELSE_FAIL':
                raise AssertionError(error_msg)
            return None
        
        results = query_results[step_id]
        
        if not results:
            error_msg = f"{log_prefix} Step {step_id}: No rows returned for assertion on column '{column}'"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            if result_type == 'PASS_IF_MATCH_ELSE_FAIL':
                raise AssertionError(error_msg)
            return None
        
        # Check first row (or all rows if needed)
        passed = False
        actual_values = []
        
        for row in results:
            if column in row:
                actual_value = row[column]
                actual_values.append(actual_value)
                # Convert to string for comparison if needed
                if str(actual_value).strip() == str(expected).strip():
                    passed = True
                    break
        
        if passed:
            success_msg = f"{log_prefix} Step {step_id}: ✅ ASSERT PASSED - Column '{column}' = '{expected}'"
            logger.info(sanitize_for_logging(success_msg))
            print(success_msg)
        else:
            actual_str = ', '.join([str(v) for v in actual_values]) if actual_values else 'N/A'
            error_msg = f"{log_prefix} Step {step_id}: ❌ ASSERT FAILED - Column '{column}' expected '{expected}' but got '{actual_str}'"
            logger.error(sanitize_for_logging(error_msg))
            print(error_msg)
            
            if result_type == 'PASS_IF_MATCH_ELSE_FAIL':
                raise AssertionError(error_msg)
        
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
        background = action.get('background', False)
        timeout_sec = action.get('timeout')
        if background:
            # Run in background so SSH returns immediately (no wait for long-running process)
            command = f"nohup {command} > /dev/null 2>&1 &"
            # Short timeout: we only wait for the shell to start the job
            if timeout_sec is None:
                timeout_sec = 15
            logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: Running in background (start-and-exit)"))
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

    elif action_type == 'verify_fix_tags':
        if not linux_credentials:
            error_msg = f"{log_prefix} Step {step_id}: verify_fix_tags requires linux_credentials in JSON"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
            raise ValueError(error_msg)
        log_file = action.get('log_file') or "/home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway/logs/trace-service.log"
        search_text = action.get('search_text') or "FIXTransformation:192"
        required_substrings = action.get('required_substrings') or []
        tags = action.get('tags') or ["80", "32"]
        sender_tag = str(action.get('sender_tag', '49'))
        sender_not_equals = str(action.get('sender_not_equals', 'FNRA'))
        use_fix_trade_report_id = bool(action.get('use_fix_trade_report_id', False))
        tail_lines = int(action.get('tail_lines', 5000))
        timeout_sec = int(action.get('timeout', 60))

        id_ver_fo = action.get('id_ver_fo')
        stars_reference_id = action.get('stars_reference_id', testcase_id)
        fix_trade_report_id = None
        if use_fix_trade_report_id and id_ver_fo is not None:
            fix_trade_report_id = _fetch_fix_trade_report_id(cursor, str(stars_reference_id), id_ver_fo)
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
        indexed_candidates = [(i, ln) for i, ln in enumerate(lines) if search_text in ln]
        if not indexed_candidates:
            fallback_search = str(action.get('fallback_search_text', 'TradeCaptureReport to be sent is'))
            indexed_candidates = [(i, ln) for i, ln in enumerate(lines) if fallback_search in ln]
        if required_substrings:
            filtered_candidates = []
            for i, ln in indexed_candidates:
                start = max(0, i - 3)
                end = min(len(lines), i + 7)
                ctx = "\n".join(lines[start:end])
                if all(str(sub) in ctx for sub in required_substrings):
                    filtered_candidates.append((i, ln))
            indexed_candidates = filtered_candidates
        indexed_candidates = [
            (i, ln) for i, ln in indexed_candidates
            if (_extract_fix_tag_value(ln, sender_tag) or "").strip().upper() != sender_not_equals.upper()
        ]

        extracted = {str(tag): None for tag in tags}
        if indexed_candidates:
            line_index, fix_line = indexed_candidates[-1]
            if "TradeCaptureReport to be sent is" not in fix_line:
                start = max(0, line_index - 2)
                end = min(len(lines), line_index + 8)
                for j in range(start, end):
                    if "TradeCaptureReport to be sent is" in lines[j]:
                        line_index, fix_line = j, lines[j]
                        break
            for t in tags:
                k = str(t)
                extracted[k] = _extract_fix_tag_value(fix_line, k)
            start = max(0, line_index - 120)
            end = min(len(lines), line_index + 21)
            window = "\n".join(lines[start:end])
            for t in tags:
                k = str(t)
                if extracted.get(k) is None:
                    extracted[k] = _extract_fix_tag_value_last(window, k)
                if extracted.get(k) is None:
                    extracted[k] = _extract_fix_tag_value_last(stdout, k)
            if not fix_trade_report_id:
                fix_trade_report_id = _extract_fix_tag_value_last(window, "571") or _extract_fix_tag_value_last(fix_line, "571")
        else:
            print(f"{log_prefix} Step {step_id}: No matching line found, continuing with NOT found values")

        tags_msg = ", ".join([f"{k}={v if v is not None else 'NOT found'}" for k, v in extracted.items()])
        print(f"{log_prefix} Step {step_id}: FixTradeReportID={fix_trade_report_id or 'NOT found'} | {tags_msg}")
        logger.info(sanitize_for_logging(f"{log_prefix} Step {step_id}: verify_fix_tags -> FixTradeReportID={fix_trade_report_id or 'NOT found'} | {tags_msg}"))
        return None

    elif action_type == 'assert_linux_output':
        if not linux_output or step_id not in linux_output:
            error_msg = f"{log_prefix} Step {step_id}: No linux command output available for assertion (run a 'linux' action first in this step)"
            logger.error(sanitize_for_logging(error_msg))
            print(f"❌ {error_msg}")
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
        if passed:
            success_msg = f"{log_prefix} Step {step_id}: ✅ ASSERT_LINUX_OUTPUT PASSED - operator={operator}"
            logger.info(sanitize_for_logging(success_msg))
            print(success_msg)
        else:
            err_detail = message or f"operator={operator}, expected={expected}, got stdout={repr(stdout[:200])}"
            error_msg = f"{log_prefix} Step {step_id}: ❌ ASSERT_LINUX_OUTPUT FAILED - {err_detail}"
            logger.error(sanitize_for_logging(error_msg))
            print(error_msg)
            raise AssertionError(error_msg)
        return None

    else:
        # Provide helpful error message with supported action types
        supported_types = ['sql', 'commit', 'rollback', 'select', 'assert', 'sleep', 'wait', 'print', 'linux', 'assert_linux_output', 'verify_fix_tags']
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
                 linux_output: Optional[Dict[str, Dict[str, Any]]] = None) -> None:
    """Executes a single step from the JSON."""
    step_id = step.get('step_id', 'unknown')
    title = step.get('title', 'Untitled Step')
    actions = step.get('actions', [])
    
    # Create prefix for log messages with JSON filename
    log_prefix = f"[{json_filename} - {testcase_id}]" if json_filename else f"[{testcase_id}]"
    
    logger.info(sanitize_for_logging(f"{log_prefix} Starting Step {step_id}: {title}"))
    print(f"\n{log_prefix} Starting Step {step_id}: {title}")
    
    # Check if there's an INSERT INTO trace_trades statement in JSON actions
    has_insert_in_json = False
    insert_statement_from_json = None
    
    for action in actions:
        action_type = action.get('type', '').lower()
        statement = action.get('statement', '')
        if action_type == 'sql' and statement and re.search(r'\bINSERT\s+INTO\s+trace_trades\b', statement, re.IGNORECASE):
            has_insert_in_json = True
            insert_statement_from_json = statement
            break
    
    # If INSERT statement exists in JSON, use it (with date updates)
    if has_insert_in_json and insert_statement_from_json:
        try:
            # Update SQL statement with dynamic dates if provided
            if midnight_yesterday and current_timestamp:
                insert_statement_from_json = update_sql_with_dates(insert_statement_from_json, midnight_yesterday, current_timestamp)
            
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
        
        # Skip INSERT INTO trace_trades statements from JSON (already executed above)
        if action_type == 'sql' and statement and re.search(r'\bINSERT\s+INTO\s+trace_trades\b', statement, re.IGNORECASE):
            continue
        
        execute_action(action, cursor, testcase_id, step_id, midnight_yesterday, current_timestamp, query_results, json_filename, linux_credentials, linux_output)
    
    logger.info(sanitize_for_logging(f"{log_prefix} Completed Step {step_id}: {title}"))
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
        description = testcase.get('description', 'No description')
        raw_db_creds = testcase.get('database_credentials', {})
        linux_credentials = testcase.get('linux_credentials') or {}
        steps = testcase.get('steps', [])

        logger.info(sanitize_for_logging(f"Testcase ID: {testcase_id}"))
        logger.info(sanitize_for_logging(f"Description: {description}"))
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

                execute_step(step_copy, cursor, testcase_id, midnight_yesterday, current_timestamp, query_results, json_filename, all_steps=steps, linux_credentials=linux_credentials, linux_output=linux_output)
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
    
    except json.JSONDecodeError as e:
        logger.error(f"Error parsing JSON file {json_file_path.name}: {e}")
        print(f"Error: Invalid JSON in {json_file_path.name}: {e}")
    
    except Exception as e:
        logger.error(f"Error processing {json_file_path.name}: {e}")
        print(f"Error processing {json_file_path.name}: {e}")


def main():
    """Main function to process all JSON files in the json folder."""
    # Get current working directory
    pwd = Path.cwd()
    json_folder = pwd / 'json'
    
    # Check if json folder exists
    if not json_folder.exists():
        logger.error(f"JSON folder not found: {json_folder}")
        print(f"Error: JSON folder not found at {json_folder}")
        return
    
    # Find all JSON files
    json_files = list(json_folder.glob('*.json'))
    
    if not json_files:
        logger.warning(f"No JSON files found in {json_folder}")
        print(f"No JSON files found in {json_folder}")
        return
    
    logger.info(f"Found {len(json_files)} JSON file(s) to process")
    print(f"\nFound {len(json_files)} JSON file(s) to process")
    
    # Process each JSON file
    for json_file in sorted(json_files):
        process_json_file(json_file)
    
    logger.info("All JSON files processed")
    print(f"\n{'='*60}")
    print("All JSON files processed")
    print(f"{'='*60}")


if __name__ == "__main__":
    # Setup logging
    log_file = Path("logs/SP/trace-StressTesting.log")
    log_file.parent.mkdir(parents=True, exist_ok=True)  # Create logs directory if it doesn't exist
    logger = setup_logger(str(log_file))
    
    # Run main function
    main()

