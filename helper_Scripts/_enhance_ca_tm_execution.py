#!/usr/bin/env python3
"""Audit and enhance CA tm_Execution JSON files with standard gateway/simulator steps."""
import copy
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CA_DIR = ROOT / "json" / "Business_Fields" / "tm_Execution" / "CA"

GATEWAY_STEP_1 = {
    "step_id": "1",
    "title": "Stop trace_gateway and clear current logs",
    "actions": [
        {"linux_command": "sh /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/stop.sh"},
        {"type": "sleep", "seconds": 20},
        {
            "linux_command": "cd /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/logs && rm -f trace-gateway.log trace-service.log"
        },
    ],
}

GATEWAY_STEP_2 = {
    "step_id": "2",
    "title": "Cleanup existing gateway and FIX session logs",
    "actions": [
        {
            "linux_command": "cd /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/logs && rm -f trace-gateway.log* trace-service.log*"
        },
        {
            "linux_command": "cd /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/logs/fix/logs && rm -f *"
        },
        {
            "linux_command": "cd /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/logs/fix/sessioninfo && rm -f *"
        },
    ],
}

START_GATEWAY_STEP = {
    "step_id": "3",
    "title": "Start trace_gateway (SSH 192.168.1.14:22)",
    "actions": [
        {"linux_command": "sh /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/start.sh"},
        {"type": "sleep", "seconds": 100},
    ],
}

START_SECONDARY_STEP = {
    "step_id": "4",
    "title": "Start Secondary Simulator (SSH 192.168.1.14:22)",
    "actions": [
        {
            "linux_command": "sh /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/simulator/finra_Simulator/start_secondary.sh"
        },
        {"type": "sleep", "seconds": 100},
    ],
}

PREFIX_STEPS = [GATEWAY_STEP_1, GATEWAY_STEP_2, START_GATEWAY_STEP, START_SECONDARY_STEP]
PREFIX_COUNT = len(PREFIX_STEPS)
EXPECTED_TOTAL = 26
LLM_STEPS = "10, 15, 20, 24"


def stop_gateway_step(testcase_id: str) -> dict:
    return {
        "step_id": "25",
        "title": "Stop trace_gateway and archive logs (StarsID suffix)",
        "actions": [
            {"linux_command": "sh /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/stop.sh"},
            {"type": "sleep", "seconds": 40},
            {
                "linux_command": (
                    "cd /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/trace_gateway_NativeFix/logs "
                    f"&& mv trace-gateway.log trace-gateway.log_{testcase_id} "
                    f"&& mv trace-service.log trace-service.log_{testcase_id}"
                )
            },
        ],
    }


def stop_secondary_step() -> dict:
    return {
        "step_id": "26",
        "title": "Stop Secondary Simulator",
        "actions": [
            {
                "linux_command": "sh /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/simulator/finra_Simulator/stop_secondary.sh"
            },
            {"type": "sleep", "seconds": 40},
        ],
    }


def is_prefix_step(step: dict) -> bool:
    title = step.get("title", "")
    return title in {s["title"] for s in PREFIX_STEPS}


def is_suffix_step(step: dict) -> bool:
    title = step.get("title", "")
    return title in {
        "Stop trace_gateway and archive logs (StarsID suffix)",
        "Stop Secondary Simulator",
    }


def extract_core_steps(steps: list) -> list:
    core = [s for s in steps if not is_prefix_step(s) and not is_suffix_step(s)]
    return core


def renumber_core_steps(core: list, start_id: int = 5) -> list:
    out = []
    for i, step in enumerate(core):
        step = copy.deepcopy(step)
        step["step_id"] = str(start_id + i)
        out.append(step)
    return out


def bump_step_refs(text: str, delta: int) -> str:
    if not isinstance(text, str) or delta == 0 or "step" not in text.lower():
        return text

    def after_steps(m: re.Match[str]) -> str:
        nums = [str(int(n) + delta) if int(n) >= 5 else n for n in re.findall(r"\d+", m.group(1))]
        return f"after steps {', '.join(nums)}"

    text = re.sub(r"after steps ([\d, ]+)", after_steps, text, flags=re.IGNORECASE)
    for old in range(24, 4, -1):
        new = old + delta
        for pattern, repl in [
            (rf"\bafter step {old}\b", f"after step {new}"),
            (rf"\bAfter step {old}\b", f"After step {new}"),
            (rf"\bfrom step {old}\b", f"from step {new}"),
            (rf"\bStep {old}:", f"Step {new}:"),
        ]:
            text = re.sub(pattern, repl, text)
    return text


def bump_query_step_ids(obj, delta: int, min_step: int = 5):
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key == "query_step_id" and isinstance(value, str) and value.isdigit():
                if int(value) >= min_step:
                    obj[key] = str(int(value) + delta)
            else:
                bump_query_step_ids(value, delta, min_step)
    elif isinstance(obj, list):
        for item in obj:
            bump_query_step_ids(item, delta, min_step)


def fix_ca_sql(text: str) -> str:
    text = text.replace(
        "DELETE FROM trace_trades WHERE stars_trade_id=",
        "DELETE FROM trace_trades_athena WHERE stars_trade_id=",
    )
    return text


def fix_description(desc: str) -> str:
    return re.sub(
        r"DeepSeek validates after steps [\d, ]+",
        f"DeepSeek validates after steps {LLM_STEPS}",
        desc,
    )


def enhance_file(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    testcase_id = data.get("testcase_id", path.stem)
    steps = data.get("steps", [])
    core = extract_core_steps(steps)

    # Determine if core steps need renumbering (start at 5)
    needs_renumber = True
    if core:
        first_id = int(core[0].get("step_id", "0"))
        needs_renumber = first_id != 5

    delta = 0
    if needs_renumber and core:
        first_id = int(core[0]["step_id"])
        delta = 5 - first_id

    if delta:
        core = renumber_core_steps(core, start_id=5)
        bump_query_step_ids(data, delta)
        for key in ("description",):
            if key in data and isinstance(data[key], str):
                data[key] = bump_step_refs(data[key], delta)

        def walk_strings(obj):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    if k in ("message", "print", "phase", "notes") and isinstance(v, str):
                        obj[k] = bump_step_refs(v, delta)
                    else:
                        walk_strings(v)
            elif isinstance(obj, list):
                for item in obj:
                    walk_strings(item)

        walk_strings(data)

    new_steps = [copy.deepcopy(s) for s in PREFIX_STEPS]
    new_steps.extend(core)
    new_steps.append(copy.deepcopy(stop_gateway_step(testcase_id)))
    new_steps.append(copy.deepcopy(stop_secondary_step()))

    # Normalize prefix/suffix step content
    for i, template in enumerate(PREFIX_STEPS):
        new_steps[i] = copy.deepcopy(template)
    new_steps[-2] = copy.deepcopy(stop_gateway_step(testcase_id))
    new_steps[-1] = copy.deepcopy(stop_secondary_step())

    data["steps"] = new_steps
    if "description" in data:
        data["description"] = fix_description(data["description"])

    raw2 = json.dumps(data, ensure_ascii=False)
    raw2 = fix_ca_sql(raw2)
    if "trace_trades_athena SET" in raw2:
        raw2 = re.sub(
            r"(UPDATE trace_trades_athena SET[^\"]+) WHERE stars_trade_id=",
            lambda m: (
                m.group(1) + ", is_ecn='Y' WHERE stars_trade_id="
                if "is_ecn=" not in m.group(1)
                else m.group(0)
            ),
            raw2,
        )
    data = json.loads(raw2)

    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True


def main() -> None:
    files = sorted({p.resolve() for p in CA_DIR.glob("CA_T60_*.json")})
    for path in files:
        enhance_file(path)
        print(f"Enhanced {path.name}")
    print(f"Done: {len(files)} CA files")


if __name__ == "__main__":
    main()
