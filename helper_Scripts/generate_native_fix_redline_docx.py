"""Native FIX redline focus doc: OBO, Entering Firm, Parties, CAMA (no DB changes)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from docx.enum.text import WD_COLOR_INDEX

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "TRACE_Native_FIX_Redline_OBO_Match_Parties.docx"

RED = RGBColor(0xC0, 0x00, 0x00)


def shade(cell, fill: str = "FCE4D6") -> None:
    el = OxmlElement("w:shd")
    el.set(qn("w:fill"), fill)
    cell._tc.get_or_add_tcPr().append(el)


def add_table(doc: Document, headers: list[str], rows: list[list[str]]) -> None:
    t = doc.add_table(rows=1 + len(rows), cols=len(headers))
    t.style = "Table Grid"
    for i, h in enumerate(headers):
        t.rows[0].cells[i].text = h
        shade(t.rows[0].cells[i], "D9E2F3")
    for ri, row in enumerate(rows):
        for ci, val in enumerate(row):
            t.rows[ri + 1].cells[ci].text = val
    doc.add_paragraph()


def para_redline(doc: Document, removed: str | None, new: str | None, context: str = "") -> None:
    p = doc.add_paragraph()
    if context:
        p.add_run(context)
    if removed:
        r = p.add_run(removed)
        r.font.color.rgb = RED
        r.font.strike = True
    if removed and new:
        p.add_run("  →  ")
    if new:
        r = p.add_run(new)
        r.font.color.rgb = RED
        r.bold = True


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


def add_note(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.italic = True


def legend(doc: Document) -> None:
    doc.add_paragraph("Redline legend:")
    add_removed(doc, "Red strikethrough = removed or retired in Native FIX v2.0+")
    add_new(doc, "Red bold = new or required in Native FIX v2.0+")
    doc.add_paragraph("Black text = unchanged narrative still present in v2.1 PDF (may be stale — see notes).")


def build() -> Path:
    doc = Document()
    doc.styles["Normal"].font.name = "Calibri"
    doc.styles["Normal"].font.size = Pt(11)

    t = doc.add_heading("TRACE Native FIX — Focused Redline Assessment", 0)
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    s = doc.add_paragraph()
    s.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = s.add_run(
        "Document vs prior version · OnBehalfOf / DeliverTo · Entering Firm removal · "
        "Parties block · Confirmed Match Status (CAMA/SPMA/TSMA)"
    )
    r.italic = True
    doc.add_paragraph(f"Prepared: {datetime.now():%Y-%m-%d}  |  Sources: CA/SP/TS Native FIX v2.1 (+ SP v2.1a), FINRA Technical Notice Dec 2025")
    doc.add_paragraph()

    legend(doc)

    # --- 1. VERSION REDLINE ---
    doc.add_heading("1. Changes in Specification vs Previous Version", level=1)

    doc.add_heading("1.1 Version map", level=2)
    add_table(
        doc,
        ["Product", "Current", "Prior", "What changed for THIS focus area"],
        [
            ["CA", "v2.1 (Feb 2026)", "v2.0 (Dec 2025)", "No further OBO/Match/Party changes in 2.1"],
            ["SP", "v2.1a (Apr 2026)", "v2.1 → v2.0", "No further OBO/Match/Party changes in 2.1/2.1a"],
            ["TS", "v2.1 (Feb 2026)", "v2.0 (Dec 2025)", "Match + TransactTime in 2.0; OBO header change N/A for TS per FINRA notice"],
            ["All", "Native FIX 2.x", "Legacy FIX 1.x", "OBO headers + CAMA + reject refresh = Native only"],
        ],
    )

    doc.add_heading("1.2 Redline by topic — Native FIX v2.0 vs Legacy / prior", level=2)
    doc.add_paragraph("Items below are the substantive deltas for OBO, parties, and match. v2.1 only adds Tag 80 AllocQty (out of scope here).")

    redlines = [
        (
            "Service Bureau client identification",
            "Extra party on reporting side: 448=Service Bureau MPID, 452=7 (Entering Firm), 447=C",
            "FIX session header only: 115 OnBehalfOfCompID (client MPID), 116 OnBehalfOfSubID (client I1I2). No Entering Firm party row.",
        ),
        (
            "Outbound ack routing to bureau client",
            "(Implicit via Entering Firm party)",
            "Outbound header 128 DeliverToCompID + 129 DeliverToSubID echo inbound 115/116",
        ),
        (
            "PartyRole enumeration (452)",
            "Valid value 7 = Entering Firm in trade body party groups",
            "7 = Entering Firm removed from applicable PartyRole values (CA/SP Native FIX)",
        ),
        (
            "Match confirmation outbound",
            "Not available on legacy FIX ports",
            "New §5.1.11 CAMA (CA), SPMA (SP), §5.2.7 TSMA (TS) — Confirmed Match Status",
        ),
        (
            "Custom match tags (§6.1)",
            "22027 MatchControlDate, 22028 MatchTradeID not in legacy",
            "Added to enumerations; populated on CAMA/SPMA/TSMA",
        ),
        (
            "MessageEventSource (1011)",
            "CAEN, SPEN, TSEN, CACX, …",
            "Added CAMA / SPMA / TSMA for match status messages",
        ),
        (
            "Inbound header (Service Bureau)",
            "115/116 not documented in legacy 1.x Native path",
            "115 OnBehalfOfCompID, 116 OnBehalfOfSubID on inbound TCR header (§3.13.1)",
        ),
        (
            "Outbound header (Service Bureau)",
            "128/129 not documented in legacy",
            "128 DeliverToCompID, 129 DeliverToSubID on outbound ack (§3.13.2)",
        ),
    ]
    add_table(doc, ["Topic", "Prior (legacy / pre-2.0)", "Native FIX v2.0+ (current)"], redlines)

    doc.add_heading("1.3 v2.1 / v2.1a delta (latest vs immediate prior)", level=2)
    add_note(
        doc,
        "For OBO, DeliverTo, Entering Firm, Parties, and Match Status: no specification change between v2.0 and v2.1. "
        "SP v2.1a only clarifies Factor (228) whitespace and removes stale 22007 references.",
    )
    para_redline(
        doc,
        None,
        "v2.1: Tag 80 AllocQty only (SR-FINRA-2025-008) — not covered in this document.",
        "",
    )

    doc.add_heading("1.4 Spec inconsistency (PM flag)", level=2)
    add_note(
        doc,
        "The v2.1 PDF revision history states v2.0 “Removed use of Entering Firm (452=7)”, and the FINRA "
        "Technical Notice (Dec 2025) confirms retirement of 452=7 for CA/SP Native FIX. However, the v2.1 PDF "
        "still contains legacy narrative in §4.5.7 (PartyRole=7 required) and Example 8.7 (Service Bureau with "
        "452=7). Implementation should follow Native FIX v2.0 revision + Technical Notice, not the stale example text."
    )
    para_redline(
        doc,
        "§4.5.7: PartyRole must be set to 7, Entering Firm — extra bureau party on reporting side",
        "§4.5.7 (first bullets): must include Tags 115 and 116; outbound returns 128 and 129",
    )

    # --- 2. OBO HEADERS ---
    doc.add_heading("2. OnBehalfOfCompID, OnBehalfOfSubID, DeliverToCompID, DeliverToSubID", level=1)

    doc.add_heading("2.1 FIX tag reference", level=2)
    add_table(
        doc,
        ["Tag", "Field", "Direction", "Req", "Purpose"],
        [
            ["115", "OnBehalfOfCompID", "Inbound (client → FINRA)", "Optional*", "4-char MPID of customer/client when Service Bureau reports OBO"],
            ["116", "OnBehalfOfSubID", "Inbound", "Optional*", "I1I2 assigned by NASDAQ per client agreement"],
            ["128", "DeliverToCompID", "Outbound (FINRA → client)", "Conditional", "Echo of Tag 115 to service bureau on acks"],
            ["129", "DeliverToSubID", "Outbound", "Conditional", "Echo of Tag 116 to service bureau"],
        ],
    )
    doc.add_paragraph("*Required when Service Bureau submits on behalf of a client (§4.5.7). Optional for regular BD using multiple MPIDs on one session.")

    doc.add_heading("2.2 Inbound header (§3.13.1) — NEW in Native FIX v2.0", level=2)
    add_new(doc, "Tag 115 OnBehalfOfCompID — customer MPID when bureau sends on behalf of client; also usable by BD for customer MPID on a shared connection.")
    add_new(doc, "Tag 116 OnBehalfOfSubID — customer I1I2; returned on outbound as 129.")
    doc.add_paragraph("Session context (unchanged): 49 SenderCompID = bureau MPID; 56 TargetCompID = FNRA; 57 TargetSubID = CA | SP | TS.")

    doc.add_heading("2.3 Outbound header (§3.13.2) — NEW in Native FIX v2.0", level=2)
    add_new(doc, "Tag 128 DeliverToCompID — Your MPID as stated in Tag 115 in the inbound message is returned to the service bureau.")
    add_new(doc, "Tag 129 DeliverToSubID — Your I1I2 as stated in Tag 116 in the inbound message is returned to the service bureau.")
    doc.add_paragraph("Typical flow: Bureau sends TCR with 115=ABCD, 116=2222 → FINRA ack (CAEN) includes 128=ABCD, 129=2222.")

    doc.add_heading("2.4 Service Bureau port example (§4.5.7)", level=2)
    add_table(
        doc,
        ["Client", "115 OnBehalfOfCompID", "116 OnBehalfOfSubID"],
        [
            ["Client #1", "ABCD", "2222"],
            ["Client #2", "EFGH", "3333"],
            ["Client #3", "IJKL", "4444"],
            ["Client #4", "MNOP", "5555"],
        ],
    )
    doc.add_paragraph("Shared session: SenderCompID WXYZ (bureau), SenderSubID 1111, TargetSubID CA.")

    doc.add_heading("2.5 Database mapping (trace_fix — design only)", level=2)
    doc.add_paragraph(
        "Full column specifications, ALTER TABLE scripts, and indexes: "
        "docs/TRACE_DB_OBO_Column_Design.docx and docs/TRACE_DB_OBO_Column_Design.sql"
    )
    add_table(
        doc,
        ["FIX tag", "FIX field", "Direction", "SQL type", "Max size", "Nullable"],
        [
            ["115", "OnBehalfOfCompID", "Inbound", "varchar", "4", "YES"],
            ["116", "OnBehalfOfSubID", "Inbound", "varchar", "8", "YES"],
            ["128", "DeliverToCompID", "Outbound", "varchar", "4", "YES"],
            ["129", "DeliverToSubID", "Outbound", "varchar", "8", "YES"],
        ],
    )
    doc.add_heading("2.5.1 trace_trades_athena & trace_trades (client)", level=3)
    add_table(
        doc,
        ["Column", "SQL type", "Null", "FIX", "Notes"],
        [
            ["on_behalf_of_comp_id", "varchar(4)", "YES", "115", "Client MPID — Stars/adapter"],
            ["on_behalf_of_sub_id", "varchar(8)", "YES", "116", "Client I1I2; NULL if direct BD"],
        ],
    )
    doc.add_heading("2.5.2 TRACE_DETAILS (gateway)", level=3)
    add_table(
        doc,
        ["Column", "SQL type", "Null", "FIX", "Direction"],
        [
            ["FixOnBehalfOfCompID", "varchar(4)", "YES", "115", "Inbound TCR"],
            ["FixOnBehalfOfSubID", "varchar(8)", "YES", "116", "Inbound TCR"],
            ["FixDeliverToCompID", "varchar(4)", "YES", "128", "Outbound ack"],
            ["FixDeliverToSubID", "varchar(8)", "YES", "129", "Outbound ack"],
        ],
    )
    doc.add_heading("2.5.3 Do not reuse (legacy)", level=3)
    add_table(
        doc,
        ["Existing column", "Type", "Reason"],
        [
            ["fix_rp_entering_firm", "varchar(4)", "Legacy 452=7 Entering Firm — retired"],
            ["fix_cp_entering_firm", "varchar(4)", "Same — contra legacy"],
            ["id_jpm_mpid", "varchar(4)", "Executing firm MPID, not OBO client"],
        ],
    )
    add_removed(doc, "Do not map OBO to fix_rp_entering_firm / fix_cp_entering_firm — those are legacy Entering Firm (452=7) slots.")

    # --- 3. ENTERING FIRM ---
    doc.add_heading("3. Removal of Entering Firm (452 = 7)", level=1)

    doc.add_heading("3.1 What was removed (Native FIX v2.0)", level=2)
    add_removed(doc, "PartyRole 452 = 7 (Entering Firm) as a party row on the reporting side for Service Bureau trades.")
    add_removed(doc, "Third party on reporting side: 448 = Bureau MPID + 452 = 7 + 447 = C (per Example 8.7 legacy text).")
    add_new(doc, "Service Bureau identity moves to FIX header 115/116; client identity no longer duplicated as Entering Firm party.")

    doc.add_heading("3.2 FINRA Technical Notice (Dec 22, 2025)", level=2)
    doc.add_paragraph(
        "Corporate/Agency and Securitized Products only: Retirement of Tag 452 PartyRole value “7” (Entering Firm) "
        "and utilizing tags 115/116/128/129 in message headers for On Behalf Of reporting by Service Bureaus. "
        "Treasuries: OBO header change not listed; TS still has 115/116 in spec header section for general use."
    )

    doc.add_heading("3.3 Party roles still valid after removal of 7", level=2)
    add_table(
        doc,
        ["452 value", "Role", "Typical side", "Notes"],
        [
            ["1", "Executing Firm", "Reporting", "Required on reporting side"],
            ["14", "Giveup Firm", "Either", "When give-up applies"],
            ["17", "Contra Firm", "Contra", "Required on contra side; CPID or C or A"],
            ["83", "Clearing Firm / Clearing Account", "Reporting", "Clearing firm number"],
        ],
    )
    add_removed(doc, "7 = Entering Firm — reject if submitted on Native FIX CA/SP ports (per v2.0 change intent).")

    # --- 4. PARTIES BLOCK ---
    doc.add_heading("4. Parties / NoPartyIDs (453) and PartyRole (452)", level=1)

    doc.add_heading("4.1 Parties block structure (unchanged framework)", level=2)
    doc.add_paragraph(
        "TrdCapRptSideGrp (552) always has NoSides = 2 (except Trade Cancel = reporting side only). "
        "Each side contains repeating group 453 NoPartyIDs with nested 448 PartyID, 447 PartyIDSource, 452 PartyRole, "
        "optional 802/523/803 for branch (PartySubID only for PartyRole 1 or 17)."
    )

    doc.add_heading("4.2 Redline — PartyRole valid values in §5.1.1 TCR (trade entry)", level=2)
    doc.add_paragraph("PDF v2.1 still lists under party source/role area:")
    add_removed(doc, "7 = Entering Firm (listed adjacent to 14 Giveup, 17 Contra in §5.1.1 — should be treated as REMOVED for Native FIX despite PDF text)")
    doc.add_paragraph("Still valid:")
    add_table(
        doc,
        ["Tag", "Field", "Reporting side", "Contra side"],
        [
            ["453", "NoPartyIDs", "Count of parties (executing + clearing + give-up)", "Typically 1 (contra firm only) unless locked-in"],
            ["448", "PartyID", "MPID or clearing number", "MPID, C, or A"],
            ["447", "PartyIDSource", "C = FINRA mnemonic", "C"],
            ["452", "PartyRole", "1 Executing, 83 Clearing, 14 Give-up", "17 Contra (+ locked-in extras)"],
            ["802/523/803", "PartySubID", "Branch (role 1 or 17)", "Contra branch only if 22013=Y"],
        ],
    )

    doc.add_heading("4.3 Side rules (unchanged)", level=2)
    doc.add_paragraph("• Reporting side must include PartyRole = 1 (Executing Firm).")
    doc.add_paragraph("• Contra side must include PartyRole = 17 (Contra Firm).")
    doc.add_paragraph("• Locked-in (22013=Y): contra may also carry 528, 12, 523, 1042; seller perspective required.")
    doc.add_paragraph("• Non-locked-in: contra must NOT repeat 528, 12, 523, 1042 — reject if submitted.")

    doc.add_heading("4.4 CAMA match message — simplified party model", level=2)
    doc.add_paragraph("On Confirmed Match Status, parties are minimal:")
    add_table(
        doc,
        ["Side (54)", "453", "448", "452", "Notes"],
        [
            ["2 Sell (executing example)", "1", "ABCD", "1 Executing Firm", "Executing firm leg only"],
            ["1 Buy (contra example)", "1", "EFGH", "17 Contra Firm", "Contra firm leg only"],
        ],
    )
    doc.add_paragraph("No Give-up, Clearing, or Entering Firm rows on CAMA — only executing vs contra MPIDs from matched reports.")

    # --- 5. CAMA ---
    doc.add_heading("5. Trade Capture Report — Confirmed Match Status", level=1)

    doc.add_heading("5.1 Message identity by product", level=2)
    add_table(
        doc,
        ["Product", "Section", "MessageEventSource (1011)", "MsgType"],
        [
            ["CA", "§5.1.11", "CAMA", "AE"],
            ["SP", "§5.1.11", "SPMA", "AE"],
            ["TS", "§5.2.7", "TSMA", "AE"],
        ],
    )
    add_new(doc, "Entire section §5.1.11 / §5.2.7 — NEW in Native FIX v2.0 (not in legacy 1.x).")

    doc.add_heading("5.2 When FINRA sends match status", level=2)
    doc.add_paragraph("• Matched: inter-dealer compared trades match.")
    doc.add_paragraph("• Unmatched: previously matched trade becomes unmatched (cancel/correct). Open trades do not get unmatched notifications.")
    doc.add_paragraph("• Bulk match (1:N, N:1, N:N): one CAMA per executing-firm trade leg; same 22028 MatchTradeID across legs.")
    doc.add_paragraph("• Does NOT generate for: Customer trades, Affiliate trades, Locked-in trades.")

    doc.add_heading("5.3 Key fields — CAMA outbound", level=2)
    add_table(
        doc,
        ["Tag", "Field", "Req", "Matched example", "Unmatched example"],
        [
            ["1011", "MessageEventSource", "F", "CAMA", "CAMA"],
            ["571", "TradeReportID", "Y", "FINRA-assigned (not control #)", "Same"],
            ["22011", "ControlDate", "F", "Executing firm control date", "Same"],
            ["1003", "TradeID", "F", "2000000081", "Same"],
            ["22027", "MatchControlDate", "F", "20260102", "20260102"],
            ["22028", "MatchTradeID", "F*", "2000000107", "2000000107"],
            ["573", "MatchStatus", "F", "0 = Matched", "1 = Unmatched"],
            ["487", "TradeReportTransType", "F", "3 = Release", "3 = Release"],
            ["856", "TradeReportType", "F", "0 Matched context", "1 Unmatched context"],
            ["570", "PreviouslyReported", "Y", "N", "N"],
            ["48/455", "CUSIP/Symbol", "Y/F", "From matched reports", "Same"],
            ["32/31", "LastQty/LastPx", "Y", "From matched reports", "Same"],
            ["75", "TradeDate", "Y", "From matched reports", "Same"],
            ["60", "TransactTime", "Y", "FINRA UTC timestamp", "Same"],
            ["552", "NoSides", "Y", "2", "2"],
            ["54/453/448/452", "Sides + parties", "Y", "Exec + Contra only", "Same"],
            ["797", "CopyMsgIndicator", "Opt", "Drop copy Y/N", "Same"],
        ],
    )

    doc.add_heading("5.4 Match vs trade ack (CAEN) — redline distinction", level=2)
    add_table(
        doc,
        ["Aspect", "CAEN / SPEN / TSEN (existing)", "CAMA / SPMA / TSMA (NEW)"],
        [
            ["1011", "CAEN / SPEN / TSEN", "CAMA / SPMA / TSMA"],
            ["Purpose", "Trade accepted / alleged terms", "Match or unmatched status vs contra"],
            ["573 MatchStatus", "N/A", "0 or 1"],
            ["22027/22028", "N/A", "Match event date + match control number"],
            ["Who receives", "Reporting + contra (allege)", "Both parties of matched inter-dealer trade"],
        ],
    )

    doc.add_heading("5.5 Example 8.8 Matched (summary)", level=2)
    doc.add_paragraph(
        "ABCD (sell, executing) matched EFGH (buy, contra) on 2026-01-02. "
        "573=0, 22027=20260102, 22028=2000000107, 1003=2000000081. "
        "Side 2 → ABCD role 1; Side 1 → EFGH role 17."
    )

    doc.add_heading("5.6 Gateway / DB implications", level=2)
    add_new(doc, "TRACE_DETAILS.FixMessageEventSource must accept CAMA | SPMA | TSMA (today only CAEN/SPEN seen in UAT).")
    add_new(doc, "New match columns: FixMatchStatus (573), FixMatchControlDate (22027), FixMatchTradeID (22028).")
    add_new(doc, "Separate FINRA_MATCH_TRADE_DUMP table recommended for raw CAMA payloads and bulk-match correlation.")

    doc.add_heading("6. Implementation checklist", level=1)
    checklist = [
        "Stop populating 452=7 Entering Firm on Native FIX CA/SP.",
        "Populate 115/116 on inbound TCR when Service Bureau OBO applies.",
        "Parse 128/129 on outbound CAEN/SPEN/TSEN and CAMA/SPMA/TSMA.",
        "Reduce reporting-side party count by 1 (remove bureau Entering Firm row).",
        "Implement CAMA/SPMA/TSMA handler; update TradeStatus if business rules require.",
        "Align DB columns per TRACE_DB_Assessment_OBO_Match_v2.1.docx (design only until DBA approves).",
        "Update Example 8.7-based test data — bureau via header not party 7.",
    ]
    for item in checklist:
        doc.add_paragraph(item, style="List Bullet")

    doc.add_paragraph()
    f = doc.add_paragraph("Reference PDFs: FINRA Native FIX CA v2.1, SP v2.1a, TS v2.1 | Technical Notice: trace-transitioning-to-finra-native-fix")
    f.alignment = WD_ALIGN_PARAGRAPH.CENTER

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    return OUT


if __name__ == "__main__":
    print(build())
