# Resume Tailor

Paste a job description and add a Word or PDF resume. A senior recruiter review and a keyword check guide the rewrite; you
accept, edit or reject each change, answer a few questions to add the details only you know, and download a
Word file. A Word upload keeps its layout; a PDF upload comes back as a new Word file with a simple layout.

## How it works

```
Browser (site/)                                n8n (n8n/workflow.json)
 read file  ──┬─ job description ───────────▶ analyze    keywords an ATS would search for
              └─ job description + text ────▶ recruiter  first impression, angle, concerns, questions
 review ◀────── both results + text ────────▶ rewrite    summary and bullets, then checks for new claims
 answer questions ──────────────────────────▶ rewrite    works the answers in
 edit any line      (stays in the browser)
 run another round ─────────────────────────▶ recruiter, then rewrite, on the resume as it now stands
 save .docx (score calculated here)
```

- `site/`: plain HTML, CSS and JavaScript with no build step. `docx.js` reads and edits a Word file in the browser;
  `pdf.js` reads a PDF and builds a new Word file from it, using Mozilla's pdf.js 6.5.438 (Apache-2.0) in `vendor/`;
  `app.js` runs the page and the score. Only the resume's text is sent to n8n, never the file.
  `checks.js` works out verb style and years of experience and lists things worth tidying;
  `evidence.js` reads the optional evidence notes and decides what may leave the browser.
- `n8n/workflow.json`: the workflow, exported without credentials. It is a copy: after changing the workflow in n8n,
  export it again.
- `tests/`: run `node --test resume-tailor/tests/*.mjs`. They use invented data and run the code inside `workflow.json`.
- `infra/`: the AWS hosting (stack `resume-tailor-site`, tagged `project=resume-tailor`) and its deploy script.

## Honesty rules

- The writer may use only the resume, the candidate's own answers and confirmed evidence notes. The recruiter's notes are direction, not facts.
- After each rewrite, code (not AI) looks for numbers, and for tools or certifications named in the posting, that the
  bullet, the answers and confirmed facts about the same job do not contain. Those rewrites start switched off, with a
  warning. "Seven" and "7" count as the same number.
- **Ownership verbs.** "Helped" may not become "Led". Code warns when a rewrite uses a leadership word and neither the
  bullet, an answer nor a confirmed fact about the same work supports it. It compares a word list, so it can warn needlessly.
- **Dropped facts.** Each suggestion lists what it leaves out ("Leaves out: ..."). The writer reports these, and code adds
  any number that went missing.
- **Evidence notes.** Facts marked `ok` may be used, and only for the employer or project they belong to. Facts marked
  `confirm` are shown as questions and are not sent until answered. Facts marked `do_not_use`, or with any other status,
  never leave the browser, and neither do the gap details. Resume lines that seem to describe a held fact are not sent
  either. They are listed under "Worth tidying" but stay in the resume until the candidate changes them.
- Job requirements the resume does not support become questions.
- Later rounds also send the wording in the uploaded file, so claims cannot grow a little with each rewrite. Suggestions
  that were not used are sent too, so they are not offered again. Anything the candidate types counts as their own account.

## Evidence notes (optional)

A `candidate-evidence.yaml` file holds true facts that are not on the resume. The page reads it from the candidate's
computer. It is private: git ignores `candidate-evidence*.yaml`, so never commit one or put it in `site/`.

```yaml
jobs:
  - employer: Example Freight      # as written on the resume
    facts:
      - fact: Planned routes for 3 depots
        status: ok                 # ok, confirm or do_not_use
projects:
  - name: Example Store
    label: personal project
    facts:
      - fact: Built a stock tracker in Python
        status: confirm
gap:
  label: My own wording            # never sent; prompts see "Career Break"
never_claim: [Certifications I do not hold]
preferences: [Keep the summary to three lines]
questions_worth_asking: [How large was the budget?]
```

"Save updated evidence notes" downloads a copy with newly confirmed facts marked `ok`. "Remember these files in this
browser" also stores the notes in that browser, so leave it off on a shared computer.

## Set up

1. In n8n, import `n8n/workflow.json`.
2. Pick your Anthropic credential in the three Claude nodes.
3. Create a **Header Auth** credential for this tool only, with the header name `X-Access-Code` and a value to share
   with the people using it. Select it in all three webhook nodes. If n8n filled in another project's key, replace it.
4. Copy `site/config.example.js` to `site/config.js` and put in your n8n address. Git ignores `config.js`.
5. Host the page on AWS: `python resume-tailor/infra/deploy.py` creates a private S3 bucket behind CloudFront, uploads
   `site/`, and prints the address. Run it again after changing anything in `site/` or `infra/`; GitHub does not deploy it.
6. In the three webhook nodes, set the Allowed Origins option to that address.
7. Publish the workflow.

## Good to know

- The score is a weighted keyword match (must-have 3, preferred 2, nice to have 1), not any employer's real ATS score.
- Successful live runs are not stored in n8n. Failed ones are, and they contain the resume text.
- Entries containing links, tabs or tracked changes are left alone, to avoid damaging them. If an entry mixes
  formatting, such as a bold job title, a small edit keeps it; a full rewrite uses the formatting of its longest part.
- Each round is two more Claude calls. The keywords are kept from the first round, so scores stay comparable.
- Bullets are written to one line and one idea. Code marks any over 115 characters, and the writer must shorten or split
  those. A line break inside a bullet starts another bullet, both in rewrites and in the page.
- Verbs in the current job follow the resume's own style ("Lead" or "Leads") unless the candidate picks one. Years of
  experience are calculated from the job dates; overlaps count once and gaps do not count.
- Points under "Already decided?" are followed in later rounds and not raised again.
- Facts about a job or project with no bullets on the resume cannot be added by the tool; the recruiter says where they fit.
- Lines cannot be removed or moved in the page. Do that in Word.
- A PDF stores only positions on a page, so its lines and bullets are worked out from the layout. Multi-column PDFs may
  come through in the wrong order. Scans, locked files, and PDFs whose letters are stored wrongly are refused with a reason.
- The summary is found by its heading (Summary, Professional Summary, Profile and similar).
