#!/usr/bin/env python3
"""Replace trace_gateway paths with trace_gateway_NativeFix (skip already NativeFix)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GATEWAY_RE = re.compile(r"/Test/trace_gateway_NativeFix(?!_NativeFix)")

EXTENSIONS = {".json", ".py", ".md", ".sql", ".sh", ".bat"}


def patch_text(text: str) -> tuple[str, int]:
    new_text, n = GATEWAY_RE.subn("/Test/trace_gateway_NativeFix", text)
    return new_text, n


def main() -> None:
    total_files = 0
    total_repls = 0
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() not in EXTENSIONS:
            continue
        if any(part in {".git", "node_modules", "__pycache__"} for part in path.parts):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        new_text, n = patch_text(text)
        if n:
            path.write_text(new_text, encoding="utf-8")
            total_files += 1
            total_repls += n
            print(f"{path.relative_to(ROOT)}: {n}")
    print(f"Done: {total_files} files, {total_repls} replacements")


if __name__ == "__main__":
    main()
