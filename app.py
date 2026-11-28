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
# Phone mode helpers
# ---------------------------------------------------------------------------
PREF_CHOICES = ["Keep it to one page", "Emphasize leadership", "Highlight technical skills",
                "US format", "Leave out projects"]
REVISION_CHOICES = ["Make the summary punchier", "Shorten the bullets", "Add more numbers and results",
                    "Use a more formal tone", "Fit it on one page"]

# Order matters: matches PHONE_FIELDS in the layout below.
PHONE_FIELD_LABELS = ["Name", "Email", "Phone", "City, State", "LinkedIn",
                      "Current/most recent job", "Company", "Dates", "What you did there",
                      "Earlier jobs", "Education", "Skills & certifications"]


def compose_background(device, free_text, *fields):
    """Phone mode collects background as short fields; merge them into one block of text."""
    if device != "phone":
        return free_text or ""
    parts = [f"{label}: {val.strip()}" for label, val in zip(PHONE_FIELD_LABELS, fields) if (val or "").strip()]
    return _append("\n".join(parts), (free_text or "").strip())


def _combine(picks, text):
    return "; ".join([*(picks or []), *([text.strip()] if (text or "").strip() else [])])


def on_device(choice):
    phone = choice.startswith("📱")
    device = "phone" if phone else "computer"
    bg_update = gr.update(
        label="Anything else (voice notes and photo text land here too)" if phone
        else "About you (work history, skills, education, contact info)",
        lines=4 if phone else 14,
        placeholder="Optional - volunteer work, awards, languages..." if phone else BG_PLACEHOLDER,
    )
    return (
        device,
        gr.update(visible=False),                      # welcome screen
        gr.update(visible=True),                       # main app
        gr.update(visible=phone), gr.update(visible=not phone),   # background: phone / computer extras
        gr.update(visible=not phone),                  # JD webcam
        gr.update(visible=phone), gr.update(visible=phone),       # pref / revision quick picks
        bg_update,
        gr.update(value=f"Using the **{'phone' if phone else 'computer'}** layout."),
    )


def on_switch():
    return gr.update(visible=True), gr.update(visible=False), gr.update(value=None)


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


def on_generate(device, background, jd_text, analysis, preferences, pref_picks, *phone_fields, progress=gr.Progress()):
    background = compose_background(device, background, *phone_fields)
    preferences = _combine(pref_picks, preferences)
    if not (background or "").strip():
        raise gr.Error("Tell me about yourself on the '1 · Your background' tab first.")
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


def on_revise(device, revision, rev_picks, background, jd_text, analysis, preferences, pref_picks, draft, *phone_fields):
    background = compose_background(device, background, *phone_fields)
    preferences = _combine(pref_picks, preferences)
    revision = _combine(rev_picks, revision)
    if draft is None:
        raise gr.Error("Generate a resume first.")
    if not (revision or "").strip():
        raise gr.Error("Pick or describe what you'd like changed.")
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

# Phone keyboards: Gradio only supports type="text|email|password", so set inputmode /
# autocomplete on the underlying <input> for fields tagged with these classes.
PHONE_HEAD = """<script>
const KB = {"kb-email": {inputmode: "email", autocomplete: "email", autocapitalize: "off", enterkeyhint: "next"},
            "kb-tel":   {inputmode: "tel",   autocomplete: "tel", enterkeyhint: "next"},
            "kb-url":   {inputmode: "url",   autocomplete: "url", autocapitalize: "off", enterkeyhint: "next"},
            "kb-name":  {autocomplete: "name", autocapitalize: "words", enterkeyhint: "next"},
            "kb-city":  {autocomplete: "address-level2", autocapitalize: "words", enterkeyhint: "next"},
            "kb-words": {autocapitalize: "words", enterkeyhint: "next"},
            "kb-text":  {autocapitalize: "sentences"}};
function applyKB() {
  for (const [cls, attrs] of Object.entries(KB))
    document.querySelectorAll("." + cls + " input, ." + cls + " textarea").forEach(el => {
      for (const [k, v] of Object.entries(attrs)) if (el.getAttribute(k) !== v) el.setAttribute(k, v);
    });
}
new MutationObserver(applyKB).observe(document.documentElement, {childList: true, subtree: true});
</script>"""

PHONE_CSS = """
/* 16px stops iOS Safari zooming in on focus; bigger tap targets for thumbs. */
.phone-ui input, .phone-ui textarea { font-size: 16px !important; }
.phone-ui button, .device-pick label { min-height: 48px; }
.device-pick label { font-size: 18px; padding: 12px 16px; }
@media (max-width: 640px) {
  .gradio-container { padding: 8px !important; }
  textarea, input { font-size: 16px !important; }
}
"""

with gr.Blocks(title="AI Resume Builder") as demo:
    analysis_state = gr.State(None)
    draft_state = gr.State(None)
    device_state = gr.State("computer")

    gr.Markdown("# 📄 AI Resume Builder\nATS-friendly, industry-standard resumes from your own words — typed, spoken, or photographed. Powered by Claude via LangChain.")

    # ---- Welcome: ask which device ------------------------------------------
    with gr.Column(visible=True) as welcome:
        gr.Markdown("### How are you using this app?\nWe'll set up the inputs to fit your screen and keyboard.")
        device_pick = gr.Radio(["📱 Cell phone", "💻 Computer"], label="I'm on a...", elem_classes="device-pick")

    with gr.Column(visible=False, elem_classes="phone-ui") as main_app:
        with gr.Row():
            device_note = gr.Markdown()
            switch_btn = gr.Button("Switch device", size="sm", scale=0)

        with gr.Tabs():
            # ---- Tab 1 -----------------------------------------------------
            with gr.Tab("1 · Your background"):
                # Phone: short guided fields instead of one long free-form box.
                with gr.Column(visible=False) as phone_bg:
                    gr.Markdown("Fill in what you can - short answers are fine. Tap 🎤 below to talk instead of typing.")
                    with gr.Accordion("Contact info", open=True):
                        f_name = gr.Textbox(label="Full name", elem_classes="kb-name")
                        f_email = gr.Textbox(label="Email", type="email", elem_classes="kb-email")
                        f_phone = gr.Textbox(label="Phone", elem_classes="kb-tel")
                        f_city = gr.Textbox(label="City, State", elem_classes="kb-city")
                        f_linkedin = gr.Textbox(label="LinkedIn (optional)", elem_classes="kb-url")
                    with gr.Accordion("Current or most recent job", open=True):
                        f_title = gr.Textbox(label="Job title", elem_classes="kb-words")
                        f_company = gr.Textbox(label="Company", elem_classes="kb-words")
                        f_dates = gr.Textbox(label="Dates", placeholder="e.g. 2021 - now", elem_classes="kb-words")
                        f_did = gr.Textbox(label="What you did / achieved", lines=4, elem_classes="kb-text",
                                           placeholder="One thing per line. Numbers help: 'cut costs 10%'")
                    with gr.Accordion("Earlier jobs, education, skills", open=False):
                        f_earlier = gr.Textbox(label="Earlier jobs", lines=3, elem_classes="kb-text",
                                               placeholder="Title, company, years, what you did")
                        f_edu = gr.Textbox(label="Education", lines=2, elem_classes="kb-text",
                                           placeholder="e.g. BS Biology, Ohio State, 2019")
                        f_skills = gr.Textbox(label="Skills & certifications", lines=2, elem_classes="kb-text",
                                              placeholder="Separate with commas")
                background = gr.Textbox(label="About you (work history, skills, education, contact info)", lines=14,
                                        placeholder=BG_PLACEHOLDER, elem_classes="kb-text")
                with gr.Row():
                    with gr.Column():
                        gr.Markdown("**🎤 Speak it** — talk through your experience; it's transcribed locally and appended above.")
                        bg_audio = gr.Audio(sources=["microphone", "upload"], type="filepath", label="Voice")
                        bg_transcribe = gr.Button("Transcribe & append")
                    with gr.Column():
                        gr.Markdown("**📷 Snap or upload** — old resume, LinkedIn screenshot, certificates (images or PDF). On a phone this opens your camera or photos.")
                        bg_files = gr.File(file_count="multiple", file_types=["image", ".pdf"], label="Files / photos")
                        with gr.Column() as computer_bg_extra:
                            bg_cam = gr.Image(sources=["webcam", "clipboard"], type="filepath", label="Camera / paste")
                        bg_extract = gr.Button("Read & append")

            # ---- Tab 2 -----------------------------------------------------
            with gr.Tab("2 · Target job"):
                jd = gr.Textbox(label="Job description", lines=12, elem_classes="kb-text",
                                placeholder="Paste the job posting here, or photograph/upload it below.")
                with gr.Row():
                    jd_files = gr.File(file_count="multiple", file_types=["image", ".pdf"], label="Upload or photograph posting (image/PDF)")
                    with gr.Column() as jd_cam_col:
                        jd_cam = gr.Image(sources=["webcam", "clipboard"], type="filepath", label="Camera / paste screenshot")
                with gr.Row():
                    jd_extract = gr.Button("Read posting & append")
                    analyze_btn = gr.Button("🔍 Analyze ATS keywords", variant="primary")
                jd_header = gr.Markdown()
                kw_table = gr.Dataframe(headers=["Keyword", "Category", "Importance", "Aliases"], interactive=False, wrap=True)

            # ---- Tab 3 -----------------------------------------------------
            with gr.Tab("3 · Generate resume"):
                pref_picks = gr.CheckboxGroup(PREF_CHOICES, label="Quick preferences (tap any)", visible=False)
                prefs = gr.Textbox(label="Preferences (optional)", lines=2, elem_classes="kb-text",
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
                rev_picks = gr.CheckboxGroup(REVISION_CHOICES, label="Quick changes (tap any)", visible=False)
                revision = gr.Textbox(label="Request changes", elem_classes="kb-text",
                                      placeholder="e.g. make the summary punchier, add my Kubernetes work at Acme, shorten bullets")
                revise_btn = gr.Button("Revise")

    PHONE_FIELDS = [f_name, f_email, f_phone, f_city, f_linkedin, f_title, f_company, f_dates, f_did,
                    f_earlier, f_edu, f_skills]

    # ---- Wiring --------------------------------------------------------------
    device_pick.change(
        lambda c: on_device(c) if c else (gr.update(),) * 10, [device_pick],
        [device_state, welcome, main_app, phone_bg, computer_bg_extra, jd_cam_col, pref_picks, rev_picks,
         background, device_note])
    switch_btn.click(on_switch, None, [welcome, main_app, device_pick])

    bg_transcribe.click(on_transcribe, [bg_audio, background], [background, bg_audio])
    bg_extract.click(on_extract_background, [bg_files, bg_cam, background], [background, bg_files, bg_cam])
    jd_extract.click(on_extract_jd, [jd_files, jd_cam, jd], [jd, jd_files, jd_cam])
    analyze_btn.click(on_analyze, [jd], [analysis_state, jd_header, kw_table])
    jd.change(lambda: None, None, analysis_state)  # JD edited -> stale analysis

    outs = [draft_state, analysis_state, preview, score_md, score_table, gaps_md, docx_out, pdf_out]
    gen_btn.click(on_generate, [device_state, background, jd, analysis_state, prefs, pref_picks, *PHONE_FIELDS], outs)
    revise_btn.click(on_revise, [device_state, revision, rev_picks, background, jd, analysis_state, prefs, pref_picks,
                                 draft_state, *PHONE_FIELDS], outs)


if __name__ == "__main__":
    if not os.getenv("ANTHROPIC_API_KEY"):
        print("⚠️  ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key.")
    demo.queue().launch(theme=gr.themes.Soft(primary_hue="indigo"), css=PHONE_CSS, head=PHONE_HEAD)
