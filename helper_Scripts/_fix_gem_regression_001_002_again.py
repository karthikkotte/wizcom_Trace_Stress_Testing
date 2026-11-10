"""Repair Gem_Regression_001/002 broken trailing Stop Simulator steps."""
from __future__ import annotations

import json
import re
from pathlib import Path

FOLDER = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM"
)

STOP_SIM_STEP = {
    "step_id": "99",
    "title": "Stop Simulator",
    "actions": [
        {"type": "sleep", "seconds": 60},
        {
            "linux_command": "sh /home/wizcom/apps/jpm/Trace/trace_UAT/latest/for_14/Test/simulator/finra_Simulator/stop_secondary.sh"
        },
        {"type": "sleep", "seconds": 60},
    ],
}


def strip_broken_stop_sim_tail(text: str) -> str:
    """Remove malformed trailing Stop Simulator fragment(s); keep up through last valid step."""
    # Cut from the malformed stop-sim marker if present
    # Patterns seen:
    #   }\n\t {\n      "step_id": "24",\n      "title": "Stop Simulator"
    #   }\n\t\n\t "step_id": "24",\n      "title": "Stop Simulator"
    m = re.search(
        r'\}\s*\n\s*\{?\s*\n?\s*"step_id"\s*:\s*"24"\s*,\s*\n\s*"title"\s*:\s*"Stop Simulator"',
        text,
    )
    if m:
        # keep the closing } of previous step, drop from after that }
        # Actually m starts at } of previous step — keep that }, drop rest until final ]
        head = text[: m.start() + 1]  # include the }
        # find closing of steps array / file
        # append clean ending later
        return head

    # alternate: step already closed with comma missing, orphaned fields
    m2 = re.search(
        r'\n\s*"step_id"\s*:\s*"24"\s*,\s*\n\s*"title"\s*:\s*"Stop Simulator"',
        text,
    )
    if m2:
        # walk back to previous step's closing }
        before = text[: m2.start()]
        # trim trailing whitespace after last }
        before = before.rstrip()
        if not before.endswith("}"):
            raise ValueError("expected previous step to end with }")
        return before

    return text


def repair(path: Path) -> None:
    raw = path.read_text(encoding="utf-8")
    head = strip_broken_stop_sim_tail(raw)

    # Ensure we can close the JSON: head should end with } of last good step
    head = head.rstrip()
    if head.endswith(","):
        head = head[:-1].rstrip()

    # Temporarily close and parse what we have
    candidate = head + "\n  ]\n}\n"
    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as e:
        print(f"{path.name}: cannot parse after strip: {e}")
        lines = candidate.splitlines()
        for i in range(max(0, e.lineno - 8), min(len(lines), e.lineno + 5)):
            mark = ">>" if i + 1 == e.lineno else "  "
            print(f"{mark} {i+1}: {lines[i]}")
        raise

    # Append clean Stop Simulator if not already present as last title
    titles = [s.get("title", "") for s in data["steps"]]
    if not titles or titles[-1] != "Stop Simulator":
        data["steps"].append(json.loads(json.dumps(STOP_SIM_STEP)))

    # Renumber
    for i, step in enumerate(data["steps"], start=1):
        step["step_id"] = str(i)
    data["testcase_id"] = path.stem

    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # verify
    json.loads(path.read_text(encoding="utf-8"))
    print(f"{path.name}: OK steps={len(data['steps'])}")
    for s in data["steps"]:
        t = s.get("title", "").encode("ascii", "replace").decode("ascii")
        print(f"  {s['step_id']:>2}: {t[:75]}")


def main() -> None:
    for name in ("Gem_Regression_001.json", "Gem_Regression_002.json"):
        repair(FOLDER / name)
        print()


if __name__ == "__main__":
    main()
