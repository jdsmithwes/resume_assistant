import { API } from './config.js';
import { openDocx } from './docx.js';
import { confirmFact, evidenceQuestions, factsForPrompt, hideGapLabel, isHeld, readEvidence } from './evidence.js';
import { MAX_CHARS, findVerbStyle, reviewResume, yearsExperience } from './checks.js';

const $ = id => document.getElementById(id);
const WEIGHTS = { required: 3, preferred: 2, nice_to_have: 1 };
const MAX_FILE = 3 * 1024 * 1024;

// The candidate's private evidence notes, read from their computer. See evidence.js for what may leave the browser.
let evidence = null;
let resume = null; // { name, buffer, paragraphs, save }
// { jobDescription, job, recruiter, before, lastRound, round, bullets, questions, answered, gapsAsked }
// Each bullet: { id, original (from the file), current (wording chosen before this suggestion, if any),
//   rewritten, own (typed by the candidate in the working resume), pick: 'original' | 'current' | 'new' | 'own',
//   round, declined, manual (no suggestion, only the candidate's edit), ... }
let result = null;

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
const oneLine = text => text.trim().replace(/\s+/g, ' ');
// Inside a bullet, a line break means a separate bullet. The page shows the extra ones with their own bullet mark.
const tidy = text => text.split('\n').map(l => oneLine(l.replace(/^\s*(?:[•▪●]\s*|[-–]\s+)/, ''))).filter(Boolean).join('\n');
const shown = text => text.replace(/\n/g, '\n• ');
const newText = b => (b.summary ? oneLine(b.rewritten) : tidy(b.rewritten));
const chosenText = b => (b.pick === 'own' && b.own) || (b.pick === 'new' && newText(b)) || (b.pick !== 'original' && b.current) || b.original;
const chosenChanges = () => new Map((result?.bullets || [])
  .filter(b => chosenText(b) !== b.original).map(b => [b.id, chosenText(b)]));

// The resume as it stands now, plus what later rounds need to stay truthful and avoid repeating themselves.
const declinedWording = b => [...(b.declined || []), ...(b.pick !== 'new' && !(b.pick === 'own' && b.pickBefore === 'new') && b.rewritten.trim() ? [newText(b)] : [])];
// What the candidate typed themselves counts as their own account, so later rounds treat it as fact.
const ownWording = b => (b.pick === 'own' ? b.own : b.pick === 'new' && b.edited ? newText(b) : b.pick === 'original' ? '' : b.source) || '';
function currentParagraphs() {
  if (!result) return forPrompt(resume.paragraphs);
  const changes = chosenChanges();
  const byId = new Map(result.bullets.map(b => [b.id, b]));
  return forPrompt(resume.paragraphs.map(p => {
    const b = byId.get(p.id);
    return b ? { ...p, text: changes.get(p.id) ?? p.text, original: ownWording(b) || p.text, declined: declinedWording(b) } : p;
  }));
}
// Lines that seem to describe something marked do_not_use never go to a prompt. They stay in the resume, unchanged.
const forPrompt = list => list.filter(p => !isHeld(evidence, p.text)).map(p => ({
  ...p,
  ...(p.original && { original: isHeld(evidence, p.original) ? undefined : p.original }),
  ...(p.declined && { declined: p.declined.filter(d => !isHeld(evidence, d)) }),
}));
// ---- What both prompts are told besides the resume ----
const liveResume = () => { const c = chosenChanges(); return resume.paragraphs.map(p => ({ ...p, text: c.get(p.id) ?? p.text })); };
const verbStyle = () => ($('verbStyle').value === 'auto' ? findVerbStyle(resume.paragraphs) : $('verbStyle').value);
const decisions = () => $('decisions').value.split('\n').map(oneLine).filter(Boolean);
const evidenceSettings = () => (evidence ? {
  evidence: factsForPrompt(evidence, resume.paragraphs), neverClaim: evidence.neverClaim, preferences: evidence.preferences, angles: evidence.angles,
} : {});
const writerSettings = () => ({
  ...evidenceSettings(),
  verbStyle: verbStyle(), maxChars: MAX_CHARS, yearsExperience: yearsExperience(resume.paragraphs), decisions: decisions(),
});

// Adds suggestions on top of the wording in use, so nothing already chosen is lost.
function addSuggestions(bullets) {
  const changes = chosenChanges();
  const originals = new Map(resume.paragraphs.map(p => [p.id, p.text]));
  const merged = new Map(result.bullets.map(b => [b.id, b]));
  for (const b of bullets) {
    const old = merged.get(b.id);
    const current = changes.get(b.id) || '';
    // Anything the checks flagged starts switched off, so it is only used on purpose.
    const pick = !needsCheck(b) ? 'new' : current ? 'current' : 'original';
    merged.set(b.id, { ...b, original: originals.get(b.id), current, pick, round: result.round,
      declined: old ? declinedWording(old) : [], source: old ? ownWording(old) : '' });
  }
  result.bullets = [...merged.values()].sort((a, b) => a.id - b.id);
}
const openGaps = gaps => gaps.filter(g => !result.gapsAsked.has(g.keyword.toLowerCase())).map(g => {
  result.gapsAsked.add(g.keyword.toLowerCase());
  return { id: null, question: g.question };
});
const typedAnswers = () => result.questions.filter(q => q.area.value.trim())
  .map(q => ({ id: q.id, question: q.question, answer: q.area.value.trim() }));

// ---- Remembering the resume and access code in this browser only ----
const store = {
  get(key) { try { return localStorage.getItem(key); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(key, value); return true; } catch { return false; } },
  drop(key) { try { localStorage.removeItem(key); } catch { /* storage is blocked, nothing saved */ } },
};
function saveResume() {
  const keep = $('remember').checked;
  if (evidence && keep) store.set('evidence', evidence.source); else store.drop('evidence');
  if (!resume || !keep) return store.drop('resume');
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
function setEvidence(source) {
  evidence = readEvidence(source);
  const { facts, toConfirm, held } = evidence;
  $('evidenceNote').textContent = `${facts.length} ${facts.length === 1 ? 'fact' : 'facts'} ready to use, ${toConfirm.length} to confirm with you, ${held.length} held back. Facts marked do_not_use and your gap details are never sent.`;
}
async function takeEvidence(file) {
  if (!file) return;
  $('error').textContent = '';
  try {
    setEvidence(await file.text());
    saveResume();
  } catch (e) {
    evidence = null;
    store.drop('evidence');
    $('evidenceFile').value = $('evidenceNote').textContent = '';
    $('error').textContent = e.says ? `Your evidence file was not loaded. Line ${e.line} ${e.says}.` : 'Your evidence file could not be read.';
  }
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
      body: JSON.stringify(hideGapLabel(evidence, body)),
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
    result = null;
    const paragraphs = currentParagraphs();
    const [job, recruiter] = await Promise.all([
      call('analyze', { jobDescription }),
      call('recruiter', { jobDescription, paragraphs, ...evidenceSettings() }),
    ]);
    store.set('code', $('code').value.trim());
    $('status').textContent = 'Step 2 of 2: rewriting for the recruiter and the software. This can take a minute or so…';
    const rewrite = await call('rewrite', { jobDescription, keywords: job.keywords, paragraphs, recruiter, ...writerSettings() });
    result = null;
    const before = score(resumeText(), job.keywords);
    result = {
      jobDescription, job, recruiter, before, lastRound: null, round: 1,
      bullets: [], questions: [], answered: [], gapsAsked: new Set(),
    };
    addSuggestions(rewrite.bullets);
    result.questions = [...recruiter.questions, ...openGaps(rewrite.gaps),
      ...(evidence ? evidenceQuestions(evidence, jobDescription, job.keywords) : [])];
    showReview();
  } catch (e) {
    $('error').textContent = e.message;
  } finally {
    $('go').disabled = false;
    $('status').textContent = '';
  }
});

// ---- Review screen ----
const needsCheck = b => b.newNumbers.length > 0 || b.newTools.length > 0 || b.raisedOwnership?.length > 0;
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
  const area = el('textarea', { value: shown(b.rewritten), rows: 1 });
  area.setAttribute('aria-label', 'New wording, editable');
  const options = [];
  const mine = el('p', { className: 'old' });
  const sync = () => {
    mine.textContent = shown(b.own || '');
    for (const o of options) {
      if (o.pick === 'own') o.box.hidden = !b.own;
      o.radio.checked = b.pick === o.pick;
      o.box.classList.toggle('off', b.pick !== o.pick);
    }
  };
  const choose = pick => { b.pick = pick; sync(); updateScore(); };
  const option = (pick, label, content) => {
    const radio = el('input', { type: 'radio', name, id: `${name}-${pick}` });
    radio.addEventListener('change', () => choose(pick));
    const box = el('div', {}, el('label', {}, radio, label), content);
    options.push({ pick, radio, box });
    return box;
  };
  const oldText = text => el('p', { className: 'old' }, ...markRemoved(shown(text), b.rewritten));
  area.addEventListener('input', () => { b.rewritten = area.value; b.edited = true; fit(area); choose('new'); });
  if (b.summary) card.append(el('p', { className: 'tag' }, 'Professional summary'));
  card.append(el('div', { className: 'pair' },
    el('div', {},
      ...(b.current ? [option('current', 'Keep current wording', oldText(b.current))] : []),
      option('own', 'Use my own wording', mine),
      option('original', b.current ? 'Go back to the original' : 'Keep original', oldText(b.original))),
    option('new', b.round < result.round ? `Use round ${b.round} wording` : 'Use new wording', area)));
  const fresh = b.newKeywords.length ? ` New wording for your resume: ${b.newKeywords.join(', ')}.` : '';
  card.append(el('p', { className: 'note' }, b.reason + fresh));
  const flags = [];
  if (b.newNumbers.length) flags.push(`a number not in your resume entry (${b.newNumbers.join(', ')})`);
  if (b.newTools.length) flags.push(`a tool or certification not in your resume entry (${b.newTools.join(', ')})`);
  if (b.raisedOwnership?.length) flags.push(`a bigger role than you described (“${b.raisedOwnership.join('”, “')}”)`);
  if (flags.length) card.append(el('p', { className: 'flag' }, `Check this one: it adds ${flags.join(' and ')}. Use it only if it is true.`));
  if (b.droppedFacts?.length) card.append(el('p', { className: 'flag mild' }, `Leaves out: ${b.droppedFacts.join('; ')}.`));
  sync();
  b.sync = sync;
  b.fit = () => fit(area);
  return card;
}

function updateScore() {
  const { job, before, lastRound, bullets } = result;
  const now = score(resumeText(), job.keywords);
  $('before').textContent = `${before.percent}%`;
  $('after').textContent = `${now.percent}%`;
  $('lastFigure').hidden = lastRound === null;
  $('last').textContent = `${lastRound}%`;
  const suggested = bullets.filter(b => !b.manual), own = bullets.filter(b => b.pick === 'own').length;
  $('count').textContent = `${suggested.filter(b => b.pick !== 'own' && chosenText(b) !== b.original).length} of ${suggested.length} rewrites in use`
    + (own ? `, plus ${own} of your own` : '');
  refreshDocument();
  showFixes();
  $('keywords').replaceChildren(...job.keywords.map((k, i) => {
    const state = !now.found[i] ? 'missing' : before.found[i] ? 'had' : 'added';
    const label = { missing: k.importance === 'required' ? 'Missing, must-have' : 'Missing', had: 'Already there', added: 'Added' }[state];
    return el('li', { className: state }, k.term, el('span', {}, label));
  }));
}

function showBullets() {
  const { bullets, round } = result;
  const cards = bullets.filter(b => !b.manual);
  const fresh = cards.filter(b => b.round === round), earlier = cards.filter(b => b.round < round);
  $('bullets').replaceChildren(
    ...(fresh.length ? fresh.map(bulletCard) : [el('p', {}, round === 1
      ? 'Your resume already fits this job well, so no rewrites are suggested.'
      : 'No new rewrites this round. The wording you have is as strong as the facts allow, so new details from you are what would help now.')]),
    ...(earlier.length ? [el('h3', { className: 'group' }, 'From earlier rounds'), ...earlier.map(bulletCard)] : []));
  updateScore();
  cards.forEach(b => b.fit());
}

// ---- Working resume: every line as it stands, open to the candidate's own edits ----
let lines = []; // [{ p, area, row, undo }]
function setOwn(p, value) {
  const text = p.bullet ? tidy(value) : oneLine(value);
  let b = result.bullets.find(x => x.id === p.id);
  if (!b) {
    if (!text || text === p.text) return;
    b = { id: p.id, original: p.text, current: '', rewritten: '', pick: 'original', manual: true, round: result.round };
    result.bullets.push(b);
  }
  if (b.pick !== 'own') b.pickBefore = b.pick;
  b.own = text;
  b.pick = text ? 'own' : b.pickBefore;
  if (b.pick === 'own' && b.manual && text === p.text) { b.own = ''; b.pick = 'original'; }
  b.sync?.();
}
function showDocument() {
  lines = [];
  $('document').replaceChildren(...resume.paragraphs.map(p => {
    if (!p.editable) return el('p', { className: 'line fixed', title: 'Change this line in Word' }, p.text.replace(/\t+/g, '   '));
    const area = el('textarea', { rows: 1 });
    area.setAttribute('aria-label', `Edit: ${p.text.slice(0, 60)}`);
    const undo = el('button', { type: 'button', className: 'quiet', hidden: true }, 'Undo my edit');
    const row = el('div', { className: p.bullet ? 'line bullet' : 'line' }, area, undo);
    area.addEventListener('input', () => { setOwn(p, area.value); fit(area); updateScore(); });
    // Leaving a line empty brings back the wording it had.
    area.addEventListener('blur', () => { area.value = shown(lineText(p)); fit(area); });
    undo.addEventListener('click', () => { setOwn(p, ''); updateScore(); area.focus(); });
    lines.push({ p, area, row, undo });
    return row;
  }));
  refreshDocument();
}
// Punctuation, repeats and mixed styles anywhere in the resume, checked again after every change.
function showFixes() {
  const style = verbStyle();
  const held = liveResume().filter(p => isHeld(evidence, p.text))
    .map(p => ({ id: p.id, text: 'Seems to describe something you marked do_not_use. It was not sent for rewriting, but it is still in your resume' }));
  const found = [...held, ...reviewResume(liveResume(), style)];
  $('styleAuto').textContent = `Match my resume (${findVerbStyle(resume.paragraphs) === 'third_person' ? '“Leads”' : '“Lead”'})`;
  $('fixes').hidden = !found.length;
  $('fixLink').textContent = found.length ? `${found.length} ${found.length === 1 ? 'thing' : 'things'} to tidy, or edit any line` : 'Edit any line yourself';
  $('fixList').replaceChildren(...found.map(f => {
    const line = lines.find(l => l.p.id === f.id);
    const start = liveResume().find(p => p.id === f.id).text.slice(0, 60);
    const go = line ? el('button', { type: 'button', className: 'link' }, 'Edit this line') : el('span', { className: 'small' }, 'Change this one in Word');
    if (line) go.addEventListener('click', () => { line.area.focus(); line.area.scrollIntoView({ block: 'center' }); });
    return el('li', {}, `${f.text}: `, el('q', {}, start), ' ', go);
  }));
}
const lineText = p => chosenChanges().get(p.id) ?? p.text;
function refreshDocument() {
  const changes = chosenChanges();
  const own = new Set(result.bullets.filter(b => b.pick === 'own').map(b => b.id));
  for (const { p, area, row, undo } of lines) {
    const text = shown(changes.get(p.id) ?? p.text);
    if (document.activeElement !== area && area.value !== text) { area.value = text; fit(area); }
    row.classList.toggle('changed', changes.has(p.id));
    undo.hidden = !own.has(p.id);
  }
}
const fitAll = () => {
  result?.bullets.forEach(b => b.fit?.());
  lines.forEach(l => fit(l.area));
};
function showQuestions() {
  $('answers').hidden = !result.questions.length;
  $('questions').replaceChildren(...result.questions.map((q, i) => {
    q.area = el('textarea', { id: `answer-${i}`, rows: 1, maxLength: 1500, value: q.area?.value || '' });
    const box = el('div', {}, el('label', { htmlFor: `answer-${i}` }, q.question));
    if (q.confirm) {
      if (q.hint) box.append(el('p', { className: 'small' }, `Your note: ${q.hint}`));
      const yes = el('button', { type: 'button', className: 'link' }, 'Yes, as written');
      yes.addEventListener('click', () => { q.area.value = q.confirm.fact; fit(q.area); });
      box.append(q.area, yes);
    } else box.append(q.area);
    return box;
  }));
}

// Adds a concern to the list of settled points, which the candidate can edit.
function settleButton(concern) {
  const button = el('button', { type: 'button', className: 'link' }, 'Don’t raise again');
  button.addEventListener('click', () => {
    $('decisions').value = [...decisions(), `Settled: ${concern.issue}`].join('\n');
    fit($('decisions'));
    button.replaceWith(el('span', { className: 'small' }, 'Added to your decisions below'));
  });
  return button;
}

function showReview() {
  const { job, recruiter, round, bullets } = result;
  $('jobTitle').textContent = [job.job_title, job.company].filter(Boolean).join(', ');
  $('jobSummary').textContent = job.summary;
  $('impression').textContent = recruiter.first_impression;
  $('angle').textContent = recruiter.angle;
  $('strengths').replaceChildren(...recruiter.strengths.map(s => el('li', {}, s)));
  $('concerns').replaceChildren(...(recruiter.concerns.length ? recruiter.concerns.flatMap(c => [el('dt', {}, c.issue), el('dd', {}, c.fix, ' ', settleButton(c))])
    : [el('dd', {}, 'Nothing serious for this job.')]));
  for (const id of ['improveStatus', 'improveError', 'againStatus', 'againError', 'saveError']) $(id).textContent = '';
  const count = bullets.filter(b => !b.manual && b.round === round).length;
  $('roundNote').textContent = round === 1 ? '' : `Round ${round}: ${count || 'no'} new ${count === 1 ? 'suggestion' : 'suggestions'}. Your earlier choices are carried over.`;
  $('recruiterTitle').textContent = round === 1 ? 'What a senior recruiter sees' : 'What a senior recruiter sees now';
  showQuestions();
  $('start').hidden = true;
  $('review').hidden = $('restart').hidden = false;
  showDocument();
  showBullets();
  fitAll();
  scrollTo(0, 0);
  $('jobTitle').focus();
}

// Answers are worked into the wording currently chosen, so edits and choices are kept.
$('answers').addEventListener('submit', async event => {
  event.preventDefault();
  const current = result;
  const answered = current.questions.filter(q => q.area.value.trim());
  const answers = typedAnswers();
  $('improveStatus').textContent = $('improveError').textContent = '';
  if (!answered.length) { $('improveError').textContent = 'Answer at least one question first.'; return; }
  setBusy(true);
  $('improveStatus').textContent = 'Working your answers in…';
  try {
    const { bullets } = await call('rewrite', {
      jobDescription: current.jobDescription, keywords: current.job.keywords, recruiter: current.recruiter,
      paragraphs: currentParagraphs(), answers, earlierAnswers: current.answered, ...writerSettings(),
    });
    if (result !== current) return; // they started another job meanwhile
    addSuggestions(bullets);
    if (bullets.length) {
      current.answered.push(...answers);
      rememberConfirmed(answered);
      current.questions = current.questions.filter(q => !answered.includes(q));
    }
    showQuestions();
    showBullets();
    $('answers').hidden = false;
    $('improveStatus').textContent = bullets.length
      ? `${bullets.length} ${bullets.length === 1 ? 'entry' : 'entries'} improved with your answers.`
      : 'Those answers did not lead to a change. Try adding which job it was and what the result was.';
  } catch (e) {
    $('improveStatus').textContent = '';
    $('improveError').textContent = e.message;
  } finally {
    setBusy(false);
  }
});

// A confirmed fact becomes "ok" in the evidence notes, so it is not asked again. The file itself changes only if saved.
function rememberConfirmed(questions) {
  if (!evidence) return;
  let { source } = evidence;
  for (const q of questions) if (q.confirm) source = confirmFact(source, q.confirm.fact, q.area.value);
  if (source === evidence.source) return;
  setEvidence(source);
  saveResume();
  $('saveEvidence').hidden = false;
}
$('saveEvidence').addEventListener('click', () => {
  const link = el('a', { href: URL.createObjectURL(new Blob([evidence.source], { type: 'text/yaml' })), download: 'candidate-evidence.yaml' });
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 10000);
});

function setBusy(busy) {
  for (const id of ['answers', 'bullets', 'bar', 'document', 'settled']) $(id).inert = busy;
  for (const id of ['improve', 'again', 'download']) $(id).disabled = busy;
}

// Another round: the resume as it now stands gets a new recruiter review and a new set of rewrites.
// The page only changes once both have worked, so a failed round loses nothing.
$('again').addEventListener('click', async () => {
  const current = result;
  const { jobDescription, job } = current;
  const paragraphs = currentParagraphs();
  const typed = current.questions.filter(q => q.area.value.trim());
  const answered = [...current.answered, ...typedAnswers()];
  const skipped = current.questions.filter(q => !q.area.value.trim());
  $('againError').textContent = '';
  setBusy(true);
  try {
    $('againStatus').textContent = 'Step 1 of 2: the recruiter is reading your improved resume…';
    const recruiter = await call('recruiter', {
      jobDescription, paragraphs, decisions: decisions(),
      previous: { concerns: current.recruiter.concerns, answers: answered, skipped: skipped.filter(q => !q.local).map(q => q.question) },
      ...evidenceSettings(),
    });
    if (result !== current) return; // they started another job meanwhile
    $('againStatus').textContent = 'Step 2 of 2: looking for further improvements…';
    const rewrite = await call('rewrite', {
      jobDescription, keywords: job.keywords, recruiter, paragraphs, earlierAnswers: answered, round: current.round + 1,
      ...writerSettings(),
    });
    if (result !== current) return;
    current.lastRound = score(resumeText(), job.keywords).percent;
    current.round += 1;
    current.recruiter = recruiter;
    current.answered = answered;
    rememberConfirmed(typed);
    addSuggestions(rewrite.bullets);
    current.questions = [...recruiter.questions, ...skipped.filter(q => q.id === null), ...openGaps(rewrite.gaps)];
    showReview();
  } catch (e) {
    if (result === current) $('againError').textContent = e.message;
  } finally {
    $('againStatus').textContent = '';
    setBusy(false);
  }
});

function setAll(pick) {
  for (const b of result.bullets) {
    if (b.pick === 'own' || b.manual) continue; // the candidate's own edits stay
    if (pick === 'new' && needsCheck(b)) continue; // flagged wording is only ever chosen one at a time
    b.pick = pick;
    b.sync();
  }
  updateScore();
}
$('allOn').addEventListener('click', () => setAll('new'));
$('allOff').addEventListener('click', () => setAll('original'));
addEventListener('resize', fitAll);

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
  $('job').value = $('decisions').value = '';
  $('review').hidden = $('restart').hidden = true;
  $('start').hidden = false;
  $('job').focus();
});

// ---- Form setup ----
$('file').addEventListener('change', e => takeFile(e.target.files[0]));
$('evidenceFile').addEventListener('change', e => takeEvidence(e.target.files[0]));
$('remember').addEventListener('change', saveResume);
$('verbStyle').addEventListener('change', () => { if (result) showFixes(); });
for (const type of ['dragenter', 'dragover']) $('drop').addEventListener(type, () => $('drop').classList.add('over'));
for (const type of ['dragleave', 'drop']) $('drop').addEventListener(type, () => $('drop').classList.remove('over'));

$('code').value = store.get('code') || '';
const savedEvidence = store.get('evidence');
if (savedEvidence) {
  try { setEvidence(savedEvidence); $('remember').checked = true; } catch { store.drop('evidence'); }
}
const saved = store.get('resume');
if (saved) {
  try {
    const { name, data } = JSON.parse(saved);
    await loadResume(name, Uint8Array.from(atob(data), c => c.charCodeAt(0)).buffer);
    $('remember').checked = true;
  } catch { store.drop('resume'); }
}
