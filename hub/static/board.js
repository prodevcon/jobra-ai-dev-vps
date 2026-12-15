import { button, cancelConfirmation, confirmAction, dialogShell, element as el, field, icon } from './ui.js';
import * as HubReports from './reports.js';
import { decorateProjectDot, groupLabel, projectLabel } from './projects.js';
import {
  TASK_COLUMNS, archivedTasks, boardColumn, boardTasks, canEditDraft, canRecover, cardActions, countArchived,
  filterTasks, historyEntries, isRunning, liveEvent, openTaskCount, phaseBadge, rejectedRework,
  runningTasks, statusLine, taskMoves, tasksByColumn,
} from './tasks.js';
import { EFFORT_LABELS, EFFORT_SHORT, modelGroups, toolOverview } from './models.js';
import { ACCESS_LABELS, PRIORITY_LABELS, WORKSPACE_LABELS, openTaskForm } from './task-form.js';
import { attachDictation, inputFileRow, micButton, promptAttachments, taskRequest } from './task-inputs.js';

const DAY_MONTH_FMT = new Intl.DateTimeFormat('de', { day: '2-digit', month: '2-digit' });
const CARD_TIME_FMT = new Intl.DateTimeFormat('de', { hour: '2-digit', minute: '2-digit' });
const FULL_DATE_TIME_FMT = new Intl.DateTimeFormat('de');
const SHORT_DATE_TIME_FMT = new Intl.DateTimeFormat('de', { dateStyle: 'short', timeStyle: 'short' });

/** Use the same plain-text Markdown preview as for finished reports. */
function progressExcerpt(task) {
  const update = liveEvent(task, 'commentary');
  return update && HubReports.excerpt(update.text);
}

/** Keep board status and time together, leaving the full next row for the project. */
export function cardHeader(el, task, projectName, reviewLink) {
  const top = el('div', 'tb-card-top');
  const badges = el('div', 'tb-card-badges');
  const badge = phaseBadge(task);
  if (reviewLink) badges.append(reviewLink);
  else if (badge) badges.append(el('span', 'tb-phase tb-phase-' + badge.kind, badge.text));
  else {
    const label = task.status === 'inbox' ? 'Entwurf' : TASK_COLUMNS.find(c => c.id === boardColumn(task)).label;
    badges.append(el('span', 'tb-phase', label));
  }
  const done = task.status === 'done';
  if (task.priority !== 'normal' && !done) badges.append(el('span', 'tb-prio tb-prio-' + task.priority, PRIORITY_LABELS[task.priority]));
  const stamp = done ? task.doneAt : task.updatedAt;
  const time = el('time', 'tb-time');
  time.dateTime = new Date(stamp).toISOString();
  time.title = (done ? 'Freigegeben ' : 'Zuletzt geändert ') + SHORT_DATE_TIME_FMT.format(stamp);
  time.append(el('span', 'tb-card-date', DAY_MONTH_FMT.format(stamp) + ', '), CARD_TIME_FMT.format(stamp));
  top.append(badges, time);
  const project = el('span', 'tb-project', projectName);
  project.title = projectName + ' · ' + task.project;
  return [top, project];
}

function relativeTime(value, now = Date.now()) {
  const minutes = Math.round((now - value) / 60000);
  if (minutes < 1) return 'gerade eben';
  if (minutes < 60) return 'vor ' + minutes + ' Min.';
  const hours = Math.round(minutes / 60);
  if (hours < 24) return 'vor ' + hours + ' Std.';
  if (hours < 48) return 'gestern';
  return DAY_MONTH_FMT.format(value);
}
/** Match the mobile tab to the nearest column and keep its label visible after re-rendering. */
function markActiveTab(strip, tabs) {
  const columns = [...strip.children], left = strip.scrollLeft;
  const index = columns.reduce((best, column, i) => Math.abs(column.offsetLeft - strip.offsetLeft - left) < Math.abs(columns[best].offsetLeft - strip.offsetLeft - left) ? i : best, 0);
  tabs.forEach((tab, i) => tab.setAttribute('aria-current', String(i === index)));

  // A board refresh replaces the tab bar even when the selected column is preserved.
  const active = tabs[index], bar = active.parentElement;
  if (!bar.clientWidth) return;
  const bounds = bar.getBoundingClientRect(), rect = active.getBoundingClientRect();
  const inset = 12;
  if (rect.left < bounds.left + inset) bar.scrollLeft += rect.left - bounds.left - inset;
  else if (rect.right > bounds.right - inset) bar.scrollLeft += rect.right - bounds.right + inset;
}

/** Keep a section open across polling only while the same card stays on screen. */
export function detailSection(el, previous, name, title, content) {
  const box = el('details', 'tb-section ' + name);
  box.open = !!previous?.querySelector('.' + name + '[open]');
  const heading = el('summary', '', title);
  if (name === 'tb-prompt') heading.append(el('span', 'tb-prompt-preview', content.textContent));
  box.append(heading, content);
  return box;
}

/**
 * Keep polling, dispatch, card rendering and dialog state local to a single board.
 * @param {object} [options] Optional document and fetch implementations for isolated clients.
 * @returns {object} Board controls for the Hub. Call init before loading the first snapshot.
 */
export function createTaskBoard({ document = globalThis.document, fetch = globalThis.fetch } = {}) {
  const api = '/api/tasks';
  let syncModels;
  const providerLabel = id => data.t3?.providers.find(p => p.id === id)?.label || 'Anbieter ' + String(id).toUpperCase();
  let ctx, data = { tasks: [], models: [], dispatcherReady: true }, loaded = false, failed = false, active = false;
  const agentFilter = { board: 'all', running: 'all', archive: 'all' };
  let query = '', mode = 'board', listView = 'list', listProject = '', pollTimer, clockTimer, dragged = null, busy = false, detailId = null, lastJson = '', lastEtag = null, loadSequence = 0, loadInFlight = null;
  let projectMap = new Map(), projectsRef = null;
  const projectOf = id => {
    const list = ctx.projects();
    if (list !== projectsRef) {
      projectsRef = list;
      projectMap = new Map(list.map(p => [p.id, p]));
    }
    return projectMap.get(id);
  };
  const projectTitle = id => { const p = projectOf(id); return p ? projectLabel(p) : id.split('/').pop(); };
  const groupOf = id => id.split('/')[0];
  const projectNameFor = id => groupLabel(groupOf(id)) + ': ' + projectTitle(id);
  function currentStatus(task) {
    return statusLine(failed ? { ...task, runtime: { state: 'unknown' } } : task);
  }
  /** Register a status line for elapsed-time refreshes between snapshots. */
  function appendStatus(parent, task, line = currentStatus(task)) {
    if (!line) return;
    const status = el('p', 'tb-line tb-line-' + line.kind);
    status.dataset.runtimeTask = String(task.id);
    status.append(el('span', 'tb-pulse'), el('span', '', line.text));
    parent.append(status);
  }
  /** Refresh labels only, including an open detail dialog; no render or network request. */
  function refreshRuntimeLabels() {
    const nodes = document.querySelectorAll('[data-runtime-task]');
    if (!nodes.length) return;
    const byTaskId = new Map(data.tasks.map(t => [String(t.id), t]));
    for (const node of nodes) {
      const task = byTaskId.get(node.dataset.runtimeTask);
      const line = task ? currentStatus(task) : null;
      if (!line) continue;
      node.className = 'tb-line tb-line-' + line.kind;
      if (node.lastElementChild.textContent !== line.text) node.lastElementChild.textContent = line.text;
    }
  }
  /** Scope both reads and mutation responses to the visible archive and open history. */
  function snapshotUrl() {
    const params = new URLSearchParams();
    if (mode === 'archive') params.set('archive', '1');
    if (detailId !== null) params.set('detail', String(detailId));
    return params.size ? api + '?' + params : api;
  }
  /** Poll snapshots with a generation guard: older GETs must not undo newer responses/actions. */
  async function load() {
    const url = snapshotUrl();
    if (loadInFlight?.url === url || busy) return;
    const request = { url };
    loadInFlight = request;
    const sequence = ++loadSequence;
    try {
      const headers = lastEtag && !failed ? { 'If-None-Match': lastEtag } : {};
      const response = await fetch(url, { cache: 'no-store', headers, signal: AbortSignal.timeout(10000) });
      if (response.status === 304) {
        if (sequence !== loadSequence || busy) return;
        const etag = response.headers?.get?.('etag');
        if (etag) lastEtag = etag;
        return;
      }
      if (!response.ok) throw new Error('unavailable');
      const etag = response.headers?.get?.('etag');
      let next, raw = null;
      if (typeof response.text === 'function') {
        raw = await response.text();
        if (sequence !== loadSequence || busy) return;
        lastEtag = etag || null;
        if (raw === lastJson && !failed) return;
        next = JSON.parse(raw);
      } else {
        next = await response.json();
        if (sequence !== loadSequence || busy) return;
        lastEtag = etag || null;
      }
      receive(next, raw);
    } catch {
      if (sequence !== loadSequence || busy) return;
      failed = true;
      if (active) { render(); ctx.refreshHeader(); }
    } finally { if (loadInFlight === request) loadInFlight = null; }
  }
  /** Check snapshot arrays and propagate changes to open dialogs after a failed poll or update. */
  function receive(next, raw = null) {
    if (!Array.isArray(next.tasks) || !Array.isArray(next.models)) throw new Error('invalid');
    const recovered = failed;
    const json = raw ?? JSON.stringify(next);
    failed = false;
    if (json === lastJson && !recovered) { loaded = true; return; }
    const modelsChanged = JSON.stringify(data.models) !== JSON.stringify(next.models);
    data = next; loaded = true; lastJson = json;
    ctx.onBoard?.(data);
    if (modelsChanged && byId('task-form').open) syncModels?.();
    byId('help-tools').hidden = !data.t3;
    if (byId('task-tools').open) showTools();
    const sessionCount = directSessions().length;
    ctx.setCount(openTaskCount(data.tasks) + sessionCount, data.archivedCount ?? countArchived(data.tasks), runningTasks(data.tasks).length + sessionCount);
    if (active && !dragged) { render(); ctx.refreshHeader(); }
    if (detailId !== null && byId('task-detail').open && byId('task-detail').dataset.task) refreshDetail();
  }
  /** Serialize mutations; a missing response is ambiguous and must not trigger an automatic retry. */
  async function act(payload, success, inputs = null) {
    if (busy) return false;
    busy = true;
    const url = snapshotUrl();
    const dialog = inputs?.root.closest('dialog');
    const reportError = message => {
      if (!inputs?.error.isConnected) return ctx.toast(message);
      inputs.error.textContent = message;
      inputs.error.scrollIntoView({ block: 'nearest' });
    };
    ++loadSequence; // Ignore GETs begun before this mutation; they may carry an older snapshot.
    try {
      if (inputs) {
        inputs.error.textContent = '';
        inputs.status.textContent = inputs.files.length ? 'Dateien werden übertragen …' : 'Wird gespeichert …';
        dialog.inert = true;
      }
      const response = await fetch(url, taskRequest(payload, inputs?.files));
      const body = await response.json().catch(() => ({}));
      lastEtag = response.headers?.get?.('etag') || null;
      if (!response.ok) {
        if (response.status === 409 && Array.isArray(body.tasks)) receive(body); // conflict: show the newer state
        reportError(body.error || 'Aktion nicht möglich'); return false;
      }
      receive(body);
      const task = payload.id && data.tasks.find(t => t.id === payload.id);
      if (task?.dispatch?.state === 'failed' && task.pending) ctx.toast('Gespeichert, aber ' + task.dispatch.error);
      else if (success) ctx.toast(success);
      return true;
    } catch {
      reportError('Antwort fehlt. Bitte erst den Board-Stand prüfen, bevor du die Aktion wiederholst.');
      setTimeout(() => { void load(); }, 0);
      return false;
    } finally {
      if (inputs) { inputs.status.textContent = ''; dialog.inert = false; }
      busy = false;
      if (url !== snapshotUrl()) void load();
    }
  }
  const byId = id => document.getElementById(id);

  function move(task, target) {
    const messages = { working: 'An den Verteiler übergeben', inbox: 'Zurück zu den Aufgaben', done: 'Freigegeben',
      human: task.status === 'done' ? 'Erneut zur Prüfung geöffnet' : task.status === 'review' ? 'Review übersprungen, zur Prüfung' : 'Zur Prüfung gegeben' };
    void act({ action: 'move', id: task.id, to: target, draftVersion: task.draftVersion ?? undefined,
      cancelDispatch: task.dispatch?.cancelVersion ?? undefined }, messages[target]);
  }
  function runAction(task, action) {
    if (action === 'start') move(task, 'working');
    else if (action === 'retry') void act({ action: 'retry', id: task.id }, 'Erneut übergeben');
    else if (action === 'inbox' || action === 'human') move(task, action);
    else if (action === 'approve') move(task, 'done');
    else if (action === 'resume') openDetail(task.id);
    else if (action === 'answer') openDetail(task.id, 'reply');
    else if (action === 'rework') openDetail(task.id, 'note');
    else if (action === 'archive') void act({ action: 'archive', id: task.id }, 'Archiviert');
    else if (action === 'restore') void act({ action: 'restore', id: task.id }, 'Aus dem Archiv geholt');
    else if (action === 'delete') void removeTask(task);
  }

  /** Open a T3 thread without activating or dragging the surrounding card. */
  function threadLink(url, title, review = false) {
    const link = el('a', 'tb-thread', review ? 'Review ↗' : 'T3-Thread ↗');
    link.href = url; link.target = '_blank'; link.rel = 'noopener noreferrer';
    link.title = (review ? 'Review-Thread' : 'T3-Thread') + ' öffnen · ' + title;
    link.setAttribute('aria-label', link.title);
    link.draggable = false;
    link.addEventListener('click', event => event.stopPropagation());
    return link;
  }

  function card(task) {
    const node = el('article', 'tb-card' + (task.status === 'done' ? ' tb-done' : '') + (task.priority === 'high' && task.status !== 'done' ? ' tb-high' : ''));
    node.dataset.group = groupOf(task.project); node.dataset.tone = ctx.tone(groupOf(task.project)); node.dataset.task = task.id; node.tabIndex = 0;
    node.setAttribute('role', 'button'); node.setAttribute('aria-label', 'Aufgabe #' + task.id + ': ' + task.title);
    const projectName = projectNameFor(task.project);
    const reviewLink = task.status === 'review' && task.reviewThreadUrl && threadLink(task.reviewThreadUrl, task.title, true);
    const heading = el('h3'); heading.append(el('span', 'tb-number', '#' + task.id + ' '), document.createTextNode(task.title));
    const [top, project] = cardHeader(el, task, projectName, reviewLink);
    decorateProjectDot(project, projectOf(task.project));
    node.append(top, project, heading);
    const reviewed = (task.status === 'human' || task.status === 'done') && task.reviewVerdict === 'changes' && task.reviewResult;
    const excerpt = progressExcerpt(task) || (reviewed ? HubReports.excerpt(HubReports.reviewBody(task.reviewResult)) || 'Änderungen nötig' :
      ['review', 'human', 'done'].includes(task.status) && task.summary ? HubReports.excerpt(task.summary) : task.prompt);
    node.append(el('p', 'tb-excerpt', excerpt));
    const meta = el('div', 'tb-meta tb-card-model');
    const agent = el('span', 'tb-agent', task.modelLabel + (task.effort ? ' · ' + (EFFORT_SHORT[task.effort] ?? task.effort) : ''));
    agent.title = task.modelLabel + (task.effort ? ' · Stärke ' + (EFFORT_LABELS[task.effort] ?? task.effort) : ''); meta.append(agent);
    if (task.threadUrl) meta.append(threadLink(task.threadUrl, task.title));
    node.append(meta);
    appendStatus(node, task);
    const actions = cardActions(task);
    if (actions.length) {
      const row = el('div', 'tb-actions' + (task.status === 'human' ? ' tb-review-actions' : ''));
      for (const action of actions) row.append(button(action.label, 'tb-btn tb-btn-' + (action.kind || 'plain') + (action.id === 'start' ? ' tb-btn-compact' : ''), () => runAction(task, action.id), action.hint));
      node.append(row);
    }
    node.addEventListener('click', () => canEditDraft(task, data.models) ? openForm(task) : openDetail(task.id));
    node.addEventListener('keydown', event => {
      if (event.target === node && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); node.click(); }
    });
    if (taskMoves(task).length) {
      node.draggable = true;
      node.addEventListener('dragstart', event => {
        dragged = task; event.dataTransfer.effectAllowed = 'move'; event.dataTransfer.setData('text/plain', String(task.id));
        node.classList.add('tb-dragging');
        for (const column of document.querySelectorAll('.tb-col')) column.classList.toggle('tb-drop-allowed', taskMoves(task).includes(column.dataset.state));
      });
      node.addEventListener('dragend', clearDrag);
    }
    return node;
  }
  function clearDrag() {
    dragged = null;
    for (const node of document.querySelectorAll('.tb-dragging,.tb-drop-allowed,.tb-drop-over')) node.classList.remove('tb-dragging', 'tb-drop-allowed', 'tb-drop-over');
    if (lastJson && active) render();
  }

  function scrollToColumn(id) {
    const column = byId('board').querySelector('.tb-col[data-state="' + id + '"]'), strip = column?.parentElement;
    if (strip) strip.scrollTo({ left: column.offsetLeft - strip.offsetLeft - parseFloat(getComputedStyle(strip).paddingLeft || 0), behavior: 'smooth' });
  }
  async function removeTask(task) {
    if (task.syncPending) { ctx.toast('Bitte zuerst den T3-Archivabgleich abwarten.'); return false; }
    const options = { title: 'Aufgabe endgültig löschen?',
      message: 'Aufgabe #' + task.id + ' „' + task.title + '“, ihre Anhänge und ihr Verlauf werden gelöscht. Das lässt sich nicht rückgängig machen.',
      acceptLabel: 'Endgültig löschen', danger: true };
    if (!await confirmAction(options)) return false;
    return act({ action: 'delete', id: task.id, deleteThread: false }, 'Aufgabe gelöscht');
  }
  /** Archive the filtered selection in batches of 200. Earlier batches remain committed if a later one fails. */
  async function archiveAll(list) {
    if (!list.length || !await confirmAction({ title: 'Erledigte Aufgaben archivieren?',
      message: list.length + (list.length === 1 ? ' erledigte Aufgabe im aktuellen Filter wird' : ' erledigte Aufgaben im aktuellen Filter werden') + ' archiviert. Verknüpfte T3-Arbeits-Threads folgen, sobald sie ruhen.',
      acceptLabel: 'Alle archivieren', danger: true })) return;
    const ids = list.map(task => task.id);
    for (let i = 0; i < ids.length; i += 200) {
      if (!await act({ action: 'archive_many', ids: ids.slice(i, i + 200) })) return;
    }
    ctx.toast(list.length + (list.length === 1 ? ' Aufgabe' : ' Aufgaben') + ' archiviert');
  }
  function providerChips() {
    const chips = el('div', 'tb-chips');
    const providers = [...new Set([...data.models.map(m => m.provider), ...data.tasks.map(t => t.provider)].filter(Boolean))].sort();
    for (const [id, label] of [['all', 'Alle Agenten'], ...providers.map(p => [p, providerLabel(p)])]) {
      const chip = button(label, 'tb-chip', () => { agentFilter[mode] = id; render(); ctx.refreshHeader(); });
      chip.setAttribute('aria-pressed', String(agentFilter[mode] === id)); chips.append(chip);
    }
    return chips;
  }
  /** Archive-only actions must never appear on a running task. */
  function archiveInfo(task, top, side, meta) {
    const time = el('time', 'tb-time', relativeTime(task.archivedAt)); time.dateTime = new Date(task.archivedAt).toISOString();
    time.title = 'Archiviert ' + FULL_DATE_TIME_FMT.format(task.archivedAt);
    meta.append(el('span', 'tb-phase ' + (task.status === 'done' ? 'tb-phase-ok' : 'tb-phase-none'), task.status === 'done' ? 'Erledigt' : 'Nicht gestartet'));
    if (task.reviewVerdict) meta.append(el('span', 'tb-phase ' + (task.reviewVerdict === 'ok' ? 'tb-phase-ok' : 'tb-phase-open'), task.reviewVerdict === 'ok' ? 'Review ✓' : 'Befunde'));
    meta.append(el('span', 'tb-agent', task.modelLabel));
    const actions = el('div', 'tb-actions');
    if (task.threadUrl) top.append(threadLink(task.threadUrl, task.title));
    actions.append(button('Wiederherstellen', 'tb-btn tb-btn-plain', () => runAction(task, 'restore')),
      button('Löschen', 'tb-btn tb-btn-danger', () => runAction(task, 'delete')));
    if (task.syncPending) meta.append(el('span', 'tb-phase tb-phase-open', 'T3-Abgleich ausstehend'));
    meta.append(time);
    side.append(meta, actions);
  }
  /** Both lists use the same project, title and keyboard navigation. */
  function listCard(task) {
    const node = el('article', 'tb-card tb-archived'); node.dataset.group = groupOf(task.project); node.dataset.tone = ctx.tone(groupOf(task.project)); node.dataset.task = task.id;
    node.tabIndex = 0; node.setAttribute('role', 'button'); node.setAttribute('aria-label', (task.archivedAt ? 'Archivierte Aufgabe #' : 'Aufgabe #') + task.id + ': ' + task.title);
    const main = el('div', 'tb-arch-main'), top = el('div', 'tb-card-top');
    const projectName = projectNameFor(task.project);
    const projectLabel = el('span', 'tb-project', projectName); projectLabel.title = projectName + ' · ' + task.project;
    decorateProjectDot(projectLabel, projectOf(task.project));
    top.append(projectLabel);
    const heading = el('h3'); heading.append(el('span', 'tb-number', '#' + task.id + ' '), document.createTextNode(task.title));
    main.append(top, heading, el('p', 'tb-excerpt', progressExcerpt(task) || (task.archivedAt && task.summary ? HubReports.excerpt(task.summary) : task.prompt)));
    const side = el('div', 'tb-arch-side'), meta = el('div', 'tb-meta');
    if (task.archivedAt) archiveInfo(task, top, side, meta);
    else {
      const review = task.status === 'review';
      const phase = review ? 'Agent-Review' : task.phase === 'fix' ? 'Nacharbeit' : 'In Arbeit';
      meta.append(el('span', 'tb-phase tb-phase-none', phase), el('span', 'tb-agent', review ? task.reviewerLabel : task.modelLabel));
      side.append(meta);
      appendStatus(side, task, currentStatus(task) || { kind: 'wait', text: 'Warte auf Statusmeldung' });
    }
    node.append(main, side);
    node.addEventListener('click', () => {
      if (!task.archivedAt) {
        agentFilter.board = 'all';
        ctx.navigate('tasks');
        const card = byId('board').querySelector('.tb-card[data-task="' + task.id + '"]');
        card?.focus({ preventScroll: true });
        card?.scrollIntoView({ block: 'nearest', inline: 'center' });
      }
      openDetail(task.id);
    });
    node.addEventListener('keydown', event => {
      if (event.target === node && (event.key === 'Enter' || event.key === ' ')) { event.preventDefault(); node.click(); }
    });
    return node;
  }
  /** Match the provider and model shown on a running review, not the original worker. */
  function listTasks() {
    if (mode === 'archive') return archivedTasks(data.tasks);
    const providers = new Map(data.models.map(model => [model.id, model.provider]));
    return runningTasks(data.tasks).map(task => task.status === 'review'
      ? { ...task, provider: providers.get(task.reviewerModel), modelLabel: task.reviewerLabel }
      : task);
  }
  /** Use the same filters for the result count and the visible cards. */
  function filteredTasks(tasks) {
    return filterTasks(tasks, { query, provider: agentFilter[mode], project: mode === 'board' ? '' : listProject }, projectNameFor);
  }
  /** Share layout and filters while keeping the two task collections independent. */
  function renderTaskList() {
    const board = byId('board'), all = listTasks(), running = mode === 'running';
    const sessions = running ? directSessions() : [];
    const shown = filteredTasks(all), shownSessions = filteredTasks(sessions);
    const bar = el('div', 'tb-bar');
    const projectFilter = el('select', 'tb-project-filter');
    projectFilter.setAttribute('aria-label', running ? 'Laufende Aufgaben nach Projekt filtern' : 'Archiv nach Projekt filtern');
    const option = (value, label) => { const item = el('option', '', label); item.value = value; return item; };
    projectFilter.append(option('', 'Alle Projekte'));
    const projects = [...new Set([...all, ...sessions].map(task => task.project))].sort((a, b) => projectNameFor(a).localeCompare(projectNameFor(b), 'de') || a.localeCompare(b));
    const projectGroups = new Map();
    for (const id of projects) {
      const group = groupOf(id);
      if (!projectGroups.has(group)) {
        const section = el('optgroup');
        section.label = groupLabel(group);
        projectGroups.set(group, section);
        projectFilter.append(section);
      }
      projectGroups.get(group).append(option(id, projectTitle(id)));
    }
    if (listProject && !projects.includes(listProject)) {
      const missing = option(listProject, projectNameFor(listProject) + (running ? ' (keine laufenden Aufgaben)' : ' (keine archivierten Aufgaben)'));
      missing.disabled = true; projectFilter.append(missing);
    }
    projectFilter.value = listProject;
    projectFilter.addEventListener('change', () => ctx.selectListProject(projectFilter.value));
    bar.append(projectFilter, providerChips());
    const list = el('div', 'tb-archive ' + (listView === 'grid' ? 'tb-archive-grid' : 'tb-archive-list'));
    list.append(...shown.map(listCard), ...shownSessions.map(sessionCard));
    if (!shown.length && !shownSessions.length) {
      const empty = running ? 'Derzeit ist keine Aufgabe in Arbeit.' : 'Das Archiv ist leer. Erledigte und nicht gestartete Aufgaben lassen sich archivieren.';
      list.append(el('p', 'tb-archive-empty', failed ? 'Aufgaben nicht erreichbar' : !loaded ? 'Wird geladen …' :
        all.length || sessions.length ? 'Keine Aufgabe passt zu den Filtern.' : empty));
    }
    board.replaceChildren(bar, list);
    board.setAttribute('aria-busy', String(!loaded));
  }
  /**
   * Sessions started directly in T3, filtered like tasks. They appear as read-only cards
   * under "In Arbeit" and are never stored in the board.
   */
  function directSessions() {
    if (failed || !data.t3?.sessions) return [];
    return data.t3.sessions.map(s => ({ ...s, modelLabel: s.model }));
  }
  /** Render one direct T3 session without board actions, drag or detail view. */
  function sessionCard(session) {
    const node = el('article', 'tb-card tb-t3-session');
    node.dataset.group = groupOf(session.project); node.dataset.tone = ctx.tone(groupOf(session.project));
    node.setAttribute('aria-label', 'T3-Sitzung: ' + session.title);
    const states = { preparing: 'Vorbereitung', queued: 'Eingereiht', starting: 'Startet', waiting: 'Wartet', running: 'Läuft' };
    const status = el('span', 'tb-phase ' + (session.status === 'waiting' ? 'tb-phase-open' : 'tb-phase-ok'), 'T3 · ' + (states[session.status] || 'Aktiv'));
    status.title = 'Direkt in T3 gestartet; keine Board-Aktionen';
    const project = el('p', 'tb-project', projectNameFor(session.project));
    decorateProjectDot(project, projectOf(session.project));
    const meta = el('div', 'tb-meta tb-card-model');
    meta.append(el('span', 'tb-agent', session.model));
    if (session.threadUrl) meta.append(threadLink(session.threadUrl, session.title));
    node.append(status, project, el('h3', '', session.title), meta);
    return node;
  }
  function render() {
    if (mode !== 'board') { renderTaskList(); return; }
    const board = byId('board');
    const previous = board.querySelector('.tb-columns')?.scrollLeft || 0;
    const bar = el('div', 'tb-bar');
    bar.append(providerChips());
    if (!data.t3 && !failed && !data.dispatcherReady) bar.append(el('span', 'tb-warning', 'Verteiler ist nicht eingerichtet. Gestartete Karten warten.'));
    const sessions = filteredTasks(directSessions());
    const archived = data.archivedCount ?? countArchived(data.tasks);
    const archiveLink = button('▥ Archiv · ' + archived, 'tb-btn tb-btn-plain tb-archive-link', () => ctx.navigate('archive'), 'Archivierte Aufgaben ansehen');
    bar.append(archiveLink, button('+ Neue Aufgabe', 'launch launch-primary tb-new', () => openForm()));
    const shown = filteredTasks(boardTasks(data.tasks));
    const byStatus = tasksByColumn(shown);
    const tabs = el('nav', 'tb-tabs'); tabs.setAttribute('aria-label', 'Spalten');
    const tabButtons = TASK_COLUMNS.map(column => {
      const list = byStatus[column.id];
      const count = list.length + (column.id === 'working' ? sessions.length : 0);
      const attention = column.id === 'human' ? list.length > 0 : list.some(t => t.question || (t.dispatch?.state === 'failed' && t.pending));
      const tab = button('', 'tb-tab' + (attention ? ' tb-tab-attn' : ''), () => scrollToColumn(column.id));
      tab.dataset.state = column.id; tab.append(el('span', 'tb-mark'), document.createTextNode(column.label + ' '), el('span', 'tb-count', String(count)));
      return tab;
    });
    tabs.append(...tabButtons);
    const columns = el('div', 'tb-columns');
    for (const column of TASK_COLUMNS) {
      const section = el('section', 'tb-col'); section.dataset.state = column.id;
      section.setAttribute('aria-label', column.label);
      const list = byStatus[column.id], visible = column.id === 'done' ? list.slice(0, 30) : list;
      const head = el('header', 'tb-col-head');
      head.append(el('span', 'tb-mark'), el('h2', '', column.label), el('span', 'tb-count', String(list.length + (column.id === 'working' ? sessions.length : 0))));
      if (column.id === 'inbox') head.append(button('+', 'tb-add', () => openForm(), 'Aufgabe anlegen'));
      if (column.id === 'done' && list.length) {
        const archive = button('', 'tb-head-archive', () => archiveAll(list),
          'Alle erledigten Aufgaben im aktuellen Filter archivieren');
        archive.setAttribute('aria-label', archive.title);
        archive.append(icon('archive', 'tb-archive-icon'), document.createTextNode('Archiv'));
        head.append(archive);
      }
      const header = el('div', 'tb-col-header');
      const hint = el('p', 'tb-hint', column.hint); hint.title = column.hint;
      header.append(head, hint);
      section.append(header);
      const cards = el('div', 'tb-list');
      cards.append(...visible.map(card));
      if (column.id === 'working') cards.append(...sessions.map(sessionCard));
      if (column.id === 'inbox') cards.append(button('+ Aufgabe hier anlegen', 'tb-ghost', () => openForm()));
      else if (!visible.length && !(column.id === 'working' && sessions.length)) cards.append(el('p', 'tb-empty', loaded ? 'Keine Karten' : 'Wird geladen …'));
      if (list.length > visible.length) cards.append(el('p', 'tb-empty', 'Ältere erledigte Karten ausgeblendet'));
      section.append(cards);
      section.addEventListener('dragover', event => {
        if (!dragged || !taskMoves(dragged).includes(column.id)) return;
        event.preventDefault(); event.dataTransfer.dropEffect = 'move'; section.classList.add('tb-drop-over');
      });
      section.addEventListener('dragleave', event => { if (!section.contains(event.relatedTarget)) section.classList.remove('tb-drop-over'); });
      section.addEventListener('drop', event => {
        if (!dragged || !taskMoves(dragged).includes(column.id)) return;
        event.preventDefault(); const task = dragged; dragged = null; clearDrag(); move(task, column.id);
      });
      columns.append(section);
    }
    board.replaceChildren(bar, tabs, columns);
    columns.scrollLeft = previous;
    markActiveTab(columns, tabButtons);
    let scrollRaf = 0;
    columns.addEventListener('scroll', () => {
      if (scrollRaf) return;
      scrollRaf = requestAnimationFrame(() => { scrollRaf = 0; markActiveTab(columns, tabButtons); });
    }, { passive: true });
    board.setAttribute('aria-busy', String(!loaded));
  }

  let toolsSnapshot;
  function showTools() {
    const info = data.t3;
    const dialog = byId('task-tools');
    const snapshot = JSON.stringify([{ ...info, sessions: undefined }, data.models]);
    if (dialog.open && toolsSnapshot === snapshot) return;
    toolsSnapshot = snapshot;
    const { head, titleBox } = dialogShell('task-tools', 'T3-Modelle und Werkzeuge');
    titleBox.append(el('span', 'tools-state ' + (info?.online ? 'is-ready' : 'is-idle'),
      info?.online ? 'Verbunden' : 'Offline'));
    const body = toolOverview(info, data.models, el, icon, ctx.t3SetupUrl?.());
    const scroll = dialog.open ? dialog.querySelector('.tools-body').scrollTop : 0;
    const expanded = new Set(Array.from(dialog.querySelectorAll('details[open]'), item => item.dataset.key));
    const focused = document.activeElement?.closest('details')?.dataset.key;
    let target = head.lastChild;
    if (dialog.open) {
      for (const item of body.querySelectorAll('details')) {
        item.open = expanded.has(item.dataset.key);
        if (item.dataset.key === focused) target = item.firstChild;
      }
    }
    dialog.replaceChildren(head, body);
    if (!dialog.open) dialog.showModal();
    else target.focus({ preventScroll: true });
    body.scrollTop = scroll;
  }

  /** Edit a copy of a card or seed a new draft with the optional project preset. */
  function openForm(task = null, preset = '', guided = false) {
    if (!task && data.models.length && data.models.every(m => m.isHidden)) {
      ctx.toast('Alle Modelle sind in T3 ausgeblendet. Bitte dort ein Modell einblenden.'); return;
    }
    if (!data.models.length && data.t3) { showTools(); return; }
    if (!task && data.t3 && !ctx.projects().length) { ctx.showProjects(); return; }
    if (!data.models.length) { ctx.toast('Modelle werden noch geladen. Bitte kurz warten.'); return; }
    syncModels = openTaskForm({
      projects: ctx.projects(), getData: () => data, projectOf, projectTitle, projectNameFor, groupOf, providerLabel, act,
    }, task, preset, guided);
    byId('task-form').onclose = () => { syncModels = null; };
  }

  /** Fetch history before opening the editor so polling cannot replace unsent text. */
  async function openDetail(id, focus = null) {
    if (busy) return;
    detailId = id;
    const { dialog, head } = dialogShell('task-detail', 'Aufgabe #' + id + ' wird geladen …');
    delete dialog.dataset.task;
    dialog.replaceChildren(head);
    dialog.showModal();
    await load();
    if (!dialog.open || detailId !== id || !active) return;
    if (failed) ctx.toast('Verlauf momentan nicht erreichbar.');
    refreshDetail(focus);
    if (focus) dialog.querySelector('textarea')?.focus();
  }
  /** Preserve unsent replies and active dictation when polling refreshes the open card. */
  function refreshDetail(focus = null) {
    const dialog = byId('task-detail'), task = data.tasks.find(t => t.id === detailId);
    const typing = dialog.querySelector('textarea');
    if (dialog.open && !focus && dialog.dataset.task === String(detailId) && typing &&
        (typing.value !== typing.defaultValue || typing.dataset.hasFiles === 'true' ||
         dialog.querySelector('.tb-mic[aria-pressed="true"]'))) return;
    if (!task) { if (dialog.open) dialog.close(); return; }
    const previous = dialog.open && dialog.dataset.task === String(task.id) ? dialog : null;
    dialog.dataset.task = String(task.id);
    if (canEditDraft(task, data.models) && dialog.open) { dialog.close(); openForm(task); return; }
    const { head, titleBox } = dialogShell('task-detail', '#' + task.id + ' ' + task.title);
    const project = el('p', 'tb-detail-project'); project.dataset.group = groupOf(task.project); project.dataset.tone = ctx.tone(groupOf(task.project));
    project.textContent = groupLabel(groupOf(task.project)) + ' · ' + projectTitle(task.project);
    decorateProjectDot(project, projectOf(task.project));
    const headingRow = el('div', 'tb-detail-heading');
    headingRow.append(project);
    if (task.threadUrl) headingRow.append(threadLink(task.threadUrl, task.title));
    if (task.reviewThreadUrl) headingRow.append(threadLink(task.reviewThreadUrl, task.title, true));
    titleBox.prepend(headingRow);
    const body = el('div', 'tb-detail');
    const facts = el('dl', 'tb-facts');
    const column = TASK_COLUMNS.find(c => c.id === boardColumn(task));
    for (const [term, value] of [['Status', column.label], ['Modell', task.modelLabel + (task.effort ? ' · ' + (EFFORT_LABELS[task.effort] ?? task.effort) : '')],
      ['Arbeitsplatz', WORKSPACE_LABELS[task.workspace]], ['Zugriff', ACCESS_LABELS[task.access]], ['Priorität', PRIORITY_LABELS[task.priority]],
      ...(data.t3 ? [['Ponytail Full', task.ponytail ? 'An' : 'Aus']] : []),
      ['Review durch', task.reviewerLabel ? task.reviewerLabel + (task.reviewRound ? ' · Runde ' + task.reviewRound + ' von ' + task.maxReviews : '') : 'Kein Agent-Review'],
      ['Angelegt', SHORT_DATE_TIME_FMT.format(task.createdAt)],
      ...(task.branch || task.commit ? [['Stand', [task.branch, task.commit && task.commit.slice(0, 8)].filter(Boolean).join(' · ')]] : [])]) {
      facts.append(el('dt', '', term), el('dd', '', value));
    }
    const sections = [];
    if (!task.summary || task.waitingForUser) body.append(facts);
    body.append(detailSection(el, previous, 'tb-prompt', 'Aufgabentext', el('p', '', task.prompt)));
    const line = currentStatus(task);
    if (line?.kind !== 'question') appendStatus(body, task, line);
    function report(kind, heading, text) {
      const box = el('section', 'tb-callout ' + kind);
      box.append(el('h3', '', heading));
      if (text) box.append(HubReports.render(text, el, task.files));
      if (kind === 'tb-question') body.append(box);
      else sections.push(box);
    }
    if (task.question) report('tb-question', 'Rückfrage des Agenten', task.question);
    const running = isRunning(task);
    const historyAnchor = body.lastElementChild;
    if (task.summary) {
      const result = task.events.findLast(e => e.type === 'result' || e.type === 'continuation');
      const title = task.status === 'working' ? 'Vorheriges Ergebnis' : 'Ergebnis des Agenten';
      sections.push(detailSection(el, previous, 'tb-summary', result ? title + ' · ' + SHORT_DATE_TIME_FMT.format(result.at) : title,
        HubReports.render(task.summary, el, task.files)));
    }
    if (task.reviewResult && !task.reviewVerdict && running) {
      sections.push(detailSection(el, previous, 'tb-previous-review', 'Vorheriges Review',
        HubReports.render(HubReports.reviewBody(task.reviewResult), el, task.files)));
    } else if (task.reviewResult) {
      const ok = task.reviewVerdict === 'ok';
      const heading = !task.reviewVerdict && task.dispatch?.state === 'failed' ? 'Review ohne Urteil' :
        !task.reviewVerdict ? 'Vorheriges Review' :
        ok ? 'Review bestanden' : task.status === 'working' ? 'Review-Befunde · Nacharbeit läuft' : 'Review-Befunde';
      const round = (task.reviewVerdict || task.dispatch?.state === 'failed') && task.reviewRound;
      const title = [heading, task.reviewerLabel, round && 'Runde ' + round].filter(Boolean).join(' · ');
      const text = HubReports.reviewBody(task.reviewResult);
      if (ok) sections.push(detailSection(el, previous, 'tb-review-ok', title, HubReports.render(text, el, task.files)));
      else report('tb-review-changes', title, text);
    }
    if (task.attachments?.length) {
      const inputs = el('div', 'tb-input-list');
      const label = count => 'Anhänge zur Aufgabe (' + count + ')';
      const attachments = detailSection(el, previous, 'tb-attachments', label(task.attachments.length), inputs);
      for (const file of task.attachments) {
        const remove = async row => {
          const confirmed = await confirmAction({
            title: 'Anhang entfernen?', acceptLabel: 'Datei entfernen', danger: true,
            message: '„' + file.name + '“ wird von der Karte entfernt. Wenn keine andere Karte die Datei verwendet, wird sie sofort gelöscht. Bereits gesendete Nachrichten bleiben erhalten.',
          });
          if (!confirmed) return;
          if (await act({ action: 'remove_attachment', id: task.id, attachmentId: file.id }, 'Anhang entfernt')) {
            // Polling preserves the old DOM while a reply is being drafted.
            row.remove();
            const count = inputs.childElementCount;
            if (count) attachments.querySelector('summary').textContent = label(count);
            else attachments.remove();
          }
        };
        inputs.append(inputFileRow(el, file, task.archivedAt || task.pending || task.waitingForUser ? null : remove));
      }
      sections.push(attachments);
    }
    const files = HubReports.attachments(task, el);
    if (files) sections.push(files);
    if (task.summary && !task.waitingForUser) sections.push(detailSection(el, previous, 'tb-settings', 'Aufgabendetails', facts));
    const foot = el('div', 'tb-foot');
    const reply = (label, placeholder, submitLabel, send, kind = 'launch launch-primary', closeOnSend = false) => {
      const area = el('textarea'); area.setAttribute('aria-label', label); area.rows = 3; area.placeholder = placeholder; area.maxLength = 4000;
      const mic = micButton(el), hint = el('p', 'tb-mic-hint');
      const labelRow = el('div', 'tb-label-row'); labelRow.append(el('span', 'tb-label', label));
      const editor = el('div', 'tb-prompt-editor'); editor.append(area, mic);
      const inputs = promptAttachments(area, [], el);
      const box = el('div', 'tb-field'); box.append(labelRow, editor, hint, inputs.root);
      if (data.t3 && task.status === 'working' && !task.question) {
        const info = el('p', 'tb-field-hint tb-queue-hint');
        info.append(icon('info', 'tb-info-icon'),
          'Wenn T3 gerade arbeitet, wird deine Nachricht nach dem aktuellen Lauf verarbeitet. Sie unterbricht ihn nicht.');
        box.append(info);
      }
      body.append(box);
      foot.append(button(submitLabel, kind, async () => {
        if (!area.value.trim()) { area.focus(); hint.textContent = 'Bitte einen Text eingeben.'; return; }
        if (await send(area.value, inputs)) {
          area.value = ''; area.dataset.hasFiles = 'false';
          if (closeOnSend) dialog.close();
          else refreshDetail();
        }
      }));
      setTimeout(() => attachDictation(mic, area, hint));
      return area;
    };
    let focusTarget = null;
    foot.append(button('Schließen', 'tb-btn tb-btn-plain', () => dialog.close()), el('span', 'tb-spacer'));
    if (task.archivedAt) {
      foot.append(button('Endgültig löschen', 'tb-btn tb-btn-danger', async () => { if (await removeTask(task)) dialog.close(); }),
        button('Wiederherstellen', 'launch launch-primary', async () => { if (await act({ action: 'restore', id: task.id }, 'Aus dem Archiv geholt')) dialog.close(); }));
    } else if (task.waitingForUser) {
      body.append(el('p', 'tb-sub', 'Öffne den verknüpften ' + (task.status === 'review' ? 'Review-Thread' : 'Arbeits-Thread') + ' in T3. Nach deiner Entscheidung läuft dieselbe Aufgabe weiter.'));
    } else if (canRecover(task)) {
      if (task.pending === 'message' && task.dispatch.cancelVersion) foot.append(button('Nachricht verwerfen', 'tb-btn tb-btn-danger', async () => {
        if (await confirmAction({
          title: 'Nachricht verwerfen?', acceptLabel: 'Verwerfen', danger: true,
          message: 'Der Hub sendet die Nachricht nicht erneut. Die Karte bleibt unter „Zum Prüfen“. Dort kannst du die Anhänge einzeln entfernen.',
        })) await act({ action: 'move', id: task.id, to: 'human', cancelMessage: task.dispatch.cancelVersion }, 'Nachricht verworfen');
      }));
      for (const action of cardActions(task).reverse()) {
        const style = action.kind === 'primary' ? 'launch launch-primary' : 'tb-btn tb-btn-plain';
        foot.append(button(action.label, style, () => runAction(task, action.id)));
      }
    } else if (task.status === 'working' && task.runtime?.state === 'capacity' && !task.pending) {
      body.append(el('p', 'tb-sub', 'Der Agent ist wegen Anbieter-Limit oder Überlastung gestoppt. Du kannst später mit demselben Modell fortsetzen oder hier ein anderes wählen. Verlauf und Arbeitsordner bleiben erhalten.'));
      const model = el('select'), effort = el('select');
      model.setAttribute('aria-label', 'Modell für die Fortsetzung');
      effort.setAttribute('aria-label', 'Denkstärke für die Fortsetzung');
      for (const group of modelGroups(data.models, providerLabel, null, task.model)) {
        const section = el('optgroup');
        section.label = group.label;
        for (const [id, text] of group.options) section.append(new Option(text, id));
        model.append(section);
      }
      if (data.models.some(entry => entry.id === task.model)) model.value = task.model;
      const setEfforts = () => {
        const selected = data.models.find(entry => entry.id === model.value);
        if (!selected) return;
        effort.replaceChildren(...selected.efforts.map(id => new Option(selected.effortLabels?.[id] ?? EFFORT_LABELS[id] ?? (id || 'Standard'), id)));
        effort.value = selected.efforts.includes(task.effort) ? task.effort : selected.effort;
      };
      setEfforts(); model.addEventListener('change', setEfforts);
      const settings = el('div', 'tb-row'); settings.append(field('Modell', model), field('Stärke', effort)); body.append(settings);
      foot.append(button('Fortsetzen ↗', 'launch launch-primary', async () => {
        if (await act({ action: 'resume', id: task.id, model: model.value, effort: effort.value }, 'Fortsetzung angefordert')) dialog.close();
      }));
    } else if (task.status === 'working' && !task.pending && task.threadId) {
      foot.append(button('Ohne Review zur Prüfung', 'tb-btn tb-btn-plain', () => move(task, 'human')));
      focusTarget = reply(task.question ? 'Antwort auf die Rückfrage' : 'Nachricht an den Agenten', task.question ? 'Deine Antwort …' : 'Zusätzliche Anweisung …',
        'Senden ↗', (text, inputs) => act({ action: 'message', id: task.id, text }, 'Nachricht wird übergeben', inputs));
    } else if (task.status === 'review' && task.threadId && !task.pending) {
      foot.append(button('Review überspringen', 'tb-btn tb-btn-plain', () => move(task, 'human')));
    } else if (task.status === 'human') {
      body.append(el('p', 'tb-sub', '„Erledigt“ schließt nur die Aufgabe ab. Nacharbeit geht an denselben Agenten.'));
      focusTarget = reply('Änderungswunsch für die Nacharbeit', 'Nur ausfüllen, wenn der Agent noch etwas ändern soll …', 'Nacharbeit anfordern ↗',
        (text, inputs) => act({ action: 'move', id: task.id, to: 'working', note: text }, 'Mit Anmerkung zurück an den Agenten', inputs), 'tb-btn tb-btn-back', true);
      const approveButton = button('Als erledigt markieren ✓', 'launch tb-approve', async () => { if (await act({ action: 'move', id: task.id, to: 'done' }, 'Als erledigt markiert')) dialog.close(); });
      foot.append(approveButton);
      // Hide "done" while a rework text is being written; it would contradict the request.
      const syncApprove = () => { approveButton.hidden = !!focusTarget.value.trim() || focusTarget.dataset.hasFiles === 'true'; };
      focusTarget.defaultValue = rejectedRework(task);
      syncApprove();
      focusTarget.addEventListener('input', syncApprove);
    } else if (task.status === 'done') {
      foot.append(button('Archivieren', 'tb-btn tb-btn-plain', async () => { if (await act({ action: 'archive', id: task.id }, 'Archiviert')) dialog.close(); }));
    }
    body.append(...sections);
    const previousHistory = previous?.querySelector('.tb-history');
    const wasExpanded = !!previousHistory?.querySelector('.tb-history-older[open]');
    const expanded = new Set(Array.from(previousHistory?.querySelectorAll('.tb-report[open]') || [], box => box.dataset.entry));
    const collapsed = new Set(Array.from(previousHistory?.querySelectorAll('.tb-report:not([open])') || [], box => box.dataset.entry));
    const previousScroll = previous?.querySelector('.tb-detail')?.scrollTop || 0;
    const entries = historyEntries(task);
    const makeTimeline = events => {
      const timeline = el('ol', 'tb-timeline');
      for (const entry of events) {
        const item = el('li');
        const key = entry.at + '-' + entry.type;
        if (['result', 'verdict'].includes(entry.type) && !expanded.has(key)) collapsed.add(key);
        const actor = ['message', 'rework'].includes(entry.type) && entry.actor === 'Board' ? 'Du' : entry.actor;
        const when = el('time', '', SHORT_DATE_TIME_FMT.format(entry.at) + (entry.type === 'verdict' ? '' : ' · ' + actor));
        item.append(HubReports.history(entry, el, when, collapsed, task.files)); timeline.append(item);
      }
      return timeline;
    };
    const history = detailSection(el, previous, 'tb-history', 'Verlauf', makeTimeline(entries.slice(0, 3)));
    if (entries.length > 3) {
      const older = el('details', 'tb-history-older'); older.open = wasExpanded;
      older.append(el('summary', '', 'Ältere Einträge (' + (entries.length - 3) + ')'), makeTimeline(entries.slice(3)));
      history.append(older);
    }
    // Preserve manual toggles during polling, but start compact again when the run ends.
    history.dataset.running = String(running);
    if (previousHistory?.dataset.running !== history.dataset.running) history.open = running;
    if (entries.length) {
      if (running) historyAnchor.after(history);
      else body.append(history);
    }
    dialog.replaceChildren(head, body, foot);
    body.scrollTop = previousScroll;
  }

  return {
    init(context) {
      ctx = context;
      byId('help-tools').addEventListener('click', () => { showTools(); void load(); });
      byId('task-detail').addEventListener('close', () => { detailId = null; });
    },
    load,
    setActive(on) {
      if (!on) { mode = 'board'; detailId = null; }
      active = on; clearInterval(pollTimer); clearInterval(clockTimer);
      if (on) {
        render(); void load();
        clockTimer = setInterval(() => { if (!document.hidden) refreshRuntimeLabels(); }, 1000);
        pollTimer = setInterval(() => { if (!document.hidden && !busy) void load(); }, 6000);
      }
    },
    /**
     * @param {{mode: 'archive'|'running'|'board', query: string, view: 'grid'|'list', project?: string}} options
     */
    show(options) {
      // Also called when the project list arrives, so project names replace raw folder ids.
      const archiveChanged = (mode === 'archive') !== (options.mode === 'archive');
      mode = options.mode; query = options.query; listView = options.view; listProject = options.project || '';
      if (active && !dragged) render();
      if (archiveChanged && active) void load();
    },
    connectionFailed: () => failed,
    summary() {
      if (!loaded) return failed ? 'Aufgaben nicht erreichbar' : 'Aufgaben werden geladen';
      if (mode === 'archive') {
        let archived = 0, done = 0;
        for (const t of data.tasks) if (t.archivedAt) { archived++; if (t.status === 'done') done++; }
        return archived + ' archiviert · ' + done + ' erledigt · ' + (archived - done) + ' nicht gestartet';
      }
      let open = directSessions().length, working = open, review = 0, human = 0;
      for (const t of data.tasks) {
        if (t.archivedAt) continue;
        if (t.status !== 'done') open++;
        if (boardColumn(t) === 'working') working++;
        else if (boardColumn(t) === 'review') review++;
        else if (boardColumn(t) === 'human') human++;
      }
      if (mode === 'running') return working + ' in Arbeit · ' + review + ' im Review';
      return open + ' offen · ' + working + ' in Arbeit · ' + review + ' im Review · ' + human + ' zum Prüfen';
    },
    shownCount() {
      const count = filteredTasks(mode === 'board' ? boardTasks(data.tasks) : listTasks()).length
        + (mode === 'archive' ? 0 : filteredTasks(directSessions()).length);
      return count + (count === 1 ? ' Aufgabe' : ' Aufgaben');
    },
    dialogOpen: () => byId('task-tools').open || byId('task-form').open || byId('task-detail').open || !!document.querySelector('.hub-confirm[open]'),
    closeDialogs() { detailId = null; cancelConfirmation(); for (const id of ['task-form', 'task-detail', 'task-tools']) if (byId(id).open) byId(id).close(); },
    openNew: (project, guided = false) => openForm(null, project, guided),
  };
}
