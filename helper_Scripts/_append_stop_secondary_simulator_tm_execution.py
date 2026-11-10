#!/usr/bin/env python3
"""Append Stop Secondary Simulator step (26) to all tm_Execution JSON testcases."""
import copy
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TM_DIR = ROOT / "json" / "Business_Fields" / "tm_Execution"

STOP_SECONDARY_TITLE = "Stop Secondary Simulator"


def stop_secondary_step() -> dict:
    return {
        "step_id": "26",
        "title": STOP_SECONDARY_TITLE,
        "actions": [
            {
                "linux_command": "sh /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/simulator/finra_Simulator/stop_secondary.sh"
            },
            {"type": "sleep", "seconds": 40},
        ],
    }


def already_appended(steps: list) -> bool:
    return bool(steps) and steps[-1].get("title", "").strip() == STOP_SECONDARY_TITLE


def patch_file(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    steps = data.get("steps", [])
    if not steps or already_appended(steps):
        return False

    steps.append(copy.deepcopy(stop_secondary_step()))
    data["steps"] = steps

    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def main() -> None:
    files = sorted(TM_DIR.rglob("*.json"))
    patched = sum(patch_file(p) for p in files)
    print(f"Done: {patched}/{len(files)} files patched")


if __name__ == "__main__":
    main()
