"""Split reversal OBO step 21 into per-leg steps 21 and 22 (AE-01 JSONs)."""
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
OBO_PRINT = (
    "\n\nStep 8: Validating TRACE_DETAILS FixOnBehalfOfCompID / FixOnBehalfOfSubID..."
)
LEG_SQL = (
    "SELECT FixOnBehalfOfCompID, FixOnBehalfOfSubID FROM ("
    "SELECT FixOnBehalfOfCompID, FixOnBehalfOfSubID, "
    "ROW_NUMBER() OVER (ORDER BY PreparationDateTime DESC) AS rn "
    "FROM TRACE_DETAILS WHERE StarsReferenceID='{tc}' AND TranID=3"
    ") leg WHERE leg.rn = {rn}"
)


def leg_step(testcase_id: str, leg: int) -> dict[str, Any]:
    return {
        "step_id": "NEW",
        "title": (
            f"Validate TRACE_DETAILS FixOnBehalfOfCompID / FixOnBehalfOfSubID "
            f"— reversal leg {leg}/2 (TranID=3)"
        ),
        "actions": [
            {
                "print": (
                    f"{OBO_PRINT[:-3]} — reversal leg {leg}/2 (TranID=3)..."
                )
            },
            {
                "type": "select",
                "statement": LEG_SQL.format(tc=testcase_id, rn=leg),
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


def renumber_steps(steps: list[dict]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for i, step in enumerate(steps, start=1):
        old = str(step.get("step_id", i))
        mapping[old] = str(i)
        step["step_id"] = str(i)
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


def is_reversal_obo_step(step: dict) -> bool:
    if str(step.get("step_id")) != "21":
        return False
    title = str(step.get("title") or "")
    return "TranID=3" in title and "FixOnBehalfOfCompID" in title


def patch_file(path: Path) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    tc = str(data.get("testcase_id") or path.stem)
    steps: list[dict] = data.get("steps") or []

    idx = next(
        (i for i, s in enumerate(steps) if is_reversal_obo_step(s)),
        None,
    )
    if idx is None:
        # already split?
        if any(
            "reversal leg 1/2" in str(s.get("title") or "")
            for s in steps
        ):
            print(f"{path.name}: already split")
            return
        print(f"{path.name}: reversal OBO step 21 not found")
        return

    steps[idx : idx + 1] = [leg_step(tc, 1), leg_step(tc, 2)]
    mapping = renumber_steps(steps)
    remap_query_step_ids(data, mapping)
    remap_step_refs_in_text(data, mapping)
    data["steps"] = steps
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"{path.name}: split step 21 into legs 21+22; {len(steps)} steps total")


def main() -> None:
    for p in FILES:
        patch_file(p)


if __name__ == "__main__":
    main()
