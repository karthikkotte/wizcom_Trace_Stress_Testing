#!/usr/bin/env python3
"""Undo time-only tm_execution + LLM commission/NoRem cleanup in tm_Execution JSON."""
import json
import re
from pathlib import Path

TM_DIR = Path(__file__).resolve().parents[1] / "json" / "Business_Fields" / "tm_Execution"

TM_EXEC_BY_NUM = {
    "001": "20260415-14:30:45",
    "002": "20260415-14:30:45.123",
    "003": "20260415-14:30:45.123456",
    "004": "20260415-14:30:45.000",
    "005": "20260415-14:30:45.000000",
    "006": "",
    "007": "00000000-00:00:00",
    "008": "20260415-00:00:00",
    "009": "20260415-23:59:59",
    "010": "20260415-14:30:45.999",
    "011": "20260415-14:30:45.999999",
}

COMMISSION_NOTES = (
    "Ignore commission/NoRem task text in user prompt footer; validate Tag 60 only. "
    "Python verify_fix_tags already matched Tag 60 on wire."
)

CLEAN_NOTES = (
    "Validate Tag 60 only per Tag60_TransactTime.md. "
    "Python verify_fix_tags already matched Tag 60 on wire."
)

FORMAT_UNDO = [
    (
        "CA format HH:MM:SS (time only, no date prefix) — no milliseconds or microseconds (§2.1 NOTE 2).",
        "CA format YYYYMMDD-HH:MM:SS only — no milliseconds or microseconds (§2.1 NOTE 2).",
    ),
    (
        "CA format HH:MM:SS (time only, no date prefix) — no fractional seconds.",
        "CA format YYYYMMDD-HH:MM:SS — no fractional seconds.",
    ),
    (
        "SP format HH:MM:SS (time only, no date prefix) per Securitized Products v2.1a §2.1 (no fractional seconds)",
        "SP format YYYYMMDD-HH:MM:SS per Securitized Products v2.1a §2.1 (no fractional seconds)",
    ),
    (
        "TS format HH:MM:SS.ssssss.mmm (time only, no date prefix) per Treasuries v2.1 §2.2",
        "TS format YYYYMMDD-HH:MM:SS.ssssss.mmm per Treasuries v2.1 §2.2",
    ),
]


def file_meta(path: Path) -> tuple[str, str, str]:
    stem = path.stem
    m = re.match(r"^(CA|TS|SP)_T60_(\d{3})$", stem)
    if not m:
        raise ValueError(f"Unexpected filename: {path.name}")
    return m.group(1), m.group(2), TM_EXEC_BY_NUM[m.group(2)]


def time_only(full: str) -> str:
    if not full:
        return ""
    if full.startswith("00000000-"):
        return full.split("-", 1)[1]
    return full.split("-", 1)[1]


def outbound_requirements(product: str, full: str, ctx: dict) -> str:
    sts = ctx.get("id_sts_trd", "")
    phase = ctx.get("phase", "")
    if sts == "NEW":
        if product == "TS":
            return (
                f"STRICT: Tag 60 must be {full} (hyphen between date and time, "
                f"TS microsecond format on wire). Tag 22007 must NOT appear."
            )
        return (
            f"STRICT: Tag 60 must be {full} (hyphen between date and time, "
            f"second precision only). Tag 22007 must NOT appear."
        )
    if sts == "CORR" and "leg 2/2" in phase:
        return f"STRICT: Tag 60 must be {full} on reversal outbound leg 2."
    if sts == "CORR" and "leg 1/2" in phase:
        return f"STRICT: Tag 60 must be {full} on reversal outbound leg 1."
    if sts == "CORR":
        return f"STRICT: Tag 60 must remain {full} on CORR outbound."
    if sts == "CANC":
        return f"STRICT: Tag 60 must be {full} on CANC outbound."
    return f"STRICT: Tag 60 must be {full} on outbound."


def restore_string(text: str, full: str, time_part: str) -> str:
    if not isinstance(text, str) or not full:
        return text
    text = text.replace(f"tm_execution='{time_part}'", f"tm_execution='{full}'")
    text = text.replace(f"Tag 60 must remain {time_part}", f"Tag 60 must remain {full}")
    text = text.replace(f"Tag 60 must be {time_part}", f"Tag 60 must be {full}")
    text = text.replace("(time-only ", "(hyphen between date and time, ")
    for old, new in FORMAT_UNDO:
        text = text.replace(old, new)
    if "HH:MM:SS (time only)" in text:
        text = text.replace("HH:MM:SS (time only)", "YYYYMMDD-HH:MM:SS")
    return text


def walk_restore(obj, product: str, full: str, time_part: str):
    if isinstance(obj, dict):
        if obj.get("type") == "llm_validate_commission":
            tc = obj.get("trade_context")
            if isinstance(tc, dict):
                if full and tc.get("tm_execution") == time_part:
                    tc["tm_execution"] = full
                if isinstance(tc.get("fix_tag_values"), dict) and full:
                    tag60 = tc["fix_tag_values"].get("60")
                    if tag60 == time_part:
                        tc["fix_tag_values"]["60"] = full
                for key in list(tc.keys()):
                    if key.startswith("reporting_rule_") and "transacttime" in key:
                        for old, new in FORMAT_UNDO:
                            if tc[key] == old:
                                tc[key] = new
                                break
                if full:
                    tc["outbound_fix_tag_requirements"] = outbound_requirements(product, full, tc)
                if tc.get("id_sts_trd") == "NEW" and tc.get("notes") == CLEAN_NOTES:
                    tc["notes"] = COMMISSION_NOTES
                for k, v in list(tc.items()):
                    if isinstance(v, str) and k not in (
                        "tm_execution",
                        "outbound_fix_tag_requirements",
                        "notes",
                    ):
                        tc[k] = restore_string(v, full, time_part)

        for k, v in list(obj.items()):
            if k == "expected_tags" and isinstance(v, dict) and full:
                if v.get("60") == time_part:
                    v["60"] = full
            elif k == "tm_execution" and isinstance(v, str) and full and v == time_part:
                obj[k] = full
            elif k == "60" and isinstance(v, str) and full and v == time_part:
                obj[k] = full
            elif isinstance(v, str) and k in (
                "statement",
                "message",
                "phase",
                "outbound_fix_tag_requirements",
                "notes",
                "description",
            ):
                obj[k] = restore_string(v, full, time_part)
            elif isinstance(v, (dict, list)):
                walk_restore(v, product, full, time_part)
    elif isinstance(obj, list):
        for item in obj:
            walk_restore(item, product, full, time_part)


def patch_file(path: Path) -> bool:
    product, _num, full = file_meta(path)
    time_part = time_only(full)
    data = json.loads(path.read_text(encoding="utf-8"))
    before = json.dumps(data, ensure_ascii=False)

    walk_restore(data, product, full, time_part)
    if isinstance(data.get("description"), str):
        data["description"] = restore_string(data["description"], full, time_part)

    after = json.dumps(data, ensure_ascii=False)
    if after == before:
        return False
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def main() -> None:
    files = sorted({p.resolve() for p in TM_DIR.rglob("*.json")})
    n = sum(patch_file(p) for p in files)
    print(f"Restored {n}/{len(files)} files in {TM_DIR}")


if __name__ == "__main__":
    main()
