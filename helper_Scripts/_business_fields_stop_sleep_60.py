"""For every NativeFix stop.sh under Business_Fields:
- sleep immediately before stop.sh -> 60 (insert if missing)
- sleep immediately after stop.sh  -> 60 (if present; replace other values)
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields")
STOP_SNIPPET = "trace_gateway_NativeFix/stop.sh"
TARGET = 60


def is_stop(action: dict) -> bool:
    return STOP_SNIPPET in str(action.get("linux_command") or "")


def is_sleep(action: dict) -> bool:
    return isinstance(action, dict) and action.get("type") == "sleep" and "seconds" in action


def process_file(path: Path) -> tuple[str, int]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        return f"parse-fail:{e}", 0

    changes = 0
    for step in data.get("steps") or []:
        actions = step.get("actions")
        if not isinstance(actions, list):
            continue
        i = 0
        while i < len(actions):
            a = actions[i]
            if not isinstance(a, dict) or not is_stop(a):
                i += 1
                continue

            # Sleep before stop
            if i > 0 and is_sleep(actions[i - 1]):
                if int(actions[i - 1].get("seconds", 0)) != TARGET:
                    actions[i - 1]["seconds"] = TARGET
                    changes += 1
            else:
                actions.insert(i, {"type": "sleep", "seconds": TARGET})
                changes += 1
                i += 1  # stop index shifted

            # Sleep after stop (replace only if present)
            j = i + 1
            if j < len(actions) and is_sleep(actions[j]):
                if int(actions[j].get("seconds", 0)) != TARGET:
                    actions[j]["seconds"] = TARGET
                    changes += 1
            i += 1

    if changes:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return "updated", changes
    return "unchanged", 0


def main() -> None:
    updated = unchanged = parse_fail = 0
    total_changes = 0
    for path in sorted(ROOT.rglob("*.json")):
        # Only touch files that mention the stop path
        text = path.read_text(encoding="utf-8", errors="replace")
        if STOP_SNIPPET not in text:
            continue
        status, n = process_file(path)
        if status.startswith("parse-fail"):
            parse_fail += 1
            print(status, path)
        elif status == "updated":
            updated += 1
            total_changes += n
            print(f"updated(+{n}) {path.relative_to(ROOT)}")
        else:
            unchanged += 1
    print("---")
    print(f"updated={updated} unchanged={unchanged} parse_fail={parse_fail} total_sleep_edits={total_changes}")


if __name__ == "__main__":
    main()
