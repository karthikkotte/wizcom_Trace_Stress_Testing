"""Set sleep seconds for specific steps across all tm_Execution JSON files."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "tm_Execution"

# step_id -> target sleep seconds
TARGET = {
    "3": 20,
    "4": 20,
    "6": 10,
    "7": 20,
    "8": 20,
    "11": 15,
    "16": 10,
    "21": 25,
}


def apply_file(path: Path) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    changes: list[str] = []
    for step in data.get("steps") or []:
        sid = str(step.get("step_id"))
        if sid not in TARGET:
            continue
        target = TARGET[sid]
        actions = step.get("actions") or []
        sleeps = [a for a in actions if a.get("type") == "sleep"]
        if sleeps:
            for a in sleeps:
                if a.get("seconds") != target:
                    changes.append(f"step {sid}: {a.get('seconds')} -> {target}")
                a["seconds"] = target
        else:
            actions.append({"type": "sleep", "seconds": target})
            step["actions"] = actions
            changes.append(f"step {sid}: added sleep {target}")
    if changes:
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return changes


def main() -> None:
    files = sorted(ROOT.rglob("*.json"))
    total = 0
    for path in files:
        changes = apply_file(path)
        rel = path.relative_to(ROOT)
        if changes:
            total += 1
            print(f"{rel}: {', '.join(changes)}")
        else:
            print(f"{rel}: no change")
    print(f"Done: {total} files updated of {len(files)}")


if __name__ == "__main__":
    main()
