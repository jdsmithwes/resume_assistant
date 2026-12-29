// Reads the candidate's private evidence file in the browser. Only facts marked "ok" can leave this file for a prompt.
// Anything marked do_not_use, anything with an unknown status, and the gap section stay here.

// ---- A small YAML reader: maps, lists, [a, b], {a: b}, quotes and comments. Every value stays text. ----
const problem = (line, says) => Object.assign(new Error('evidence file'), { line: line + 1, says });

function withoutComment(text) {
  let quote = '', before = '';
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quote) { if (c === quote && text[i - 1] !== '\\') quote = ''; }
    else if ((c === '"' || c === "'") && (!before || ':,[{-'.includes(before))) quote = c;
    else if (c === '#' && (i === 0 || /\s/.test(text[i - 1]))) return text.slice(0, i).trimEnd();
    if (/\S/.test(c)) before = c;
  }
  return text.trimEnd();
}
function scalar(text) {
  if (text.startsWith('"')) { try { return JSON.parse(text); } catch { return text.replace(/^"|"$/g, ''); } }
  if (text.startsWith("'")) return text.replace(/^'|'$/g, '').replace(/''/g, "'");
  return text;
}
function flow(text, line) {
  let at = 0;
  const space = () => { while (/\s/.test(text[at] || '')) at++; };
  const word = stops => {
    space();
    const from = at;
    if (text[at] === '"' || text[at] === "'") {
      const quote = text[at++];
      while (at < text.length && !(text[at] === quote && text[at - 1] !== '\\')) at++;
      at++;
    } else while (at < text.length && !stops.includes(text[at])) at++;
    return scalar(text.slice(from, at).trim());
  };
  const value = () => {
    space();
    if (text[at] !== '[' && text[at] !== '{') return word(',]}');
    const map = text[at++] === '{', close = map ? '}' : ']', out = map ? {} : [];
    for (space(); text[at] !== close; space()) {
      if (at >= text.length) throw problem(line, `is missing a “${close}”`);
      if (map) {
        const key = word(':,}');
        if (text[at] !== ':') throw problem(line, 'has a part without a “:”');
        at++;
        out[key] = value();
      } else out.push(value());
      space();
      if (text[at] === ',') at++;
    }
    at++;
    return out;
  };
  return value();
}

export function parseYaml(source) {
  const rows = source.replace(/^\uFEFF/, '').split(/\r?\n/).map((raw, line) => {
    if (/^\s*\t/.test(raw)) throw problem(line, 'starts with a tab; use spaces');
    const text = withoutComment(raw);
    return { line, indent: text.search(/\S/), text: text.trim() };
  }).filter(r => r.text && r.text !== '---');
  let at = 0;
  const PAIR = /^("[^"]*"|'[^']*'|[^\s"'[{][^:]*?)\s*:(?:\s+(.*))?$/;

  const inline = (text, row) => {
    if (/^[|>][+-]?$/.test(text)) throw problem(row.line, 'uses “|” or “>”; put the text on one line');
    if (/^[[{]/.test(text)) return flow(text, row.line);
    // A long value may run on over deeper-indented lines.
    while (rows[at]?.indent > row.indent && !/^["']/.test(text)) text += ' ' + rows[at++].text;
    return scalar(text);
  };
  function block(indent) {
    const list = /^-(\s|$)/.test(rows[at].text), out = list ? [] : Object.create(null);
    while (at < rows.length && rows[at].indent === indent && /^-(\s|$)/.test(rows[at].text) === list) {
      const row = rows[at];
      if (list) {
        const rest = row.text.slice(1).trim();
        if (!rest) { at++; out.push(rows[at]?.indent > indent ? block(rows[at].indent) : ''); }
        else if (!/^[[{"']/.test(rest) && PAIR.test(rest)) {
          rows[at] = { line: row.line, indent: indent + row.text.length - rest.length, text: rest };
          out.push(block(rows[at].indent));
        } else { at++; out.push(inline(rest, row)); }
      } else {
        const pair = row.text.match(PAIR);
        if (!pair) throw problem(row.line, 'needs the form “name: value”');
        at++;
        const key = scalar(pair[1]);
        if (key in out) throw problem(row.line, `repeats “${key}”`);
        if (pair[2]) out[key] = inline(pair[2], row);
        else {
          const next = rows[at];
          out[key] = next && (next.indent > indent || (next.indent === indent && /^-(\s|$)/.test(next.text))) ? block(next.indent) : '';
        }
      }
    }
    if (at < rows.length && rows[at].indent > indent) throw problem(rows[at].line, 'is indented more than expected');
    return out;
  }
  if (!rows.length) return {};
  const out = block(rows[0].indent);
  if (at < rows.length) throw problem(rows[at].line, 'does not line up with the lines above it');
  return out;
}

// ---- What the tool may do with each fact ----
const asList = v => (Array.isArray(v) ? v : []);
const words = text => new Set((String(text).toLowerCase().match(/[a-z0-9]{3,}/g) || []).filter(w => w.length > 4 || /\d/.test(w)).map(w => w.replace(/s$/, '')));

export function readEvidence(source) {
  const file = parseYaml(source);
  const facts = [], toConfirm = [], held = [];
  const take = (owner, kind, label, list) => {
    for (const f of asList(list)) {
      const item = { owner, kind, label, fact: String(f.fact || '').trim(), note: String(f.note || '').trim() };
      if (!item.fact) continue;
      const status = String(f.status || 'confirm').trim();
      // A status that is misspelled must never let a private fact through.
      (status === 'ok' ? facts : status === 'confirm' ? toConfirm : held).push(item);
    }
  };
  for (const j of asList(file.jobs)) take(String(j.employer || ''), 'job', '', j.facts);
  for (const p of asList(file.projects)) take(String(p.name || ''), 'project', String(p.label || 'personal project'), p.facts);
  if (!facts.length && !toConfirm.length && !held.length) throw problem(0, 'was read, but no facts were found under “jobs” or “projects”');
  const questions = asList(file.questions_worth_asking).map(String);
  for (const j of asList(file.jobs)) {
    if (j.date_conflict) questions.push(`${j.employer}: ${j.date_conflict}. Which dates are right?`);
    if (j.title_conflict) questions.push(`${j.employer}: ${j.title_conflict}. Which title is right?`);
  }
  return {
    source, facts, toConfirm, held, questions,
    neverClaim: asList(file.never_claim).map(String),
    preferences: asList(file.preferences).map(String),
    angles: Object.entries(file.angles || {}).map(([k, v]) => `${k.replace(/_/g, ' ')}: ${v}`),
    gapLabel: String(file.gap?.label || '').trim(),
  };
}

// True when a resume line seems to describe something marked do_not_use: it shares a word found in no other fact, and one more.
export function isHeld(evidence, text) {
  if (!evidence || !text) return false;
  const shared = new Set([...evidence.facts, ...evidence.toConfirm].flatMap(f => [...words(f.fact)]));
  const line = words(text);
  return evidence.held.some(h => {
    const both = [...words(h.fact)].filter(w => line.has(w));
    return both.length > 1 && both.some(w => !shared.has(w));
  });
}

const WORK_HEADING = /^((professional|work|relevant|career|employment)\s+)?(experience|history|employment|projects):?$/i;

// Which bullets belong to each employer or project, so a fact can never move to another one.
export function factsForPrompt(evidence, paragraphs) {
  const name = owner => owner.replace(/\(.*?\)/g, '').trim().toLowerCase();
  const owners = [...new Set(evidence.facts.map(f => f.owner))];
  const ids = new Map(owners.map(o => [o, []]));
  let block = [], afterBullet = false;
  for (const p of paragraphs) {
    if (!p.bullet) {
      if (afterBullet) block = [];
      afterBullet = false;
      // A summary may name several employers. Only the short heading lines above the bullets say whose they are.
      if (p.summary || p.text.length > 150) continue;
      if (WORK_HEADING.test(p.text.trim())) block = [];
      const text = p.text.toLowerCase();
      for (const o of owners) if (name(o) && text.includes(name(o)) && !block.includes(o)) block.push(o);
      continue;
    }
    afterBullet = true;
    // A heading that names two owners is unclear, so its bullets get neither.
    if (block.length === 1) ids.get(block[0]).push(p.id);
  }
  return evidence.facts.map(f => ({ owner: f.owner, kind: f.label || f.kind, ids: ids.get(f.owner), fact: f.fact, note: f.note }));
}

// Facts to confirm and saved questions that matter most for this job. These stay in the browser until answered.
export function evidenceQuestions(evidence, jobDescription, keywords) {
  const job = words(jobDescription), terms = keywords.map(k => k.term.toLowerCase());
  const rank = text => 3 * terms.filter(t => text.toLowerCase().includes(t)).length + [...words(text)].filter(w => job.has(w)).length;
  const top = (list, text, max) => list.map(x => [rank(text(x)), x]).filter(([n]) => n > 0).sort((a, b) => b[0] - a[0]).slice(0, max).map(([, x]) => x);
  return [
    ...top(evidence.toConfirm, f => f.fact, 4).map(f => ({ id: null, local: true, confirm: f, question: `${f.owner}: is this accurate? “${f.fact}”`, hint: f.note })),
    ...top(evidence.questions, q => q, 2).map(q => ({ id: null, local: true, question: q })),
  ];
}

// Records a confirmed fact in the file's own text, leaving comments and everything else as they were.
export function confirmFact(source, fact, answer) {
  const said = answer.trim();
  if (/^no\b/i.test(said)) return source;
  const asWritten = said === fact || /^(yes|true|correct|accurate)\W*$/i.test(said);
  const rows = source.split('\n');
  const start = rows.findIndex(r => { const m = r.match(/^\s*- fact:\s+(.*)$/); return m && scalar(withoutComment(m[1])) === fact; });
  if (start < 0) return source;
  const indent = rows[start].search(/\S/);
  for (let i = start + 1; i < rows.length && (!rows[i].trim() || rows[i].search(/\S/) > indent); i++) {
    if (!/^\s*status:\s*confirm\b/.test(rows[i])) continue;
    rows[i] = rows[i].replace(/status:\s*confirm\b/, 'status: ok');
    if (!asWritten) rows[start] = rows[start].replace(/(- fact:\s+).*$/, (_, key) => key + JSON.stringify(said.replace(/\s+/g, ' ')));
    return rows.join('\n');
  }
  return source;
}

// The candidate's own gap wording is personal, so prompts see a neutral one.
export function hideGapLabel(evidence, value) {
  if (!evidence?.gapLabel) return value;
  const label = new RegExp(evidence.gapLabel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&').replace(/\s+/g, '\\s+'), 'gi');
  const walk = v => (typeof v === 'string' ? v.replace(label, 'Career Break') : Array.isArray(v) ? v.map(walk)
    : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, walk(x)])) : v);
  return walk(value);
}
