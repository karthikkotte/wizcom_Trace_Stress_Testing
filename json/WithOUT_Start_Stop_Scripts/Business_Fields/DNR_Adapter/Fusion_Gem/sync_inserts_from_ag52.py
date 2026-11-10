"""Re-apply INSERT INTO trace_trades_athena from Ag-5.2-NoRem-Affi-CA-Prim to DNRDS-Fusion-*.json in Section_*."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REF = HERE / "Ag-5.2-NoRem-Affi-CA-Prim.json"
REF_TC = "Ag-5.2-NoRem-Affi-CA-Prim"

SECTION_SUBDIRS = [
    HERE / "Section_1" / "Section_1_Done",
    HERE / "Section_2" / "Section_2 _Done",
    HERE / "Section_3" / "Section_3_Done",
    HERE / "Section_4" / "Section_4_Done",
]


def load_templates() -> tuple[str, str, str]:
    data = json.loads(REF.read_text(encoding="utf-8"))
    stmts: list[str] = []
    for step in data.get("steps") or []:
        for act in step.get("actions") or []:
            if act.get("type") != "sql":
                continue
            st = act.get("statement") or ""
            if "INSERT INTO trace_trades_athena" in st:
                stmts.append(st)
    if len(stmts) != 4:
        sys.exit(f"expected 4 INSERTs in {REF}, got {len(stmts)}")
    return (
        stmts[0].replace(REF_TC, "__TCID__"),
        stmts[1].replace(REF_TC, "__TCID__"),
        stmts[3].replace(REF_TC, "__TCID__"),
    )


T_NEW, T_CORR, T_CANC = load_templates()


def emit_new(tc: str, ver: int) -> str:
    s = T_NEW.replace("__TCID__", tc)
    s = re.sub(r"'NEW'\s*,\s*\d+\s*,", f"'NEW',{ver},", s, count=1)
    s = re.sub(r"\)\s*VALUES\s*\(\s*\d+\s*,\s*\d+\s*,", ") VALUES (1,5,", s, count=1)
    return s


def emit_corr(tc: str, ver: int) -> str:
    s = T_CORR.replace("__TCID__", tc)
    s = re.sub(r"'CORR'\s*,\s*\d+\s*,", f"'CORR',{ver},", s, count=1)
    s = re.sub(r"\)\s*VALUES\s*\(\s*\d+\s*,\s*\d+\s*,", ") VALUES (1,5,", s, count=1)
    return s


def emit_canc(tc: str, ver: int) -> str:
    s = T_CANC.replace("__TCID__", tc)
    s = re.sub(r"'CANC'\s*,\s*\d+\s*,", f"'CANC',{ver},", s, count=1)
    s = re.sub(r"\)\s*VALUES\s*\(\s*\d+\s*,\s*\d+\s*,", ") VALUES (1,5,", s, count=1)
    return s


def classify_insert(title: str) -> str | None:
    t = title.lower()
    if "new trade" in t or re.search(r"insert\s+new\b", t):
        return "NEW"
    if "corr" in t or "modify" in t:
        return "CORR"
    if "canc" in t or "cancel" in t:
        return "CANC"
    return None


def parse_ver_fo(title: str) -> int | None:
    m = re.search(r"id_ver_fo=(\d+)", title)
    return int(m.group(1)) if m else None


def build_insert(title: str, tc: str) -> str | None:
    kind = classify_insert(title)
    ver = parse_ver_fo(title)
    if kind is None or ver is None:
        return None
    if kind == "NEW":
        return emit_new(tc, ver)
    if kind == "CORR":
        return emit_corr(tc, ver)
    return emit_canc(tc, ver)


def is_insert_step_title(title: str) -> bool:
    return classify_insert(title) is not None and parse_ver_fo(title) is not None


def sync_file(path: Path) -> bool:
    data = json.loads(path.read_text(encoding="utf-8"))
    tc = data.get("testcase_id") or path.stem
    changed = False
    for step in data.get("steps") or []:
        title = step.get("title") or ""
        if not is_insert_step_title(title):
            continue
        stmt = build_insert(title, tc)
        if stmt is None:
            continue
        want = [{"type": "sql", "statement": stmt}, {"type": "commit"}]
        if step.get("actions") != want:
            step["actions"] = want
            changed = True
    if not changed:
        return False
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    json.loads(path.read_text(encoding="utf-8"))
    return True


def main() -> None:
    n = 0
    for sub in SECTION_SUBDIRS:
        if not sub.is_dir():
            print("skip", sub)
            continue
        for path in sorted(sub.glob("DNRDS-Fusion-*.json")):
            if sync_file(path):
                print(path.name)
                n += 1
    print("updated", n, "files")


if __name__ == "__main__":
    main()
