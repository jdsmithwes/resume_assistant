# Jam's Resume Tool: notes for Claude Code

Gradio app that builds, reviews and tailors resumes and cover letters with Claude. It runs live on AWS
(CloudFront → ECS Fargate) and can also run as a single-user copy with no AWS (see README).

## Before starting an enhancement
- Read the project notes first: https://claude.ai/artifact/7xE1KoX5s41fDm8r1XTuDK
  (status, decisions and their reasons, open questions, next-steps checklist, problems already solved).
  If you can't open it, ask the owner to paste the relevant part.
- After finishing a feature, update those notes: status table, decisions, the next-steps checklist.

## How changes ship
- Work on a branch and open a pull request. Merging to `main` deploys automatically
  (`.github/workflows/deploy.yml`: build → smoke test → push to ECR → ECS rollout).
  Pushes that only change `*.md` or `infra/**` don't deploy.
- `publish-image.yml` also publishes the public single-user image `ghcr.io/jdsmithwes/jams-resume-tool`.
- Changes under `infra/` (CloudFormation) are NOT deployed by CI. The owner runs
  `python infra/deploy.py <foundation|app|guard>` from their Mac with AWS credentials.
  From a cloud/phone session, edit the templates and say clearly that this step is still needed.
- Smoke check before pushing: `python -c "import app"` must succeed. In single-user mode
  (no Cognito settings) `app.LOCAL_MODE` must be true.

## Code map
- `app.py`: the whole UI (tabs, handlers, phone vs computer layout, help text, CSS)
- `resume_ai/llm.py`: Claude calls and prompts (LangChain ChatAnthropic, structured output)
- `resume_ai/schemas.py`: Pydantic schemas for job analysis, resume, review, cover letter
- `resume_ai/render.py`: Word / PDF / Markdown output (single-column, ATS-safe)
- `resume_ai/storage.py`: profiles and saved sessions (DynamoDB + S3, or local folder in single-user mode)
- `resume_ai/accounts.py`: Cognito sign-up / sign-in; `resume_ai/usage.py`: daily limits
- `resume_ai/intake.py`: reading uploaded resumes plus ATS file checks

- `resume-tailor/`: the planned replacement for this app, a static page backed by an n8n workflow. It is separate from
  the Gradio app and does not deploy with it. See `resume-tailor/README.md`.

## Rules that matter
- Never invent facts about the candidate. Anything the job wants that the person's materials
  don't support goes in "Worth adding (only if true)", never in the resume or letter.
- Don't show internal field names (e.g. `gaps_and_questions`) in user-facing text.
- Every Claude-powered action goes through `_metered(...)` so daily limits apply and failed calls are refunded.
- Gradio handlers: `gr.Request` / `gr.Progress` must be positional parameters before any `*args`,
  otherwise Gradio won't inject them. Wrap handlers with `_soft` so errors show as warnings
  without clearing the form.
- Keep phone mode working: test both layouts when changing inputs.
- The repo is public: never commit secrets, `.env`, account IDs or personal emails.

## Owner preferences
- Give IAM policies, config and other paste-ready snippets as full code blocks in chat, not just a file path.
- Explain AWS console steps plainly; the owner does sign-ins, verification codes and purchases themselves.
