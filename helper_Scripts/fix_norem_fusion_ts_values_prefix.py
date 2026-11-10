"""Replace VALUES prefix (8,1,'C',1 with (1,5,'C',1 in all JSON under NoRem_Cases-FUSION-TS."""

from pathlib import Path

ROOT = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Comission_Norem\NoRem_Cases-FUSION-TS"
)
OLD = "(8,1,'C',1"
NEW = "(1,5,'C',1"


def main() -> int:
    if not ROOT.exists():
        raise SystemExit(f"Not found: {ROOT}")

    files = sorted(ROOT.rglob("*.json"))
    changed = 0
    total = 0

    for path in files:
        text = path.read_text(encoding="utf-8")
        if OLD not in text:
            continue
        n = text.count(OLD)
        path.write_text(text.replace(OLD, NEW), encoding="utf-8")
        changed += 1
        total += n

    print(f"Files scanned: {len(files)}")
    print(f"Files changed: {changed}")
    print(f"Replacements: {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
