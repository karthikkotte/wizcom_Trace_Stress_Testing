"""Sync OnBehalfOf AE-02..11 JSONs to match per-market AE-01 OBO template."""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "OnBehalfOf"
MARKETS = ("CA", "SP", "TS")
OBO = "on_behalf_of_comp_id='ABCD', on_behalf_of_sub_id='12345678'"


def updates_by_ver(data: dict) -> dict[int, str]:
    found: dict[int, str] = {}
    for step in data.get("steps") or []:
        for action in step.get("actions") or []:
            stmt = action.get("statement")
            if not isinstance(stmt, str) or "UPDATE TRACE_TRADES" not in stmt.upper():
                continue
            m = re.search(r"id_ver_fo=(\d+)", stmt)
            if m:
                found[int(m.group(1))] = stmt
    return found


def patch_update_obo(stmt: str, *, is_ts: bool) -> str:
    if "on_behalf_of_comp_id" not in stmt:
        if "is_ecn='Y', process_code='RT' WHERE" in stmt:
            stmt = stmt.replace(
                "is_ecn='Y', process_code='RT' WHERE",
                f"is_ecn='Y', {OBO}, process_code='RT' WHERE",
            )
        elif "is_ecn='Y' WHERE" in stmt:
            stmt = stmt.replace("is_ecn='Y' WHERE", f"is_ecn='Y', {OBO} WHERE")
    if is_ts and "process_code='RT'" not in stmt and "UPDATE" in stmt.upper():
        if f"{OBO} WHERE" in stmt:
            stmt = stmt.replace(f"{OBO} WHERE", f"{OBO}, process_code='RT' WHERE")
        elif "is_ecn='Y' WHERE" in stmt:
            stmt = stmt.replace("is_ecn='Y' WHERE", f"is_ecn='Y', {OBO}, process_code='RT' WHERE")
    return stmt


def sync_file(market: str, num: str) -> None:
    ref_path = ROOT / market / f"{market}_OnBehalfOf_AE-01.json"
    tgt_path = ROOT / market / f"{market}_OnBehalfOf_AE-{num}.json"
    if not ref_path.is_file() or not tgt_path.is_file():
        print(f"skip missing {market} AE-{num}")
        return

    ref = json.loads(ref_path.read_text(encoding="utf-8"))
    tgt = json.loads(tgt_path.read_text(encoding="utf-8"))
    ref_tc = str(ref["testcase_id"])
    tgt_tc = str(tgt["testcase_id"])
    tgt_updates = updates_by_ver(tgt)

    out = copy.deepcopy(ref)
    out["testcase_id"] = tgt_tc
    out["description"] = tgt.get("description", out.get("description"))

    steps_text = json.dumps(out["steps"], ensure_ascii=False)
    steps_text = steps_text.replace(ref_tc, tgt_tc)
    out["steps"] = json.loads(steps_text)

    is_ts = market == "TS"
    for step in out["steps"]:
        for action in step.get("actions") or []:
            stmt = action.get("statement")
            if not isinstance(stmt, str) or "UPDATE TRACE_TRADES" not in stmt.upper():
                continue
            m = re.search(r"id_ver_fo=(\d+)", stmt)
            if not m:
                continue
            ver = int(m.group(1))
            if ver in tgt_updates:
                action["statement"] = patch_update_obo(tgt_updates[ver], is_ts=is_ts)
            else:
                action["statement"] = patch_update_obo(stmt, is_ts=is_ts)

    tgt_path.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(f"{tgt_path.name}: synced ({len(out['steps'])} steps)")


def main() -> None:
    for market in MARKETS:
        for n in range(2, 12):
            sync_file(market, f"{n:02d}")


if __name__ == "__main__":
    main()
