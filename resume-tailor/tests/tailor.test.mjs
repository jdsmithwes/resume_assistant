// Run with: node --test resume-tailor/tests/*.mjs
// Every person, employer and result here is invented. Never add real resume text or evidence notes.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { findJobs, findVerbStyle, lint, reviewResume, yearsExperience, yearsWorked } from '../site/checks.js';
import { confirmFact, evidenceQuestions, factsForPrompt, hideGapLabel, isHeld, parseYaml, readEvidence } from '../site/evidence.js';

// ---- Runs the code that is in the exported n8n workflow ----
const workflow = JSON.parse(readFileSync(new URL('../n8n/workflow.json', import.meta.url)));
const code = name => workflow.nodes.find(n => n.name === name).parameters.jsCode;
function run(name, input, earlier = {}) {
  const wrap = json => ({ first: () => ({ json }) });
  return new Function('$input', '$', code(name))(wrap(input), n => wrap(earlier[n]))[0].json;
}
const JOB = 'We need a planner who runs operations across several teams. '.repeat(4);
const KEYWORDS = [{ term: 'Snowflake', aliases: [], importance: 'required', kind: 'tool_or_certification' }];
function prepare(body) {
  const received = { body: { jobDescription: JOB, keywords: KEYWORDS, ...body } };
  return run('Read Evidence', run('Check Resume', received), { 'Resume Received': received });
}
function rewrite(original, rewritten, { dropped = [], ...body } = {}) {
  const source = prepare({ paragraphs: [{ id: 1, text: original, bullet: true }], ...body });
  const output = { bullets: [{ id: 1, rewritten: [rewritten], reason: '', dropped_facts: dropped }], gaps: [] };
  return run('Flag Unsupported Claims', { output }, { 'Read Evidence': source }).bullets[0];
}

test('a number word and its digit are the same number', () => {
  const b = rewrite('Planned a seven-project program', 'Planned a 7-project program');
  assert.deepEqual([b.newNumbers, b.droppedFacts], [[], []]);
  assert.deepEqual(rewrite('Planned a program', 'Planned a 7-project program').newNumbers, ['7']);
});
test('a stronger ownership verb is flagged', () => {
  assert.deepEqual(rewrite('Requested shared templates', 'Created shared templates').raisedOwnership, ['Created']);
  assert.deepEqual(rewrite('Helped run audits', 'Led audits').raisedOwnership, ['Led']);
  assert.deepEqual(rewrite('Led audits at 3 sites', 'Led audits').raisedOwnership, []);
  const answers = [{ id: 1, question: 'Who ran them?', answer: 'I led them' }];
  assert.deepEqual(rewrite('Helped run audits', 'Led audits', { answers }).raisedOwnership, []);
  assert.deepEqual(rewrite('Helped run audits', 'Led audits', { answers: [{ ...answers[0], id: 9 }] }).raisedOwnership, ['Led']);
});
test('dropped facts are shown, and a forgotten number is added', () => {
  assert.deepEqual(rewrite('Cut costs 19% at 3 sites', 'Cut costs at 3 sites').droppedFacts, ['19%']);
  assert.deepEqual(rewrite('Cut costs 19%', 'Cut costs', { dropped: ['the 19% saving'] }).droppedFacts, ['the 19% saving']);
});
test('settings reach the prompt, with safe defaults', () => {
  const long = 'x'.repeat(116);
  const a = prepare({ paragraphs: [{ id: 1, text: long, bullet: true }] });
  assert.deepEqual([a.verbStyle, a.maxChars, a.yearsExperience, a.decisionList, a.evidenceText], ['base', 115, 'Not supplied', 'None.', 'None.']);
  assert.match(a.resumeForModel, /\[bullet 1, long\]/);
  const b = prepare({ paragraphs: [{ id: 1, text: 'Ran it', bullet: true }], verbStyle: 'third_person', yearsExperience: 6, decisions: ['Keep my label'] });
  assert.deepEqual([b.verbStyle, b.yearsExperience, b.decisionList], ['third_person', 6, '- Keep my label']);
});
test('years worked out from the dates are not a new number in the summary', () => {
  const source = prepare({ paragraphs: [{ id: 0, text: 'Planner for depots', summary: true }, { id: 1, text: 'Ran it', bullet: true }], yearsExperience: 6 });
  const flag = text => run('Flag Unsupported Claims', { output: { bullets: [{ id: 0, rewritten: [text], reason: '' }] } }, { 'Read Evidence': source }).bullets[0].newNumbers;
  assert.deepEqual([flag('Planner with 6 years of experience'), flag('Planner with 8 years of experience')], [[], ['8']]);
});
test('settled decisions reach the recruiter', () => {
  const out = run('Prepare for Recruiter', { body: { jobDescription: JOB, paragraphs: [{ id: 1, text: 'Ran it', bullet: true }], decisions: ['Gap is fine'] } });
  assert.match(out.previousReview, /<decisions>\n- Gap is fine/);
  assert.match(out.task, /Do not raise them again/);
});

test('punctuation and repeats in a skills line', () => {
  assert.deepEqual(lint('SQL, dbt,, Data Platforms (Snowflake),Modeling,'),
    ['double comma', 'ends with a comma or semicolon', 'missing space after punctuation']);
  assert.deepEqual(lint('Data: SQL, Snowflake, Platforms (Snowflake)'), ['listed twice: snowflake']);
  assert.deepEqual(lint('Data: SQL, dbt, Platforms (Snowflake), 1,400 rows'), []);
});

const RESUME = [
  [0, 'Professional Experience'],
  [1, 'Operations Planner\t03/2022 – Present'], [2, 'Example Freight, Springfield'],
  [3, 'Leads weekly planning for the northern depots', 'b'], [4, 'Manage the shared calendar for every depot', 'b'], [5, 'Built a booking tracker', 'b'],
  [6, 'Coordinator\tJan 2018 - Oct 2020'], [7, 'Sample Clinics (via Agency)'], [8, 'Helped with audits.', 'b'],
  [9, 'Education'], [10, 'B.A., Example College, 2010 - 2014'],
].map(([id, text, b]) => ({ id, text, bullet: !!b, summary: false }));
const TODAY = new Date(2026, 5, 15);

test('jobs, years and verb style come from the resume', () => {
  assert.deepEqual(findJobs(RESUME, TODAY).map(j => [j.start, j.end, j.current]), [['2022-03', '2026-06', true], ['2018-01', '2020-10', false]]);
  assert.equal(yearsExperience(RESUME, TODAY), 7); // 52 + 34 months, education left out
  assert.equal(yearsWorked([{ start: '2020-01', end: '2020-12' }, { start: '2020-06', end: '2021-06' }]), 1);
  assert.equal(yearsExperience([{ id: 1, text: 'No dates here', bullet: false }]), null);
  assert.equal(findVerbStyle([{ id: 0, text: 'Planner who leads depots', summary: true }, ...RESUME]), 'third_person');
  assert.equal(findVerbStyle(RESUME.map(p => (p.id === 3 ? { ...p, text: 'Lead weekly planning' } : p))), 'base');
});
test('whole-resume checks', () => {
  const says = (list, style = 'third_person') => reviewResume(list, style).map(f => [f.id, f.text]);
  assert.deepEqual(says(RESUME), [[8, 'Ends with a period, but most bullets do not'], [4, 'Opening verb does not match the “Leads” style of your current job']]);
  const twice = RESUME.map(p => (p.id === 8 ? { ...p, text: 'Ran weekly planning for the northern depots daily' } : p));
  assert.ok(says(twice).some(([id, t]) => id === 8 && t.includes('“weekly planning for the northern depots”')));
});

const NOTES = `# private
preferences:
  - Keep it to one page
jobs:
  - employer: Example Freight
    facts:
      - fact: "Requested a shared checklist: 12 depots use it"
        status: ok
        note: The verb is "requested"
      - fact: Trained 40 drivers on depot software   # check the number
        status: confirm
      - fact: Zeppelin routing pilot for depots
        status: do_not_use
      - fact: Secret merger planning
        status: do-not-use
  - employer: Sample Clinics (via Agency)
    date_conflict: A profile says 2017
    facts:
      - {fact: Led 3 audits, status: ok}
gap:
  label: Family Matter
projects:
  - name: Example Store
    label: personal project
    facts:
      - fact: Built a product master across two retailers
        status: ok
never_claim: [Airline experience, "Media, digital"]
`;
test('the evidence file is read as written', () => {
  const file = parseYaml(NOTES);
  assert.equal(file.jobs[0].facts[0].fact, 'Requested a shared checklist: 12 depots use it');
  assert.equal(file.jobs[0].facts[1].fact, 'Trained 40 drivers on depot software');
  assert.deepEqual(file.never_claim, ['Airline experience', 'Media, digital']);
  assert.throws(() => parseYaml('a: 1\n\tb: 2'), e => e.line === 2);
  assert.throws(() => parseYaml('a: [1, 2'), e => e.line === 1);
});
test('only ok facts can reach a prompt, and only for their own job', () => {
  const e = readEvidence(NOTES);
  const sent = factsForPrompt(e, RESUME);
  assert.deepEqual(sent.map(f => [f.owner, f.ids]), [['Example Freight', [3, 4, 5]], ['Sample Clinics (via Agency)', [8]], ['Example Store', []]]);
  assert.doesNotMatch(JSON.stringify(sent), /Zeppelin|merger|40 drivers|Family/);
  const source = prepare({ paragraphs: RESUME, evidence: [...sent, { owner: 'X', fact: 'Zeppelin', status: 'do_not_use', ids: [3] }] });
  assert.doesNotMatch(JSON.stringify(source), /Zeppelin/);
  assert.match(source.evidenceText, /Example Store \(personal project; has no bullets on this resume\)/);
});
test('employers named in the summary or skills do not blur whose bullets are whose', () => {
  const e = readEvidence(NOTES);
  const line = (id, text, more) => ({ id, text, ...more });
  const sent = factsForPrompt(e, [
    line(0, 'SUMMARY'), line(1, 'Planner. Ran depots at Example Freight and rotas at Sample Clinics.', { summary: true }),
    line(2, 'SKILLS'), line(3, 'Tools: Example Store, Excel'),
    line(4, 'PROFESSIONAL EXPERIENCE'), line(5, 'Planner, 2020 - Present'), line(6, 'Example Freight'), line(7, 'Planned routes', { bullet: true }),
  ]);
  assert.deepEqual(sent.map(f => [f.owner, f.ids]), [['Example Freight', [7]], ['Sample Clinics (via Agency)', []], ['Example Store', []]]);
});
test('resume lines about a held fact are recognised', () => {
  const e = readEvidence(NOTES);
  assert.equal(isHeld(e, 'Ran the zeppelin routing trial'), true);
  assert.equal(isHeld(e, 'Trained drivers at 3 depots on new software'), false);
  assert.equal(isHeld(null, 'anything'), false);
});
test('the gap label never leaves the browser', () => {
  const out = hideGapLabel(readEvidence(NOTES), { paragraphs: [{ id: 1, text: 'FAMILY  matter, 2020 - 2022' }], round: 2 });
  assert.deepEqual(out, { paragraphs: [{ id: 1, text: 'Career Break, 2020 - 2022' }], round: 2 });
});
test('facts to confirm become questions, and an answer is kept', () => {
  const e = readEvidence(NOTES);
  const asked = evidenceQuestions(e, 'Train drivers on depot software', [{ term: 'software' }]);
  assert.equal(asked[0].question, 'Example Freight: is this accurate? “Trained 40 drivers on depot software”');
  assert.ok(asked.every(q => q.local));
  assert.doesNotMatch(JSON.stringify(asked), /Zeppelin|merger/);
  const fact = asked[0].confirm.fact;
  const yes = readEvidence(confirmFact(NOTES, fact, 'Yes'));
  assert.equal(yes.toConfirm.length, 0);
  assert.ok(yes.facts.some(f => f.fact === fact));
  assert.ok(readEvidence(confirmFact(NOTES, fact, 'It was "about" 30 drivers')).facts.some(f => f.fact === 'It was "about" 30 drivers'));
  assert.equal(confirmFact(NOTES, fact, 'No, that was a colleague'), NOTES);
  assert.match(confirmFact(NOTES, fact, 'yes'), /# check the number/);
});
test('confirmed facts support a rewrite only in the same job, and only for the work they describe', () => {
  const evidence = [{ owner: 'Example Freight', kind: 'job', ids: [1], fact: 'Led 12 depot audits', note: '' }];
  const b = rewrite('Helped run audits', 'Led 12 depot audits', { evidence });
  assert.deepEqual([b.newNumbers, b.raisedOwnership], [[], []]);
  const other = rewrite('Helped run audits', 'Led 12 depot audits', { evidence: [{ ...evidence[0], ids: [2] }] });
  assert.deepEqual([other.newNumbers, other.raisedOwnership], [['12'], ['Led']]);
  assert.deepEqual(rewrite('Helped plan holiday menus', 'Led holiday menus', { evidence }).raisedOwnership, ['Led']);
});
