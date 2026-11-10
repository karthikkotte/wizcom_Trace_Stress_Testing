#!/usr/bin/env python3
"""Replace step 10 gateway verify with trace-service CORR verify (like step 7, id_ver_fo=2)."""
import copy
import json
import re
import sys
from pathlib import Path

root = Path(r"d:\Wizcom\pythonPrograms\trace_StressTesting\json")
OLD_STEP10_TITLE = "Python log verification after step 8"

STEP10_TITLE = "Python log verification after Trigger CORR NULL (id_ver_fo=2)"


def find_step(steps: list, step_id: str):
    for s in steps:
        if str(s.get("step_id")) == step_id:
            return s
    return None


def verify_action(step: dict):
    if not step:
        return None
    for a in step.get("actions") or []:
        if a.get("type") == "verify_fix_tags":
            return a
    return None


def print_action(step7: dict):
    for a in (step7 or {}).get("actions") or []:
        if a.get("type") == "print":
            return copy.deepcopy(a)
    return {
        "type": "print",
        "message": "Python log check: capture tag 80 and 32 sent to FINRA",
    }


def buyer_commission_from_step9(step9: dict) -> str | None:
    if not step9:
        return None
    for a in step9.get("actions") or []:
        stmt = a.get("statement") or ""
        m = re.search(r"buyer_commission\s*=\s*([0-9.]+)", stmt, re.I)
        if m:
            return m.group(1)
    return None


def process_file(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    steps = data.get("steps")
    if not isinstance(steps, list):
        return False

    step10 = find_step(steps, "10")
    if not step10 or step10.get("title") != OLD_STEP10_TITLE:
        return False

    step7 = find_step(steps, "7")
    step9 = find_step(steps, "9")
    v7 = verify_action(step7)
    if not v7 or v7.get("search_text") != "FIXTransformation:192":
        return False

    testcase_id = data.get("testcase_id") or path.stem
    stars_id = v7.get("stars_reference_id") or testcase_id
    bc = buyer_commission_from_step9(step9)

    new_verify = copy.deepcopy(v7)
    new_verify["id_ver_fo"] = "2"
    new_verify["use_fix_trade_report_id"] = True
    new_verify["stars_reference_id"] = stars_id
    if isinstance(new_verify.get("expected_tags"), dict) and bc is not None:
        new_verify["expected_tags"] = copy.deepcopy(new_verify["expected_tags"])
        new_verify["expected_tags"]["12"] = bc
        if new_verify["expected_tags"].get("13") == "2":
            new_verify["expected_tags"]["13"] = "3"

    new_step10 = {
        "step_id": "10",
        "title": STEP10_TITLE,
        "actions": [print_action(step7), new_verify],
    }

    for i, s in enumerate(steps):
        if str(s.get("step_id")) == "10":
            steps[i] = new_step10
            break

    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def main() -> None:
    changed = 0
    skipped_no_step7 = []
    for p in root.rglob("*.json"):
        try:
            if process_file(p):
                changed += 1
        except json.JSONDecodeError as e:
            print(f"parse error {p}: {e}", file=sys.stderr)
        except OSError as e:
            print(f"read error {p}: {e}", file=sys.stderr)

    print(f"Files updated: {changed}")
    if skipped_no_step7:
        print(f"Skipped (no FIXTransformation step 7): {len(skipped_no_step7)}")


if __name__ == "__main__":
    main()
