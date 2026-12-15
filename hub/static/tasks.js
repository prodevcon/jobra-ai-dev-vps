/**
 * Task UI. The hub (tasks.py) owns validation, transitions and SQLite persistence.
 * DOM state is a snapshot, never authority to restart an agent or clear a claim.
 * @typedef {Object} TaskFilter
 * @property {string} [query] Case-insensitive AND search over text, project and model.
 * @property {string} [provider] Provider ID or 'all'.
 * @property {string} [project] Exact project ID or empty string for all projects.
 */
export const TASK_COLUMNS = [
  { id: 'inbox', label: 'Aufgaben', hint: 'Aufgaben sammeln und starten.' },
  { id: 'working', label: 'In Arbeit', hint: 'Bearbeitung durch den Agenten.' },
  { id: 'review', label: 'Agent-Review', hint: 'Prüfung durch einen zweiten Agenten.' },
  { id: 'human', label: 'Zum Prüfen', hint: 'Abschließen oder Nacharbeit anfordern.' },
  { id: 'done', label: 'Erledigt', hint: 'Von dir als erledigt bestätigt.' },
];

/** Keep the original phase for polling and the correct T3 link while help is needed. */
export function boardColumn(task) {
  if (task.waitingForUser || task.question || (task.threadId && task.pending && task.dispatch?.state === 'failed')) return 'human';
  return task.status;
}

/** Keep stored attachments accessible in the detail view when T3 has no models. */
export function canEditDraft(task, models) {
  return task.status === 'inbox' && !task.archivedAt && models.length > 0;
}

/** UI hints only; the server revalidates every move and preserves claimed dispatches. */
export function taskMoves(task) {
  if (task.archivedAt || task.waitingForUser || task.pending) return [];
  if (task.status === 'inbox') return ['working'];
  if (task.status === 'working') return task.threadId ? ['human'] : ['inbox'];
  if (task.status === 'review') return task.threadId ? ['human'] : [];
  if (task.status === 'human') return ['done'];
  if (task.status === 'done') return ['human'];
  return [];
}
/** Filter a task snapshot without mutating its objects or order.
 * @template {{id: number, project: string, provider: string, title: string, prompt: string,
 *   modelLabel: string, summary?: string|null, reviewResult?: string|null}} T
 * @param {T[]} tasks
 * @param {TaskFilter} [filters={}]
 * @param {(id: string) => string} [projectTitle]
 * @returns {T[]}
 */
export function filterTasks(tasks, { query = '', provider = 'all', project = '' } = {}, projectTitle = id => id) {
  const words = query.toLocaleLowerCase('de').trim().split(/\s+/).filter(Boolean);
  return tasks.filter(task => {
    if ((project && task.project !== project) || (provider !== 'all' && task.provider !== provider)) return false;
    if (!words.length) return true;
    const haystack = ['#' + task.id, task.title, task.prompt, task.summary || '', task.reviewResult || '', task.project, projectTitle(task.project), task.modelLabel]
      .join(' ').toLocaleLowerCase('de');
    return words.every(word => haystack.includes(word));
  });
}
/** Group visible cards in one pass and sort each column without mutating the snapshot. */
export function tasksByColumn(shown) {
  const rank = { high: 0, normal: 1, low: 2 };
  const byStatus = Object.fromEntries(TASK_COLUMNS.map(column => [column.id, []]));
  for (const task of shown) byStatus[boardColumn(task)]?.push(task);
  byStatus.done.sort((a, b) => (b.doneAt || 0) - (a.doneAt || 0));
  byStatus.inbox.sort((a, b) => rank[a.priority] - rank[b.priority] || a.createdAt - b.createdAt);
  for (const id of ['working', 'review', 'human']) byStatus[id].sort((a, b) => b.updatedAt - a.updatedAt);
  return byStatus;
}

/** Restore only a rejected draft. Never replay an uncertain delivery. */
export function rejectedRework(task) {
  if (task.status !== 'human' || task.phase !== 'blocked' || task.pending ||
      !task.dispatch?.error?.startsWith('Zugriff in T3 geändert. Vor der Nacharbeit')) return '';
  const last = task.events?.findLast(e => ['rework','message','resume','sent','continuation','result'].includes(e.type));
  if (last?.type !== 'rework' || last.actor !== 'Board' || last.text.length >= 4000) return '';
  return last.text.replace(/^Nacharbeit angefordert: /, '');
}

/** Read only events from the current delivery, even when a thread is reused. */
export function liveEvent(task, type) {
  if (!['working', 'review'].includes(task.status) || task.pending || task.progress !== 'T3 arbeitet …') return;
  const event = task.events?.findLast(e => [type, 'running', 'bind', 'sent'].includes(e.type));
  return event?.type === type ? event : undefined;
}

/** Keep older reports, but show the current answer only in its dedicated section. */
export function historyEntries(task) {
  const shown = new Set();
  return [...task.events].reverse().filter(e => {
    if (['claim', 'bind', 'sent', 'running', 'review'].includes(e.type)) return false;
    if (e.type === 'dispatch') return e.text.startsWith('Übergabe fehlgeschlagen');
    if (e.type === 'progress' && (e.text === task.progress || ['T3 arbeitet …', 'T3 bereitet den Lauf vor …',
      'T3 startet …', 'Eingereiht · wartet auf Start', 'Warte auf Bestätigung der Nachricht in T3.'].includes(e.text))) return false;
    if (shown.has(e.type)) return true;
    const body = { result: task.summary, question: task.question, verdict: task.reviewResult,
      continuation: task.summary || task.progress }[e.type];
    const prefix = /^(?:Ergebnis gemeldet|Klärung nötig|Rückfrage): |^Agent-Review Runde \d+: [^.]+\. /;
    // The history field includes the prefix in its 4000-character limit.
    const value = e.text.replace(prefix, '');
    if (!body || (value !== body && !(e.text.length === 4000 && body.startsWith(value)))) return true;
    shown.add(e.type);
    return false;
  });
}

/** Derive activity from the run state, with elapsed time computed locally. */
export function statusLine(task, now = Date.now()) {
  if (task.status === 'done') return null;
  if (rejectedRework(task)) return { kind: 'wait', text: 'Nacharbeit noch nicht gesendet. Dein Text liegt als Entwurf bereit.' };
  if (task.waitingForUser) return { kind: 'wait', text: task.status === 'review' ? 'Freigabe oder Rückfrage im Review' : 'Freigabe oder Rückfrage im Arbeits-Thread' };
  if (task.phase === 'blocked') return { kind: 'error', text: task.dispatch?.error || 'Klärung nötig · kein Review gestartet' };
  if (task.syncPending) return { kind: 'wait', text: 'T3-Abgleich ausstehend' };
  if (task.dispatch?.state === 'failed' && task.pending) return { kind: 'error', text: 'Übergabe fehlgeschlagen: ' + task.dispatch.error };
  if (task.status === 'human' && task.summary && task.reviewResult && !task.reviewVerdict &&
      task.dispatch?.error === 'Kein eindeutiges Ergebnis. Bitte in T3 prüfen.')
    return { kind: 'wait', text: 'Review ohne Urteil · bitte Arbeitsbericht prüfen' };
  if (task.runtime?.state === 'capacity') return { kind: 'paused', text: 'Wartet auf Modell · Agent läuft nicht' };
  if (task.dispatch?.state === 'failed' && task.dispatch.error) return { kind: 'error', text: task.dispatch.error };
  if (task.progress && /^(T3-Status|Ausgewähltes Modell|Bitte Rückfrage)/.test(task.progress))
    return { kind: 'wait', text: task.progress };
  const waiting = { start: 'Wird an den Verteiler übergeben …', review: 'Agent-Review wird gestartet …', message: 'Nachricht wird übergeben …' };
  if (task.pending) return { kind: 'wait', text: waiting[task.pending] || 'Wird übergeben …' };
  if (task.runtime?.state === 'failed') return { kind: 'error', text: 'Agent gestoppt · Fehler im Thread prüfen' };
  if (task.question) return { kind: 'question', text: 'Rückfrage: ' + task.question };
  if (task.progress === 'Eingereiht · wartet auf Start' && ['working', 'review'].includes(task.status)) {
    const queued = task.events?.findLast(e => ['sent', 'bind'].includes(e.type));
    return { kind: 'wait', text: queued?.type === 'sent' ? 'Nachricht eingereiht · wartet auf den nächsten Lauf' : task.progress };
  }
  const clock = liveEvent(task, 'running');
  const state = task.runtime?.state || (clock && 'running');
  if (['working', 'review'].includes(task.status) && state) {
    if (state === 'running') {
      const start = clock?.at ?? Date.parse(task.runtime?.startedAt);
      const seconds = Math.max(0, Math.floor((now - start) / 1000));
      const minutes = Number.isFinite(seconds) ? Math.floor(seconds / 60) : null;
      const elapsed = minutes === null ? '' : minutes < 60 ? ' seit ' + (minutes ? minutes + ' Min. ' : '') + seconds % 60 + ' Sek.' : ' seit ' + Math.floor(minutes / 60) + ' Std. ' + (minutes % 60) + ' Min.';
      return { kind: 'work', text: (task.status === 'review' ? 'Prüft' : 'Arbeitet') + elapsed };
    }
    const labels = { preparing: 'Lauf wird vorbereitet …', starting: 'Agent startet …', waiting: 'Lauf wartet', queued: 'Eingereiht · wartet auf Start',
      completed: 'Lauf beendet', interrupted: 'Lauf unterbrochen', cancelled: 'Lauf abgebrochen', rolled_back: 'Lauf zurückgesetzt', unknown: 'Laufstatus nicht verfügbar' };
    if (labels[state]) return { kind: ['preparing', 'starting', 'queued'].includes(state) ? 'wait' : 'paused', text: labels[state] };
  }
  if (task.status === 'review') return { kind: 'review', text: (task.reviewerLabel || 'Agent') + ' prüft · Runde ' + task.reviewRound + ' von ' + task.maxReviews };
  if (task.status === 'working' && task.progress) return { kind: 'work', text: task.progress };
  return null;
}
/** Describe the current review outcome or correction phase, if applicable. */
export function phaseBadge(task) {
  if (task.status === 'working' && task.phase === 'fix') return { kind: 'fix', text: 'Fix' };
  if (task.status === 'human' && task.reviewVerdict === 'ok') return { kind: 'ok', text: 'Review ✓' };
  if (task.status === 'human' && task.reviewVerdict === 'changes') return { kind: 'open', text: 'Befunde offen' };
  if (task.status === 'human' && task.reviewer === 'none') return { kind: 'none', text: 'Ohne Review' };
  return null;
}

/** The board and detail dialog must expose the same recovery options for an unclaimed attempt. */
export function canRecover(task) {
  return Boolean(task.pending && !task.waitingForUser && !task.dispatch?.claimed &&
    (task.dispatch?.state === 'failed' || task.dispatch?.cancelVersion));
}

/** Offer retries only for unclaimed failures. Waiting threads need attention in T3. */
export function cardActions(task) {
  if (task.waitingForUser) return [];
  if (task.status === 'working' && task.runtime?.state === 'capacity' && !task.pending) return [{ id: 'resume', label: 'Modell wählen & fortsetzen', kind: 'plain' }];
  if (task.status === 'inbox') return [{ id: 'start', label: 'Starten ↗', kind: 'primary' }];
  if (canRecover(task)) {
    // A missing model is still polled automatically. Retry only a rejected attempt.
    const actions = task.dispatch.state === 'failed' ? [{ id: 'retry', label: 'Erneut senden', kind: 'primary' }] : [];
    if (task.pending === 'start') actions.push({ id: 'inbox', label: 'Zurück in Eingang', kind: 'plain' });
    if (task.pending === 'review' || task.pending === 'resume') actions.push({
      id: 'human', label: task.pending === 'review' ? 'Review überspringen' : 'Zur Prüfung', kind: 'plain',
    });
    return actions;
  }
  if (task.status === 'working' && task.question && !task.pending) return [{ id: 'answer', label: 'Antworten', kind: 'primary' }];
  if (task.status === 'human') return [{ id: 'rework', label: 'Nacharbeit', kind: 'back', hint: 'Änderungswunsch eingeben und an den Agenten zurücksenden.' }, { id: 'approve', label: 'Erledigt', kind: 'ok', hint: 'Schließt die Aufgabe im Board ab. Kein Merge oder Deployment.' }];
  if (task.status === 'done') return [{ id: 'archive', label: 'Archivieren', kind: 'plain' }];
  return [];
}

/** Exclude archived cards before filtering the board. */
export function boardTasks(tasks) {
  return tasks.filter(task => !task.archivedAt);
}
/** Match the visible work and review columns, excluding cards awaiting human input. */
export function isRunning(task) {
  return !task.archivedAt && ['working', 'review'].includes(boardColumn(task));
}
/** Show the most recently updated work first. */
export function runningTasks(tasks) {
  return tasks.filter(isRunning)
    .sort((a, b) => b.updatedAt - a.updatedAt || b.id - a.id);
}
/** List archived cards in descending archive order. */
export function archivedTasks(tasks) {
  return tasks.filter(task => task.archivedAt).sort((a, b) => b.archivedAt - a.archivedAt || b.id - a.id);
}
/** Count unfinished, unarchived tasks for the navigation badge. */
export function openTaskCount(tasks) {
  let count = 0;
  for (const task of tasks) if (!task.archivedAt && task.status !== 'done') count++;
  return count;
}
/** Count archived tasks independently of the current search. */
export function countArchived(tasks) {
  let count = 0;
  for (const task of tasks) if (task.archivedAt) count++;
  return count;
}
