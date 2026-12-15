import { icon } from './ui.js';

/** Prompt and reply controls. Each editor owns its speech session and pending files. */

/** Create the hidden microphone button. Recognition support determines visibility. */
export function micButton(el) {
  const trigger = el('button', 'tb-mic'); trigger.type = 'button'; trigger.hidden = true;
  trigger.setAttribute('aria-pressed', 'false'); trigger.title = 'Diktieren (Chrome, Edge, Safari)';
  trigger.append(el('span', 'tb-mic-dot'), el('span', 'tb-mic-text', 'Diktieren'));
  trigger.classList.add('tb-mic-icon');
  trigger.setAttribute('aria-label', 'Text diktieren');
  trigger.append(icon('mic', 'tb-mic-symbol'));
  return trigger;
}

// Speech results differ per browser: desktop Chrome sends new pieces, Chrome on Android
// repeats the whole sentence so far in every result. Keep only text not yet contained.
function speechText(results) {
  let text = '';
  for (const result of Array.from(results)) {
    const part = String(result[0]?.transcript || '').trim();
    if (!part) continue;
    const known = text.toLocaleLowerCase('de'), next = part.toLocaleLowerCase('de');
    if (next.startsWith(known)) text = part;
    else if (!known.endsWith(next)) text += ' ' + part;
  }
  return text.trim();
}
function joinText(before, after) {
  const separator = before && !/\s$/.test(before) && after.trim() ? ' ' : '';
  return before + separator + after.trim();
}
/**
 * Keep dictation bound to one editor across short utterances and dialog updates.
 * @param {HTMLButtonElement} trigger Microphone inside the editor.
 * @param {HTMLTextAreaElement} field Only this textarea may receive results.
 * @param {HTMLElement} hint Nearby recognition feedback.
 */
export function attachDictation(trigger, field, hint) {
  if (!trigger.isConnected) return;
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Recognition) return;
  trigger.hidden = false;
  if (!window.isSecureContext) {
    trigger.disabled = true; trigger.title = 'Diktat braucht die private HTTPS-Adresse';
    return;
  }
  const dialog = trigger.closest('dialog');
  const label = trigger.querySelector('.tb-mic-text');
  let active = null, listening = false;
  function setListening(on) {
    listening = on;
    trigger.setAttribute('aria-pressed', String(on));
    label.textContent = on ? 'Stopp' : 'Diktieren';
    trigger.title = on ? 'Diktieren stoppen' : 'Text diktieren';
    trigger.setAttribute('aria-label', trigger.title);
  }
  function cancel() {
    if (!active) return;
    const session = active;
    active = null;
    setListening(false);
    session.abort();
  }
  // Keep the caret and mobile keyboard in place when tapping the microphone.
  trigger.addEventListener('pointerdown', event => {
    if (event.button === 0) event.preventDefault();
  });
  function onFocus(event) {
    if (event.target !== field && event.target !== trigger && event.target !== dialog) cancel();
  }
  dialog.addEventListener('focusin', onFocus);
  field.addEventListener('blur', () => {
    // Clicking blank space may clear focus. Never pull it back from another control.
    queueMicrotask(() => {
      if (listening && dialog.open && field.isConnected &&
          (document.activeElement === document.body || document.activeElement === dialog))
        field.focus({ preventScroll: true });
    });
  });
  trigger.addEventListener('click', () => {
    field.focus();
    if (listening) {
      setListening(false);
      active.stop(); // Accept the final result until focus changes or another session starts.
      return;
    }
    cancel();
    field.setSelectionRange(field.value.length, field.value.length);
    hint.textContent = '';
    // Separate sessions prevent delayed results from a previous click reaching this one.
    const session = new Recognition();
    active = session;
    session.lang = navigator.language || 'de-DE'; // Without it, recognition follows the page language (German).
    session.continuous = false; // Continuous recognition duplicates text on Chrome for Android.
    session.interimResults = true;
    let base = field.value, last = base;
    const current = () => active === session && dialog.open && field.isConnected;
    session.onresult = event => {
      if (!current()) return;
      if (field.value !== last) { cancel(); return; }
      const heard = speechText(event.results);
      if (!heard) return;
      last = joinText(base, heard);
      field.value = last;
      field.dispatchEvent(new Event('input'));
    };
    session.onend = () => {
      if (!current()) return;
      if (listening) {
        base = last = field.value;
        try { session.start(); return; } catch { setListening(false); }
      }
      active = null;
    };
    session.onerror = event => {
      if (!current()) return;
      if (event.error === 'audio-capture') hint.textContent = 'Kein Mikrofon gefunden.';
      else if (['not-allowed', 'service-not-allowed'].includes(event.error))
        hint.textContent = 'Mikrofon ist für diese Seite gesperrt.';
      else if (event.error === 'no-speech')
        hint.textContent = 'Nichts gehört. Zum Weitersprechen erneut auf „Diktieren“ tippen.';
      else hint.textContent = 'Diktat unterbrochen. Bitte erneut versuchen.';
      setListening(false);
      active = null;
    };
    setListening(true);
    try { session.start(); } catch { cancel(); }
  });
  function dispose() {
    cancel();
    observer.disconnect();
    dialog.removeEventListener('focusin', onFocus);
    dialog.removeEventListener('close', dispose);
  }
  const observer = new MutationObserver(() => { if (!trigger.isConnected) dispose(); });
  observer.observe(dialog, { childList: true, subtree: true });
  dialog.addEventListener('close', dispose, { once: true });
}

const INPUT_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.md', '.markdown', '.txt', '.pdf'];

/**
 * Keep ordinary actions JSON-only. With files, prefix the raw bytes with a single
 * JSON line so the Hub can validate and commit the entire action together.
 * @param {object} payload Board action.
 * @param {File[]} files New local selections in display order.
 * @returns {RequestInit} POST options, including a longer timeout for uploads.
 */
export function taskRequest(payload, files = []) {
  if (!files.length) return { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload), signal: AbortSignal.timeout(15000) };
  const uploads = files.map(({ name, size }) => ({ name, size }));
  return { method: 'POST', headers: { 'Content-Type': 'application/vnd.hub.task' },
    body: new Blob([JSON.stringify({ ...payload, uploads }), '\n', ...files]), signal: AbortSignal.timeout(120000) };
}

const localDigests = new WeakMap();
/** Preview hashes while editing. The server independently hashes the submitted bytes. */
export function previewDigest(file) {
  if (!localDigests.has(file)) {
    const digest = file.arrayBuffer().then(bytes => crypto.subtle.digest('SHA-256', bytes))
      .then(bytes => Array.from(new Uint8Array(bytes), n => n.toString(16).padStart(2, '0')).join(''))
      .catch(() => '');
    localDigests.set(file, digest);
  }
  return localDigests.get(file);
}

/** Render file names as plain text, including those from other Hub clients. */
export function inputFileRow(el, file, onRemove) {
  const row = el('div', 'tb-input-file');
  const name = el('span', '', file.name); name.title = file.filename || file.name;
  const size = file.size < 1048576 ? Math.ceil(file.size / 1024) + ' KiB' :
    (file.size / 1048576).toLocaleString('de', { maximumFractionDigits: 1 }) + ' MiB';
  row.append(name);
  if (file.sha256 || (file.arrayBuffer && globalThis.crypto?.subtle)) {
    const hash = el('code');
    const show = digest => {
      hash.textContent = digest.slice(0, 12); hash.title = 'SHA-256 · ' + digest;
    };
    if (file.sha256) show(file.sha256);
    else void previewDigest(file).then(show);
    row.append(hash);
  }
  row.append(el('small', '', size));
  if (onRemove) {
    const remove = el('button', '', '×'); remove.type = 'button';
    remove.title = file.name + ' entfernen'; remove.setAttribute('aria-label', remove.title);
    remove.addEventListener('click', () => onRemove(row));
    row.append(remove);
  }
  return row;
}

/**
 * Attach one local selection to a prompt. Saved files are referenced only by ID
 * on removal. Selection changes never trigger uploads or alter the prompt text.
 * @param {HTMLTextAreaElement} area Prompt or follow-up editor.
 * @param {Array<{id:string, name:string, size:number}>} stored Saved inputs on an editable card.
 * @param {Function} el Hub element factory.
 * @returns {object} Drop zone, pending additions and removals, and inline feedback.
 */
export function promptAttachments(area, stored, el) {
  const root = el('div', 'tb-inputs'), picker = el('input'), zone = el('button', 'tb-dropzone');
  picker.type = 'file'; picker.multiple = true; picker.hidden = true; picker.accept = INPUT_EXTENSIONS.join(',');
  zone.type = 'button';
  zone.append(icon('paperclip', 'tb-clip'), el('span', '', 'Dateien ablegen, auswählen oder einfügen'),
    el('small', '', 'JPG, PNG, GIF, WebP, MD, TXT, PDF · bis zu 8 Dateien, je 10 MiB, zusammen 20 MiB'));
  const list = el('div', 'tb-input-list'); list.setAttribute('aria-live', 'polite');
  const error = el('p', 'tb-error'); error.setAttribute('role', 'alert');
  const status = el('span', 'tb-field-hint'); status.setAttribute('role', 'status');
  root.append(picker, zone, list, error, status);
  const files = [], removed = [];
  const selected = () => [...stored.filter(file => !removed.includes(file.id)), ...files];
  function renderFiles() {
    list.replaceChildren();
    for (const file of selected()) {
      list.append(inputFileRow(el, file, () => {
        if (file.id) removed.push(file.id);
        else files.splice(files.indexOf(file), 1);
        error.textContent = ''; renderFiles(); zone.focus();
      }));
    }
    area.dataset.hasFiles = String(files.length > 0);
    area.dispatchEvent(new Event('input'));
  }
  function add(selection) {
    const incoming = Array.from(selection);
    const next = [...selected(), ...incoming];
    const unsupported = incoming.find(file => !INPUT_EXTENSIONS.some(ext => file.name.toLowerCase().endsWith(ext)));
    if (unsupported) error.textContent = 'Nicht unterstütztes Dateiformat: ' + unsupported.name;
    else if (incoming.some(file => !file.size || file.size > 10 * 1048576)) error.textContent = 'Datei leer oder größer als 10 MiB.';
    else if (next.length > 8 || next.reduce((sum, file) => sum + file.size, 0) > 20 * 1048576) error.textContent = 'Maximal 8 Dateien mit zusammen 20 MiB.';
    else { files.push(...incoming); error.textContent = ''; renderFiles(); }
  }
  zone.addEventListener('click', () => picker.click());
  picker.addEventListener('change', () => { add(picker.files); picker.value = ''; });
  for (const target of [area, zone]) {
    target.addEventListener('dragover', event => {
      if (!event.dataTransfer.types.includes('Files')) return;
      event.preventDefault(); event.dataTransfer.dropEffect = 'copy'; zone.classList.add('tb-drag-over');
    });
    target.addEventListener('dragleave', () => zone.classList.remove('tb-drag-over'));
    target.addEventListener('drop', event => {
      zone.classList.remove('tb-drag-over');
      if (!event.dataTransfer.files.length) return;
      event.preventDefault(); add(event.dataTransfer.files);
    });
    target.addEventListener('paste', event => {
      if (!event.clipboardData?.files.length) return;
      event.preventDefault(); add(event.clipboardData.files);
    });
  }
  renderFiles();
  return { root, files, removed, error, status };
}
