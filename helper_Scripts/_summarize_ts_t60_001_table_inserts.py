"""Detail all table INSERTs with timings for TS_T60_001 cycles."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

LOG = Path(r"c:\Users\karthik\Desktop\FIX_Config\trace-service.log_TS_T60_001")
STARS = "TS_T60_001"
TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\]")
INSERT_EXEC_RE = re.compile(r"Executing Query \[INSERT INTO ([A-Za-z0-9_\[\]\.]+)", re.I)
INSERTING_INTO_RE = re.compile(r"Inserting .+? into ([A-Za-z0-9_]+) table", re.I)
INSERTING_INTO2_RE = re.compile(r"Inserting into ([A-Za-z0-9_]+) table", re.I)
QTIME_RE = re.compile(r"Query execution time = \[(\d+)\] millis")
OK_RE = re.compile(r"(.+?) inserted successfully", re.I)
TCR_RE = re.compile(r"571=([^|\x01]+)")


def pts(line: str):
    m = TS_RE.match(line)
    return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S.%f") if m else None


def ms(a, b):
    return (b - a).total_seconds() * 1000.0


def clean_table(name: str) -> str:
    return name.strip("[]").split(".")[-1]


def main():
    lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()

    cycles = []
    i = 0
    while i < len(lines):
        if "Enriching CLIENT REQUEST message :: BEGIN" in lines[i]:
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
                k = end_enrich + 1
                limit = min(len(lines), end_enrich + 350)
                while k < limit:
                    if "Enriching CLIENT REQUEST message :: BEGIN" in lines[k]:
                        break
                    # stop before next real trade if housekeeping BEGIN without stars quickly
                    k += 1
                # Prefer cutting at next stars trade BEGIN if any within range
                for kk in range(end_enrich + 1, limit):
                    if "Enriching CLIENT REQUEST message :: BEGIN" in lines[kk]:
                        chunk = "\n".join(lines[kk : min(len(lines), kk + 80)])
                        if f"<StarsReferenceID>{STARS}</StarsReferenceID>" in chunk:
                            k = kk
                            break
                        # housekeeping / other — keep extending unless far
                        if kk > end_enrich + 200:
                            k = kk
                            break
                cycles.append((i, end_enrich, k, t0, tran or "?", typ or "?"))
            i = j
        else:
            i += 1

    type_map = {"N": "NEW", "M": "CORR/MODIFY", "X": "CANCEL", "C": "CANCEL"}
    print(f"File: {LOG}")
    print(f"StarsReferenceID: {STARS}")
    print(f"Cycles: {len(cycles)}\n")

    for n, (b, e, k, t0, tran, typ) in enumerate(cycles, 1):
        label = type_map.get(typ, typ)
        print("=" * 78)
        print(f"CYCLE #{n}  TranID={tran}  Type={label}  BEGIN={t0.strftime('%H:%M:%S.%f')[:-3]}")
        print("-" * 78)
        print(f"{'Time':<13} {'+ms':>7}  {'Table / event':<42} {'SQL ms':>8}")
        print("-" * 78)

        pending_table = None
        pending_exec_ts = None
        rows = []

        for idx in range(b, k):
            line = lines[idx]
            ts = pts(line)
            if not ts:
                if "TradeCaptureReport to be sent is" in line:
                    rid = TCR_RE.search(line.replace("\x01", "|"))
                    # find prior ts
                    for back in range(idx - 1, max(b - 1, idx - 6), -1):
                        pts_back = pts(lines[back])
                        if pts_back:
                            rows.append((pts_back, f"FIX TCR sent ({rid.group(1) if rid else '?'})", None))
                            break
                continue

            m = INSERTING_INTO_RE.search(line) or INSERTING_INTO2_RE.search(line)
            if m:
                pending_table = clean_table(m.group(1))
                rows.append((ts, f"start insert -> {pending_table}", None))
                continue

            m = INSERT_EXEC_RE.search(line)
            if m:
                pending_table = clean_table(m.group(1))
                pending_exec_ts = ts
                rows.append((ts, f"EXECUTE INSERT {pending_table}", None))
                continue

            m = QTIME_RE.search(line)
            if m and pending_exec_ts and abs(ms(pending_exec_ts, ts)) < 100:
                sql_ms = int(m.group(1))
                rows.append((ts, f"  SQL done ({pending_table or '?'})", sql_ms))
                continue

            if "Transaction committed" in line and pending_table:
                rows.append((ts, f"  COMMIT ({pending_table})", None))
                continue

            if "inserted successfully" in line.lower():
                rows.append((ts, f"  SUCCESS ({pending_table or line.split(']')[-1].strip()[:40]})", None))
                pending_table = None
                pending_exec_ts = None
                continue

            m = re.search(r"Time taken to (.+?)=\s*\[(\d+)\]\s*ms", line)
            if m:
                rows.append((ts, f"transform: {m.group(1).strip()}", int(m.group(2))))
                continue

            if "TradeCaptureReport to be sent is" in line:
                rid = TCR_RE.search(line.replace("\x01", "|"))
                rows.append((ts, f"FIX TCR sent ({rid.group(1) if rid else '?'})", None))
                continue

            if "Enriching CLIENT REQUEST message :: END" in line:
                rows.append((ts, "Enrich END", None))
                continue

            if "Transforming CLIENT REQUEST message :: BEGIN" in line:
                rows.append((ts, "Transform BEGIN", None))
                continue

            if "Transforming CLIENT REQUEST message :: END" in line:
                rows.append((ts, "Transform END", None))
                continue

        # Deduplicate noisy consecutive identical labels at same ms optionally — keep all for accuracy
        insert_sql_totals = {}
        for ts, label_ev, sql_ms in rows:
            delta = ms(t0, ts)
            sql_s = f"{sql_ms}" if sql_ms is not None else ""
            print(f"{ts.strftime('%H:%M:%S.%f')[:-3]:<13} {delta:7.0f}  {label_ev:<42} {sql_s:>8}")
            if sql_ms is not None and "SQL done" in label_ev:
                # extract table from label
                tm = re.search(r"\(([^)]+)\)", label_ev)
                if tm:
                    tbl = tm.group(1)
                    insert_sql_totals[tbl] = insert_sql_totals.get(tbl, 0) + sql_ms

        print("-" * 78)
        if insert_sql_totals:
            print("INSERT SQL time by table:")
            for tbl, total in insert_sql_totals.items():
                print(f"  {tbl:<30} {total} ms")
        else:
            print("INSERT SQL time by table: (none captured)")
        print()


if __name__ == "__main__":
    main()
