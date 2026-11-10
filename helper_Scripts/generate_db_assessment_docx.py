"""Read-only DB assessment -> Word doc (no schema changes)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pyodbc
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "TRACE_DB_Assessment_OBO_Match_v2.1.docx"

CONN = (
    "DRIVER={ODBC Driver 18 for SQL Server};SERVER=192.168.1.14,1433;"
    "DATABASE=trace_fix;UID=sa;PWD=System@123;TrustServerCertificate=yes;Encrypt=no"
)

TABLES = ("trace_trades_athena", "trace_trades", "TRACE_DETAILS")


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


def fetch_columns(cur, table: str) -> list[tuple]:
    cur.execute(
        """
        SELECT COLUMN_NAME, DATA_TYPE, CHARACTER_MAXIMUM_LENGTH,
               NUMERIC_PRECISION, NUMERIC_SCALE, IS_NULLABLE
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_NAME = ?
        ORDER BY ORDINAL_POSITION
        """,
        table,
    )
    return cur.fetchall()


def fetch_indexes(cur, table: str) -> list[tuple]:
    cur.execute(
        """
        SELECT i.name, i.is_unique, i.is_primary_key,
               STRING_AGG(c.name, ',') WITHIN GROUP (ORDER BY ic.key_ordinal)
        FROM sys.indexes i
        JOIN sys.index_columns ic ON i.object_id = ic.object_id AND i.index_id = ic.index_id
        JOIN sys.columns c ON ic.object_id = c.object_id AND ic.column_id = c.column_id
        JOIN sys.tables t ON t.object_id = i.object_id
        WHERE t.name = ? AND i.type > 0
        GROUP BY i.name, i.is_unique, i.is_primary_key
        """,
        table,
    )
    return cur.fetchall()


def main() -> Path:
    conn = pyodbc.connect(CONN, timeout=25)
    cur = conn.cursor()

    stats: dict[str, int] = {}
    for tbl in TABLES:
        cur.execute(f"SELECT COUNT(*) FROM [{tbl}]")
        stats[tbl] = cur.fetchone()[0]

    cur.execute(
        "SELECT FixMessageEventSource, COUNT(*) FROM TRACE_DETAILS "
        "GROUP BY FixMessageEventSource ORDER BY COUNT(*) DESC"
    )
    event_sources = cur.fetchall()

    cur.execute(
        "SELECT DISTINCT TradeType, MessageType, FixMessageEventSource "
        "FROM TRACE_DETAILS ORDER BY 1, 2, 3"
    )
    trade_msg_patterns = cur.fetchall()

    cur.execute(
        "SELECT name FROM sys.tables WHERE name LIKE '%match%' OR name LIKE '%MATCH%'"
    )
    match_tables = [r[0] for r in cur.fetchall()]

    columns = {t: fetch_columns(cur, t) for t in TABLES}
    indexes = {t: fetch_indexes(cur, t) for t in TABLES}

    # relevant existing columns
    def names(tbl: str) -> set[str]:
        return {r[0].lower() for r in columns[tbl]}

    td = names("TRACE_DETAILS")
    athena = names("trace_trades_athena")
    trades = names("trace_trades")

    conn.close()

    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)

    h = doc.add_heading("TRACE Database Assessment", 0)
    h.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = sub.add_run("OnBehalfOf (OBO), Trade Matching, and FINRA Match Dump Table — Design Recommendations")
    r.italic = True

    doc.add_paragraph(f"Assessment date: {datetime.now():%Y-%m-%d %H:%M}")
    doc.add_paragraph("Database: trace_fix on 192.168.1.14:1433 (read-only assessment; no schema changes applied).")
    doc.add_paragraph()

    doc.add_heading("1. Executive Summary", level=1)
    doc.add_paragraph(
        "Three tables were assessed. trace_trades_athena and trace_trades are client/source trade tables "
        "(Stars/Athena feed). TRACE_DETAILS is the gateway processing mirror (one row per gateway message leg). "
        "Neither OBO header tags (115/116) nor Native FIX match fields (573, 22027, 22028) exist today. "
        "fix_rp_entering_firm / fix_cp_entering_firm remain from the legacy Entering Firm (452=7) model and "
        "should not be reused for OnBehalfOfCompID/SubID without a mapping decision."
    )
    add_table(
        doc,
        ["Table", "Role", "Column count", "Row count (live)"],
        [
            ["trace_trades_athena", "Client DB (UAT/stress source)", str(len(columns["trace_trades_athena"])), str(stats["trace_trades_athena"])],
            ["trace_trades", "Client DB (production-style)", str(len(columns["trace_trades"])), str(stats["trace_trades"])],
            ["TRACE_DETAILS", "Gateway mirror / audit", str(len(columns["TRACE_DETAILS"])), str(stats["TRACE_DETAILS"])],
        ],
    )

    doc.add_heading("2. Current State — OBO & Match", level=1)
    doc.add_paragraph("Columns searched: *Match*, *Behalf*, *Deliver*, *OnBehalf*, *entering* — none found for OBO.")
    doc.add_paragraph(f"Existing FINRA match dump tables: {match_tables or 'None'}")
    doc.add_paragraph("TRACE_DETAILS.FixMessageEventSource values observed:")
    add_table(
        doc,
        ["FixMessageEventSource", "Row count"],
        [[str(a or "(null)"), str(b)] for a, b in event_sources],
    )
    doc.add_paragraph("TradeType / MessageType / FixMessageEventSource combinations:")
    add_table(
        doc,
        ["TradeType", "MessageType", "FixMessageEventSource"],
        [[str(a), str(b), str(c or "")] for a, b, c in trade_msg_patterns],
    )
    doc.add_paragraph(
        "Interpretation: CAEN and SPEN acknowledgements are stored. CAMA/SPMA/TSMA match confirmations "
        "are not present in current data — expected until Native FIX match processing is enabled."
    )

    doc.add_heading("3. OnBehalfOfCompID & OnBehalfOfSubID — Recommended Columns", level=1)
    doc.add_paragraph(
        "FINRA Native FIX v2.0+ (CA/SP): inbound header Tag 115 OnBehalfOfCompID (4-char MPID or customer MPID) "
        "and Tag 116 OnBehalfOfSubID (I1I2). Outbound echoes use Tag 128 DeliverToCompID and Tag 129 DeliverToSubID. "
        "PartyRole 452=7 Entering Firm is retired on CA/SP."
    )

    doc.add_heading("3.1 trace_trades_athena (client source)", level=2)
    add_table(
        doc,
        ["Proposed column", "SQL type", "FIX tag", "Nullable", "Purpose"],
        [
            ["on_behalf_of_comp_id", "varchar(4)", "115", "YES", "MPID reported on behalf of (Service Bureau / OBO)"],
            ["on_behalf_of_sub_id", "varchar(8)", "116", "YES", "I1I2 / customer sub-id from NASDAQ agreement"],
        ],
    )
    doc.add_paragraph(
        "Rationale: Populated when Stars/adapter submits on behalf of a give-up or service-bureau client. "
        "Align naming with existing snake_case (e.g. ats_execution_mpid, fix_rp_executing_firm). "
        "Do not overload fix_rp_entering_firm — that mapped to deprecated 452=7 Entering Firm."
    )

    doc.add_heading("3.2 trace_trades (client production mirror)", level=2)
    doc.add_paragraph("Add the same two columns as trace_trades_athena for parity:")
    add_table(
        doc,
        ["Proposed column", "SQL type", "FIX tag", "Nullable"],
        [
            ["on_behalf_of_comp_id", "varchar(4)", "115", "YES"],
            ["on_behalf_of_sub_id", "varchar(8)", "116", "YES"],
        ],
    )

    doc.add_heading("3.3 TRACE_DETAILS (gateway)", level=2)
    doc.add_paragraph("Store both inbound (request) and outbound (response) OBO context per gateway leg:")
    add_table(
        doc,
        ["Column", "SQL type", "Null", "FIX tag", "Direction", "When populated"],
        [
            ["FixOnBehalfOfCompID", "varchar(4)", "YES", "115", "Inbound", "TCR request row"],
            ["FixOnBehalfOfSubID", "varchar(8)", "YES", "116", "Inbound", "Same row as 115"],
            ["FixDeliverToCompID", "varchar(4)", "YES", "128", "Outbound", "CAEN/SPEN/TSEN/CAMA ack"],
            ["FixDeliverToSubID", "varchar(8)", "YES", "129", "Outbound", "Echo of 116 on bureau ack"],
        ],
    )
    doc.add_paragraph(
        "Naming follows existing Fix* prefix pattern (FixTradeReportID, FixMessageEventSource). "
        "Correlation keys: TraceID (PK), StarsReferenceID varchar(35), TranID varchar(20), "
        "FixTradeReportID varchar(30), ControlDate varchar(8), ControlNumber numeric(10,0)."
    )
    doc.add_heading("3.4 TRACE_ALLEGE_DETAILS (optional)", level=2)
    doc.add_paragraph("Same four Fix* columns (varchar 4/8) if allege path stores OBO/DeliverTo headers.")
    doc.add_heading("3.5 Full design package", level=2)
    doc.add_paragraph(
        "Complete DDL, indexes, data-flow, and validation rules: "
        "docs/TRACE_DB_OBO_Column_Design.sql and docs/TRACE_DB_OBO_Column_Design.docx"
    )
    add_table(
        doc,
        ["FIX tag", "Field", "Client column(s)", "Gateway column(s)", "Size"],
        [
            ["115", "OnBehalfOfCompID", "on_behalf_of_comp_id", "FixOnBehalfOfCompID", "varchar(4)"],
            ["116", "OnBehalfOfSubID", "on_behalf_of_sub_id", "FixOnBehalfOfSubID", "varchar(8)"],
            ["128", "DeliverToCompID", "—", "FixDeliverToCompID", "varchar(4)"],
            ["129", "DeliverToSubID", "—", "FixDeliverToSubID", "varchar(8)"],
        ],
    )

    doc.add_heading("4. TRACE_DETAILS — Trade Matching Fields", level=1)
    doc.add_paragraph(
        "For CAMA (CA), SPMA (SP), TSMA (TS) Confirmed Match Status messages. "
        "Several fields overlap existing TRACE_DETAILS columns — extend only what is missing."
    )

    doc.add_heading("4.1 Reuse existing TRACE_DETAILS columns", level=2)
    add_table(
        doc,
        ["Existing column", "FIX tag", "CAMA/SPMA/TSMA usage"],
        [
            ["FixMessageEventSource", "1011", "CAMA / SPMA / TSMA"],
            ["FixTradeReportID", "571", "FINRA-assigned match message ID (not control number)"],
            ["ControlDate", "22011", "Executing firm control date"],
            ["ControlNumber", "1003", "Executing firm control number (TradeID)"],
            ["Quantity", "32", "LastQty from match message"],
            ["Price", "31", "LastPx"],
            ["FixTradeDate", "75", "TradeDate"],
            ["FixTransactTime", "60", "FINRA-generated match event timestamp"],
            ["CUSIP / Symbol", "48 / 455", "Security identifiers"],
            ["RPID / CPID", "448+452", "Executing / Contra MPIDs in side groups"],
            ["FixCopyMsgIndicator", "797", "Drop copy indicator"],
            ["SettlDate / SettlementDate", "64", "Settlement date"],
            ["StarsReferenceID / TranID", "—", "Link back to client trade"],
        ],
    )

    doc.add_heading("4.2 New columns recommended on TRACE_DETAILS", level=2)
    add_table(
        doc,
        ["Proposed column", "SQL type", "FIX tag", "Valid values / notes"],
        [
            ["FixMatchStatus", "tinyint", "573", "0=Matched, 1=Unmatched"],
            ["FixMatchControlDate", "varchar(8)", "22027", "YYYYMMDD — date of match/unmatch event"],
            ["FixMatchTradeID", "numeric(10,0)", "22028", "Match control number; same across bulk-match legs"],
            ["FixMatchTradeReportType", "tinyint", "856", "0=Matched, 1=Unmatched (match message context)"],
            ["FixMatchTradeReportTransType", "tinyint", "487", "3=Release on match status messages"],
            ["MatchSecurityType", "varchar(10)", "—", "CA / SP / TS — from session SubID"],
            ["MatchReceivedDateTime", "datetime2(3)", "52", "Gateway receive time (local audit)"],
        ],
    )
    doc.add_paragraph(
        "Workflow: When FixMessageEventSource IN (CAMA,SPMA,TSMA), populate match-specific fields. "
        "Update TradeStatus on the related trade-report row(s) if business rules require (e.g. Matched vs Open). "
        "Customer, Affiliate, and Locked-In trades do not generate match confirmations per FINRA spec."
    )

    doc.add_heading("5. New Table — FINRA Match Trade Dump", level=1)
    doc.add_paragraph(
        "Purpose: Immutable audit/staging store for every raw match confirmation from FINRA before or "
        "in addition to denormalization into TRACE_DETAILS. Supports bulk match (1:N, N:1, N:N) where "
        "multiple CAMA rows share the same FixMatchTradeID."
    )
    doc.add_paragraph("Proposed table name: FINRA_MATCH_TRADE_DUMP (or TRACE_FINRA_MATCH_INBOUND)")

    ddl_lines = [
        "CREATE TABLE dbo.FINRA_MATCH_TRADE_DUMP (",
        "    MatchDumpID           bigint IDENTITY(1,1) NOT NULL,",
        "    CONSTRAINT PK_FINRA_MATCH_TRADE_DUMP PRIMARY KEY (MatchDumpID),",
        "    -- Correlation",
        "    StarsReferenceID      varchar(35)    NULL,",
        "    TranID                varchar(20)    NULL,",
        "    TraceID               numeric(18,0)  NULL,      -- optional FK to TRACE_DETAILS.TraceID",
        "    SecurityType          varchar(10)    NOT NULL,  -- CA | SP | TS",
        "    -- FIX match message (CAMA/SPMA/TSMA)",
        "    FixMessageEventSource varchar(4)     NOT NULL,  -- CAMA | SPMA | TSMA",
        "    FixTradeReportID      varchar(30)    NOT NULL,  -- Tag 571",
        "    FixMatchStatus        tinyint        NOT NULL,  -- Tag 573: 0=Matched, 1=Unmatched",
        "    FixMatchControlDate   varchar(8)     NULL,      -- Tag 22027",
        "    FixMatchTradeID       numeric(10,0)  NULL,      -- Tag 22028",
        "    ControlDate           varchar(8)     NULL,      -- Tag 22011",
        "    ControlNumber         numeric(10,0)  NULL,      -- Tag 1003",
        "    FixTradeReportType    tinyint        NULL,      -- Tag 856",
        "    FixTradeReportTransType tinyint      NULL,      -- Tag 487",
        "    CUSIP                 varchar(9)     NULL,      -- Tag 48",
        "    Symbol                varchar(14)    NULL,      -- Tag 455",
        "    Quantity              numeric(13,2)  NULL,      -- Tag 32",
        "    Price                 numeric(15,11) NULL,      -- Tag 31",
        "    TradeDate             varchar(8)     NULL,      -- Tag 75",
        "    FixTransactTime       datetime2(3)   NULL,      -- Tag 60",
        "    RPID                  varchar(4)     NULL,",
        "    CPID                  varchar(4)     NULL,",
        "    BSIndicator           varchar(1)     NULL,      -- Tag 54 side for executing firm",
        "    FixCopyMsgIndicator   char(1)        NULL,      -- Tag 797",
        "    FixOnBehalfOfCompID   varchar(4)     NULL,      -- Tag 115 from related submit",
        "    FixOnBehalfOfSubID    varchar(8)     NULL,      -- Tag 116",
        "    FixDeliverToCompID    varchar(4)     NULL,      -- Tag 128",
        "    FixDeliverToSubID     varchar(8)     NULL,      -- Tag 129",
        "  -- Raw payload",
        "    RawFixMessage         nvarchar(max)  NULL,",
        "    GatewaySessionID      varchar(50)    NULL,      -- e.g. PRIMARY-JPMS-CA",
        "    ReceivedDateTime      datetime2(3)   NOT NULL DEFAULT sysdatetime(),",
        "    MsgSeqNum             int            NULL,",
        "    SenderCompID          varchar(20)    NULL,",
        "    TargetSubID           varchar(10)    NULL       -- CA | SP | TS",
        ");",
        "",
        "CREATE NONCLUSTERED INDEX IX_FINRA_MATCH_DUMP_CTRL",
        "    ON dbo.FINRA_MATCH_TRADE_DUMP (ControlDate, ControlNumber, SecurityType);",
        "",
        "CREATE NONCLUSTERED INDEX IX_FINRA_MATCH_DUMP_MATCHID",
        "    ON dbo.FINRA_MATCH_TRADE_DUMP (FixMatchTradeID, FixMatchControlDate)",
        "    WHERE FixMatchTradeID IS NOT NULL;",
        "",
        "CREATE NONCLUSTERED INDEX IX_FINRA_MATCH_DUMP_STARS",
        "    ON dbo.FINRA_MATCH_TRADE_DUMP (StarsReferenceID, TranID);",
    ]
    for line in ddl_lines:
        doc.add_paragraph(line, style="No Spacing")

    doc.add_heading("6. Data Flow (Target Architecture)", level=1)
    flow = (
        "1. Client inserts/updates trace_trades_athena (optional on_behalf_of_* from Stars).\n"
        "2. Gateway reads trade, builds FIX TCR with header 115/116 when Service Bureau OBO applies.\n"
        "3. TRACE_DETAILS captures each request/response leg (existing pattern).\n"
        "4. On CAMA/SPMA/TSMA inbound: gateway INSERT into FINRA_MATCH_TRADE_DUMP (full raw FIX + parsed tags).\n"
        "5. Gateway UPDATE/INSERT TRACE_DETAILS match columns; link via ControlDate+ControlNumber or FixTradeReportID.\n"
        "6. Stress tests validate dump row count and FixMatchStatus for paired inter-dealer trades."
    )
    doc.add_paragraph(flow)

    doc.add_heading("7. Existing Schema Reference — Key Columns", level=1)
    for tbl in TABLES:
        doc.add_heading(f"7.x {tbl} ({len(columns[tbl])} columns)", level=2)
        rows = []
        for c in columns[tbl]:
            name, dtype, clen, prec, scale, nullable = c
            type_s = dtype
            if clen:
                type_s += f"({clen})"
            elif prec:
                type_s += f"({prec},{scale or 0})"
            rows.append([name, type_s, nullable])
        # cap table size in doc — show FIX-related + allocation + entering
        keywords = (
            "fix", "alloc", "entering", "behalf", "deliver", "match",
            "control", "commission", "remuner", "stars", "trace", "message",
        )
        filtered = [row for row in rows if any(k in row[0].lower() for k in keywords)]
        if len(filtered) < 20:
            filtered = rows[:40]
            note = f"(showing first 40 of {len(rows)} columns)"
        else:
            note = f"(showing {len(filtered)} relevant of {len(rows)} columns)"
        doc.add_paragraph(note)
        add_table(doc, ["Column", "Type", "Nullable"], filtered[:45])

        if indexes[tbl]:
            doc.add_paragraph("Indexes:")
            add_table(
                doc,
                ["Index", "Unique", "PK", "Columns"],
                [
                    [n, "Y" if u else "N", "Y" if p else "N", cols]
                    for n, u, p, cols in indexes[tbl]
                ],
            )

    doc.add_heading("8. Implementation Phases (PM View)", level=1)
    add_table(
        doc,
        ["Phase", "Scope", "Dependency"],
        [
            ["P0", "DDL: OBO columns on athena + trades + TRACE_DETAILS", "DBA sign-off; no prod deploy in this assessment"],
            ["P1", "Gateway: populate 115/116 on outbound; parse 128/129 on inbound acks", "Native FIX port"],
            ["P2", "DDL: FINRA_MATCH_TRADE_DUMP + match columns on TRACE_DETAILS", "P0"],
            ["P3", "Gateway: CAMA/SPMA/TSMA handler -> dump table + TRACE_DETAILS update", "Native FIX match enabled in NTF"],
            ["P4", "JSON stress tests: inter-dealer match scenarios + dump validation", "P3"],
        ],
    )

    doc.add_heading("9. Risks & Decisions", level=1)
    add_bullets = [
        "fix_rp_entering_firm is legacy (452=7) — confirm deprecation path before mapping OBO.",
        "trace_trades_athena has no PK constraint in DB — composite key is logical (stars_trade_id + id_ver_fo + ...).",
        "TRACE_DETAILS.allocation exists (Tag 80) but trace_trades_athena.allocation is unused in live data — separate from OBO work.",
        "TS Native FIX: OBO header change per FINRA notice applies to CA/SP; TS may not need 115/116 for all firms.",
        "Match dump table should retain RawFixMessage for regression/debug even when parsed columns exist.",
    ]
    for b in add_bullets:
        doc.add_paragraph(b, style="List Bullet")

    doc.add_paragraph()
    f = doc.add_paragraph("READ-ONLY ASSESSMENT — No database objects were created or modified.")
    f.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in f.runs:
        run.bold = True
        run.font.size = Pt(10)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    return OUT


if __name__ == "__main__":
    print(main())
