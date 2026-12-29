// Checks that read the whole resume. They only warn; nothing here changes any text.
// A paragraph is { id, text, bullet, summary }. A line break inside a bullet means separate bullets.

export const MAX_CHARS = 115; // about one line of 10 pt text on a letter page with half-inch margins

// ---- Jobs and dates ----
const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
const POINT = String.raw`(?:(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+|(\d{1,2})\/)?((?:19|20)\d{2}))`;
const RANGE = new RegExp(String.raw`\b${POINT}\s*(?:-|–|—|to|until)\s*(?:${POINT}|(present|current|now|today|ongoing))\b`, 'i');
const OTHER_SECTION = /^(education|certifications?|licen[sc]es?|volunteer(ing)?( experience| work)?|(personal |selected |side )?projects|training|courses|awards|publications)(\s*(&|and|,|\/)\s*[a-z ]+)*:?$/i;
const JOB_SECTION = /\b(experience|employment|work history|career history)\b/i;

// A year without a month counts from its last or to its first month, so the total is never too high.
function month(name, number, year, missing) {
  const m = name ? MONTHS.indexOf(name.toLowerCase()) + 1 : Number(number) || missing;
  return `${year}-${String(m).padStart(2, '0')}`;
}

export function findJobs(paragraphs, today = new Date()) {
  const thisMonth = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}`;
  const jobs = [];
  let job = null, counted = true;
  for (const p of paragraphs) {
    const text = p.text.trim();
    if (p.bullet) { job?.bullets.push(p); continue; }
    const range = text.length < 200 && text.match(RANGE);
    if (range) {
      const [, m1, n1, y1, m2, n2, y2, now] = range;
      job = { start: month(m1, n1, y1, 12), end: now ? thisMonth : month(m2, n2, y2, 1), current: !!now, bullets: [] };
      if (counted) jobs.push(job);
    } else if (text.length < 60 && OTHER_SECTION.test(text)) {
      job = null; counted = false;
    } else if (text.length < 60 && JOB_SECTION.test(text)) {
      job = null; counted = true;
    }
  }
  return jobs;
}

// Full years worked. Overlapping jobs count once and gaps do not count.
export function yearsWorked(jobs) {
  const count = s => { const [y, m] = s.split('-').map(Number); return y * 12 + m - 1; };
  const months = new Set();
  for (const j of jobs) for (let m = count(j.start); m <= count(j.end); m++) months.add(m);
  return Math.floor(months.size / 12);
}
export const yearsExperience = (paragraphs, today) => yearsWorked(findJobs(paragraphs, today)) || null;

// ---- Verb style in the current job: "Lead planning" (base) or "Leads planning" (third_person) ----
const SUMMARY_VERBS = /\b(leads|sets|manages|builds|runs|drives|owns|coordinates|turns|writes|designs|creates|oversees|guides|translates|delivers|develops|directs)\b/i;
const PAST = new Set(['led', 'built', 'ran', 'wrote', 'won', 'made', 'held', 'took', 'gave', 'grew', 'kept', 'brought',
  'taught', 'sold', 'spoke', 'drove', 'oversaw', 'found', 'began', 'chose', 'met', 'saw', 'rebuilt', 'spent', 'sent']);
const EITHER = new Set(['cut', 'set', 'put', 'reset', 'split']);
function verbForm(line) {
  const word = (line.trim().match(/^[A-Za-z]+/) || [''])[0].toLowerCase();
  if (!word || EITHER.has(word) || word.endsWith('ly') || word.endsWith('ing')) return null;
  if (PAST.has(word) || word.endsWith('ed')) return 'past';
  return /[^s]s$/.test(word) ? 'third_person' : 'base';
}
const lines = p => p.text.split('\n').filter(l => l.trim());
const currentLines = paragraphs => findJobs(paragraphs).filter(j => j.current)
  .flatMap(j => j.bullets.flatMap(p => lines(p).map(line => ({ id: p.id, line }))));

export function findVerbStyle(paragraphs) {
  if (paragraphs.some(p => p.summary && SUMMARY_VERBS.test(p.text))) return 'third_person';
  const forms = currentLines(paragraphs).map(x => verbForm(x.line));
  const count = form => forms.filter(f => f === form).length;
  return count('third_person') > count('base') ? 'third_person' : 'base';
}

// ---- Careless punctuation and repeated items, in any line including skills ----
export function lint(text) {
  const found = [];
  if (/,\s*,/.test(text)) found.push('double comma');
  if (/[,;]\s*$/.test(text)) found.push('ends with a comma or semicolon');
  if (/[,;)][A-Za-z]/.test(text)) found.push('missing space after punctuation');
  if (/\s[,;.](\s|$)/.test(text)) found.push('space before punctuation');
  const list = text.replace(/^[^:]{1,40}:/, '');
  if (list !== text) {
    const items = list.split(/[,()]/).map(s => s.trim().toLowerCase()).filter(Boolean);
    const twice = [...new Set(items.filter((x, i) => items.indexOf(x) !== i))];
    if (twice.length) found.push('listed twice: ' + twice.join(', '));
  }
  return found;
}

// The longest run of six or more words that two entries share, reported once per pair.
function repeatedPhrases(paragraphs) {
  const RUN = 6, found = [];
  const words = paragraphs.map(p => p.text.toLowerCase().match(/[a-z0-9%$'’-]+/g) || []);
  const seen = new Map(); // run -> [entry, position] of its first use
  const pairs = new Set();
  words.forEach((list, i) => {
    for (let at = 0; at + RUN <= list.length; at++) {
      const run = list.slice(at, at + RUN).join(' ');
      if (!seen.has(run)) { seen.set(run, [i, at]); continue; }
      const [other, from] = seen.get(run);
      if (other === i || pairs.has(`${other} ${i}`)) continue;
      pairs.add(`${other} ${i}`);
      let length = RUN;
      while (at + length < list.length && words[other][from + length] === list[at + length]) length++;
      found.push({ id: paragraphs[i].id, text: `Repeats “${list.slice(at, at + length).join(' ')}” from another entry` });
    }
  });
  return found;
}

// Everything worth a second look, as { id, text }.
export function reviewResume(paragraphs, verbStyle) {
  const found = [];
  for (const p of paragraphs) {
    for (const line of lines(p)) for (const problem of lint(line)) found.push({ id: p.id, text: problem[0].toUpperCase() + problem.slice(1) });
  }
  const bullets = paragraphs.filter(p => p.bullet).flatMap(p => lines(p).map(line => ({ id: p.id, stop: /\.\s*$/.test(line) })));
  const stops = bullets.filter(b => b.stop), open = bullets.filter(b => !b.stop);
  if (stops.length && open.length) {
    const [fewer, says] = stops.length <= open.length ? [stops, 'Ends with a period, but most bullets do not'] : [open, 'Has no period at the end, but most bullets do'];
    for (const id of new Set(fewer.map(b => b.id))) found.push({ id, text: says });
  }
  const other = verbStyle === 'third_person' ? 'base' : 'third_person';
  const example = verbStyle === 'third_person' ? '“Leads”' : '“Lead”';
  for (const id of new Set(currentLines(paragraphs).filter(x => verbForm(x.line) === other).map(x => x.id))) {
    found.push({ id, text: `Opening verb does not match the ${example} style of your current job` });
  }
  return [...found, ...repeatedPhrases(paragraphs)];
}
