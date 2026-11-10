#!/usr/bin/env python3
"""Strip YYYYMMDD- date prefix from tm_execution and related Tag 60 values in tm_Execution JSON."""
import json
import re
from pathlib import Path

TM_DIR = Path(__file__).resolve().parents[1] / "json" / "Business_Fields" / "tm_Execution"

# 20260415-14:30:45 -> 14:30:45 ; 00000000-00:00:00 -> 00:00:00
DATE_TIME_VALUE = re.compile(r"(\d{8})-(\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?)")


def strip_date_prefix(value: str) -> str:
    if not isinstance(value, str):
        return value
    return DATE_TIME_VALUE.sub(r"\2", value)


def patch_strings(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if isinstance(value, str):
                if key in (
                    "tm_execution",
                    "statement",
                    "outbound_fix_tag_requirements",
                    "message",
                    "phase",
                    "notes",
                    "description",
                ) or key == "60":
                    obj[key] = strip_date_prefix(value)
                elif key == "expected_tags" and isinstance(value, dict):
                    for tag, exp in value.items():
                        if isinstance(exp, str):
                            value[tag] = strip_date_prefix(exp)
                else:
                    patch_strings(value)
            else:
                patch_strings(value)
    elif isinstance(obj, list):
        for item in obj:
            patch_strings(item)


def patch_file(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    before = json.dumps(data, ensure_ascii=False)
    patch_strings(data)
    # fix_tag_values nested under trade_context
    after = json.dumps(data, ensure_ascii=False)
    if after == before:
        return False
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def main() -> None:
    files = sorted({p.resolve() for p in TM_DIR.rglob("*.json")})
    n = sum(patch_file(p) for p in files)
    print(f"Patched {n}/{len(files)} files in {TM_DIR}")


if __name__ == "__main__":
    main()
