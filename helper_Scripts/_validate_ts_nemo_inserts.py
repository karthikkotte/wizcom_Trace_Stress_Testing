"""Validate TS_Nemo INSERT updates."""
import json
import re
from pathlib import Path

folder = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\tm_Execution\TS_Nemo"
)
bad = []
for p in sorted(folder.glob("*.json")):
    data = json.loads(p.read_text(encoding="utf-8"))
    inserts = []

    def walk(o):
        if isinstance(o, dict):
            s = o.get("statement")
            if isinstance(s, str) and s.upper().startswith("INSERT"):
                inserts.append(s)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(data)
    for i, s in enumerate(inserts, 1):
        if not s.startswith("INSERT INTO trace_trades ("):
            bad.append((p.name, i, "bad table/start"))
        if f"'{p.stem}'" not in s:
            bad.append((p.name, i, "missing stars id"))
        if "tm_execution" not in s:
            bad.append((p.name, i, "no tm_execution col"))
        if "00:48:05.523523" not in s:
            bad.append((p.name, i, "missing tm_execution value"))
        if "trace_trades_athena" in s:
            bad.append((p.name, i, "still athena"))
    if p.name == "TS_T60_021.json":
        print("SAMPLE TS_T60_021:")
        for i, s in enumerate(inserts, 1):
            m = re.search(
                r"VALUES \(1,1,'C',1,'([^']+)','([^']+)',(\d+)",
                s,
            )
            if m:
                print(f"  #{i}: stars={m.group(1)} sts={m.group(2)} ver={m.group(3)}")
            else:
                print(f"  #{i}: PARSE FAIL {s[:100]}")
    print(f"{p.name}: {len(inserts)} inserts")

print("issues:", bad if bad else "none")
