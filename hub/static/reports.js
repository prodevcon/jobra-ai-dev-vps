import * as markdown from './vendor/markdown-it.min.js';

// The vendored UMD parser exposes a browser global or a CommonJS default in Node tests.
const parser = globalThis.markdownit ?? markdown.default;
// Build a small set of DOM nodes without importing HTML or arbitrary attributes.
const md = parser?.({ html: false });
const fileURL = /^\/api\/tasks\/[1-9]\d{0,14}\/files\/[0-9a-f]{32}$/;
// Parse local Markdown labels even when the file is unavailable. Never set file: as href.
if (md) {
  const validate = md.validateLink;
  md.validateLink = url => /^file:\/\/\//i.test(url) || validate(url);
}
const tags = new Set(['p', 'ul', 'ol', 'li', 'em', 'strong', 's', 'blockquote', 'table', 'thead', 'tbody', 'tr', 'th', 'td']);

/** Keep unknown local paths inert. Only listed task files and credential-free HTTP(S) URLs become links. */
function link(href, el, files) {
  const file = files.find(f => fileURL.test(f.url) && (href === f.url || href === f.url + '/source'));
  if (file) {
    const a = el('a', 'tb-file-link');
    // The Hub serves individual files without their neighboring site assets.
    a.href = file.kind === 'html' ? file.url + '/source' : href;
    a.title = file.name;
    a.target = '_blank';
    a.rel = 'noopener noreferrer';
    return a;
  }
  if (/^https?:\/\//i.test(href)) {
    let url;
    try { url = new URL(href); } catch { /* Keep malformed destinations inert. */ }
    if (url && !url.username && !url.password) {
      const a = el('a');
      a.href = url.href;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.title = url.href;
      return a;
    }
  }
  return el('code');
}

/**
 * Render supported Markdown tokens into a detached container.
 * @param {string} text Agent report, treated as untrusted input.
 * @param {Function} el Element factory that inserts labels as text.
 * @param {object[]} [files=[]] Task file descriptors supplied by the Hub.
 * @returns {HTMLElement} Report container with plain text if the parser is unavailable.
 */
export function render(text, el, files = []) {
  const box = el('div', 'tb-markdown');
  if (!md) { box.append(text); return box; }
  const stack = [box];
  function add(tokens) {
    for (const t of tokens) {
      if (t.hidden) continue;
      const parent = stack.at(-1);
      if (t.nesting < 0) { stack.pop(); continue; }
      if (t.nesting > 0) {
        const node = t.type === 'link_open' ? link(t.attrGet('href') || '', el, files) :
          el(t.type === 'heading_open' ? 'h4' : tags.has(t.tag) ? t.tag : 'span');
        if (t.tag === 'ol' && t.attrGet('start')) node.start = Number(t.attrGet('start'));
        parent.append(node);
        stack.push(node);
      } else if (t.type === 'inline') add(t.children);
      else if (t.type === 'image' && fileURL.test(t.attrGet('src'))) {
        const node = link(t.attrGet('src'), el, files);
        node.append(t.content || node.title || 'Bild');
        parent.append(node);
      } else if (t.type === 'fence' || t.type === 'code_block') {
        const pre = el('pre');
        pre.append(el('code', '', t.content));
        parent.append(pre);
      } else if (t.type === 'code_inline') parent.append(el('code', '', t.content));
      else if (t.type === 'softbreak' || t.type === 'hardbreak') parent.append(el('br'));
      else if (t.type === 'hr') parent.append(el('hr'));
      else parent.append(t.content);
    }
  }
  add(md.parse(text, {}));
  return box;
}

/** Keep the two-line card preview plain and free of link targets. */
export function excerpt(text) {
  if (!md) return text;
  return md.parse(text.slice(0, 1000), {}).map(t => t.type === 'inline'
    ? t.children.map(c => c.tag === 'br' ? ' ' : c.content).join('') : t.content
  ).filter(Boolean).join(' ').replace(/\s+/g, ' ').trim();
}

/** Strip the protocol line only when the review heading already conveys it. */
export function reviewBody(text) {
  return text.replace(/^(?:OK|CHANGES|UNKLAR)[ \t]*(?:\r?\n|$)/i, '').trim();
}

/** Restore collapsed reports by timestamp and event type when the history is rebuilt. */
export function history(entry, el, when, collapsed, files = []) {
  const review = entry.type === 'verdict' && entry.text.match(/^Agent-Review Runde (\d+): ([^.]+)\.\s*/);
  const message = entry.type !== 'commentary' && /^(Ergebnis gemeldet|Klärung nötig|Rückfrage|Nacharbeit angefordert|Antwort|Nachricht|Spätes Review-Ergebnis ohne Wirkung):\s*/.exec(entry.text);
  if (!review && !message) {
    const line = el('div', 'tb-event');
    line.append(entry.type === 'commentary' ? render(entry.text, el, files) : el('span', '', entry.text), when);
    return line;
  }
  const key = entry.at + '-' + entry.type;
  const box = el('details', 'tb-report');
  box.dataset.entry = key;
  box.open = !collapsed.has(key);
  const head = el('summary');
  const label = review ? 'Review · Runde ' + review[1] : message[1];
  head.append(el('strong', '', label), when);
  let body = entry.text.slice((review || message)[0].length);
  if (review) {
    const ok = review[2] === 'passt';
    head.append(el('span', ok ? 'tb-outcome-ok' : 'tb-outcome-changes', ok ? 'Bestanden' : review[2]));
    body = reviewBody(body) || 'Keine weiteren Angaben im Review.';
  }
  box.append(head);
  if (body) box.append(render(body, el, files));
  return box;
}

/** Return a file gallery for this task ID or null when no matching references remain. */
export function attachments(task, el) {
  const files = (task.files || []).filter(f => fileURL.test(f.url) && f.url.startsWith('/api/tasks/' + task.id + '/'));
  if (!files.length) return null;
  const section = el('section', 'tb-files');
  section.append(el('h3', '', 'Dateien · ' + files.length));
  const grid = el('div', 'tb-file-grid');
  for (const file of files) {
    const card = el('article', 'tb-file');
    const downloadOnly = file.kind === 'html';
    const content = downloadOnly ? el('div', 'tb-file-content') : link(file.url, el, files);
    const label = el('strong', '', file.name.replace(/_\d{13}(?=\.)/, ''));
    if (file.kind === 'image') {
      const image = el('img');
      image.alt = '';
      image.loading = 'lazy';
      image.decoding = 'async';
      image.onerror = () => { image.hidden = true; label.append(' · Bild nicht verfügbar'); };
      image.src = file.url;
      content.append(image);
    } else content.append(el('span', 'tb-file-ext', file.name.split('.').pop().toUpperCase()));
    content.append(label);
    const actions = el('div', 'tb-file-actions');
    if (!downloadOnly) {
      const view = link(file.url, el, files);
      view.append(file.kind === 'text' ? 'Lesen ↗' : 'Vorschau ↗');
      actions.append(view);
    }
    const save = el('a', '', 'Download');
    save.href = file.url + '/download';
    save.download = file.name;
    save.title = file.name;
    actions.append(save);
    card.append(content, actions);
    grid.append(card);
  }
  section.append(grid);
  return section;
}
