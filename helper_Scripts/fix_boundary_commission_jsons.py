import json
import re
from pathlib import Path


TARGET_DIR = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Comission_Norem\Boundary_Values"
    r"\Boundary Cases - ClientID - FUSION-20260505T064916Z-3-001"
    r"\Boundary Cases - ClientID - FUSION"
)

# step_id -> (id_sts_trd, id_ver_fo)
STEP_INSERT_FIX = {
    "6": ("NEW", 1),
    "10": ("NEW", 1),
    "15": ("NEW", 1),
    "19": ("NEW", 1),
}


def fix_insert_statement(stmt: str, testcase_id: str, new_sts: str, new_ver: int) -> tuple[str, bool]:
    """
    Fix just the (stars_trade_id, id_sts_trd, id_ver_fo) triple inside VALUES(...)
    for our known pattern:  ... '{testcase_id}','<sts>',<ver>, ...
    """
    if "INSERT INTO trace_trades_athena" not in stmt:
        return stmt, False

    # Make sure we're only touching the intended "tuple-style" VALUES with our testcase_id
    # Example fragment: ,'Boun_Agcy_001_NEW_1','NEW',1,
    pattern = re.compile(
        rf"('{re.escape(testcase_id)}'\s*,\s*')(?P<sts>[^']*)('\s*,\s*)(?P<ver>\d+)(\s*,)",
        re.IGNORECASE,
    )

    def _repl(m: re.Match) -> str:
        return f"{m.group(1)}{new_sts}{m.group(3)}{new_ver}{m.group(5)}"

    new_stmt, n = pattern.subn(_repl, stmt, count=1)
    return new_stmt, n > 0


def main() -> int:
    if not TARGET_DIR.exists():
        raise SystemExit(f"Target directory not found: {TARGET_DIR}")

    json_files = sorted(TARGET_DIR.glob("*.json"))
    if not json_files:
        raise SystemExit(f"No JSON files found in {TARGET_DIR}")

    changed_files = 0
    total_fixes = 0

    for path in json_files:
        data = json.loads(path.read_text(encoding="utf-8"))
        testcase_id = data.get("testcase_id")
        if not testcase_id:
            continue

        changed = False
        steps = data.get("steps", [])
        for step in steps:
            step_id = str(step.get("step_id", "")).strip()
            if step_id not in STEP_INSERT_FIX:
                continue

            new_sts, new_ver = STEP_INSERT_FIX[step_id]
            for action in step.get("actions", []):
                if str(action.get("type", "")).lower() != "sql":
                    continue
                stmt = action.get("statement")
                if not isinstance(stmt, str):
                    continue
                fixed_stmt, did_fix = fix_insert_statement(stmt, testcase_id, new_sts, new_ver)
                if did_fix:
                    action["statement"] = fixed_stmt
                    changed = True
                    total_fixes += 1

        if changed:
            path.write_text(json.dumps(data, indent=2), encoding="utf-8")
            changed_files += 1

    print(f"Changed files: {changed_files}/{len(json_files)}")
    print(f"Total INSERT fixes applied: {total_fixes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

