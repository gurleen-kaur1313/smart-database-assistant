"""Build a compact, submission-ready .docx from docs/milestone3_report.md.

    .venv/bin/python docs/build_report_docx.py

Handles the Markdown subset the report uses: #/## headings, paragraphs, - bullets,
1. numbered items, pipe tables, ![](image) lines, **bold**, *italic*, `code`.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

HERE = Path(__file__).parent
SRC = HERE / "milestone3_report.md"
OUT = HERE / "Milestone3_Progress_Report.docx"
BODY_PT, TABLE_PT = 10.5, 9
INLINE = re.compile(r"(\*\*.+?\*\*|`.+?`|\*.+?\*)")


def add_runs(par, text: str, size: float = BODY_PT, bold_all: bool = False):
    for part in INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            r = par.add_run(part[2:-2]); r.bold = True
        elif part.startswith("`") and part.endswith("`"):
            r = par.add_run(part[1:-1]); r.font.name = "Consolas"
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            r = par.add_run(part[1:-1]); r.italic = True
        else:
            r = par.add_run(part)
        r.font.size = Pt(size)
        if bold_all:
            r.bold = True


def tight(par, before=0, after=3, line=1.07):
    pf = par.paragraph_format
    pf.space_before, pf.space_after, pf.line_spacing = Pt(before), Pt(after), line


def shade(cell, hex_fill: str):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), hex_fill)
    tcPr.append(shd)


def add_table(doc, rows: list[list[str]]):
    header, body = rows[0], rows[2:]  # rows[1] is the --- separator
    t = doc.add_table(rows=1 + len(body), cols=len(header))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, row in enumerate([header] + body):
        for j, txt in enumerate(row):
            cell = t.cell(i, j)
            cell.text = ""
            p = cell.paragraphs[0]
            tight(p, 0, 0, 1.0)
            add_runs(p, txt, TABLE_PT, bold_all=(i == 0))
            if i == 0:
                shade(cell, "EDEDED")
    first_w = 2.3 if len(header) > 4 else 4.1
    rest_w = (7.1 - first_w) / (len(header) - 1)
    widths = [first_w] + [rest_w] * (len(header) - 1)
    t.autofit = False
    # Pages/Word read the grid columns; cell widths alone are ignored by Pages
    for gc, w in zip(t._tbl.tblGrid.findall(qn("w:gridCol")), widths):
        gc.set(qn("w:w"), str(int(w * 1440)))
    for row in t.rows:
        for j, cell in enumerate(row.cells):
            cell.width = Inches(widths[j])
    spacer = doc.add_paragraph(); tight(spacer, 0, 2)


def main():
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Inches(8.5), Inches(11)
    for side in ("left_margin", "right_margin"):
        setattr(sec, side, Inches(0.7))
    sec.top_margin = sec.bottom_margin = Inches(0.6)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(BODY_PT)

    lines = SRC.read_text().splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line:
            i += 1; continue
        if line.startswith("# "):
            p = doc.add_paragraph(); tight(p, 0, 2)
            r = p.add_run(line[2:]); r.bold = True; r.font.size = Pt(16)
        elif line.startswith("## "):
            p = doc.add_paragraph(); tight(p, 7, 2)
            r = p.add_run(line[3:]); r.bold = True; r.font.size = Pt(12.5)
            r.font.color.rgb = RGBColor(0x1F, 0x3A, 0x5F)
        elif line.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            add_table(doc, rows); continue
        elif line.startswith("!["):
            img = HERE / re.search(r"\((.+?)\)", line).group(1)
            p = doc.add_paragraph(); tight(p, 2, 0)
            p.add_run().add_picture(str(img), width=Inches(6.6))
        elif line.startswith("- "):
            p = doc.add_paragraph(style="List Bullet"); tight(p, 0, 1.5)
            add_runs(p, line[2:])
        elif re.match(r"^\d+\. ", line):
            p = doc.add_paragraph(style="List Number"); tight(p, 0, 1.5)
            add_runs(p, re.sub(r"^\d+\. ", "", line))
        else:
            p = doc.add_paragraph(); tight(p, 0, 4)
            add_runs(p, line, 9.5 if line.startswith("Team:") else BODY_PT)
        i += 1
    doc.save(OUT)
    print("wrote", OUT)


if __name__ == "__main__":
    sys.exit(main())
