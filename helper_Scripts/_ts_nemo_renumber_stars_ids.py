"""Renumber TS_Nemo stars IDs by +20 (TS_T60_001..011 -> TS_T60_021..031) and rename files."""
from __future__ import annotations

import json
from pathlib import Path

FOLDER = (
    Path(__file__).resolve().parent.parent
    / "json" / "Business_Fields" / "tm_Execution" / "TS_Nemo"
)
OFFSET = 20
COUNT = 11


def main() -> None:
    done = 0
    # Descending order so a new name never clobbers a not-yet-processed file.
    for num in range(COUNT, 0, -1):
        old_id = f"TS_T60_{num:03d}"
        new_id = f"TS_T60_{num + OFFSET:03d}"
        old_path = FOLDER / f"{old_id}.json"
        new_path = FOLDER / f"{new_id}.json"
        if not old_path.is_file():
            print(f"skip missing {old_path.name}")
            continue
        text = old_path.read_text(encoding="utf-8")
        text = text.replace(old_id, new_id)
        data = json.loads(text)
        data["testcase_id"] = new_id
        new_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        if new_path.resolve() != old_path.resolve():
            old_path.unlink()
        print(f"{old_path.name} -> {new_path.name} (id {old_id} -> {new_id})")
        done += 1
    print(f"Done: {done} files")


if __name__ == "__main__":
    main()
