import pyodbc

c = pyodbc.connect(
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=192.168.1.14,1433;"
    "DATABASE=trace_fix;UID=sa;PWD=System@123;TrustServerCertificate=yes;Encrypt=no",
    timeout=20,
)
cur = c.cursor()
tables = [
    "fix_eng_event_log",
    "fix_eng_messages",
    "fix_eng_messages_log",
    "fix_eng_sessions",
]
for t in tables:
    try:
        cur.execute(f"SELECT COUNT(*) FROM dbo.[{t}]")
        cnt = cur.fetchone()[0]
        cur.execute(
            """
            SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH, IS_NULLABLE
            FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME=? ORDER BY ORDINAL_POSITION
            """,
            t,
        )
        cols = cur.fetchall()
        print(f"=== {t} rows={cnt} cols={len(cols)} ===")
        for col in cols:
            print("|".join(str(x) if x is not None else "" for x in col))
        print()
    except Exception as e:
        print(f"{t} ERR {e}")
try:
    cur.execute(
        "SELECT TOP 5 targetsubid, session_qualifier, sendercompid, targetcompid, "
        "incoming_seqnum, outgoing_seqnum FROM fix_eng_sessions"
    )
    print("sessions:", cur.fetchall())
except Exception as e:
    print("sessions ERR", e)
c.close()
