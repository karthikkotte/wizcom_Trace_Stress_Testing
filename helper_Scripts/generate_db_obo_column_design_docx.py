"""Generate Word doc: TRACE_DB_OBO_Column_Design (full column specs)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "TRACE_DB_OBO_Column_Design.docx"
SQL_REF = ROOT / "docs" / "TRACE_DB_OBO_Column_Design.sql"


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


def add_code(doc: Document, text: str) -> None:
    for line in text.strip().splitlines():
        p = doc.add_paragraph(line, style="No Spacing")
        for r in p.runs:
            r.font.name = "Consolas"
            r.font.size = Pt(9)


def build() -> Path:
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)

    t = doc.add_heading("TRACE trace_fix — OnBehalfOf / DeliverTo Column Design", 0)
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = sub.add_run("Section 2.5 Database mapping — full column names, types, and sizes (DESIGN ONLY)")
    r.italic = True
    doc.add_paragraph(f"Prepared: {datetime.now():%Y-%m-%d %H:%M}")
    doc.add_paragraph(
        "Database: jdbc:sqlserver://192.168.1.14:1433;databaseName=trace_fix  |  "
        "FIX Native v2.0+: Tags 115, 116 (inbound header), 128, 129 (outbound header)"
    )
    doc.add_paragraph(
        "Companion DDL (commented): docs/TRACE_DB_OBO_Column_Design.sql — DO NOT RUN without DBA review."
    )

    doc.add_heading("1. FIX tag → column summary", level=1)
    add_table(
        doc,
        ["FIX tag", "FIX field", "Direction", "SQL column(s)", "SQL type", "Max size", "Nullable"],
        [
            ["115", "OnBehalfOfCompID", "Inbound header", "see §2–4", "varchar", "4", "YES"],
            ["116", "OnBehalfOfSubID", "Inbound header", "see §2–4", "varchar", "8", "YES"],
            ["128", "DeliverToCompID", "Outbound header", "see §4", "varchar", "4", "YES"],
            ["129", "DeliverToSubID", "Outbound header", "see §4", "varchar", "8", "YES"],
        ],
    )
    doc.add_paragraph(
        "Size rationale: varchar(4) aligns with existing MPID columns (id_jpm_mpid, fix_rp_executing_firm). "
        "varchar(8) for I1I2 — FINRA examples use 4-digit values (2222); extra headroom for NASDAQ sub-IDs."
    )

    doc.add_heading("2. trace_trades_athena (client / Stars source)", level=1)
    doc.add_paragraph(
        "Role: UAT and stress-test source table. Populated by Stars/adapter before gateway pickup."
    )
    add_table(
        doc,
        ["Column", "SQL type", "Null", "FIX tag", "Populated by", "Notes"],
        [
            ["on_behalf_of_comp_id", "varchar(4)", "YES", "115", "Stars INSERT/UPDATE", "Client MPID when bureau reports OBO"],
            ["on_behalf_of_sub_id", "varchar(8)", "YES", "116", "Stars INSERT/UPDATE", "Client I1I2; NULL for direct BD reporting"],
        ],
    )
    doc.add_paragraph("ALTER TABLE (design only):")
    add_code(
        doc,
        """
ALTER TABLE dbo.trace_trades_athena ADD
    on_behalf_of_comp_id   varchar(4)   NULL,  -- FIX 115 OnBehalfOfCompID
    on_behalf_of_sub_id    varchar(8)   NULL;  -- FIX 116 OnBehalfOfSubID
""",
    )
    doc.add_paragraph("When to set: Service Bureau or multi-MPID session — values copied into FIX header 115/116.")
    doc.add_paragraph("Leave NULL: Direct reporting (no OBO); bureau uses SenderCompID only.")
    doc.add_paragraph("Do NOT reuse for OBO:")
    add_table(
        doc,
        ["Existing column", "Type", "Reason"],
        [
            ["fix_rp_entering_firm", "varchar(4)", "Legacy PartyRole 452=7 Entering Firm — retired Native FIX"],
            ["fix_cp_entering_firm", "varchar(4)", "Same — contra side legacy Entering Firm"],
            ["id_jpm_mpid", "varchar(4)", "Reporting party MPID (executing firm), not OBO client"],
        ],
    )
    doc.add_paragraph("Optional index:")
    add_code(
        doc,
        """
CREATE NONCLUSTERED INDEX IX_trace_trades_athena_obo
    ON dbo.trace_trades_athena (on_behalf_of_comp_id, on_behalf_of_sub_id)
    WHERE on_behalf_of_comp_id IS NOT NULL;
""",
    )

    doc.add_heading("3. trace_trades (client production mirror)", level=1)
    doc.add_paragraph("Same column definitions as trace_trades_athena — keep both tables in sync.")
    add_table(
        doc,
        ["Column", "SQL type", "Null", "FIX tag"],
        [
            ["on_behalf_of_comp_id", "varchar(4)", "YES", "115"],
            ["on_behalf_of_sub_id", "varchar(8)", "YES", "116"],
        ],
    )
    add_code(
        doc,
        """
ALTER TABLE dbo.trace_trades ADD
    on_behalf_of_comp_id   varchar(4)   NULL,
    on_behalf_of_sub_id    varchar(8)   NULL;
""",
    )

    doc.add_heading("4. TRACE_DETAILS (gateway mirror)", level=1)
    doc.add_paragraph(
        "Role: One row per gateway message leg. Naming follows existing Fix* PascalCase "
        "(FixTradeReportID, FixMessageEventSource)."
    )
    add_table(
        doc,
        ["Column", "SQL type", "Null", "FIX tag", "Direction", "When populated"],
        [
            ["FixOnBehalfOfCompID", "varchar(4)", "YES", "115", "Inbound", "TCR request row — gateway outbound FIX header"],
            ["FixOnBehalfOfSubID", "varchar(8)", "YES", "116", "Inbound", "Same row as 115"],
            ["FixDeliverToCompID", "varchar(4)", "YES", "128", "Outbound", "CAEN/SPEN/TSEN/CAMA ack from FINRA"],
            ["FixDeliverToSubID", "varchar(8)", "YES", "129", "Outbound", "Echo of 116 on bureau ack"],
        ],
    )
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
    doc.add_heading("4.1 Correlation to existing TRACE_DETAILS keys", level=2)
    add_table(
        doc,
        ["Existing column", "SQL type", "Use with OBO"],
        [
            ["TraceID", "numeric(18,0) PK", "Row identity"],
            ["StarsReferenceID", "varchar(35)", "stars_trade_id"],
            ["TranID", "varchar(20)", "id_ver_fo"],
            ["FixTradeReportID", "varchar(30)", "Tag 571 message chain"],
            ["FixMessageEventSource", "varchar(4)", "CAEN, SPEN, CAMA, …"],
            ["ControlDate", "varchar(8)", "Tag 22011 — link inbound ↔ outbound"],
            ["ControlNumber", "numeric(10,0)", "Tag 1003"],
        ],
    )
    doc.add_heading("4.2 Validation rules", level=2)
    for rule in [
        "If FixOnBehalfOfCompID IS NOT NULL on inbound row, expect FixDeliverToCompID = same value on related CAEN/SPEN outbound row.",
        "Link legs by ControlDate + ControlNumber or FixTradeReportID chain.",
        "If FixOnBehalfOfCompID AND fix_rp_entering_firm both populated → legacy migration conflict (retire 452=7).",
    ]:
        doc.add_paragraph(rule, style="List Bullet")
    doc.add_paragraph("Optional index:")
    add_code(
        doc,
        """
CREATE NONCLUSTERED INDEX IX_TRACE_DETAILS_OBO
    ON dbo.TRACE_DETAILS (FixOnBehalfOfCompID, StarsReferenceID, TranID)
    WHERE FixOnBehalfOfCompID IS NOT NULL;
""",
    )

    doc.add_heading("5. TRACE_ALLEGE_DETAILS (optional)", level=1)
    doc.add_paragraph(
        "If CAAL/SPAL/TSAL allege rows require OBO/DeliverTo audit, add the same four Fix* columns:"
    )
    add_table(
        doc,
        ["Column", "SQL type", "Null"],
        [
            ["FixOnBehalfOfCompID", "varchar(4)", "YES"],
            ["FixOnBehalfOfSubID", "varchar(8)", "YES"],
            ["FixDeliverToCompID", "varchar(4)", "YES"],
            ["FixDeliverToSubID", "varchar(8)", "YES"],
        ],
    )

    doc.add_heading("6. Data flow", level=1)
    doc.add_paragraph(
        "trace_trades_athena.on_behalf_of_comp_id  →  FIX header 115  →  FINRA\n"
        "trace_trades_athena.on_behalf_of_sub_id   →  FIX header 116  →  FINRA\n"
        "FINRA ack 128/129  →  TRACE_DETAILS.FixDeliverToCompID / FixDeliverToSubID\n"
        "Inbound capture    →  TRACE_DETAILS.FixOnBehalfOfCompID / FixOnBehalfOfSubID"
    )

    doc.add_heading("7. Gateway mapping logic", level=1)
    add_code(
        doc,
        """
-- OUTBOUND (client → FINRA):
IF trace_trades_athena.on_behalf_of_comp_id IS NOT NULL
    FIX header 115 = on_behalf_of_comp_id
    FIX header 116 = on_behalf_of_sub_id   -- when I1I2 required
-- Do NOT add PartyRole 452=7 Entering Firm on Native FIX CA/SP

-- STRESS TEST ASSERT:
SELECT FixOnBehalfOfCompID, FixDeliverToCompID
FROM TRACE_DETAILS
WHERE StarsReferenceID = @stars_id AND FixMessageEventSource = 'CAEN'
-- expect FixDeliverToCompID = FixOnBehalfOfCompID when OBO trade
""",
    )

    doc.add_heading("8. Naming conventions (live schema)", level=1)
    add_table(
        doc,
        ["Layer", "Convention", "Example"],
        [
            ["Client tables", "snake_case", "on_behalf_of_comp_id, buyer_commission"],
            ["Gateway table", "PascalCase Fix* prefix", "FixTradeReportID, FixMessageEventSource"],
            ["MPID width", "varchar(4)", "id_jpm_mpid, fix_rp_executing_firm"],
        ],
    )

    doc.add_paragraph()
    f = doc.add_paragraph("DESIGN ONLY — No database objects were created or modified.")
    f.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in f.runs:
        run.bold = True

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    return OUT


if __name__ == "__main__":
    print(build())
