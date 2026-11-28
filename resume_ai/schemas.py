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
