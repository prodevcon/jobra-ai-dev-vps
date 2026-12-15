/** Shared decorative icons. Only this fixed allowlist may supply SVG markup. */
const HUB_ICONS = {
  code: '<path d="m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16"/>',
  spark: '<path d="M10 4q1 8 8 9-7 1-8 9-1-8-8-9 7-1 8-9ZM19 2v6m-3-3h6"/>',
  orbit: '<circle cx="12" cy="12" r="3"/><ellipse cx="12" cy="12" rx="11" ry="5" transform="rotate(-38 12 12)"/><path d="M3 10a9 9 0 0 1 12-7m6 11a9 9 0 0 1-12 7"/>',
  layers: '<path d="m12 3 10 5-10 5L2 8Zm-10 9 10 5 10-5M2 16l10 5 10-5"/>',
  sliders: '<path d="M3 7h4m4 0h10M3 17h10m4 0h4"/><circle cx="9" cy="7" r="2"/><circle cx="15" cy="17" r="2"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9H3Z"/><path d="M3 10h18"/>',
  archive: '<rect x="3" y="3" width="18" height="5" rx="1"/><path d="M5 8v12h14V8M10 12h4"/>',
  info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-9v.5"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  paperclip: '<path d="m20 11-8.7 8.7a5.7 5.7 0 0 1-8-8L12 3a3.8 3.8 0 0 1 5.4 5.4l-8.7 8.7A1.9 1.9 0 0 1 6 14.4l8-8"/>',
  mic: '<rect x="9" y="3" width="6" height="12" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2M12 19v3M8 22h8"/>',
};

/**
 * @param {keyof typeof HUB_ICONS} name
 * @returns {string} Constant SVG; unknown names fail rather than interpolate input.
 */
export function iconMarkup(name) {
  if (!Object.hasOwn(HUB_ICONS, name)) throw new Error('Unknown hub icon');
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" focusable="false">' + HUB_ICONS[name] + '</svg>';
}
const iconTemplates = new Map();
/**
 * The caller supplies an accessible label on the enclosing button/link.
 * @param {keyof typeof HUB_ICONS} name
 * @param {string} className
 * @returns {HTMLSpanElement}
 */
export function icon(name, className) {
  let template = iconTemplates.get(name);
  if (!template) {
    const holder = document.createElement('span');
    holder.innerHTML = iconMarkup(name);
    template = holder.firstElementChild;
    iconTemplates.set(name, template);
  }
  const element = document.createElement('span');
  element.className = className;
  element.setAttribute('aria-hidden', 'true');
  element.append(template.cloneNode(true));
  return element;
}
let activeConfirmation = null;
/**
 * @typedef {Object} ConfirmationOptions
 * @property {string} title
 * @property {string} message
 * @property {string} acceptLabel
 * @property {boolean} [danger]
 */
/**
 * Confirm a destructive or bulk action. Escape, backdrop and cancel reject it.
 * Only one confirmation may be pending; a second caller must not reuse its approval.
 * @param {ConfirmationOptions} options
 * @returns {Promise<boolean>}
 */
export function confirmAction({ title, message, acceptLabel, danger = false }) {
  if (activeConfirmation) return Promise.resolve(false);
  return new Promise(resolve => {
    const dialog = document.createElement('dialog');
    dialog.className = 'hub-confirm';
    dialog.setAttribute('aria-labelledby', 'hub-confirm-title');
    dialog.setAttribute('aria-describedby', 'hub-confirm-message');
    const heading = document.createElement('h2'); heading.id = 'hub-confirm-title'; heading.textContent = title;
    const text = document.createElement('p'); text.id = 'hub-confirm-message'; text.textContent = message;
    dialog.append(heading, text);
    const footer = document.createElement('div'); footer.className = 'tb-foot';
    const cancel = document.createElement('button'); cancel.type = 'button';
    cancel.className = 'tb-btn tb-btn-plain'; cancel.textContent = 'Abbrechen';
    cancel.addEventListener('click', () => dialog.close());
    const accept = document.createElement('button'); accept.type = 'button';
    accept.className = 'tb-btn ' + (danger ? 'tb-btn-danger' : 'tb-btn-back'); accept.textContent = acceptLabel;
    accept.addEventListener('click', () => dialog.close('confirmed'));
    footer.append(cancel, accept); dialog.append(footer);
    dialog.addEventListener('cancel', event => { event.preventDefault(); dialog.close(); });
    dialog.addEventListener('click', event => {
      const box = dialog.getBoundingClientRect();
      if (event.target === dialog && (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom)) dialog.close();
    });
    dialog.addEventListener('close', () => {
      activeConfirmation = null;
      const approved = dialog.returnValue === 'confirmed';
      dialog.remove(); resolve(approved);
    }, { once: true });
    document.body.append(dialog); activeConfirmation = dialog;
    dialog.showModal(); cancel.focus();
  });
}
/** Dismiss the active confirmation when navigating away. */
export function cancelConfirmation() { activeConfirmation?.close(); }

/** Render dynamic labels as plain text, including titles and provider data. */
export function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/** Keep clicks on controls from opening the surrounding card. */
export function button(label, className, onClick, title) {
  const node = element('button', className, label); node.type = 'button';
  if (title) node.title = title;
  node.addEventListener('click', event => { event.stopPropagation(); onClick(event); });
  return node;
}

/** Associate a visible label with the field or its nested group. */
export function field(label, control, hint) {
  const wrapper = element('div', 'tb-field'), caption = element('span', 'tb-label', label);
  const target = control.matches('input,textarea,select,[role=group]') ? control : control.querySelector('[role=group]');
  if (target && !target.hasAttribute('aria-label')) target.setAttribute('aria-label', label);
  wrapper.append(caption, control);
  if (hint) wrapper.append(element('p', 'tb-field-hint', hint));
  return wrapper;
}

/** Reuse the existing dialog and build a fresh header with its close action. */
export function dialogShell(id, heading) {
  const dialog = document.getElementById(id);
  const head = element('div', 'dialog-heading'), titleBox = element('div');
  titleBox.append(element('h2', '', heading));
  head.append(titleBox, button('×', '', () => dialog.close(), 'Schließen'));
  head.lastChild.setAttribute('aria-label', 'Schließen');
  return { dialog, head, titleBox };
}
