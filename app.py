"""Jam's Resume Tool - Gradio UI.

Run:  .venv/bin/python app.py   then open http://127.0.0.1:7860
"""

from __future__ import annotations

import base64
import functools
import os
import tempfile
import traceback
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

import anthropic
import gradio as gr

from resume_ai import accounts, ats, intake, llm, render, speech, storage, usage
from resume_ai.schemas import JobAnalysis, ResumeDraft, ResumeReview

OUT_DIR = Path(tempfile.gettempdir()) / "resume_builder_out"
OUT_DIR.mkdir(exist_ok=True)


def _friendly(e: Exception) -> str:
    if isinstance(e, anthropic.AuthenticationError):
        return "Claude rejected the API key. Check ANTHROPIC_API_KEY in your .env file."
    if isinstance(e, anthropic.RateLimitError):
        return "Rate limited by the Claude API - wait a minute and try again."
    if isinstance(e, anthropic.APIConnectionError):
        return "Couldn't reach the Claude API - check your internet connection."
    if isinstance(e, anthropic.APIStatusError) and "credit balance" in str(e).lower():
        return "The free Claude capacity behind this tool is used up for now. Please try again later."
    if isinstance(e, (anthropic.InternalServerError, anthropic.APITimeoutError)) or "overloaded" in str(e).lower():
        return "Claude is busy right now - please try again in a minute."
    traceback.print_exc()
    return f"{type(e).__name__}: {e}"


def _append(existing: str, new: str) -> str:
    existing = (existing or "").rstrip()
    return f"{existing}\n\n{new}".strip() if existing else new


def _client_ip(request) -> str | None:
    if request is None:
        return None
    forwarded = request.headers.get("x-forwarded-for", "")   # CloudFront puts the visitor first
    return forwarded.split(",")[0].strip() or (request.client.host if request.client else None)


@contextmanager
def _metered(user, request):
    """Count one Claude-powered action against today's limits; refund it if the action fails."""
    uid, ip = (user.user_id if user else None), _client_ip(request)
    try:
        left = usage.charge(uid, ip)
    except usage.LimitReached as e:
        raise gr.Error(str(e))
    except Exception:  # noqa: BLE001 - a counter hiccup must never block people
        traceback.print_exc()
        left = None
    try:
        yield
    except BaseException:
        try:
            usage.refund(uid, ip)
        except Exception:  # noqa: BLE001
            traceback.print_exc()
        raise
    if left is not None and left <= 3:
        gr.Info(f"{left} free action{'s' if left != 1 else ''} left today." if left else
                "That was your last free action for today.")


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


SAVE_TIP = " Signed in? Tap **💾 Save** to keep it in your sessions for next time."

HELP = {
    "overview": {
        "computer": "**Three quick steps:** ① tell us about your background → ② add the job you're applying for → "
                    "③ generate, review and download your resume.",
        "phone": "**Three quick steps:** ① your background → ② the job you want → ③ generate & download.",
    },
    "background": {
        "computer": "**What to provide:** your work history, skills, education and contact info. Type or paste it in "
                    "any order - rough notes are fine. You can also record yourself talking through your experience, "
                    "or upload an old resume, LinkedIn screenshot or certificate and we'll add the text for you. "
                    "Only include things that are true; the tool won't invent experience.",
        "phone": "**What to provide:** your contact info, your current job and what you achieved there. Short answers "
                 "are fine, and numbers (like \"cut costs 10%\") make stronger bullets. Earlier jobs, education and "
                 "skills are in the third section. Rather talk? Tap 🎤 **Record** below. Have an old resume? Tap "
                 "**Files / photos** to snap or upload it.",
    },
    "job": {
        "computer": "**What to provide:** the job posting you're applying for. Paste the full description, or upload a "
                    "screenshot/PDF of it (or use your webcam) and click **Read posting & append**. Then click "
                    "**🔍 Analyze ATS keywords** to see what the employer's screening software looks for. Optional, "
                    "but it makes your resume much more targeted.",
        "phone": "**What to provide:** the job you're applying for. Copy the posting from the job site and paste it "
                 "below, or screenshot it, upload the image and tap **Read posting & append**. Tap **🔍 Analyze ATS "
                 "keywords** to see what the employer screens for. Optional, but it makes your resume more targeted.",
    },
    "generate": {
        "computer": "**What to do here:** optionally add preferences (length, emphasis, format), then click "
                    "**✨ Generate resume**. Review the preview, ATS match score and *Gaps & questions* - add any real "
                    "experience it asks about on tab 1 and regenerate, or describe changes under **Request changes** "
                    "and click **Revise**. Download the Word or PDF when you're happy.",
        "phone": "**What to do here:** tap any quick preferences, then **✨ Generate resume**. Check the preview and "
                 "*Gaps & questions*; tap quick changes and **Revise** to adjust. Download Word or PDF when you're happy.",
    },
}


def _help(key, device):
    text = HELP[key][device]
    if key == "generate" and SAVE_ON:
        text += " Tap 💾 **Save** to keep it on the 📁 My resumes tab." if LOCAL_MODE else SAVE_TIP
    if key == "generate" and usage.enabled():
        lim = usage.limits()
        text += (f" Free use: {lim['user']} Claude actions a day when signed in, {lim['anon']} without an account "
                 "(generating, revising, reviewing and reading photos/PDFs each count as one).")
    return text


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
        gr.update(value=f"Using the **{'phone' if phone else 'computer'}** layout.\n\n{_help('overview', device)}"),
        _help("background", device), _help("job", device), _help("generate", device),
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


def _extract_many(files, current, purpose, user=None, request=None):
    if not files:
        raise gr.Error("Add an image, photo or PDF first.")
    files = files if isinstance(files, list) else [files]
    text = current
    for f in files:
        path = f if isinstance(f, str) else f.name
        with _metered(user, request):
            try:
                text = _append(text, llm.extract_text_from_file(path, purpose))
            except Exception as e:  # noqa: BLE001
                raise gr.Error(_friendly(e))
    return text


def on_extract_background(user, request: gr.Request, files, cam, current):
    items = [*(files or []), *([cam] if cam else [])]
    return (_extract_many(items, current, "candidate background (resume, LinkedIn profile, notes, or certificates)",
                          user, request), None, None)


def on_extract_jd(user, request: gr.Request, files, cam, current):
    items = [*(files or []), *([cam] if cam else [])]
    return _extract_many(items, current, "job description / job posting", user, request), None, None


def on_analyze(user, request: gr.Request, jd_text):
    if not (jd_text or "").strip():
        raise gr.Error("Paste or capture a job description first.")
    with _metered(user, request):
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


def on_generate(user, request: gr.Request, device, background, jd_text, analysis, preferences, pref_picks,
                progress=gr.Progress(), *phone_fields):
    jd_text = jd_text or ""   # an untouched textbox arrives as None
    background = compose_background(device, background, *phone_fields)
    preferences = _combine(pref_picks, preferences)
    if not (background or "").strip():
        raise gr.Error("Tell me about yourself on the '1 · Your background' tab first.")
    with _metered(user, request):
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


def on_revise(user, request: gr.Request, device, revision, rev_picks, background, jd_text, analysis, preferences,
              pref_picks, draft, *phone_fields):
    jd_text = jd_text or ""
    background = compose_background(device, background, *phone_fields)
    preferences = _combine(pref_picks, preferences)
    revision = _combine(rev_picks, revision)
    if draft is None:
        raise gr.Error("Generate a resume first.")
    if not (revision or "").strip():
        raise gr.Error("Pick or describe what you'd like changed.")
    with _metered(user, request):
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
# Accounts & saved sessions
# ---------------------------------------------------------------------------
ACCOUNTS_ON = accounts.enabled() and storage.enabled()
# Single-user copy (no Cognito): whoever runs it is the one local user; files go to a local folder
# (or the bucket, if one is set). Saving, sessions and Review work without signing in.
LOCAL_MODE = not accounts.enabled()
SAVE_ON = ACCOUNTS_ON or LOCAL_MODE
LOCAL_USER = accounts.User(user_id="local-user", email="", access_token="", refresh_token="")


def _soft(fn, n_outputs):
    """Show account/save errors as a pop-up warning and leave the form as it was.
    (Raising gr.Error would blank every output component with an 'Error' badge.)"""
    @functools.wraps(fn)   # keeps fn's signature, so Gradio still injects gr.Progress
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except gr.Error as e:
            gr.Warning(e.message)
            if n_outputs == 0:
                return None
            nothing = gr.skip()
            return nothing if n_outputs == 1 else (nothing,) * n_outputs
    return wrapper


def _session_choices(user):
    if not user:
        return gr.update(choices=[], value=None)
    try:
        metas = storage.list_sessions(user.user_id)
    except Exception as e:  # noqa: BLE001
        raise gr.Error(f"Couldn't load your saved sessions: {_friendly(e)}")
    choices = []
    for m in metas:
        icon = {"original": "📄 Original: ", "improved": "✨ Improved: ",
                "cover_letter": "✉️ Cover letter: "}.get(m.get("kind"), "")
        bits = [icon + m.get("title", "Untitled")]
        if m.get("job"):
            bits.append(m["job"])
        if m.get("score") is not None:
            bits.append(f"ATS {m['score']}%")
        bits.append(m.get("saved_at", "")[:10])
        choices.append((" — ".join(bits), m["session_id"]))
    return gr.update(choices=choices, value=choices[0][1] if choices else None)


def _signed_in_outputs(user, note=""):
    """Outputs for: user_state, saved_login, acct_status, signed_out_col, signed_in_col, sessions_dd, password,
    review_locked, review_col, rv_industry, rv_years."""
    if LOCAL_MODE:
        where = f"`{storage.local_dir()}`" if not storage.enabled() else "your S3 bucket"
        return (LOCAL_USER, "", f"**Your own copy** - no account needed. Saved resumes are kept in {where}.",
                gr.update(visible=False), gr.update(visible=True), _session_choices(LOCAL_USER), "",
                gr.update(visible=False), gr.update(visible=True), *_profile_prefill(LOCAL_USER))
    if user is None:
        return (None, "", note or "Not signed in. Sign in to save resumes and open them on any later visit.",
                gr.update(visible=True), gr.update(visible=False), gr.update(choices=[], value=None), "",
                gr.update(visible=True), gr.update(visible=False), gr.skip(), gr.skip())
    return (user, user.refresh_token, f"Signed in as **{user.email}**. {note}".strip(),
            gr.update(visible=False), gr.update(visible=True), _session_choices(user), "",
            gr.update(visible=False), gr.update(visible=True), *_profile_prefill(user))


def _profile_prefill(user):
    """Record the sign-in on the profile and pre-fill the review form with what they told us last time."""
    try:
        storage.update_profile(user.user_id, email=user.email, last_sign_in=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        prof = storage.get_profile(user.user_id)
    except Exception:  # noqa: BLE001 - a profile hiccup must never block signing in
        traceback.print_exc()
        return gr.skip(), gr.skip()
    return (prof.get("industry") or gr.skip()), (prof.get("years") or gr.skip())


def on_sign_in(email, password):
    try:
        user = accounts.sign_in(email, password)
    except accounts.AccountError as e:
        raise gr.Error(str(e))
    return _signed_in_outputs(user)


def on_restore_login(saved_refresh_token):
    """Runs on page load: sign back in with the token saved in this browser."""
    if LOCAL_MODE or not (ACCOUNTS_ON and saved_refresh_token):
        return _signed_in_outputs(None)
    try:
        user = accounts.refresh(saved_refresh_token)
    except accounts.AccountError:
        return _signed_in_outputs(None, "Your saved sign-in expired. Please sign in again.")
    return _signed_in_outputs(user, "(Welcome back.)")


def on_sign_up(email, password):
    try:
        accounts.sign_up(email, password)
    except accounts.AccountError as e:
        raise gr.Error(str(e))
    gr.Info("Account created. Check your email for a 6-digit code and enter it below.")
    return gr.update(open=True)


def on_confirm(email, code, password):
    try:
        accounts.confirm_sign_up(email, code)
    except accounts.AccountError as e:
        raise gr.Error(str(e))
    if password:
        return on_sign_in(email, password)
    gr.Info("Email confirmed. You can sign in now.")
    return _signed_in_outputs(None, "Email confirmed. Sign in to continue.")


def on_resend(email):
    try:
        accounts.resend_code(email)
    except accounts.AccountError as e:
        raise gr.Error(str(e))
    gr.Info("If that email has an unconfirmed account, a new code is on its way.")


def on_forgot(email):
    try:
        accounts.forgot_password(email)
    except accounts.AccountError as e:
        raise gr.Error(str(e))
    gr.Info("If that email has an account, a reset code is on its way.")


def on_reset(email, code, new_password):
    try:
        accounts.confirm_forgot_password(email, code, new_password)
    except accounts.AccountError as e:
        raise gr.Error(str(e))
    gr.Info("Password changed. Sign in with your new password.")
    return ""


def on_sign_out(user):
    if user:
        accounts.sign_out(user)
    return (*_signed_in_outputs(None, "Signed out."), None)


def on_save(user, session_id, as_new, title, draft, analysis, device, background, jd_text, preferences, pref_picks,
            *phone_fields):
    if user is None:
        raise gr.Error("Sign in on the '👤 Account' tab to save resumes.")
    if draft is None:
        raise gr.Error("Generate a resume first.")
    background = compose_background(device, background, *phone_fields)
    score = ats.score(ats.resume_to_text(draft.resume), analysis)["score"] if analysis else None
    docx_p, pdf_p = _export(draft)
    try:
        sid = storage.save_session(user.user_id, title=title, draft=draft, analysis=analysis, background=background,
                                   jd=jd_text, preferences=_combine(pref_picks, preferences), score=score,
                                   docx_path=docx_p, pdf_path=pdf_p, session_id=None if as_new else session_id)
    except Exception as e:  # noqa: BLE001
        raise gr.Error(f"Couldn't save: {_friendly(e)}")
    gr.Info("Saved to your sessions.")
    return sid, _session_choices(user)


def on_open(user, session_id):
    if user is None:
        raise gr.Error("Sign in first.")
    if not session_id:
        raise gr.Error("Pick a saved session.")
    try:
        s = storage.load_session(user.user_id, session_id)
        if s.get("kind") == "original":
            return (*_open_original(user, session_id, s), *(gr.skip(),) * CL_OPEN_N)
        if s.get("kind") == "cover_letter":
            return _open_cover_letter(user, session_id, s)
        base = render.safe_filename(f"{s['draft'].resume.contact.full_name}_Resume")
        docx_p, pdf_p = storage.download_files(user.user_id, session_id, OUT_DIR, base)
    except Exception as e:  # noqa: BLE001
        raise gr.Error(f"Couldn't open that session: {_friendly(e)}")
    draft, analysis = s["draft"], s["analysis"]
    score_md, score_rows = _ats_outputs(draft, analysis, s["background"])
    gaps = "\n".join(f"- {g}" for g in draft.gaps_and_questions) or "_None — nice!_"
    gr.Info("Session opened - see the '3 · Generate resume' tab.")
    blanks = [""] * len(PHONE_FIELD_LABELS)   # saved background already includes the phone fields
    return (draft, analysis, render.to_markdown(draft.resume), score_md, score_rows, gaps, docx_p, pdf_p,
            session_id, s["background"], s["jd"], s["preferences"], [], *blanks, *(gr.skip(),) * CL_OPEN_N)


def _open_original(user, session_id, s):
    """An uploaded resume: show its text, hand back the file, and load the text as background."""
    path = storage.download_original(user.user_id, session_id, OUT_DIR, s.get("file_name") or "original",
                                     s.get("file_ext") or Path(s.get("file_name", "")).suffix.lower())
    is_docx = path.lower().endswith(".docx")
    preview_md = (f"### 📄 Your uploaded resume\n*{s.get('industry', '')} · {s.get('years', '')}*\n\n"
                  "Its text is now on tab 1 - click **✨ Generate resume** to build a tailored version from it, "
                  "or use **📄 Review my resume** for an industry review.\n\n---\n\n"
                  + s["text"].replace("\n", "  \n"))
    gr.Info("Original opened - its text is on tab 1.")
    blanks = [""] * len(PHONE_FIELD_LABELS)
    return (None, None, preview_md, "", [], "", path if is_docx else None, None if is_docx else path,
            None, s["text"], "", "", [], *blanks)


def on_download_all(user):
    if user is None:
        raise gr.Error("Sign in first.")
    try:
        path = storage.export_all(user.user_id, OUT_DIR)
    except Exception as e:  # noqa: BLE001
        raise gr.Error(f"Couldn't build the download: {_friendly(e)}")
    if not path:
        raise gr.Error("You don't have any saved resumes yet.")
    return gr.update(value=path, visible=True)


def on_status():
    """Banner shown to everyone when the hosting budget is running low."""
    try:
        st = storage.get_app_status() if ACCOUNTS_ON else {"level": "ok"}
    except Exception:  # noqa: BLE001 - the banner must never break the page
        traceback.print_exc()
        st = {"level": "ok"}
    if st.get("level") in ("warn", "paused") and st.get("message"):
        return gr.update(value=f"⚠️ **Heads up:** {st['message']}", visible=True)
    return gr.update(value="", visible=False)


CL_OPEN_N = 6   # cover-letter outputs appended to the open-session outputs


def _open_cover_letter(user, session_id, s):
    base = render.safe_filename(s.get("title") or "Cover_Letter")
    docx_p, pdf_p = storage.download_files(user.user_id, session_id, OUT_DIR, base)
    gr.Info("Cover letter opened - see the '✉️ Cover letter' tab.")
    state = {"jd": s.get("jd", ""), "company": s.get("company", ""), "job": "", "name": "", "contact": "",
             "review_md": s.get("review_md", "")}
    resume_skips = (gr.skip(),) * (8 + 1 + 4 + len(PHONE_FIELD_LABELS))
    return (*resume_skips, s.get("letter_text", ""), s.get("review_md", ""), docx_p, pdf_p, session_id, state)


# ---------------------------------------------------------------------------
# Cover letters
# ---------------------------------------------------------------------------
LETTER_TONES = ["Confident and warm", "Formal and polished", "Enthusiastic", "Concise and direct"]
LETTER_CHANGES = ["Make it shorter", "More formal", "Warmer and more personal", "Stronger opening",
                  "Lead with my biggest result"]


def _letter_materials(override, draft, background, device, phone_fields):
    """What the letter may draw on: pasted text > the resume on tab 3 > the background on tab 1."""
    if (override or "").strip():
        return override.strip(), "the experience you pasted here"
    if draft is not None:
        return ats.resume_to_text(draft.resume), "your resume on '3 · Generate resume'"
    bg = compose_background(device, background, *phone_fields)
    if (bg or "").strip():
        return bg.strip(), "your background on '1 · Your background'"
    raise gr.Error("Add your experience first: generate a resume (tab 3), fill in tab 1, or paste it here.")


def _letter_files(text, state):
    out = OUT_DIR / "letters"
    out.mkdir(parents=True, exist_ok=True)
    base = render.safe_filename(f"{state.get('name') or 'Cover'}_Cover_Letter_{state.get('company') or ''}".rstrip("_"))
    return (str(render.letter_to_docx(text, out / f"{base}.docx", state.get("name", ""), state.get("contact", ""))),
            str(render.letter_to_pdf(text, out / f"{base}.pdf", state.get("name", ""), state.get("contact", ""))))


def _letter_review_md(res, used_from: str, words: int) -> str:
    md = []
    if res.review_summary.strip():
        md += ["### 🔍 Review of your letter", res.review_summary, ""]
    if res.issues:
        cell = lambda t: t.replace("|", "/").replace("\n", " ")  # noqa: E731
        md += ["🔴 high · 🟠 medium · 🟢 low priority", "", "| What we found | What we changed |", "|---|---|"]
        md += [f"| {_PRIORITY_ICON[i.priority]} **{i.area}** - {cell(i.finding)} | {cell(i.fix_applied)} |"
               for i in res.issues]
        md.append("")
    if res.match_points:
        md += ["### 🎯 How the letter answers the job", "", "| The employer needs | Your evidence |", "|---|---|"]
        md += [f"| {m.employer_need.replace('|', '/')} | {m.evidence.replace('|', '/')} |" for m in res.match_points]
        md.append("")
    if res.gaps_and_questions:
        md += ["### 💡 Worth adding (only if true)"] + [f"- {g}" for g in res.gaps_and_questions] + [""]
    md.append(f"*Drew on {used_from} · {words} words. Edit the letter below, then use* **Update files from my edits**.")
    return "\n".join(md)


def on_cl_read(user, request: gr.Request, file, current):
    if not file:
        raise gr.Error("Choose your cover letter file first.")
    path = file if isinstance(file, str) else file.name
    def read():
        return intake.read_resume(path, "cover letter")[0]
    try:
        if Path(path).suffix.lower() in (".docx", ".txt"):
            text = read()
        else:
            with _metered(user, request):
                text = read()
    except ValueError as e:
        raise gr.Error(str(e))
    except gr.Error:
        raise
    except Exception as e:  # noqa: BLE001
        raise gr.Error(_friendly(e))
    return _append(current, text), None


def on_cl_write(user, request: gr.Request, device, existing, materials, company, manager, tone, notes, draft,
                background, jd_text, analysis, progress=gr.Progress(), *phone_fields):
    jd_text = jd_text or ""
    text_in, used_from = _letter_materials(materials, draft, background, device, phone_fields)
    with _metered(user, request):
        try:
            progress(0.2, desc="Writing your cover letter with Claude...")
            res = llm.write_cover_letter(text_in, jd_text, analysis, existing=existing or "", company=company or "",
                                         manager=manager or "", tone=tone or "", notes=notes or "")
        except Exception as e:  # noqa: BLE001
            raise gr.Error(_friendly(e))
    letter_text = render.letter_to_text(res.letter)
    contact = render._contact_line(draft.resume) if draft is not None else ""
    state = {"jd": jd_text, "company": (company or "").strip() or (analysis.company if analysis else ""),
             "job": analysis.job_title if analysis else "", "name": res.letter.signature_name, "contact": contact,
             "materials": text_in}
    review_md = _letter_review_md(res, used_from, len(letter_text.split()))
    state["review_md"] = review_md
    docx_p, pdf_p = _letter_files(letter_text, state)
    return review_md, letter_text, docx_p, pdf_p, state, None


def on_cl_revise(user, request: gr.Request, letter_text, picks, change, tone, state, analysis):
    if not (letter_text or "").strip() or not state:
        raise gr.Error("Write or tailor a letter first.")
    request_text = _combine(picks, change)
    if not request_text:
        raise gr.Error("Pick or describe what you'd like changed.")
    with _metered(user, request):
        try:
            res = llm.write_cover_letter(state.get("materials", ""), state.get("jd", ""), analysis,
                                         company=state.get("company", ""), tone=tone or "",
                                         previous=letter_text, revision_request=request_text)
        except Exception as e:  # noqa: BLE001
            raise gr.Error(_friendly(e))
    new_text = render.letter_to_text(res.letter)
    docx_p, pdf_p = _letter_files(new_text, state)
    return new_text, docx_p, pdf_p, [], ""


def on_cl_rebuild(letter_text, state):
    if not (letter_text or "").strip():
        raise gr.Error("There's no letter to build files from yet.")
    docx_p, pdf_p = _letter_files(letter_text, state or {})
    gr.Info("Word and PDF updated from your edits.")
    return docx_p, pdf_p


def on_cl_save(user, cl_session_id, as_new, title, letter_text, state):
    if user is None:
        raise gr.Error("Sign in on the '👤 Account' tab to save cover letters.")
    if not (letter_text or "").strip():
        raise gr.Error("Write or tailor a letter first.")
    state = state or {}
    docx_p, pdf_p = _letter_files(letter_text, state)
    job = " · ".join(x for x in [state.get("job", ""), state.get("company", "")] if x)
    try:
        sid = storage.save_cover_letter(user.user_id, title=title, letter_text=letter_text, jd=state.get("jd", ""),
                                        company=state.get("company", ""), job=job, docx_path=docx_p, pdf_path=pdf_p,
                                        review_md=state.get("review_md", ""),
                                        session_id=None if as_new else cl_session_id)
    except Exception as e:  # noqa: BLE001
        raise gr.Error(f"Couldn't save: {_friendly(e)}")
    gr.Info("Cover letter saved.")
    return sid, _session_choices(user)


def on_delete(user, session_id, current_session_id):
    if user is None or not session_id:
        raise gr.Error("Pick a saved session.")
    try:
        storage.delete_session(user.user_id, session_id)
    except Exception as e:  # noqa: BLE001
        raise gr.Error(f"Couldn't delete: {_friendly(e)}")
    gr.Info("Session deleted.")
    return _session_choices(user), (None if session_id == current_session_id else current_session_id)


# ---------------------------------------------------------------------------
# Review an existing resume
# ---------------------------------------------------------------------------
INDUSTRIES = ["Technology / Software", "Data & Analytics", "Finance & Banking", "Accounting", "Insurance",
              "Healthcare & Nursing", "Pharma & Life Sciences", "Marketing & Advertising",
              "Sales & Business Development", "Customer Success & Support", "Human Resources", "Legal",
              "Education", "Engineering", "Manufacturing & Operations", "Supply Chain & Logistics",
              "Construction & Trades", "Retail & Hospitality", "Government & Public Sector", "Nonprofit",
              "Creative & Design", "Media & Communications", "Real Estate"]
YEARS = ["Less than 1 year", "1-2 years", "3-5 years", "6-9 years", "10-14 years", "15+ years"]
_PRIORITY_ICON = {"High": "🔴", "Medium": "🟠", "Low": "🟢"}


def _review_markdown(review: ResumeReview, before: dict, after: dict, basis: str, notes: list[str]) -> str:
    md = [f"## ATS readiness: {before['score']}% → **{after['score']}%**",
          f"*Keyword coverage for {basis}, scored the same way for both versions.*", "",
          review.overall_assessment, "", "### ✅ What's already working"]
    md += [f"- {x}" for x in review.strengths]
    md += ["", "### 🛠️ What we fixed", "", "🔴 high · 🟠 medium · 🟢 low priority", "",
           "| What we found | What we changed |", "|---|---|"]
    cell = lambda t: t.replace("|", "/").replace("\n", " ")  # noqa: E731
    md += [f"| {_PRIORITY_ICON[i.priority]} **{i.area}** - {cell(i.finding)} | {cell(i.fix_applied)} |"
           for i in review.issues]
    if after["missing_required"]:
        md += ["", "**Commonly screened keywords still missing:** " + ", ".join(after["missing_required"])
               + "  \nAdd them only if you genuinely have that experience."]
    if review.gaps_and_questions:
        md += ["", "### 💡 Worth adding (only if true)"] + [f"- {g}" for g in review.gaps_and_questions]
    if notes:
        md += ["", "<details><summary>File checks</summary>", ""] + [f"- {n}" for n in notes] + ["", "</details>"]
    return "\n".join(md)


def on_review(user, file, industry, years, target_role, tailor, jd_text, analysis, request: gr.Request,
              progress=gr.Progress()):
    if user is None:
        raise gr.Error("Sign in on the '👤 Account' tab first.")
    if not file:
        raise gr.Error("Upload your resume first.")
    if not industry:
        raise gr.Error("Pick your industry (or type your own).")
    if not years:
        raise gr.Error("Pick how long you've been in that industry.")
    path = file if isinstance(file, str) else file.name
    with _metered(user, request):
        try:
            progress(0.05, desc="Reading your resume...")
            text, notes = intake.read_resume(path)
        except ValueError as e:
            raise gr.Error(str(e))
        except Exception as e:  # noqa: BLE001
            raise gr.Error(_friendly(e))

        # Keep the original in the profile (once per unique file).
        sha = intake.file_hash(path)
        try:
            existing = storage.find_original(user.user_id, sha)
            if existing:
                original_id, original_title = existing["session_id"], existing["title"]
                saved_note = f"Your original **{original_title}** is already in your profile."
            else:
                original_title = Path(path).stem.replace("_", " ")[:80]
                original_id = storage.save_original(user.user_id, title=original_title, file_path=path, text=text,
                                                    notes=notes, industry=industry, years=years, file_sha=sha)
                saved_note = f"Your original **{original_title}** was saved to your profile."
        except Exception as e:  # noqa: BLE001
            raise gr.Error(f"Couldn't save your original: {_friendly(e)}")

        try:
            storage.update_profile(user.user_id, industry=industry, years=years, target_role=(target_role or "").strip())
        except Exception:  # noqa: BLE001
            traceback.print_exc()

        use_job = bool(tailor and (analysis or (jd_text or "").strip()))
        try:
            if use_job and analysis is None:
                progress(0.15, desc="Analyzing the job on tab 2...")
                analysis = llm.analyze_job_description(jd_text)
            progress(0.25, desc=f"Reviewing as a {industry} recruiter and rewriting (this can take a minute)...")
            review = llm.review_resume(text, industry, years, target_role, "\n".join(notes),
                                       jd_text if use_job else "", analysis if use_job else None)
        except Exception as e:  # noqa: BLE001
            raise gr.Error(_friendly(e))

    progress(0.9, desc="Scoring and building files...")
    if use_job:
        kw, basis = analysis, f"the job on tab 2 ({analysis.job_title})"
    else:
        role = (target_role or "").strip() or f"{industry} professional"
        kw = JobAnalysis(job_title=role, company="", seniority=years, keywords=review.industry_keywords,
                         summary=f"Common ATS keywords for {role} with {years} in {industry}.")
        basis = f"{role}, {industry}, {years}"
    before = ats.score(text, kw)
    after = ats.score(ats.resume_to_text(review.improved_resume), kw)

    out = OUT_DIR / user.user_id / "review"
    out.mkdir(parents=True, exist_ok=True)
    base = render.safe_filename(f"{review.improved_resume.contact.full_name or 'Resume'}_Improved_Resume")
    docx_p = str(render.to_docx(review.improved_resume, out / f"{base}.docx"))
    pdf_p = str(render.to_pdf(review.improved_resume, out / f"{base}.pdf"))

    state = {"review": review, "analysis": kw, "original_id": original_id, "original_title": original_title,
             "industry": industry, "years": years, "text": text, "score": after["score"],
             "docx": docx_p, "pdf": pdf_p}
    return (_review_markdown(review, before, after, basis, notes),
            render.to_markdown(review.improved_resume), docx_p, pdf_p,
            gr.update(visible=True), saved_note, state, _session_choices(user))


def on_save_improved(user, state):
    if user is None or not state:
        raise gr.Error("Run a review first.")
    review: ResumeReview = state["review"]
    draft = ResumeDraft(resume=review.improved_resume, gaps_and_questions=review.gaps_and_questions)
    try:
        storage.save_session(
            user.user_id, title=f"{state['original_title']} (improved for {state['industry']})", draft=draft,
            analysis=state["analysis"], background=state["text"], jd="", preferences="", score=state["score"],
            docx_path=state["docx"], pdf_path=state["pdf"],
            extra_meta={"kind": "improved", "original_id": state["original_id"], "industry": state["industry"],
                        "years": state["years"]},
            extra_body={"kind": "improved", "review": review.model_dump(mode="json")})
    except Exception as e:  # noqa: BLE001
        raise gr.Error(f"Couldn't save: {_friendly(e)}")
    gr.Info("Improved version saved.")
    return (gr.update(visible=False), "✅ Saved. Your profile now has both your **original** and the **improved** "
            "version - open either from the 👤 Account tab.", _session_choices(user))


def on_skip_save():
    return gr.update(visible=False), "Not saved. Your original stays in your profile, and you can still download the improved files above."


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
            "kb-text":  {autocapitalize: "sentences"},
            "kb-pw":    {autocomplete: "current-password", enterkeyhint: "go"},
            "kb-newpw": {autocomplete: "new-password", enterkeyhint: "done"},
            "kb-code":  {inputmode: "numeric", autocomplete: "one-time-code", enterkeyhint: "done"}};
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

APP_NAME = "Jam's Resume Tool"
REPO_URL = os.getenv("REPO_URL", "https://github.com/jdsmithwes/resume_assistant")
OWN_COPY_MD = f"""Jam's Resume Tool is free and open source. Run your own copy with **your own Claude API key**,
so your usage never depends on this site's daily limits.

1. Get a Claude API key at [console.anthropic.com](https://console.anthropic.com/settings/keys) and set a monthly spend limit there.
2. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/), then run:

```
docker run -p 7860:7860 -e ANTHROPIC_API_KEY=your-key -v jams-resumes:/data ghcr.io/jdsmithwes/jams-resume-tool
```

3. Open http://localhost:7860. No account needed: your resumes are saved on your own computer.

Prefer the code? Clone or download it from the [GitHub repo]({REPO_URL}) - setup steps are in its README."""
GUIDE_URL = f"{REPO_URL}/blob/main/docs/run-your-own-copy.md"
OWN_NEW, OWN_PRO = "🌱 I'm new to this", "🧑‍💻 I've used Docker before"
OWN_COPY_NEW_MD = f"""No coding needed - about 20 minutes the first time, then two clicks to start it.
You'll need a computer (Mac or Windows) and a payment card for your own Claude account.

1. **Get a Claude key.** Sign up at [console.anthropic.com](https://console.anthropic.com), add a little
   credit under **Billing**, set a **monthly spend limit** so it can never cost more than you choose, then
   **API keys → Create key** and copy it. Keep it private, like a password.
2. **Install Docker Desktop** (free) from [docker.com](https://www.docker.com/products/docker-desktop/),
   open it, skip signing in, and wait for **Engine running**.
3. **Start the tool.** Open Terminal (Mac) or PowerShell (Windows), paste one line with your key in it,
   and press Enter. The guide gives you the exact line.
4. **Use it** at http://localhost:7860 - your resumes are saved on your own computer.

👉 **[Open the step-by-step guide with screenshots]({GUIDE_URL})** - every click explained, plus what to do
if something goes wrong."""
ASSETS = Path(__file__).parent / "assets"
_avatar_b64 = base64.b64encode((ASSETS / "jam_avatar.png").read_bytes()).decode()
AVATAR_SRC = f"data:image/png;base64,{_avatar_b64}"

HERO_HTML = f"""
<div class="jam-hero">
  <div class="jam-avatar-wrap"><img class="jam-avatar" src="{AVATAR_SRC}" alt="Jam, illustrated"></div>
  <div class="jam-hero-text">
    <div class="jam-kicker">ATS-ready · built with Claude</div>
    <h1>{APP_NAME}</h1>
    <p>Turn your own words - typed, spoken, or snapped as a photo - into a clean, ATS-friendly
       resume tailored to the job you want. Word and PDF, ready to send.</p>
  </div>
</div>"""

HEADER_HTML = f"""
<div class="jam-header">
  <img src="{AVATAR_SRC}" alt="">
  <span>{APP_NAME}</span>
  <a class="jam-own" href="{REPO_URL}#run-your-own-copy" target="_blank" rel="noopener">🛠️ Run your own copy</a>
</div>"""

BRAND_CSS = """
.jam-hero { display:flex; align-items:center; gap:28px; padding:28px 32px; border-radius:24px;
  background: radial-gradient(120% 140% at 0% 0%, #312e81 0%, #1e1b4b 45%, #500724 100%);
  color:#fff; box-shadow: 0 20px 50px -20px rgba(79,70,229,.55); overflow:hidden; position:relative; }
.jam-hero::after { content:""; position:absolute; inset:auto -60px -80px auto; width:260px; height:260px;
  background: radial-gradient(circle, rgba(236,72,153,.45), transparent 65%); pointer-events:none; }
.jam-avatar-wrap { flex:0 0 auto; animation: jam-float 6s ease-in-out infinite; }
.jam-avatar { width:180px; height:180px; display:block; filter: drop-shadow(0 10px 30px rgba(236,72,153,.45)); }
.jam-hero h1 { font-size: 2.6rem; line-height:1.05; margin:.15em 0 .3em; font-weight:800; letter-spacing:-.02em;
  background: linear-gradient(90deg,#c7d2fe,#fbcfe8); -webkit-background-clip:text; background-clip:text; color:transparent; }
.jam-hero p { color:#e0e7ff; font-size:1.05rem; margin:0; max-width:46ch; }
.jam-kicker { display:inline-block; font-size:.78rem; letter-spacing:.08em; text-transform:uppercase;
  color:#fbcfe8; background:rgba(255,255,255,.08); border:1px solid rgba(255,255,255,.15);
  padding:4px 10px; border-radius:999px; }
.status-banner { background:#fff7ed; border:1px solid #fdba74; border-radius:12px; padding:10px 14px !important; }
.tab-help { background: rgba(99,102,241,.07); border-left: 4px solid #6366f1; border-radius: 10px;
  padding: 10px 14px !important; margin-bottom: 6px; }
.tab-help p { margin: 0; line-height: 1.5; }
.jam-header { display:flex; align-items:center; gap:12px; font-weight:800; font-size:1.35rem; }
.jam-header img { width:44px; height:44px; }
.jam-own { margin-left:auto; font-size:.85rem; font-weight:600; text-decoration:none; padding:6px 12px;
  border-radius:999px; border:1px solid rgba(99,102,241,.35); color:inherit; }
.jam-own:hover { background: rgba(99,102,241,.08); }
@keyframes jam-float { 0%,100% { transform: translateY(0) } 50% { transform: translateY(-8px) } }
@media (prefers-reduced-motion: reduce) { .jam-avatar-wrap { animation:none } }
@media (max-width: 640px) {
  .jam-hero { flex-direction:column; text-align:center; padding:22px 18px; gap:14px; }
  .jam-avatar { width:140px; height:140px; }
  .jam-hero h1 { font-size: 2rem; }
}
"""

with gr.Blocks(title=APP_NAME) as demo:
    analysis_state = gr.State(None)
    draft_state = gr.State(None)
    device_state = gr.State("computer")
    user_state = gr.State(None)          # accounts.User, server-side only
    review_state = gr.State(None)        # last review result, until saved or skipped
    cl_state = gr.State(None)            # last cover letter's context (job, company, name, materials)
    cl_session_state = gr.State(None)    # saved cover letter currently open
    session_id_state = gr.State(None)    # saved session currently open/last saved
    # Refresh token kept (encrypted) in this browser's localStorage so a later
    # visit signs straight back in, for up to 30 days.
    saved_login = gr.BrowserState("", storage_key="resume_builder_login",
                                  secret=os.getenv("APP_SECRET") or None)


    status_banner = gr.Markdown(visible=False, elem_classes="status-banner")

    # ---- Welcome: ask which device ------------------------------------------
    with gr.Column(visible=True) as welcome:
        gr.HTML(HERO_HTML)
        gr.Markdown("### How are you using this app?\nWe'll set up the inputs to fit your screen and keyboard.")
        device_pick = gr.Radio(["📱 Cell phone", "💻 Computer"], label="I'm on a...", elem_classes="device-pick")
        with gr.Accordion("🛠️ Run your own copy (free, open source, bring your own Claude key)", open=False,
                          visible=not LOCAL_MODE):
            own_level = gr.Radio([OWN_NEW, OWN_PRO], value=OWN_NEW, label="Which instructions fit you?",
                                 elem_classes="device-pick")
            own_new_md = gr.Markdown(OWN_COPY_NEW_MD)
            own_pro_md = gr.Markdown(OWN_COPY_MD, visible=False)
            own_level.change(lambda c: (gr.update(visible=c == OWN_NEW), gr.update(visible=c == OWN_PRO)),
                             [own_level], [own_new_md, own_pro_md])

    with gr.Column(visible=False, elem_classes="phone-ui") as main_app:
        gr.HTML(HEADER_HTML)
        with gr.Row():
            device_note = gr.Markdown()
            switch_btn = gr.Button("Switch device", size="sm", scale=0)

        with gr.Tabs():
            # ---- Tab 1 -----------------------------------------------------
            with gr.Tab("1 · Your background"):
                help_bg = gr.Markdown(elem_classes="tab-help")
                # Phone: short guided fields instead of one long free-form box.
                with gr.Column(visible=False) as phone_bg:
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
                help_job = gr.Markdown(elem_classes="tab-help")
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
                help_gen = gr.Markdown(elem_classes="tab-help")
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
                with gr.Group(visible=SAVE_ON):
                    gr.Markdown("**💾 Save to my sessions** — your saved resumes are on the 📁 My resumes tab."
                                if LOCAL_MODE else
                                "**💾 Save to my sessions** — needs a free account (see the 👤 Account tab). "
                                "Saved resumes are there whenever you sign in again.")
                    session_title = gr.Textbox(label="Session name (optional)", elem_classes="kb-words",
                                               placeholder="e.g. Fabrikam - Senior Data Analyst")
                    with gr.Row():
                        save_btn = gr.Button("💾 Save", variant="primary")
                        save_new_btn = gr.Button("Save as a new copy")

            # ---- Review an existing resume (signed-in users) ---------------
            with gr.Tab("📄 Review my resume", visible=SAVE_ON):
                gr.Markdown("**What to provide:** your current resume (PDF, Word, a photo or text), your industry and "
                            "how long you've worked in it. We'll review it like a recruiter in your field, fix what "
                            "trips up ATS screening software, and show you exactly what changed. Your original is "
                            "kept in your profile; you choose whether to save the improved version too.",
                            elem_classes="tab-help")
                review_locked = gr.Markdown("🔒 **Sign in on the 👤 Account tab** to upload and review your resume.")
                with gr.Column(visible=False) as review_col:
                    rv_file = gr.File(label="Your current resume", file_types=intake.ACCEPTED, type="filepath")
                    with gr.Row():
                        rv_industry = gr.Dropdown(INDUSTRIES, value=None, label="What industry are you in?", allow_custom_value=True,
                                                  info="Pick one, or type your own.")
                        rv_years = gr.Dropdown(YEARS, value=None, label="How long have you been in it?")
                    rv_role = gr.Textbox(label="Role you're aiming for (optional)", elem_classes="kb-words",
                                         placeholder="e.g. Senior Financial Analyst")
                    rv_tailor = gr.Checkbox(label="Also tailor it to the job on '2 · Target job' (if you added one)")
                    rv_btn = gr.Button("🔎 Review & enhance", variant="primary", size="lg")
                    rv_saved_note = gr.Markdown()
                    with gr.Group(visible=False) as rv_save_group:
                        gr.Markdown("### Save the improved version to your profile alongside your original?")
                        with gr.Row():
                            rv_yes = gr.Button("Yes, save it", variant="primary")
                            rv_no = gr.Button("No thanks")
                    rv_review_md = gr.Markdown()
                    with gr.Row():
                        rv_docx = gr.File(label="Improved resume (.docx)")
                        rv_pdf = gr.File(label="Improved resume (PDF)")
                    with gr.Accordion("Preview the improved resume", open=False):
                        rv_preview = gr.Markdown()

            # ---- Cover letter ---------------------------------------------
            with gr.Tab("✉️ Cover letter"):
                gr.Markdown("**What to do here:** tailor a cover letter to the job on '2 · Target job'. Have one "
                            "already? Paste or upload it and we'll review it and improve it; otherwise we'll write one "
                            "from your resume (tab 3) or background (tab 1). Everything comes from your own experience "
                            "- nothing is invented. Edit the result freely before downloading.",
                            elem_classes="tab-help")
                with gr.Accordion("Your current cover letter (optional - to review and improve it)", open=False):
                    cl_file = gr.File(label="Upload it (PDF, Word, text or a photo)", file_types=intake.ACCEPTED,
                                      type="filepath")
                    cl_read_btn = gr.Button("Read & add below")
                    cl_existing = gr.Textbox(label="Or paste it here", lines=8, elem_classes="kb-text")
                with gr.Row():
                    cl_company = gr.Textbox(label="Company (optional)", elem_classes="kb-words",
                                            placeholder="Taken from the job posting if left blank")
                    cl_manager = gr.Textbox(label="Hiring manager's name (optional)", elem_classes="kb-name",
                                            placeholder="e.g. Ms. Rivera")
                cl_tone = gr.Dropdown(LETTER_TONES, value=LETTER_TONES[0], label="Tone")
                with gr.Accordion("More options", open=False):
                    cl_materials = gr.Textbox(label="Experience to draw on (optional)", lines=5, elem_classes="kb-text",
                                              placeholder="Leave blank to use your resume on tab 3, or tab 1")
                    cl_notes = gr.Textbox(label="Anything to mention? (only if true)", lines=2, elem_classes="kb-text",
                                          placeholder="e.g. referred by Sam Lee; relocating to Denver in June")
                cl_btn = gr.Button("✉️ Write / tailor my cover letter", variant="primary", size="lg")
                cl_review_md = gr.Markdown()
                cl_letter = gr.Textbox(label="Your cover letter (edit freely)", lines=16, elem_classes="kb-text")
                with gr.Row():
                    cl_docx = gr.File(label="Cover letter (.docx)")
                    cl_pdf = gr.File(label="Cover letter (PDF)")
                cl_rebuild_btn = gr.Button("Update files from my edits")
                cl_picks = gr.CheckboxGroup(LETTER_CHANGES, label="Quick changes (tap any)")
                cl_change = gr.Textbox(label="Request changes", elem_classes="kb-text",
                                       placeholder="e.g. mention my bilingual customer support work")
                cl_revise_btn = gr.Button("Revise letter")
                with gr.Group(visible=SAVE_ON):
                    gr.Markdown("**💾 Save this letter** — it appears with your resumes on the "
                                + ("📁 My resumes" if LOCAL_MODE else "👤 Account") + " tab.")
                    cl_title = gr.Textbox(label="Name (optional)", elem_classes="kb-words",
                                          placeholder="e.g. Fabrikam - cover letter")
                    with gr.Row():
                        cl_save_btn = gr.Button("💾 Save letter", variant="primary")
                        cl_save_new_btn = gr.Button("Save as a new copy")

            # ---- Tab 4 -----------------------------------------------------
            with gr.Tab("📁 My resumes" if LOCAL_MODE else "👤 Account", visible=SAVE_ON):
                acct_status = gr.Markdown("Not signed in. Sign in to save resumes and open them on any later visit.")
                with gr.Column() as signed_out_col:
                    acct_email = gr.Textbox(label="Email", type="email", elem_classes="kb-email")
                    acct_pw = gr.Textbox(label="Password", type="password", elem_classes="kb-pw",
                                         info="At least 8 characters, with upper case, lower case and a number.")
                    with gr.Row():
                        sign_in_btn = gr.Button("Sign in", variant="primary")
                        sign_up_btn = gr.Button("Create account")
                    with gr.Accordion("Enter the code we emailed you", open=False) as code_acc:
                        acct_code = gr.Textbox(label="6-digit code", elem_classes="kb-code")
                        with gr.Row():
                            confirm_btn = gr.Button("Confirm email", variant="primary")
                            resend_btn = gr.Button("Send a new code")
                    with gr.Accordion("Forgot your password?", open=False):
                        gr.Markdown("Enter your email above, tap **Send reset code**, then enter the code and a new password.")
                        forgot_btn = gr.Button("Send reset code")
                        reset_code = gr.Textbox(label="Reset code", elem_classes="kb-code")
                        new_pw = gr.Textbox(label="New password", type="password", elem_classes="kb-newpw")
                        reset_btn = gr.Button("Set new password")
                with gr.Column(visible=False) as signed_in_col:
                    sessions_dd = gr.Dropdown(label="My saved sessions", choices=[], interactive=True)
                    with gr.Row():
                        open_btn = gr.Button("Open", variant="primary")
                        refresh_btn = gr.Button("Refresh list")
                        delete_btn = gr.Button("Delete", variant="stop")
                    download_all_btn = gr.Button("⬇️ Download all my resumes (.zip)")
                    download_all_file = gr.File(label="Your resumes", visible=False)
                    sign_out_btn = gr.Button("Sign out", visible=not LOCAL_MODE)

    PHONE_FIELDS = [f_name, f_email, f_phone, f_city, f_linkedin, f_title, f_company, f_dates, f_did,
                    f_earlier, f_edu, f_skills]

    # ---- Wiring --------------------------------------------------------------
    device_pick.change(
        lambda c: on_device(c) if c else (gr.update(),) * 13, [device_pick],
        [device_state, welcome, main_app, phone_bg, computer_bg_extra, jd_cam_col, pref_picks, rev_picks,
         background, device_note, help_bg, help_job, help_gen])
    switch_btn.click(on_switch, None, [welcome, main_app, device_pick])

    bg_transcribe.click(on_transcribe, [bg_audio, background], [background, bg_audio])
    bg_extract.click(_soft(on_extract_background, 3), [user_state, bg_files, bg_cam, background], [background, bg_files, bg_cam])
    jd_extract.click(_soft(on_extract_jd, 3), [user_state, jd_files, jd_cam, jd], [jd, jd_files, jd_cam])
    analyze_btn.click(_soft(on_analyze, 3), [user_state, jd], [analysis_state, jd_header, kw_table])
    jd.change(lambda: None, None, analysis_state)  # JD edited -> stale analysis

    outs = [draft_state, analysis_state, preview, score_md, score_table, gaps_md, docx_out, pdf_out]
    gen_btn.click(_soft(on_generate, len(outs)), [user_state, device_state, background, jd, analysis_state, prefs, pref_picks,
                                               *PHONE_FIELDS], outs)
    revise_btn.click(_soft(on_revise, len(outs)), [user_state, device_state, revision, rev_picks, background, jd, analysis_state, prefs, pref_picks,
                                 draft_state, *PHONE_FIELDS], outs)

    # ---- Accounts --------------------------------------------------------------
    login_outs = [user_state, saved_login, acct_status, signed_out_col, signed_in_col, sessions_dd, acct_pw,
                  review_locked, review_col, rv_industry, rv_years]
    L = len(login_outs)
    demo.load(on_restore_login, [saved_login], login_outs)
    demo.load(on_status, None, [status_banner])
    download_all_btn.click(_soft(on_download_all, 1), [user_state], [download_all_file])
    sign_in_btn.click(_soft(on_sign_in, L), [acct_email, acct_pw], login_outs)
    acct_pw.submit(_soft(on_sign_in, L), [acct_email, acct_pw], login_outs)
    sign_up_btn.click(_soft(on_sign_up, 1), [acct_email, acct_pw], [code_acc])
    confirm_btn.click(_soft(on_confirm, L), [acct_email, acct_code, acct_pw], login_outs)
    resend_btn.click(_soft(on_resend, 0), [acct_email], None)
    forgot_btn.click(_soft(on_forgot, 0), [acct_email], None)
    reset_btn.click(_soft(on_reset, 1), [acct_email, reset_code, new_pw], [new_pw])
    sign_out_btn.click(on_sign_out, [user_state], [*login_outs, session_id_state])

    save_inputs = [user_state, session_id_state, session_title, draft_state, analysis_state, device_state,
                   background, jd, prefs, pref_picks, *PHONE_FIELDS]
    save_btn.click(_soft(lambda u, sid, *a: on_save(u, sid, False, *a), 2), save_inputs, [session_id_state, sessions_dd])
    save_new_btn.click(_soft(lambda u, sid, *a: on_save(u, sid, True, *a), 2), save_inputs, [session_id_state, sessions_dd])
    open_outs = [*outs, session_id_state, background, jd, prefs, pref_picks, *PHONE_FIELDS,
                 cl_letter, cl_review_md, cl_docx, cl_pdf, cl_session_state, cl_state]
    open_btn.click(_soft(on_open, len(open_outs)), [user_state, sessions_dd], open_outs)
    refresh_btn.click(_soft(_session_choices, 1), [user_state], [sessions_dd])
    rv_btn.click(_soft(on_review, 8), [user_state, rv_file, rv_industry, rv_years, rv_role, rv_tailor, jd, analysis_state],
                 [rv_review_md, rv_preview, rv_docx, rv_pdf, rv_save_group, rv_saved_note, review_state, sessions_dd])
    rv_yes.click(_soft(on_save_improved, 3), [user_state, review_state], [rv_save_group, rv_saved_note, sessions_dd])
    rv_no.click(on_skip_save, None, [rv_save_group, rv_saved_note])
    cl_read_btn.click(_soft(on_cl_read, 2), [user_state, cl_file, cl_existing], [cl_existing, cl_file])
    cl_btn.click(_soft(on_cl_write, 6), [user_state, device_state, cl_existing, cl_materials, cl_company, cl_manager,
                                         cl_tone, cl_notes, draft_state, background, jd, analysis_state, *PHONE_FIELDS],
                 [cl_review_md, cl_letter, cl_docx, cl_pdf, cl_state, cl_session_state])
    cl_revise_btn.click(_soft(on_cl_revise, 5), [user_state, cl_letter, cl_picks, cl_change, cl_tone, cl_state,
                                                 analysis_state], [cl_letter, cl_docx, cl_pdf, cl_picks, cl_change])
    cl_rebuild_btn.click(_soft(on_cl_rebuild, 2), [cl_letter, cl_state], [cl_docx, cl_pdf])
    cl_save_btn.click(_soft(lambda u, sid, *a: on_cl_save(u, sid, False, *a), 2),
                      [user_state, cl_session_state, cl_title, cl_letter, cl_state], [cl_session_state, sessions_dd])
    cl_save_new_btn.click(_soft(lambda u, sid, *a: on_cl_save(u, sid, True, *a), 2),
                          [user_state, cl_session_state, cl_title, cl_letter, cl_state], [cl_session_state, sessions_dd])
    delete_btn.click(_soft(on_delete, 2), [user_state, sessions_dd, session_id_state], [sessions_dd, session_id_state])

if __name__ == "__main__":
    if not os.getenv("ANTHROPIC_API_KEY"):
        print("⚠️  ANTHROPIC_API_KEY is not set. Copy .env.example to .env and add your key.")
    if not ACCOUNTS_ON:
        print("ℹ️  Accounts are off. Set COGNITO_CLIENT_ID and RESUME_BUCKET in .env to turn them on.")
    elif not os.getenv("APP_SECRET"):
        print("⚠️  APP_SECRET is not set, so 'stay signed in' won't survive a server restart.")
    demo.queue().launch(theme=gr.themes.Soft(primary_hue="indigo"), css=PHONE_CSS + BRAND_CSS, head=PHONE_HEAD,
                        favicon_path=str(ASSETS / "favicon.png"))
