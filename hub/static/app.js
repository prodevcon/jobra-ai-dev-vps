import { element } from './ui.js';
import { createTaskBoard } from './board.js';
import {
  decorateProject, decorateProjectDot, filterProjects, groupLabel, moveVisible,
  orderedProjects, projectGroups, projectLabel, projectPaths,
} from './projects.js';

/**
 * Coordinate navigation, the project catalog and the task board.
 * @typedef {Object} HubRoute
 * @property {'projects'|'tasks'|'running'|'archive'} section
 * @property {string} group
 * @property {boolean} favoritesOnly
 * @property {boolean} recentOnly
 * @property {string} query
 * @property {'grid'|'list'|null} view
 * @property {string} project Exact task list project ID; empty means all projects.
 */
const DATE_TIME_FMT = new Intl.DateTimeFormat('de', { dateStyle: 'short', timeStyle: 'short' });
const TIME_FMT = new Intl.DateTimeFormat('de', { hour: '2-digit', minute: '2-digit' });

function viewPreference(value, fallback = 'grid') {
  return ['grid', 'list'].includes(value) ? value : fallback;
}
function navPreference(value, fallback = 'open') {
  return ['open', 'collapsed'].includes(value) ? value : fallback;
}
/** Decode a shareable route without reading browser globals; malformed routes reset safely.
 * @param {string} [hash='']
 * @returns {HubRoute}
 */
export function routeFromHash(hash = '') {
  const route = { section: 'projects', group: '', favoritesOnly: false, recentOnly: false, query: '', view: null, project: '' };
  const [path, ...query] = hash.replace(/^#/, '').split('?');
  if (path === '/tasks') route.section = 'tasks';
  else if (path === '/tasks/running') route.section = 'running';
  else if (path === '/tasks/archive') route.section = 'archive';
  else if (path === '/projects/recent') route.recentOnly = true;
  else if (path === '/projects/favorites') route.favoritesOnly = true;
  else if (path.startsWith('/projects/group/')) {
    try {
      const group = decodeURIComponent(path.slice('/projects/group/'.length));
      if (!group || group === '.' || group === '..' || /[/\u0000-\u001f\u007f]/.test(group)) return route;
      route.group = group;
    } catch { return route; }
  } else if (path && path !== '/projects') return route;
  const params = new URLSearchParams(query.join('?'));
  route.query = params.get('q') || '';
  if (['archive', 'running'].includes(route.section)) route.project = params.get('project') || '';
  route.view = ['grid', 'list'].includes(params.get('view')) ? params.get('view') : null;
  return route;
}
/** Serialize navigation state; task list filters never leak into the working board.
 * @param {Partial<HubRoute>} route
 * @returns {string}
 */
export function hashFromRoute({ section = 'projects', group = '', favoritesOnly = false, recentOnly = false, query = '', view = null, project = '' }) {
  const path = section === 'tasks' ? '/tasks' : ['archive', 'running'].includes(section) ? '/tasks/' + section : recentOnly ? '/projects/recent' : favoritesOnly ? '/projects/favorites' : group ? '/projects/group/' + encodeURIComponent(group) : '/projects';
  const params = new URLSearchParams();
  if (query) params.set('q', query);
  if (['archive', 'running'].includes(section) && project) params.set('project', project);
  if (section !== 'tasks' && ['grid', 'list'].includes(view)) params.set('view', view);
  return '#' + path + (params.size ? '?' + params.toString() : '');
}

/** Plain HTTP is only valid between the two loopback ports of a local install. */
export function validT3Url(url, page) {
  if (typeof url !== 'string') return false;
  if (/^https:\/\/[a-zA-Z0-9.-]+(:\d+)?\/?$/.test(url)) return true;
  const local = /^http:\/\/t3\.localhost:([1-9]\d{3,4})$/.exec(url);
  return page.protocol === 'http:' && page.hostname === '127.0.0.1' && !!local &&
    Number(local[1]) >= 1024 && Number(local[1]) <= 65535 && local[1] !== page.port;
}

/**
 * T3 skips automatic onboarding once demo projects exist. Use its explicit
 * welcome route until T3 supplies a model. A deliberately hidden model
 * still counts as installed, and outages must not trigger onboarding.
 * @param {string} origin Validated T3 origin.
 * @param {object} [snapshot] Latest Hub board and model catalog.
 * @param {{setup?: boolean, credential?: string}} [options] Explicit setup or one-time pairing.
 * @returns {string} T3 consumes pairing credentials from the fragment on both routes.
 */
export function t3EntryUrl(origin, snapshot, { setup = false, credential } = {}) {
  const needsSetup = snapshot?.t3?.online && snapshot.models?.length === 0;
  const path = setup || needsSetup ? '/welcome' : credential ? '/pair' : '/';
  const url = new URL(path, origin);
  if (credential) url.hash = 'token=' + encodeURIComponent(credential);
  return url.href;
}

if (typeof document !== 'undefined') {
  const byId = id => document.getElementById(id);
  const state = { projects: [], group: '', favoritesOnly: false, recentOnly: false, query: '', favorites: [], projectOrder: [], favoriteOrder: [], groupOrder: [], revision: 0, orderReady: false, view: 'grid', loaded: false, section: 'projects', taskQuery: '', runningQuery: '', archiveQuery: '', listProjects: { running: '', archive: '' }, runningView: 'list', archiveView: 'list', connectionFailed: false };
  const queryKey = section => ({ tasks: 'taskQuery', running: 'runningQuery', archive: 'archiveQuery' })[section] || 'query';
  const viewKey = section => ({ archive: 'archiveView', running: 'runningView' })[section] || 'view';
  const viewStorage = section => ({ archive: 'hub-archive-view', running: 'hub-running-view' })[section] || 'hub-project-view';
  const board = createTaskBoard();
  /** One page-wide connection notice; catalog polls cannot hide board failures. */
  function updateAnnouncement() {
    const taskArea = state.section !== 'projects';
    const message = taskArea && board.connectionFailed()
      ? 'Aufgaben momentan nicht erreichbar. Der zuletzt geladene Stand bleibt sichtbar.'
      : state.connectionFailed ? 'Der Hub ist gerade nicht erreichbar. Die zuletzt geladene Liste bleibt sichtbar.' : '';
    const notice = byId('error');
    notice.textContent = message; notice.hidden = !message;
  }
  new ResizeObserver(entries => {
    document.documentElement.style.setProperty('--announcement-height', entries[0].target.getBoundingClientRect().height + 'px');
  }).observe(byId('error'));

  let boardActive = false;
  const defaultProjectView = window.matchMedia('(max-width: 750px)').matches ? 'list' : 'grid';
  state.view = defaultProjectView;
  try { state.view = viewPreference(localStorage.getItem('hub-project-view'), defaultProjectView); } catch { /* Keep viewport default. */ }
  for (const section of ['archive', 'running']) {
    try { state[viewKey(section)] = viewPreference(localStorage.getItem(viewStorage(section)), 'list'); } catch { /* Default list. */ }
  }
  let toastTimer, loading = false, saving = false, dragged = null, lastEntriesJson = '';
  let toneMap = new Map(), toneProjectsRef = null;
  const orderApi = '/api/order';
  function toast(message) {
    clearTimeout(toastTimer); byId('toast').textContent = message; byId('toast').hidden = false;
    toastTimer = setTimeout(() => { byId('toast').hidden = true; }, 2500);
  }
  function clearDrag() {
    dragged = null;
    for (const card of document.querySelectorAll('.card')) card.classList.remove('dragging', 'drop-before', 'drop-after');
  }
  function receiveOrder(data) {
    if (!Number.isInteger(data.revision) || !Array.isArray(data.projectOrder) || !Array.isArray(data.favoriteOrder) || !Array.isArray(data.favorites)) throw new Error('invalid order');
    state.projectOrder = data.projectOrder; state.favoriteOrder = data.favoriteOrder; state.favorites = data.favorites;
    state.groupOrder = Array.isArray(data.groupOrder) ? data.groupOrder : [];
    state.revision = data.revision; state.orderReady = true;
  }
  /** Save with the observed revision; a 409 loads the newer state instead of overwriting another device. */
  async function saveOrder(changes, success) {
    const payload = { revision: state.revision, ...changes };
    saving = true; render();
    try {
      const response = await fetch(orderApi, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload), signal: AbortSignal.timeout(10000) });
      if (response.status === 409) {
        receiveOrder(await response.json());
        toast('Projekte oder Reihenfolge geändert. Bitte erneut versuchen.');
        setTimeout(refresh, 0);
        return false;
      }
      if (!response.ok) throw new Error('save failed');
      receiveOrder(await response.json());
      if (success) toast(success);
      return true;
    } catch { toast('Konnte nicht gespeichert werden. Bitte erneut versuchen.'); return false; }
    finally { saving = false; render(); }
  }
  async function toggleFavorite(id) {
    if (!state.orderReady || saving) { toast(saving ? 'Wird gerade gespeichert …' : 'Favoriten momentan nicht erreichbar'); return; }
    const favorite = state.favorites.includes(id);
    await saveOrder({ favorite: { id, selected: !favorite } },
      favorite ? 'Aus Favoriten entfernt' : 'Zu Favoriten hinzugefügt');
    const replacement = [...document.querySelectorAll('.star')].find(b => b.dataset.project === id);
    (replacement || byId('favorites')).focus({ preventScroll: true });
  }
  async function reorder(source, target, after = false) {
    if (state.recentOnly || !state.orderReady || saving || source === target) return;
    const visible = filterProjects(state.projects, state).map(p => p.id);
    const key = state.favoritesOnly ? 'favoriteOrder' : 'projectOrder';
    const complete = orderedProjects(state.projects, state[key]).map(p => p.id);
    const next = moveVisible(complete, visible, source, target, after);
    if (JSON.stringify(next) === JSON.stringify(complete)) return;
    byId('order-status').textContent = 'Reihenfolge wird gespeichert …';
    try { await saveOrder({ [key]: next }, 'Reihenfolge gespeichert'); }
    finally {
      byId('order-status').textContent = '';
      const handle = [...document.querySelectorAll('.drag-handle')].find(b => b.dataset.project === source);
      handle?.focus({ preventScroll: true });
    }
  }
  function moveOne(id, direction) {
    const visible = filterProjects(state.projects, state).map(p => p.id);
    const target = visible[visible.indexOf(id) + direction];
    if (target) void reorder(id, target, direction > 0);
  }
  function addReordering(card, top, id, position, total) {
    if (state.recentOnly) return;
    const controls = element('div', 'reorder-controls');
    const handle = element('button', 'drag-handle', '⠿'); handle.type = 'button'; handle.dataset.project = id;
    handle.disabled = saving || !state.orderReady; handle.draggable = !handle.disabled;
    handle.title = 'Ziehen zum Sortieren · Pfeiltasten hoch/runter';
    handle.setAttribute('aria-label', 'Projekt verschieben, Position ' + (position + 1) + ' von ' + total);
    handle.addEventListener('keydown', event => {
      if (['ArrowUp', 'ArrowDown'].includes(event.key)) {
        event.preventDefault(); moveOne(id, event.key === 'ArrowUp' ? -1 : 1);
      }
    });
    handle.addEventListener('dragstart', event => {
      if (saving || !state.orderReady) { event.preventDefault(); return; }
      dragged = id; event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', id);
      event.dataTransfer.setDragImage(card, 20, 20); card.classList.add('dragging');
    });
    handle.addEventListener('dragend', clearDrag);
    controls.append(handle);
    for (const [direction, symbol, label] of [[-1, '↑', 'Nach vorne'], [1, '↓', 'Nach hinten']]) {
      const button = element('button', 'move-one', symbol); button.type = 'button'; button.title = label;
      button.setAttribute('aria-label', label); button.disabled = handle.disabled || (direction < 0 ? position === 0 : position === total - 1);
      button.addEventListener('click', () => moveOne(id, direction)); controls.append(button);
    }
    function after(event) {
      const rect = card.getBoundingClientRect();
      return state.view === 'list' || byId('cards').clientWidth < rect.width * 1.5
        ? event.clientY > rect.top + rect.height / 2 : event.clientX > rect.left + rect.width / 2;
    }
    card.addEventListener('dragover', event => {
      if (!dragged || dragged === id || saving) return;
      event.preventDefault(); event.dataTransfer.dropEffect = 'move';
      for (const other of document.querySelectorAll('.drop-before,.drop-after')) other.classList.remove('drop-before', 'drop-after');
      card.classList.add(after(event) ? 'drop-after' : 'drop-before');
    });
    card.addEventListener('dragleave', event => {
      if (!card.contains(event.relatedTarget)) card.classList.remove('drop-before', 'drop-after');
    });
    card.addEventListener('drop', event => {
      if (!dragged || saving) return;
      event.preventDefault(); const source = dragged, insertAfter = after(event); clearDrag();
      void reorder(source, id, insertAfter);
    });
    top.append(controls);
  }
  const mobileMenu = window.matchMedia('(max-width: 750px)');
  function setMenuOpen(open, restoreFocus = true) {
    const wasOpen = byId('menu-toggle').getAttribute('aria-expanded') === 'true';
    open = mobileMenu.matches && open;
    byId('sidebar-content').hidden = mobileMenu.matches && !open;
    byId('menu-toggle').setAttribute('aria-expanded', String(open));
    byId('menu-toggle').setAttribute('aria-label', open ? 'Navigation schließen' : 'Navigation öffnen');
    byId('menu-backdrop').hidden = !open;
    document.body.classList.toggle('menu-open', open);
    if (wasOpen && !open && restoreFocus && mobileMenu.matches) byId('menu-toggle').focus({ preventScroll: true });
  }
  byId('menu-toggle').addEventListener('click', () => setMenuOpen(byId('menu-toggle').getAttribute('aria-expanded') !== 'true'));
  byId('menu-backdrop').addEventListener('click', () => setMenuOpen(false));
  byId('sidebar').addEventListener('focusout', event => {
    if (event.relatedTarget && !byId('sidebar').contains(event.relatedTarget)) setMenuOpen(false, false);
  });
  mobileMenu.addEventListener('change', () => setMenuOpen(false, false));
  setMenuOpen(false, false);
  function setNavCollapsed(collapsed, persist = true) {
    document.body.classList.toggle('nav-collapsed', collapsed);
    const toggle = byId('nav-collapse'), label = collapsed ? 'Navigation ausklappen' : 'Navigation einklappen';
    toggle.setAttribute('aria-expanded', String(!collapsed)); toggle.setAttribute('aria-label', label); toggle.title = label;
    toggle.firstElementChild.textContent = collapsed ? '»' : '«';
    if (!persist) return;
    try { localStorage.setItem('hub-nav', collapsed ? 'collapsed' : 'open'); } catch { toast('Navigation gilt nur für diese Sitzung'); }
  }
  let storedNav = 'open';
  try { storedNav = navPreference(localStorage.getItem('hub-nav')); } catch { /* Keep the full navigation. */ }
  setNavCollapsed(storedNav === 'collapsed', false);
  byId('nav-collapse').addEventListener('click', () => setNavCollapsed(!document.body.classList.contains('nav-collapsed')));
  let appliedHash, routeSaveTimer = null;
  function saveRoute(replace = false) {
    clearTimeout(routeSaveTimer);
    routeSaveTimer = null;
    const hash = hashFromRoute({ ...state, project: state.listProjects[state.section], query: state[queryKey(state.section)], view: state.section === 'tasks' ? null : state[viewKey(state.section)] });
    if (window.location.hash !== hash) {
      try { window.history[replace ? 'replaceState' : 'pushState'](null, '', hash); } catch { /* Ignore browser history rate limits. */ }
    }
    appliedHash = hash;
  }
  /** Coalesce search edits into the current history entry so Back restores the previous view. */
  function scheduleRouteReplace() {
    clearTimeout(routeSaveTimer);
    routeSaveTimer = setTimeout(() => saveRoute(true), 150);
  }
  function loadRoute() {
    if (appliedHash === window.location.hash) return;
    const route = routeFromHash(window.location.hash);
    setMenuOpen(false, false); clearDrag();
    if (byId('help').open) byId('help').close();
    board.closeDialogs();
    state.section = route.section; state.group = route.group;
    state.favoritesOnly = route.favoritesOnly; state.recentOnly = route.recentOnly;
    state[queryKey(route.section)] = route.query;
    if (route.section in state.listProjects) state.listProjects[state.section] = route.project;
    if (route.view && route.section !== 'tasks') state[viewKey(route.section)] = route.view;
    if (state.loaded && state.group && !state.projects.some(p => p.group === state.group)) state.group = '';
    byId('search').value = route.query;
    saveRoute(true); render();
  }
  window.addEventListener('popstate', loadRoute);
  window.addEventListener('hashchange', loadRoute);
  function select(group = '', favoritesOnly = false, recentOnly = false) {
    setMenuOpen(false); clearDrag(); state.section = 'projects'; state.group = group; state.favoritesOnly = favoritesOnly; state.recentOnly = recentOnly;
    byId('search').value = state.query; saveRoute(); render(); window.scrollTo(0, 0);
  }
  function selectTasks(section = 'tasks') {
    setMenuOpen(false); clearDrag(); state.section = section;
    byId('search').value = state[queryKey(section)]; saveRoute(); render(); window.scrollTo(0, 0);
  }
  /** Group names in the shared navigation order; unranked groups follow alphabetically. */
  function groupNames() {
    const rank = new Map(state.groupOrder.map((group, index) => [group, index]));
    return [...new Set(state.projects.map(p => p.group))].sort((a, b) =>
      (rank.has(a) ? rank.get(a) : Infinity) - (rank.has(b) ? rank.get(b) : Infinity) || a.localeCompare(b));
  }
  /** Colour slot G1..G7 by alphabetical group position, stable across reorderings. */
  function tone(group) {
    if (toneProjectsRef !== state.projects) {
      toneProjectsRef = state.projects;
      toneMap = new Map();
      const sorted = [...new Set(state.projects.map(p => p.group))].sort();
      for (let i = 0; i < sorted.length; i++) toneMap.set(sorted[i], String(i % 7));
    }
    return toneMap.get(group) ?? '0';
  }
  const shortName = group => group.match(/ (\d+)$/)?.[1] || group.slice(0, 3).toLocaleUpperCase('de');
  let draggedGroup = null;
  async function reorderGroup(source, target, after) {
    if (!state.orderReady || saving || source === target) return;
    const complete = groupNames(), next = complete.filter(g => g !== source);
    next.splice(next.indexOf(target) + (after ? 1 : 0), 0, source);
    if (next.join('\n') === complete.join('\n')) return;
    await saveOrder({ groupOrder: next }, 'Reihenfolge der Bereiche gespeichert');
    renderGroups(); render();
  }
  function renderGroups() {
    const groups = projectGroups(state.projects);
    byId('groups').replaceChildren(...groupNames().map(group => {
      const button = element('button', 'nav-item'); button.type = 'button'; button.dataset.group = group; button.dataset.tone = tone(group);
      button.setAttribute('aria-pressed', 'false');
      const label = groupLabel(group);
      const { count, color } = groups.get(group);
      const marker = element('span', 'group-marker');
      if (color) marker.style.setProperty('--group-accent', color);
      const text = element('span'); text.append(marker, element('span', 'nav-text', label)); button.title = label;
      const short = element('span', 'nav-short', shortName(label));
      short.setAttribute('aria-hidden', 'true'); text.append(short);
      button.setAttribute('aria-label', label);
      button.append(text, element('span', 'count', String(count)));
      button.addEventListener('click', () => select(group));
      // Drag and drop without visible handle; the order is shared for all devices.
      button.draggable = state.orderReady && !saving;
      button.addEventListener('dragstart', event => {
        if (saving || !state.orderReady) { event.preventDefault(); return; }
        draggedGroup = group; event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', group);
      });
      button.addEventListener('dragend', () => { draggedGroup = null; for (const b of document.querySelectorAll('#groups .nav-item')) b.classList.remove('drop-before', 'drop-after'); });
      const after = event => event.clientY > button.getBoundingClientRect().top + button.offsetHeight / 2;
      button.addEventListener('dragover', event => {
        if (!draggedGroup || draggedGroup === group || saving) return;
        event.preventDefault(); event.dataTransfer.dropEffect = 'move';
        button.classList.toggle('drop-after', after(event)); button.classList.toggle('drop-before', !after(event));
      });
      button.addEventListener('dragleave', () => button.classList.remove('drop-before', 'drop-after'));
      button.addEventListener('drop', event => {
        if (!draggedGroup) return;
        event.preventDefault(); const source = draggedGroup, insertAfter = after(event); draggedGroup = null;
        void reorderGroup(source, group, insertAfter);
      });
      return button;
    }));
  }
  function render() {
    const tasksView = state.section === 'tasks', running = state.section === 'running', archive = state.section === 'archive';
    const taskArea = state.section !== 'projects', activeView = state[viewKey(state.section)];
    const shown = filterProjects(state.projects, state);
    byId('cards').hidden = taskArea; byId('board').hidden = !taskArea;
    document.querySelector('.view-switch').hidden = tasksView;
    if (boardActive !== taskArea) { boardActive = taskArea; board.setActive(taskArea); }
    byId('cards').classList.toggle('list-view', activeView === 'list');
    for (const view of ['grid', 'list']) byId('view-' + view).setAttribute('aria-pressed', String(activeView === view));
    byId('workspace-section').textContent = archive ? 'Aufgaben-Archiv' : running ? 'In Arbeit' : taskArea ? 'Alle Aufgaben' : 'Projekte';
    byId('search').placeholder = archive ? 'Archiv durchsuchen …' : taskArea ? 'Aufgabe suchen …' : 'Projekt suchen …';
    byId('search').setAttribute('aria-label', archive ? 'Archiv durchsuchen' : taskArea ? 'Aufgaben durchsuchen' : 'Projekte durchsuchen');
    for (const id of ['refresh', 'updated', 'order-status', 'catalog-note']) byId(id).hidden = taskArea;
    updateAnnouncement();
    const count = state.projects.length;
    const favoriteSet = new Set(state.favorites);
    const groupSet = new Set();
    let recentCount = 0, favoriteCount = 0;
    for (const p of state.projects) {
      groupSet.add(p.group);
      if (Number.isFinite(p.changedAt)) recentCount++;
      if (favoriteSet.has(p.id)) favoriteCount++;
    }
    byId('all-count').textContent = count;
    byId('recent-count').textContent = recentCount;
    byId('favorite-count').textContent = favoriteCount;
    byId('summary').textContent = state.group || state.favoritesOnly || state.recentOnly || state.query
      ? shown.length + (shown.length === 1 ? ' Projekt' : ' Projekte')
      : count + ' Projekte in ' + groupSet.size + ' Bereichen';
    byId('shown-count').textContent = shown.length + (shown.length === 1 ? ' Projekt' : ' Projekte');
    if (!state.loaded) {
      // Before the first catalog response, counts are unknown, not zero.
      for (const id of ['all-count', 'recent-count', 'favorite-count']) byId(id).textContent = '–';
      byId('summary').textContent = state.connectionFailed ? 'Projektliste nicht erreichbar' : 'Projektordner werden geladen …';
      byId('shown-count').textContent = '';
    }
    byId('heading').textContent = state.recentOnly ? 'Zuletzt bearbeitet' : state.favoritesOnly ? 'Meine Favoriten' : groupLabel(state.group) || 'Alle Projekte';
    for (const button of document.querySelectorAll('.nav-item')) {
      const selected = taskArea ? button.id === state.section + '-nav' : button.id === 'all-projects' ? !state.group && !state.favoritesOnly && !state.recentOnly :
        button.id === 'recent' ? state.recentOnly :
        button.id === 'favorites' ? state.favoritesOnly : button.dataset.group === state.group;
      button.classList.toggle('active', selected); button.setAttribute('aria-pressed', String(selected));
    }
    if (taskArea) {
      byId('heading').textContent = byId('workspace-section').textContent;
      byId('empty').hidden = true; byId('cards').setAttribute('aria-busy', 'false');
      board.show({ mode: tasksView ? 'board' : state.section, query: state[queryKey(state.section)], view: activeView, project: state.listProjects[state.section] });
      byId('summary').textContent = board.summary(); byId('shown-count').textContent = board.shownCount();
      return;
    }
    const cards = shown.map((p, position) => {
      const label = projectLabel(p);
      const card = element('article', 'card'); card.dataset.group = p.group; card.dataset.tone = tone(p.group); card.dataset.project = p.id;
      const top = element('div', 'card-top');
      const favorite = favoriteSet.has(p.id), star = element('button', 'star', favorite ? '★' : '☆');
      star.type = 'button'; star.dataset.project = p.id;
      star.setAttribute('aria-label', label + (favorite ? ' aus Favoriten entfernen' : ' zu Favoriten hinzufügen'));
      star.setAttribute('aria-pressed', String(favorite));
      star.addEventListener('click', () => { void toggleFavorite(p.id); });
      const tag = element('span', 'tag', groupLabel(p.group));
      decorateProjectDot(tag, p, false);
      top.append(tag);
      addReordering(card, top, p.id, position, shown.length);
      top.append(star);
      const { path, tooltip } = projectPaths(p);
      const name = element('h2', '', label), location = element('p', 'project-path', path);
      decorateProject(name, p);
      location.title = tooltip;
      if (state.recentOnly) {
        const edited = element('time', 'modified-at', 'Bearbeitet: ' + DATE_TIME_FMT.format(p.changedAt));
        edited.dateTime = new Date(p.changedAt).toISOString();
        location.append(document.createElement('br'), edited);
      }
      const actions = element('div', 'card-actions');
      const newTask = element('button', 'launch', '+ Aufgabe'); newTask.type = 'button';
      newTask.title = 'Neue Aufgabe für ' + label;
      newTask.addEventListener('click', () => board.openNew(p.id)); actions.append(newTask);
      if (state.t3Url) {
        const link = element('a', 'launch', 'T3 ↗'); link.href = state.t3Url; link.target = '_blank'; link.rel = 'noopener noreferrer';
        link.title = 'T3 in einem neuen Tab öffnen'; actions.append(link);
      }
      card.append(top, name, location, actions); return card;
    });
    byId('cards').replaceChildren(...cards);
    byId('empty').hidden = !state.loaded || shown.length !== 0;
    const empty = !count && !state.query && !!t3Origin;
    byId('empty-heading').textContent = empty ? 'Keine aktiven Projekte im Hub' : 'Keine Treffer';
    byId('empty-projects').hidden = !empty;
    byId('reset').hidden = empty;
    byId('empty-text').textContent = empty
      ? projectHint()
      : state.recentOnly && !state.query ? 'Noch keine Projektdateien mit Änderungszeit.' : state.favoritesOnly && !state.query ? 'Markiere Projekte mit dem Stern, um sie hier zu sammeln.' : 'Kein Projekt passt zu deiner Suche.';
  }
  /** Keep the catalog usable if shared ordering fails. Skip updates during a save or drag. */
  async function refresh() {
    if (loading || saving || dragged) return;
    loading = true; byId('refresh').disabled = true;
    const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 10000);
    try {
      // Fetch catalog and order in parallel to avoid a sequential waterfall.
      const [catalogResult, orderResult] = await Promise.allSettled([
        fetch('/api/catalog', { cache: 'no-store', signal: controller.signal }).then(r => {
          if (!r.ok) throw new Error('unavailable');
          return r.json();
        }),
        fetch(orderApi, { cache: 'no-store', signal: controller.signal }).then(r => {
          if (!r.ok) throw new Error('order unavailable');
          return r.json();
        }),
      ]);
      if (catalogResult.status !== 'fulfilled') throw catalogResult.reason;
      const data = catalogResult.value;
      if (!Array.isArray(data.entries)) throw new Error('invalid');
      let orderChanged = false;
      if (orderResult.status === 'fulfilled') {
        try {
          if (!saving && !dragged) {
            const order = orderResult.value;
            orderChanged = !state.orderReady || order.revision !== state.revision;
            receiveOrder(order); byId('order-status').textContent = '';
          }
        } catch {
          if (!saving && !dragged) { orderChanged = state.orderReady; state.orderReady = false; byId('order-status').textContent = 'Sortierung momentan nicht erreichbar'; }
        }
      } else if (!saving && !dragged) {
        orderChanged = state.orderReady; state.orderReady = false; byId('order-status').textContent = 'Sortierung momentan nicht erreichbar';
      }
      if (saving || dragged) return;
      const entriesJson = JSON.stringify(data.entries);
      const changed = !state.loaded || orderChanged || entriesJson !== lastEntriesJson;
      lastEntriesJson = entriesJson;
      state.projects = data.entries; state.loaded = true;
      updateWelcome();
      state.connectionFailed = false; updateAnnouncement(); byId('connection').textContent = 'Verbunden';
      byId('connection-dot').classList.add('online');
      byId('updated').textContent = 'Aktualisiert um ' + TIME_FMT.format(data.scannedAt);
      if (changed) {
        if (state.group && !state.projects.some(p => p.group === state.group)) { state.group = ''; saveRoute(true); }
        renderGroups(); render();
      }
      byId('cards').setAttribute('aria-busy', 'false');
      if (!boardActive) void board.load();
    } catch {
      state.connectionFailed = true; updateAnnouncement(); byId('connection').textContent = 'Verbindung unterbrochen';
      byId('connection-dot').classList.remove('online');
      if (!state.loaded) byId('summary').textContent = 'Projektliste nicht erreichbar';
    } finally {
      clearTimeout(timer); loading = false; byId('refresh').disabled = false; byId('cards').setAttribute('aria-busy', 'false');
    }
  }
  const welcome = byId('welcome'), picker = byId('welcome-project');
  let t3Origin, introBoard, introduced = false, pickerProjects, welcomeTimer;
  try { introduced = localStorage.getItem('hub-intro') === 'done'; } catch { /* This visit only. */ }

  /** Distinguish an empty project list from a missing connection. */
  function projectHint() {
    if (introBoard?.t3?.online === false) return 'T3 ist momentan nicht erreichbar. Die Projektliste wird automatisch aktualisiert.';
    return 'Wähle in T3 „New project“ oder öffne mit „Add existing project“ ein Git-Projekt unter /data/projects/Bereich/Projekt. Kehre dann hierher zurück.';
  }

  /** Wait for both snapshots. Never interrupt an open editor or an existing board. */
  function updateWelcome(force = false) {
    if (!t3Origin) return;
    const entry = t3EntryUrl(t3Origin, introBoard);
    if (state.t3Url !== entry) {
      state.t3Url = entry;
      byId('open-ai').href = entry;
      byId('open-ai').hidden = false;
      if (state.section === 'projects') render();
    }
    if (byId('welcome-open').hidden) return;
    if (!welcome.open) {
      if (!force && (introduced || !state.loaded || !introBoard || introBoard.tasks.length || introBoard.archivedCount ||
          byId('help').open || board.dialogOpen())) return;
      welcome.showModal();
      welcomeTimer = setInterval(() => { if (!document.hidden) void board.load(); }, 6000);
    }
    if (pickerProjects !== state.projects) {
      pickerProjects = state.projects;
      const previous = picker.value;
      picker.replaceChildren(...state.projects.map(p => new Option(groupLabel(p.group) + ' · ' + projectLabel(p), p.id)));
      if (state.projects.some(p => p.id === previous)) picker.value = previous;
      else if (state.projects.some(p => p.id === 'client_01/project_a')) picker.value = 'client_01/project_a';
    }
    const count = introBoard?.models.filter(m => !m.isHidden).length || 0;
    const t3 = introBoard?.t3;
    const status = byId('welcome-model');
    if (count) status.textContent = count + (count === 1 ? ' Modell bereit' : ' Modelle bereit');
    else if (!t3?.online) status.textContent = 'Verbindung wird geprüft …';
    else if (introBoard.models.length) status.textContent = 'Alle Modelle in T3 ausgeblendet';
    else if (!t3.providers?.length) status.textContent = 'Noch kein Anbieter aktiviert';
    else status.textContent = 'Noch kein Modell bereit';
    picker.hidden = !picker.value;
    byId('welcome-create').hidden = !state.loaded || !!picker.value;
    byId('welcome-hint').textContent = !state.loaded ? 'Projektliste wird geladen …' : !picker.value
      ? projectHint()
      : 'Du erhältst einen bearbeitbaren Vorschlag mit Freigaben. Erst beim Start wird ein Modell aufgerufen.';
    const ready = count > 0 && !!picker.value;
    byId('welcome-refresh').hidden = ready;
    byId('welcome-task').disabled = !ready;
  }
  welcome.addEventListener('close', () => {
    clearInterval(welcomeTimer);
    introduced = true;
    try { localStorage.setItem('hub-intro', 'done'); } catch { /* This visit only. */ }
  });
  for (const id of ['welcome-close', 'welcome-later']) byId(id).addEventListener('click', () => welcome.close());
  byId('welcome-open').addEventListener('click', () => { byId('help').close(); updateWelcome(true); });
  byId('welcome-refresh').addEventListener('click', () => { void refresh(); void board.load(); });
  byId('welcome-task').addEventListener('click', () => {
    if (byId('welcome-task').disabled) return;
    welcome.close();
    selectTasks();
    board.openNew(picker.value, true);
  });

  async function loadConfig() {
    try {
      const config = await (await fetch('/api/config', { cache: 'no-store' })).json();
      if (validT3Url(config.t3Url, location)) {
        byId('help-t3-client').hidden = !config.t3Url.startsWith('https:');
        byId('pair-device').hidden = !config.pairing;
        byId('welcome-open').hidden = !config.pairing;
        t3Origin = config.t3Url;
        for (const id of ['welcome-create', 'empty-projects']) byId(id).href = new URL('/settings/projects', t3Origin).href;
        byId('welcome-t3').href = t3EntryUrl(t3Origin, undefined, { setup: true });
        if (config.t3Url.startsWith('http:')) byId('help-access').textContent =
          'Der Hub ist auf diesem Rechner mit deinem Benutzernamen und lokalen Passwort erreichbar.';
        updateWelcome();
      }
    } catch { /* Optional link stays hidden. */ }
  }
  for (const view of ['grid', 'list']) byId('view-' + view).addEventListener('click', () => {
    clearDrag();
    state[viewKey(state.section)] = view;
    try { localStorage.setItem(viewStorage(state.section), view); } catch { toast('Ansicht gilt nur für diese Sitzung'); }
    saveRoute(true); render();
  });
  byId('search').addEventListener('input', event => {
    state[queryKey(state.section)] = event.target.value;
    scheduleRouteReplace(); render();
  });
  byId('tasks-nav').addEventListener('click', () => selectTasks('tasks'));
  byId('running-nav').addEventListener('click', () => selectTasks('running'));
  byId('archive-nav').addEventListener('click', () => selectTasks('archive'));
  byId('all-projects').addEventListener('click', () => select());
  byId('recent').addEventListener('click', () => select('', false, true));
  byId('favorites').addEventListener('click', () => select('', true));
  byId('reset').addEventListener('click', () => { byId('search').value = ''; state.query = ''; select(); });
  byId('refresh').addEventListener('click', refresh);
  /** Open before awaiting the credential so browser popup protection keeps the user gesture. */
  async function pairDevice(event) {
    const button = event.currentTarget;
    const guided = button.id === 'welcome-pair';
    const status = byId(guided ? 'welcome-pair-status' : 'pair-status');
    const tab = guided ? window.open('about:blank', '_blank') : null;
    if (tab) tab.opener = null;
    button.disabled = true;
    status.textContent = 'Kopplung wird vorbereitet …';
    try {
      const response = await fetch('/api/pair', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}', cache: 'no-store'
      });
      if (!response.ok) throw new Error();
      const { credential } = await response.json();
      // Keep the credential in the fragment so the navigation request omits it.
      const link = t3EntryUrl(t3Origin, introBoard, { setup: guided, credential });
      if (tab && !tab.closed) {
        tab.location.replace(link);
        status.textContent = 'T3-Einrichtung geöffnet.';
      } else location.replace(link);
    } catch {
      tab?.close();
      status.textContent = 'Bitte in einigen Sekunden erneut versuchen.';
    } finally {
      button.disabled = false;
    }
  }
  byId('pair-start').addEventListener('click', pairDevice);
  byId('welcome-pair').addEventListener('click', pairDevice);
  byId('help-open').addEventListener('click', () => byId('help').showModal());
  byId('help-close').addEventListener('click', () => byId('help').close());
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && byId('menu-toggle').getAttribute('aria-expanded') === 'true') {
      event.preventDefault(); setMenuOpen(false); return;
    }
    if (event.key === '/' && !['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName) && !byId('help').open && !welcome.open && !board.dialogOpen()) {
      event.preventDefault(); byId('search').focus();
    }
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh(); });
  setInterval(() => { if (!document.hidden) refresh(); }, 45000);
  board.init({
    onBoard: snapshot => {
      const changed = snapshot.t3?.projectsVersion !== introBoard?.t3?.projectsVersion;
      introBoard = snapshot;
      updateWelcome();
      if (changed) void refresh();
    },
    showProjects: () => { state.query = ''; select(); void refresh(); },
    t3SetupUrl: () => byId('welcome-t3').href,
    toast, tone, projects: () => state.projects,
    setCount: (open, archived, running) => {
      byId('tasks-count').textContent = open;
      byId('running-count').textContent = running;
      byId('archive-count').textContent = archived;
    },
    navigate: section => {
      if (section === 'tasks') state.taskQuery = '';
      selectTasks(section);
    },
    selectListProject: project => { state.listProjects[state.section] = project; saveRoute(); render(); },
    refreshHeader: () => {
      updateAnnouncement();
      if (state.section === 'projects') return;
      byId('summary').textContent = board.summary(); byId('shown-count').textContent = board.shownCount();
    },
  });
  loadRoute();
  refresh();
  loadConfig();
  if (!boardActive) void board.load();
}
