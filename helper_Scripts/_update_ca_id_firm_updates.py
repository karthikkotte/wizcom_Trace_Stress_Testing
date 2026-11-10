"""CA folder: prepend id_firm=1,id_ofc=1 to UPDATE SET trace_status=NULL."""
import re
from pathlib import Path

folder = Path(
    r"D:\Wizcom\pythonPrograms\trace_StressTesting\json\Business_Fields\tm_Execution\CA"
)
pat = re.compile(
    r"(UPDATE\s+trace_trades_athena\s+SET\s+)trace_status\s*=\s*(NULL|null)",
    re.I,
)
total = 0
for p in sorted(folder.glob("*.json")):
    text = p.read_text(encoding="utf-8")

    def repl(m: re.Match) -> str:
        return f"{m.group(1)}id_firm=1,id_ofc=1,trace_status={m.group(2)}"

    new_text, n = pat.subn(repl, text)
    new_text = new_text.replace(
        "id_firm=1,id_ofc=1 , trace_status=", "id_firm=1,id_ofc=1,trace_status="
    )
    if new_text != text:
        p.write_text(new_text, encoding="utf-8")
        total += n
        print(f"{p.name}: replaced={n}")
    else:
        print(f"{p.name}: 0")

left = sum(
    len(
        re.findall(
            r"UPDATE\s+trace_trades_athena\s+SET\s+trace_status\s*=",
            p.read_text(encoding="utf-8"),
            re.I,
        )
    )
    for p in folder.glob("*.json")
)
ok = sum(
    p.read_text(encoding="utf-8").count("SET id_firm=1,id_ofc=1,trace_status=")
    for p in folder.glob("*.json")
)
print(f"Total replaced: {total}")
print(f"Remaining old: {left}")
print(f"New pattern: {ok}")
