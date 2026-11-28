"""Render a Resume to ATS-friendly DOCX and PDF.

ATS-safe layout rules applied: single column, no tables/text boxes/images,
standard fonts, real text (not images), standard section headings, contact
info in the body (not in the header/footer, which some parsers skip).
"""

from __future__ import annotations

import re
from pathlib import Path
from xml.sax.saxutils import escape

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor, Inches
from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import HRFlowable, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .schemas import CoverLetter, Resume

ACCENT = "1F3864"  # dark navy - prints fine in grayscale


def _contact_line(r: Resume) -> str:
    c = r.contact
    return "  |  ".join(x for x in [c.location, c.phone, c.email, c.linkedin, c.website] if x)


def safe_filename(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_") or "Resume"


# ---------------------------------------------------------------------------
# DOCX
# ---------------------------------------------------------------------------
def _heading(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run(text.upper())
    run.bold = True
    run.font.size = Pt(11.5)
    run.font.color.rgb = RGBColor.from_string(ACCENT)
    # bottom border under the heading
    pPr = p._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for k, v in {"w:val": "single", "w:sz": "6", "w:space": "1", "w:color": ACCENT}.items():
        bottom.set(qn(k), v)
    bdr.append(bottom)
    pPr.append(bdr)


def _bullet(doc: Document, text: str) -> None:
    p = doc.add_paragraph(text, style="List Bullet")
    p.paragraph_format.space_after = Pt(1)


def _two_part_line(doc: Document, left: str, right: str, bold_left: bool = True) -> None:
    """Left text + right-aligned dates via a right tab stop (ATS-safe, no tables)."""
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.tab_stops.add_tab_stop(Inches(7.0), alignment=2)  # 2 = RIGHT
    r1 = p.add_run(left)
    r1.bold = bold_left
    if right:
        p.add_run("\t" + right)


def to_docx(r: Resume, path: Path) -> Path:
    doc = Document()
    for s in doc.sections:
        s.top_margin = s.bottom_margin = Inches(0.6)
        s.left_margin = s.right_margin = Inches(0.75)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(2)

    name = doc.add_paragraph()
    name.alignment = WD_ALIGN_PARAGRAPH.CENTER
    nr = name.add_run(r.contact.full_name)
    nr.bold = True
    nr.font.size = Pt(20)
    nr.font.color.rgb = RGBColor.from_string(ACCENT)
    name.paragraph_format.space_after = Pt(0)

    hl = doc.add_paragraph(r.headline)
    hl.alignment = WD_ALIGN_PARAGRAPH.CENTER
    hl.runs[0].font.size = Pt(12)
    hl.paragraph_format.space_after = Pt(0)

    cl = doc.add_paragraph(_contact_line(r))
    cl.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in cl.runs:  # no runs when the contact line is empty
        run.font.size = Pt(9.5)

    _heading(doc, "Professional Summary")
    doc.add_paragraph(r.summary)

    if r.skills:
        _heading(doc, "Skills")
        for g in r.skills:
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(0)
            p.add_run(f"{g.category}: ").bold = True
            p.add_run(", ".join(g.skills))

    if r.experience:
        _heading(doc, "Professional Experience")
        for e in r.experience:
            _two_part_line(doc, e.job_title, f"{e.start_date} – {e.end_date}")
            sub = doc.add_paragraph()
            sub.paragraph_format.space_after = Pt(1)
            sr = sub.add_run(", ".join(x for x in [e.company, e.location] if x))
            sr.italic = True
            for b in e.bullets:
                _bullet(doc, b)

    if r.education:
        _heading(doc, "Education")
        for ed in r.education:
            _two_part_line(doc, ed.degree, ed.graduation_date)
            doc.add_paragraph(", ".join(x for x in [ed.institution, ed.location] if x)).runs[0].italic = True
            for d in ed.details:
                _bullet(doc, d)

    if r.certifications:
        _heading(doc, "Certifications")
        for c in r.certifications:
            _bullet(doc, c)

    if r.projects:
        _heading(doc, "Projects")
        for pr in r.projects:
            p = doc.add_paragraph()
            p.paragraph_format.space_after = Pt(1)
            p.add_run(pr.name).bold = True
            if pr.technologies:
                p.add_run(f" | {', '.join(pr.technologies)}").italic = True
            _bullet(doc, pr.description)

    doc.core_properties.title = f"{r.contact.full_name} - Resume"
    doc.core_properties.author = r.contact.full_name
    doc.save(path)
    return path


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------
def to_pdf(r: Resume, path: Path) -> Path:
    accent = HexColor("#" + ACCENT)
    base = ParagraphStyle("base", fontName="Helvetica", fontSize=10, leading=13)
    st = {
        "name": ParagraphStyle("name", parent=base, fontName="Helvetica-Bold", fontSize=20, leading=24, alignment=TA_CENTER, textColor=accent),
        "headline": ParagraphStyle("hl", parent=base, fontSize=12, leading=15, alignment=TA_CENTER),
        "contact": ParagraphStyle("ct", parent=base, fontSize=9, alignment=TA_CENTER, spaceAfter=4),
        "h": ParagraphStyle("h", parent=base, fontName="Helvetica-Bold", fontSize=11.5, textColor=accent, spaceBefore=8, spaceAfter=1),
        "body": base,
        "bold": ParagraphStyle("b", parent=base, fontName="Helvetica-Bold"),
        "ital": ParagraphStyle("i", parent=base, fontName="Helvetica-Oblique", spaceAfter=1),
        "right": ParagraphStyle("r", parent=base, alignment=2),
    }
    e_ = lambda s: escape(s or "")  # noqa: E731
    flow: list = []

    def heading(text: str) -> None:
        flow.append(Paragraph(text.upper(), st["h"]))
        flow.append(HRFlowable(width="100%", thickness=0.8, color=accent, spaceBefore=0, spaceAfter=3))

    def bullets(items: list[str]) -> None:
        if items:
            flow.append(ListFlowable(
                [ListItem(Paragraph(e_(b), st["body"]), leftIndent=12) for b in items],
                bulletType="bullet", start="•", leftIndent=12, bulletFontSize=8,
            ))

    def two_part(left: str, right: str) -> None:
        t = Table([[Paragraph(e_(left), st["bold"]), Paragraph(e_(right), st["right"])]], colWidths=["72%", "28%"])
        t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
        flow.append(t)

    flow += [Paragraph(e_(r.contact.full_name), st["name"]),
             Paragraph(e_(r.headline), st["headline"]),
             Paragraph(e_(_contact_line(r)), st["contact"])]

    heading("Professional Summary")
    flow.append(Paragraph(e_(r.summary), st["body"]))

    if r.skills:
        heading("Skills")
        for g in r.skills:
            flow.append(Paragraph(f"<b>{e_(g.category)}:</b> {e_(', '.join(g.skills))}", st["body"]))

    if r.experience:
        heading("Professional Experience")
        for ex in r.experience:
            two_part(ex.job_title, f"{ex.start_date} – {ex.end_date}")
            flow.append(Paragraph(e_(", ".join(x for x in [ex.company, ex.location] if x)), st["ital"]))
            bullets(ex.bullets)
            flow.append(Spacer(1, 3))

    if r.education:
        heading("Education")
        for ed in r.education:
            two_part(ed.degree, ed.graduation_date)
            flow.append(Paragraph(e_(", ".join(x for x in [ed.institution, ed.location] if x)), st["ital"]))
            bullets(ed.details)

    if r.certifications:
        heading("Certifications")
        bullets(r.certifications)

    if r.projects:
        heading("Projects")
        for pr in r.projects:
            tech = f" <i>| {e_(', '.join(pr.technologies))}</i>" if pr.technologies else ""
            flow.append(Paragraph(f"<b>{e_(pr.name)}</b>{tech}", st["body"]))
            bullets([pr.description])

    SimpleDocTemplate(
        str(path), pagesize=LETTER, leftMargin=0.75 * inch, rightMargin=0.75 * inch,
        topMargin=0.6 * inch, bottomMargin=0.6 * inch,
        title=f"{r.contact.full_name} - Resume", author=r.contact.full_name,
    ).build(flow)
    return path


def to_markdown(r: Resume) -> str:
    c = r.contact
    md = [f"# {c.full_name}", f"**{r.headline}**", "", _contact_line(r), "", "## Professional Summary", r.summary]
    if r.skills:
        md += ["", "## Skills"] + [f"- **{g.category}:** {', '.join(g.skills)}" for g in r.skills]
    if r.experience:
        md += ["", "## Professional Experience"]
        for e in r.experience:
            dates = " – ".join(x for x in [e.start_date, e.end_date] if x)
            meta = "  ·  ".join(x for x in [e.location, dates] if x)
            md += [f"### {e.job_title} — {e.company}"] + ([f"*{meta}*"] if meta else [])
            md += [f"- {b}" for b in e.bullets] + [""]
    if r.education:
        md += ["## Education"] + [f"- **{ed.degree}**, {ed.institution} {ed.graduation_date}" for ed in r.education]
    if r.certifications:
        md += ["", "## Certifications"] + [f"- {x}" for x in r.certifications]
    if r.projects:
        md += ["", "## Projects"] + [f"- **{p.name}** — {p.description}" for p in r.projects]
    return "\n".join(md)


# ---------------------------------------------------------------------------
# Cover letters (the editable plain text is the source for the files)
# ---------------------------------------------------------------------------
def letter_to_text(letter: CoverLetter) -> str:
    parts = [letter.greeting.strip(), *[p.strip() for p in letter.paragraphs if p.strip()],
             "\n".join(x for x in [letter.sign_off.strip(), letter.signature_name.strip()] if x)]
    return "\n\n".join(p for p in parts if p)


def _letter_blocks(text: str) -> list[str]:
    return [b.strip() for b in re.split(r"\n\s*\n", (text or "").strip()) if b.strip()]


def letter_to_docx(text: str, path: Path, name: str = "", contact: str = "") -> Path:
    doc = Document()
    for s in doc.sections:
        s.top_margin = s.bottom_margin = Inches(1)
        s.left_margin = s.right_margin = Inches(1)
    style = doc.styles["Normal"]
    style.font.name, style.font.size = "Calibri", Pt(11)
    if name:
        p = doc.add_paragraph()
        r = p.add_run(name)
        r.bold, r.font.size = True, Pt(14)
        p.paragraph_format.space_after = Pt(0)
    if contact:
        doc.add_paragraph(contact).paragraph_format.space_after = Pt(14)
    for block in _letter_blocks(text):
        p = doc.add_paragraph()
        lines = block.split("\n")
        for i, line in enumerate(lines):
            p.add_run(line)
            if i < len(lines) - 1:
                p.add_run().add_break()
        p.paragraph_format.space_after = Pt(10)
    doc.save(path)
    return Path(path)


def letter_to_pdf(text: str, path: Path, name: str = "", contact: str = "") -> Path:
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=11, leading=15, spaceAfter=10)
    head = ParagraphStyle("head", fontName="Helvetica-Bold", fontSize=14, leading=18)
    sub = ParagraphStyle("sub", fontName="Helvetica", fontSize=10, leading=13, spaceAfter=16,
                         textColor=HexColor("#444444"))
    flow = []
    if name:
        flow.append(Paragraph(escape(name), head))
    if contact:
        flow.append(Paragraph(escape(contact), sub))
    for block in _letter_blocks(text):
        flow.append(Paragraph("<br/>".join(escape(l) for l in block.split("\n")), body))
    SimpleDocTemplate(str(path), pagesize=LETTER, leftMargin=inch, rightMargin=inch,
                      topMargin=inch, bottomMargin=inch).build(flow)
    return Path(path)
