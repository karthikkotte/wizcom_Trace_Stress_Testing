"""Remove the 'rm -f trace-gateway.log* trace-service.log*' action from tm_Execution JSONs."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "tm_Execution"

TARGET = (
    "cd /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/"
    "trace_gateway_NativeFix/logs && rm -f trace-gateway.log* trace-service.log*"
)


def apply_file(path: Path) -> int:
    data = json.loads(path.read_text(encoding="utf-8"))
    removed = 0
    for step in data.get("steps") or []:
        actions = step.get("actions") or []
        kept = [a for a in actions if a.get("linux_command") != TARGET]
        removed += len(actions) - len(kept)
        step["actions"] = kept
    if removed:
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return removed


def main() -> None:
    files = sorted(ROOT.rglob("*.json"))
    total = 0
    for path in files:
        n = apply_file(path)
        rel = path.relative_to(ROOT)
        if n:
            total += 1
            print(f"{rel}: removed {n} action(s)")
        else:
            print(f"{rel}: no match")
    print(f"Done: {total} files updated of {len(files)}")


if __name__ == "__main__":
    main()
