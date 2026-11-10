"""
Generate manager-facing Word document: TRACE stress-test automation overview.
Run from repo root: python helper_Scripts/generate_automation_testing_doc.py
"""
from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

REPO_ROOT = Path(__file__).resolve().parents[1]
OUT_PATH = REPO_ROOT / "docs" / "TRACE_Automated_Testing_Overview.docx"


def _set_cell_shading(cell, fill_hex: str) -> None:
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), fill_hex)
    cell._tc.get_or_add_tcPr().append(shading)


def _fig_to_stream(fig) -> io.BytesIO:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    buf.seek(0)
    return buf


def _draw_box(ax, x, y, w, h, text, fc="#E8F4FC", ec="#1F4E79", fontsize=9):
    rect = mpatches.FancyBboxPatch(
        (x, y), w, h, boxstyle="round,pad=0.02,rounding_size=0.08",
        linewidth=1.2, edgecolor=ec, facecolor=fc,
    )
    ax.add_patch(rect)
    ax.text(x + w / 2, y + h / 2, text, ha="center", va="center", fontsize=fontsize, wrap=True)


def _arrow(ax, x1, y1, x2, y2):
    ax.annotate("", xy=(x2, y2), xytext=(x1, y1),
                arrowprops=dict(arrowstyle="->", color="#333333", lw=1.4))


def make_high_level_flow():
    fig, ax = plt.subplots(figsize=(10, 7))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 10)
    ax.axis("off")
    ax.set_title("High-Level: JSON-Driven TRACE Test Automation", fontsize=13, fontweight="bold", pad=12)

    _draw_box(ax, 3.2, 8.5, 3.6, 0.9, "QA / Developer\n(JSON testcases in json/)", fc="#FFF2CC")
    _draw_box(ax, 1.0, 6.8, 2.4, 1.0, "Python runner\n(Gem / Nemo / Rates)", fc="#D9EAD3")
    _draw_box(ax, 4.0, 6.8, 2.2, 1.0, "SSH (Paramiko)\nGateway control", fc="#D9EAD3")
    _draw_box(ax, 6.8, 6.8, 2.4, 1.0, "SQL Server\n(pyodbc)", fc="#D9EAD3")
    _draw_box(ax, 2.0, 4.6, 2.8, 1.0, "trace_gateway\nQuickFIX/J → FINRA", fc="#FCE4D6")
    _draw_box(ax, 5.2, 4.6, 2.8, 1.0, "Log files\n(gateway + service)", fc="#FCE4D6")
    _draw_box(ax, 1.2, 2.4, 3.0, 1.1, "Python validators\nFIX tags, patterns, DB compare", fc="#E2EFDA")
    _draw_box(ax, 4.8, 2.4, 2.2, 1.1, "Ollama LLM\n(optional)", fc="#E2EFDA")
    _draw_box(ax, 7.4, 2.4, 2.2, 1.1, "Structured logs\nlogs/CA|SP|TS", fc="#DDEBF7")
    _draw_box(ax, 3.0, 0.5, 4.0, 0.9, "Pass / Fail summary + evidence logs", fc="#F4CCCC")

    _arrow(ax, 5.0, 8.5, 2.2, 7.8)
    _arrow(ax, 5.0, 8.5, 5.1, 7.8)
    _arrow(ax, 5.0, 8.5, 8.0, 7.8)
    _arrow(ax, 2.2, 6.8, 3.4, 5.6)
    _arrow(ax, 5.1, 6.8, 6.6, 5.6)
    _arrow(ax, 2.2, 6.8, 2.6, 3.5)
    _arrow(ax, 6.6, 5.6, 2.6, 3.5)
    _arrow(ax, 6.6, 5.6, 5.9, 3.5)
    _arrow(ax, 2.6, 2.4, 5.0, 1.4)
    _arrow(ax, 5.9, 2.4, 5.0, 1.4)
    _arrow(ax, 8.5, 2.4, 5.0, 1.4)
    return _fig_to_stream(fig)


def make_testcase_flow():
    fig, ax = plt.subplots(figsize=(10, 9))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 11)
    ax.axis("off")
    ax.set_title("Micro-Level: Single Testcase Execution Flow", fontsize=13, fontweight="bold", pad=12)

    steps = [
        (5.0, 10.0, "Load JSON testcase\n(testcase_id, credentials, steps)"),
        (5.0, 8.8, "Calculate dynamic dates\n(midnight yesterday, now)"),
        (5.0, 7.6, "Open DB connection(s)\n(trace_fix, etc.)"),
        (5.0, 6.4, "For each step (sorted by step_id)"),
        (2.5, 5.0, "Gateway prep\n(stop, archive logs, start)"),
        (5.0, 5.0, "DB setup\n(DELETE cleanup, INSERT trade)"),
        (7.5, 5.0, "Trigger pipeline\n(UPDATE athena → sleep)"),
        (2.5, 3.5, "verify_fix_tags\n(parse service log)"),
        (5.0, 3.5, "select + compare\n(DB assertions)"),
        (7.5, 3.5, "llm_validate_commission\n+ gateway log checks"),
        (5.0, 2.0, "Aggregate run_state\n(python_passed / failed)"),
        (5.0, 0.7, "Write logs + batch summary"),
    ]
    for i, (x, y, txt) in enumerate(steps):
        fc = "#D9EAD3" if i == 3 else "#E8F4FC"
        _draw_box(ax, x - 1.35, y - 0.35, 2.7, 0.7, txt, fc=fc, fontsize=8)
        if i > 0 and i != 3:
            _arrow(ax, steps[i - 1][0], steps[i - 1][1] - 0.35, x, y + 0.35)
    # branch from step 3
    _arrow(ax, 5.0, 6.05, 2.5, 5.35)
    _arrow(ax, 5.0, 6.05, 5.0, 5.35)
    _arrow(ax, 5.0, 6.05, 7.5, 5.35)
    _arrow(ax, 2.5, 4.65, 2.5, 3.85)
    _arrow(ax, 5.0, 4.65, 5.0, 3.85)
    _arrow(ax, 7.5, 4.65, 7.5, 3.85)
    _arrow(ax, 2.5, 3.15, 5.0, 2.35)
    _arrow(ax, 5.0, 3.15, 5.0, 2.35)
    _arrow(ax, 7.5, 3.15, 5.0, 2.35)
    return _fig_to_stream(fig)


def make_validation_layers():
    fig, ax = plt.subplots(figsize=(10, 5.5))
    ax.set_xlim(0, 10)
    ax.set_ylim(0, 6)
    ax.axis("off")
    ax.set_title("Validation Layers (Deterministic + AI-Assisted)", fontsize=13, fontweight="bold", pad=12)

    layers = [
        (1.2, 4.5, "Layer 1: Data setup", "SQL INSERT/UPDATE on trace_trades_athena,\nTRACE_DETAILS; commits; timed waits"),
        (1.2, 2.8, "Layer 2: Deterministic checks", "compare/assert on DB columns;\nverify_fix_tags on FIX wire in logs;\nforbidden-pattern scan on gateway logs"),
        (1.2, 1.1, "Layer 3: Spec-driven LLM", "Ollama reads docs/comission.md +\ntrade context → VERDICT ACCEPT/REJECT"),
    ]
    colors = ["#FFF2CC", "#E2EFDA", "#DDEBF7"]
    for (x, y, title, body), c in zip(layers, colors):
        _draw_box(ax, x, y, 7.6, 1.2, f"{title}\n{body}", fc=c, fontsize=9)
    _arrow(ax, 4.8, 4.5, 4.8, 4.0)
    _arrow(ax, 4.8, 2.8, 4.8, 2.3)
    return _fig_to_stream(fig)


def add_heading(doc: Document, text: str, level: int = 1):
    h = doc.add_heading(text, level=level)
    return h


def add_bullet(doc: Document, text: str, bold_prefix: str | None = None):
    p = doc.add_paragraph(style="List Bullet")
    if bold_prefix:
        run = p.add_run(bold_prefix)
        run.bold = True
        p.add_run(text)
    else:
        p.add_run(text)


def build_document() -> Document:
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    # Title page
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = title.add_run("TRACE Stress Testing\nAutomated Test Framework")
    r.bold = True
    r.font.size = Pt(22)
    r.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub.add_run("Technical overview for management\n").italic = True
    sub.add_run(f"Generated: {date.today().isoformat()}\n")
    sub.add_run(f"Repository: {REPO_ROOT.name}")

    doc.add_page_break()

    add_heading(doc, "1. Executive Summary", 1)
    doc.add_paragraph(
        "This repository automates end-to-end validation of the JPM TRACE reporting stack "
        "(database trade staging, trace_gateway QuickFIX/J sessions, and FINRA-bound FIX messages). "
        "Instead of manual SQL scripts, log grepping, and spreadsheet tracking, testers define "
        "scenarios as JSON files. A Python runner executes each scenario step-by-step: it controls "
        "the gateway over SSH, seeds and updates trades in SQL Server, waits for asynchronous "
        "processing, then validates outcomes using database assertions, log parsing, and—where "
        "configured—local LLM analysis against a written commission specification."
    )
    doc.add_paragraph(
        "The approach scales regression across three product lines—Corporates & Agencies (CA), "
        "Securitized Products (SP), and Treasury Securities (TS)—with separate runners and log "
        "directories while sharing the same JSON action model and gateway verification library."
    )

    add_heading(doc, "2. Business Value", 2)
    for item in [
        ("Repeatability", " — Identical steps run the same way every night or on every build."),
        ("Traceability", " — Every run produces timestamped logs keyed by Stars trade ID (testcase_id)."),
        ("Coverage", " — Hundreds of JSON cases cover commission, allocation, boundary values, and adapter flows."),
        ("Faster feedback", " — Failures pinpoint step, column, FIX tag, or log line without manual hunting."),
        ("Knowledge capture", " — Business rules live in docs/comission.md and are enforced by automated checks."),
    ]:
        add_bullet(doc, item[1], item[0])

    add_heading(doc, "3. High-Level Architecture", 1)
    doc.add_paragraph(
        "The system sits between human-authored test data and the deployed UAT environment "
        "(SQL Server + Linux gateway host). The runner is the orchestrator; the gateway is the "
        "system under test; FINRA simulator sessions are exercised through real FIX traffic."
    )
    doc.add_picture(make_high_level_flow(), width=Inches(6.2))
    doc.add_paragraph("Figure 1 — End-to-end automation topology", style="Caption")

    add_heading(doc, "4. Repository Components", 1)
    table = doc.add_table(rows=1, cols=3)
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, t in enumerate(["Component", "Role", "Market / notes"]):
        hdr[i].text = t
        _set_cell_shading(hdr[i], "1F4E79")
        for p in hdr[i].paragraphs:
            for run in p.runs:
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                run.bold = True

    rows = [
        ("process_json_testcases_Gem.py", "Main CA runner", "logs/CA — commission, Gem/Fusion cases"),
        ("process_json_testcases_Nemo.py", "SP runner", "logs/SP — Nemo / spread product flows"),
        ("process_json_testcases_Rates.py", "TS runner", "logs/TS — Treasury / rates scenarios"),
        ("trace_stress_logging.py", "Dual logging, run IDs, suite log naming", "Shared"),
        ("gateway_log_verify.py", "Gateway log pattern + cleanliness checks; LLM log summary", "Shared"),
        ("llm_commission_validation.py", "Ollama commission validation vs docs/comission.md", "Gem + Rates"),
        ("json/", "Testcase library (folders by feature)", "All markets"),
        ("docs/comission.md", "Authoritative commission / NoRem spec for humans and LLM", "CA, SP, TS rules"),
    ]
    for comp, role, notes in rows:
        row = table.add_row().cells
        row[0].text = comp
        row[1].text = role
        row[2].text = notes

    add_heading(doc, "5. How a Test Run Is Started", 1)
    doc.add_paragraph(
        "Operators place one or more JSON files in a json/ folder (often a subfolder symlinked or "
        "copied to ./json at run time), then execute the appropriate runner from the repository root:"
    )
    code = doc.add_paragraph()
    code.style = "No Spacing"
    run = code.add_run(
        "cd trace_StressTesting\n"
        "# Point json/ at the scenario set, e.g. copy or junction Allocation/TS cases\n"
        "python process_json_testcases_Rates.py   # Treasury (TS)\n"
        "python process_json_testcases_Nemo.py    # Securitized Products (SP)\n"
        "python process_json_testcases_Gem.py     # Corporates & Agencies (CA)\n"
    )
    run.font.name = "Consolas"
    run.font.size = Pt(9)
    doc.add_paragraph(
        "Each runner discovers all *.json files in ./json, processes them in sorted filename order, "
        "and emits a batch summary at the end (Gem and Rates include per-file pass/fail aggregation)."
    )

    add_heading(doc, "6. Testcase Structure (JSON Contract)", 1)
    doc.add_paragraph(
        "A testcase is a declarative recipe—not Python code. This lets non-developers review scenarios "
        "and allows bulk generation from spreadsheets or adapter tools."
    )
    fields = [
        ("testcase_id", "Unique Stars trade identifier; also used for log filenames and SQL keys."),
        ("description", "Human-readable intent (e.g. capacity, CPID, security type)."),
        ("database_credentials", "SQL Server connection (supports one DB or a list for multi-database steps)."),
        ("linux_credentials", "SSH host for gateway stop/start and remote log reads."),
        ("steps[]", "Ordered workflow: each step has step_id, title, and actions[]."),
        ("ollama", "Optional block: model URL, analysis log directory, feature flags."),
    ]
    for k, v in fields:
        add_bullet(doc, f" — {v}", k)

    add_heading(doc, "7. Micro-Level Execution Flow", 1)
    doc.add_picture(make_testcase_flow(), width=Inches(6.2))
    doc.add_paragraph("Figure 2 — Single testcase lifecycle", style="Caption")

    add_heading(doc, "8. Action Types (Step Building Blocks)", 1)
    doc.add_paragraph(
        "Within each step, actions execute sequentially. The runner normalizes shorthand: "
        "a bare linux_command object is treated as type linux; a print field becomes type print."
    )

    actions_table = doc.add_table(rows=1, cols=2)
    actions_table.style = "Table Grid"
    actions_table.rows[0].cells[0].text = "Action type"
    actions_table.rows[0].cells[1].text = "Behavior"
    _set_cell_shading(actions_table.rows[0].cells[0], "D9E2F3")
    _set_cell_shading(actions_table.rows[0].cells[1], "D9E2F3")

    action_rows = [
        ("sql", "Execute INSERT/UPDATE/DELETE; dates in SQL auto-rewritten to yesterday/today."),
        ("commit / rollback", "Transaction control on the open pyodbc connection."),
        ("select", "Run query; store rows in query_results[step_id] for later compare."),
        ("compare / assert", "Match a column from the last select in the same step to expected value."),
        ("sleep / wait", "Pause for async gateway/adapter processing (with heartbeat logs if long)."),
        ("linux", "SSH command via Paramiko (stop.sh, start.sh, mv logs)."),
        ("verify_fix_tags", "Parse trace-service.log; locate FIXTransformation lines; assert FIX tag values."),
        ("verify_gateway_log_patterns", "Require/forbid substrings in gateway or service logs."),
        ("verify_gateway_logs_clean", "Scan for exceptions, stack traces, email errors (with smart ignores)."),
        ("llm_validate_commission", "Send trade context + docs/comission.md to Ollama; parse ACCEPT/REJECT."),
        ("python_gateway_log_summary / llm_gateway_log_summary", "Post-run log analysis using QuickFIX/J specs."),
        ("print", "Console/log annotation for human readability in captured output."),
    ]
    for a, b in action_rows:
        c = actions_table.add_row().cells
        c[0].text = a
        c[1].text = b

    add_heading(doc, "9. Typical Scenario Pattern (Example)", 1)
    doc.add_paragraph(
        "Allocation testcase Alloc_TS_001 illustrates a common pattern used across markets:"
    )
    pattern = [
        "Stop gateway and archive logs (isolate evidence per testcase_id).",
        "Start gateway fresh.",
        "DELETE prior rows for the Stars ID from trace_trades_athena and TRACE_DETAILS.",
        "INSERT a new trade row (version id_ver_fo=1).",
        "UPDATE to trigger processing (null trace_status, commissions, capacity fields).",
        "Sleep to allow adapter and gateway pipelines.",
        "UPDATE ProcessCode on TRACE_DETAILS (e.g. to RT).",
        "SELECT FixTradeReportID from TRACE_DETAILS.",
        "verify_fix_tags against trace-service.log (e.g. Tag 80 allocation).",
        "SELECT + compare Quantity and allocation in TRACE_DETAILS.",
        "Stop gateway and archive logs with testcase suffix.",
    ]
    for i, s in enumerate(pattern, 1):
        add_bullet(doc, s, f"Step {i}: ")

    add_heading(doc, "10. Validation Layers", 1)
    doc.add_picture(make_validation_layers(), width=Inches(6.2))
    doc.add_paragraph("Figure 3 — Layered verification model", style="Caption")
    doc.add_paragraph(
        "Deterministic checks (Layers 1–2) are suitable for CI gates: they fail fast with explicit "
        "messages. Layer 3 supplements complex commission rules where FIX tag combinations depend "
        "on capacity, market type (Tag 22016 for CA/SP), and Treasury-specific NoRemuneration semantics. "
        "The LLM is instructed to emit VERDICT: ACCEPT or VERDICT: REJECT with rule citations—"
        "results are classified in Python and folded into run_state."
    )

    add_heading(doc, "11. Logging and Evidence", 1)
    doc.add_paragraph(
        "trace_stress_logging.py provides a consistent audit trail:"
    )
    for item in [
        ("Per-suite logs", " — complete_details_<StarsID>.log and console_<StarsID>.log under logs/CA, logs/SP, or logs/TS."),
        ("Per-json logs", " — Gem also writes <json_stem>.log per file."),
        ("Run IDs", " — Each session gets a YYYYMMDD_HHMMSS token embedded in log banners."),
        ("LLM sidecars", " — llm_commission_<StarsID>.log when commission LLM validation runs."),
        ("Failure artifacts", " — Failed cases may copy detail logs to <testcase_id>_fail.log (Nemo)."),
        ("Sanitization", " — Passwords in connection strings are redacted before logging."),
    ]:
        add_bullet(doc, item[1], item[0])

    add_heading(doc, "12. Test Data Organization", 1)
    doc.add_paragraph(
        "Under json/, scenarios are grouped by feature area (not consumed recursively by default—"
        "runners only read ./json/*.json at the top level unless operators point json/ to a folder):"
    )
    folders = [
        "Allocation/CA, Allocation/SP, Allocation/TS — allocation reporting",
        "Comission_Norem/ — commission and no-remuneration matrices, boundary values",
        "DNR_Adapter/, manmohan_Nemo/, Regression/, rates/ — adapter and regression sets",
        "Gem/ — Gem-specific commission boundary cases",
    ]
    for f in folders:
        add_bullet(doc, f)

    add_heading(doc, "13. Environment Dependencies", 1)
    deps = [
        "Python 3 with pyodbc, paramiko; optional ollama client for LLM steps.",
        "Network access to SQL Server (trace_fix) and Linux gateway host (SSH).",
        "Installed ODBC driver for SQL Server.",
        "Ollama running locally (default http://localhost:11434) when LLM actions are enabled.",
        "Deployed trace_gateway scripts on the UAT Linux path referenced in JSON linux_command fields.",
    ]
    for d in deps:
        add_bullet(doc, d)

    add_heading(doc, "14. Risks and Operational Notes", 1)
    for item in [
        "Tests mutate UAT database tables and restart the gateway—coordinate with environment owners.",
        "Credentials appear in JSON files; restrict repo access and prefer secrets management long term.",
        "Sleep durations are environment-dependent; tuning may be required after infrastructure changes.",
        "LLM validation is probabilistic; critical regressions should always include deterministic FIX/DB checks.",
    ]:
        add_bullet(doc, item)

    add_heading(doc, "15. Summary for Management", 1)
    doc.add_paragraph(
        "Automated TRACE testing in this codebase is a data-driven integration framework: JSON describes "
        "what to do, Python orchestrates infrastructure, and layered validators prove correctness in "
        "the database, in gateway logs, and against written regulatory/business specifications. "
        "The same pattern supports nightly regression, release sign-off, and targeted defect reproduction—"
        "with full logs retained per Stars trade ID for audit and developer handoff."
    )

    return doc


def main():
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    doc = build_document()
    doc.save(str(OUT_PATH))
    print(f"Wrote: {OUT_PATH}")


if __name__ == "__main__":
    main()
