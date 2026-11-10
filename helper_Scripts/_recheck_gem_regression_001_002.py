"""Deeper check of Gem_Regression_001 and Gem_Regression_002."""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

FOLDER = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM"
)


def check(path: Path) -> list[str]:
    issues: list[str] = []
    warnings: list[str] = []
    stem = path.stem
    text = path.read_text(encoding="utf-8")

    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        return [f"PARSE FAIL: {e}"]

    if data.get("testcase_id") != stem:
        issues.append(f"testcase_id={data.get('testcase_id')!r} != {stem}")

    steps = data.get("steps") or []
    ids = [str(s.get("step_id")) for s in steps]
    expected = [str(i) for i in range(1, len(ids) + 1)]
    if ids != expected:
        issues.append(f"step_ids not sequential: {ids}")

    dupes = [i for i, c in Counter(ids).items() if c > 1]
    if dupes:
        issues.append(f"duplicate step_ids: {dupes}")

    # stars consistency
    stars = set(re.findall(r"stars_trade_id='([^']+)'", text))
    stars |= set(re.findall(r"StarsReferenceID='([^']+)'", text))
    for m in re.finditer(r"trace-(?:gateway|service)\.log_([A-Za-z0-9_]+)", text):
        stars.add(m.group(1))
    bad = sorted(s for s in stars if s != stem)
    if bad:
        issues.append(f"mismatched stars IDs: {bad}")
    if not stars:
        warnings.append("no stars_trade_id / StarsReferenceID found")

    # structural action checks
    for s in steps:
        sid = s.get("step_id")
        if "actions" not in s:
            issues.append(f"step {sid}: missing actions")
            continue
        if not isinstance(s["actions"], list) or not s["actions"]:
            issues.append(f"step {sid}: empty/invalid actions")
        for a in s.get("actions") or []:
            if not isinstance(a, dict) or not a:
                issues.append(f"step {sid}: empty action object")

    # id_ver_fo / flow sanity for trade steps
    vers = re.findall(r"id_ver_fo\s*=\s*(\d+)", text)
    ver_set = sorted(set(int(v) for v in vers))
    titles = [(str(s.get("step_id")), s.get("title", "")) for s in steps]

    # missing commas leftover patterns (shouldn't remain after json.loads)
    # check sql/select statements are non-empty
    for s in steps:
        for a in s.get("actions") or []:
            if a.get("type") in ("sql", "select") and not (a.get("statement") or "").strip():
                issues.append(f"step {s.get('step_id')}: empty {a.get('type')} statement")

    # cancel version vs max insert version
    insert_vers = re.findall(
        r"INSERT INTO trace_trades_athena[^;]*?'(?:NEW|CORR|CANC)'\s*,\s*(\d+)",
        text,
        re.I | re.S,
    )
    # better: VALUES ... 'STS',N
    insert_vers2 = re.findall(
        r"VALUES\s*\([^)]*?'(NEW|CORR|CANC)'\s*,\s*(\d+)",
        text,
        re.I,
    )

    print(f"=== {path.name} ===")
    print(f"parse: OK | steps: {len(steps)} | testcase_id: {data.get('testcase_id')}")
    print(f"stars IDs: {sorted(stars) or '(none)'}")
    print(f"id_ver_fo values seen: {ver_set}")
    print(f"INSERT status/ver pairs: {insert_vers2}")
    print("steps:")
    for sid, title in titles:
        t = title.encode("ascii", "replace").decode("ascii")
        print(f"  {sid:>2}: {t[:75]}")

    # logic warning: if cancel uses ver that is +2 from last corr without 3rd corr
    if insert_vers2:
        statuses = [x[0].upper() for x in insert_vers2]
        vers_i = [int(x[1]) for x in insert_vers2]
        print(f"trade flow statuses: {statuses}")
        print(f"trade flow vers:     {vers_i}")
        if "CANC" in statuses and statuses.count("CORR") == 2 and max(vers_i) >= 5:
            warnings.append(
                "Cancel uses id_ver_fo>=5 but only 2 CORR inserts (NEW=1,CORR=2,CORR=3 -> cancel should be 4?)"
            )

    if issues:
        print("ISSUES:")
        for i in issues:
            print(f"  - {i}")
    if warnings:
        print("WARNINGS:")
        for w in warnings:
            print(f"  - {w}")
    if not issues and not warnings:
        print("RESULT: Clean")
    elif not issues:
        print("RESULT: Valid JSON with warnings")
    else:
        print("RESULT: FAIL")
    print()
    return issues


def main() -> None:
    all_issues = []
    for name in ("Gem_Regression_001.json", "Gem_Regression_002.json"):
        all_issues.extend(check(FOLDER / name))
    if all_issues:
        raise SystemExit(1)
    print("Both files: OK")


if __name__ == "__main__":
    main()
