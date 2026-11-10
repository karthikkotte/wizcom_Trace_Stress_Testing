"""Add on_behalf_of_* to UPDATE statements in CA/SP/TS AE-01 JSONs."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "json" / "Business_Fields" / "OnBehalfOf"
OBO = "on_behalf_of_comp_id='ABCD', on_behalf_of_sub_id='12345678'"
FILES = [
    ROOT / "CA" / "CA_AE-01.json",
    ROOT / "SP" / "SP_AE-01.json",
    ROOT / "TS" / "TS_AE-01.json",
]


def patch_stmt(stmt: str) -> str | None:
    if "on_behalf_of_comp_id" in stmt:
        return None
    if "is_ecn='Y', process_code='RT' WHERE" in stmt:
        return stmt.replace(
            "is_ecn='Y', process_code='RT' WHERE",
            f"is_ecn='Y', {OBO}, process_code='RT' WHERE",
        )
    if "is_ecn='Y' WHERE" in stmt:
        return stmt.replace("is_ecn='Y' WHERE", f"is_ecn='Y', {OBO} WHERE")
    return None


def main() -> None:
    for p in FILES:
        data = json.loads(p.read_text(encoding="utf-8"))
        n = 0
        for step in data.get("steps") or []:
            for action in step.get("actions") or []:
                stmt = action.get("statement")
                if not isinstance(stmt, str) or "UPDATE TRACE_TRADES" not in stmt.upper():
                    continue
                new = patch_stmt(stmt)
                if new:
                    action["statement"] = new
                    n += 1
        p.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"{p.name}: {n} UPDATE(s)")


if __name__ == "__main__":
    main()
