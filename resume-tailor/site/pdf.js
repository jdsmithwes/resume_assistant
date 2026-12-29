// Reads a PDF resume in the browser and saves the result as a new Word file.
// A PDF only stores where each piece of text sits on the page, so lines, wrapped
// paragraphs and bullets are worked out here from position, size and font.
import { getDocument, GlobalWorkerOptions, OPS } from './vendor/pdf.min.mjs';
import { crc32, isSummary, pipe, writeZip, editRuns } from './docx.js';

GlobalWorkerOptions.workerSrc = new URL('./vendor/pdf.worker.min.mjs', import.meta.url).href;

const BULLET = /^\s*([\u2022\u25AA\u25CF\u25E6\u2023\u2043\u2219\u00B7\u25A0\u25A1\u25CB\u27A2\u27A4\u2713\u2714\u2756\uF0A7\uF0B7\uF0D8*\u2013-]|o(?=\s))\s*(?=\S)/;
const MARGIN = 1080; // twips, 0.75 inch
const HEADING = /^(((professional|career|executive|personal|work|relevant|technical|core|key|additional|volunteer|selected)\s+)?(summary|profile|overview|objective|experience|history|employment|education|skills|competencies|expertise|certifications?|projects?|awards|honors|publications|volunteering|languages|interests|leadership|training|achievements|accomplishments|affiliations|about me)|(education|skills|licenses|awards|certifications|projects|training)\s*(and|&|,)\s*[a-z ]+):?$/i;

// Some PDFs store joined letters such as "ti" under the wrong character, so "validation" reads as "validaSon".
// Product names like GitHub start with a capital, so they are not caught by this.
function damagedWords(text) {
  const words = text.split(/\s+/).filter(w => !/[@/]|\.\w/.test(w)).flatMap(w => w.match(/[A-Za-z0-9]+/g) || []);
  return [...new Set(words.filter(w => /^[a-z]{2,}[A-Z0-9][a-z]{2,}$/.test(w)))];
}

const near = (a, b, by) => Math.abs(a - b) <= by;

// Browsers and online resume builders often draw bullets as tiny circles instead of text.
function drawnMarks({ fnArray, argsArray }) {
  const marks = [], stack = [];
  let m = [1, 0, 0, 1, 0, 0];
  const apply = ([a, b, c, d, e, f]) => {
    m = [m[0] * a + m[2] * b, m[1] * a + m[3] * b, m[0] * c + m[2] * d, m[1] * c + m[3] * d,
      m[0] * e + m[2] * f + m[4], m[1] * e + m[3] * f + m[5]];
  };
  fnArray.forEach((fn, i) => {
    const args = argsArray[i];
    if (fn === OPS.save) stack.push(m);
    else if (fn === OPS.restore) m = stack.pop() || m;
    else if (fn === OPS.transform) apply(args);
    else if (fn === OPS.paintFormXObjectBegin) { stack.push(m); if (args?.[0]) apply(args[0]); }
    else if (fn === OPS.paintFormXObjectEnd) m = stack.pop() || m;
    else if (fn === OPS.constructPath && args[2]) {
      const [x0, y0, x1, y1] = args[2];
      const w = Math.abs((x1 - x0) * m[0]), h = Math.abs((y1 - y0) * m[3]);
      if (w > 1 && w < 9 && near(w, h, w * 0.3)) {
        marks.push({ x: m[0] * (x0 + x1) / 2 + m[4], y: m[3] * (y0 + y1) / 2 + m[5], w });
      }
    }
  });
  return marks;
}

async function readLines(page, number) {
  const operators = await page.getOperatorList(); // also makes the font names available, which show what is bold
  const { items } = await page.getTextContent();
  const [, bottom, , top] = page.view;
  const lines = [];
  let line = null;
  for (const item of items) {
    if (!item.str?.trim()) continue;
    const [a, b, c, d, x, y] = item.transform;
    if (Math.abs(b) > Math.abs(a)) continue; // sideways text
    const size = Math.hypot(c, d);
    let font = null;
    try { font = page.commonObjs.get(item.fontName); } catch { /* unknown font, treated as plain */ }
    const run = {
      text: item.str, size, x, right: x + item.width,
      bold: !!font && (font.bold || /bold|black|heavy|semibold/i.test(font.name || '')),
      italic: !!font && (font.italic || /italic|oblique/i.test(font.name || '')),
    };
    if (line && near(line.y, y, Math.max(size, line.size) * 0.4) && x >= line.right - size) {
      const gap = x - line.right;
      const previous = line.runs.at(-1);
      if (gap > size * 2.5 && !BULLET.test(`${line.text} x`.replace(/(\S)\s.*x$/, '$1 x'))) run.text = `\t${run.text.trimStart()}`;
      else if (gap > size * 0.15 && !/\s$/.test(previous.text) && !/^\s/.test(run.text)) run.text = ` ${run.text}`;
      line.runs.push(run);
      line.right = run.right;
      line.size = Math.max(line.size, size);
    } else {
      line = { page: number, y, x, right: run.right, size, runs: [run], pageMiddle: (page.view[0] + page.view[2]) / 2, height: top - bottom };
      lines.push(line);
    }
    line.text = line.runs.map(r => r.text).join('');
  }
  for (const mark of drawnMarks(operators)) {
    const owner = lines.find(l => mark.w < l.size * 0.6 && l.x - mark.x > 2 && l.x - mark.x < l.size * 3 &&
      mark.y > l.y - l.size * 0.1 && mark.y < l.y + l.size * 0.75);
    if (owner) owner.markX = mark.x;
  }
  return lines;
}

// Moves the bullet mark out of the text and notes where the words themselves begin.
function takeBullet(line) {
  if (line.markX !== undefined) {
    Object.assign(line, { bullet: true, textX: line.x, x: line.markX });
    return;
  }
  const mark = line.text.match(BULLET)?.[0];
  if (!mark || (mark.trim() === '-' && !/\s/.test(mark) && line.runs[0].text.trim() !== '-')) return;
  let left = mark.length;
  const runs = [];
  for (const run of line.runs) {
    if (left >= run.text.length) { left -= run.text.length; continue; }
    runs.push({ ...run, text: run.text.slice(left) });
    left = 0;
  }
  if (!runs.length) return;
  runs[0].text = runs[0].text.trimStart();
  // When mark and words are one piece, estimate the start from the average letter width.
  const first = line.runs[0];
  line.textX = first.text.trim().length > mark.trim().length
    ? first.x + ((first.right - first.x) * mark.length) / first.text.length : runs[0].x;
  Object.assign(line, { bullet: true, runs, text: runs.map(r => r.text).join('') });
}

function joinLines(lines) {
  const paragraphs = [];
  let last = null; // last line of the paragraph being built
  for (const line of lines) {
    const p = paragraphs.at(-1);
    let joins = false;
    if (p && !line.bullet && near(line.size, last.size, 0.6)) {
      const step = last.y - line.y;
      const close = line.page === last.page ? step > 0 && step < line.size * 1.75 : true;
      const hanging = p.bullet && line.x > p.x + 2 && near(line.x, p.textX, line.size * 0.8);
      // A line only wraps if the next word would not have fitted on it.
      const edge = Math.max(...lines.filter(l => l.page === last.page && near(l.x, last.x, 3)).map(l => l.right));
      const nextWord = (line.text.trim().split(/\s/)[0].length + 1) * line.size * 0.45;
      const full = last.right + nextWord > edge - line.size;
      const plain = !line.text.includes('\t') && !last.text.includes('\t');
      const sameLook = line.runs[0].bold === last.runs.at(-1).bold;
      const heading = HEADING.test(line.text.trim()) || HEADING.test(last.text.trim());
      joins = close && plain && !heading && (hanging || (full && sameLook && near(line.x, last.x, 3)));
    }
    if (joins) {
      const tail = p.runs.at(-1);
      if (!/[-\u2010\s]$/.test(tail.text)) tail.text += ' ';
      p.runs.push(...line.runs);
      p.single = false;
    } else {
      paragraphs.push({ ...line, runs: [...line.runs], single: true });
    }
    last = line;
  }
  return paragraphs;
}

export async function openPdf(buffer) {
  // pdf.js takes over the memory it is given, so it gets a copy.
  const task = getDocument({ data: new Uint8Array(buffer.slice(0)), disableFontFace: true, fontExtraProperties: true, verbosity: 0 });
  const lines = [];
  let pageSize;
  try {
    const pdf = await task.promise;
    for (let n = 1; n <= pdf.numPages; n++) {
      const page = await pdf.getPage(n);
      pageSize ||= { width: page.view[2] - page.view[0], height: page.view[3] - page.view[1] };
      lines.push(...await readLines(page, n));
    }
  } finally {
    await task.destroy();
  }
  if (lines.reduce((n, l) => n + l.text.length, 0) < 100) throw new Error('no text');
  const damaged = damagedWords(lines.map(l => l.text).join(' '));
  if (damaged.length >= 3) throw Object.assign(new Error('damaged text'), { example: damaged[0] });

  // Leave out page numbers, and a page header only where it repeats the top of page 1 line for line.
  const pages = [...new Set(lines.map(l => l.page))].map(n => lines.filter(l => l.page === n));
  const body = pages.flatMap((page, i) => {
    let start = 0;
    while (i > 0 && page[start] && pages[0][start]?.text === page[start].text && near(pages[0][start].y, page[start].y, 2)) start++;
    return page.slice(start);
  }).filter(l => !/^\s*page\s+\d+(\s*(of|\/)\s*\d+)?\s*$/i.test(l.text));
  body.forEach(takeBullet);

  const built = joinLines(body).map((p, id) => ({ ...p, id, text: p.runs.map(r => r.text).join('').replace(/ {2,}/g, ' ').trim() }));
  const paragraphs = built.filter(p => p.text).map(p => ({ id: p.id, text: p.text, bullet: !!p.bullet && !p.text.includes('\t') }));
  paragraphs.forEach((p, i) => {
    p.editable = !p.text.includes('\t');
    p.summary = !p.bullet && p.editable && isSummary(p.text, paragraphs[i - 1]?.text);
  });
  return { paragraphs, save: changes => writeWord(built, pageSize, changes) };
}

// ---- The new Word file: one column, real headings and real bullets, which tracking systems read well ----
const NS = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"';
const HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n';
const escape = text => text.replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\uFFFE\uFFFF]/g, '')
  .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

const STYLES = `${HEAD}<w:styles ${NS}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:eastAsia="Calibri" w:cs="Calibri"/><w:sz w:val="21"/><w:szCs w:val="21"/><w:lang w:val="en-US"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="40" w:line="252" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="808080"/></w:pBdr><w:spacing w:before="200" w:after="80"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:sz w:val="24"/><w:szCs w:val="24"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="ListBullet"><w:name w:val="List Bullet"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr><w:ind w:left="360" w:hanging="260"/></w:pPr></w:style></w:styles>`;
const NUMBERING = `${HEAD}<w:numbering ${NS}><w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="hybridMultilevel"/><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:pStyle w:val="ListBullet"/><w:lvlText w:val="\u2022"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="360" w:hanging="260"/></w:pPr></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>`;
const TYPES = `${HEAD}<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/><Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/><Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.numbering+xml"/></Types>`;
const REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const RELS = `${HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="${REL}/officeDocument" Target="word/document.xml"/></Relationships>`;
const DOC_RELS = `${HEAD}<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="${REL}/styles" Target="styles.xml"/><Relationship Id="rId2" Type="${REL}/numbering" Target="numbering.xml"/></Relationships>`;

function runXml({ text, bold, italic, size }) {
  const props = (bold ? '<w:b/>' : '') + (italic ? '<w:i/>' : '') + (size ? `<w:sz w:val="${size}"/><w:szCs w:val="${size}"/>` : '');
  const parts = escape(text).split('\t').map(t => (t ? `<w:t xml:space="preserve">${t}</w:t>` : ''));
  return `<w:r>${props ? `<w:rPr>${props}</w:rPr>` : ''}${parts.join('<w:tab/>')}</w:r>`;
}

async function writeWord(built, pageSize, changes) {
  const width = Math.round(pageSize.width * 20), height = Math.round(pageSize.height * 20);
  // The most common size is the body text; only clearly larger text, such as the name, keeps its own size.
  const count = new Map();
  for (const p of built) for (const r of p.runs) count.set(Math.round(r.size), (count.get(Math.round(r.size)) || 0) + r.text.length);
  const bodySize = [...count].reduce((a, b) => (b[1] > a[1] ? b : a))[0];

  const xml = built.filter(p => p.text).map(p => {
    const heading = !p.bullet && p.single && HEADING.test(p.text);
    const size = !heading && p.size > bodySize * 1.15 ? Math.min(Math.round(p.size * 2), 48) : 0;
    const centered = p.single && !p.bullet && !heading && !p.text.includes('\t') &&
      near((p.x + p.right) / 2, p.pageMiddle, 6) && p.right - p.x < pageSize.width * 0.75;
    const props = (heading ? '<w:pStyle w:val="Heading1"/>' : p.bullet ? '<w:pStyle w:val="ListBullet"/>' : '') +
      ((p.text.match(/\t/g) || []).length === 1 ? `<w:tabs><w:tab w:val="right" w:pos="${width - 2 * MARGIN}"/></w:tabs>` : '') +
      (centered ? '<w:jc w:val="center"/>' : '');
    const changed = changes.get(p.id);
    const texts = p.runs.map(r => r.text);
    // A line break in changed text starts another bullet.
    const versions = changed !== undefined ? changed.split('\n').map(line => editRuns(texts, line)) : [texts];
    return versions.map(parts => {
      const runs = heading ? [{ text: changed ?? p.text }]
        : p.runs.map((r, i) => ({ text: parts[i], bold: r.bold, italic: r.italic, size })).filter(r => r.text);
      return `<w:p>${props ? `<w:pPr>${props}</w:pPr>` : ''}${runs.map(runXml).join('')}</w:p>`;
    }).join('');
  }).join('');
  const document = `${HEAD}<w:document ${NS}><w:body>${xml}<w:sectPr><w:pgSz w:w="${width}" w:h="${height}"/><w:pgMar w:top="${MARGIN}" w:right="${MARGIN}" w:bottom="${MARGIN}" w:left="${MARGIN}" w:header="720" w:footer="720" w:gutter="0"/></w:sectPr></w:body></w:document>`;

  const files = {
    '[Content_Types].xml': TYPES, '_rels/.rels': RELS, 'word/document.xml': document,
    'word/_rels/document.xml.rels': DOC_RELS, 'word/styles.xml': STYLES, 'word/numbering.xml': NUMBERING,
  };
  const encoder = new TextEncoder();
  return writeZip(await Promise.all(Object.entries(files).map(async ([name, text]) => {
    const full = encoder.encode(text);
    return {
      nameBytes: encoder.encode(name), flags: 0x0800, method: 8, time: 0x00210000,
      crc: crc32(full), fullSize: full.length, data: await pipe(full, new CompressionStream('deflate-raw')),
    };
  })));
}
