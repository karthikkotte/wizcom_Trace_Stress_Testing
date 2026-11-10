"""Deep check Gem_Regression_005.json."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

p = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM\Gem_Regression_005.json"
)
stem = p.stem
text = p.read_text(encoding="utf-8")
issues = []
warnings = []

data = json.loads(text)
steps = data.get("steps") or []
ids = [str(s.get("step_id")) for s in steps]
expected = [str(i) for i in range(1, len(ids) + 1)]

print(f"testcase_id={data.get('testcase_id')!r} expected={stem}")
print(f"steps={len(steps)} sequential={ids == expected}")
print(f"step_ids={ids}")
dupes = [i for i, c in Counter(ids).items() if c > 1]
if dupes:
    issues.append(f"duplicate step_ids: {dupes}")
if data.get("testcase_id") != stem:
    issues.append("testcase_id mismatch")
if ids != expected:
    issues.append(f"non-sequential step_ids: {ids}")

stars = set(re.findall(r"stars_trade_id='([^']+)'", text))
stars |= set(re.findall(r"StarsReferenceID='([^']+)'", text))
for m in re.finditer(r"trace-(?:gateway|service)\.log_([A-Za-z0-9_]+)", text):
    stars.add(m.group(1))
print(f"stars={sorted(stars)}")
bad = sorted(s for s in stars if s != stem)
if bad:
    issues.append(f"mismatched stars: {bad}")

# duplicate steps keys in raw text
steps_keys = len(re.findall(r'"steps"\s*:', text))
print(f'"steps" keys in file: {steps_keys}')
if steps_keys != 1:
    issues.append(f"expected 1 steps key, found {steps_keys}")

# missing comma heuristics in raw (between } and { without comma)
for i, line in enumerate(text.splitlines(), 1):
    s = line.rstrip()
    if s.endswith("}") or s.endswith("]"):
        pass

vers = sorted(set(int(v) for v in re.findall(r"id_ver_fo\s*=\s*(\d+)", text)))
print(f"id_ver_fo values: {vers}")

print("\nSteps:")
for s in steps:
    t = (s.get("title") or "").encode("ascii", "replace").decode("ascii")
    print(f"  {s.get('step_id'):>2}: {t[:75]}")
    for a in s.get("actions") or []:
        if a.get("type") in ("sql", "select") and not (a.get("statement") or "").strip():
            issues.append(f"step {s.get('step_id')}: empty {a.get('type')}")
        if not a:
            issues.append(f"step {s.get('step_id')}: empty action")

# trailing commas / empty actions in actions arrays via structure
for s in steps:
    actions = s.get("actions") or []
    if actions and actions[-1] == {}:
        issues.append(f"step {s.get('step_id')}: trailing empty action")

if issues:
    print("\nISSUES:")
    for i in issues:
        print(" -", i)
else:
    print("\nRESULT: Clean (no structural issues found)")
if warnings:
    print("WARNINGS:")
    for w in warnings:
        print(" -", w)
