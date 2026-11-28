"""Read an uploaded resume into text, plus notes about ATS-relevant file problems."""

from __future__ import annotations

import hashlib
from pathlib import Path

from docx import Document

from . import llm

ACCEPTED = [".pdf", ".docx", ".txt", ".png", ".jpg", ".jpeg", ".webp"]


def file_hash(path: str) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _docx(path: str) -> tuple[str, list[str]]:
    doc = Document(path)
    notes: list[str] = ["Uploaded as a Word document (.docx) - a format every ATS reads."]
    lines = [p.text for p in doc.paragraphs if p.text.strip()]
    if doc.tables:
        notes.append(f"Contains {len(doc.tables)} table(s). Many ATS parsers scramble or skip text inside tables.")
        for t in doc.tables:
            for row in t.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    lines.append(" | ".join(dict.fromkeys(cells)))  # merged cells repeat; dedupe
    header_text = " ".join(p.text for s in doc.sections for p in s.header.paragraphs if p.text.strip())
    footer_text = " ".join(p.text for s in doc.sections for p in s.footer.paragraphs if p.text.strip())
    if header_text:
        notes.append(f"Page header contains text ('{header_text[:80]}'). Some ATS ignore headers, so contact "
                     "details there can be lost.")
        lines.insert(0, header_text)
    if footer_text:
        notes.append("Page footer contains text, which some ATS ignore.")
        lines.append(footer_text)
    xml = doc.element.xml
    if "txbxContent" in xml:
        notes.append("Uses text boxes. ATS parsers often skip text inside text boxes.")
    if len(doc.inline_shapes):
        notes.append(f"Contains {len(doc.inline_shapes)} image(s)/graphic(s), which ATS cannot read.")
    if 'w:num="2"' in xml or "<w:cols " in xml and 'w:num="' in xml:
        notes.append("Uses a multi-column layout, which can make ATS read lines out of order.")
    return "\n".join(lines), notes


def read_resume(path: str, what: str = "resume") -> tuple[str, list[str]]:
    """Returns (text, notes). Raises ValueError for unsupported/empty files."""
    ext = Path(path).suffix.lower()
    if ext not in ACCEPTED:
        raise ValueError(f"Unsupported file type '{ext}'. Upload a PDF, Word (.docx), text file or a photo of your {what}.")
    if ext == ".docx":
        text, notes = _docx(path)
    elif ext == ".txt":
        text, notes = Path(path).read_text(errors="replace"), ["Uploaded as plain text."]
    elif ext == ".pdf":
        text = llm.extract_text_from_file(path, what)
        notes = ["Uploaded as a PDF. Most modern ATS read PDFs, but some older ones prefer .docx."]
    else:
        text = llm.extract_text_from_file(path, what)
        notes = ["Uploaded as an image/photo. ATS cannot read text inside images - always submit a .docx or text PDF."]
    if len(text.strip()) < 80:
        raise ValueError("Couldn't find much text in that file. Try a clearer photo, or upload the PDF/Word file.")
    return text.strip(), notes
