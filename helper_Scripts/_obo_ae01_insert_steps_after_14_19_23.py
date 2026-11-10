"""Insert TRACE_DETAILS OBO validation steps after 14, 19, 23 in AE-01 JSONs."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "OnBehalfOf"
FILES = [
    ROOT / "CA" / "CA_AE-01.json",
    ROOT / "SP" / "SP_AE-01.json",
    ROOT / "TS" / "TS_AE-01.json",
]
ANCHORS = (
    ("14", 2),
    ("19", 3),
    ("23", 4),
)
OBO_PRINT = (
    "\n\nStep 8: Validating TRACE_DETAILS FixOnBehalfOfCompID / FixOnBehalfOfSubID..."
)


def obo_step(tran_id: int, testcase_id: str) -> dict[str, Any]:
    return {
        "step_id": "NEW",
        "title": (
            f"Validate TRACE_DETAILS FixOnBehalfOfCompID / FixOnBehalfOfSubID (TranID={tran_id})"
        ),
        "actions": [
            {"print": OBO_PRINT},
            {
                "type": "select",
                "statement": (
                    f"SELECT TOP 1 FixOnBehalfOfCompID, FixOnBehalfOfSubID FROM TRACE_DETAILS "
                    f"WHERE StarsReferenceID='{testcase_id}' AND TranID={tran_id} "
                    f"ORDER BY PreparationDateTime DESC"
                ),
            },
            {
                "type": "assert",
                "column": "FixOnBehalfOfCompID",
                "expected": "ABCD",
            },
            {
                "type": "assert",
                "column": "FixOnBehalfOfSubID",
                "expected": "12345678",
            },
            {"type": "sleep", "seconds": 5},
        ],
    }


def already_has_obo_after(steps: list[dict], anchor: str) -> bool:
    for i, step in enumerate(steps):
        if str(step.get("step_id")) != anchor:
            continue
        if i + 1 < len(steps):
            nxt = steps[i + 1]
            title = str(nxt.get("title") or "")
            if "FixOnBehalfOfCompID" in title:
                return True
        break
    return False


def renumber_steps(steps: list[dict]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for i, step in enumerate(steps, start=1):
        old = str(step.get("step_id", i))
        new = str(i)
        mapping[old] = new
        step["step_id"] = new
    return mapping


def remap_query_step_ids(obj: Any, mapping: dict[str, str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "query_step_id" and v is not None:
                old = str(v)
                if old in mapping:
                    obj[k] = mapping[old]
            else:
                remap_query_step_ids(v, mapping)
    elif isinstance(obj, list):
        for item in obj:
            remap_query_step_ids(item, mapping)


def remap_step_refs_in_text(obj: Any, mapping: dict[str, str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("message", "print") and isinstance(v, str):
                def repl(m: re.Match[str]) -> str:
                    sid = m.group(1)
                    return f"from step {mapping.get(sid, sid)}"

                obj[k] = re.sub(r"from step (\d+)", repl, v)
            else:
                remap_step_refs_in_text(v, mapping)
    elif isinstance(obj, list):
        for item in obj:
            remap_step_refs_in_text(item, mapping)


def patch_file(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    tc = str(data.get("testcase_id") or path.stem)
    steps: list[dict] = data.get("steps") or []

    for anchor, tran_id in reversed(ANCHORS):
        if already_has_obo_after(steps, anchor):
            continue
        idx = next(
            (i for i, s in enumerate(steps) if str(s.get("step_id")) == anchor),
            None,
        )
        if idx is None:
            print(f"{path.name}: anchor step {anchor} not found")
            continue
        steps.insert(idx + 1, obo_step(tran_id, tc))

    mapping = renumber_steps(steps)
    remap_query_step_ids(data, mapping)
    remap_step_refs_in_text(data, mapping)
    data["steps"] = steps
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"{path.name}: inserted OBO steps; {len(steps)} steps total")


def main() -> None:
    for p in FILES:
        patch_file(p)


if __name__ == "__main__":
    main()
