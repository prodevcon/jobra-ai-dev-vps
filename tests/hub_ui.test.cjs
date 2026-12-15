'use strict';
// High-risk frontend invariants: XSS sanitization, polling/ETag stability and action safety.
const test = require('node:test');
const assert = require('node:assert/strict');
const board = require('../hub/static/board.js');
const tasksUI = require('../hub/static/tasks.js');
const taskForm = require('../hub/static/task-form.js');
const taskInputs = require('../hub/static/task-inputs.js');
const { toolOverview } = require('../hub/static/models.js');
const { routeFromHash, hashFromRoute, t3EntryUrl, validT3Url } = require('../hub/static/app.js');
const { projectLabel, groupLabel, filterProjects, projectBadge, projectPaths, projectDotColor, projectGroups } =
  require('../hub/static/projects.js');
const reports = require('../hub/static/reports.js');
const { iconMarkup } = require('../hub/static/ui.js');

function el(tag, cls, text) {
  return { tag, cls, dataset: {}, children: text === undefined ? [] : [text],
    append(...items) { this.children.push(...items); } };
}
function nodes(node, tag) {
  if (typeof node === 'string') return [];
  return [...(node.tag === tag ? [node] : []), ...node.children.flatMap(child => nodes(child, tag))];
}
const textOf = node => typeof node === 'string' ? node : node.children.map(textOf).join('');

function pollingBoard(fetch, setCount = () => {}) {
  const document = { getElementById: () => ({ open: false, addEventListener() {} }) };
  const ui = board.createTaskBoard({ document, fetch });
  ui.init({ setCount, projects: () => [] });
  return ui;
}

test('reports never emit active HTML, unsafe links or cross-task attachments', () => {
  const url = '/api/tasks/7/files/' + 'a'.repeat(32);
  const files = [{ name: 'design_1797121419016.jpg', kind: 'image', url }];
  const rendered = reports.render(
    '<script>alert(1)</script> <img src=x> ![ext](https://example.invalid/a) ' +
    '[js](javascript:alert(1)) [proto](//example.invalid) [cred](https://u@example.invalid) ' +
    '[file](file:///data/private.txt) [other](/api/tasks/8/files/' + 'b'.repeat(32) + ') ' +
    '[ok](https://example.invalid/ok) [local](' + url + ')', el, files);

  for (const forbidden of ['script', 'img', 'iframe', 'style']) {
    assert.equal(nodes(rendered, forbidden).length, 0);
  }
  const links = nodes(rendered, 'a');
  assert.deepEqual(links.map(a => a.href), ['https://example.invalid/ok', url]);
  assert.ok(links.every(a => a.rel === 'noopener noreferrer' && a.target === '_blank'));
  assert.doesNotMatch(textOf(rendered), /file:|private\.txt/);

  // Cross-task attachments are dropped; matching task files get preview + download.
  assert.equal(reports.attachments({ id: 8, files }, el), null);
  const gallery = reports.attachments({ id: 7, files }, el);
  assert.deepEqual(nodes(gallery, 'img').map(n => n.src), [url]);
  assert.equal(nodes(gallery, 'a').at(-1).href, url + '/download');
});

test('HTML cards offer only download and report links open the source', () => {
  const files = ['index.html', 'page.htm', 'README.md', 'photo.jpg'].map((name, i) => ({
    name, kind: ['html', 'html', 'text', 'image'][i], url: '/api/tasks/7/files/' + String(i).repeat(32),
  }));
  const cards = nodes(reports.attachments({ id: 7, files }, el), 'article');
  for (const i of [0, 1]) {
    const { name, url } = files[i];
    const links = nodes(cards[i], 'a');
    assert.deepEqual(links.map(textOf), ['Download']);
    assert.equal(links[0].href, url + '/download');
    assert.equal(links[0].download, name);
    const report = reports.render('[Page](' + url + ') [Line](' + url + '/source)', el, files);
    assert.deepEqual(nodes(report, 'a').map(a => a.href), [url + '/source', url + '/source']);
  }
  assert.deepEqual(nodes(cards[2], 'a').map(textOf), ['MDREADME.md', 'Lesen ↗', 'Download']);
  assert.deepEqual(nodes(cards[3], 'a').map(textOf), ['photo.jpg', 'Vorschau ↗', 'Download']);
});

test('board polling prevents overlap and revalidates with ETag 304', async () => {
  const card = { id: 1, title: 'T', prompt: 'P', project: 'G1/p01', provider: 'a',
    modelLabel: 'A1', status: 'inbox', priority: 'normal', createdAt: 1, updatedAt: 1 };
  const replies = [];
  const slow = pollingBoard(() => new Promise(resolve => replies.push(resolve)));
  const first = slow.load();
  await slow.load();
  assert.equal(replies.length, 1);
  replies[0]({ ok: true, json: async () => ({ tasks: [card], models: [] }) });
  await first;
  assert.equal(slow.shownCount(), '1 Aufgabe');

  const payload = JSON.stringify({ tasks: [card], models: [] });
  const tags = [];
  let updates = 0;
  const cached = pollingBoard(async (_url, { headers }) => {
    tags.push(headers['If-None-Match']);
    if (tags.length === 3) return { status: 304 };
    return { ok: true, status: 200, headers: new Headers({ ETag: '"b-123"' }), text: async () => payload };
  }, () => updates++);
  await cached.load();
  await cached.load();
  await cached.load();
  assert.deepEqual(tags, [undefined, '"b-123"', '"b-123"']);
  assert.equal(cached.connectionFailed(), false);
  assert.equal(updates, 1);
});

test('archive requests supersede stale polls and keep the count on the active board', async () => {
  const requests = [], counts = [];
  const ui = pollingBoard(url => new Promise(resolve => requests.push({ url, resolve })),
    (_, archived) => counts.push(archived));
  const reply = tasks => ({ ok: true, json: async () => ({ tasks, archivedCount: 1, models: [] }) });
  const active = ui.load();
  ui.show({ mode: 'archive', query: '' });
  const archive = ui.load();
  assert.deepEqual(requests.map(r => r.url), ['/api/tasks', '/api/tasks?archive=1']);
  requests[1].resolve(reply([{ id: 1, archivedAt: 12, status: 'done', project: 'G1/p01' }]));
  await archive;
  requests[0].resolve(reply([]));
  await active;
  assert.equal(ui.shownCount(), '1 Aufgabe');
  ui.show({ mode: 'board', query: '' });
  const next = ui.load();
  assert.equal(requests[2].url, '/api/tasks');
  requests[2].resolve(reply([]));
  await next;
  assert.deepEqual(counts, [1, 1]);
});

test('running list preserves its own project, search and layout in the URL', () => {
  const hash = hashFromRoute({ section: 'running', query: 'Größe', project: 'G1/p01', view: 'grid' });
  assert.equal(hash, '#/tasks/running?q=Gr%C3%B6%C3%9Fe&project=G1%2Fp01&view=grid');
  assert.equal(routeFromHash(hash).project, 'G1/p01');
  assert.equal(routeFromHash(hash).view, 'grid');
  assert.equal(hashFromRoute({ ...routeFromHash(hash), query: '', section: 'tasks' }), '#/tasks');
  assert.equal(routeFromHash(hash).section, 'running');
  assert.equal(routeFromHash(hash).query, 'Größe');
});

test('running rows and navigation count follow work and review transitions', async () => {
  const tasks = ['inbox', 'working', 'review', 'human', 'done'].map((status, id) =>
    ({ status, id, updatedAt: id, title: 'Test ' + id, project: 'G1/p01' }));
  tasks.push({ status: 'working', archivedAt: 5 }, { status: 'working', question: 'Antwort?' });
  const counts = [];
  const ui = pollingBoard(async () => ({ ok: true, json: async () => ({ tasks, models: [] }) }),
    (_, __, running) => counts.push(running));
  ui.show({ mode: 'running', query: '' });
  await ui.load();
  assert.deepEqual(tasksUI.runningTasks(tasks).map(task => task.id), [2, 1]);
  assert.equal(ui.summary(), '1 in Arbeit · 1 im Review');
  assert.equal(ui.shownCount(), '2 Aufgaben');
  ui.show({ mode: 'running', query: '', project: 'G2/p02', view: 'grid' });
  assert.equal(ui.shownCount(), '0 Aufgaben');
  ui.show({ mode: 'running', query: 'Test #1', project: 'G1/p01', view: 'list' });
  assert.equal(ui.shownCount(), '1 Aufgabe');
  ui.show({ mode: 'running', query: '' });
  tasks[2].waitingForUser = true;
  await ui.load();
  assert.equal(ui.shownCount(), '1 Aufgabe');
  assert.deepEqual(counts, [2, 1]);
});

test('direct T3 sessions count on the board and in filtered work, never in the archive', async () => {
  const sessions = [{ title: 'Direkt', project: 'G2/p02', model: 'A1', provider: 'a' }];
  const ui = pollingBoard(async () => ({ ok: true, json: async () => ({ tasks: [], models: [], t3: { sessions } }) }));
  await ui.load();
  assert.equal(ui.shownCount(), '1 Aufgabe');
  assert.match(ui.summary(), /^1 offen · 1 in Arbeit/);
  ui.show({ mode: 'running', query: 'Direkt', project: 'G2/p02' });
  assert.equal(ui.summary(), '1 in Arbeit · 0 im Review');
  assert.equal(ui.shownCount(), '1 Aufgabe');
  ui.show({ mode: 'running', query: '', project: 'G1/p01' });
  assert.equal(ui.shownCount(), '0 Aufgaben');
  ui.show({ mode: 'archive', query: '' });
  assert.equal(ui.shownCount(), '0 Aufgaben');
});

test('board cards group status and time above the full project name', () => {
  const base = { project: 'G1/p01', priority: 'normal', updatedAt: 100000, doneAt: 50000 };
  const name = 'Gruppe 1: Projekt A';
  for (const [fields, label] of [
    [{ status: 'working', phase: 'fix' }, 'Fix'],
    [{ status: 'human', reviewer: 'none' }, 'Ohne Review'],
    [{ status: 'human', reviewVerdict: 'changes', priority: 'high' }, 'Befunde offen'],
    [{ status: 'human', reviewVerdict: 'ok' }, 'Review ✓'],
    [{ status: 'done' }, 'Erledigt'],
  ]) {
    const [top, project] = board.cardHeader(el, { ...base, ...fields }, name);
    const [badges, time] = top.children;
    assert.equal(textOf(badges.children[0]), label);
    if (fields.priority === 'high') assert.equal(textOf(badges.children[1]), 'Hoch');
    assert.equal(time.tag, 'time');
    assert.equal(time.dateTime, new Date(fields.status === 'done' ? base.doneAt : base.updatedAt).toISOString());
    assert.match(textOf(time), /\d\d:\d\d$/);
    assert.equal(textOf(project), name);
  }
  const link = el('a', 'tb-thread', 'Review ↗');
  const [top] = board.cardHeader(el, { ...base, status: 'review' }, name, link);
  assert.deepEqual(nodes(top, 'a'), [link]);
});

test('task details preview only the prompt and preserve opened sections during polling', () => {
  const prompt = 'Zeile 1\nZeile 2\nZeile 3\nZeile 4';
  const text = Object.assign(el('p', '', prompt), { textContent: prompt });
  const preview = board.detailSection(el, null, 'tb-prompt', 'Aufgabentext', text);
  assert.equal(textOf(preview.children[0].children[1]), prompt);
  assert.equal(preview.children[1], text);
  const previous = { querySelector: selector => selector === '.tb-attachments[open]' };
  for (const name of ['tb-summary', 'tb-attachments', 'tb-history']) {
    const section = board.detailSection(el, null, name, 'Titel', text);
    assert.equal(section.tag, 'details');
    assert.equal(section.open, false);
    assert.equal(textOf(section.children[0]), 'Titel');
    assert.equal(board.detailSection(el, previous, name, 'Titel', text).open, name === 'tb-attachments');
  }
});

test('offline drafts keep the detail view until the model catalog returns', () => {
  const draft = { status: 'inbox', attachments: [{ id: 'file' }] };
  assert.equal(tasksUI.canEditDraft(draft, []), false);
  assert.equal(tasksUI.canEditDraft(draft, [{ id: 'A1' }]), true);
  assert.equal(tasksUI.canEditDraft({ ...draft, archivedAt: 1 }, [{ id: 'A1' }]), false);
});

test('draft attachment edits preserve unavailable assignments but starting needs available models', () => {
  const draft = { model: 'A1', effort: 'high', reviewer: 'B1' };
  const modelOf = id => id === 'C1' ? { efforts: ['low', 'high'], effort: 'low' } : null;
  assert.deepEqual(taskForm.modelFields(draft, draft, modelOf), {});
  assert.deepEqual(taskForm.modelFields(draft, { ...draft, reviewer: 'C1' }, modelOf), { reviewer: 'C1' });
  assert.equal(taskForm.modelFields(draft, { ...draft, model: 'C1' }, modelOf, true), null);
  assert.equal(taskForm.modelFields(draft, { ...draft, reviewer: 'C1' }, modelOf, true), null);
});

test('a catalog fallback applies at launch without silently editing the draft', () => {
  const draft = { model: 'A1', effort: 'high', reviewer: 'none' };
  const values = { ...draft };
  const reduced = () => ({ efforts: ['low'], effort: 'low' });
  assert.deepEqual(taskForm.modelFields(draft, values, reduced), {});
  assert.deepEqual(taskForm.modelFields(draft, values, reduced, true), { ...draft, effort: 'low' });
  assert.deepEqual(taskForm.modelFields(draft, values, () => null), {});
  assert.deepEqual(values, draft);
  assert.deepEqual(taskForm.modelFields(draft, { ...values, effort: 'low' }, reduced), { model: 'A1', effort: 'low' });
});

test('unclaimed starts, reviews and resumptions have a safe way out', () => {
  for (const [pending, target] of [['start', 'inbox'], ['review', 'human'], ['resume', 'human']]) {
    const task = { status: pending === 'review' ? 'review' : 'working', pending,
      threadId: pending === 'start' ? null : 'work-thread', dispatch: { state: 'sent', claimed: false } };
    const actions = () => tasksUI.cardActions(task).map(a => a.id);
    assert.deepEqual(actions(), []);
    task.dispatch.cancelVersion = 'version';
    assert.deepEqual(actions(), [target]);
    task.dispatch.state = 'failed';
    assert.deepEqual(actions(), ['retry', target]);
    task.dispatch.claimed = true;
    assert.deepEqual(actions(), []);
  }
});

test('waiting, claimed failures and rejected rework obey safety invariants', () => {
  // Waiting cards appear once in human review and block all moves/actions.
  for (const status of ['working', 'review']) {
    const waiting = { status, threadId: 't1', waitingForUser: true };
    const columns = tasksUI.tasksByColumn([waiting]);
    assert.deepEqual(columns.human, [waiting]);
    assert.deepEqual(columns[status], []);
    assert.deepEqual(tasksUI.taskMoves(waiting), []);
    assert.deepEqual(tasksUI.cardActions(waiting), []);
  }
  const limited = { status: 'working', runtime: { state: 'capacity' }, dispatch: { state: 'failed', error: 'Limit' } };
  assert.equal(tasksUI.statusLine(limited).kind, 'paused');
  assert.equal(tasksUI.cardActions(limited)[0].id, 'resume');
  // Claimed failed dispatches must never offer retry or manual move (prevents double-start).
  const claimedFail = { status: 'working', pending: 'start', dispatch: { state: 'failed', claimed: true } };
  assert.deepEqual(tasksUI.taskMoves(claimedFail), []);
  assert.deepEqual(tasksUI.cardActions(claimedFail), []);
  const unclaimedFail = { status: 'working', pending: 'start', dispatch: { state: 'failed', claimed: false } };
  assert.deepEqual(tasksUI.cardActions(unclaimedFail).map(a => a.id), ['retry', 'inbox']);

  // Draft recovery applies only to pre-dispatch mode rejections, never uncertain deliveries.
  const rejected = {
    status: 'human', phase: 'blocked', pending: null,
    dispatch: { error: 'Zugriff in T3 geändert. Vor der Nacharbeit ursprünglichen Modus wiederherstellen.' },
    events: [{ type: 'rework', actor: 'Board', text: 'Nacharbeit angefordert: Meine Notiz' }, { type: 'claim' }],
  };
  assert.equal(tasksUI.rejectedRework(rejected), 'Meine Notiz');
  assert.equal(tasksUI.rejectedRework({ ...rejected, dispatch: { error: 'Zustellung unklar' } }), '');
  rejected.events.push({ type: 'sent' });
  assert.equal(tasksUI.rejectedRework(rejected), '');
});

test('icon allowlist rejects unknown or injected names', () => {
  assert.match(iconMarkup('folder'), /^<svg viewBox="0 0 24 24"/);
  for (const bad of ['unknown', '__proto__', '<script>']) {
    assert.throws(() => iconMarkup(bad), /Unknown hub icon/);
  }
});

test('file selection, drop, paste and removal preserve the prompt and send only new files', async t => {
  // Exercise the same DOM listeners as the task and reply forms without starting a browser.
  function control(tag, cls, text) {
    const element = Object.assign(new EventTarget(), el(tag, cls, text));
    element.setAttribute = (key, value) => { element[key] = value; };
    element.replaceChildren = () => { element.children = []; };
    element.focus = () => {};
    element.classList = { remove() {} };
    return element;
  }
  global.document = { createElement: tag => Object.assign(control(tag), {
    firstElementChild: { cloneNode: () => el('svg') },
  }) };
  t.after(() => { delete global.document; });
  const area = control('textarea'); area.value = 'Bitte prüfen.';
  const stored = { id: 'old', name: 'alt.txt', size: 5 };
  const inputs = taskInputs.promptAttachments(area, [stored], control);
  const [picker, zone, list] = inputs.root.children;
  assert.ok(picker.multiple && picker.accept.includes('.pdf'));
  const first = new File(['# A\n'], 'Maße.md');
  const image = new File([new Uint8Array([0, 255, 10])], 'Screenshot.PNG');
  picker.files = [first]; picker.dispatchEvent(new Event('change'));
  const drop = files => zone.dispatchEvent(Object.assign(new Event('drop', { cancelable: true }), { dataTransfer: { files } }));
  assert.equal(drop([new File(['foo'], 'bad.exe')]), false);
  assert.match(inputs.error.textContent, /Dateiformat/);
  drop([new File(['B'], 'remove.txt')]);
  const paste = files => area.dispatchEvent(Object.assign(new Event('paste', { cancelable: true }), { clipboardData: { files } }));
  assert.equal(paste([]), true);
  assert.equal(paste([image]), false);
  assert.equal(area.value, 'Bitte prüfen.');
  assert.equal(area.dataset.hasFiles, 'true');
  const remove = index => nodes(list, 'button')[index].dispatchEvent(new Event('click'));
  remove(0); remove(1);
  assert.deepEqual(inputs.removed, ['old']);
  assert.deepEqual(inputs.files, [first, image]);
  const hashes = nodes(list, 'code');
  const expected = require('node:crypto').createHash('sha256').update('# A\n').digest('hex');
  assert.equal(await taskInputs.previewDigest(first), expected);
  assert.equal(hashes.length, 2);
  assert.equal(hashes[0].textContent, expected.slice(0, 12));
  const payload = { action: 'update', id: 1, prompt: area.value, removeAttachments: inputs.removed };
  const request = taskInputs.taskRequest(payload, inputs.files);
  assert.equal(request.headers['Content-Type'], 'application/vnd.hub.task');
  const bytes = Buffer.from(await request.body.arrayBuffer()), end = bytes.indexOf(10);
  assert.deepEqual(JSON.parse(bytes.subarray(0, end)), { ...payload, uploads: [
    { name: first.name, size: first.size }, { name: image.name, size: image.size },
  ] });
  assert.deepEqual(bytes.subarray(end + 1), Buffer.concat([Buffer.from('# A\n'), Buffer.from([0, 255, 10])]));
  remove(0); remove(0);
  assert.equal(area.dataset.hasFiles, 'false');
  assert.equal(taskInputs.taskRequest(payload, inputs.files).body, JSON.stringify(payload));
});

test('history keeps previous rounds and errors while the active delivery owns its clock', () => {
  const result = { type: 'result', text: 'Ergebnis gemeldet: Bericht' };
  const failure = { type: 'dispatch', text: 'Übergabe fehlgeschlagen: offline' };
  const note = { type: 'rework', text: 'Nacharbeit angefordert: Neu' };
  const comment = { type: 'commentary', text: 'Teste' };
  const task = { status: 'working', progress: 'T3 arbeitet …', summary: 'Bericht',
    events: [result, failure, { ...result }, note, { type: 'claim' }, { type: 'sent' },
      { type: 'running', at: 1000 }, comment] };
  assert.deepEqual(tasksUI.historyEntries(task), [comment, note, failure, result]);
  assert.equal(tasksUI.statusLine(task, 122000).text, 'Arbeitet seit 2 Min. 1 Sek.');
  assert.equal(tasksUI.liveEvent(task, 'commentary'), comment);
  task.events.push({ type: 'sent' });
  assert.equal(tasksUI.liveEvent(task, 'commentary'), undefined);
  assert.equal(tasksUI.liveEvent(task, 'running'), undefined);
});

test('human review needs explicit rework and displays each current report once', () => {
  const task = { status: 'human', summary: 'x'.repeat(4000), reviewResult: 'OK\nPasst', events: [
    { type: 'result', text: ('Ergebnis gemeldet: ' + 'x'.repeat(4000)).slice(0, 4000) },
    { type: 'verdict', text: 'Agent-Review Runde 1: passt. OK\nPasst' },
    { type: 'progress', text: 'T3 bereitet den Lauf vor …' },
  ] };
  assert.deepEqual(tasksUI.taskMoves(task), ['done']);
  assert.deepEqual(tasksUI.historyEntries(task), []);
  const message = reports.history({ type: 'commentary', text: 'Nachricht: Prüfe `wrap`' }, el, el('time'), new Set());
  assert.equal(textOf(message), 'Nachricht: Prüfe wrap');
  assert.equal(nodes(message, 'details').length, 0);
});

test('demo labels are searchable while navigation and project IDs use the checkout folders', () => {
  const projects = [
    { id: 'client_01/project_a', group: 'client_01', name: 'project_a' },
    { id: 'client_02/project_b', group: 'client_02', name: 'project_b' },
  ];
  assert.deepEqual(projects.map(p => groupLabel(p.group)), ['Kunde 01', 'Kunde 02']);
  assert.deepEqual(projects.map(projectLabel), ['Projekt A', 'Projekt B']);
  for (const query of ['Kunde 01 Projekt A', 'client_01/project_a']) {
    assert.deepEqual(filterProjects(projects, { query }), [projects[0]]);
  }
  assert.equal(hashFromRoute({ group: projects[0].group }), '#/projects/group/client_01');
  assert.equal(projectLabel({ id: 'projekte/mein_projekt_01', name: 'mein_projekt_01' }), 'Mein Projekt 01');
});

test('first task is editable with approval and no automatic review', () => {
  const task = taskForm.firstTask({ id: 'client_01/project_a', head: '1234567' });
  assert.equal(task.access, 'approval');
  assert.equal(task.reviewer, 'none');
  assert.equal(task.workspace, 'worktree');
  assert.match(task.prompt, /wrap\.py/);
  const fresh = taskForm.firstTask({ id: 'projekte/first', head: null });
  assert.doesNotMatch(fresh.prompt, /wrap\.py/);
  assert.equal(fresh.workspace, 'root');
});

test('T3 setup opens after pairing and stays reachable after providers become ready', () => {
  const origin = 'http://t3.localhost:8171';
  const ready = { t3: { online: true, providers: [{ready:false}, {ready:true}] }, models: [{id:'demo'}] };
  const fresh = { t3: { online: true, providers: [] }, models: [] };
  const paired = new URL(t3EntryUrl(origin, fresh, { credential: 'sample+&=' }));
  assert.equal(paired.pathname, '/welcome');
  assert.equal(paired.search, '');
  assert.equal(new URLSearchParams(paired.hash.slice(1)).get('token'), 'sample+&=');
  assert.equal(t3EntryUrl(origin, { ...ready, models:[] }), origin + '/welcome');
  assert.equal(t3EntryUrl(origin, { ...ready, models:[{isHidden:true}] }), origin + '/');
  assert.equal(t3EntryUrl(origin, ready), origin + '/');
  assert.equal(t3EntryUrl(origin, ready, { setup:true }), origin + '/welcome');
  assert.equal(t3EntryUrl(origin, ready, { credential:'sample' }), origin + '/pair#token=sample');
  assert.equal(t3EntryUrl(origin, undefined, { setup:true, credential:'sample' }), origin + '/welcome#token=sample');
  assert.equal(t3EntryUrl(origin, { t3:{ online:false }, models:[] }), origin + '/');
  assert.equal(t3EntryUrl('https://demo.example.ts.net:8443/', fresh), 'https://demo.example.ts.net:8443/welcome');
});

test('T3 setup is a single primary action below the provider panel, including pending sign-ins', () => {
  const url = 'http://t3.localhost:8171/welcome';
  for (const providers of [[], ['codex', 'claudeAgent', 'antigravity'].map(id => ({ id, label:id, ready:false }))]) {
    const body = toolOverview({ online:true, providers }, [], el, () => el('svg'), url);
    const [heading, panel, setup] = body.children[0].children;
    assert.match(textOf(heading), /Anbieter/);
    assert.equal(panel.cls, 'tools-panel');
    assert.equal(nodes(panel, 'details').length, providers.length);
    assert.deepEqual(nodes(body, 'a'), [setup]);
    assert.match(setup.cls, /launch-primary/);
    assert.equal(textOf(setup), 'Anbieter in T3 einrichten ↗');
    assert.equal(setup.href, url);
    assert.equal(setup.target, '_blank');
    assert.equal(setup.rel, 'noopener noreferrer');
  }
});

test('empty task catalog offers setup only for a connected T3 with no models', () => {
  const url = 'http://t3.localhost:8171/welcome';
  const links = (online, providers, link = url, models = []) =>
    nodes(toolOverview({ online, providers }, models, el, () => el('svg'), link), 'a');
  assert.equal(links(true, [{ id:'codex', ready:true }]).length, 1);
  assert.equal(links(true, [{ id:'codex', ready:true }], url, [{provider:'codex', label:'Demo'}]).length, 0);
  assert.equal(links(true, [{ id:'codex', ready:true }], url, [{provider:'codex', isHidden:true}]).length, 0);
  assert.equal(links(true, [], '').length, 0);
  assert.equal(links(false, []).length, 0);
});

test('HTTP T3 links are limited to a separate port on a local Hub', () => {
  const local = new URL('http://127.0.0.1:8170');
  const remote = new URL('https://demo.example.ts.net');
  assert(validT3Url('https://demo.example.ts.net:8443', remote));
  assert(validT3Url('http://t3.localhost:8171', local));
  assert(!validT3Url('http://t3.localhost:8171', remote));
  for (const addr of ['http://127.0.0.1:8171', 'http://localhost:8171', 'http://other.localhost:8171',
    'http://t3.localhost:8170', 'http://t3.localhost:1023', 'http://t3.localhost:65536',
    'http://t3.localhost:8171.invalid', 'http://example.invalid', 'javascript:bad']) {
    assert(!validT3Url(addr, local));
  }
});

test('new tasks remember only submitted options and ignore legacy project selections', () => {
  const models = [{ id: 'default', isDefault: true }, { id: 'selected' }];
  const submitted = { model: 'selected', effort: 'high', priority: 'high', workspace: 'worktree',
    access: 'approval', ponytail: true, reviewer: 'default' };
  for (const reviewer of ['auto', 'none', 'default']) {
    const options = { ...submitted, reviewer };
    const saved = taskForm.taskPreferences({ ...options, project: 'private', title: 'test', prompt: 'secret' });
    assert.deepEqual(saved, options);
    const { effort, ...expected } = options;
    assert.deepEqual(taskForm.newTaskDefaults({ ...saved, project: 'legacy' }, models, true), expected);
  }
});

test('first and invalid preferences use project mode without enabling Ponytail', () => {
  for (const saved of [{}, { workspace: 'x', access: 'constructor', priority: ['high'], ponytail: 'false' }]) {
    assert.deepEqual(taskForm.newTaskDefaults(saved, [{ id: 'first' }], true), {
      workspace: 'root', access: 'full', priority: 'normal', ponytail: false, model: 'first', reviewer: 'auto',
    });
  }
});

test('dictation focuses its editor, survives pauses and ignores late results after leaving', async t => {
  const doc = { body: {}, activeElement: null };
  const dialog = Object.assign(new EventTarget(), { open: true });
  const field = Object.assign(new EventTarget(), {
    isConnected: true, value: 'Plan\n', focus() { doc.activeElement = this; },
    setSelectionRange(start, end) { this.caret = [start, end]; },
  });
  const trigger = Object.assign(new EventTarget(), {
    isConnected: true, closest: () => dialog, querySelector: () => ({}),
    setAttribute(name, value) { this[name] = value; },
  });
  let session;
  class SpeechRecognition {
    start() { session = this; this.starts = (this.starts || 0) + 1; }
    stop() { this.stopped = true; }
    abort() { this.aborted = true; }
    result(transcript) { this.onresult({ results: [[{ transcript }]] }); }
  }
  global.window = { SpeechRecognition, isSecureContext: true };
  global.document = doc;
  global.MutationObserver = class { observe() {} disconnect() {} };
  t.after(() => { delete global.window; delete global.document; delete global.MutationObserver; });
  taskInputs.attachDictation(trigger, field, {});
  const click = () => trigger.dispatchEvent(new Event('click'));
  click();
  assert.equal(doc.activeElement, field);
  assert.deepEqual(field.caret, [5, 5]);
  session.result('Hallo');
  session.onend();
  assert.equal(session.starts, 2);
  doc.activeElement = doc.body;
  field.dispatchEvent(new Event('blur'));
  await Promise.resolve();
  assert.equal(doc.activeElement, field);
  const down = Object.assign(new Event('pointerdown', { cancelable: true }), { button: 0 });
  trigger.dispatchEvent(down);
  assert.ok(down.defaultPrevented);
  click();
  assert.ok(session.stopped);
  session.result('Welt');
  assert.equal(field.value, 'Plan\nHallo Welt');
  session.onend();
  assert.equal(session.starts, 2);
  click();
  const other = {};
  doc.activeElement = other;
  field.dispatchEvent(new Event('blur'));
  dialog.dispatchEvent(Object.defineProperty(new Event('focusin'), 'target', { value: other }));
  await Promise.resolve();
  assert.equal(doc.activeElement, other);
  assert.equal(trigger['aria-pressed'], 'false');
  assert.ok(session.aborted);
  const old = session;
  click();
  old.result('zu spät');
  old.onend();
  assert.equal(field.value, 'Plan\nHallo Welt');
  field.value = 'Korrigiert';
  session.result('verspätet');
  assert.equal(field.value, 'Korrigiert');
  click();
  dialog.dispatchEvent(new Event('close'));
  assert.ok(session.aborted);
});

test('project labels, badge and shared paths follow T3 without changing the folder ID', () => {
  const p = { id: 'projekte/shop-03', name: 'shop-03', group: 'projekte',
    badge: { text: 'S0', background: '#db2777' }, t3: { linked: true, title: 'Shop Studio' } };
  assert.equal(projectLabel(p), 'Shop Studio');
  assert.deepEqual(projectPaths(p), { path: '/data/projects/projekte/shop-03',
    tooltip: '/data/projects/projekte/shop-03\nT3-Verknüpfung: /data/work-state/t3/projects/shop-03' });
  assert.deepEqual(projectBadge(p), { kind: 'solid', text: 'S0', color: '#db2777' });
  p.t3 = { title: 'Shop Studio', color: 'blue', monogram: 'SS' };
  assert.deepEqual(projectBadge(p), { kind: 'tint', color: '#2563eb', text: 'SS' });
  assert.equal(projectPaths(p).tooltip, projectPaths(p).path);
  p.t3 = { emoji: '🌞' };
  assert.deepEqual(projectBadge(p), { kind: 'emoji', text: '🌞' });
  assert.equal(projectBadge({ name: 'example', badge: { background: 'url(private)' } }), null);
});

test('T3 dots prefer explicit colors and mixed groups keep their own marker', () => {
  const a = { group: 'g', t3: { color: 'orange' }, badge: { background: '#123456' } };
  const b = { group: 'g', t3: { color: 'blue' } };
  assert.equal(projectDotColor(a), '#ff6900');
  assert.equal(projectDotColor({ ...a, t3: {} }), '#123456');
  assert.equal(projectDotColor({ ...a, t3: { emoji: '🌞' } }), null);
  assert.equal(projectDotColor({ t3: { color: 'url(private)' }, badge: { background: 'red' } }), null);
  assert.deepEqual(projectGroups([a]).get('g'), { count: 1, color: '#ff6900' });
  assert.deepEqual(projectGroups([a, b, a]).get('g'), { count: 3, color: null });
  assert.deepEqual(projectGroups([b, b]).get('g'), { count: 2, color: '#2b7fff' });
});
