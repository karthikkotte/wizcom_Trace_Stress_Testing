#!/usr/bin/env python3
"""Clean LLM trade_context in tm_Execution JSON: time-only tm_execution, no commission/NoRem text."""
import json
import re
from pathlib import Path

TM_DIR = Path(__file__).resolve().parents[1] / "json" / "Business_Fields" / "tm_Execution"
DATE_PREFIX = re.compile(r"^(\d{8})-(.+)$")

NOTES_CLEAN = (
    "Validate Tag 60 only per Tag60_TransactTime.md. "
    "Python verify_fix_tags already matched Tag 60 on wire."
)

FORMAT_REPLACEMENTS = [
    (
        "CA format YYYYMMDD-HH:MM:SS only — no milliseconds or microseconds (§2.1 NOTE 2).",
        "CA format HH:MM:SS (time only, no date prefix) — no milliseconds or microseconds (§2.1 NOTE 2).",
    ),
    (
        "CA format YYYYMMDD-HH:MM:SS — no fractional seconds.",
        "CA format HH:MM:SS (time only, no date prefix) — no fractional seconds.",
    ),
    (
        "SP format YYYYMMDD-HH:MM:SS per Securitized Products v2.1a §2.1 (no fractional seconds)",
        "SP format HH:MM:SS (time only, no date prefix) per Securitized Products v2.1a §2.1 (no fractional seconds)",
    ),
    (
        "TS format YYYYMMDD-HH:MM:SS.ssssss.mmm per Treasuries v2.1 §2.2",
        "TS format HH:MM:SS.ssssss.mmm (time only, no date prefix) per Treasuries v2.1 §2.2",
    ),
]

OUTBOUND_PHRASE_OLD = "(hyphen between date and time, "
OUTBOUND_PHRASE_NEW = "(time-only "


def strip_date_prefix(value: str) -> str:
    if not isinstance(value, str):
        return value
    m = DATE_PREFIX.match(value)
    return m.group(2) if m else value


def clean_string_value(key: str, value: str) -> str:
    if not isinstance(value, str):
        return value

    if key == "tm_execution":
        return strip_date_prefix(value)

    if key == "notes":
        low = value.lower()
        if "commission" in low or "norem" in low:
            return NOTES_CLEAN
        return value

    if key == "outbound_fix_tag_requirements":
        value = value.replace(OUTBOUND_PHRASE_OLD, OUTBOUND_PHRASE_NEW)
        if "hyphen between date and time" in value:
            value = value.replace("hyphen between date and time, ", "time-only ")
            value = value.replace("hyphen between date and time", "time-only")
        return strip_date_prefixes_in_text(value)

    if key.startswith("reporting_rule_") and "transacttime" in key:
        for old, new in FORMAT_REPLACEMENTS:
            if value == old:
                return new
        return value.replace("YYYYMMDD-HH:MM:SS", "HH:MM:SS (time only)")

    if "commission" in value.lower() or "norem" in value.lower():
        # Drop commission/NoRem mentions from other LLM-facing strings
        value = re.sub(r"(?i)commission\s*/\s*norem[^;.\n]*[;.]?\s*", "", value)
        value = re.sub(r"(?i)\bcommission\b[^;.\n]*[;.]?\s*", "", value)
        value = re.sub(r"(?i)\bnoremuneration\w*\b[^;.\n]*[;.]?\s*", "", value)
        value = re.sub(r"\s{2,}", " ", value).strip()
    return value


def strip_date_prefixes_in_text(text: str) -> str:
    return re.sub(r"(\d{8})-(\d{2}:\d{2})", r"\2", text)


def walk(obj, in_llm: bool = False):
    if isinstance(obj, dict):
        is_llm = in_llm or obj.get("type") == "llm_validate_commission"
        if is_llm and "trade_context" in obj and isinstance(obj["trade_context"], dict):
            tc = obj["trade_context"]
            for k, v in list(tc.items()):
                if isinstance(v, str):
                    tc[k] = clean_string_value(k, v)
                elif k == "fix_tag_values" and isinstance(v, dict):
                    for tag, val in list(v.items()):
                        if tag == "60" and isinstance(val, str):
                            v[tag] = strip_date_prefix(val)
        for k, v in obj.items():
            if k == "expected_tags" and isinstance(v, dict):
                for tag, val in list(v.items()):
                    if tag == "60" and isinstance(val, str):
                        v[tag] = strip_date_prefix(val)
            elif isinstance(v, (dict, list)):
                walk(v, is_llm)
            elif is_llm and isinstance(v, str) and k in ("message", "phase"):
                obj[k] = clean_string_value(k, v)
    elif isinstance(obj, list):
        for item in obj:
            walk(item, in_llm)


def patch_description(desc: str) -> str:
    return desc.replace("YYYYMMDD-HH:MM:SS", "HH:MM:SS (time only)")


def patch_file(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    before = json.dumps(data, ensure_ascii=False)
    walk(data)
    if isinstance(data.get("description"), str):
        data["description"] = patch_description(data["description"])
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
