"""Deterministic ATS keyword-coverage scoring (no LLM - so the score is reproducible)."""

from __future__ import annotations

import re

from .schemas import JobAnalysis, Resume

_WEIGHTS = {"required": 3, "preferred": 2, "nice_to_have": 1}


def resume_to_text(r: Resume) -> str:
    c = r.contact
    lines = [c.full_name, r.headline, r.summary]
    for g in r.skills:
        lines.append(f"{g.category}: {', '.join(g.skills)}")
    for e in r.experience:
        lines.append(f"{e.job_title} {e.company} {e.location}")
        lines += e.bullets
    for ed in r.education:
        lines.append(f"{ed.degree} {ed.institution}")
        lines += ed.details
    lines += r.certifications
    for p in r.projects:
        lines.append(f"{p.name} {p.description} {' '.join(p.technologies)}")
    return "\n".join(lines)


def _contains(text: str, term: str) -> bool:
    term = term.strip()
    if not term:
        return False
    # Word-boundary match that also works for terms like "C++", "C#", ".NET", "Node.js"
    pattern = r"(?<![\w])" + re.escape(term) + r"(?![\w])"
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def score(text: str, analysis: JobAnalysis) -> dict:
    """Return weighted coverage % plus matched / missing keyword rows."""
    rows, got, total = [], 0, 0
    for k in analysis.keywords:
        w = _WEIGHTS[k.importance]
        total += w
        hit = any(_contains(text, t) for t in [k.term, *k.aliases])
        got += w if hit else 0
        rows.append({
            "Keyword": k.term,
            "Category": k.category.replace("_", " "),
            "Importance": k.importance.replace("_", " "),
            "Found": "✅" if hit else "❌",
        })
    pct = round(100 * got / total) if total else 0
    missing_required = [r["Keyword"] for r in rows if r["Found"] == "❌" and r["Importance"] == "required"]
    return {"score": pct, "rows": rows, "missing_required": missing_required}
