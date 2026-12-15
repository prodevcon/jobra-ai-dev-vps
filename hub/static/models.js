/** Model and provider presentation shared by the editor, resume dialog and tool overview. */

export const EFFORT_LABELS = { low: 'Low', medium: 'Medium', high: 'High', xhigh: 'xHigh', max: 'Max', ultra: 'Ultra', persistent: 'Persistent', ultrathink: 'Ultrathink', '': 'Standard' };
export const EFFORT_SHORT = { ...EFFORT_LABELS, medium: 'Med' };

function modelLabel(model) {
  return model.providerLabel ? model.providerLabel + ' · ' + model.label : model.label;
}
/**
 * Group favorites separately and retain a hidden model only for an existing assignment.
 * @param {object[]} models Catalog entries in display order.
 * @param {Function} providerLabel Resolve a provider ID for the group heading.
 * @param {object|null} [review=null] Work model and reviewer mappings for the review picker.
 * @param {string|null} [assigned=null] Model already stored on the card.
 * @returns {object[]} Labeled groups of ID and display text pairs.
 */
export function modelGroups(models, providerLabel, review = null, assigned = null) {
  const groups = [];
  if (review) {
    const work = models.find(m => m.id === review.model);
    const reviewer = work?.autoReviewer === undefined ? review.autoReviewers?.[work?.provider] : work.autoReviewer;
    const automatic = models.find(m => m.id === reviewer);
    groups.push({ label: 'Review-Optionen', options: [
      ['auto', 'Automatisch · ' + (automatic ? modelLabel(automatic) : work?.autoReviewError || 'anderer Anbieter')],
      ['none', 'Kein Agent-Review'],
    ] });
  }
  const favorites = models.filter(m => !m.isHidden && m.favoriteIndex >= 0)
    .sort((a, b) => a.favoriteIndex - b.favoriteIndex);
  if (favorites.length) groups.push({ label: '★ Favoriten', options: favorites.map(m =>
    [m.id, modelLabel(m) + (m.note ? ' · ' + m.note : '')]) });
  const providers = new Map();
  for (const model of models) {
    if (model.isHidden ? model.id !== assigned : model.favoriteIndex >= 0) continue;
    if (!providers.has(model.provider)) providers.set(model.provider, []);
    providers.get(model.provider).push([model.id, model.label + (model.isHidden ? ' · ausgeblendet' : '') + (model.note ? ' · ' + model.note : '')]);
  }
  for (const [id, options] of providers) groups.push({ label: providerLabel(id), options });
  return groups;
}
/** Match all search terms against provider and model labels, omitting empty groups. */
export function filterModelGroups(groups, query) {
  const words = query.toLocaleLowerCase('de').trim().split(/\s+/).filter(Boolean);
  if (!words.length) return groups;
  return groups.map(({ label, options }) => ({
    label, options: options.filter(([, text]) => {
      const entry = (label + ' ' + text).toLocaleLowerCase('de');
      return words.every(word => entry.includes(word));
    }),
  })).filter(group => group.options.length);
}

/** Offer the validated T3 setup link when the connected server returns no models. */
export function toolOverview(info, models, el, icon, setupUrl) {
  const body = el('div', 'tb-detail tools-body');
  if (!info?.online) {
    body.append(el('p', 'tools-notice', info?.reason || 'T3 ist nicht verbunden.'));
    return body;
  }
  const section = (heading, meta = '', action = null) => {
    const block = el('section', 'tools-section');
    const title = el('h3', '', heading);
    if (meta) title.append(el('span', '', meta));
    const panel = el('div', 'tools-panel');
    block.append(title, panel);
    if (action) block.append(action);
    body.append(block);
    return panel;
  };
  const disclosure = (parent, key, label, meta, symbol, ready) => {
    const details = el('details');
    details.dataset.key = key;
    const summary = el('summary');
    const name = el('span', 'tools-name', label);
    if (meta) name.append(el('small', '', meta));
    summary.append(icon(symbol, 'tools-icon tools-' + symbol), name);
    if (ready !== undefined) summary.append(el('span', 'tools-state ' + (ready ? 'is-ready' : 'is-idle'),
      ready ? 'Bereit' : 'Nicht bereit'));
    const content = el('div', 'tools-content');
    details.append(summary, content);
    parent.append(details);
    return content;
  };
  const entries = (parent, label, names, empty = 'Keine') => {
    const row = el('div', 'tools-row');
    row.append(el('span', 'tools-key', label));
    if (names?.length) {
      const list = el('ul');
      for (const name of names) list.append(el('li', '', name));
      row.append(list);
    } else row.append(el('span', 'tools-empty', empty));
    parent.append(row);
  };
  const count = (n, one, plural) => n + ' ' + (n === 1 ? one : plural);
  let setup = null;
  if (!models.length && setupUrl) {
    setup = el('a', 'launch launch-primary tools-setup', 'Anbieter in T3 einrichten ↗');
    setup.href = setupUrl;
    setup.target = '_blank';
    setup.rel = 'noopener noreferrer';
    setup.title = 'T3-Einrichtung in einem neuen Tab öffnen';
  }
  const providers = section('Anbieter', count(models.filter(m => !m.isHidden).length, 'Modell', 'Modelle'), setup);
  if (!info.providers.length) providers.append(el('p', 'tools-empty', 'Noch kein Anbieter aktiviert.'));
  for (const provider of info.providers) {
    const names = models.filter(m => !m.isHidden && m.provider === provider.id).map(m => (m.favoriteIndex >= 0 ? '★ ' : '') + m.label);
    const symbol = provider.id === 'codex' ? 'code' : provider.id === 'claudeAgent' ? 'spark' :
      provider.id === 'antigravity' ? 'orbit' : 'layers';
    const line = count(names.length, 'Modell', 'Modelle') +
      (provider.skills?.length ? ' · ' + count(provider.skills.length, 'Skill', 'Skills') : '');
    const content = disclosure(providers, 'provider:' + provider.id, provider.label, line, symbol, !!provider.ready);
    entries(content, 'Modelle', names, 'Keine verfügbar');
    entries(content, 'Skills', provider.skills, 'Von T3 keine gemeldet');
  }

  const inventory = info.inventory || [];
  const shared = inventory.find(item => item.scope === 'Gemeinsam für alle Projekte');
  const showScope = (parent, item) => {
    if (item.skills.length) entries(parent, 'Skills', item.skills);
    if (item.mcp.length) entries(parent, 'MCP-Server', item.mcp);
    if (item.rules.length) entries(parent, 'Regeldateien', item.rules);
  };
  if (shared) showScope(section(shared.scope), shared);

  const settings = section('Regeln und Konfiguration');
  const gateway = info.gateway;
  const defaults = disclosure(settings, 'settings', 'T3-Vorgaben',
    gateway ? 'MCP-Gateway ' + (gateway.enabled ? 'aktiv' : 'inaktiv') : 'MCP-Gateway · Status unbekannt', 'sliders');
  entries(defaults, 'Anweisungen', info.tools?.rules);
  entries(defaults, 'MCP in T3', info.tools?.mcp?.map(s => s.name + (s.enabled ? '' : ' (inaktiv)')),
    info.tools?.mcp ? 'Keine Server konfiguriert' : 'Status nicht verfügbar');
  entries(defaults, 'Im Gateway', gateway?.servers, gateway ? 'Keine Server konfiguriert' : 'Status nicht verfügbar');
  for (const item of inventory) {
    if (item === shared) continue;
    const total = item.rules.length + item.skills.length + item.mcp.length;
    const panel = disclosure(settings, 'scope:' + item.scope, item.scope, count(total, 'Eintrag', 'Einträge'), 'folder');
    showScope(panel, item);
  }
  if (!inventory.length) settings.append(el('p', 'tools-empty', 'Keine lokalen Einträge gefunden.'));
  return body;
}
