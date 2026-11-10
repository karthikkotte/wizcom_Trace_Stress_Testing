#!/usr/bin/env python3
"""Fix expected_tags: 13 cannot be 2; if 12 is empty then 13 must be empty."""
import json
import sys
from pathlib import Path

root = Path(r"d:\Wizcom\pythonPrograms\trace_StressTesting\json")


def fix_expected_tags_obj(et: dict) -> int:
    if not isinstance(et, dict):
        return 0
    changed = 0
    twelve = et.get("12")
    thirteen = et.get("13")
    if twelve == "":
        if thirteen != "":
            et["13"] = ""
            changed += 1
    elif thirteen == "2":
        et["13"] = "3"
        changed += 1
    return changed


def walk_fix(obj) -> int:
    n = 0
    if isinstance(obj, dict):
        if "expected_tags" in obj:
            n += fix_expected_tags_obj(obj["expected_tags"])
        for v in obj.values():
            n += walk_fix(v)
    elif isinstance(obj, list):
        for item in obj:
            n += walk_fix(item)
    return n


def main() -> None:
    # Only touch files that might need updates
    candidates = list(root.rglob("*.json"))
    files_changed = 0
    fixes = 0
    errors = []

    for p in candidates:
        try:
            raw = p.read_text(encoding="utf-8")
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            errors.append((str(p.relative_to(root)), str(e)))
            continue
        except OSError as e:
            errors.append((str(p.relative_to(root)), str(e)))
            continue

        n = walk_fix(data)
        if not n:
            continue

        new_raw = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        if new_raw != raw:
            p.write_text(new_raw, encoding="utf-8")
            files_changed += 1
            fixes += n

    print(f"Files updated: {files_changed}")
    print(f"expected_tags fixes applied: {fixes}")
    if errors:
        print(f"Skipped (parse/read errors): {len(errors)}", file=sys.stderr)
        for path, err in errors[:10]:
            print(f"  {path}: {err}", file=sys.stderr)


if __name__ == "__main__":
    main()
