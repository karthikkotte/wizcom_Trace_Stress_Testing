"""Find missing commas between JSON objects in Gem regression files."""
from pathlib import Path
import re

folder = Path(r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\Regression\GEM")
# pattern: closing brace/bracket then whitespace then opening brace/bracket without comma
pat = re.compile(r"([}\]\"0-9]|true|false|null)\s*\n(\s*)([{\[])", re.I)

for name in ("Gem_Regression_001.json", "Gem_Regression_002.json"):
    p = folder / name
    text = p.read_text(encoding="utf-8")
    lines = text.splitlines()
    print("===", name, "===")
    issues = []
    for i, line in enumerate(lines):
        stripped = line.rstrip()
        if i + 1 >= len(lines):
            continue
        nxt = lines[i + 1]
        # if current ends with } or ] or "value" without comma, and next starts object/array
        if stripped.endswith(",") or stripped.endswith("{") or stripped.endswith("["):
            continue
        if stripped.endswith("}") or stripped.endswith("]") or (
            stripped.endswith('"') and ":" in stripped
        ):
            nstrip = nxt.lstrip()
            if nstrip.startswith("{") or nstrip.startswith("["):
                # could be end of parent - if next is only } or ] that's fine for sibling
                # missing comma if next is a new object/array element at same or greater indent? 
                # Safer: if current is `}` or `]` and next is `{` or `[` at similar indent inside array
                issues.append((i + 1, stripped[-40:], nstrip[:60]))
    for ln, a, b in issues:
        print(f"  L{ln}: ...{a!r}")
        print(f"       next: {b!r}")
    print(f"  count={len(issues)}")
