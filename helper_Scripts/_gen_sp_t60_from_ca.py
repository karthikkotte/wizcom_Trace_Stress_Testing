#!/usr/bin/env python3
"""Generate SP_T60_*.json from CA_T60_*.json using trace_trades INSERT (Alloc_SPG_001 template)."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CA_DIR = ROOT / "json" / "Business_Fields" / "tm_Execution" / "CA"
SP_DIR = ROOT / "json" / "Business_Fields" / "tm_Execution" / "SP"
ALLOC_INSERT_PATH = ROOT / "json" / "Business_Fields" / "Allocation" / "SP" / "Alloc_SPG_001.json"

INSERT_RE = re.compile(
    r"INSERT INTO trace_trades_athena \([^)]+\) VALUES \((.+?)\);",
    re.DOTALL,
)
INSERT_META_RE = re.compile(
    r"'([^']+)','(NEW|CORR|CANC)',(\d+),'DNR'"
)


def load_alloc_insert_template() -> str:
    data = json.loads(ALLOC_INSERT_PATH.read_text(encoding="utf-8"))
    for step in data.get("steps", []):
        for act in step.get("actions", []):
            stmt = act.get("statement", "")
            if stmt.startswith("INSERT INTO trace_trades ("):
                return stmt
    raise RuntimeError(f"No INSERT INTO trace_trades in {ALLOC_INSERT_PATH}")


def build_trace_trades_insert(
    template: str, stars_id: str, id_sts_trd: str, id_ver_fo: int
) -> str:
    comm = "0,0" if id_sts_trd == "NEW" else "0.00,0.00"
    out = template.replace("Alloc_SPG_001", stars_id)
    out = out.replace("VALUES (4,2,", "VALUES (1,1,", 1)
    out = re.sub(
        r"'NEW',1,'DNR'",
        f"'{id_sts_trd}',{id_ver_fo},'DNR'",
        out,
        count=1,
    )
    out = re.sub(r",0,0\);$", f",{comm});", out)
    return out


def replace_inserts(text: str, stars_id: str, template: str) -> str:
    def repl(m: re.Match[str]) -> str:
        body = m.group(1)
        meta = INSERT_META_RE.search(body)
        if not meta:
            raise ValueError(f"Cannot parse INSERT meta in {stars_id}: {body[:80]}...")
        _sid, id_sts_trd, id_ver_fo = meta.group(1), meta.group(2), int(meta.group(3))
        return build_trace_trades_insert(template, stars_id, id_sts_trd, id_ver_fo)

    return INSERT_RE.sub(repl, text)


def convert_ca_to_sp(text: str, sp_id: str, insert_template: str) -> str:
    t = text.replace("CA_T60_", "SP_T60_")
    t = t.replace("CA CORP", "SP MBS-POOL/MBS")
    t = t.replace("Corporates & Agencies", "Securitized Products")
    t = t.replace("Corps_Agcys v2.1", "Securitized_Products v2.1a")
    t = t.replace("(subprod_type=CORP)", "(subprod_type=MBS)")
    t = t.replace("CA CORP spec", "SP MBS spec")
    t = t.replace("vs CA CORP spec", "vs SP MBS spec")
    t = t.replace("reporting_rule_ca_", "reporting_rule_sp_")
    t = re.sub(
        r"CA format YYYYMMDD-HH:MM:SS[^\"]*",
        "SP format YYYYMMDD-HH:MM:SS per Securitized Products v2.1a §2.1 (no fractional seconds)",
        t,
    )
    t = t.replace("CA Treasuries Trade", "SP MBS Trade")
    t = t.replace("logs/CA", "logs/SP")
    t = t.replace("product_indicator='CORP'", "product_indicator='MBS-POOL'")
    t = t.replace("subprod_type='CORP'", "subprod_type='MBS'")
    t = t.replace('"product_indicator": "CORP"', '"product_indicator": "MBS-POOL"')
    t = t.replace('"subprod_type": "CORP"', '"subprod_type": "MBS"')
    t = replace_inserts(t, sp_id, insert_template)
    t = t.replace("trace_trades_athena", "trace_trades")
    # validation_scope line from CA template
    t = t.replace(
        "CA Treasuries (subprod_type=NOTE, product_indicator=UST-BOND)",
        "SP MBS (subprod_type=MBS, product_indicator=MBS-POOL)",
    )
    old_scope = (
        "CA Corporates & Agencies (subprod_type=CORP) per FIX_Specification_for_Corps_Agcys_v2.1 "
        "and md_Files_LLM/Tag60_TransactTime.md §2.1, §3, §4.1"
    )
    new_scope = (
        "SP Securitized Products (subprod_type=MBS, product_indicator=MBS-POOL) per "
        "FIX_Specification_for_Securitized_Products_v2.1a and md_Files_LLM/Tag60_TransactTime.md "
        "§2.1, §3, §4.1"
    )
    t = t.replace(old_scope, new_scope)
    return t


def main() -> None:
    SP_DIR.mkdir(parents=True, exist_ok=True)
    insert_template = load_alloc_insert_template()
    ca_files = sorted(CA_DIR.glob("CA_T60_*.json"))
    if not ca_files:
        raise SystemExit(f"No CA files in {CA_DIR}")

    for ca_path in ca_files:
        num = ca_path.stem.replace("CA_T60_", "")
        sp_id = f"SP_T60_{num}"
        raw = ca_path.read_text(encoding="utf-8")
        out_text = convert_ca_to_sp(raw, sp_id, insert_template)
        out_path = SP_DIR / f"{sp_id}.json"
        out_path.write_text(out_text, encoding="utf-8")
        data = json.loads(out_path.read_text(encoding="utf-8"))
        assert data["testcase_id"] == sp_id
        assert "INSERT INTO trace_trades (" in out_text
        assert "trace_trades_athena" not in out_text
        assert "(1,1," in out_text
        assert "(4,2," not in out_text
        assert "MBS-POOL" in out_text
        assert "'MBS'" in out_text
        print(f"Wrote {sp_id}")

    print(f"Total: {len(list(SP_DIR.glob('SP_T60_*.json')))} files -> {SP_DIR}")


if __name__ == "__main__":
    main()
