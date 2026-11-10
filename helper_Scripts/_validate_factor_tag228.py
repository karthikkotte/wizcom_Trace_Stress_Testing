import glob
import json
import os
import re

d = os.path.join(os.path.dirname(__file__), "..", "json", "Business_Fields", "Factor_SP")
insert_rt = re.compile(r"'MBS-POOL','Y','P',(.*?),'W','UBS'")
update_rt = re.compile(r", rt_factor=(.*?) WHERE stars_trade_id=")


def numkey(path):
    m = re.search(r"Factor_1\.(\d+)\.json$", path)
    return int(m.group(1)) if m else 0


ok = True
for f in sorted(glob.glob(os.path.join(d, "*.json")), key=numkey):
    try:
        o = json.load(open(f, encoding="utf-8"))
    except Exception as e:
        ok = False
        print("PARSE FAIL", os.path.basename(f), e)
        continue
    ins, upd = [], []
    verify = []
    for s in o["steps"]:
        for a in s["actions"]:
            st = a.get("statement")
            if isinstance(st, str) and "INSERT INTO trace_trades" in st:
                ins += insert_rt.findall(st)
            if isinstance(st, str) and st.startswith("UPDATE trace_trades SET"):
                upd += update_rt.findall(st)
            if a.get("type") == "verify_fix_tags":
                verify.append(a)
    exp = sorted({json.dumps(a.get("expected_tags")) for a in verify})
    tag228 = all(a.get("tags") == ["228"] for a in verify)
    print(f"{o['testcase_id']:14s} ins_rt={sorted(set(ins))!s:20s} upd_rt={sorted(set(upd))!s:20s} "
          f"verify={len(verify)} all228={tag228} exp={exp}")
    if len(ins) != 4 or len(upd) != 4 or not tag228 or len(exp) != 1:
        ok = False
        print("   !! CHECK", os.path.basename(f), "ins=", len(ins), "upd=", len(upd))

print("\nALL_OK" if ok else "\nISSUES_FOUND")
