# Jam's Resume Tool (LangChain + Claude + Gradio)

Builds ATS-friendly, industry-standard resumes from typed, spoken, or photographed input,
tailored to a job description, exported as **PDF** and **Word (.docx)**.

## Setup

```bash
cd ~/resume_assistant
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # then paste your ANTHROPIC_API_KEY into .env
.venv/bin/python app.py     # open http://127.0.0.1:7860
```

## How it works

| Step | Input | Engine |
|---|---|---|
| Your background | Text, voice (mic/upload), images/PDF (old resume, LinkedIn screenshots, webcam) | Voice → local `faster-whisper`; images/PDF → Claude vision |
| Target job | Pasted text, photo/screenshot/PDF of posting | Claude vision → Claude extracts weighted ATS keywords (structured output) |
| Generate | Background + keywords + preferences | Claude writes a structured `Resume` (Pydantic) + honest "gaps & questions" |
| Score | Generated resume vs. keywords | Deterministic regex match (with aliases), weighted required/preferred |
| Export | `Resume` object | `python-docx` (single-column, ATS-safe) and `reportlab` PDF |

The writer prompt forbids fabricating experience. Job keywords the candidate's input
doesn't support are listed as gaps rather than invented.

## Files
- `app.py` - Gradio UI and event wiring
- `resume_ai/llm.py` - `ChatAnthropic` setup and LangChain chains (extract, analyze JD, write/revise)
- `resume_ai/schemas.py` - Pydantic models for keywords and resume
- `resume_ai/ats.py` - keyword coverage score
- `resume_ai/render.py` - DOCX / PDF / Markdown renderers
- `resume_ai/speech.py` - local speech-to-text

## Config (`.env`)
- `RESUME_MODEL` - default `claude-opus-5-5`
- `ENABLE_REFUSAL_FALLBACK` - server-side fallback model if a request is declined (default `true`)
- `WHISPER_MODEL_SIZE` - `tiny.en` / `base.en` / `small.en` (bigger = more accurate, slower)
