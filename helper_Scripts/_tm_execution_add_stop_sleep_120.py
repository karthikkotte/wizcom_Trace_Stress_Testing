"""Insert sleep 120 before stop.sh in Stop trace_gateway step — tm_Execution only."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\tm_Execution")
TITLE = "Stop trace_gateway and archive logs (StarsID suffix)"
STOP_SNIPPET = "trace_gateway_NativeFix/stop.sh"
SLEEP120 = {"type": "sleep", "seconds": 120}


def already_has_leading_120(actions: list) -> bool:
    if not actions:
        return False
    a0 = actions[0]
    return (
        isinstance(a0, dict)
        and a0.get("type") == "sleep"
        and int(a0.get("seconds", 0)) == 120
    )


def is_stop_cmd(action: dict) -> bool:
    return STOP_SNIPPET in str(action.get("linux_command") or "")


def process(path: Path) -> str:
    data = json.loads(path.read_text(encoding="utf-8"))
    changed = False
    for step in data.get("steps") or []:
        if step.get("title") != TITLE:
            continue
        actions = step.get("actions")
        if not isinstance(actions, list):
            return "skip-no-actions"
        # Find stop.sh action index
        stop_idx = next((i for i, a in enumerate(actions) if isinstance(a, dict) and is_stop_cmd(a)), None)
        if stop_idx is None:
            return "skip-no-stop"
        if already_has_leading_120(actions) and stop_idx == 1:
            return "already"
        # If sleep 120 already immediately before stop, skip
        if stop_idx > 0:
            prev = actions[stop_idx - 1]
            if (
                isinstance(prev, dict)
                and prev.get("type") == "sleep"
                and int(prev.get("seconds", 0)) == 120
            ):
                return "already"
        actions.insert(stop_idx, dict(SLEEP120))
        changed = True
        break
    if not changed:
        return "no-matching-step"
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return "updated"


def main() -> None:
    counts = {"updated": 0, "already": 0, "no-matching-step": 0, "skip-no-actions": 0, "skip-no-stop": 0}
    for path in sorted(ROOT.rglob("*.json")):
        status = process(path)
        counts[status] = counts.get(status, 0) + 1
        print(f"{status:18s} {path.relative_to(ROOT)}")
    print("---")
    print(counts)


if __name__ == "__main__":
    main()
