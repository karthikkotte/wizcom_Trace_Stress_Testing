import json
import re
from collections import Counter
from pathlib import Path

p = Path(r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM\Gem_Regression_006.json")
errors = []

try:
    data = json.loads(p.read_text(encoding="utf-8"))
except Exception as e:
    print("FAIL: JSON parse:", e)
    raise SystemExit(1)

print("OK: valid JSON")
tid = data.get("testcase_id")
print("testcase_id=", repr(tid))
if tid != "Gem_Regression_006":
    errors.append("testcase_id mismatch filename")

steps = data.get("steps") or []
ids = [str(s.get("step_id")) for s in steps]
exp = [str(i) for i in range(1, len(steps) + 1)]
print("step_count=", len(steps))
if ids != exp:
    errors.append(f"step_ids {ids} != {exp}")
else:
    print(f"OK: step_ids 1..{len(steps)} sequential")

dup = [i for i, c in Counter(ids).items() if c > 1]
if dup:
    errors.append(f"duplicate step_ids: {dup}")

blob = json.dumps(data)
if "Gem_Regression_001" in blob:
    errors.append("stale Gem_Regression_001 still present")

sql_ids = set(re.findall(r"stars_trade_id='([^']+)'", blob))
sql_ids |= set(re.findall(r"StarsReferenceID='([^']+)'", blob))
print("stars ids in SQL:", sorted(sql_ids))
if sql_ids != {"Gem_Regression_006"}:
    errors.append(f"unexpected stars ids: {sql_ids}")

for s in steps:
    sid = s.get("step_id")
    acts = s.get("actions")
    if not isinstance(acts, list) or not acts:
        errors.append(f"step {sid}: empty actions")
        continue
    for a in acts:
        if not isinstance(a, dict):
            errors.append(f"step {sid}: bad action")
            continue
        if a.get("type") in ("sql", "select") and not a.get("statement"):
            errors.append(f"step {sid}: missing statement")
        if a.get("type") == "assert" and ("column" not in a or "expected" not in a):
            errors.append(f"step {sid}: incomplete assert")
        if a.get("type") == "sleep" and "seconds" not in a:
            errors.append(f"step {sid}: sleep missing seconds")

print("--- steps ---")
for s in steps:
    types = []
    for a in s.get("actions") or []:
        if "type" in a:
            types.append(a["type"])
        elif "print" in a:
            types.append("print")
        elif "linux_command" in a:
            types.append("linux_command")
        else:
            types.append("?")
    title = (s.get("title") or "")[:55].encode("ascii", "replace").decode("ascii")
    print(f"  {s['step_id']:>2}: {title}  [{', '.join(types)}]")

print("--- result ---")
if errors:
    print("ERRORS:")
    for e in errors:
        print(" -", e)
else:
    print("No errors found")
