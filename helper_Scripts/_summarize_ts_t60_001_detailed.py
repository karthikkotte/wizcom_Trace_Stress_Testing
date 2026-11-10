"""Detailed TS_T60_001 report: every table touch + insert times + SQL text."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

LOG = Path(r"c:\Users\karthik\Desktop\FIX_Config\trace-service.log_TS_T60_001")
OUT = Path(__file__).with_name("_ts_t60_001_detailed_report.txt")
STARS = "TS_T60_001"

TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\]")
SQL_TIME_RE = re.compile(r"Query execution time = \[(\d+)\] millis")
TCR_RE = re.compile(r"571=([^|\x01]+)")
XFORM_RE = re.compile(r"Time taken to (.+?)=\s*\[(\d+)\]\s*ms")
TYPE_MAP = {"N": "NEW", "M": "CORR/MODIFY", "X": "CANCEL", "C": "CANCEL"}


def pts(line: str) -> datetime | None:
    m = TS_RE.match(line)
    return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S.%f") if m else None


def ms(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() * 1000.0


def close_sql_tail(rest: str) -> tuple[str, str]:
    note = ""
    m = re.search(r"\]\s*:\s*(TraceID\[.+)$", rest)
    if m:
        return rest[: m.start()], m.group(1).rstrip(".")
    m = re.search(r"\]\.{0,3}\s*$", rest)
    if m:
        return rest[: m.start()], note
    if rest.endswith("]"):
        return rest[:-1], note
    return rest, note


def extract_sql(line: str) -> tuple[str, str] | None:
    if "Executing Query StoredProcedure [" in line:
        start = line.find("Executing Query StoredProcedure [") + len(
            "Executing Query StoredProcedure ["
        )
        return close_sql_tail(line[start:])
    if "Executing Query [" in line:
        start = line.find("Executing Query [") + len("Executing Query [")
        return close_sql_tail(line[start:])
    if "Insert Query = [" in line:
        start = line.find("Insert Query = [") + len("Insert Query = [")
        return close_sql_tail(line[start:])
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
    if op == "SP" and "get_tracedetails" in sql.lower():
        table = "trace_fix.get_TRACEDETAILS"
    return op, table


def shorten(sql: str, n: int = 420) -> str:
    one = " ".join(sql.split())
    if one.upper().startswith("INSERT INTO") and "VALUES" in one.upper():
        parts = re.split(r"(?i)\bVALUES\b", one, maxsplit=1)
        cols = parts[0].rstrip()
        vals = parts[1].strip() if len(parts) > 1 else ""
        if len(vals) > 120:
            vals = vals[:120] + "...)"
        one = f"{cols} VALUES {vals}"
    return one if len(one) <= n else one[:n] + "..."


def find_cycles(lines: list[str]) -> list[dict]:
    cycles: list[dict] = []
    i = 0
    while i < len(lines):
        if "Enriching CLIENT REQUEST message :: BEGIN" not in lines[i]:
            i += 1
            continue
        t0 = pts(lines[i])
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
            limit = min(len(lines), end_enrich + 400)
            k = limit
            for kk in range(end_enrich + 1, limit):
                if "Enriching CLIENT REQUEST message :: BEGIN" in lines[kk]:
                    chunk = "\n".join(lines[kk : min(len(lines), kk + 80)])
                    if f"<StarsReferenceID>{STARS}</StarsReferenceID>" in chunk:
                        k = kk
                        break
                    if kk > end_enrich + 250:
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
    return cycles


def next_sql_ms(lines: list[str], i: int) -> int | None:
    for j in range(i + 1, min(i + 8, len(lines))):
        m = SQL_TIME_RE.search(lines[j])
        if m:
            return int(m.group(1))
        if "Executing Query" in lines[j]:
            break
    return None


def main() -> None:
    lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()
    cycles = find_cycles(lines)
    out: list[str] = []

    def p(s: str = "") -> None:
        out.append(s)

    p(f"File: {LOG}")
    p(f"StarsReferenceID: {STARS}")
    p(f"Cycles: {len(cycles)}")
    p("")
    p("Legend:")
    p("  +ms from BEGIN   = wall-clock ms since CLIENT REQUEST BEGIN")
    p("  SQL ms           = Query execution time from log (when present)")
    p("  EVENT            = insert logged without full SQL text")
    p("")

    all_insert_rows: list[dict] = []

    for n, c in enumerate(cycles, 1):
        label = TYPE_MAP.get(c["typ"], c["typ"])
        t0 = c["begin_ts"]
        p("=" * 100)
        p(f"CYCLE #{n}  TranID={c['tran']}  Type={label}  BEGIN={t0.strftime('%H:%M:%S.%f')[:-3]}")
        p("=" * 100)
        p(
            f"{'#':<4}{'Time':<14}{'+ms':>7}  {'Op':<8}{'Table':<34}{'SQL ms':>8}  Detail"
        )
        p("-" * 100)

        events: list[dict] = []
        qn = 0
        pending_fix_table: str | None = None

        for i in range(c["start"], c["end"]):
            line = lines[i]
            ts = pts(line)

            # --- lifecycle markers ---
            if ts and "Enriching CLIENT REQUEST message :: END" in line:
                qn += 1
                events.append(
                    {
                        "n": qn,
                        "ts": ts,
                        "op": "MARK",
                        "table": "-",
                        "sql_ms": None,
                        "detail": "Enrich END",
                        "sql": "",
                    }
                )
                continue
            if ts and "Transforming CLIENT REQUEST message :: BEGIN" in line:
                qn += 1
                events.append(
                    {
                        "n": qn,
                        "ts": ts,
                        "op": "MARK",
                        "table": "-",
                        "sql_ms": None,
                        "detail": "Transform BEGIN",
                        "sql": "",
                    }
                )
                continue
            if ts and "Transforming CLIENT REQUEST message :: END" in line:
                qn += 1
                events.append(
                    {
                        "n": qn,
                        "ts": ts,
                        "op": "MARK",
                        "table": "-",
                        "sql_ms": None,
                        "detail": "Transform END",
                        "sql": "",
                    }
                )
                continue
            if ts and "Trade details inserted successfully" in line:
                qn += 1
                events.append(
                    {
                        "n": qn,
                        "ts": ts,
                        "op": "OK",
                        "table": "TRACE_DETAILS",
                        "sql_ms": None,
                        "detail": "Trade details inserted successfully",
                        "sql": "",
                    }
                )
                continue
            if ts and "Transaction committed" in line:
                qn += 1
                events.append(
                    {
                        "n": qn,
                        "ts": ts,
                        "op": "COMMIT",
                        "table": pending_fix_table or "?",
                        "sql_ms": None,
                        "detail": "Transaction committed",
                        "sql": "",
                    }
                )
                continue

            # --- FIX TCR ---
            if "TradeCaptureReport to be sent is" in line:
                rid = TCR_RE.search(line.replace("\x01", "|"))
                # find nearest prior timestamp
                t_use = ts
                if not t_use:
                    for back in range(i - 1, max(c["start"] - 1, i - 6), -1):
                        t_use = pts(lines[back])
                        if t_use:
                            break
                if t_use:
                    qn += 1
                    events.append(
                        {
                            "n": qn,
                            "ts": t_use,
                            "op": "FIX",
                            "table": "FIX TCR",
                            "sql_ms": None,
                            "detail": f"TradeReportID(571)={rid.group(1) if rid else '?'}",
                            "sql": "",
                        }
                    )
                continue

            if ts:
                m = XFORM_RE.search(line)
                if m:
                    qn += 1
                    events.append(
                        {
                            "n": qn,
                            "ts": ts,
                            "op": "XFORM",
                            "table": "-",
                            "sql_ms": int(m.group(2)),
                            "detail": m.group(1).strip(),
                            "sql": "",
                        }
                    )
                    continue

            # --- event-style inserts (no full SQL) ---
            if ts and 'Setting "TRADE CAPTURE REPORT"' in line and "TRACE_FIX_MESSAGES" in line:
                qn += 1
                events.append(
                    {
                        "n": qn,
                        "ts": ts,
                        "op": "INSERT",
                        "table": "TRACE_FIX_MESSAGES",
                        "sql_ms": None,
                        "detail": "EVENT: stage Trade Capture Report (SQL text not logged)",
                        "sql": "",
                        "is_insert": True,
                    }
                )
                continue

            if ts and re.search(r"Inserting into TRACE_MATCH_AUDIT table", line, re.I):
                qn += 1
                detail = line.split("]-", 1)[-1].strip()
                events.append(
                    {
                        "n": qn,
                        "ts": ts,
                        "op": "INSERT",
                        "table": "TRACE_MATCH_AUDIT",
                        "sql_ms": None,
                        "detail": f"EVENT: {detail[:120]}",
                        "sql": "",
                        "is_insert": True,
                    }
                )
                continue

            if ts and re.search(r"Inserted \d+ row into TRACE_MATCH_AUDIT", line, re.I):
                qn += 1
                events.append(
                    {
                        "n": qn,
                        "ts": ts,
                        "op": "OK",
                        "table": "TRACE_MATCH_AUDIT",
                        "sql_ms": None,
                        "detail": line.split("]-", 1)[-1].strip()[:120],
                        "sql": "",
                    }
                )
                continue

            if ts and re.search(
                r"Inserting \[\d+\] FIX-Amdin-Messages/Headers into TRACE_FIX_MESSAGES",
                line,
                re.I,
            ):
                qn += 1
                events.append(
                    {
                        "n": qn,
                        "ts": ts,
                        "op": "INSERT",
                        "table": "TRACE_FIX_MESSAGES",
                        "sql_ms": None,
                        "detail": f"EVENT: {line.split(']-', 1)[-1].strip()[:120]}",
                        "sql": "",
                        "is_insert": True,
                    }
                )
                continue

            # --- SQL statements ---
            if not ts:
                continue
            if "Insert Query = [" in line and "Executing Query" not in line:
                # prepare/log only — skip to avoid duplicate of Executing Query
                continue
            if "Executing Query" not in line:
                continue

            parsed = extract_sql(line)
            if not parsed:
                continue
            sql, note = parsed
            op, table = classify(sql)

            # drop late status-poll SELECTs (cancel wait loop)
            if op == "SELECT" and (ts - t0).total_seconds() > 3.0:
                continue

            sql_ms = next_sql_ms(lines, i)
            if op == "INSERT":
                pending_fix_table = table

            qn += 1
            detail_bits = []
            if note:
                detail_bits.append(note[:80])
            detail_bits.append(shorten(sql, 280))
            events.append(
                {
                    "n": qn,
                    "ts": ts,
                    "op": op,
                    "table": table,
                    "sql_ms": sql_ms,
                    "detail": " | ".join(detail_bits),
                    "sql": sql,
                    "is_insert": op == "INSERT",
                    "full_sql": " ".join(sql.split()) if op == "INSERT" else "",
                }
            )

        # print timeline
        for ev in events:
            delta = ms(t0, ev["ts"])
            sql_s = f"{ev['sql_ms']}" if ev["sql_ms"] is not None else "-"
            p(
                f"{ev['n']:<4}"
                f"{ev['ts'].strftime('%H:%M:%S.%f')[:-3]:<14}"
                f"{delta:7.0f}  "
                f"{ev['op']:<8}"
                f"{ev['table']:<34}"
                f"{sql_s:>8}  "
                f"{ev['detail'][:90]}"
            )

        # --- INSERT DETAIL SECTION ---
        inserts = [e for e in events if e.get("is_insert")]
        p("")
        p("--- INSERT DETAILS (table name + times) ---")
        if not inserts:
            p("  (no inserts in this cycle)")
        else:
            p(
                f"  {'#':<3}{'Table':<28}{'Wall time':<14}{'+ms BEGIN':>10}{'SQL ms':>8}  Notes"
            )
            for i, ins in enumerate(inserts, 1):
                sql_s = f"{ins['sql_ms']}" if ins["sql_ms"] is not None else "n/a*"
                note = ""
                if ins["table"] == "TRACE_DETAILS":
                    note = "parameterized INSERT (bind ?); SQL_TIME logged"
                elif ins["table"] == "TRACE_FIX_MESSAGES":
                    note = "event log only — no SQL_TIME in gateway log"
                elif ins["table"] == "TRACE_MATCH_AUDIT":
                    note = "event log only — typically ~1 ms wall to OK"
                p(
                    f"  {i:<3}"
                    f"{ins['table']:<28}"
                    f"{ins['ts'].strftime('%H:%M:%S.%f')[:-3]:<14}"
                    f"{ms(t0, ins['ts']):10.0f}"
                    f"{sql_s:>8}  "
                    f"{note}"
                )
                if ins.get("full_sql"):
                    p(f"      SQL: {shorten(ins['full_sql'], 500)}")
                elif ins.get("detail", "").startswith("EVENT:"):
                    p(f"      {ins['detail']}")

                all_insert_rows.append(
                    {
                        "cycle": n,
                        "tran": c["tran"],
                        "type": label,
                        "table": ins["table"],
                        "wall": ins["ts"].strftime("%H:%M:%S.%f")[:-3],
                        "plus_ms": ms(t0, ins["ts"]),
                        "sql_ms": ins["sql_ms"],
                    }
                )

        # per-table insert SQL totals
        p("")
        p("--- INSERT SQL TIME BY TABLE (logged SQL_TIME only) ---")
        by_tbl: dict[str, list[int]] = {}
        for ins in inserts:
            if ins["sql_ms"] is not None:
                by_tbl.setdefault(ins["table"], []).append(ins["sql_ms"])
        if by_tbl:
            for tbl, times in by_tbl.items():
                p(f"  {tbl:<30} each={times}  sum={sum(times)} ms  count={len(times)}")
        else:
            p("  (no SQL_TIME captured for inserts — check TRACE_DETAILS Executing Query lines)")

        # wall span BEGIN -> last insert / commit
        last_ins = inserts[-1]["ts"] if inserts else None
        oks = [e for e in events if e["op"] == "OK" and e["table"] == "TRACE_DETAILS"]
        p("")
        p("--- CYCLE TIMING SNAPSHOT ---")
        p(f"  BEGIN                              {t0.strftime('%H:%M:%S.%f')[:-3]}")
        for ins in inserts:
            if ins["table"] == "TRACE_DETAILS":
                p(
                    f"  -> TRACE_DETAILS INSERT            "
                    f"+{ms(t0, ins['ts']):.0f} ms"
                    + (
                        f"  (SQL {ins['sql_ms']} ms)"
                        if ins["sql_ms"] is not None
                        else ""
                    )
                )
        for ins in inserts:
            if ins["table"] != "TRACE_DETAILS":
                p(
                    f"  -> {ins['table']:<28} "
                    f"+{ms(t0, ins['ts']):.0f} ms"
                    + (
                        f"  (SQL {ins['sql_ms']} ms)"
                        if ins["sql_ms"] is not None
                        else "  (no SQL_TIME)"
                    )
                )
        if oks:
            p(f"  -> TRACE_DETAILS insert OK         +{ms(t0, oks[-1]['ts']):.0f} ms")
        if last_ins:
            p(f"  BEGIN -> last insert event         {ms(t0, last_ins):.0f} ms")
        p("")

    # global rollup
    p("=" * 100)
    p("ALL INSERTS ACROSS CYCLES — TABLE / TIME SUMMARY")
    p("=" * 100)
    p(
        f"{'Cyc':<4}{'Tran':<6}{'Type':<12}{'Table':<28}{'Wall time':<14}{'+ms':>8}{'SQL ms':>8}"
    )
    p("-" * 100)
    for r in all_insert_rows:
        sql_s = f"{r['sql_ms']}" if r["sql_ms"] is not None else "n/a*"
        p(
            f"{r['cycle']:<4}{r['tran']:<6}{r['type']:<12}{r['table']:<28}"
            f"{r['wall']:<14}{r['plus_ms']:8.0f}{sql_s:>8}"
        )

    p("")
    p("n/a* = SQL execution time not individually logged for that table in the gateway log")
    p("")
    p("TABLES TOUCHED (unique):")
    tables = sorted({r["table"] for r in all_insert_rows})
    for t in tables:
        rows = [r for r in all_insert_rows if r["table"] == t]
        sql_times = [r["sql_ms"] for r in rows if r["sql_ms"] is not None]
        p(
            f"  {t:<28} inserts={len(rows)}"
            + (f"  SQL_ms={sql_times}  sum={sum(sql_times)} ms" if sql_times else "  SQL_ms=(not logged)")
        )

    text = "\n".join(out) + "\n"
    OUT.write_text(text, encoding="utf-8")
    print(text)
    print(f"Full detailed report written to: {OUT}")


if __name__ == "__main__":
    main()
