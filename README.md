# Jam's Resume Tool (LangChain + Claude + Gradio)

Builds ATS-friendly, industry-standard resumes from typed, spoken, or photographed input,
tailored to a job description, exported as **PDF** and **Word (.docx)**.

**Try it:** the [hosted version](https://d2y2udmwaby851.cloudfront.net) is free to use with a daily limit. Want unlimited use? Run your own copy
with your own Claude API key - see [Run your own copy](#run-your-own-copy) (there's a
[beginner's guide](docs/run-your-own-copy.md) too).

> **Next version:** [`resume-tailor/`](resume-tailor/) is a simpler tool built on n8n, with a senior recruiter review.

## Run your own copy

| Never done this before? | Comfortable with Docker or Python? |
|---|---|
| 👉 **[Step-by-step guide with screenshots](docs/run-your-own-copy.md)**: no coding, about 20 minutes, every click explained | Use the short instructions below |

You pay Anthropic directly for your own usage (set a monthly spend limit in the console), and nothing
depends on the hosted site. No AWS account is needed: your own copy runs in **single-user mode** - no
sign-in, and saved resumes stay on your computer.

**1. Get a Claude API key** at [console.anthropic.com](https://console.anthropic.com/settings/keys)
and set a monthly spend limit under Billing.

**2a. Easiest - Docker** (install [Docker Desktop](https://www.docker.com/products/docker-desktop/) first):

```bash
docker run -p 7860:7860 -e ANTHROPIC_API_KEY=your-key -v jams-resumes:/data ghcr.io/jdsmithwes/jams-resume-tool
```

Open http://localhost:7860. The `jams-resumes` volume keeps your saved resumes between runs.
The image is published for both `linux/amd64` and `linux/arm64` (Apple Silicon).

**2b. From the code** (Python 3.11):

```bash
git clone https://github.com/jdsmithwes/resume_assistant.git
cd resume_assistant
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env          # paste your key into ANTHROPIC_API_KEY; leave the AWS settings blank
.venv/bin/python app.py       # open http://127.0.0.1:7860
```

Saved resumes go to `~/.jams-resume-tool` (change with `LOCAL_DATA_DIR`).

**2c. Your own hosted, multi-user site on AWS** - see [Hosting](#hosting-aws-and-cicd-github-actions) below.

## Setup (development)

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
| Review my resume (signed in) | Existing resume (PDF/DOCX/photo/text) + industry + years in it | File checks (tables, text boxes, header contact info) → Claude reviews like an industry recruiter and rewrites; before/after ATS score on industry keywords |
| Accounts & sessions | Email + password | Amazon Cognito; profiles + session data in DynamoDB, files in S3 |

The writer prompt forbids fabricating experience. Job keywords the candidate's input
doesn't support are listed as gaps rather than invented.

## Files
- `app.py` - Gradio UI and event wiring
- `resume_ai/llm.py` - `ChatAnthropic` setup and LangChain chains (extract, analyze JD, write/revise)
- `resume_ai/schemas.py` - Pydantic models for keywords and resume
- `resume_ai/ats.py` - keyword coverage score
- `resume_ai/render.py` - DOCX / PDF / Markdown renderers
- `resume_ai/speech.py` - local speech-to-text
- `resume_ai/accounts.py` - Cognito sign-up / sign-in / reset / stay-signed-in
- `resume_ai/storage.py` - profiles + sessions (DynamoDB) and files (S3)
- `resume_ai/intake.py` - read uploaded resumes and flag ATS file problems

## Config (`.env`)
- `RESUME_MODEL` - default `claude-opus-5-5`
- `ENABLE_REFUSAL_FALLBACK` - server-side fallback model if a request is declined (default `true`)
- `WHISPER_MODEL_SIZE` - `tiny.en` / `base.en` / `small.en` (bigger = more accurate, slower)
- Accounts (optional; all blank = accounts off): `AWS_REGION`, `COGNITO_USER_POOL_ID`, `COGNITO_CLIENT_ID`,
  `RESUME_BUCKET` (S3 files), `DATA_TABLE` (DynamoDB; blank = keep records as JSON in S3), `APP_SECRET`

## Data model (DynamoDB table, one partition per user)

| pk | sk | Holds |
|---|---|---|
| `USER#<cognito sub>` | `PROFILE` | email, industry, years, target role, timestamps |
| `USER#<cognito sub>` | `SESSION#<id>` | kind (generated / original / improved), title, score, saved_at, resume JSON |

Local index `by_saved_at` lists a user's sessions newest first. Files live in S3 under
`users/<sub>/sessions/<id>/`.

## Hosting (AWS) and CI/CD (GitHub Actions)

```
GitHub push to main ─▶ Actions: build image ─▶ smoke test ─▶ push to ECR ─▶ ECS rolling deploy
                       (OIDC role, no stored AWS keys)

Visitor ─HTTPS─▶ CloudFront ─private VPC origin─▶ internal ALB (sticky) ─▶ ECS Fargate (1-4 tasks, CPU autoscaling)
                                                                            ├─ Cognito · DynamoDB · S3
                                                                            └─ secrets from Secrets Manager
```

| Stack (`infra/`) | What it creates |
|---|---|
| `foundation.yaml` | ECR repo, log group, `resume-assistant/app` secret, ECS execution + task roles, GitHub OIDC deploy role |
| `app.yaml` | security groups, internal ALB, CloudFront + VPC origin, ECS cluster/service/task, autoscaling |
| `guard.yaml` | monthly AWS Budget on `project=resume-assistant`, SNS, guard Lambda, monthly restore schedule |

Deploy or update a stack: `python infra/deploy.py <foundation|app|guard> [Key=Value ...]`.
Day to day you only push to `main`; `.github/workflows/deploy.yml` ships it.

**Budget guard** (default cap $80): owner emailed at 50% and 100%; users emailed at 50% and 75% to
download their resumes (Account tab → "Download all my resumes"), and the app shows a banner; at 100% the
service scales to zero until the 1st of the next month. Claude API usage is billed by Anthropic and is
not included - set a spend limit in the Anthropic Console too.
