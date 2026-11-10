"""Add FixOnBehalfOfCompID/SubID asserts to step 8 in AE-01 OnBehalfOf JSONs."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "OnBehalfOf"
FILES = [
    ("CA", ROOT / "CA" / "CA_AE-01.json"),
    ("SP", ROOT / "SP" / "SP_AE-01.json"),
    ("TS", ROOT / "TS" / "TS_AE-01.json"),
]
OBO_SELECT = """SELECT TOP 1 FixOnBehalfOfCompID, FixOnBehalfOfSubID FROM TRACE_DETAILS WHERE StarsReferenceID='{tc}' AND TranID=1 ORDER BY PreparationDateTime DESC"""
OBO_ACTIONS = [
    {
        "print": "\n\nStep 8: Validating TRACE_DETAILS FixOnBehalfOfCompID / FixOnBehalfOfSubID..."
    },
    {
        "type": "select",
        "statement": None,  # filled per file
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
]


def main() -> None:
    for _market, p in FILES:
        data = json.loads(p.read_text(encoding="utf-8"))
        tc = data.get("testcase_id") or p.stem
        changed = False
        for step in data.get("steps") or []:
            if str(step.get("step_id")) != "8":
                continue
            actions = step.get("actions") or []
            if any(
                a.get("type") == "assert" and a.get("column") == "FixOnBehalfOfCompID"
                for a in actions
            ):
                print(f"{p.name}: already patched")
                break
            insert_at = None
            for i, a in enumerate(actions):
                if a.get("type") == "assert" and a.get("column") == "trace_status":
                    insert_at = i + 1
                    break
            if insert_at is None:
                print(f"{p.name}: trace_status assert not found")
                break
            block = json.loads(json.dumps(OBO_ACTIONS))
            block[1]["statement"] = OBO_SELECT.format(tc=tc)
            for j, item in enumerate(block):
                actions.insert(insert_at + j, item)
            changed = True
            break
        if not changed:
            print(f"{p.name}: step 8 not updated")
            continue
        p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"{p.name}: step 8 OBO asserts added")


if __name__ == "__main__":
    main()
