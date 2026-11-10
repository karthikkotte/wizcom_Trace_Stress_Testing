"""Renumber and validate Gem_Regression_013.json."""
import json
from collections import Counter
from pathlib import Path

p = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM\Gem_Regression_013.json"
)
data = json.loads(p.read_text(encoding="utf-8"))
for i, s in enumerate(data["steps"], 1):
    s["step_id"] = str(i)
data["testcase_id"] = "Gem_Regression_013"
p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

data = json.loads(p.read_text(encoding="utf-8"))
ids = [s["step_id"] for s in data["steps"]]
print("OK steps", len(ids), "sequential", ids == [str(i) for i in range(1, len(ids) + 1)])
print("dupes", [i for i, c in Counter(ids).items() if c > 1] or None)
for s in data["steps"]:
    t = (s.get("title") or "").encode("ascii", "replace").decode("ascii")
    exps = [
        f"{a.get('column')}={a.get('expected')}"
        for a in s.get("actions") or []
        if a.get("type") == "assert"
    ]
    extra = f"  [{', '.join(exps)}]" if exps else ""
    print(f"  {s['step_id']:>2}: {t[:65]}{extra}")
