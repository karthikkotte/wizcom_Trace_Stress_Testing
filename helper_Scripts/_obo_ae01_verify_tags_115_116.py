"""Replace Tag 60 verify_fix_tags with Tags 115/116 in AE-01 OnBehalfOf JSONs."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "OnBehalfOf"
FILES = [
    ROOT / "CA" / "CA_AE-01.json",
    ROOT / "SP" / "SP_AE-01.json",
    ROOT / "TS" / "TS_AE-01.json",
]
TAG60_KEYS = (
    "tag60_only",
    "tag60_et_to_utc",
    "tag60_product",
    "trade_date",
    "tm_execution",
)
PRINT_REPLACEMENTS = (
    ("tag 60 sent to FINRA", "tags 115/116 (OnBehalfOf) sent to FINRA"),
    ("Tag 60 on CORR outbound to FINRA", "Tags 115/116 on CORR outbound to FINRA"),
    ("verify Tag 60 on reversal leg", "verify Tags 115/116 on reversal leg"),
    ("Tag 60 on CANC outbound to FINRA", "Tags 115/116 on CANC outbound to FINRA"),
)


def patch_verify_action(action: dict) -> bool:
    if action.get("type") != "verify_fix_tags":
        return False
    if action.get("tags") == ["115", "116"]:
        return False
    action["tags"] = ["115", "116"]
    action["expected_tags"] = {"115": "ABCD", "116": "12345678"}
    for key in TAG60_KEYS:
        action.pop(key, None)
    return True


def patch_print(action: dict) -> bool:
    msg = action.get("message") or action.get("print")
    if not isinstance(msg, str):
        return False
    new = msg
    for old, repl in PRINT_REPLACEMENTS:
        new = new.replace(old, repl)
    if new == msg:
        return False
    if "message" in action:
        action["message"] = new
    else:
        action["print"] = new
    return True


def main() -> None:
    for p in FILES:
        data = json.loads(p.read_text(encoding="utf-8"))
        verify_n = print_n = 0
        for step in data.get("steps") or []:
            for action in step.get("actions") or []:
                if patch_verify_action(action):
                    verify_n += 1
                if patch_print(action):
                    print_n += 1
        p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"{p.name}: {verify_n} verify_fix_tags, {print_n} print messages")


if __name__ == "__main__":
    main()
