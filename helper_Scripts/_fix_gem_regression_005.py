"""Fix Gem_Regression_005: renumber duplicate step_ids; label 2nd CORR block."""
from __future__ import annotations

import json
from pathlib import Path

p = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM\Gem_Regression_005.json"
)
data = json.loads(p.read_text(encoding="utf-8"))
steps = data["steps"]

corr_insert_idxs = [
    i
    for i, s in enumerate(steps)
    if (s.get("title") or "").startswith("Insert CORR Trade")
]
if len(corr_insert_idxs) >= 2:
    i2 = corr_insert_idxs[1]
    titles_2nd = [
        "Insert CORR Trade (2nd Modify)",
        "Trigger CORR Processing (2nd)",
        "Validate CORR → RT (2nd)",
        "Validate TRACE_DETAILS After CORR (2nd)",
    ]
    for off, title in enumerate(titles_2nd):
        if i2 + off < len(steps):
            steps[i2 + off]["title"] = title

for i, s in enumerate(steps, start=1):
    s["step_id"] = str(i)

data["testcase_id"] = "Gem_Regression_005"
p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

data2 = json.loads(p.read_text(encoding="utf-8"))
ids = [s["step_id"] for s in data2["steps"]]
print("steps", len(ids), "sequential", ids == [str(i) for i in range(1, len(ids) + 1)])
for s in data2["steps"]:
    t = (s.get("title") or "").encode("ascii", "replace").decode("ascii")
    print(f"  {s['step_id']:>2}: {t[:75]}")
