"""Pydantic schemas shared by the LLM chains and the document renderers."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Job-description keyword analysis
# ---------------------------------------------------------------------------
class Keyword(BaseModel):
    term: str = Field(description="Canonical keyword exactly as an ATS would search for it, e.g. 'Python', 'SQL', 'Project Management'.")
    aliases: list[str] = Field(default_factory=list, description="Common alternate spellings/abbreviations, e.g. ['PM', 'project mgmt']. Empty if none.")
    category: Literal["hard_skill", "tool_or_technology", "certification", "soft_skill", "domain_knowledge", "job_title", "education"]
    importance: Literal["required", "preferred", "nice_to_have"]


class JobAnalysis(BaseModel):
    job_title: str
    company: str = Field(description="Company name, or empty string if not stated.")
    seniority: str = Field(description="e.g. Entry, Mid, Senior, Lead, Manager, Director. Best guess if not explicit.")
    keywords: list[Keyword] = Field(description="15-40 ATS keywords, most important first.")
    summary: str = Field(description="2-3 sentence summary of what the employer is looking for.")


# ---------------------------------------------------------------------------
# Resume
# ---------------------------------------------------------------------------
class ContactInfo(BaseModel):
    full_name: str
    email: str = ""
    phone: str = ""
    location: str = Field("", description="City, State/Country only - never a full street address.")
    linkedin: str = ""
    website: str = Field("", description="Portfolio, GitHub, or personal site.")


class ExperienceItem(BaseModel):
    job_title: str
    company: str
    location: str = ""
    start_date: str = Field(description="e.g. 'Jan 2021'")
    end_date: str = Field(description="e.g. 'Mar 2024' or 'Present'")
    bullets: list[str] = Field(description="3-6 achievement bullets: strong action verb + what + measurable result.")


class EducationItem(BaseModel):
    degree: str
    institution: str
    location: str = ""
    graduation_date: str = ""
    details: list[str] = Field(default_factory=list, description="Honors, GPA (if >= 3.5), relevant coursework. Often empty.")


class ProjectItem(BaseModel):
    name: str
    description: str
    technologies: list[str] = Field(default_factory=list)


class SkillGroup(BaseModel):
    category: str = Field(description="e.g. 'Languages', 'Cloud & Data', 'Tools'")
    skills: list[str]


class Resume(BaseModel):
    contact: ContactInfo
    headline: str = Field(description="Target job title / professional headline, e.g. 'Senior Data Engineer'.")
    summary: str = Field(description="3-4 line professional summary tailored to the target job.")
    skills: list[SkillGroup]
    experience: list[ExperienceItem] = Field(description="Reverse chronological order.")
    education: list[EducationItem] = Field(default_factory=list)
    certifications: list[str] = Field(default_factory=list)
    projects: list[ProjectItem] = Field(default_factory=list)


class ResumeDraft(BaseModel):
    """What the writer chain returns: the resume plus honest coaching notes."""

    resume: Resume
    gaps_and_questions: list[str] = Field(
        description=(
            "Important job keywords or requirements the candidate's input did NOT support, "
            "phrased as questions/suggestions so they can add real evidence (never fabricate)."
        )
    )


# ---------------------------------------------------------------------------
# Existing-resume review
# ---------------------------------------------------------------------------
class ReviewIssue(BaseModel):
    area: Literal["ATS parsing", "Keywords", "Impact & metrics", "Formatting", "Length", "Content", "Industry conventions"]
    priority: Literal["High", "Medium", "Low"]
    finding: str = Field(description="What is wrong in the ORIGINAL resume, specific and concrete.")
    fix_applied: str = Field(description="What the improved version changed to fix it. If it can't be fixed without "
                                         "facts the candidate hasn't given, say 'needs your input - see Worth adding'. "
                                         "Never mention internal field names.")


class ResumeReview(BaseModel):
    overall_assessment: str = Field(description="2-3 sentences: how this resume would fare with ATS and recruiters in this industry today.")
    strengths: list[str] = Field(description="2-5 things the original already does well.")
    issues: list[ReviewIssue] = Field(description="Most important first. Usually 5-12.")
    industry_keywords: list[Keyword] = Field(
        description="15-30 keywords ATS systems and recruiters commonly screen for in this industry, at this "
                    "experience level and target role. Used to score the original vs the improved resume.")
    improved_resume: Resume = Field(description="The enhanced resume. Only facts present in the original.")
    gaps_and_questions: list[str] = Field(
        description="Things that would strengthen the resume but need real information from the candidate "
                    "(missing metrics, dates, common industry skills not shown). Never fabricate these.")


# ---------------------------------------------------------------------------
# Cover letters
# ---------------------------------------------------------------------------
class CoverLetter(BaseModel):
    greeting: str = Field(description="e.g. 'Dear Hiring Manager,' or 'Dear Ms. Rivera,' when a name was given.")
    paragraphs: list[str] = Field(description="3-4 body paragraphs: opening, 1-2 evidence paragraphs, closing.")
    sign_off: str = Field(description="e.g. 'Regards,' or 'Sincerely,'")
    signature_name: str = Field(description="The candidate's full name, or empty if unknown.")


class LetterIssue(BaseModel):
    area: Literal["Opening", "Evidence & metrics", "Job match", "Tone & voice", "Length", "Structure", "Accuracy"]
    priority: Literal["High", "Medium", "Low"]
    finding: str = Field(description="What is wrong in the ORIGINAL letter, specific and concrete.")
    fix_applied: str = Field(description="What the new version changed. If it needs facts the candidate hasn't given, "
                                         "say 'needs your input - see Worth adding'. Never mention internal field names.")


class MatchPoint(BaseModel):
    employer_need: str = Field(description="A specific need or requirement from the job description.")
    evidence: str = Field(description="The candidate's real experience the letter uses to answer it (from their materials).")


class CoverLetterResult(BaseModel):
    review_summary: str = Field(description="2-3 sentences on the ORIGINAL letter's strengths and weaknesses. "
                                            "Empty string when no original letter was given.")
    issues: list[LetterIssue] = Field(default_factory=list, description="Problems in the original letter, most important "
                                      "first. Empty when writing from scratch.")
    match_points: list[MatchPoint] = Field(description="2-4 pairs showing how the letter answers the employer's top needs.")
    letter: CoverLetter
    gaps_and_questions: list[str] = Field(description="Facts that would strengthen the letter but need the candidate's "
                                          "input (e.g. why this company, a missing metric). Never fabricate these.")
