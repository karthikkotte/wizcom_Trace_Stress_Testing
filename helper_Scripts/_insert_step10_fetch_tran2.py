#!/usr/bin/env python3
"""Insert Fetch FixTradeReportID TranID=2 before CORR log verify; renumber steps and query_step_id refs."""
import json
import re
import sys
from copy import deepcopy
from pathlib import Path

root = Path(r"d:\Wizcom\pythonPrograms\trace_StressTesting\json")
CORR_STEP10_TITLE = "Python log verification after Trigger CORR NULL (id_ver_fo=2)"
FETCH_TRAN2_TITLE = "Fetch FixTradeReportID for TranID = 2"


def find_step_index(steps: list, step_id: str) -> int | None:
    for i, s in enumerate(steps):
        if str(s.get("step_id")) == step_id:
            return i
    return None


def stars_id_from_step6(step6: dict) -> str | None:
    for a in step6.get("actions") or []:
        stmt = a.get("statement") or ""
        m = re.search(r"StarsReferenceID\s*=\s*'([^']+)'", stmt, re.I)
        if m and "TranID=1" in stmt.replace(" ", ""):
            return m.group(1)
    return None


def renumber_steps(steps: list) -> None:
    for i, s in enumerate(steps, start=1):
        s["step_id"] = str(i)


def bump_query_refs(obj, threshold: int = 10) -> None:
    if isinstance(obj, dict):
        q = obj.get("query_step_id")
        if q is not None:
            try:
                n = int(str(q).strip())
                if n >= threshold:
                    obj["query_step_id"] = str(n + 1)
            except ValueError:
                pass
        msg = obj.get("message")
        if isinstance(msg, str):
            obj["message"] = re.sub(
                r"\bstep\s+(\d+)\b",
                lambda m: f"step {int(m.group(1)) + 1}"
                if int(m.group(1)) >= threshold
                else m.group(0),
                msg,
                flags=re.I,
            )
            obj["message"] = re.sub(
                r"\bfrom step (\d+)\b",
                lambda m: f"from step {int(m.group(1)) + 1}"
                if int(m.group(1)) >= threshold
                else m.group(0),
                msg,
                flags=re.I,
            )
        for v in obj.values():
            bump_query_refs(v, threshold)
    elif isinstance(obj, list):
        for item in obj:
            bump_query_refs(item, threshold)


def make_fetch_step(stars_id: str) -> dict:
    return {
        "step_id": "10",
        "title": FETCH_TRAN2_TITLE,
        "actions": [
            {
                "type": "select",
                "statement": (
                    f"SELECT TOP 1 FixTradeReportID FROM TRACE_DETAILS "
                    f"WHERE StarsReferenceID='{stars_id}' AND TranID=2 "
                    f"ORDER BY PreparationDateTime DESC"
                ),
            }
        ],
    }


def process_file(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    steps = data.get("steps")
    if not isinstance(steps, list):
        return False

    if any(s.get("title") == FETCH_TRAN2_TITLE for s in steps):
        return False

    idx10 = find_step_index(steps, "10")
    if idx10 is None or steps[idx10].get("title") != CORR_STEP10_TITLE:
        return False

    step6 = steps[find_step_index(steps, "6")] if find_step_index(steps, "6") is not None else None
    if not step6 or "TranID=1" not in (step6.get("title") or "").replace(" ", ""):
        if not step6:
            return False
        stmt = ""
        for a in step6.get("actions") or []:
            stmt += a.get("statement") or ""
        if "TranID=1" not in stmt.replace(" ", ""):
            return False

    stars_id = data.get("testcase_id") or path.stem
    sid6 = stars_id_from_step6(step6) if step6 else None
    if sid6:
        stars_id = sid6

    steps.insert(idx10, make_fetch_step(stars_id))
    renumber_steps(steps)
    bump_query_refs(data, threshold=10)

    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def main() -> None:
    changed = 0
    for p in root.rglob("*.json"):
        try:
            if process_file(p):
                changed += 1
        except json.JSONDecodeError as e:
            print(f"parse error {p}: {e}", file=sys.stderr)
    print(f"Files updated: {changed}")


if __name__ == "__main__":
    main()
