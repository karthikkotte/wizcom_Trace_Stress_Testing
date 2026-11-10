"""
Single consolidated TRACE document:
  - FIX spec changelog (CA / SP / TS v2.1)
  - Native FIX redline (OBO, Entering Firm, Parties, CAMA)
  - trace_fix DB assessment (read-only)
  - OBO column design (names, types, DDL)
  - Match fields + FINRA_MATCH_TRADE_DUMP table design
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pyodbc
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "TRACE_Master_Assessment_Native_FIX_v2.1.docx"
CONN = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=192.168.1.14,1433;"
    "DATABASE=trace_fix;UID=sa;PWD=System@123;TrustServerCertificate=yes;Encrypt=no"
)
RED = RGBColor(0xC0, 0x00, 0x00)


def shade(cell, fill: str = "D9E2F3") -> None:
    el = OxmlElement("w:shd")
    el.set(qn("w:fill"), fill)
    cell._tc.get_or_add_tcPr().append(el)


def add_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    t = doc.add_table(rows=1 + len(rows), cols=len(headers))
    t.style = "Table Grid"
    for i, h in enumerate(headers):
        t.rows[0].cells[i].text = h
        shade(t.rows[0].cells[i])
        for p in t.rows[0].cells[i].paragraphs:
            for r in p.runs:
                r.bold = True
    for ri, row in enumerate(rows):
        for ci, val in enumerate(row):
            t.rows[ri + 1].cells[ci].text = val
    doc.add_paragraph()


def add_bullets(doc: Document, items: list[str]) -> None:
    for item in items:
        doc.add_paragraph(item, style="List Bullet")


def add_code(doc: Document, text: str) -> None:
    for line in text.strip().splitlines():
        p = doc.add_paragraph(line, style="No Spacing")
        for r in p.runs:
            r.font.name = "Consolas"
            r.font.size = Pt(9)


def add_removed(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.font.color.rgb = RED
    r.font.strike = True


def add_new(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.font.color.rgb = RED
    r.bold = True


def fetch_db_snapshot() -> dict:
    snap: dict = {}
    try:
        conn = pyodbc.connect(CONN, timeout=20)
        cur = conn.cursor()
        for tbl in ("trace_trades_athena", "trace_trades", "TRACE_DETAILS"):
            cur.execute(f"SELECT COUNT(*) FROM [{tbl}]")
            snap[f"count_{tbl}"] = cur.fetchone()[0]
            cur.execute(
                "SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME=?",
                tbl,
            )
            snap[f"cols_{tbl}"] = cur.fetchone()[0]
        cur.execute(
            "SELECT FixMessageEventSource, COUNT(*) FROM TRACE_DETAILS "
            "GROUP BY FixMessageEventSource ORDER BY COUNT(*) DESC"
        )
        snap["event_sources"] = cur.fetchall()
        cur.execute(
            "SELECT name FROM sys.tables WHERE name LIKE '%match%' OR name LIKE '%MATCH%'"
        )
        snap["match_tables"] = [r[0] for r in cur.fetchall()]
        fix_eng = (
            "fix_eng_event_log",
            "fix_eng_messages",
            "fix_eng_messages_log",
            "fix_eng_sessions",
        )
        snap["fix_eng"] = {}
        for tbl in fix_eng:
            try:
                cur.execute(f"SELECT COUNT(*) FROM dbo.[{tbl}]")
                snap["fix_eng"][tbl] = {"rows": cur.fetchone()[0]}
            except Exception:
                snap["fix_eng"][tbl] = {"rows": "N/A"}
        try:
            cur.execute(
                "SELECT targetsubid, session_qualifier, sendercompid, targetcompid, "
                "incoming_seqnum, outgoing_seqnum FROM fix_eng_sessions"
            )
            snap["fix_eng_sessions"] = cur.fetchall()
        except Exception:
            snap["fix_eng_sessions"] = []
        conn.close()
    except Exception as e:
        snap["error"] = str(e)
    return snap


def build() -> Path:
    db = fetch_db_snapshot()
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)

    # ---- TITLE ----
    t = doc.add_heading("TRACE Native FIX v2.1 — Master Assessment", 0)
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = sub.add_run(
        "Specification changes · OBO / DeliverTo · Entering Firm · Parties · "
        "Match status (CAMA) · trace_fix database design · fix_eng_* engine tables"
    )
    r.italic = True
    doc.add_paragraph(f"Prepared: {datetime.now():%Y-%m-%d %H:%M}  |  trace_StressTesting program")
    doc.add_paragraph(
        "Sources: FINRA Native FIX CA v2.1, SP v2.1a, TS v2.1; FINRA Technical Notice Dec 2025; "
        "live read-only assessment of trace_fix @ 192.168.1.14"
    )

    doc.add_heading("Document contents", level=1)
    add_bullets(
        doc,
        [
            "Part I — Executive summary",
            "Part II — FIX specification changelog (v2.1 vs prior)",
            "Part III — Native FIX redline: OBO, Entering Firm, Parties, CAMA",
            "Part IV — trace_fix database current state",
            "Part V — OnBehalfOf / DeliverTo column design (§2.5 full detail)",
            "Part VI — Trade matching: TRACE_DETAILS fields + FINRA_MATCH_TRADE_DUMP",
            "Part VII — QuickFIX/J engine tables (fix_eng_*) — client deliverable",
            "Part VIII — Implementation phases, risks, references",
        ],
    )
    doc.add_paragraph("Redline legend: ")
    add_removed(doc, "Red strikethrough = removed / retired in Native FIX v2.0+")
    add_new(doc, "Red bold = new in Native FIX v2.0+")

    # ========== PART I ==========
    doc.add_page_break()
    doc.add_heading("Part I — Executive Summary", level=1)
    doc.add_paragraph(
        "FINRA Native FIX v2.0 (Dec 2025) introduced Service Bureau OBO headers (115/116 in, 128/129 out), "
        "retired PartyRole 452=7 Entering Firm for CA/SP, and new real-time Match confirmations "
        "(CAMA/SPMA/TSMA). v2.1 (Feb 2026) adds Tag 80 AllocQty across all products."
    )
    add_table(
        doc,
        ["Topic", "Prior", "Current (Native FIX)"],
        [
            ["Service Bureau ID", "Party 452=7 Entering Firm in body", "Header 115/116; outbound 128/129"],
            ["Match confirmations", "Not on legacy ports", "CAMA / SPMA / TSMA (§5.1.11 / §5.2.7)"],
            ["Allocations", "Not in spec", "Tag 80 AllocQty (v2.1, SR-FINRA-2025-008)"],
            ["trace_fix OBO columns", "None", "Design: on_behalf_of_* + FixOnBehalfOf* / FixDeliverTo*"],
            ["Match dump table", "None", "Design: FINRA_MATCH_TRADE_DUMP"],
        ],
    )

    # ========== PART II ==========
    doc.add_page_break()
    doc.add_heading("Part II — FIX Specification Changelog", level=1)
    doc.add_heading("II.1 Version lineage", level=2)
    add_table(
        doc,
        ["Product", "Current", "Prior", "Focus-area delta"],
        [
            ["CA", "v2.1 (Feb 2026)", "v2.0 (Dec 2025)", "v2.1: Tag 80 only"],
            ["SP", "v2.1a (Apr 2026)", "v2.1 → v2.0", "v2.1a: Factor whitespace; v2.1: Tag 80"],
            ["TS", "v2.1 (Feb 2026)", "v2.0 (Dec 2025)", "v2.0: TSMA + microsecond TransactTime"],
        ],
    )
    doc.add_heading("II.2 v2.0 Native FIX vs legacy (all products)", level=2)
    add_table(
        doc,
        ["Change", "CA", "SP", "TS"],
        [
            ["CAMA / SPMA / TSMA match msgs", "Yes", "Yes", "Yes"],
            ["Reject code refresh", "Yes", "Yes", "Yes"],
            ["Retire 452=7 Entering Firm", "Yes", "Yes", "No (per FINRA notice)"],
            ["OBO headers 115/116/128/129", "Yes", "Yes", "No (per notice)"],
            ["Tag 60 microsecond format", "—", "—", "Yes"],
            ["Tag 80 AllocQty", "v2.1", "v2.1", "v2.1"],
        ],
    )
    doc.add_heading("II.3 Tag 80 AllocQty (v2.1 — all products)", level=2)
    add_table(
        doc,
        ["Attribute", "Rule"],
        [
            ["Tag", "80 AllocQty"],
            ["Regulatory basis", "SR-FINRA-2025-008"],
            ["Valid values", "2–99999 (max 5 digits)"],
            ["Invalid", "0, 1, contra-party submission"],
            ["Reject", "Native 030; Legacy 4071"],
        ],
    )

    # ========== PART III ==========
    doc.add_page_break()
    doc.add_heading("Part III — Native FIX Redline Detail", level=1)

    doc.add_heading("III.1 OnBehalfOf / DeliverTo (FIX headers)", level=2)
    add_table(
        doc,
        ["Tag", "Field", "Direction", "Type", "Purpose"],
        [
            ["115", "OnBehalfOfCompID", "Inbound", "varchar(4) equiv.", "Client MPID — Service Bureau OBO"],
            ["116", "OnBehalfOfSubID", "Inbound", "varchar(8) equiv.", "Client I1I2 (NASDAQ)"],
            ["128", "DeliverToCompID", "Outbound", "varchar(4) equiv.", "Echo of 115 to bureau"],
            ["129", "DeliverToSubID", "Outbound", "varchar(8) equiv.", "Echo of 116 to bureau"],
        ],
    )
    doc.add_paragraph("Service Bureau example (§4.5.7): bureau SenderCompID WXYZ; per client 115=ABCD, 116=2222.")

    doc.add_heading("III.2 Entering Firm removal (452 = 7)", level=2)
    add_removed(doc, "PartyRole 452=7 Entering Firm as extra party on reporting side (Example 8.7 legacy).")
    add_new(doc, "Service Bureau identity via header 115/116 only on Native FIX CA/SP.")
    doc.add_paragraph(
        "PM flag: v2.1 PDF revision history says 452=7 removed in v2.0, but §4.5.7 and Example 8.7 still "
        "describe Entering Firm party. Implement per v2.0 + FINRA Technical Notice, not stale example text."
    )
    add_table(
        doc,
        ["452 value", "Role", "Status"],
        [
            ["1", "Executing Firm", "Required reporting side"],
            ["14", "Giveup Firm", "When applicable"],
            ["17", "Contra Firm", "Required contra side"],
            ["83", "Clearing Firm", "Clearing account number"],
            ["7", "Entering Firm", "REMOVED Native FIX CA/SP"],
        ],
    )

    doc.add_heading("III.3 Parties block (453 / 448 / 447 / 452)", level=2)
    doc.add_paragraph("552 NoSides = 2 (cancel = reporting only). Per side: 453 NoPartyIDs → 448 PartyID, 447 PartyIDSource, 452 PartyRole.")
    doc.add_paragraph("PartySubID (523) only for PartyRole 1 or 17; contra branch only if LockedIn 22013=Y.")
    doc.add_paragraph("Non-locked-in: contra must NOT carry 528, 12, 523, 1042.")

    doc.add_heading("III.4 Confirmed Match Status (CAMA / SPMA / TSMA)", level=2)
    add_new(doc, "New §5.1.11 (CA/SP) and §5.2.7 (TS) — not on legacy FIX ports.")
    add_table(
        doc,
        ["Product", "1011", "Section"],
        [
            ["CA", "CAMA", "§5.1.11"],
            ["SP", "SPMA", "§5.1.11"],
            ["TS", "TSMA", "§5.2.7"],
        ],
    )
    doc.add_paragraph("Sent for: inter-dealer Matched (573=0) / Unmatched (573=1). NOT sent for Customer, Affiliate, Locked-in.")
    add_table(
        doc,
        ["Tag", "Field", "Matched", "Notes"],
        [
            ["1011", "MessageEventSource", "CAMA", "MsgType AE"],
            ["573", "MatchStatus", "0", "1 = Unmatched"],
            ["22027", "MatchControlDate", "YYYYMMDD", "Match event date"],
            ["22028", "MatchTradeID", "numeric", "Same across bulk-match legs"],
            ["1003", "TradeID", "Control #", "Executing firm trade"],
            ["22011", "ControlDate", "YYYYMMDD", "Executing firm"],
            ["571", "TradeReportID", "FINRA ID", "Not control number"],
            ["552/54/453/448/452", "Sides/parties", "Exec+Contra", "Roles 1 and 17 only"],
        ],
    )

    # ========== PART IV ==========
    doc.add_page_break()
    doc.add_heading("Part IV — trace_fix Database Current State", level=1)
    doc.add_paragraph("Database: trace_fix @ 192.168.1.14:1433 (read-only assessment).")
    if "error" in db:
        doc.add_paragraph(f"DB snapshot unavailable: {db['error']}")
    else:
        add_table(
            doc,
            ["Table", "Role", "Columns", "Rows"],
            [
                ["trace_trades_athena", "Client / Stars source", str(db.get("cols_trace_trades_athena", "?")), str(db.get("count_trace_trades_athena", "?"))],
                ["trace_trades", "Client production", str(db.get("cols_trace_trades", "?")), str(db.get("count_trace_trades", "?"))],
                ["TRACE_DETAILS", "Gateway mirror", str(db.get("cols_TRACE_DETAILS", "?")), str(db.get("count_TRACE_DETAILS", "?"))],
            ],
        )
        doc.add_paragraph(f"FINRA match dump tables found: {db.get('match_tables') or 'None'}")
        if db.get("event_sources"):
            doc.add_paragraph("TRACE_DETAILS.FixMessageEventSource distribution:")
            add_table(
                doc,
                ["FixMessageEventSource", "Count"],
                [[str(a or "(null)"), str(b)] for a, b in db["event_sources"]],
            )
    doc.add_paragraph("Gap: no OnBehalfOf, DeliverTo, or Match columns; no CAMA/SPMA/TSMA in live data yet.")
    add_table(
        doc,
        ["Legacy column", "Type", "Note"],
        [
            ["fix_rp_entering_firm", "varchar(4)", "Do NOT use for OBO — old 452=7"],
            ["fix_cp_entering_firm", "varchar(4)", "Same"],
            ["FixMessageEventSource", "varchar(4)", "CAEN/SPEN today; extend for CAMA"],
            ["allocation", "numeric(5,0)", "Tag 80 — in TRACE_DETAILS, not athena live data"],
        ],
    )

    # ========== PART V ==========
    doc.add_page_break()
    doc.add_heading("Part V — OnBehalfOf / DeliverTo Column Design (§2.5)", level=1)
    doc.add_paragraph("DESIGN ONLY — DDL in docs/TRACE_DB_OBO_Column_Design.sql")

    doc.add_heading("V.1 FIX → column master table", level=2)
    add_table(
        doc,
        ["FIX tag", "FIX field", "Direction", "Client column", "Gateway column", "SQL type", "Size", "Null"],
        [
            ["115", "OnBehalfOfCompID", "Inbound", "on_behalf_of_comp_id", "FixOnBehalfOfCompID", "varchar", "4", "YES"],
            ["116", "OnBehalfOfSubID", "Inbound", "on_behalf_of_sub_id", "FixOnBehalfOfSubID", "varchar", "8", "YES"],
            ["128", "DeliverToCompID", "Outbound", "—", "FixDeliverToCompID", "varchar", "4", "YES"],
            ["129", "DeliverToSubID", "Outbound", "—", "FixDeliverToSubID", "varchar", "8", "YES"],
        ],
    )

    doc.add_heading("V.2 trace_trades_athena", level=2)
    add_code(
        doc,
        """
ALTER TABLE dbo.trace_trades_athena ADD
    on_behalf_of_comp_id   varchar(4)   NULL,  -- FIX 115
    on_behalf_of_sub_id    varchar(8)   NULL;  -- FIX 116
""",
    )

    doc.add_heading("V.3 trace_trades", level=2)
    add_code(
        doc,
        """
ALTER TABLE dbo.trace_trades ADD
    on_behalf_of_comp_id   varchar(4)   NULL,
    on_behalf_of_sub_id    varchar(8)   NULL;
""",
    )

    doc.add_heading("V.4 TRACE_DETAILS", level=2)
    add_code(
        doc,
        """
ALTER TABLE dbo.TRACE_DETAILS ADD
    FixOnBehalfOfCompID    varchar(4)   NULL,  -- FIX 115 inbound
    FixOnBehalfOfSubID     varchar(8)   NULL,  -- FIX 116 inbound
    FixDeliverToCompID     varchar(4)   NULL,  -- FIX 128 outbound
    FixDeliverToSubID      varchar(8)   NULL;  -- FIX 129 outbound
""",
    )
    doc.add_heading("V.5 Correlation keys (existing)", level=2)
    add_table(
        doc,
        ["Column", "Type", "Purpose"],
        [
            ["TraceID", "numeric(18,0) PK", "Row ID"],
            ["StarsReferenceID", "varchar(35)", "stars_trade_id"],
            ["TranID", "varchar(20)", "id_ver_fo"],
            ["FixTradeReportID", "varchar(30)", "Tag 571"],
            ["FixMessageEventSource", "varchar(4)", "CAEN, CAMA, …"],
            ["ControlDate", "varchar(8)", "Tag 22011"],
            ["ControlNumber", "numeric(10,0)", "Tag 1003"],
        ],
    )
    doc.add_heading("V.6 Optional: TRACE_ALLEGE_DETAILS", level=2)
    doc.add_paragraph("Same four Fix* columns if allege rows need OBO/DeliverTo audit.")

    doc.add_heading("V.7 Indexes (optional)", level=2)
    add_code(
        doc,
        """
CREATE NONCLUSTERED INDEX IX_trace_trades_athena_obo
    ON dbo.trace_trades_athena (on_behalf_of_comp_id, on_behalf_of_sub_id)
    WHERE on_behalf_of_comp_id IS NOT NULL;

CREATE NONCLUSTERED INDEX IX_TRACE_DETAILS_OBO
    ON dbo.TRACE_DETAILS (FixOnBehalfOfCompID, StarsReferenceID, TranID)
    WHERE FixOnBehalfOfCompID IS NOT NULL;
""",
    )

    doc.add_heading("V.8 Data flow & validation", level=2)
    add_code(
        doc,
        """
athena.on_behalf_of_comp_id  →  FIX 115  →  FINRA
athena.on_behalf_of_sub_id   →  FIX 116  →  FINRA
FINRA ack 128/129            →  TRACE_DETAILS.FixDeliverTo*

ASSERT (OBO trade):
  FixDeliverToCompID = FixOnBehalfOfCompID on related CAEN row
""",
    )

    # ========== PART VI ==========
    doc.add_page_break()
    doc.add_heading("Part VI — Trade Matching Database Design", level=1)

    doc.add_heading("VI.1 Reuse on TRACE_DETAILS", level=2)
    add_table(
        doc,
        ["Existing column", "FIX tag", "CAMA usage"],
        [
            ["FixMessageEventSource", "1011", "CAMA / SPMA / TSMA"],
            ["FixTradeReportID", "571", "FINRA match message ID"],
            ["ControlDate / ControlNumber", "22011/1003", "Executing firm trade"],
            ["Quantity / Price", "32/31", "LastQty / LastPx"],
            ["FixTransactTime", "60", "Match event timestamp"],
            ["RPID / CPID", "448+452", "Executing / Contra"],
            ["FixCopyMsgIndicator", "797", "Drop copy"],
        ],
    )

    doc.add_heading("VI.2 New columns on TRACE_DETAILS", level=2)
    add_table(
        doc,
        ["Column", "SQL type", "FIX tag", "Values"],
        [
            ["FixMatchStatus", "tinyint", "573", "0=Matched, 1=Unmatched"],
            ["FixMatchControlDate", "varchar(8)", "22027", "YYYYMMDD"],
            ["FixMatchTradeID", "numeric(10,0)", "22028", "Match control number"],
            ["FixMatchTradeReportType", "tinyint", "856", "0 Matched / 1 Unmatched context"],
            ["FixMatchTradeReportTransType", "tinyint", "487", "3=Release"],
            ["MatchSecurityType", "varchar(10)", "—", "CA | SP | TS"],
            ["MatchReceivedDateTime", "datetime2(3)", "52", "Gateway receive audit"],
        ],
    )
    add_code(
        doc,
        """
ALTER TABLE dbo.TRACE_DETAILS ADD
    FixMatchStatus                 tinyint        NULL,
    FixMatchControlDate            varchar(8)     NULL,
    FixMatchTradeID                numeric(10,0)  NULL,
    FixMatchTradeReportType        tinyint        NULL,
    FixMatchTradeReportTransType   tinyint        NULL,
    MatchSecurityType              varchar(10)    NULL,
    MatchReceivedDateTime          datetime2(3)   NULL;
""",
    )

    doc.add_heading("VI.3 FINRA_MATCH_TRADE_DUMP (new table)", level=2)
    doc.add_paragraph("Immutable store for every CAMA/SPMA/TSMA from FINRA; supports bulk match (shared FixMatchTradeID).")
    add_code(
        doc,
        """
CREATE TABLE dbo.FINRA_MATCH_TRADE_DUMP (
    MatchDumpID           bigint IDENTITY(1,1) NOT NULL
        CONSTRAINT PK_FINRA_MATCH_TRADE_DUMP PRIMARY KEY,
    StarsReferenceID      varchar(35)    NULL,
    TranID                varchar(20)    NULL,
    TraceID               numeric(18,0)  NULL,
    SecurityType          varchar(10)    NOT NULL,
    FixMessageEventSource varchar(4)     NOT NULL,
    FixTradeReportID      varchar(30)    NOT NULL,
    FixMatchStatus        tinyint        NOT NULL,
    FixMatchControlDate   varchar(8)     NULL,
    FixMatchTradeID       numeric(10,0)  NULL,
    ControlDate           varchar(8)     NULL,
    ControlNumber         numeric(10,0)  NULL,
    FixTradeReportType    tinyint        NULL,
    FixTradeReportTransType tinyint      NULL,
    CUSIP                 varchar(9)     NULL,
    Symbol                varchar(14)    NULL,
    Quantity              numeric(13,2)  NULL,
    Price                 numeric(15,11) NULL,
    TradeDate             varchar(8)     NULL,
    FixTransactTime       datetime2(3)   NULL,
    RPID                  varchar(4)     NULL,
    CPID                  varchar(4)     NULL,
    BSIndicator           varchar(1)     NULL,
    FixCopyMsgIndicator   char(1)        NULL,
    FixOnBehalfOfCompID   varchar(4)     NULL,
    FixOnBehalfOfSubID    varchar(8)     NULL,
    FixDeliverToCompID    varchar(4)     NULL,
    FixDeliverToSubID     varchar(8)     NULL,
    RawFixMessage         nvarchar(max)  NULL,
    GatewaySessionID      varchar(50)    NULL,
    ReceivedDateTime      datetime2(3)   NOT NULL DEFAULT sysdatetime(),
    MsgSeqNum             int            NULL,
    SenderCompID          varchar(20)    NULL,
    TargetSubID           varchar(10)    NULL
);

CREATE NONCLUSTERED INDEX IX_FINRA_MATCH_DUMP_CTRL
    ON dbo.FINRA_MATCH_TRADE_DUMP (ControlDate, ControlNumber, SecurityType);

CREATE NONCLUSTERED INDEX IX_FINRA_MATCH_DUMP_MATCHID
    ON dbo.FINRA_MATCH_TRADE_DUMP (FixMatchTradeID, FixMatchControlDate)
    WHERE FixMatchTradeID IS NOT NULL;

CREATE NONCLUSTERED INDEX IX_FINRA_MATCH_DUMP_STARS
    ON dbo.FINRA_MATCH_TRADE_DUMP (StarsReferenceID, TranID);
""",
    )

    # ========== PART VII — FIX ENGINE TABLES ==========
    doc.add_page_break()
    doc.add_heading("Part VII — QuickFIX/J Engine Tables (fix_eng_*)", level=1)
    doc.add_paragraph(
        "These four tables were created in the local trace_fix database to persist QuickFIX/J "
        "session state and message store (SQL-backed engine store). They supplement file-based "
        "FileStorePath/FileLogPath and enable SQL-based inspection, stress-test cleanup, and "
        "correlation with TRACE_DETAILS. Deliver to client as part of Native FIX gateway database setup."
    )
    doc.add_paragraph("Database: trace_fix @ 192.168.1.14:1433  |  Schema: dbo")

    if db.get("fix_eng"):
        doc.add_heading("VII.1 Live table statistics (UAT)", level=2)
        add_table(
            doc,
            ["Table", "Row count (live)", "Purpose"],
            [
                [
                    "fix_eng_sessions",
                    str(db["fix_eng"].get("fix_eng_sessions", {}).get("rows", "?")),
                    "Active FIX session seqnums (one row per session)",
                ],
                [
                    "fix_eng_messages",
                    str(db["fix_eng"].get("fix_eng_messages", {}).get("rows", "?")),
                    "Persisted application messages for resend/recovery",
                ],
                [
                    "fix_eng_messages_log",
                    str(db["fix_eng"].get("fix_eng_messages_log", {}).get("rows", "?")),
                    "Append-only log of FIX messages (text)",
                ],
                [
                    "fix_eng_event_log",
                    str(db["fix_eng"].get("fix_eng_event_log", {}).get("rows", "?")),
                    "Session events (logon, logout, errors)",
                ],
            ],
        )
    if db.get("fix_eng_sessions"):
        doc.add_paragraph("Active sessions observed:")
        add_table(
            doc,
            ["targetsubid", "session_qualifier", "sendercompid", "targetcompid", "incoming_seqnum", "outgoing_seqnum"],
            [[str(x) for x in row] for row in db["fix_eng_sessions"]],
        )
        doc.add_paragraph(
            "targetsubid = CA | SP | TS routes to FINRA product line (maps to FIX TargetSubID 57). "
            "sendercompid = JPMS (firm), targetcompid = FNRA."
        )

    doc.add_heading("VII.2 Architecture role", level=2)
    add_table(
        doc,
        ["Layer", "Tables", "Relationship"],
        [
            ["Client source", "trace_trades_athena, trace_trades", "Business trade data → gateway"],
            ["Gateway business", "TRACE_DETAILS", "Parsed trade fields per message leg"],
            ["FIX engine store", "fix_eng_*", "Raw FIX session + message persistence"],
            ["Match audit (design)", "FINRA_MATCH_TRADE_DUMP", "Parsed CAMA/SPMA/TSMA payloads"],
        ],
    )
    doc.add_paragraph(
        "OBO tags 115/116/128/129 are embedded in the FIX message body stored in fix_eng_messages.message "
        "or fix_eng_messages_log.text — parse with tag extraction (e.g. \\x01115= or |115=) for validation "
        "until FixOnBehalfOf* columns exist on TRACE_DETAILS."
    )

    doc.add_heading("VII.3 Table definitions (client DDL)", level=2)

    doc.add_heading("VII.3.1 fix_eng_sessions", level=3)
    doc.add_paragraph(
        "Purpose: QuickFIX/J session state — sequence numbers and creation time. "
        "Composite PK identifies a unique FIX session (BeginString + CompIDs + SubIDs + LocIDs + Qualifier)."
    )
    add_table(
        doc,
        ["Column", "SQL type", "Null", "Description"],
        [
            ["beginstring", "char(8)", "NO", "FIX version e.g. FIX.4.4"],
            ["sendercompid", "varchar(64)", "NO", "Tag 49 — firm e.g. JPMS"],
            ["sendersubid", "varchar(64)", "NO", "Tag 50 — user id / product sub"],
            ["senderlocid", "varchar(64)", "NO", "Tag 142 — usually empty"],
            ["targetcompid", "varchar(64)", "NO", "Tag 56 — FNRA"],
            ["targetsubid", "varchar(64)", "NO", "Tag 57 — CA | SP | TS"],
            ["targetlocid", "varchar(64)", "NO", "Tag 143 — usually empty"],
            ["session_qualifier", "varchar(64)", "NO", "Primary / Secondary gateway qualifier"],
            ["creation_time", "datetime", "NO", "Session created timestamp"],
            ["incoming_seqnum", "int", "NO", "Next expected inbound seq (Tag 34)"],
            ["outgoing_seqnum", "int", "NO", "Next outbound seq to send"],
        ],
    )
    add_code(
        doc,
        """
CREATE TABLE dbo.fix_eng_sessions (
    beginstring       char(8)       NOT NULL,
    sendercompid      varchar(64)   NOT NULL,
    sendersubid       varchar(64)   NOT NULL,
    senderlocid       varchar(64)   NOT NULL,
    targetcompid      varchar(64)   NOT NULL,
    targetsubid       varchar(64)   NOT NULL,
    targetlocid       varchar(64)   NOT NULL,
    session_qualifier varchar(64)   NOT NULL,
    creation_time     datetime      NOT NULL,
    incoming_seqnum   int           NOT NULL,
    outgoing_seqnum   int           NOT NULL,
    CONSTRAINT PK_fix_eng_sessions PRIMARY KEY (
        beginstring, sendercompid, senderlocid, sendersubid,
        session_qualifier, targetcompid, targetlocid, targetsubid
    )
);
""",
    )

    doc.add_heading("VII.3.2 fix_eng_messages", level=3)
    doc.add_paragraph(
        "Purpose: Message store for application-level FIX messages (MsgType AE, AR, etc.). "
        "Used for resend/recovery per FIX 4.4 session protocol. PK includes msgseqnum + full session key."
    )
    add_table(
        doc,
        ["Column", "SQL type", "Null", "Description"],
        [
            ["beginstring … session_qualifier", "(same as sessions)", "NO", "Session identity columns"],
            ["msgseqnum", "int", "NO", "Tag 34 — sequence number"],
            ["message", "text", "NO", "Full FIX message string (SOH-delimited); contains all tags"],
        ],
    )
    add_code(
        doc,
        """
CREATE TABLE dbo.fix_eng_messages (
    beginstring       char(8)       NOT NULL,
    sendercompid      varchar(64)   NOT NULL,
    sendersubid       varchar(64)   NOT NULL,
    senderlocid       varchar(64)   NOT NULL,
    targetcompid      varchar(64)   NOT NULL,
    targetsubid       varchar(64)   NOT NULL,
    targetlocid       varchar(64)   NOT NULL,
    session_qualifier varchar(64)   NOT NULL,
    msgseqnum         int           NOT NULL,
    message           text          NOT NULL,
    CONSTRAINT PK_fix_eng_messages PRIMARY KEY (
        beginstring, msgseqnum, sendercompid, senderlocid, sendersubid,
        session_qualifier, targetcompid, targetlocid, targetsubid
    )
);
""",
    )

    doc.add_heading("VII.3.3 fix_eng_messages_log", level=3)
    doc.add_paragraph(
        "Purpose: Append-only audit log of FIX traffic (human-readable text). "
        "High volume — used for troubleshooting and stress-test log correlation. Identity PK on id."
    )
    add_table(
        doc,
        ["Column", "SQL type", "Null", "Description"],
        [
            ["id", "int IDENTITY(1,1)", "NO", "Surrogate PK"],
            ["time", "datetime", "NO", "Log timestamp"],
            ["beginstring … session_qualifier", "(session key)", "NO", "Session identity"],
            ["text", "text", "NO", "Logged FIX message or event text"],
        ],
    )
    add_code(
        doc,
        """
CREATE TABLE dbo.fix_eng_messages_log (
    id                int IDENTITY(1,1) NOT NULL,
    time              datetime          NOT NULL,
    beginstring       char(8)           NOT NULL,
    sendercompid      varchar(64)       NOT NULL,
    sendersubid       varchar(64)       NOT NULL,
    senderlocid       varchar(64)       NOT NULL,
    targetcompid      varchar(64)       NOT NULL,
    targetsubid       varchar(64)       NOT NULL,
    targetlocid       varchar(64)       NOT NULL,
    session_qualifier varchar(64)       NOT NULL,
    text              text              NOT NULL,
    CONSTRAINT PK_fix_eng_messages_log PRIMARY KEY (id)
);
""",
    )

    doc.add_heading("VII.3.4 fix_eng_event_log", level=3)
    doc.add_paragraph(
        "Purpose: Session-level events (logon, logout, disconnect, engine errors). Lower volume than messages_log."
    )
    add_code(
        doc,
        """
CREATE TABLE dbo.fix_eng_event_log (
    id                int IDENTITY(1,1) NOT NULL,
    time              datetime          NOT NULL,
    beginstring       char(8)           NOT NULL,
    sendercompid      varchar(64)       NOT NULL,
    sendersubid       varchar(64)       NOT NULL,
    senderlocid       varchar(64)       NOT NULL,
    targetcompid      varchar(64)       NOT NULL,
    targetsubid       varchar(64)       NOT NULL,
    targetlocid       varchar(64)       NOT NULL,
    session_qualifier varchar(64)       NOT NULL,
    text              text              NOT NULL,
    CONSTRAINT PK_fix_eng_event_log PRIMARY KEY (id)
);
""",
    )

    doc.add_heading("VII.4 Query examples (OBO / CAMA from raw FIX text)", level=2)
    add_code(
        doc,
        """
-- Find recent TCR / ack messages for CA session
SELECT TOP 20 time, targetsubid, text
FROM dbo.fix_eng_messages_log
WHERE targetsubid = 'CA'
ORDER BY time DESC;

-- Search for OBO header tags in stored messages (SOH = char(1))
SELECT TOP 10 id, time, targetsubid, text
FROM dbo.fix_eng_messages_log
WHERE text LIKE '%' + CHAR(1) + '115=%'
   OR text LIKE '%' + CHAR(1) + '128=%';

-- Session seqnums before/after gateway restart test
SELECT targetsubid, session_qualifier, incoming_seqnum, outgoing_seqnum, creation_time
FROM dbo.fix_eng_sessions
ORDER BY targetsubid;
""",
    )

    doc.add_heading("VII.5 Stress-test maintenance", level=2)
    doc.add_paragraph(
        "Regression tests (e.g. Primary_Conn_Success_001) clear engine tables before reconnect tests:"
    )
    add_code(
        doc,
        """
DELETE FROM dbo.fix_eng_event_log;
DELETE FROM dbo.fix_eng_messages;
DELETE FROM dbo.fix_eng_sessions;
-- fix_eng_messages_log may also be truncated per test policy (large table)
""",
    )
    doc.add_paragraph(
        "Client note: Truncate order matters — delete messages before sessions if foreign usage exists; "
        "in practice these tables are independent with composite session keys only."
    )

    doc.add_heading("VII.6 Client deployment checklist", level=2)
    add_bullets(
        doc,
        [
            "Create all four fix_eng_* tables in trace_fix (or client-named DB) before enabling SQL message store.",
            "Configure QuickFIX/J JDBC/SQL store to use same session key columns as PK definitions.",
            "Grant gateway service account INSERT/UPDATE/DELETE on fix_eng_sessions and fix_eng_messages.",
            "Grant INSERT on fix_eng_messages_log and fix_eng_event_log; plan retention/archival for messages_log.",
            "Map targetsubid CA/SP/TS to TRACE product sessions in gateway .cfg.",
            "Companion DDL file: docs/TRACE_FIX_Engine_Tables.sql",
        ],
    )

    # ========== PART VIII ==========
    doc.add_page_break()
    doc.add_heading("Part VIII — Implementation & References", level=1)
    doc.add_heading("VIII.1 Phases", level=2)
    add_table(
        doc,
        ["Phase", "Scope"],
        [
            ["P0", "DDL: OBO columns (Part V) — DBA approval"],
            ["P1", "Gateway: 115/116 outbound; parse 128/129 inbound"],
            ["P2", "DDL: Match columns + FINRA_MATCH_TRADE_DUMP"],
            ["P3", "Gateway: CAMA/SPMA/TSMA handler"],
            ["P4", "Stress tests: OBO + inter-dealer match scenarios"],
        ],
    )
    doc.add_heading("VIII.2 Checklist", level=2)
    add_bullets(
        doc,
        [
            "Stop populating 452=7 Entering Firm on Native FIX CA/SP.",
            "Populate 115/116 from on_behalf_of_* on outbound TCR.",
            "Parse 128/129 into FixDeliverTo* on ack rows.",
            "Implement CAMA handler → dump table → TRACE_DETAILS update.",
            "Assert FixDeliverToCompID = FixOnBehalfOfCompID for OBO trades.",
            "Do not apply Native FIX rules on legacy FIX ports.",
        ],
    )
    doc.add_heading("VIII.3 Risks", level=2)
    add_bullets(
        doc,
        [
            "Spec inconsistency: §4.5.7 / Example 8.7 still show Entering Firm despite v2.0 removal.",
            "TS T-2 retention vs CA/SP T-20 — do not reuse cancel timing tests.",
            "trace_trades_athena has no PK constraint — logical key stars_trade_id + id_ver_fo.",
            "Native vs legacy reject codes — parse both 030 and 4071 for allocations.",
        ],
    )
    doc.add_heading("VIII.4 Reference links", level=2)
    add_bullets(
        doc,
        [
            "CA v2.1: https://www.finra.org/sites/default/files/2026-02/FIX_Specification_for_Corps_Agcys_v2.1.pdf",
            "SP v2.1a: https://www.finra.org/sites/default/files/2026-04/FIX_Specification_for_Securitized_Products_v2.1a_Native_FIX.pdf",
            "TS v2.1: https://www.finra.org/sites/default/files/2026-02/FIX_Specification_for_Treasuries_v2.1.pdf",
            "Native FIX notice: https://www.finra.org/filing-reporting/technical-notices/trace-transitioning-to-finra-native-fix",
        ],
    )

    doc.add_paragraph()
    f = doc.add_paragraph("DESIGN ONLY — No database schema changes were applied.")
    f.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in f.runs:
        run.bold = True

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    return OUT


if __name__ == "__main__":
    print(build())
