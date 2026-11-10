#!/usr/bin/env python3
"""Rename llm_validate_commission -> llm_validate_transacttime in tm_Execution JSON."""
import json
import re
from pathlib import Path

TM_DIR = Path(__file__).resolve().parents[1] / "json" / "Business_Fields" / "tm_Execution"

NOTES_NEW = (
    "Validate FIX Tag 60 TransactTime (Execution Time) per Tag60_TransactTime.md. "
    "Python verify_fix_tags already matched Tag 60 on wire."
)

OLD_NEW_NOTES = (
    "Ignore commission/NoRem task text in user prompt footer; validate Tag 60 only. "
    "Python verify_fix_tags already matched Tag 60 on wire."
)

CLEAN_NOTES = (
    "Validate Tag 60 only per Tag60_TransactTime.md. "
    "Python verify_fix_tags already matched Tag 60 on wire."
)


def clean_notes(text: str, id_sts_trd: str) -> str:
    if not isinstance(text, str):
        return text
    low = text.lower()
    if "commission" in low or "norem" in low:
        if id_sts_trd == "NEW":
            return NOTES_NEW
        return re.sub(r"(?i)commission\s*/\s*norem[^.]*\.\s*", "", text).strip() or text
    if text == OLD_NEW_NOTES or text == CLEAN_NOTES:
        return NOTES_NEW if id_sts_trd == "NEW" else text.replace(CLEAN_NOTES, "").strip() or text
    return text


def enhance_llm_action(action: dict) -> bool:
    if action.get("type") != "llm_validate_commission":
        return False
    action["type"] = "llm_validate_transacttime"
    action["validation_focus"] = "tag60_transacttime"
    if not action.get("spec_path"):
        action["spec_path"] = "md_Files_LLM/Tag60_TransactTime.md"
    tc = action.get("trade_context")
    if isinstance(tc, dict):
        sts = tc.get("id_sts_trd", "")
        notes = tc.get("notes")
        if notes is not None:
            tc["notes"] = clean_notes(notes, sts)
        scope = tc.get("validation_scope", "")
        if isinstance(scope, str) and "commission" in scope.lower():
            tc["validation_scope"] = re.sub(
                r"(?i)commission[^.]*\.?\s*", "", scope
            ).strip()
    return True


def walk(obj) -> int:
    n = 0
    if isinstance(obj, dict):
        if enhance_llm_action(obj):
            n += 1
        for v in obj.values():
            n += walk(v)
    elif isinstance(obj, list):
        for item in obj:
            n += walk(item)
    return n


def patch_file(path: Path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    count = walk(data)
    if count:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return count


def main() -> None:
    files = sorted({p.resolve() for p in TM_DIR.rglob("*.json")})
    total = sum(patch_file(p) for p in files)
    print(f"Enhanced {total} LLM actions in {len(files)} files under {TM_DIR}")


if __name__ == "__main__":
    main()
