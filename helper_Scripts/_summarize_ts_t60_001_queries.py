"""Extract SQL queries + timings for StarsReferenceID TS_T60_001 from gateway log."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

LOG = Path(r"c:\Users\karthik\Desktop\FIX_Config\trace-service.log_TS_T60_001")
OUT = Path(__file__).with_name("_ts_t60_001_query_report.txt")
STARS = "TS_T60_001"

TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\]")
SQL_TIME_RE = re.compile(r"Query execution time = \[(\d+)\] millis")
OP_RE = re.compile(
    r"Executing Query (?:StoredProcedure )?\[((?:INSERT|UPDATE|SELECT|DELETE|\{call)\b.*)",
    re.I,
)
INSERT_QUERY_EQ_RE = re.compile(r"Insert Query = \[(INSERT INTO .+)", re.I)


def parse_ts(line: str) -> datetime | None:
    m = TS_RE.match(line)
    return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S.%f") if m else None


def close_sql_tail(rest: str) -> tuple[str, str]:
    """
    rest is everything after 'Executing Query [' / 'Insert Query = ['.
    Return (sql, note). Handles [Function] and '] : TraceID[...]' annotations.
    """
    note = ""
    # Annotation form: ...] : TraceID[xxx]...
    m = re.search(r"\]\s*:\s*(TraceID\[.+)$", rest)
    if m:
        note = m.group(1).rstrip(".")
        return rest[: m.start()], note

    # Trailing ]... or ] at EOL (common for INSERT/SELECT)
    m = re.search(r"\]\.{0,3}\s*$", rest)
    if m:
        return rest[: m.start()], note

    # Fallback: strip a final ]
    if rest.endswith("]"):
        return rest[:-1], note
    return rest, note


def extract_executing(line: str) -> tuple[str, str] | None:
    """Return (sql, note) or None."""
    if "Executing Query StoredProcedure [" in line:
        start = line.find("Executing Query StoredProcedure [") + len(
            "Executing Query StoredProcedure ["
        )
        sql, note = close_sql_tail(line[start:])
        return sql, note

    if "Executing Query [" in line:
        start = line.find("Executing Query [") + len("Executing Query [")
        sql, note = close_sql_tail(line[start:])
        return sql, note

    m = INSERT_QUERY_EQ_RE.search(line)
    if m:
        sql, note = close_sql_tail(m.group(1))
        return sql, note

    return None


def classify(sql: str) -> tuple[str, str]:
    su = sql.lstrip().upper()
    if su.startswith("INSERT"):
        op = "INSERT"
    elif su.startswith("UPDATE"):
        op = "UPDATE"
    elif su.startswith("SELECT"):
        op = "SELECT"
    elif su.startswith("DELETE"):
        op = "DELETE"
    elif "{CALL" in su or su.startswith("CALL"):
        op = "SP"
    else:
        op = "OTHER"

    tm = re.search(r"INSERT\s+INTO\s+([A-Za-z0-9_\[\].]+)", sql, re.I)
    if not tm:
        tm = re.search(r"UPDATE\s+([A-Za-z0-9_\[\].]+)", sql, re.I)
    if not tm:
        tm = re.search(r"FROM\s+([A-Za-z0-9_\[\].]+)", sql, re.I)
    if not tm:
        tm = re.search(r"\{call\s+([^\(\]]+)", sql, re.I)
    table = tm.group(1).strip("[]").split(".")[-1] if tm else "?"
    # SP path like [trace_fix]..get_TRACEDETAILS
    if op == "SP" and "trace_fix" in sql.lower():
        table = "trace_fix.get_TRACEDETAILS"
    return op, table


def shorten_sql(sql: str, max_len: int = 500) -> str:
    one = " ".join(sql.split())
    if one.upper().startswith("INSERT INTO") and "VALUES" in one.upper():
        # Keep column list; collapse VALUES
        parts = re.split(r"(?i)\bVALUES\b", one, maxsplit=1)
        cols = parts[0].rstrip()
        vals = parts[1].strip() if len(parts) > 1 else ""
        if len(vals) > 180:
            vals = vals[:180] + "...)"
        return f"{cols} VALUES {vals}"
    if len(one) > max_len:
        return one[:max_len] + "..."
    return one


def find_cycles(lines: list[str]) -> list[dict]:
    """Same cycle detection as _summarize_ts_t60_001_table_inserts.py."""
    cycles: list[dict] = []
    i = 0
    while i < len(lines):
        if "Enriching CLIENT REQUEST message :: BEGIN" in lines[i]:
            t0 = parse_ts(lines[i])
            j = i + 1
            has_stars = False
            tran = typ = None
            while j < len(lines):
                if "Enriching CLIENT REQUEST message :: BEGIN" in lines[j]:
                    break
                if f"<StarsReferenceID>{STARS}</StarsReferenceID>" in lines[j]:
                    has_stars = True
                m = re.search(r"<TranID>(\d+)</TranID>", lines[j])
                if m and tran is None:
                    tran = m.group(1)
                m = re.search(r"<TradeType>([NMXC])</TradeType>", lines[j])
                if m and typ is None:
                    typ = m.group(1)
                if "Enriching CLIENT REQUEST message :: END" in lines[j]:
                    break
                j += 1
            if has_stars and t0:
                end_enrich = j
                limit = min(len(lines), end_enrich + 350)
                k = limit
                for kk in range(end_enrich + 1, limit):
                    if "Enriching CLIENT REQUEST message :: BEGIN" in lines[kk]:
                        chunk = "\n".join(lines[kk : min(len(lines), kk + 80)])
                        if f"<StarsReferenceID>{STARS}</StarsReferenceID>" in chunk:
                            k = kk
                            break
                        if kk > end_enrich + 200:
                            k = kk
                            break
                cycles.append(
                    {
                        "start": i,
                        "end_enrich": end_enrich,
                        "end": k,
                        "begin_ts": t0,
                        "tran": tran or "?",
                        "typ": typ or "?",
                    }
                )
            i = j
        else:
            i += 1
    return cycles


def next_sql_ms(lines: list[str], i: int) -> int | None:
    for j in range(i + 1, min(i + 8, len(lines))):
        m = SQL_TIME_RE.search(lines[j])
        if m:
            return int(m.group(1))
        # stop if another Executing Query appears first
        if "Executing Query" in lines[j] and j > i + 1:
            break
    return None


def main() -> None:
    lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    cycles = find_cycles(lines)
    type_map = {"N": "NEW", "M": "CORR/MODIFY", "X": "CANCEL", "C": "CANCEL"}

    out: list[str] = []
    out.append(f"File: {LOG}")
    out.append(f"StarsReferenceID: {STARS}")
    out.append(f"Cycles: {len(cycles)}")
    out.append("")

    for n, c in enumerate(cycles, 1):
        label = type_map.get(c["typ"], c["typ"])
        out.append("=" * 90)
        out.append(
            f"CYCLE #{n}  TranID={c['tran']}  Type={label}  "
            f"BEGIN={c['begin_ts'].strftime('%H:%M:%S.%f')[:-3]}"
        )
        out.append("=" * 90)
        out.append("")

        qn = 0
        seen_insert_eq: set[str] = set()
        for i in range(c["start"], c["end"]):
            line = lines[i]
            ts = parse_ts(line)
            if not ts:
                continue

            # Prefer Executing Query; also capture Insert Query = if not already executed
            parsed = None
            is_insert_eq = False
            if "Executing Query" in line:
                parsed = extract_executing(line)
            elif "Insert Query = [" in line:
                parsed = extract_executing(line)
                is_insert_eq = True

            if not parsed:
                continue
            sql, note = parsed
            op, table = classify(sql)

            # Skip duplicate Insert Query = when Executing Query already logged same INSERT
            if is_insert_eq:
                key = sql[:120]
                if key in seen_insert_eq:
                    continue
                seen_insert_eq.add(key)

            if op == "INSERT" and not is_insert_eq:
                seen_insert_eq.add(sql[:120])

            # Skip noisy status-poll SELECTs after enrich END (housekeeping / NOT-SENT polls)
            if op == "SELECT" and i > c["end_enrich"] + 5:
                # keep SELECTs that immediately follow insert path (load for FIX) — within ~2s of begin
                if (ts - c["begin_ts"]).total_seconds() > 2.0:
                    continue

            sql_ms = next_sql_ms(lines, i) if not is_insert_eq else None
            qn += 1
            delta = int((ts - c["begin_ts"]).total_seconds() * 1000)
            time_s = (
                f"SQL_TIME={sql_ms} ms"
                if sql_ms is not None
                else (
                    "SQL_TIME=(prepare/log only)"
                    if is_insert_eq
                    else "SQL_TIME=(not individually logged)"
                )
            )
            src = "Insert Query =" if is_insert_eq else "Executing Query"
            out.append(
                f"Q{qn}. {op:6}  table={table:32}  at {ts.strftime('%H:%M:%S.%f')[:-3]}  "
                f"(+{delta} ms)  {time_s}  [{src}]"
            )
            if note:
                out.append(f"     note: {note[:160]}")
            out.append(f"     SQL: {shorten_sql(sql, 550)}")
            if op == "INSERT" and "TRACE_DETAILS" in table.upper():
                out.append(f"     FULL_SQL: {' '.join(sql.split())}")
            out.append("")

        out.append(f"--- Cycle #{n} query count shown: {qn} ---")
        out.append("")

    # Compact INSERT / UPDATE / SP summary
    out.append("=" * 90)
    out.append("KEY QUERIES SUMMARY (SP / INSERT / UPDATE only)")
    out.append("=" * 90)
    for n, c in enumerate(cycles, 1):
        label = type_map.get(c["typ"], c["typ"])
        out.append(f"\n--- Cycle #{n} TranID={c['tran']} {label} ---")
        for i in range(c["start"], c["end"]):
            if "Executing Query" not in lines[i] and "Insert Query = [" not in lines[i]:
                continue
            parsed = extract_executing(lines[i])
            if not parsed:
                continue
            sql, note = parsed
            op, table = classify(sql)
            if op not in ("INSERT", "UPDATE", "SP"):
                continue
            if "Insert Query = [" in lines[i]:
                continue  # prefer Executing Query
            ts = parse_ts(lines[i])
            sql_ms = next_sql_ms(lines, i)
            out.append(
                f"  {ts.strftime('%H:%M:%S.%f')[:-3] if ts else '?'}  {op:6}  {table:32}  "
                f"SQL={sql_ms if sql_ms is not None else '?'} ms"
            )
            out.append(f"    {shorten_sql(sql, 420)}")
            if note:
                out.append(f"    note: {note[:120]}")

    text = "\n".join(out) + "\n"
    OUT.write_text(text, encoding="utf-8")
    print(text)
    print(f"\nFull report written to: {OUT}")


if __name__ == "__main__":
    main()
