"""Build the SP Factor (FIX Tag 228) boundary/negative test matrix.

Factor maps to FIX Tag 228 (source DB column ``rt_factor``). This script uses
Factor_SP/Factor_1.1.json as the structural template and, per scenario:

  * sets ``rt_factor`` to the scenario literal in every INSERT (VALUES) AND in
    every trigger UPDATE trace_trades SET ... statement,
  * points each ``verify_fix_tags`` block at Tag 228 with the expected value,
  * rewrites testcase_id / stars ids / log-archive suffix and the description.

Quoting mirrors how the value was requested:
  * bare numerics  -> rt_factor=<value>            (0.000001, -1.25, 0001.2500)
  * quoted strings -> rt_factor='<value>'          (' 1.25', 'ABC', '', ' ')
  * blank/no tag   -> rt_factor=NULL

NOTE: rt_factor is a numeric column in the base schema. Non-numeric / whitespace
literals are negative cases: if the column is numeric they will be rejected /
coerced at the DB layer (itself a valid negative result); to exercise the FINRA
Tag 228 whitespace/format rejection end-to-end the column must accept the raw
string (varchar) or a raw-FIX injection path is required.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

FACTOR_DIR = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "Factor_SP"
TEMPLATE = FACTOR_DIR / "Factor_1.1.json"
TEMPLATE_ID = "Factor_1.1"

TAG60_KEYS = ("tag60_only", "tag60_et_to_utc", "tag60_product", "trade_date", "tm_execution")

# (new_id, rt_factor SQL literal, Tag 228 expected value, description tail)
SCENARIOS = [
    ("Factor_1.1", "0.000001", "0.000001", "minimum fractional Factor 0.000001"),
    ("Factor_1.2", "123456.78901", "123456.78901", "12 characters including decimal (boundary max length, Rule 6730)"),
    ("Factor_1.3", "1234567.89012", "1234567.89012", "13 characters, exceeds 12-char limit (negative; expect reject/truncate)"),
    ("Factor_1.4", "0001.2500", "0001.2500", "leading and trailing zeros (acceptable per Rule 6730)"),
    ("Factor_1.5", "1.2500000", "1.2500000", "trailing zeros (acceptable per Rule 6730)"),
    ("Factor_1.6", "0", "0", "zero Factor"),
    ("Factor_1.7", "999999999999", "999999999999", "12-digit maximum integer Factor"),
    ("Factor_1.8", "0.9999999999", "0.9999999999", "near-one high-precision Factor"),
    ("Factor_1.9", "1234", "1234", "integer Factor without decimal"),
    ("Factor_1.10", "' 1.25'", " 1.25", "leading space (negative; Rule 6730 reject on whitespace)"),
    ("Factor_1.11", "'1.25 '", "1.25 ", "trailing space (negative; reject on whitespace)"),
    ("Factor_1.12", "'1. 25'", "1. 25", "internal space (negative; reject on whitespace)"),
    ("Factor_1.13", "' '", " ", "single blank space (negative)"),
    ("Factor_1.14", "'ABC'", "ABC", "non-numeric alphabetic value (negative)"),
    ("Factor_1.15", "'12A.45'", "12A.45", "embedded letter in numeric (negative)"),
    ("Factor_1.16", "'@1.25'", "@1.25", "special character prefix (negative)"),
    ("Factor_1.17", "-1.25", "-1.25", "negative Factor value (negative)"),
    ("Factor_1.18", "''", "", "empty-string Factor"),
    ("Factor_1.19", "NULL", "BLANK", "Factor omitted / no Tag 228 (rt_factor NULL; Tag 228 absent on wire)"),
]

# INSERT VALUES anchor: product_indicator='MBS-POOL', reportable='Y',
# id_cpcty_trd='P', rt_factor=1.0, id_spec_trade='W', memo='UBS'
INSERT_RT_RE = re.compile(r"('MBS-POOL','Y','P',)1\.0(,'W','UBS')")
UPDATE_WHERE = " WHERE stars_trade_id="


def _set_insert_rt_factor(statement: str, literal: str) -> str:
    return INSERT_RT_RE.sub(lambda m: f"{m.group(1)}{literal}{m.group(2)}", statement)


def _set_update_rt_factor(statement: str, literal: str) -> str:
    if statement.startswith("UPDATE trace_trades SET") and UPDATE_WHERE in statement:
        return statement.replace(UPDATE_WHERE, f", rt_factor={literal}{UPDATE_WHERE}", 1)
    return statement


def _convert_verify_block(action: dict, expected: str) -> None:
    action["tags"] = ["228"]
    action["expected_tags"] = {"228": expected}
    for key in TAG60_KEYS:
        action.pop(key, None)


def build_scenario(template_text: str, new_id: str, literal: str, expected: str, desc_tail: str) -> dict:
    data = json.loads(template_text.replace(TEMPLATE_ID, new_id))

    data["testcase_id"] = new_id
    data["description"] = (
        f"SP MBS-POOL/MBS FIX Tag 228 Factor - {desc_tail}; "
        "NEW/CORR/Reversal/CANC per Securitized_Products v2.1a (FINRA Rule 6730); "
        f"rt_factor={literal} in INSERT and trigger UPDATE."
    )

    for step in data.get("steps", []):
        for action in step.get("actions", []):
            if not isinstance(action, dict):
                continue
            stmt = action.get("statement")
            if isinstance(stmt, str):
                if "INSERT INTO trace_trades" in stmt:
                    action["statement"] = _set_insert_rt_factor(stmt, literal)
                elif stmt.startswith("UPDATE trace_trades SET"):
                    action["statement"] = _set_update_rt_factor(stmt, literal)
            if action.get("type") == "verify_fix_tags":
                _convert_verify_block(action, expected)
    return data


def main() -> None:
    template_text = TEMPLATE.read_text(encoding="utf-8")
    for new_id, literal, expected, desc_tail in SCENARIOS:
        data = build_scenario(template_text, new_id, literal, expected, desc_tail)
        out_path = FACTOR_DIR / f"{new_id}.json"
        out_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {out_path.name:16s} rt_factor={literal:16s} Tag228 expected={expected!r}")


if __name__ == "__main__":
    main()
