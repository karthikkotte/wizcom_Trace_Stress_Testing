"""Fix TS_Nemo INSERT overflow: rt_factor 123456.78901 -> 1.0"""
from pathlib import Path

folder = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\tm_Execution\TS_Nemo"
)
old = "123456.78901"
new = "1.0"
total = 0
for p in sorted(folder.glob("*.json")):
    text = p.read_text(encoding="utf-8")
    n = text.count(old)
    if n:
        p.write_text(text.replace(old, new), encoding="utf-8")
        total += n
        print(f"{p.name}: {n}")
print(f"Total replacements: {total}")
left = sum(p.read_text(encoding="utf-8").count(old) for p in folder.glob("*.json"))
print(f"Remaining {old}: {left}")
