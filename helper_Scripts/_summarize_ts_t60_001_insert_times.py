"""Clean summary: real TS_T60_001 INSERT cycles + FIX path timing."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

LOG = Path(r"c:\Users\karthik\Desktop\FIX_Config\trace-service.log_TS_T60_001")
STARS = "TS_T60_001"
TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})\]")
QTIME_RE = re.compile(r"Query execution time = \[(\d+)\] millis")
XFORM_RE = re.compile(r"Time taken to (.+?)=\s*\[(\d+)\]\s*ms")
TCR_571_RE = re.compile(r"571=([^|\x01]+)")


def pts(line: str):
    m = TS_RE.match(line)
    return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S.%f") if m else None


def ms(a, b):
    return (b - a).total_seconds() * 1000.0


def main():
    lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()

    # Find only BEGIN blocks that contain StarsReferenceID before the next BEGIN/END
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
                # extend to cover transform + FIX response (until next CLIENT REQUEST BEGIN or +250 lines)
                k = end_enrich + 1
                limit = min(len(lines), end_enrich + 250)
                while k < limit:
                    if "Enriching CLIENT REQUEST message :: BEGIN" in lines[k]:
                        break
                    k += 1
                cycles.append((i, end_enrich, k, t0, tran or "?", typ or "?"))
            i = j
        else:
            i += 1

    type_map = {"N": "NEW", "M": "CORR/MODIFY", "X": "CANCEL", "C": "CANCEL"}
    print(f"File: {LOG}")
    print(f"StarsReferenceID: {STARS}")
    print(f"Real trade cycles with insert path: {len(cycles)}\n")

    rows = []
    for n, (b, e, k, t0, tran, typ) in enumerate(cycles, 1):
        block = lines[b:k]
        inserts = []
        insert_qms = []
        committed = []
        tcrs = []
        xforms = []
        end_enrich_ts = pts(lines[e]) if e < len(lines) else None

        for line in block:
            ts = pts(line)
            if ts and "Executing Query [INSERT INTO TRACE_DETAILS" in line:
                inserts.append(ts)
            if ts and "Trade details inserted successfully" in line:
                committed.append(ts)
            if "TradeCaptureReport to be sent is" in line and ts:
                rid = TCR_571_RE.search(line.replace("\x01", "|"))
                tcrs.append((ts, rid.group(1) if rid else "?"))
            # TCR often on line after timestamped FIXTransformation header
            if line.startswith("TradeCaptureReport to be sent is") or (
                "TradeCaptureReport to be sent is" in line and not ts
            ):
                # find prior ts in block
                pass
            m = XFORM_RE.search(line) if ts else None
            if m and ts:
                xforms.append((ts, m.group(1).strip(), int(m.group(2))))
            m = QTIME_RE.search(line) if ts else None
            if m and ts and inserts and abs(ms(inserts[-1], ts)) < 50:
                insert_qms.append(int(m.group(1)))

        # capture TCR lines that follow a timestamped blank FIXTransformation line
        for idx, line in enumerate(block):
            if "TradeCaptureReport to be sent is" in line:
                rid = TCR_571_RE.search(line.replace("\x01", "|"))
                rid_s = rid.group(1) if rid else "?"
                if any(r == rid_s for _, r in tcrs):
                    continue
                for back in range(idx, max(-1, idx - 5), -1):
                    ts = pts(block[back])
                    if ts:
                        tcrs.append((ts, rid_s))
                        break

        label = type_map.get(typ, typ)
        t_ins0 = inserts[0] if inserts else None
        t_ok = committed[-1] if committed else None
        t_tcr0 = tcrs[0][0] if tcrs else None
        t_last_xform = xforms[-1][0] if xforms else None
        t_end = t_last_xform or t_tcr0 or t_ok or end_enrich_ts or t0

        print("=" * 70)
        print(f"#{n}  TranID={tran}  {label}")
        print(f"  Client request BEGIN     : {t0.strftime('%H:%M:%S.%f')[:-3]}")
        if t_ins0:
            print(f"  INSERT TRACE_DETAILS     : {t_ins0.strftime('%H:%M:%S.%f')[:-3]}  "
                  f"(+{ms(t0, t_ins0):.0f} ms from BEGIN)  count={len(inserts)}")
            if len(inserts) > 1:
                print(f"    2nd INSERT             : {inserts[1].strftime('%H:%M:%S.%f')[:-3]}  "
                      f"(+{ms(inserts[0], inserts[1]):.0f} ms after 1st)")
            if insert_qms:
                print(f"    SQL INSERT exec time   : {insert_qms} ms")
        if t_ok:
            print(f"  Insert committed OK      : {t_ok.strftime('%H:%M:%S.%f')[:-3]}  "
                  f"(+{ms(t0, t_ok):.0f} ms from BEGIN"
                  + (f", +{ms(t_ins0, t_ok):.0f} ms after INSERT start)" if t_ins0 else ")"))
        if end_enrich_ts:
            print(f"  Enrich END               : {end_enrich_ts.strftime('%H:%M:%S.%f')[:-3]}  "
                  f"(+{ms(t0, end_enrich_ts):.0f} ms)")
        for ts, rid in tcrs:
            print(f"  FIX TCR sent {rid:22s}: {ts.strftime('%H:%M:%S.%f')[:-3]}  "
                  f"(+{ms(t0, ts):.0f} ms from BEGIN)")
        for ts, name, val in xforms:
            print(f"  Transform [{name}] = {val} ms")
        total = ms(t0, t_end)
        print(f"  END-TO-END (BEGIN -> last FIX/transform) : {total:.0f} ms ({total/1000:.3f} s)")

        rows.append({
            "n": n, "tran": tran, "label": label,
            "to_insert": ms(t0, t_ins0) if t_ins0 else None,
            "insert_sql": insert_qms[0] if insert_qms else None,
            "to_commit": ms(t0, t_ok) if t_ok else None,
            "to_tcr": ms(t0, t_tcr0) if t_tcr0 else None,
            "e2e": total,
            "n_ins": len(inserts),
        })

    print("\n" + "=" * 70)
    print("SUMMARY — time per insert cycle")
    print(f"{'#':<3}{'Tran':<5}{'Type':<12}{'->INSERT':>10}{'SQL ms':>8}{'->Commit':>10}{'->TCR':>10}{'E2E':>10}")
    for r in rows:
        def fmt(v):
            return f"{v:.0f}" if v is not None else "-"
        print(f"{r['n']:<3}{r['tran']:<5}{r['label']:<12}{fmt(r['to_insert']):>10}"
              f"{fmt(r['insert_sql']):>8}{fmt(r['to_commit']):>10}{fmt(r['to_tcr']):>10}{fmt(r['e2e']):>10}")


if __name__ == "__main__":
    main()
