"""LangChain + Claude chains: media extraction, JD keyword analysis, resume writing."""

from __future__ import annotations

import base64
import mimetypes
import os
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from langchain_anthropic import ChatAnthropic
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate

from .schemas import JobAnalysis, ResumeDraft, ResumeReview

load_dotenv()

MODEL = os.getenv("RESUME_MODEL", "claude-opus-5-5")
USE_REFUSAL_FALLBACK = os.getenv("ENABLE_REFUSAL_FALLBACK", "true").lower() == "true"


@lru_cache(maxsize=None)
def get_llm(effort: str = "medium", max_tokens: int = 16000) -> ChatAnthropic:
    """Build a ChatAnthropic client.

    Credentials come from ANTHROPIC_API_KEY (loaded from .env). Opus 5.5 always
    thinks and rejects temperature/top_p, so we only tune `effort`.
    """
    kwargs: dict = {}
    if USE_REFUSAL_FALLBACK:
        # Server-side fallback: if a safety classifier declines, the API retries
        # on a suitable fallback model within the same call.
        kwargs["betas"] = ["server-side-fallback-2026-07-01"]
        kwargs["model_kwargs"] = {"fallbacks": "default"}
    return ChatAnthropic(
        model=MODEL,
        max_tokens=max_tokens,
        effort=effort,
        max_retries=3,
        timeout=300,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 1. Image / PDF -> text  (Claude vision; handles photos of printed JDs,
#    screenshots, old resumes, handwritten notes)
# ---------------------------------------------------------------------------
_SUPPORTED_IMAGES = {"image/png", "image/jpeg", "image/gif", "image/webp"}


def _file_block(path: str) -> dict:
    mime = mimetypes.guess_type(path)[0] or ""
    data = base64.standard_b64encode(Path(path).read_bytes()).decode()
    if mime == "application/pdf":
        return {"type": "document", "source": {"type": "base64", "media_type": mime, "data": data}}
    if mime in _SUPPORTED_IMAGES:
        return {"type": "image", "source": {"type": "base64", "media_type": mime, "data": data}}
    raise ValueError(f"Unsupported file type '{mime or Path(path).suffix}'. Use PNG, JPG, WEBP, GIF or PDF.")


def extract_text_from_file(path: str, purpose: str) -> str:
    """Transcribe an image or PDF. `purpose` is 'job description' or 'candidate background'."""
    instructions = (
        f"This file contains a {purpose}. Transcribe ALL of its text faithfully and completely, "
        "preserving headings, bullet points and dates as plain text. Do not summarize, "
        "add commentary, or invent anything. If parts are illegible, write [illegible]."
    )
    msg = HumanMessage(content=[_file_block(path), {"type": "text", "text": instructions}])
    return get_llm("low").invoke([msg]).text.strip()


# ---------------------------------------------------------------------------
# 2. Job description -> structured ATS keywords
# ---------------------------------------------------------------------------
_JD_PROMPT = ChatPromptTemplate.from_messages([
    ("system",
     "You are an expert technical recruiter who configures Applicant Tracking Systems (ATS) "
     "such as Workday, Greenhouse, Lever, iCIMS and Taleo. Extract the keywords an ATS and a "
     "recruiter would screen for. Prefer the exact wording used in the posting. Separate "
     "required from preferred qualifications. Skip generic filler ('team player') unless the "
     "posting emphasizes it."),
    ("human", "Job description:\n<job_description>\n{jd}\n</job_description>"),
])


def analyze_job_description(jd_text: str) -> JobAnalysis:
    chain = _JD_PROMPT | get_llm("medium").with_structured_output(JobAnalysis, method="json_schema")
    return chain.invoke({"jd": jd_text})


# ---------------------------------------------------------------------------
# 3. Background + JD analysis -> tailored resume
# ---------------------------------------------------------------------------
_WRITER_SYSTEM = """You are a certified professional resume writer (CPRW) who writes ATS-friendly,
industry-standard resumes.

Standards you follow:
- Reverse-chronological format; standard section names (Summary, Skills, Experience, Education,
  Certifications, Projects) so ATS parsers map them correctly.
- Bullets start with a strong past-tense action verb (present tense for a current role), describe
  scope, and end with a quantified result where the candidate gave numbers. Never invent metrics -
  if no number was given, describe the impact qualitatively.
- Mirror the job description's exact keyword wording where the candidate's background genuinely
  supports it (e.g. if the posting says "Amazon Web Services (AWS)" and the candidate used AWS,
  write it that way). Weave keywords into bullets in context, not just the skills list.
- Concise: aim for one page for <10 years of experience, two pages maximum.
- No personal pronouns, no photos, no age/marital status, no full street address, no "References
  available upon request".

Honesty is non-negotiable: NEVER fabricate employers, titles, dates, degrees, certifications, tools
or accomplishments. If an important job requirement is not supported by the candidate's input, leave
it out of the resume and list it in `gaps_and_questions` so the candidate can supply real evidence.
Unknown contact fields stay empty strings. The candidate reads everything you write: never mention
internal field names (such as gaps_and_questions or fix_applied) - call that list "Worth adding"."""

_WRITER_PROMPT = ChatPromptTemplate.from_messages([
    ("system", _WRITER_SYSTEM),
    ("human",
     "<candidate_background>\n{background}\n</candidate_background>\n\n"
     "<target_job>\n{job_context}\n</target_job>\n\n"
     "<preferences>\n{preferences}\n</preferences>\n\n"
     "{revision_block}"
     "Write the tailored resume."),
])


def _job_context(jd_text: str, analysis: JobAnalysis | None) -> str:
    if not jd_text and not analysis:
        return "No specific job provided - write a strong general resume for the candidate's apparent target role."
    parts = []
    if analysis:
        parts.append(f"Title: {analysis.job_title} | Company: {analysis.company or 'n/a'} | Seniority: {analysis.seniority}")
        parts.append("Priority ATS keywords (term - importance):")
        parts += [f"- {k.term} ({k.importance})" for k in analysis.keywords]
    if jd_text:
        parts.append(f"\nFull job description:\n{jd_text}")
    return "\n".join(parts)


def write_resume(
    background: str,
    jd_text: str = "",
    analysis: JobAnalysis | None = None,
    preferences: str = "",
    previous: ResumeDraft | None = None,
    revision_request: str = "",
) -> ResumeDraft:
    revision_block = ""
    if previous and revision_request:
        revision_block = (
            "<previous_draft>\n" + previous.resume.model_dump_json(indent=1) + "\n</previous_draft>\n"
            f"<revision_request>\n{revision_request}\n</revision_request>\n"
            "Apply the revision request to the previous draft, keeping everything else that still fits.\n\n"
        )
    llm = get_llm("high", max_tokens=32000)
    chain = _WRITER_PROMPT | llm.with_structured_output(ResumeDraft, method="json_schema")
    return chain.invoke({
        "background": background,
        "job_context": _job_context(jd_text, analysis),
        "preferences": preferences or "None.",
        "revision_block": revision_block,
    })


# ---------------------------------------------------------------------------
# 4. Existing resume -> industry review + ATS-optimized rewrite
# ---------------------------------------------------------------------------
_REVIEW_SYSTEM = _WRITER_SYSTEM + """

You are now REVIEWING a resume the candidate already has, then producing an improved version.

Review it the way an experienced recruiter in the candidate's industry and an ATS parser would:
- ATS parsing: tables, columns, text boxes, headers/footers holding contact info, graphics, unusual
  section names, non-standard date formats, missing contact details, file format problems.
- Keywords: industry and role terms a recruiter would search for at this experience level; skills
  only listed in a skills block but never shown in context.
- Impact: duty-style bullets ("Responsible for...") vs achievement bullets; missing scope and results.
- Length and focus appropriate for the stated years of experience; outdated or irrelevant content
  (e.g. objective statements, high-school details for experienced candidates, "References available").
- Industry conventions (e.g. licenses/certifications placement in healthcare, publications in
  academia, portfolio links in creative fields, clearance in government work).

Then write `improved_resume` fixing every issue you can WITHOUT inventing anything: rephrase, reorder,
standardize headings and dates, move skills into context, tighten wording, and use the industry's
standard terminology for things the candidate clearly did. Keep every employer, title, date, degree
and number exactly as given. If a fix needs facts you don't have, say "needs your input - see Worth adding" in
`fix_applied` and add a question to `gaps_and_questions`."""

_REVIEW_PROMPT = ChatPromptTemplate.from_messages([
    ("system", _REVIEW_SYSTEM),
    ("human",
     "<industry>{industry}</industry>\n<years_in_industry>{years}</years_in_industry>\n"
     "<target_role>{target_role}</target_role>\n\n"
     "<file_notes>\n{file_notes}\n</file_notes>\n\n"
     "<original_resume>\n{resume_text}\n</original_resume>\n\n"
     "<target_job>\n{job_context}\n</target_job>\n\n"
     "Review the original resume and write the improved version."),
])


def review_resume(resume_text: str, industry: str, years: str, target_role: str = "", file_notes: str = "",
                  jd_text: str = "", analysis: JobAnalysis | None = None) -> ResumeReview:
    llm = get_llm("high", max_tokens=32000)
    chain = _REVIEW_PROMPT | llm.with_structured_output(ResumeReview, method="json_schema")
    return chain.invoke({
        "industry": industry, "years": years,
        "target_role": target_role or "Not stated - infer from the resume.",
        "file_notes": file_notes or "None.",
        "resume_text": resume_text,
        "job_context": (_job_context(jd_text, analysis) if (jd_text or analysis)
                        else "None - optimize for the industry and target role in general."),
    })
