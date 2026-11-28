"""AI Resume Builder - Gradio UI.

Run:  .venv/bin/python app.py   then open http://127.0.0.1:7860
"""

from __future__ import annotations

import os
import tempfile
import traceback
from pathlib import Path

import anthropic
import gradio as gr

from resume_ai import ats, llm, render, speech
from resume_ai.schemas import JobAnalysis, ResumeDraft

OUT_DIR = Path(tempfile.gettempdir()) / "resume_builder_out"
OUT_DIR.mkdir(exist_ok=True)


def _friendly(e: Exception) -> str:
    if isinstance(e, anthropic.AuthenticationError):
        return "Claude rejected the API key. Check ANTHROPIC_API_KEY in your .env file."
    if isinstance(e, anthropic.RateLimitError):
        return "Rate limited by the Claude API - wait a minute and try again."
    if isinstance(e, anthropic.APIConnectionError):
        return "Couldn't reach the Claude API - check your internet connection."
    traceback.print_exc()
    return f"{type(e).__name__}: {e}"


def _append(existing: str, new: str) -> str:
    existing = (existing or "").rstrip()
    return f"{existing}\n\n{new}".strip() if existing else new


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------
def on_transcribe(audio_path, current):
    if not audio_path:
        raise gr.Error("Record or upload audio first.")
    gr.Info("Transcribing locally (first run downloads the speech model)...")
    try:
        return _append(current, speech.transcribe(audio_path)), None
    except Exception as e:  # noqa: BLE001
        raise gr.Error(_friendly(e))


def _extract_many(files, current, purpose):
    if not files:
        raise gr.Error("Add an image, photo or PDF first.")
    files = files if isinstance(files, list) else [files]
    text = current
    for f in files:
        path = f if isinstance(f, str) else f.name
        try:
            text = _append(text, llm.extract_text_from_file(path, purpose))
        except Exception as e:  # noqa: BLE001
            raise gr.Error(_friendly(e))
    return text


def on_extract_background(files, cam, current):
    items = [*(files or []), *([cam] if cam else [])]
    return _extract_many(items, current, "candidate background (resume, LinkedIn profile, notes, or certificates)"), None, None


def on_extract_jd(files, cam, current):
    items = [*(files or []), *([cam] if cam else [])]
    return _extract_many(items, current, "job description / job posting"), None, None


def on_analyze(jd_text):
    if not (jd_text or "").strip():
        raise gr.Error("Paste or capture a job description first.")
    try:
        a = llm.analyze_job_description(jd_text)
    except Exception as e:  # noqa: BLE001
        raise gr.Error(_friendly(e))
    rows = [[k.term, k.category.replace("_", " "), k.importance.replace("_", " "), ", ".join(k.aliases)] for k in a.keywords]
    header = f"### {a.job_title}" + (f" · {a.company}" if a.company else "") + f"  \n*{a.seniority}* — {a.summary}"
    return a, header, rows


def _ats_outputs(draft: ResumeDraft, analysis: JobAnalysis | None, background: str):
    if not analysis:
        return "*Add & analyze a job description to get an ATS keyword match score.*", []
    before = ats.score(background, analysis)["score"]
    after = ats.score(ats.resume_to_text(draft.resume), analysis)
    md = f"## ATS keyword match: **{after['score']}%**  \n(your raw input matched {before}%)"
    if after["missing_required"]:
        md += "\n\n**Required keywords still missing:** " + ", ".join(after["missing_required"])
        md += "  \nAdd them to your background *only if you genuinely have that experience*, then regenerate."
    return md, [[r["Keyword"], r["Importance"], r["Found"]] for r in after["rows"]]


def _export(draft: ResumeDraft):
    base = render.safe_filename(f"{draft.resume.contact.full_name}_Resume")
    docx_p = render.to_docx(draft.resume, OUT_DIR / f"{base}.docx")
    pdf_p = render.to_pdf(draft.resume, OUT_DIR / f"{base}.pdf")
    return str(docx_p), str(pdf_p)


def on_generate(background, jd_text, analysis, preferences, progress=gr.Progress()):
    if not (background or "").strip():
        raise gr.Error("Tell me about yourself on the 'Your background' tab first.")
    try:
        if jd_text.strip() and analysis is None:
            progress(0.1, desc="Analyzing job description...")
            analysis = llm.analyze_job_description(jd_text)
        progress(0.3, desc="Writing your resume with Claude (this can take a minute)...")
        draft = llm.write_resume(background, jd_text, analysis, preferences)
    except Exception as e:  # noqa: BLE001
        raise gr.Error(_friendly(e))
    progress(0.9, desc="Building PDF and Word files...")
    return _finish(draft, analysis, background)


def on_revise(revision, background, jd_text, analysis, preferences, draft):
    if draft is None:
        raise gr.Error("Generate a resume first.")
    if not (revision or "").strip():
        raise gr.Error("Describe what you'd like changed.")
    try:
        new = llm.write_resume(background, jd_text, analysis, preferences, previous=draft, revision_request=revision)
    except Exception as e:  # noqa: BLE001
        raise gr.Error(_friendly(e))
    return _finish(new, analysis, background)


def _finish(draft, analysis, background):
    score_md, score_rows = _ats_outputs(draft, analysis, background)
    gaps = "\n".join(f"- {g}" for g in draft.gaps_and_questions) or "_None — nice!_"
    docx_p, pdf_p = _export(draft)
    return draft, analysis, render.to_markdown(draft.resume), score_md, score_rows, gaps, docx_p, pdf_p


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------
BG_PLACEHOLDER = """Type anything - it doesn't need to be polished. For example:

Jane Doe, jane@email.com, 555-123-4567, Austin TX, linkedin.com/in/janedoe
Data analyst at Acme Corp since 2021. Built dashboards in Tableau used by 40 managers, automated
weekly reporting with Python which saved ~10 hrs/week, wrote SQL against Snowflake...
Before that: Junior Analyst at Beta Inc, 2019-2021 ...
BS Statistics, UT Austin, 2019. AWS Cloud Practitioner cert."""

with gr.Blocks(title="AI Resume Builder") as demo:
    analysis_state = gr.State(None)
    draft_state = gr.State(None)

    gr.Markdown("# 📄 AI Resume Builder\nATS-friendly, industry-standard resumes from your own words — typed, spoken, or photographed. Powered by Claude via LangChain.")

    with gr.Tabs():
        # ---- Tab 1 ---------------------------------------------------------
        with gr.Tab("1 · Your background"):
            background = gr.Textbox(label="About you (work history, skills, education, contact info)", lines=14, placeholder=BG_PLACEHOLDER)
            with gr.Row():
                with gr.Column():
                    gr.Markdown("**🎤 Speak it** — talk through your experience; it's transcribed locally and appended above.")
                    bg_audio = gr.Audio(sources=["microphone", "upload"], type="filepath", label="Voice")
                    bg_transcribe = gr.Button("Transcribe & append")
                with gr.Column():
                    gr.Markdown("**📷 Snap or upload** — old resume, LinkedIn screenshot, certificates (images or PDF).")
                    bg_files = gr.File(file_count="multiple", file_types=["image", ".pdf"], label="Files")
                    bg_cam = gr.Image(sources=["webcam", "clipboard"], type="filepath", label="Camera / paste")
                    bg_extract = gr.Button("Read & append")

        # ---- Tab 2 ---------------------------------------------------------
        with gr.Tab("2 · Target job"):
            jd = gr.Textbox(label="Job description", lines=12, placeholder="Paste the job posting here, or photograph/upload it below.")
            with gr.Row():
                jd_files = gr.File(file_count="multiple", file_types=["image", ".pdf"], label="Upload posting (image/PDF)")
                jd_cam = gr.Image(sources=["webcam", "clipboard"], type="filepath", label="Camera / paste screenshot")
            with gr.Row():
                jd_extract = gr.Button("Read posting & append")
                analyze_btn = gr.Button("🔍 Analyze ATS keywords", variant="primary")
            jd_header = gr.Markdown()
            kw_table = gr.Dataframe(headers=["Keyword", "Category", "Importance", "Aliases"], interactive=False, wrap=True)

        # ---- Tab 3 ---------------------------------------------------------
        with gr.Tab("3 · Generate resume"):
            prefs = gr.Textbox(label="Preferences (optional)", lines=2,
                               placeholder="e.g. keep to one page, emphasize leadership, US format, omit projects...")
            gen_btn = gr.Button("✨ Generate resume", variant="primary", size="lg")
            with gr.Row():
                docx_out = gr.File(label="Word (.docx)")
                pdf_out = gr.File(label="PDF")
            with gr.Row():
                with gr.Column(scale=3):
                    preview = gr.Markdown(label="Preview")
                with gr.Column(scale=2):
                    score_md = gr.Markdown()
                    score_table = gr.Dataframe(headers=["Keyword", "Importance", "Found"], interactive=False)
                    gr.Markdown("### 💡 Gaps & questions\nThings the job asks for that your input didn't show. Add real evidence for these and regenerate.")
                    gaps_md = gr.Markdown()
            revision = gr.Textbox(label="Request changes", placeholder="e.g. make the summary punchier, add my Kubernetes work at Acme, shorten bullets")
            revise_btn = gr.Button("Revise")

    # ---- Wiring --------------------------------------------------------------
    bg_transcribe.click(on_transcribe, [bg_audio, background], [background, bg_audio])
    bg_extract.click(on_extract_background, [bg_files, bg_cam, background], [background, bg_files, bg_cam])
    jd_extract.click(on_extract_jd, [jd_files, jd_cam, jd], [jd, jd_files, jd_cam])
    analyze_btn.click(on_analyze, [jd], [analysis_state, jd_header, kw_table])
    jd.change(lambda: None, None, analysis_state)  # JD edited -> stale analysis

    outs = [draft_state, analysis_state, preview, score_md, score_table, gaps_md, docx_out, pdf_out]
    gen_btn.click(on_generate, [background, jd, analysis_state, prefs], outs)
    revise_btn.click(on_revise, [revision, background, jd, analysis_state, prefs, draft_state], outs)


if __name__ == "__main__":
    if not os.getenv("ANTHROPIC_API_KEY"):
        print("⚠️  ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key.")
    demo.queue().launch(theme=gr.themes.Soft(primary_hue="indigo"))
