"""Fix Nemo Regression INSERTs: correct stars_trade_id, drop invalid dt_eff_price."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\WithOUT_Start_Stop_Scripts\Business_Fields\Regression\Nemo")
ALSO = Path(r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\With_Start_Stop_Scripts\Business_Fields\Regression\Nemo")
ALSO2 = Path(r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\Nemo")


def _split_sql_list(s: str) -> list[str]:
    """Split comma-separated SQL list respecting quotes/parens."""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    in_str = False
    i = 0
    while i < len(s):
        ch = s[i]
        if in_str:
            buf.append(ch)
            if ch == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    buf.append(s[i + 1])
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if ch == "'":
            in_str = True
            buf.append(ch)
            i += 1
            continue
        if ch in "([{":
            depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch in ")]}":
            depth = max(0, depth - 1)
            buf.append(ch)
            i += 1
            continue
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        parts.append("".join(buf).strip())
    return parts


def fix_insert(stmt: str, testcase_id: str) -> tuple[str, list[str]]:
    changes: list[str] = []
    m = re.search(
        r"(?is)INSERT\s+INTO\s+trace_trades\s*\(([^)]+)\)\s*VALUES\s*\((.*)\)\s*;?\s*$",
        stmt.strip(),
    )
    if not m:
        return stmt, changes
    cols = _split_sql_list(m.group(1))
    vals = _split_sql_list(m.group(2).rstrip(";").strip())
    if len(cols) != len(vals):
        changes.append(f"col/val mismatch {len(cols)}!={len(vals)} — skipped structural edit")
        # still try simple replacements
        out = stmt
        if "dt_eff_price" in out:
            pass
        return out, changes

    col_l = [c.strip().strip("[]") for c in cols]
    # Fix stars_trade_id value
    if "stars_trade_id" in col_l:
        i = col_l.index("stars_trade_id")
        old = vals[i]
        new = f"'{testcase_id}'"
        if old != new:
            vals[i] = new
            changes.append(f"stars_trade_id {old} -> {new}")

    # Drop dt_eff_price (invalid column on table)
    if "dt_eff_price" in col_l:
        i = col_l.index("dt_eff_price")
        cols.pop(i)
        vals.pop(i)
        col_l.pop(i)
        changes.append("removed dt_eff_price")

    new_stmt = (
        "INSERT INTO trace_trades ("
        + ",".join(cols)
        + ") VALUES ("
        + ",".join(vals)
        + ");"
    )
    return new_stmt, changes


def fix_file(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    tid = str(data.get("testcase_id") or path.stem)
    changed = False
    file_changes: list[str] = []
    for step in data.get("steps") or []:
        for action in step.get("actions") or []:
            if not isinstance(action, dict):
                continue
            if str(action.get("type", "")).lower() != "sql":
                continue
            stmt = action.get("statement") or ""
            if not re.search(r"(?i)INSERT\s+INTO\s+trace_trades\b", stmt):
                continue
            new_stmt, ch = fix_insert(stmt, tid)
            if ch and new_stmt != stmt:
                action["statement"] = new_stmt
                changed = True
                file_changes.extend(ch)
    if changed:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{path.name}: {', '.join(file_changes)}")
    return changed


def main() -> None:
    roots = [ROOT]
    for extra in (ALSO, ALSO2):
        if extra.is_dir():
            roots.append(extra)
    n = 0
    for root in roots:
        print(f"scanning {root}")
        for path in sorted(root.glob("nemo_Regression_*.json")):
            if fix_file(path):
                n += 1
    print(f"files_updated={n}")


if __name__ == "__main__":
    main()
