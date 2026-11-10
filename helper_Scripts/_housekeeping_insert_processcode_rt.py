"""Insert HouseKeeping TRACE_DETAILS ProcessCode=RT steps before 8, 14, 20, 26."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "OnBehalfOf"
MARKETS = ("CA", "SP", "TS")
INSERT_BEFORE = (
    (8, 1),
    (14, 2),
    (20, 3),
    (26, 4),
)


def remap_step_id(old_id: str) -> str:
    n = int(old_id)
    shift = sum(1 for before, _ in INSERT_BEFORE if before <= n)
    return str(n + shift)


def make_step(tc_id: str, tran_id: int, step_id: str) -> dict:
    return {
        "step_id": step_id,
        "title": f"HouseKeeping: set TRACE_DETAILS ProcessCode=RT (TranID={tran_id})",
        "actions": [
            {
                "print": (
                    f"\n\nStep {step_id}: Updating TRACE_DETAILS ProcessCode=RT "
                    f"(TranID={tran_id})..."
                )
            },
            {
                "type": "sql",
                "statement": (
                    f"UPDATE dbo.TRACE_DETAILS SET ProcessCode='RT' "
                    f"WHERE StarsReferenceID='{tc_id}' AND TranID={tran_id}"
                ),
            },
            {"type": "commit"},
            {"type": "sleep", "seconds": 20},
        ],
    }


def patch_query_step_ids(data: dict) -> None:
    for step in data.get("steps") or []:
        for action in step.get("actions") or []:
            qid = action.get("query_step_id")
            if isinstance(qid, str) and qid.isdigit():
                action["query_step_id"] = remap_step_id(qid)


def renumber_steps(steps: list[dict]) -> None:
    for idx, step in enumerate(steps, start=1):
        step["step_id"] = str(idx)


def insert_process_code_steps(data: dict) -> int:
    steps = data["steps"]
    tc_id = str(data["testcase_id"])
    inserted = 0
    for before_id, tran_id in sorted(INSERT_BEFORE, key=lambda x: x[0], reverse=True):
        idx = next(i for i, s in enumerate(steps) if str(s.get("step_id")) == str(before_id))
        steps.insert(idx, make_step(tc_id, tran_id, str(before_id)))
        inserted += 1
    renumber_steps(steps)
    patch_query_step_ids(data)
    return inserted


def main() -> None:
    total = 0
    for market in MARKETS:
        folder = ROOT / market / "HouseKeeping"
        for path in sorted(folder.glob(f"{market}_OnBehalfOf_HouseKeeping-*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if any(
                "ProcessCode='RT'" in (a.get("statement") or "")
                for s in data.get("steps") or []
                for a in s.get("actions") or []
                if a.get("type") == "sql"
            ):
                print(f"skip {path.name}: already has ProcessCode RT step")
                continue
            n = insert_process_code_steps(data)
            path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
            print(f"{path.name}: +{n} steps (now {len(data['steps'])})")
            total += 1
    print(f"Done: {total} files")


if __name__ == "__main__":
    main()
