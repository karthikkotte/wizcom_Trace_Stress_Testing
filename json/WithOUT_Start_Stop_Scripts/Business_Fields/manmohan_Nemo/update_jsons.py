"""
Script to update all JSON files in manmohan_Nemo and subfolders:
1. Replace Nemo with Fusion
2. Replace trace_trades with trace_trades_athena
3. In UPDATE statements, add id_firm=1, id_ofc=5 before WHERE
"""
import re
from pathlib import Path

BASE = Path(__file__).resolve().parent

def process_file(path: Path) -> bool:
    text = path.read_text(encoding="utf-8")
    original = text

    # 1. Replace Nemo with Fusion (everywhere)
    text = text.replace("Nemo", "Fusion")

    # 2. Replace trace_trades with trace_trades_athena
    text = text.replace("trace_trades", "trace_trades_athena")

    # 3. In UPDATE statements: add id_firm=1, id_ofc=5 before WHERE
    # Match: UPDATE trace_trades_athena SET ... WHERE -> add , id_firm=1, id_ofc=5 before WHERE
    text = re.sub(
        r"(UPDATE trace_trades_athena SET )(.*?)( WHERE )",
        r"\1\2, id_firm=1, id_ofc=5\3",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )

    if text != original:
        path.write_text(text, encoding="utf-8")
        return True
    return False

def main():
    json_files = list(BASE.rglob("*.json"))
    # Exclude this script's directory if we had a json there
    json_files = [f for f in json_files if f.is_file()]
    updated = 0
    for path in sorted(json_files):
        if process_file(path):
            updated += 1
            print(f"Updated: {path.relative_to(BASE)}")
    print(f"\nDone. Updated {updated} of {len(json_files)} files.")

if __name__ == "__main__":
    main()
