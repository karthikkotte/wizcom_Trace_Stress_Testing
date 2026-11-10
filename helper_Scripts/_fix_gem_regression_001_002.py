"""Fix Gem_Regression_001/002: remove duplicate steps key, renumber step_ids."""
from __future__ import annotations

import json
import re
from pathlib import Path

FOLDER = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM"
)


def repair(path: Path) -> None:
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    out: list[str] = []
    steps_keys_seen = 0
    removed = 0
    for line in lines:
        if re.match(r'^\s*"steps"\s*:\s*\[\s*$', line):
            steps_keys_seen += 1
            if steps_keys_seen > 1:
                removed += 1
                continue  # drop duplicate "steps": [
        out.append(line)

    fixed = "".join(out)
    print(f"{path.name}: removed duplicate steps keys={removed}")

    try:
        data = json.loads(fixed)
    except json.JSONDecodeError as e:
        print(f"{path.name}: still invalid: {e}")
        flines = fixed.splitlines()
        ln = e.lineno
        for i in range(max(0, ln - 6), min(len(flines), ln + 6)):
            mark = ">>" if i + 1 == ln else "  "
            print(f"{mark} {i+1}: {flines[i]}")
        raise

    for i, step in enumerate(data["steps"], start=1):
        step["step_id"] = str(i)
    data["testcase_id"] = path.stem

    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"{path.name}: OK steps={len(data['steps'])} testcase_id={data['testcase_id']}")
    for s in data["steps"]:
        title = s.get("title", "").encode("ascii", "replace").decode("ascii")
        print(f"  {s['step_id']}: {title[:70]}")


def main() -> None:
    for name in ("Gem_Regression_001.json", "Gem_Regression_002.json"):
        repair(FOLDER / name)
        print()


if __name__ == "__main__":
    main()
