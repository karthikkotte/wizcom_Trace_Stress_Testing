#!/usr/bin/env python3
"""Insert Start Secondary Simulator step after step 3 in all tm_Execution JSON testcases."""
import copy
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TM_DIR = ROOT / "json" / "Business_Fields" / "tm_Execution"
DELTA = 1
INSERT_AFTER_STEP = 3

SIMULATOR_STEP = {
    "step_id": "4",
    "title": "Start Secondary Simulator (SSH 192.168.1.14:22)",
    "actions": [
        {
            "linux_command": "sh /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/simulator/finra_Simulator/start_secondary.sh"
        },
        {"type": "sleep", "seconds": 100},
    ],
}


def already_inserted(steps: list) -> bool:
    if len(steps) < 4:
        return False
    return steps[3].get("title") == SIMULATOR_STEP["title"]


def bump_step_refs(text: str) -> str:
    if not isinstance(text, str) or "step" not in text.lower():
        return text

    def after_steps(m: re.Match[str]) -> str:
        nums = [str(int(n) + DELTA) if int(n) >= 4 else n for n in re.findall(r"\d+", m.group(1))]
        return f"after steps {', '.join(nums)}"

    text = re.sub(r"after steps ([\d, ]+)", after_steps, text, flags=re.IGNORECASE)

    for old in range(24, 3, -1):
        new = old + DELTA
        for pattern, repl in [
            (rf"\bafter step {old}\b", f"after step {new}"),
            (rf"\bAfter step {old}\b", f"After step {new}"),
            (rf"\bfrom step {old}\b", f"from step {new}"),
            (rf"\bStep {old}:", f"Step {new}:"),
        ]:
            text = re.sub(pattern, repl, text)
    return text


def bump_query_step_ids(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == "query_step_id" and isinstance(value, str) and value.isdigit():
                if int(value) >= 4:
                    obj[key] = str(int(value) + DELTA)
            else:
                bump_query_step_ids(value)
    elif isinstance(obj, list):
        for item in obj:
            bump_query_step_ids(item)


def bump_strings(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key in ("description", "message", "print", "phase", "notes"):
                if isinstance(value, str):
                    obj[key] = bump_step_refs(value)
            else:
                bump_strings(value)
    elif isinstance(obj, list):
        for item in obj:
            bump_strings(item)


def patch_file(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    steps = data.get("steps", [])
    if not steps or already_inserted(steps):
        return False

    new_steps = []
    for step in steps:
        step = copy.deepcopy(step)
        sid = int(step["step_id"])
        if sid > INSERT_AFTER_STEP:
            step["step_id"] = str(sid + DELTA)
        new_steps.append(step)
        if sid == INSERT_AFTER_STEP:
            new_steps.append(copy.deepcopy(SIMULATOR_STEP))

    data["steps"] = new_steps
    bump_query_step_ids(data)
    bump_strings(data)

    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def main() -> None:
    files = sorted(TM_DIR.rglob("*.json"))
    patched = sum(patch_file(p) for p in files)
    print(f"Done: {patched}/{len(files)} files patched")


if __name__ == "__main__":
    main()
