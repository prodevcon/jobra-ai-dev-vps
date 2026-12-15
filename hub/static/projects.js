/**
 * Project labels, badges, search and ordering for the Hub catalog.
 * Shared ordering and favourites come from the hub; only display preferences live locally.
 * DOM rendering uses textContent for all project/API data, never dynamic HTML.
 * @typedef {Object} HubProject
 * @property {string} id Folder-relative ID, e.g. G1/p01.
 * @property {string} group
 * @property {string} name
 * @property {{title?:string, linked:boolean, color?:string, monogram?:string, emoji?:string}} [t3]
 * @property {{background:string, text:string}} [badge] Initials from the generated project icon.
 * @property {number|null} [changedAt] Latest relevant worktree file time in milliseconds.
 */

const title = name => name.split(/[-_]/).filter(Boolean).map(word => word.charAt(0).toUpperCase() + word.slice(1)).join(' ');
// Keep folder IDs in routes, sorting and API requests. Translate only visible labels.
const groupNamesById = new Map([['client_01', 'Kunde 01'], ['client_02', 'Kunde 02'], ['projekte', 'Projekte']]);
const projectNamesById = new Map([['client_01/project_a', 'Projekt A'], ['client_02/project_b', 'Projekt B']]);
/** Return the visible group name for a catalog folder. */
export const groupLabel = group => groupNamesById.get(group) ?? group;
/** Return the project title without changing the checkout ID. */
export const projectLabel = project => project.t3?.title ?? projectNamesById.get(project.id) ?? title(project.name);

// T3 uses a brighter swatch for each dot than for text on a light background.
const projectColors = new Map(Object.entries({
  gray:   { ink:'#4b5563', dot:'#6a7282' }, red:    { ink:'#dc2626', dot:'#fb2c36' },
  orange: { ink:'#c2410c', dot:'#ff6900' }, amber:  { ink:'#b45309', dot:'#fe9a00' },
  yellow: { ink:'#a16207', dot:'#efb100' }, lime:   { ink:'#4d7c0f', dot:'#7ccf00' },
  green:  { ink:'#15803d', dot:'#00c950' }, emerald:{ ink:'#047857', dot:'#00bc7d' },
  teal:   { ink:'#0f766e', dot:'#00bba7' }, cyan:   { ink:'#0e7490', dot:'#00b8db' },
  sky:    { ink:'#0369a1', dot:'#00a6f4' }, blue:   { ink:'#2563eb', dot:'#2b7fff' },
  indigo: { ink:'#4f46e5', dot:'#615fff' }, violet: { ink:'#7c3aed', dot:'#8e51ff' },
  purple: { ink:'#9333ea', dot:'#ad46ff' }, fuchsia:{ ink:'#c026d3', dot:'#e12afb' },
  pink:   { ink:'#db2777', dot:'#f6339a' }, rose:   { ink:'#e11d48', dot:'#ff2056' },
}));

/** Only a T3 swatch or the verified background of a generated icon may color a dot. */
export function projectDotColor(project) {
  if (!project || project.t3?.emoji) return null;
  const background = project.badge?.background;
  return projectColors.get(project.t3?.color)?.dot ?? (/^#[a-f0-9]{6}$/i.test(background) ? background : null);
}

/** Keep each group marker independent of the order of its member projects. */
export function projectGroups(projects) {
  const groups = new Map();
  for (const project of projects) {
    const color = projectDotColor(project);
    const group = groups.get(project.group);
    if (!group) groups.set(project.group, { count: 1, color });
    else {
      group.count++;
      if (group.color !== color) group.color = null;
    }
  }
  return groups;
}

/** Set the existing dot without adding a second icon beside the project name. */
export function decorateProjectDot(node, project, allowEmoji = true) {
  const color = projectDotColor(project);
  if (color) {
    node.style.setProperty('--group-accent', color);
    node.style.setProperty('--group-ink', 'var(--text-secondary)');
  } else if (allowEmoji && project?.t3?.emoji) decorateProject(node, project);
}

/** Prefer an explicit T3 choice, then the checkout badge, then initials for known T3 projects. */
export function projectBadge(project) {
  const t3 = project?.t3, badge = project?.badge;
  if (t3?.emoji) return { text: t3.emoji, kind: 'emoji' };
  const selected = projectColors.get(t3?.color)?.ink;
  const background = projectDotColor(project);
  if (!selected && background) return { text: badge.text, color: background, kind: 'solid' };
  if (!t3) return null;
  const name = projectLabel(project).normalize('NFKC');
  const parts = name.match(/[\p{L}\p{N}]+/gu) || ['P'];
  const initials = Array.from(parts[0])[0] + (parts.length > 1 ? Array.from(parts.at(-1))[0] : Array.from(parts[0]).at(-1));
  let index = 0;
  for (const char of name.toLowerCase()) index = (31 * index + char.codePointAt(0)) % projectColors.size;
  return { text: t3.monogram || initials.toUpperCase(), color: selected || [...projectColors.values()][index].ink, kind: 'tint' };
}

/** Render text only. The repository's SVG markup and arbitrary URLs never enter the DOM. */
export function decorateProject(node, project) {
  const badge = projectBadge(project);
  if (!badge) return;
  const mark = document.createElement('span');
  mark.className = 'project-badge project-badge-' + badge.kind;
  mark.setAttribute('aria-hidden', 'true');
  mark.textContent = badge.text;
  if (badge.color) mark.style.setProperty('--badge-color', badge.color);
  node.prepend(mark);
}

/** Show the canonical checkout and explain the T3 alias only for verified links. */
export function projectPaths(project) {
  const path = '/data/projects/' + project.id;
  const alias = project.t3?.linked ? '/data/work-state/t3/projects/' + project.name : null;
  return { path, tooltip: alias ? path + '\nT3-Verknüpfung: ' + alias : path };
}

/** Return a new array; unranked projects retain catalog order after ranked projects.
 * @param {HubProject[]} projects
 * @param {string[]} [order=[]]
 * @returns {HubProject[]}
 */
export function orderedProjects(projects, order = []) {
  const rank = new Map(order.map((id, index) => [id, index]));
  return [...projects].sort((a, b) => (rank.get(a.id) ?? Infinity) - (rank.get(b.id) ?? Infinity));
}
/** Reorder visible IDs in their existing slots, preserving hidden projects' positions.
 * @param {string[]} order Full order, including hidden IDs.
 * @param {string[]} visible Ordered filtered subset.
 * @param {string} source
 * @param {string} target
 * @param {boolean} [after=false]
 * @returns {string[]} New full order; inputs are not mutated.
 */
export function moveVisible(order, visible, source, target, after = false) {
  if (source === target || !visible.includes(source) || !visible.includes(target)) return [...order];
  const moved = visible.filter(id => id !== source);
  moved.splice(moved.indexOf(target) + Number(after), 0, source);
  const selected = new Set(visible);
  let index = 0;
  return order.map(id => selected.has(id) ? moved[index++] : id);
}
/**
 * Match every search term and apply the order for the selected view.
 * @param {HubProject[]} projects Current catalog snapshot.
 * @param {object} filters Group, search text, view flags and shared ordering lists.
 * @returns {HubProject[]} Recent projects require a timestamp and sort newest first.
 */
export function filterProjects(projects, { group = '', favoritesOnly = false, favorites = [], recentOnly = false, query = '', projectOrder = [], favoriteOrder = [] }) {
  const words = query.toLocaleLowerCase('de').trim().split(/\s+/).filter(Boolean);
  const favoriteSet = favoritesOnly ? new Set(favorites) : null;
  const filtered = projects.filter(p => {
    if ((recentOnly && !Number.isFinite(p.changedAt)) || (group && p.group !== group) || (favoriteSet && !favoriteSet.has(p.id))) return false;
    if (!words.length) return true;
    const haystack = (projectPaths(p).tooltip + ' ' + groupLabel(p.group) + ' ' + projectLabel(p)).toLocaleLowerCase('de');
    return words.every(word => haystack.includes(word));
  });
  return recentOnly ? filtered.sort((a, b) => b.changedAt - a.changedAt || a.id.localeCompare(b.id)) : orderedProjects(filtered, favoritesOnly ? favoriteOrder : projectOrder);
}
