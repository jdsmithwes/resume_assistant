// Reads and edits a .docx in the browser. Only word/document.xml is ever changed;
// every other part of the file is copied through byte for byte.
const W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';
const SUMMARY_HEADING = /^(professional |career |executive |personal )?(summary|profile|overview|about me|about)( of qualifications)?:?$/i;
const DOC_PATH = 'word/document.xml';
const GLYPH = /^\s*[\u2022\u25AA\u25CF\u25E6\u2023\u2043\u2013\uF0B7-]\s+/;

const CRC_TABLE = Uint32Array.from({ length: 256 }, (_, n) => {
  for (let k = 0; k < 8; k++) n = n & 1 ? 0xedb88320 ^ (n >>> 1) : n >>> 1;
  return n >>> 0;
});
export function crc32(bytes) {
  let c = 0xffffffff;
  for (const b of bytes) c = CRC_TABLE[(c ^ b) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

export async function pipe(bytes, transform) {
  const stream = new Blob([bytes]).stream().pipeThrough(transform);
  return new Uint8Array(await new Response(stream).arrayBuffer());
}

function readZip(buffer) {
  const view = new DataView(buffer);
  let end = buffer.byteLength - 22;
  while (end >= 0 && view.getUint32(end, true) !== 0x06054b50) end--;
  if (end < 0) throw new Error('not a zip');
  const entries = [];
  let at = view.getUint32(end + 16, true);
  for (let i = view.getUint16(end + 10, true); i > 0; i--) {
    if (view.getUint32(at, true) !== 0x02014b50) throw new Error('damaged zip');
    const nameLength = view.getUint16(at + 28, true);
    const size = view.getUint32(at + 20, true);
    const local = view.getUint32(at + 42, true);
    const start = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true);
    entries.push({
      nameBytes: new Uint8Array(buffer, at + 46, nameLength),
      name: new TextDecoder().decode(new Uint8Array(buffer, at + 46, nameLength)),
      flags: view.getUint16(at + 8, true) & 0x0800, // keep only the UTF-8 name flag
      method: view.getUint16(at + 10, true),
      time: view.getUint32(at + 12, true),
      crc: view.getUint32(at + 16, true),
      fullSize: view.getUint32(at + 24, true),
      data: new Uint8Array(buffer, start, size),
    });
    at += 46 + nameLength + view.getUint16(at + 30, true) + view.getUint16(at + 32, true);
  }
  return entries;
}

export function writeZip(entries) {
  const parts = [], directory = [];
  let offset = 0, directorySize = 0;
  for (const e of entries) {
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    const central = new DataView(new ArrayBuffer(46));
    central.setUint32(0, 0x02014b50, true);
    central.setUint16(4, 20, true);
    for (const [v, base] of [[local, 4], [central, 6]]) {
      v.setUint16(base, 20, true);
      v.setUint16(base + 2, e.flags, true);
      v.setUint16(base + 4, e.method, true);
      v.setUint32(base + 6, e.time, true);
      v.setUint32(base + 10, e.crc, true);
      v.setUint32(base + 14, e.data.length, true);
      v.setUint32(base + 18, e.fullSize, true);
      v.setUint16(base + 22, e.nameBytes.length, true);
    }
    central.setUint32(42, offset, true);
    parts.push(local.buffer, e.nameBytes, e.data);
    directory.push(central.buffer, e.nameBytes);
    offset += 30 + e.nameBytes.length + e.data.length;
    directorySize += 46 + e.nameBytes.length;
  }
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, entries.length, true);
  end.setUint16(10, entries.length, true);
  end.setUint32(12, directorySize, true);
  end.setUint32(16, offset, true);
  return new Blob([...parts, ...directory, end.buffer], {
    type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  });
}

const all = (node, tag) => [...node.getElementsByTagNameNS(W, tag)];

function paragraphText(p) {
  let text = '';
  for (const n of p.getElementsByTagNameNS(W, '*')) {
    // A paragraph can hold a text box with paragraphs of its own; those are read separately.
    let owner = n.parentNode;
    while (owner !== p && !(owner.namespaceURI === W && owner.localName === 'p')) owner = owner.parentNode;
    if (owner !== p) continue;
    if (n.localName === 't') text += n.textContent;
    else if (n.localName === 'tab' && n.parentNode.localName === 'r') text += '\t';
    else if (n.localName === 'br') text += '\n';
  }
  return text;
}

function isListItem(p) {
  const props = [...p.children].find(n => n.namespaceURI === W && n.localName === 'pPr');
  if (!props) return false;
  const number = all(props, 'numId')[0];
  if (number) return number.getAttributeNS(W, 'val') !== '0';
  return /list\s*bullet/i.test(all(props, 'pStyle')[0]?.getAttributeNS(W, 'val') || '');
}

// Puts new wording into text that may be split into differently formatted parts. A small edit changes only the
// words that differ; a full rewrite goes into the part that held most of the text, so it keeps the main formatting.
export function editRuns(texts, wording) {
  const old = texts.join('');
  const next = old.match(/^\s*/)[0] + wording + (old.trim() ? old.match(/\s*$/)[0] : '');
  const shortest = Math.min(old.length, next.length);
  let start = 0, tail = 0;
  while (start < shortest && old[start] === next[start]) start++;
  while (tail < shortest - start && old.at(-1 - tail) === next.at(-1 - tail)) tail++;
  const end = old.length - tail;
  const small = start + tail >= old.length / 2;
  const longest = texts.reduce((best, t, i) => (t.length > texts[best].length ? i : best), 0);
  if (!small) return texts.map((t, i) => (i === longest ? next : ''));
  let at = 0, placed = false;
  return texts.map((t, i) => {
    const from = at, to = at += t.length;
    let out = t.slice(0, Math.max(0, start - from));
    if (!placed && (start < to || (start === to && end === start) || i === texts.length - 1)) {
      out += next.slice(start, next.length - tail);
      placed = true;
    }
    return out + t.slice(Math.max(0, Math.min(t.length, end - from)));
  });
}

// Links, fields, tabs and nested boxes would be damaged by swapping plain text in.
const isSafeToEdit = p =>
  !['hyperlink', 'fldChar', 'fldSimple', 'drawing', 'pict', 'ins', 'del', 'p'].some(tag => all(p, tag).length) &&
  !/[\t\n]/.test(paragraphText(p).trim());

// A long paragraph straight after a "Summary" heading is the one non-bullet entry that may be rewritten.
export const isSummary = (text, previousText) => text.length > 60 && SUMMARY_HEADING.test((previousText || '').trim());

export async function openDocx(buffer) {
  const entries = readZip(buffer);
  const entry = entries.find(e => e.name === DOC_PATH);
  if (!entry) throw new Error('no document');
  const bytes = entry.method === 8 ? await pipe(entry.data, new DecompressionStream('deflate-raw')) : entry.data;
  const xml = new TextDecoder().decode(bytes);
  const parse = () => new DOMParser().parseFromString(xml, 'application/xml');
  const first = parse();
  if (first.getElementsByTagName('parsererror').length) throw new Error('unreadable document');

  const paragraphs = all(first, 'p').map((p, id) => {
    const text = paragraphText(p);
    const glyph = text.match(GLYPH)?.[0] || '';
    return { id, text: text.slice(glyph.length).trim(), bullet: (isListItem(p) || !!glyph) && isSafeToEdit(p) };
  }).filter(p => p.text);
  const nodes = all(first, 'p');
  paragraphs.forEach((p, i) => {
    p.editable = isSafeToEdit(nodes[p.id]);
    p.summary = !p.bullet && isSummary(p.text, paragraphs[i - 1]?.text) && p.editable;
  });

  // changes: Map of paragraph id -> new text, where a line break starts another bullet. Always starts again from the original file.
  async function save(changes) {
    const doc = parse();
    const nodes = all(doc, 'p');
    for (const [id, text] of changes) {
      const glyph = paragraphText(nodes[id]).match(GLYPH)?.[0] || '';
      // Each extra line becomes its own bullet: a copy of this one, without marks that must stay unique in the file.
      const [first, ...extra] = text.split('\n');
      const targets = [[nodes[id], first]];
      for (const line of extra) {
        const copy = nodes[id].cloneNode(true);
        for (const n of [copy, ...copy.getElementsByTagName('*')]) {
          for (const a of [...n.attributes]) if (/^(paraId|textId)$/.test(a.localName)) n.removeAttributeNode(a);
        }
        for (const tag of ['bookmarkStart', 'bookmarkEnd', 'commentRangeStart', 'commentRangeEnd', 'commentReference', 'sectPr']) {
          for (const n of all(copy, tag)) n.remove();
        }
        targets.at(-1)[0].after(copy);
        targets.push([copy, line]);
      }
      for (const [node, line] of targets) {
        const runs = all(node, 't');
        editRuns(runs.map(t => t.textContent), glyph.trimStart() + line).forEach((part, i) => {
          runs[i].textContent = part;
          runs[i].setAttributeNS('http://www.w3.org/XML/1998/namespace', 'xml:space', 'preserve');
        });
      }
    }
    let out = new XMLSerializer().serializeToString(doc);
    if (!out.startsWith('<?xml')) out = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n' + out;
    const full = new TextEncoder().encode(out);
    const data = await pipe(full, new CompressionStream('deflate-raw'));
    return writeZip(entries.map(e => (e === entry
      ? { ...e, method: 8, crc: crc32(full), fullSize: full.length, data } : e)));
  }
  return { paragraphs, save };
}
