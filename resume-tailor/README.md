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
- `n8n/workflow.json`: the workflow, exported without credentials. It is a copy: after changing the workflow in n8n,
  export it again.
- `infra/`: the AWS hosting (stack `resume-tailor-site`, tagged `project=resume-tailor`) and its deploy script.

## Honesty rules

- The writer may use only the resume and the candidate's own answers. The recruiter's notes are direction, not facts.
- After each rewrite, code (not AI) looks for numbers, and for tools or certifications named in the posting, that the
  bullet and the answers do not contain. Those rewrites start switched off, with a warning.
- Job requirements the resume does not support become questions.
- Later rounds also send the wording in the uploaded file, so claims cannot grow a little with each rewrite. Suggestions
  that were not used are sent too, so they are not offered again. Anything the candidate types counts as their own account.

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
- Bullets are written to one line and one idea. Code marks any over 120 characters, and the writer must shorten or split
  those. A line break inside a bullet starts another bullet, both in rewrites and in the page.
- Lines cannot be removed or moved in the page. Do that in Word.
- A PDF stores only positions on a page, so its lines and bullets are worked out from the layout. Multi-column PDFs may
  come through in the wrong order. Scans, locked files, and PDFs whose letters are stored wrongly are refused with a reason.
- The summary is found by its heading (Summary, Professional Summary, Profile and similar).
