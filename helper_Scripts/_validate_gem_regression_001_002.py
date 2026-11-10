"""Validate Gem_Regression_001 and Gem_Regression_002 JSON files."""
import json
import re
from collections import Counter
from pathlib import Path

folder = Path(r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM")
for name in ("Gem_Regression_001.json", "Gem_Regression_002.json"):
    p = folder / name
    stem = p.stem
    print("=" * 70)
    print(name)
    print("=" * 70)
    errors = []
    warnings = []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        print("OK: valid JSON")
    except Exception as e:
        print("FAIL: parse:", e)
        continue

    tid = data.get("testcase_id")
    if tid != stem:
        errors.append(f"testcase_id={tid!r} != {stem}")
    steps = data.get("steps") or []
    ids = [str(s.get("step_id")) for s in steps]
    print(f"testcase_id={tid} steps={len(steps)}")
    print("step_ids:", ids)
    dupes = [i for i, c in Counter(ids).items() if c > 1]
    if dupes:
        warnings.append(f"duplicate step_ids: {dupes}")
    # stars references
    text = p.read_text(encoding="utf-8")
    stars_vals = set(re.findall(r"stars_trade_id='([^']+)'", text))
    stars_vals |= set(re.findall(r"<StarsReferenceID>([^<]+)</StarsReferenceID>", text))
    stars_vals |= set(re.findall(r"StarsReferenceID[=']([^'\"<\s]+)", text))
    # also log archive suffix
    for m in re.finditer(r"trace-(?:gateway|service)\.log_([A-Za-z0-9_]+)", text):
        stars_vals.add(m.group(1))
    print("stars-like values:", sorted(stars_vals))
    bad_stars = [s for s in stars_vals if s != stem]
    if bad_stars:
        warnings.append(f"non-matching stars IDs: {bad_stars}")
    for s in steps:
        print(f"  {s.get('step_id')}: {s.get('title','')[:70].encode('ascii','replace').decode('ascii')}")
    if errors:
        print("ERRORS:", errors)
    if warnings:
        print("WARNINGS:", warnings)
    if not errors and not warnings:
        print("Clean")
    print()
