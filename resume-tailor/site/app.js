import { API } from './config.js';
import { openDocx } from './docx.js';

const $ = id => document.getElementById(id);
const WEIGHTS = { required: 3, preferred: 2, nice_to_have: 1 };
const MAX_FILE = 3 * 1024 * 1024;

let resume = null; // { name, buffer, paragraphs, save }
let result = null; // { jobDescription, job, recruiter, before, bullets: [{ id, original, rewritten, use, ... }], questions }

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

// ---- Keyword score: plain word matching, so the same resume always gets the same score ----
const isWordChar = c => !!c && /[A-Za-z0-9_]/.test(c);
function contains(text, term) {
  const t = text.toLowerCase(), k = term.trim().toLowerCase();
  if (!k) return false;
  for (let i = t.indexOf(k); i !== -1; i = t.indexOf(k, i + 1)) {
    if (!isWordChar(t[i - 1]) && !isWordChar(t[i + k.length])) return true;
  }
  return false;
}
function score(text, keywords) {
  let got = 0, total = 0;
  const found = keywords.map(k => {
    const hit = [k.term, ...(k.aliases || [])].some(t => contains(text, t));
    const weight = WEIGHTS[k.importance] || 1;
    total += weight;
    if (hit) got += weight;
    return hit;
  });
  return { percent: total ? Math.round((100 * got) / total) : 0, found };
}
function resumeText() {
  const changes = chosenChanges();
  return resume.paragraphs.map(p => changes.get(p.id) ?? p.text).join('\n');
}
const chosenChanges = () => new Map((result?.bullets || [])
  .filter(b => b.use && b.rewritten.trim()).map(b => [b.id, b.rewritten.trim().replace(/\s+/g, ' ')]));

// ---- Remembering the resume and access code in this browser only ----
const store = {
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, value); return true; } catch { return false; } },
  drop(key) { try { localStorage.removeItem(key); } catch { /* storage is blocked, nothing saved */ } },
};
function saveResume() {
  if (!resume || !$('remember').checked) return store.drop('resume');
  let binary = '';
  for (const b of new Uint8Array(resume.buffer)) binary += String.fromCharCode(b);
  if (!store.set('resume', JSON.stringify({ name: resume.name, data: btoa(binary) }))) {
    $('remember').checked = false;
    $('error').textContent = 'This browser could not remember the resume. You can still tailor it now.';
  }
}

async function loadResume(name, buffer) {
  const pdf = /\.pdf$/i.test(name);
  // The PDF reader is large, so it only loads when a PDF is used.
  const opened = pdf ? await (await import('./pdf.js')).openPdf(buffer) : await openDocx(buffer);
  const count = opened.paragraphs.filter(p => p.bullet).length;
  if (!count) throw new Error('no bullets');
  resume = { name, buffer, pdf, ...opened };
  $('fileName').textContent = name;
  $('fileNote').textContent = `${count} bullet points found. ${pdf ? 'You will get a new Word file with a clean, simple layout.' : 'Your layout stays as it is.'} Choose another file to replace it.`;
  $('pdfNote').hidden = !pdf;
}
async function takeFile(file) {
  $('error').textContent = '';
  if (!file) return;
  if (!/\.(docx|pdf)$/i.test(file.name)) {
    $('error').textContent = 'Please use a Word .docx or PDF file. In Pages, Google Docs or older Word, export or save as .docx first.';
    return;
  }
  if (file.size > MAX_FILE) { $('error').textContent = 'That file is over 3 MB. Remove large images and try again.'; return; }
  try {
    await loadResume(file.name, await file.arrayBuffer());
    saveResume();
  } catch (e) {
    const pdf = /\.pdf$/i.test(file.name);
    if (e.message === 'no bullets') {
      $('error').textContent = pdf ? 'No bullet points were found in that PDF. Try the Word version of your resume.'
        : 'No editable bullet points were found. Make sure your experience uses Word bullets.';
    } else if (e.message === 'no text') {
      $('error').textContent = 'That PDF has no readable text, so it may be a scan or a picture. Use the Word version of your resume.';
    } else if (e.message === 'damaged text') {
      $('error').textContent = `Some letters in that PDF are stored wrongly (one word reads as "${e.example}"), and employers' systems may see the same thing. Use the Word version, and export a fresh PDF before you apply with it.`;
    } else if (e.name === 'PasswordException') {
      $('error').textContent = 'That PDF is locked with a password. Save an unlocked copy and try again.';
    } else {
      $('error').textContent = pdf ? 'That PDF could not be read. Export it again, or use the Word version of your resume.'
        : 'That file could not be read. Open it in Word, save it as .docx again, and retry.';
    }
  }
}

// ---- Talking to n8n ----
async function call(step, body) {
  let response;
  try {
    response = await fetch(`${API}/${step}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Access-Code': $('code').value.trim() },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(120000),
    });
  } catch (e) {
    throw new Error(e.name === 'TimeoutError' ? 'This took too long. Please try again.' : 'Could not reach the tailoring service. Check your connection and try again.');
  }
  if (response.status === 401 || response.status === 403) throw new Error('That access code was not accepted.');
  const reply = await response.text().catch(() => '');
  let data = null;
  try { data = JSON.parse(reply); } catch { /* not the answer we expect, reported below */ }
  if (response.status === 400 && data?.error) throw new Error(data.error);
  if (!response.ok || !data) {
    const detail = String(data?.message || reply.replace(/<[^>]*>/g, ' ')).replace(/\s+/g, ' ').trim().slice(0, 150) || 'empty reply';
    throw new Error(`Something went wrong while tailoring. Please try again. (Details: ${step}, ${response.status}, ${detail})`);
  }
  return data;
}

$('start').addEventListener('submit', async event => {
  event.preventDefault();
  $('error').textContent = '';
  if (!resume) { $('error').textContent = 'Add your resume first.'; return; }
  const jobDescription = $('job').value.trim();
  $('go').disabled = true;
  try {
    $('status').textContent = 'Step 1 of 2: a senior recruiter is reading your resume against this job…';
    const { paragraphs } = resume;
    const [job, recruiter] = await Promise.all([
      call('analyze', { jobDescription }),
      call('recruiter', { jobDescription, paragraphs }),
    ]);
    store.set('code', $('code').value.trim());
    $('status').textContent = 'Step 2 of 2: rewriting for the recruiter and the software. This can take a minute or so…';
    const rewrite = await call('rewrite', { jobDescription, keywords: job.keywords, paragraphs, recruiter });
    result = null;
    const before = score(resumeText(), job.keywords);
    // Anything the checks flagged starts switched off, so it is only used on purpose.
    result = {
      jobDescription, job, recruiter, before,
      bullets: rewrite.bullets.map(b => ({ ...b, use: !needsCheck(b) })),
      questions: [...recruiter.questions, ...rewrite.gaps.map(g => ({ id: null, question: g.question }))],
    };
    showReview();
  } catch (e) {
    $('error').textContent = e.message;
  } finally {
    $('go').disabled = false;
    $('status').textContent = '';
  }
});

// ---- Review screen ----
const needsCheck = b => b.newNumbers.length > 0 || b.newTools.length > 0;
function markRemoved(original, rewritten) {
  const kept = new Set(rewritten.toLowerCase().match(/[a-z0-9]+/g) || []);
  return original.split(/(\s+)/).map(word => {
    const core = word.toLowerCase().match(/[a-z0-9]+/g);
    return core && !core.some(c => kept.has(c)) ? el('del', {}, word) : word;
  });
}
const fit = area => { area.style.height = 'auto'; area.style.height = `${area.scrollHeight + 2}px`; };

function bulletCard(b) {
  const card = el('fieldset');
  const name = `bullet-${b.id}`;
  const keep = el('input', { type: 'radio', name, id: `${name}-old` });
  const use = el('input', { type: 'radio', name, id: `${name}-new` });
  const area = el('textarea', { value: b.rewritten, rows: 1 });
  area.setAttribute('aria-label', 'New wording, editable');
  const sync = () => { keep.checked = !b.use; use.checked = b.use; card.classList.toggle('keep', !b.use); };
  const choose = value => { b.use = value; sync(); updateScore(); };
  keep.addEventListener('change', () => choose(false));
  use.addEventListener('change', () => choose(true));
  area.addEventListener('input', () => { b.rewritten = area.value; fit(area); choose(true); });
  if (b.summary) card.append(el('p', { className: 'tag' }, 'Professional summary'));
  card.append(el('div', { className: 'pair' },
    el('div', {}, el('label', {}, keep, 'Keep original'), el('p', { className: 'old' }, ...markRemoved(b.original, b.rewritten))),
    el('div', {}, el('label', {}, use, 'Use new wording'), area)));
  const fresh = b.newKeywords.length ? ` New wording for your resume: ${b.newKeywords.join(', ')}.` : '';
  card.append(el('p', { className: 'note' }, b.reason + fresh));
  const flags = [];
  if (b.newNumbers.length) flags.push(`a number not in the original (${b.newNumbers.join(', ')})`);
  if (b.newTools.length) flags.push(`a tool or certification not in the original (${b.newTools.join(', ')})`);
  if (flags.length) card.append(el('p', { className: 'flag' }, `Check this one: it adds ${flags.join(' and ')}. Use it only if it is true.`));
  sync();
  b.sync = sync;
  b.fit = () => fit(area);
  return card;
}

function updateScore() {
  const { job, before, bullets } = result;
  const now = score(resumeText(), job.keywords);
  $('before').textContent = `${before.percent}%`;
  $('after').textContent = `${now.percent}%`;
  $('count').textContent = `${bullets.filter(b => b.use).length} of ${bullets.length} rewrites in use`;
  $('keywords').replaceChildren(...job.keywords.map((k, i) => {
    const state = !now.found[i] ? 'missing' : before.found[i] ? 'had' : 'added';
    const label = { missing: k.importance === 'required' ? 'Missing, must-have' : 'Missing', had: 'Already there', added: 'Added' }[state];
    return el('li', { className: state }, k.term, el('span', {}, label));
  }));
}

function showBullets() {
  const { bullets } = result;
  $('bullets').replaceChildren(...(bullets.length ? bullets.map(bulletCard)
    : [el('p', {}, 'Your resume already fits this job well, so no rewrites are suggested.')]));
  updateScore();
  bullets.forEach(b => b.fit());
}
function showQuestions() {
  $('answers').hidden = !result.questions.length;
  $('questions').replaceChildren(...result.questions.map((q, i) => {
    q.area = el('textarea', { id: `answer-${i}`, rows: 1, maxLength: 1500 });
    return el('div', {}, el('label', { htmlFor: `answer-${i}` }, q.question), q.area);
  }));
}

function showReview() {
  const { job, recruiter } = result;
  $('jobTitle').textContent = [job.job_title, job.company].filter(Boolean).join(', ');
  $('jobSummary').textContent = job.summary;
  $('impression').textContent = recruiter.first_impression;
  $('angle').textContent = recruiter.angle;
  $('strengths').replaceChildren(...recruiter.strengths.map(s => el('li', {}, s)));
  $('concerns').replaceChildren(...recruiter.concerns.flatMap(c => [el('dt', {}, c.issue), el('dd', {}, c.fix)]));
  $('improveStatus').textContent = $('improveError').textContent = '';
  showQuestions();
  $('start').hidden = true;
  $('review').hidden = $('restart').hidden = false;
  showBullets();
  scrollTo(0, 0);
  $('jobTitle').focus();
}

// Answers are worked into the wording currently chosen, so edits and choices are kept.
$('answers').addEventListener('submit', async event => {
  event.preventDefault();
  const current = result;
  const answered = current.questions.filter(q => q.area.value.trim());
  $('improveStatus').textContent = $('improveError').textContent = '';
  if (!answered.length) { $('improveError').textContent = 'Answer at least one question first.'; return; }
  $('answers').inert = $('bullets').inert = true;
  $('improve').disabled = true;
  $('improveStatus').textContent = 'Working your answers in…';
  try {
    const chosen = chosenChanges();
    const { bullets } = await call('rewrite', {
      jobDescription: current.jobDescription, keywords: current.job.keywords, recruiter: current.recruiter,
      paragraphs: resume.paragraphs.map(p => ({ ...p, text: chosen.get(p.id) ?? p.text })),
      answers: answered.map(q => ({ id: q.id, question: q.question, answer: q.area.value.trim() })),
    });
    if (result !== current) return; // they started another job meanwhile
    const originals = new Map(resume.paragraphs.map(p => [p.id, p.text]));
    const merged = new Map(current.bullets.map(b => [b.id, b]));
    for (const b of bullets) merged.set(b.id, { ...b, original: originals.get(b.id), use: !needsCheck(b) });
    current.bullets = [...merged.values()].sort((a, b) => a.id - b.id);
    if (bullets.length) current.questions = current.questions.filter(q => !answered.includes(q));
    const unanswered = current.questions.map(q => q.area.value);
    showQuestions();
    current.questions.forEach((q, i) => { q.area.value = unanswered[i]; });
    showBullets();
    $('answers').hidden = false;
    $('improveStatus').textContent = bullets.length
      ? `${bullets.length} ${bullets.length === 1 ? 'entry' : 'entries'} improved with your answers.`
      : 'Those answers did not lead to a change. Try adding which job it was and what the result was.';
  } catch (e) {
    $('improveStatus').textContent = '';
    $('improveError').textContent = e.message;
  } finally {
    $('answers').inert = $('bullets').inert = false;
    $('improve').disabled = false;
  }
});

function setAll(value) {
  for (const b of result.bullets) {
    b.use = value && !needsCheck(b);
    b.sync();
  }
  updateScore();
}
$('allOn').addEventListener('click', () => setAll(true));
$('allOff').addEventListener('click', () => setAll(false));
addEventListener('resize', () => result?.bullets.forEach(b => b.fit()));

$('download').addEventListener('click', async () => {
  $('saveError').textContent = '';
  try {
    const blob = await resume.save(chosenChanges());
    const tag = (result.job.company || result.job.job_title).replace(/[^\p{L}\p{N}]+/gu, '_').replace(/^_|_$/g, '').slice(0, 40);
    const link = el('a', { href: URL.createObjectURL(blob), download: `${resume.name.replace(/\.(docx|pdf)$/i, '')}_${tag || 'tailored'}.docx` });
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
  } catch {
    $('saveError').textContent = 'The Word file could not be created. Your choices are still here, so please try again.';
  }
});

$('restart').addEventListener('click', () => {
  result = null;
  $('job').value = '';
  $('review').hidden = $('restart').hidden = true;
  $('start').hidden = false;
  $('job').focus();
});

// ---- Form setup ----
$('file').addEventListener('change', e => takeFile(e.target.files[0]));
$('remember').addEventListener('change', saveResume);
for (const type of ['dragenter', 'dragover']) $('drop').addEventListener(type, () => $('drop').classList.add('over'));
for (const type of ['dragleave', 'drop']) $('drop').addEventListener(type, () => $('drop').classList.remove('over'));

$('code').value = store.get('code') || '';
const saved = store.get('resume');
if (saved) {
  try {
    const { name, data } = JSON.parse(saved);
    await loadResume(name, Uint8Array.from(atob(data), c => c.charCodeAt(0)).buffer);
    $('remember').checked = true;
  } catch { store.drop('resume'); }
}
