"""One-shot builder for TOE_Change_Flowchart.pdf. Run from this folder."""
from __future__ import annotations

import math
from pathlib import Path

from reportlab.lib.colors import Color, HexColor, white
from reportlab.lib.pagesizes import letter, landscape
from reportlab.pdfgen import canvas

OUT = Path(__file__).with_name("TOE_Change_Flowchart.pdf")
PAGE = landscape(letter)  # 792 x 612

NAVY = HexColor("#1B365D")
NAVY_SOFT = HexColor("#E8EEF4")
GOLD_FILL = HexColor("#FFF6D6")
GOLD_LINE = HexColor("#B8860B")
GREEN_FILL = HexColor("#E6F4EA")
GREEN_LINE = HexColor("#1E7A46")
RED_FILL = HexColor("#FDECEC")
RED_LINE = HexColor("#B42318")
INK = HexColor("#1A1A1A")
MUTED = HexColor("#4A5568")
LINE = HexColor("#2D3748")
RULE = HexColor("#CBD5E0")


def wrap_text(text: str, font: str, size: float, max_width: float, c: canvas.Canvas) -> list[str]:
    lines: list[str] = []
    for raw in text.split("\n"):
        words = raw.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for w in words[1:]:
            trial = f"{cur} {w}"
            if c.stringWidth(trial, font, size) <= max_width:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def draw_centered_lines(
    c: canvas.Canvas,
    cx: float,
    cy: float,
    lines: list[str],
    font: str,
    size: float,
    color: Color,
    leading: float | None = None,
) -> None:
    leading = size + 2.5 if leading is None else leading
    total = (len(lines) - 1) * leading
    y = cy + total / 2
    c.setFillColor(color)
    c.setFont(font, size)
    for line in lines:
        c.drawCentredString(cx, y - size * 0.35, line)
        y -= leading


def rounded_box(
    c: canvas.Canvas,
    cx: float,
    cy: float,
    w: float,
    h: float,
    text: str,
    fill: Color,
    stroke: Color,
    text_color: Color,
    font: str = "Helvetica-Bold",
    size: float = 8.5,
    radius: float = 6,
    body_font: str | None = None,
) -> tuple[float, float, float, float]:
    x, y = cx - w / 2, cy - h / 2
    c.setFillColor(fill)
    c.setStrokeColor(stroke)
    c.setLineWidth(1.15)
    c.roundRect(x, y, w, h, radius, fill=1, stroke=1)
    parts = text.split("\n")
    title = parts[0]
    rest = parts[1:]
    if rest:
        title_lines = wrap_text(title, font, size, w - 16, c)
        body_size = size - 0.8
        bf = body_font or "Helvetica"
        body_lines: list[str] = []
        for r in rest:
            body_lines.extend(wrap_text(r, bf, body_size, w - 16, c))
        block = [(ln, font, size, text_color) for ln in title_lines] + [
            (ln, bf, body_size, text_color) for ln in body_lines
        ]
        lead_t, lead_b = size + 2.2, body_size + 2.0
        heights = [lead_t] * len(title_lines) + [lead_b] * len(body_lines)
        total = sum(heights) - heights[-1] * 0.15
        ytxt = cy + total / 2
        for i, (ln, fn, sz, col) in enumerate(block):
            c.setFillColor(col)
            c.setFont(fn, sz)
            c.drawCentredString(cx, ytxt - sz * 0.32, ln)
            ytxt -= heights[i]
    else:
        lines = wrap_text(text, font, size, w - 14, c)
        draw_centered_lines(c, cx, cy, lines, font, size, text_color)
    return x, y, x + w, y + h


def diamond(
    c: canvas.Canvas,
    cx: float,
    cy: float,
    w: float,
    h: float,
    text: str,
    size: float = 8,
) -> tuple[float, float, float, float, float, float, float, float]:
    p = c.beginPath()
    top, right, bot, left = (cx, cy + h / 2), (cx + w / 2, cy), (cx, cy - h / 2), (cx - w / 2, cy)
    p.moveTo(*top)
    p.lineTo(*right)
    p.lineTo(*bot)
    p.lineTo(*left)
    p.close()
    c.setFillColor(GOLD_FILL)
    c.setStrokeColor(GOLD_LINE)
    c.setLineWidth(1.2)
    c.drawPath(p, fill=1, stroke=1)
    lines = wrap_text(text, "Helvetica-Bold", size, w * 0.62, c)
    draw_centered_lines(c, cx, cy, lines, "Helvetica-Bold", size, INK, leading=size + 1.8)
    return left[0], bot[1], right[0], top[1], top[0], top[1], bot[0], bot[1]


def arrow(c: canvas.Canvas, x1: float, y1: float, x2: float, y2: float) -> None:
    c.setStrokeColor(LINE)
    c.setFillColor(LINE)
    c.setLineWidth(1.15)
    ang = math.atan2(y2 - y1, x2 - x1)
    ah = 7.5
    # shorten so arrowhead sits on the target
    x2s = x2 - ah * 0.35 * math.cos(ang)
    y2s = y2 - ah * 0.35 * math.sin(ang)
    c.line(x1, y1, x2s, y2s)
    aw = 3.2
    p = c.beginPath()
    p.moveTo(x2, y2)
    p.lineTo(
        x2 - ah * math.cos(ang) + aw * math.sin(ang),
        y2 - ah * math.sin(ang) - aw * math.cos(ang),
    )
    p.lineTo(
        x2 - ah * math.cos(ang) - aw * math.sin(ang),
        y2 - ah * math.sin(ang) + aw * math.cos(ang),
    )
    p.close()
    c.drawPath(p, fill=1, stroke=0)


def label(c: canvas.Canvas, x: float, y: float, text: str, anchor: str = "c") -> None:
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 7.5)
    if anchor == "c":
        c.drawCentredString(x, y, text)
    elif anchor == "r":
        c.drawRightString(x, y, text)
    else:
        c.drawString(x, y, text)


def leaf(
    c: canvas.Canvas,
    cx: float,
    cy: float,
    kind: str,
    cases: str,
    w: float = 118,
    h: float = 44,
) -> tuple[float, float, float, float]:
    if kind == "CORR":
        text = f"CORRECTION\n{cases}"
        return rounded_box(c, cx, cy, w, h, text, GREEN_FILL, GREEN_LINE, GREEN_LINE, size=7.6)
    text = f"REBOOK\n{cases}"
    return rounded_box(c, cx, cy, w, h, text, RED_FILL, RED_LINE, RED_LINE, size=7.6)


def page_header(c: canvas.Canvas, title: str, subtitle: str) -> None:
    c.setFillColor(NAVY)
    c.rect(0, PAGE[1] - 46, PAGE[0], 46, fill=1, stroke=0)
    c.setFillColor(white)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(28, PAGE[1] - 22, title)
    c.setFont("Helvetica", 8.5)
    c.drawString(28, PAGE[1] - 38, subtitle)
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 7.5)
    c.drawRightString(PAGE[0] - 28, PAGE[1] - 28, "TRACE  ·  SP / CA / TS")


def footer(c: canvas.Canvas, page: int, pages: int) -> None:
    c.setStrokeColor(RULE)
    c.setLineWidth(0.6)
    c.line(28, 22, PAGE[0] - 28, 22)
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 7)
    c.drawString(28, 10, "Original_Testcases / Logic_and_md_files / TOE_Change")
    c.drawRightString(PAGE[0] - 28, 10, f"{page} / {pages}")


def draw_flowchart(c: canvas.Canvas) -> None:
    page_header(
        c,
        "TOE Change — Correction vs Rebook",
        "T = today    ·    Non As-Of = NEW Trade Date is T    ·    As-Of = T-1 / T-2 / T+1 / any day other than T    ·    TOE = dt_entr_trd + tm_execution",
    )

    rounded_box(
        c,
        210,
        538,
        380,
        46,
        "CORRECTION\nSend CORR of the original NEW with the updated TOE.",
        GREEN_FILL,
        GREEN_LINE,
        GREEN_LINE,
        size=8.2,
    )
    rounded_box(
        c,
        582,
        538,
        380,
        46,
        "REBOOK\n1. CANCEL the original NEW    2. NEW with the updated TOE",
        RED_FILL,
        RED_LINE,
        RED_LINE,
        size=8.2,
    )

    start = rounded_box(
        c,
        396,
        486,
        420,
        32,
        "Two NEWs: Non As-Of (T-day)  or  As-Of (not T)   — then change TOE",
        NAVY,
        NAVY,
        white,
        size=8.3,
    )

    asof = diamond(c, 396, 418, 176, 70, "NEW Trade Date = T (today)?")
    arrow(c, 396, start[1], 396, asof[3])

    rounded_box(c, 188, 368, 168, 18, "Non As-Of  (original = T)", NAVY, NAVY, white, size=7.4)
    rounded_box(c, 604, 368, 188, 18, "As-Of  (original = T-1 / T-2 / T+1)", NAVY, NAVY, white, size=7.2)

    ndate = diamond(c, 188, 300, 168, 72, "Modified still T?")
    ydate = diamond(c, 604, 300, 188, 72, "Modified date later than Original?")

    arrow(c, asof[0], 418, ndate[2] - 8, ndate[3] - 6)
    arrow(c, asof[2], 418, ydate[0] + 8, ydate[3] - 6)
    label(c, 278, 378, "Yes")
    label(c, 514, 378, "No")

    ntime = diamond(c, 250, 205, 170, 68, "Modified TOE time later?")
    ytime = diamond(c, 542, 205, 170, 68, "Modified TOE time later?")

    c.setStrokeColor(LINE)
    c.setLineWidth(1.15)
    c.line(188, ndate[1], 188, 205 + 34)
    c.line(188, 205 + 34, ntime[0], 205)
    arrow(c, ntime[0] - 12, 205, ntime[0], 205)
    label(c, 198, 252, "Yes")

    c.line(604, ydate[1], 604, 205 + 34)
    c.line(604, 205 + 34, ytime[2], 205)
    arrow(c, ytime[2] + 12, 205, ytime[2], 205)
    label(c, 594, 252, "No")

    l_n_date = leaf(
        c,
        70,
        118,
        "REBOOK",
        "DT-04 T→T-1 14:30\nDT-05 T→T+1 14:30\nDT-06 T→T-1 14:25\nDT-07 T→T-1 14:35",
        w=132,
        h=78,
    )
    arrow(c, ndate[0], 300, 70, 118 + 39)
    label(c, 96, 268, "No")

    l_n_time_y = leaf(c, 250, 132, "REBOOK", "DT-03 T→T 14:35", w=128, h=36)
    l_n_time_n = leaf(c, 250, 68, "CORR", "DT-01 T→T 14:30\nDT-02 T→T 14:25", w=128, h=44)
    arrow(c, 250, ntime[1], 250, l_n_time_y[3])
    arrow(c, 250, l_n_time_y[1], 250, l_n_time_n[3])
    label(c, 266, 158, "Yes")
    label(c, 266, 100, "No")

    l_y_date = leaf(
        c,
        722,
        118,
        "REBOOK",
        "DT-13 T-1→T 14:30\nDT-14 T-1→T 14:25\nDT-15 T-1→T 14:35",
        w=128,
        h=78,
    )
    arrow(c, ydate[2], 300, 722, 118 + 39)
    label(c, 696, 268, "Yes")

    l_y_time_y = leaf(c, 542, 132, "REBOOK", "DT-09 T-1→T-1 14:35\nDT-12 T-1→T-2 14:35", w=136, h=40)
    l_y_time_n = leaf(
        c,
        542,
        66,
        "CORR",
        "DT-08 T-1→T-1 14:25\nDT-10 T-1→T-2 14:30\nDT-11 T-1→T-2 14:25",
        w=148,
        h=52,
    )
    arrow(c, 542, ytime[1], 542, l_y_time_y[3])
    arrow(c, 542, l_y_time_y[1], 542, l_y_time_n[3])
    label(c, 558, 158, "Yes")
    label(c, 558, 102, "No")

    footer(c, 1, 2)


def draw_table_page(c: canvas.Canvas) -> None:
    page_header(
        c,
        "TOE Change — All 15 cases (T / T-1 / T-2 / T+1)",
        "No calendar dates     ·     Non As-Of = NEW on T     ·     As-Of = NEW on T-1 / T-2 / T+1     ·     CORRECTION = CORR     ·     REBOOK = CANCEL original NEW + NEW with updated TOE",
    )

    rows = [
        ["TC", "NEW", "As-Of", "Original", "Modified", "Expected"],
        ["DT-01", "Non As-Of", "N", "T 14:30", "T 14:30", "CORRECTION  CORR of original NEW"],
        ["DT-02", "Non As-Of", "N", "T 14:30", "T 14:25", "CORRECTION  CORR of original NEW"],
        ["DT-03", "Non As-Of", "N", "T 14:30", "T 14:35", "REBOOK  CANCEL + NEW with updated TOE"],
        ["DT-04", "Non As-Of", "N", "T 14:30", "T-1 14:30", "REBOOK  CANCEL + NEW with updated TOE"],
        ["DT-05", "Non As-Of", "N", "T 14:30", "T+1 14:30", "REBOOK  CANCEL + NEW with updated TOE"],
        ["DT-06", "Non As-Of", "N", "T 14:30", "T-1 14:25", "REBOOK  CANCEL + NEW with updated TOE"],
        ["DT-07", "Non As-Of", "N", "T 14:30", "T-1 14:35", "REBOOK  CANCEL + NEW with updated TOE"],
        ["DT-08", "As-Of", "Y", "T-1 14:30", "T-1 14:25", "CORRECTION  CORR of original NEW"],
        ["DT-09", "As-Of", "Y", "T-1 14:30", "T-1 14:35", "REBOOK  CANCEL + NEW with updated TOE"],
        ["DT-10", "As-Of", "Y", "T-1 14:30", "T-2 14:30", "CORRECTION  CORR of original NEW"],
        ["DT-11", "As-Of", "Y", "T-1 14:30", "T-2 14:25", "CORRECTION  CORR of original NEW"],
        ["DT-12", "As-Of", "Y", "T-1 14:30", "T-2 14:35", "REBOOK  CANCEL + NEW with updated TOE"],
        ["DT-13", "As-Of", "Y", "T-1 14:30", "T 14:30", "REBOOK  CANCEL + NEW with updated TOE"],
        ["DT-14", "As-Of", "Y", "T-1 14:30", "T 14:25", "REBOOK  CANCEL + NEW with updated TOE"],
        ["DT-15", "As-Of", "Y", "T-1 14:30", "T 14:35", "REBOOK  CANCEL + NEW with updated TOE"],
    ]

    col_w = [50, 82, 48, 88, 92, 376]
    x0, y0 = 28, 528
    row_h = 24
    header_h = 26

    def draw_row(y: float, cells: list[str], header: bool, fill: Color | None) -> None:
        x = x0
        h = header_h if header else row_h
        for i, (cell, w) in enumerate(zip(cells, col_w)):
            if fill is not None:
                c.setFillColor(fill)
                c.rect(x, y - h, w, h, fill=1, stroke=0)
            c.setStrokeColor(RULE)
            c.setLineWidth(0.5)
            c.rect(x, y - h, w, h, fill=0, stroke=1)
            c.setFillColor(white if header else INK)
            font = "Helvetica-Bold" if header or i == 0 else "Helvetica"
            size = 7.2 if header else 7.0
            c.setFont(font, size)
            c.drawString(x + 5, y - h + 8, cell)
            x += w

    draw_row(y0, rows[0], True, NAVY)
    y = y0 - header_h
    for i, row in enumerate(rows[1:]):
        is_rebook = row[5].startswith("REBOOK")
        bg = RED_FILL if is_rebook else GREEN_FILL
        if i % 2 == 1:
            bg = HexColor("#F8D7DA") if is_rebook else HexColor("#DFF0E4")
        draw_row(y, row, False, bg)
        y -= row_h

    y -= 16
    rounded_box(
        c,
        396,
        y - 32,
        736,
        64,
        "Rules\n"
        "Non As-Of (DT-01–07): CORRECTION only if still T and time not later (01, 02). T-1 / T+1 / later time on T is REBOOK (03–07).\n"
        "As-Of (DT-08–15): CORRECTION if date same or earlier and time not later (08, 10, 11). Later date or later clock time is REBOOK (09, 12, 13, 14, 15).",
        NAVY_SOFT,
        NAVY,
        NAVY,
        font="Helvetica-Bold",
        size=7.6,
    )

    footer(c, 2, 2)


def main() -> None:
    c = canvas.Canvas(str(OUT), pagesize=PAGE)
    c.setTitle("TOE Change — T-day Correction vs Rebook")
    c.setAuthor("TRACE Stress Testing")
    draw_flowchart(c)
    c.showPage()
    draw_table_page(c)
    c.save()
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
