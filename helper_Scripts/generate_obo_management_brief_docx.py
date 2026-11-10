"""Short management brief: OnBehalfOf reporting Adapter → Gateway → FINRA."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "TRACE_OnBehalfOf_Management_Brief.docx"


def build() -> Path:
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)

    t = doc.add_heading("On Behalf Of (OBO) Trade Reporting to FINRA", 0)
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = sub.add_run("Management brief — how client identity reaches FINRA via TRACE")
    r.italic = True
    doc.add_paragraph(f"Date: {datetime.now():%B %d, %Y}")
    doc.add_paragraph()

    doc.add_heading("Purpose of this document", level=1)
    doc.add_paragraph(
        "This brief explains how trades reported on behalf of a client firm are identified when sent "
        "from our systems to FINRA TRACE under the new Native FIX protocol. It covers the path from "
        "the upstream adapter through the TRACE gateway to FINRA, without technical implementation detail."
    )

    doc.add_heading("1. What is On Behalf Of reporting?", level=1)
    doc.add_paragraph(
        "A Service Bureau (or reporting agent) connects to FINRA using its own FIX session but submits "
        "trades that belong to different client firms. FINRA must know which client each trade belongs to."
    )
    doc.add_paragraph(
        "Under Native FIX (effective 2026), this is done using two standard FIX header fields:"
    )
    for line in [
        "OnBehalfOfCompID (Tag 115) — the client’s 4-character MPID",
        "OnBehalfOfSubID (Tag 116) — the client’s I1I2 identifier assigned by NASDAQ",
    ]:
        doc.add_paragraph(line, style="List Bullet")
    doc.add_paragraph(
        "Previously, the same business need — telling FINRA which client a bureau trade belongs to — was "
        "handled differently. FINRA has retired that legacy mechanism on Native FIX; the header tags replace it."
    )

    doc.add_heading("1.1 Legacy approach — Entering Firm party (retired on Native FIX)", level=2)
    doc.add_paragraph(
        "On legacy FIX, the Service Bureau did not put the client identity in the message header. Instead, "
        "the gateway added an extra participant row inside the trade message body, on the reporting side of "
        "the trade. FINRA called this party role “Entering Firm.”"
    )
    doc.add_paragraph("The legacy pattern used these FIX fields inside the trade body (Parties block):")
    add_table_simple(
        doc,
        ["FIX tag", "Field name", "Legacy value (Service Bureau example)", "Purpose"],
        [
            ["453", "NoPartyIDs", "3 (not 2)", "Count of parties on reporting side — one more than today"],
            ["448", "PartyID", "SB01 (bureau MPID)", "MPID of the Service Bureau"],
            ["452", "PartyRole", "7 = Entering Firm", "Identified the bureau as the entering/reporting agent"],
            ["447", "PartyIDSource", "C", "FINRA mnemonic"],
            ["448", "PartyID", "ABCD (client MPID)", "Separate row — Executing Firm (actual client)"],
            ["452", "PartyRole", "1 = Executing Firm", "The firm that owns the trade"],
            ["448", "PartyID", "0123", "Clearing firm number (if applicable)"],
            ["452", "PartyRole", "83 = Clearing Firm", "Clearing account on reporting side"],
        ],
    )
    doc.add_paragraph(
        "In plain terms: the bureau appeared twice in the message structure — once as Entering Firm (role 7) "
        "and the client appeared as Executing Firm (role 1). The contra side was unchanged (Contra Firm, role 17)."
    )
    doc.add_paragraph("In our database, this legacy pattern was reflected in columns such as:")
    add_table_simple(
        doc,
        ["Database column (client tables)", "Mapped to", "Notes"],
        [
            ["fix_rp_entering_firm", "PartyID where PartyRole = 7", "Reporting-side Entering Firm MPID"],
            ["fix_cp_entering_firm", "Contra-side entering firm (if used)", "Rare; same legacy concept"],
            ["fix_rp_executing_firm", "PartyID where PartyRole = 1", "Executing / reporting firm MPID"],
            ["id_jpm_mpid", "Reporting party MPID", "Still used — not the same as OBO client id"],
        ],
    )
    doc.add_paragraph(
        "These entering-firm columns must not be repurposed for Native FIX OBO. They represent the retired "
        "PartyRole 7 model, not Tags 115/116."
    )

    doc.add_heading("1.2 Native FIX approach — header tags (current)", level=2)
    doc.add_paragraph(
        "On Native FIX, the bureau no longer adds an Entering Firm row in the trade body. The client is "
        "identified in the FIX message header before the trade details:"
    )
    add_table_simple(
        doc,
        ["FIX tag", "Field name", "Location", "Value (example)", "Replaces"],
        [
            ["115", "OnBehalfOfCompID", "Message header", "ABCD (client MPID)", "Client identity (was only in body as Executing Firm context)"],
            ["116", "OnBehalfOfSubID", "Message header", "2222 (client I1I2)", "NASDAQ client sub-id (new explicit header field)"],
            ["49", "SenderCompID", "Session header", "WXYZ (bureau MPID)", "Unchanged — physical connection is still the bureau"],
            ["128", "DeliverToCompID", "Outbound ack header", "ABCD", "FINRA echoes 115 back to bureau on responses"],
            ["129", "DeliverToSubID", "Outbound ack header", "2222", "FINRA echoes 116 back to bureau"],
        ],
    )
    doc.add_paragraph(
        "The trade body still contains Executing Firm (role 1), Contra Firm (role 17), and Clearing (role 83) "
        "as before — but PartyRole 7 (Entering Firm) is removed. Reporting side typically has two parties "
        "(executing + clearing), not three."
    )
    doc.add_paragraph("Planned database fields for Native FIX OBO:")
    add_table_simple(
        doc,
        ["New column", "FIX tag", "Table", "Purpose"],
        [
            ["on_behalf_of_comp_id", "115", "trace_trades_athena / trace_trades", "Client MPID from adapter"],
            ["on_behalf_of_sub_id", "116", "trace_trades_athena / trace_trades", "Client I1I2 from adapter"],
            ["FixOnBehalfOfCompID", "115", "TRACE_DETAILS", "Gateway inbound header capture"],
            ["FixOnBehalfOfSubID", "116", "TRACE_DETAILS", "Gateway inbound header capture"],
            ["FixDeliverToCompID", "128", "TRACE_DETAILS", "FINRA outbound ack echo"],
            ["FixDeliverToSubID", "129", "TRACE_DETAILS", "FINRA outbound ack echo"],
        ],
    )

    doc.add_heading("1.3 Side-by-side summary (management view)", level=2)
    add_table_simple(
        doc,
        ["Question", "Legacy FIX", "Native FIX"],
        [
            ["How does FINRA know the client?", "Client as Executing Firm (role 1) in body + bureau as Entering Firm (role 7)", "Tags 115 and 116 in message header"],
            ["How is the bureau identified?", "Extra party row (role 7) in trade body", "SenderCompID on FIX session (unchanged)"],
            ["How many parties on reporting side?", "Often 3 (Entering + Executing + Clearing)", "Typically 2 (Executing + Clearing)"],
            ["How does bureau get ack routed to client?", "DeliverToCompID on outbound (limited)", "Tags 128 and 129 explicitly echo 115/116"],
            ["Applies to", "Legacy FIX ports", "Native FIX ports (CA/SP per FINRA notice)"],
        ],
    )

    doc.add_heading("2. End-to-end flow (Adapter → Gateway → FINRA)", level=1)
    doc.add_paragraph(
        "The reporting chain has three main stages. Each stage has a clear responsibility."
    )

    stages = [
        (
            "Stage 1 — Adapter / client source (Stars, Athena)",
            [
                "A trade is captured in the firm’s source system with the correct client context.",
                "When the trade is for a Service Bureau client, the adapter records the client MPID and I1I2 "
                "(planned database fields: on_behalf_of_comp_id, on_behalf_of_sub_id on trace_trades_athena).",
                "For direct reporting (no bureau), these fields remain empty — the reporting firm’s own MPID is used.",
                "The adapter does not speak to FINRA directly; it prepares data for the TRACE gateway.",
            ],
        ),
        (
            "Stage 2 — TRACE gateway",
            [
                "The gateway reads the staged trade and builds a FIX Trade Capture Report message.",
                "If OBO fields are present, the gateway places them in the FIX message header:",
                "  • Tag 115 = client MPID",
                "  • Tag 116 = client I1I2",
                "The gateway must NOT add PartyRole 7 (Entering Firm) on Native FIX — that step is removed.",
                "The gateway’s own SenderCompID remains the Service Bureau MPID (e.g. JPMS).",
                "TargetCompID is always FNRA; TargetSubID is CA, SP, or TS depending on product.",
                "The gateway sends the message over the established FIX session (Primary/Secondary).",
                "A copy of the raw FIX traffic is stored in fix_eng_* tables for audit and troubleshooting.",
                "Parsed business fields are written to TRACE_DETAILS for operations and testing.",
            ],
        ),
        (
            "Stage 3 — FINRA TRACE",
            [
                "FINRA receives the message and attributes the trade to the client identified in Tags 115 and 116.",
                "FINRA validates the trade and returns an acknowledgement (e.g. CAEN for corporates).",
                "On the outbound acknowledgement, FINRA echoes the client identity back to the bureau:",
                "  • Tag 128 DeliverToCompID = value from Tag 115",
                "  • Tag 129 DeliverToSubID = value from Tag 116",
                "This allows the Service Bureau to route the response to the correct client system.",
            ],
        ),
    ]
    for title, bullets in stages:
        doc.add_heading(title, level=2)
        for b in bullets:
            doc.add_paragraph(b, style="List Bullet")

    doc.add_heading("3. Flow diagram (conceptual)", level=1)
    flow = (
        "[Client trade in Stars/Athena]\n"
        "         |\n"
        "         v\n"
        "[Adapter sets client MPID + I1I2 on trade record]\n"
        "         |\n"
        "         v\n"
        "[TRACE Gateway reads trade]\n"
        "         |\n"
        "         +--> FIX header: 115=Client MPID, 116=Client I1I2\n"
        "         +--> FIX body: trade terms (price, quantity, parties, etc.)\n"
        "         |\n"
        "         v\n"
        "[FINRA TRACE — validates & accepts]\n"
        "         |\n"
        "         v\n"
        "[FINRA ack — header 128/129 echo client ID back to bureau]"
    )
    for line in flow.splitlines():
        p = doc.add_paragraph(line, style="No Spacing")
        for r in p.runs:
            r.font.name = "Consolas"
            r.font.size = Pt(9)

    doc.add_heading("4. Example (Service Bureau with two clients)", level=1)
    doc.add_paragraph(
        "The bureau operates one FIX connection (SenderCompID = WXYZ) but reports for multiple clients:"
    )
    add_table_simple(
        doc,
        ["Client", "Tag 115 (OnBehalfOfCompID)", "Tag 116 (OnBehalfOfSubID)"],
        [
            ["Client A", "ABCD", "2222"],
            ["Client B", "EFGH", "3333"],
        ],
    )
    doc.add_paragraph(
        "Each trade message includes the appropriate 115/116 pair in the header. FINRA processes the "
        "trade under the client’s identity while the physical connection remains the bureau’s."
    )

    doc.add_heading("5. What changed with Native FIX", level=1)
    doc.add_paragraph(
        "The business outcome is unchanged — FINRA still needs to know which client a bureau trade belongs to. "
        "Only where and how that information is carried in the FIX message changed:"
    )
    add_table_simple(
        doc,
        ["Aspect", "Before (legacy)", "Now (Native FIX)"],
        [
            ["Client MPID", "PartyID + PartyRole 1 (Executing Firm) in body", "Tag 115 OnBehalfOfCompID in header"],
            ["Client I1I2", "Not in a standard header field", "Tag 116 OnBehalfOfSubID in header"],
            ["Bureau identification", "PartyID + PartyRole 7 (Entering Firm) in body", "SenderCompID only — no role 7"],
            ["Retired field", "452 = 7 (Entering Firm)", "Rejected on Native FIX CA/SP if submitted"],
            ["FINRA ack routing", "DeliverToCompID (partial legacy use)", "Tags 128 and 129 echo 115/116"],
            ["Our DB (legacy)", "fix_rp_entering_firm / fix_cp_entering_firm", "on_behalf_of_* + FixOnBehalfOf* / FixDeliverTo*"],
            ["Ports", "Legacy FIX", "Native FIX ports required"],
        ],
    )
    doc.add_paragraph(
        "Migration impact: adapter and gateway logic that populated Entering Firm parties or "
        "fix_rp_entering_firm must be updated to populate Tags 115/116 instead. Regression tests should "
        "confirm Entering Firm is absent and OBO headers are present on bureau trades."
    )

    doc.add_heading("6. What management should know", level=1)
    for item in [
        "OBO applies when a Service Bureau (or similar arrangement) reports trades for multiple MPIDs on one connection.",
        "Client MPID and I1I2 must be correct at the adapter — errors propagate to FINRA and cause rejects.",
        "Gateway upgrade is required to populate Tags 115/116 and to read Tags 128/129 on responses.",
        "Database fields are being added to capture OBO data for audit, testing, and client reporting.",
        "Treasury (TS) OBO header rules differ slightly from Corporates/Agency and Securitized Products per FINRA notice.",
        "Attachment B (Service Bureau Supplement) must be in place before bureau reporting is permitted.",
    ]:
        doc.add_paragraph(item, style="List Bullet")

    doc.add_heading("7. Related deliverables", level=1)
    for item in [
        "TRACE_Master_Assessment_Native_FIX_v2.1.docx — full technical assessment",
        "TRACE_DB_OBO_Column_Design.sql — database column definitions",
        "FINRA Native FIX specifications (CA v2.1, SP v2.1a, TS v2.1)",
    ]:
        doc.add_paragraph(item, style="List Bullet")

    doc.add_paragraph()
    f = doc.add_paragraph("Internal use — TRACE stress testing & Native FIX migration program")
    f.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for r in f.runs:
        r.italic = True
        r.font.size = Pt(9)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    return OUT


def add_table_simple(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    t = doc.add_table(rows=1 + len(rows), cols=len(headers))
    t.style = "Table Grid"
    for i, h in enumerate(headers):
        t.rows[0].cells[i].text = h
    for ri, row in enumerate(rows):
        for ci, val in enumerate(row):
            t.rows[ri + 1].cells[ci].text = val
    doc.add_paragraph()


if __name__ == "__main__":
    print(build())
