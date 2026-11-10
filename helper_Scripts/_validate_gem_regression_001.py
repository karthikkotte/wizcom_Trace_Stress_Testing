import json
import re
from collections import Counter
from pathlib import Path

p = Path(r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM\Gem_Regression_001.json")
errors = []
warnings = []

try:
    data = json.loads(p.read_text(encoding="utf-8"))
except Exception as e:
    print("FAIL: JSON parse:", e)
    raise SystemExit(1)

print("OK: valid JSON")

for k in ("testcase_id", "steps"):
    if k not in data:
        errors.append(f"missing top-level key: {k}")

tid = data.get("testcase_id")
print(f"testcase_id={tid!r}")
if tid != "Gem_Regression_001":
    warnings.append(f"testcase_id {tid!r} != filename stem Gem_Regression_001")

steps = data.get("steps") or []
print(f"step_count={len(steps)}")

ids = [str(s.get("step_id")) for s in steps]
expected = [str(i) for i in range(1, len(steps) + 1)]
if ids != expected:
    errors.append(f"step_id sequence {ids} != expected {expected}")
else:
    print(f"OK: step_ids 1..{len(steps)} sequential")

dup = [i for i, c in Counter(ids).items() if c > 1]
if dup:
    errors.append(f"duplicate step_ids: {dup}")

for s in steps:
    sid = s.get("step_id")
    if "title" not in s:
        warnings.append(f"step {sid}: no title")
    acts = s.get("actions")
    if not isinstance(acts, list) or not acts:
        errors.append(f"step {sid}: actions missing or empty")
        continue
    for i, a in enumerate(acts):
        if not isinstance(a, dict):
            errors.append(f"step {sid} action[{i}]: not an object")
            continue
        if a.get("type") == "assert" and "column" not in a:
            errors.append(f"step {sid}: assert missing column")
        if a.get("type") == "assert" and "expected" not in a:
            errors.append(f"step {sid}: assert missing expected")
        if a.get("type") in ("sql", "select") and not a.get("statement"):
            errors.append(f"step {sid}: {a.get('type')} missing statement")
        if a.get("type") == "sleep" and "seconds" not in a:
            errors.append(f"step {sid}: sleep missing seconds")

blob = json.dumps(data)
if "Boun_Agcy_010_NEW_1" in blob:
    errors.append("stale stars id still present: Boun_Agcy_010_NEW_1")

sql_ids = set(re.findall(r"stars_trade_id='([^']+)'", blob))
sql_ids |= set(re.findall(r"StarsReferenceID='([^']+)'", blob))
print(f"stars ids in SQL: {sorted(sql_ids)}")
if sql_ids - {"Gem_Regression_001"}:
    errors.append(f"unexpected stars ids in SQL: {sql_ids - {'Gem_Regression_001'}}")
if "Gem_Regression_001" not in sql_ids:
    errors.append("Gem_Regression_001 not found in any SQL")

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
    title = (s.get("title") or "")[:50].encode("ascii", "replace").decode("ascii")
    print(f"  {s['step_id']:>2}: {title}  [{', '.join(types)}]")

for s in steps:
    acts = s.get("actions") or []
    has_assert = any(a.get("type") == "assert" for a in acts)
    has_select = any(a.get("type") == "select" for a in acts)
    if has_assert and not has_select:
        warnings.append(f"step {s['step_id']}: assert without select in same step")

# trailing comma / empty action objects after removal
emptyish = 0
for s in steps:
    for a in s.get("actions") or []:
        if a == {} or (len(a) == 1 and "type" in a and len(a) == 1):
            emptyish += 1
if emptyish:
    warnings.append(f"{emptyish} emptyish action object(s)")

print("--- result ---")
if errors:
    print("ERRORS:")
    for e in errors:
        print("  -", e)
else:
    print("No errors found")
if warnings:
    print("WARNINGS:")
    for w in warnings:
        print("  -", w)
else:
    print("No warnings")
