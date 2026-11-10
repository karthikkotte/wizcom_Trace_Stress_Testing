"""Generate MS Word document: TRACE FIX spec latest vs prior version change log."""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "TRACE_FIX_Specification_Change_Log_v2.1.docx"


def set_cell_shading(cell, fill_hex: str) -> None:
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), fill_hex)
    cell._tc.get_or_add_tcPr().append(shading)


def add_table(doc: Document, headers: list[str], rows: list[list[str]], header_fill: str = "D9E2F3") -> None:
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, h in enumerate(headers):
        hdr[i].text = h
        set_cell_shading(hdr[i], header_fill)
        for p in hdr[i].paragraphs:
            for run in p.runs:
                run.bold = True
    for r_idx, row in enumerate(rows):
        cells = table.rows[r_idx + 1].cells
        for c_idx, val in enumerate(row):
            cells[c_idx].text = val
    doc.add_paragraph()


def add_bullets(doc: Document, items: list[str]) -> None:
    for item in items:
        doc.add_paragraph(item, style="List Bullet")


def build() -> Path:
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    title = doc.add_heading("TRACE FIX Specification Change Log", 0)
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = sub.add_run("Latest vs Prior Versions — CA, SP, and TS (Native FIX)")
    run.italic = True
    run.font.size = Pt(12)

    doc.add_paragraph(
        "Business analyst summary of FINRA TRACE FIX specifications comparing the latest "
        "published versions against their immediate predecessors and the prior major Native FIX release."
    )
    doc.add_paragraph("Generated for: trace_StressTesting program")
    doc.add_paragraph()

    doc.add_heading("Document Sources", level=1)
    add_bullets(
        doc,
        [
            "Corporates & Agencies (CA) v2.1 — February 4, 2026",
            "Securitized Products (SP) v2.1a Native FIX — April 6, 2026",
            "Treasury Securities (TS) v2.1 — February 4, 2026",
        ],
    )
    doc.add_paragraph(
        "Note: FINRA publishes two parallel FIX lines — Legacy FIX (1.x) and Native FIX (2.x). "
        "The PDFs referenced here are all Native FIX. Native FIX v2.1 is effective June 8, 2026 per FINRA documentation."
    )

    doc.add_heading("1. Version Lineage at a Glance", level=1)
    add_table(
        doc,
        ["Product", "Current PDF", "Immediate Prior", "Major Prior Baseline"],
        [
            ["CA", "2.1 (Feb 4, 2026)", "2.0 (Dec 22, 2025)", "Legacy 1.5 / 1.6"],
            ["SP", "2.1a (Apr 6, 2026)", "2.1 → 2.0", "Legacy 1.7 / 1.8"],
            ["TS", "2.1 (Feb 4, 2026)", "2.0 (Dec 22, 2025)", "1.5 (Nov 2019)"],
        ],
    )

    doc.add_heading("2. Corporates & Agencies (CA) — v2.1 vs v2.0", level=1)
    doc.add_heading("2.1 Changes in v2.1 (only delta from v2.0)", level=2)
    add_table(
        doc,
        ["Area", "Old (v2.0)", "New (v2.1)"],
        [
            ["Tag 80 AllocQty", "Not in spec", "New field on trade entry, reversal, correction (inbound and outbound echoes)"],
            ["Business rule", "—", "Count of managed accounts (SR-FINRA-2025-008); values 2–99999; 0 and 1 invalid; reporting party only"],
            ["Reject codes", "No allocation rejects", "Native 751=030 INVALID ALLOCATIONS; Legacy 751=4071 INVALID ALLOCATIONS"],
            ["Section 6.1", "No Tag 80", "Tag 80 added to custom fields table"],
            ["Section 7.1", "No length rule for 80", "Max 5 digits; 0/1 not allowed"],
            ["Section 8", "Examples 8.1–8.9 only", "New Example 8.10 — inter-dealer trade with 80=5 on RP side"],
            ["All other v2.0 content", "Unchanged", "Unchanged (match msgs, OBO headers, reject table refresh, etc.)"],
        ],
    )
    doc.add_paragraph("v2.1 CA summary: One functional change — allocation reporting (Tag 80).")

    doc.add_heading("2.2 Changes in v2.0 vs Legacy 1.x", level=2)
    add_table(
        doc,
        ["Area", "Legacy (~1.5/1.6)", "Native FIX v2.0"],
        [
            ["Match confirmations", "Not available", "New §5.1.11 CAMA (Confirmed Match Status)"],
            ["Service Bureau OBO", "Entering Firm 452=7", "Retired 452=7; use header 115/116 in, 128/129 out"],
            ["Reject codes", "Legacy numbering", "Full refresh of §6.3 Native + Legacy tables"],
            ["Execution time", "Tag 22007 removed earlier", "Uses Tag 60 TransactTime"],
            ["Portfolio trades", "From 1.5", "22004=P retained"],
        ],
    )

    doc.add_heading("3. Securitized Products (SP)", level=1)
    doc.add_heading("3.1 v2.1a vs v2.1 (latest patch)", level=2)
    add_table(
        doc,
        ["Area", "v2.1", "v2.1a"],
        [
            ["Tag 228 Factor", "Present; space rule in field text", "Explicit note: no leading, trailing, or internal spaces — reject if present"],
            ["Tag 22007 Execution Time", "May still referenced in §4.6 Timestamps", "Removed from Timestamps and dates (execution = Tag 60 only)"],
            ["Tag 80 allocations", "Same as CA/TS", "No change from 2.1"],
            ["All other content", "—", "Unchanged"],
        ],
    )
    doc.add_paragraph("v2.1a SP summary: Documentation cleanup — Factor whitespace and 22007 removal; no new messages or tags beyond 2.1.")

    doc.add_heading("3.2 v2.1 vs v2.0", level=2)
    add_table(
        doc,
        ["Area", "v2.0", "v2.1"],
        [
            ["Tag 80 AllocQty", "Absent", "Introduced (same rules as CA)"],
            ["Reject 030 / 4071", "Absent", "INVALID ALLOCATIONS"],
            ["Example 8.10", "Absent", "New allocation example"],
            ["§6.1, §7.1", "No Tag 80", "Updated"],
        ],
    )

    doc.add_heading("3.3 v2.0 vs Legacy SP (~1.8)", level=2)
    add_table(
        doc,
        ["Area", "Legacy", "Native FIX v2.0"],
        [
            ["Match messages", "None", "§5.1.11 SPMA"],
            ["OBO / Service Bureau", "452=7 Entering Firm", "115/116/128/129; 452=7 retired"],
            ["Reject table", "Older set", "Refreshed §6.3"],
            ["SP-specific retained", "22002 ABS P/S, 228 Factor, 22004 modifiers, 22034 NoRem", "All retained"],
        ],
    )

    doc.add_heading("4. Treasury Securities (TS) — v2.1 vs v2.0", level=1)
    doc.add_heading("4.1 Changes in v2.1 (only delta from v2.0)", level=2)
    add_table(
        doc,
        ["Area", "Old (v2.0)", "New (v2.1)"],
        [
            ["Tag 80 AllocQty", "Not in spec", "Same introduction as CA/SP"],
            ["Reject codes", "No allocation rejects", "030 / 4071 INVALID ALLOCATIONS"],
            ["§6.1, §7.1, §8.10", "No allocation content", "Updated + new example"],
            ["Everything else in v2.0", "Unchanged", "Unchanged"],
        ],
    )
    doc.add_paragraph("v2.1 TS summary: Same single functional change as CA — Tag 80 allocations.")

    doc.add_heading("4.2 Changes in v2.0 vs v1.5", level=2)
    add_table(
        doc,
        ["Area", "v1.5 (Nov 2019)", "Native FIX v2.0 (Dec 2025)"],
        [
            ["Match confirmations", "None", "§5.2.7 TSMA (TS uses 5.1 inbound / 5.2 outbound split)"],
            ["Tag 60 TransactTime", "Standard FIX timestamp", "Microsecond format: YYYYMMDD-HH:MM:SS.ssssss.mmm"],
            ["Reject codes", "2017-era set", "Full refresh §6.3"],
            ["Hedged treasury", "22002=H (from 1.5)", "Retained"],
            ["OBO headers 115/116/128/129", "Not in v1.5 doc", "Present in v2.0+ spec"],
            ["Retention window", "T-2 (since 1.3a/2018)", "Unchanged T-2"],
        ],
    )
    doc.add_paragraph(
        "FINRA Technical Notice (Dec 22, 2025): Entering Firm retirement (452=7) and OBO header changes "
        "apply to CA and SP only — not called out for TS."
    )

    doc.add_heading("5. Cross-Spec Comparison — Latest Changes Only", level=1)
    add_table(
        doc,
        ["Change Item", "CA 2.1", "SP 2.1", "SP 2.1a", "TS 2.1"],
        [
            ["Tag 80 AllocQty", "Yes — New", "Yes — New", "—", "Yes — New"],
            ["Reject 030 / 4071", "Yes — New", "Yes — New", "—", "Yes — New"],
            ["Example 8.10", "Yes — New", "Yes — New", "—", "Yes — New"],
            ["Factor (228) space rule", "N/A", "In field text", "Clarified", "N/A"],
            ["Remove 22007 from §4.6", "N/A", "—", "Yes", "N/A (gone in 1.4)"],
        ],
    )

    doc.add_heading("6. Cross-Spec Comparison — v2.0 Native FIX", level=1)
    doc.add_paragraph(
        "Per FINRA Technical Notice — TRACE Transitioning to Native FIX (December 22, 2025)."
    )
    add_table(
        doc,
        ["Change Item", "CA", "SP", "TS"],
        [
            ["Real-time Match outbound (CAMA/SPMA/TSMA)", "Yes", "Yes", "Yes"],
            ["Reject codes/descriptions refresh", "Yes", "Yes", "Yes"],
            ["Retire 452=7 Entering Firm", "Yes", "Yes", "No (CA/SP only per notice)"],
            ["OBO headers 115/116/128/129", "Yes", "Yes", "No (CA/SP only per notice)"],
            ["Tag 60 microsecond timestamp", "—", "—", "Yes (TS only)"],
            ["Tag 80 allocations", "—", "—", "— (came in 2.1)"],
        ],
    )

    doc.add_heading("7. Tag 80 Detail (New in All Three v2.1 Specs)", level=1)
    add_table(
        doc,
        ["Attribute", "Rule"],
        [
            ["Tag", "80 AllocQty"],
            ["Regulatory basis", "FINRA Rule Filing SR-FINRA-2025-008"],
            ["Meaning", "Number of managed accounts the trade quantity is allocated to"],
            ["Valid values", "2–99999 (max 5 digits; leading zeros OK)"],
            ["Invalid", "0, 1, contra-party submission"],
            ["Messages", "Trade entry, Reversal, Correction (in + outbound acks)"],
            ["Reject", "Native 030; Legacy 4071"],
        ],
    )

    doc.add_heading("8. Practical Impact for trace_StressTesting", level=1)
    add_table(
        doc,
        ["Spec Delta", "Repository Touchpoint / Action"],
        [
            ["v2.1 Tag 80", "json/Allocation/{CA,SP,TS}/Alloc_* — aligned with latest change"],
            ["v2.0 Match (CAMA/SPMA/TSMA)", "Likely gap — not evident in current JSON suites"],
            ["v2.0 TS TransactTime microseconds", "Gateway/log parsers may need format tolerance"],
            ["SP 2.1a Factor spaces", "New negative testcase for 228 with embedded spaces"],
            ["Legacy vs Native", "Must use Native FIX ports for 2.0+ behavior; legacy 1.x ports won't get match msgs or Tag 80"],
        ],
    )

    doc.add_heading("9. One-Line Summary per Spec", level=1)
    add_table(
        doc,
        ["Spec", "Latest", "vs Prior", "Summary"],
        [
            ["CA", "2.1", "vs 2.0", "Adds allocation quantity (Tag 80) only."],
            ["SP", "2.1a", "vs 2.1", "Clarifies Factor no-spaces; drops stale 22007 references."],
            ["SP", "2.1", "vs 2.0", "Adds Tag 80 (same as CA)."],
            ["TS", "2.1", "vs 2.0", "Adds Tag 80 only; v2.0 already brought TSMA + microsecond TransactTime."],
        ],
    )

    doc.add_heading("10. Reference Links", level=1)
    add_bullets(
        doc,
        [
            "CA: https://www.finra.org/sites/default/files/2026-02/FIX_Specification_for_Corps_Agcys_v2.1.pdf",
            "SP: https://www.finra.org/sites/default/files/2026-04/FIX_Specification_for_Securitized_Products_v2.1a_Native_FIX.pdf",
            "TS: https://www.finra.org/sites/default/files/2026-02/FIX_Specification_for_Treasuries_v2.1.pdf",
            "Native FIX transition notice: https://www.finra.org/filing-reporting/technical-notices/trace-transitioning-to-finra-native-fix",
            "TRACE documentation: https://www.finra.org/filing-reporting/trace/documentation",
        ],
    )

    doc.add_paragraph()
    footer = doc.add_paragraph("CONFIDENTIAL — For internal development and testing purposes.")
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in footer.runs:
        run.italic = True
        run.font.size = Pt(9)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    return OUT


if __name__ == "__main__":
    path = build()
    print(path)
