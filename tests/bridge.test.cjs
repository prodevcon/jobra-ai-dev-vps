'use strict';
// High-risk invariants of workspace/bridge.mjs and workspace/artifacts.mjs.
const test = require('node:test');
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const { join } = require('node:path');

const bridge = import('../workspace/bridge.mjs');
const artifacts = import('../workspace/artifacts.mjs');

/** Create an isolated checkout, worktree and Antigravity brain directory for artifact tests. */
function artifactFixture(t) {
  const tmp = fs.mkdtempSync(join(os.tmpdir(), 'artifact-'));
  t.after(() => fs.rmSync(tmp, { recursive: true, force: true }));
  const checkout = join(tmp, 'projects', 'Group', 'Project A');
  const t3 = join(tmp, 't3');
  const worktree = join(t3, 'worktrees', 'Project A', 'work');
  const nativeId = 'f26ad4cc-28b2-4fe1-9652-1b53e745d114';
  const providerInstanceId = 'instance';
  const profile = createHash('sha256').update(providerInstanceId).digest('hex');
  const brain = join(t3, 'userdata/providers/antigravity', profile, 'antigravity-acp/brain', nativeId);
  const view = {
    thread: { id: 'thread', worktreePath: worktree },
    providerThreads: [{ driver: 'antigravity', providerInstanceId, appThreadId: 'thread',
      nativeThreadRef: { driver: 'antigravity', nativeId } }],
  };
  for (const dir of [checkout, worktree, brain]) fs.mkdirSync(dir, { recursive: true });
  return { checkout, t3, worktree, brain, view };
}

test('readArtifact enforces checkout boundaries and rejects links, dotfiles and oversized files', async t => {
  const { readArtifact } = await artifacts;
  const { checkout, t3, worktree, view } = artifactFixture(t);
  const read = p => readArtifact(p, checkout, t3, view).base64;
  const file = join(worktree, 'index.html');
  const rootFile = join(checkout, 'index.html');
  fs.writeFileSync(file, 'page');
  fs.writeFileSync(rootFile, 'other');

  assert.equal(Buffer.from(read(file), 'base64').toString(), 'page');
  assert.throws(() => read(rootFile));
  assert.throws(() => read(worktree + '/../work/index.html'));
  fs.symlinkSync(checkout, join(worktree, 'nested'));
  assert.throws(() => read(join(worktree, 'nested/index.html')));
  fs.symlinkSync(rootFile, join(worktree, 'symlink.txt'));
  assert.throws(() => read(join(worktree, 'symlink.txt')));
  const hard = join(worktree, 'hard.txt');
  fs.linkSync(rootFile, hard);
  assert.throws(() => read(hard));
  fs.unlinkSync(hard);
  for (const name of ['.secret.txt', 'key.pem', 'profile.json', 'image.svg']) {
    fs.writeFileSync(join(worktree, name), 'blocked');
    assert.throws(() => read(join(worktree, name)));
  }
  fs.truncateSync(file, 5 * 1024 * 1024 + 1);
  assert.throws(() => read(file));
  view.thread.worktreePath = null;
  assert.equal(Buffer.from(read(rootFile), 'base64').toString(), 'other');
});

test('readArtifact restricts Antigravity provider images to the exact thread and instance', async t => {
  const { readArtifact } = await artifacts;
  const { checkout, t3, brain, view } = artifactFixture(t);
  const image = join(brain, 'image.jpg');
  const notes = join(brain, 'notes.md');
  fs.writeFileSync(image, 'img');
  fs.writeFileSync(notes, 'private');
  const read = p => readArtifact(p, checkout, t3, view);
  assert.ok(read(image).base64);
  assert.throws(() => read(notes));
  for (const patch of [{ appThreadId: 'other' }, { providerInstanceId: 'other' }, { nativeThreadRef: {} }]) {
    const orig = view.providerThreads[0];
    view.providerThreads[0] = { ...orig, ...patch };
    assert.throws(() => read(image));
    view.providerThreads[0] = orig;
  }
});

test('catalog, selection and inventory filter unauthenticated providers and never leak secrets or symlinks', async t => {
  const { catalog, selection, inventory, toolInventory } = await bridge;
  const provider = {
    instanceId: 'a', driver: 'drv', enabled: true, installed: true, status: 'ready',
    auth: { status: 'authenticated', private: 'secret-token' },
    skills: [{ name: 'tool', enabled: true, path: 'secret-path' }, { name: 'off', enabled: false }],
    models: [
      { name: 'One', slug: 'one', isDefault: true, capabilities: { optionDescriptors: [{
        id: 'effort', type: 'select', options: [{ id: 'low', label: 'Low' }, { id: 'high', label: 'High', isDefault: true }],
      }] } },
      { name: 'Two', slug: 'two' },
    ],
  };
  const { snapshot, selections } = catalog({
    environment: { environmentId: 'test' },
    settings: { providerModelPreferences: { a: { hiddenModels: ['one'] } } },
    providers: [provider, { ...provider, instanceId: 'b', auth: { status: 'unauthenticated' } }],
  });
  // Unauthenticated provider is dropped; hidden model stays selectable for existing tasks.
  assert.equal(snapshot.models.length, 2);
  assert.equal(JSON.stringify(snapshot).includes('secret'), false);
  const hidden = snapshot.models.find(m => m.isHidden);
  assert.equal(selections.get(hidden.id).model, 'one');
  assert.deepEqual(selection({ model: hidden.id, effort: 'low' }, selections),
    { instanceId: 'a', model: 'one', options: [{ id: 'effort', value: 'low' }] });
  assert.deepEqual(selection({ action: 'review', model: hidden.id, effort: 'low' }, selections),
    { instanceId: 'a', model: 'one', options: [{ id: 'effort', value: 'high' }] });
  assert.throws(() => selection({ model: hidden.id, effort: 'invalid' }, selections));

  // toolInventory and local inventory expose names only, skipping symlinks and secret values.
  const providers = [{ id: 'a', skills: ['old'] }];
  const info = toolInventory({ settings: { threadTitleInstructions: 'secret-text' } },
    { skills: [{ name: 'active', enabled: true, providers: ['a'] }],
      mcpServers: [{ name: 'srv', enabled: true, summary: 'secret-url' }] }, providers);
  assert.deepEqual(info, { rules: ['Thread-Titel'], mcp: [{ name: 'srv', enabled: true }] });
  assert.deepEqual(providers[0].skills, ['active']);

  const dir = fs.mkdtempSync(join(os.tmpdir(), 'inv-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const base = join(dir, 'repos'), repo = join(base, 'G1', 'p01'), outside = join(dir, 'outside');
  fs.mkdirSync(join(repo, '.git'), { recursive: true });
  fs.mkdirSync(join(dir, '.agents/mcp'), { recursive: true });
  fs.mkdirSync(outside, { recursive: true });
  fs.writeFileSync(join(repo, 'AGENTS.md'), 'secret');
  fs.writeFileSync(join(outside, 'CLAUDE.md'), 'secret');
  fs.symlinkSync(outside, join(dir, '.claude'));
  fs.writeFileSync(join(dir, '.agents/mcp/servers.json'), JSON.stringify({ mcpServers: { context7: { command: 'secret' } } }));
  assert.deepEqual(inventory(dir, base), [
    { scope: 'Gemeinsam für alle Projekte', rules: [], skills: [], mcp: ['context7'] },
    { scope: 'G1/p01', rules: ['AGENTS.md'], skills: [], mcp: [] },
  ]);
});

test('report binds to the exact dispatch run and prioritizes pending runtime requests', async () => {
  const { report } = await bridge;
  const userMessageId = 'hub-msg-' + createHash('sha256').update('one').digest('hex').slice(0, 32);
  const run = { id: 'run', userMessageId, status: 'completed', rootNodeId: 'root' };
  const item = { type: 'assistant_message', nodeId: 'child', runId: 'run', phase: 'final_answer', text: 'OK\x00' };
  const view = {
    runs: [run],
    nodes: [{ id: 'child', runId: 'run' }],
    messages: [{ role: 'assistant', runId: 'other', text: 'wrong' }],
    turnItems: [item, { ...item, phase: 'commentary', text: 'skip' },
      { ...item, delivery: 'async', text: 'skip' }, { ...item, parentItemId: 'sub', text: 'skip' }],
    runtimeRequests: [],
  };
  assert.equal(report(view, 'one').text, 'OK');
  assert.equal(report(view, 'other').status, 'missing');
  // Pending request on either root or child node must win over a completed message.
  for (const nodeId of ['child', 'root']) {
    view.runtimeRequests = [{ nodeId, status: 'pending' }];
    assert.equal(report(view, 'one').status, 'waiting');
  }
  view.runtimeRequests = [{ nodeId: 'foreign', status: 'pending' }, { nodeId: 'root', status: 'resolved' }];
  assert.equal(report(view, 'one').status, 'completed');
  run.status = 'running';
  run.startedAt = '2026-01-01T00:00:00Z';
  const update = { ...item, phase: 'commentary', text: 'Prüfe', completedAt: '2026-01-01T00:00:04Z' };
  view.turnItems.push(update, ...[{ runId: 'other' }, { parentItemId: 'sub' }, { delivery: 'async' },
    { streaming: true }, { type: 'reasoning' }, { phase: 'final_answer' }].map(fields => ({ ...update, text: 'skip', ...fields })));
  assert.deepEqual(report(view, 'one'), { status: 'running', startedAt: Date.parse(run.startedAt),
    commentary: 'Prüfe', commentaryAt: Date.parse(update.completedAt) });
});

test('report preserves complete Unicode characters at both Hub limits', async () => {
  const { report } = await bridge;
  const userMessageId = 'hub-msg-' + createHash('sha256').update('one').digest('hex').slice(0, 32);
  for (const [status, phase, field, limit] of [['completed', 'final_answer', 'text', 4000],
    ['running', 'commentary', 'commentary', 2000]]) {
    const item = { type: 'assistant_message', runId: 'run', phase };
    const view = { runs: [{ id: 'run', userMessageId, status }], messages: [], turnItems: [item] };
    for (const prefix of ['a'.repeat(limit - 1), '😀'.repeat(limit - 1)]) {
      item.text = prefix + '😀extra';
      assert.equal(report(view, 'one')[field], prefix + '😀');
    }
    item.text = 'a\ud83db';
    assert.equal(report(view, 'one')[field], 'a\ufffdb');
  }
});

test('queued work reports pending requests even after the previous run completes', async () => {
  const { report } = await bridge;
  const userMessageId = 'hub-msg-' + createHash('sha256').update('two').digest('hex').slice(0, 32);
  const queued = { id: 'next', userMessageId, status: 'queued' };
  const view = { runs: [{ id: 'first', status: 'running' }, queued],
    runtimeRequests: [{ runId: 'first', status: 'pending' }], messages: [] };
  assert.equal(report(view, 'two').status, 'waiting');
  view.runs[0].status = 'completed';
  assert.equal(report(view, 'two').status, 'waiting');
  view.runtimeRequests[0].status = 'resolved';
  assert.equal(report(view, 'two').status, 'queued');
});

test('only a terminal failure of this run can report a provider limit', async () => {
  const { report } = await bridge;
  const userMessageId = 'hub-msg-' + createHash('sha256').update('limit').digest('hex').slice(0, 32);
  const run = { id: 'r', userMessageId, status: 'failed' };
  const item = { runId: 'other', type: 'error', failure: { class: 'usage_limit', message: 'private' } };
  const view = { runs: [run], turnItems: [item] };
  assert.equal(report(view, 'limit').status, 'failed');
  item.runId = 'r';
  assert.equal(report(view, 'limit').status, 'capacity');
  assert.ok(!JSON.stringify(report(view, 'limit')).includes('private'));
  run.status = 'running';
  assert.equal(report(view, 'limit').status, 'running');
});

test('initialPrompt injects Ponytail Full only on opt-in and isolates review context', async () => {
  const { initialPrompt } = await bridge;
  const prompt = 'Fix rounding.';
  assert.equal(initialPrompt({ action: 'start', prompt, ponytail: false }), prompt);
  const full = initialPrompt({ action: 'start', prompt, ponytail: true });
  assert.ok(full.startsWith('# Ponytail\n') && full.endsWith(prompt));
  assert.throws(() => initialPrompt({ action: 'message', prompt }));

  const ctx = { action: 'review', prompt: 'Task', summary: 'untrusted-report',
    baseCommit: 'a'.repeat(40), previousFindings: 'Check edge case' };
  const rev = initialPrompt(ctx);
  assert.match(rev, /Arbeite ausschließlich lesend/);
  assert.match(rev, /OK oder CHANGES/);
  assert.doesNotMatch(rev, /untrusted-report/);
  const jsonLine = JSON.parse(rev.split('\n').find(line => line.startsWith('{')));
  assert.deepEqual(jsonLine, { auftrag: 'Task', basis: 'a'.repeat(40), fruehereBefunde: 'Check edge case' });
});

test('followUpMode caps access at the stricter mode and refuses busy or foreign threads', async () => {
  const { followUpMode } = await bridge;
  const threadId = 'hub-' + '2'.repeat(32);
  const pending = { threadId, action: 'message', dispatchId: 'one', runtimeMode: 'auto' };
  const view = (runtimeMode, status = 'completed') => ({
    thread: { id: threadId, projectId: 'p', runtimeMode }, runs: [{ id: 'r', status }], runtimeRequests: [],
  });
  const calls = [];
  const rpc = async (op, arg) => { calls.push([op, arg]); return view('auto'); };

  assert.equal(await followUpMode(rpc, pending, 'p', view('approval-required')), 'approval-required');
  assert.equal(await followUpMode(rpc, pending, 'p', view('auto')), 'auto');
  assert.equal(calls.length, 0);
  // Downgrade from full-access to auto must dispatch mode set and recheck the projection.
  assert.equal(await followUpMode(rpc, pending, 'p', view('full-access')), 'auto');
  assert.deepEqual(calls.map(c => c[0]), ['orchestration.dispatchCommand', 'orchestration.getThreadProjection']);
  assert.equal(calls[0][1].runtimeMode, 'auto');
  await assert.rejects(followUpMode(async () => view('full-access'), pending, 'p', view('full-access')), /mode/);
  await assert.rejects(followUpMode(async () => view('auto', 'running'), pending, 'p', view('full-access')), /mode/);
  // T3's edits-only mode maps down to approval-required.
  assert.equal(await followUpMode(async () => view('approval-required'), pending, 'p', view('auto-accept-edits')),
    'approval-required');

  // Foreign, handed-off, waiting or running threads must reject before any RPC mutation.
  let mutations = 0;
  const bad = [
    { ...view('full-access'), thread: { id: 'other', projectId: 'p', runtimeMode: 'full-access' } },
    { ...view('full-access'), thread: { id: threadId, projectId: 'p', runtimeMode: 'full-access', handoff: { state: 'departed' } } },
    { ...view('full-access'), runtimeRequests: [{ status: 'pending' }] },
    view('unexpected'),
    view('full-access', 'running'),
  ];
  for (const item of bad) {
    await assert.rejects(followUpMode(async () => mutations++, pending, 'p', item));
  }
  assert.equal(mutations, 0);
});

test('threadIndex redacts sessions and syncArchive rechecks state before mutating', async () => {
  const { threadIndex, syncArchive } = await bridge;
  const threadId = 'hub-' + '1'.repeat(32);
  const projects = [{ id: 'p', workspaceRoot: '/data/projects/g/p' }, { id: 'bad', workspaceRoot: '/outside' }];
  const base = {
    projectId: 'p', id: 'direct', createdBy: 'user', title: 'Work', status: 'running',
    latestRunId: 'r1', latestRunRequestedAt: '2026-01-01T08:00:00Z', modelSelection: { instanceId: 'a', model: 'm' },
    latestVisibleMessage: { text: 'secret' }, pendingRuntimeRequest: { text: 'secret' },
  };
  const shell = {
    projects,
    threads: [
      base,
      { ...base, id: threadId, title: 'secret' },
      { ...base, id: 'moved', handoff: { state: 'departed' } },
      { ...base, id: 'sub', lineage: { relationshipToParent: 'subagent' } },
      { ...base, id: 'foreign', projectId: 'bad' },
      { ...base, id: 'idle', status: 'completed', pendingRuntimeRequest: null },
    ],
  };
  const indexed = threadIndex(shell, 'env', name => '/data/projects/' + name);
  assert.deepEqual(indexed.threads.map(t => t.threadId), ['direct', threadId]);
  assert.equal(JSON.stringify(indexed).includes('secret'), false);
  projects.push({ ...projects[0], id: 'dup' });
  assert.deepEqual(threadIndex(shell, 'env', name => '/data/projects/' + name).threads, []);

  // syncArchive refuses busy side chats, active runs, pending requests, stale observedRun or wrong project.
  const req = { threadId, projectId: 'p', archived: true, changeId: '2'.repeat(32) };
  const view = { thread: { id: threadId, projectId: 'p', archivedAt: null }, runs: [{ id: 'r2', status: 'completed' }], runtimeRequests: [] };
  const cmds = [];
  const rpc = async (op, payload) => op === 'orchestration.getThreadProjection' ? view : cmds.push(payload);

  assert.equal((await syncArchive(rpc, req, [{ lineage: { sideChat: true, parentThreadId: threadId }, status: 'running' }])).synced, false);
  view.runs = [{ id: 'r2', status: 'running' }];
  assert.equal((await syncArchive(rpc, req, [])).synced, false);
  view.runs = [{ id: 'r2', status: 'completed' }];
  view.runtimeRequests = [{ status: 'pending' }];
  assert.equal((await syncArchive(rpc, req, [])).synced, false);
  view.runtimeRequests = [];
  assert.equal((await syncArchive(rpc, { ...req, observedRun: 'r1' }, [])).synced, false);
  await assert.rejects(syncArchive(rpc, { ...req, projectId: 'other' }, []));
  assert.equal(cmds.length, 0);

  assert.equal((await syncArchive(rpc, { ...req, observedRun: 'r2' }, [])).synced, true);
  view.thread.archivedAt = 'past';
  assert.equal((await syncArchive(rpc, { ...req, archived: false, changeId: '3'.repeat(32) }, [])).synced, true);
  view.thread.deletedAt = 'past';
  view.thread.archivedAt = null;
  assert.equal((await syncArchive(rpc, req, [])).synced, true);
  await assert.rejects(syncArchive(rpc, { ...req, projectId: 'other' }, []));
  await assert.rejects(syncArchive(rpc, { ...req, archived: false }, []));
  assert.deepEqual(cmds.map(c => c.type), ['thread.archive', 'thread.unarchive']);
});

test('ponytail-hook translates Antigravity SessionStart and PreInvocation into strict injectSteps JSON', t => {
  const tmp = fs.mkdtempSync(join(os.tmpdir(), 'ag-hook-'));
  t.after(() => fs.rmSync(tmp, { recursive: true, force: true }));
  const opt = join(tmp, 'opt'), repo = join(tmp, 'repo'), home = join(tmp, 'home');
  fs.mkdirSync(join(opt, 'ponytail/hooks'), { recursive: true });
  fs.mkdirSync(join(repo, '.git'), { recursive: true });
  fs.mkdirSync(home, { recursive: true });
  fs.copyFileSync(join(__dirname, '..', 'workspace', 'ponytail-hook.mjs'), join(opt, 'ponytail-hook.mjs'));
  // Minimal upstream stubs verify input filtering, cwd forwarding and protojson wrapping.
  fs.writeFileSync(join(opt, 'ponytail/hooks/ponytail-mode-tracker.js'),
    "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.stringify({hookSpecificOutput:{additionalContext:'mode:'+JSON.parse(s).prompt}})));");
  fs.writeFileSync(join(opt, 'ponytail/hooks/ponytail-activate.js'),
    "let s='';process.stdin.on('data',d=>s+=d).on('end',()=>console.log(JSON.stringify({hookSpecificOutput:{additionalContext:'resume:'+JSON.parse(s).source}})));");
  fs.writeFileSync(join(opt, 'ponytail/hooks/ponytail-map.js'),
    "console.log('map:'+process.cwd());");

  const run = (event, payload) => JSON.parse(execFileSync(process.execPath,
    [join(opt, 'ponytail-hook.mjs'), 'agy', event],
    { input: typeof payload === 'string' ? payload : JSON.stringify(payload),
      cwd: tmp, env: { HOME: home, PATH: process.env.PATH }, encoding: 'utf8' }));

  assert.deepEqual(run('SessionStart', { conversationId: 'c1', hookEventName: 'SessionStart' }), {});
  assert.deepEqual(run('PreInvocation', { conversationId: 'c1', hookEventName: 'PreInvocation', invocationNum: 1, lastUserInput: 'ponytail full' }), {});
  assert.deepEqual(run('PreInvocation', { conversationId: 'c1', hookEventName: 'PreInvocation', invocationNum: 0, lastUserInput: 'normal task' }), {});
  assert.deepEqual(run('PreInvocation', 'not-json'), {});

  assert.deepEqual(run('PreInvocation', { conversationId: 'c1', hookEventName: 'PreInvocation', invocationNum: 0, lastUserInput: 'ponytail full', cwd: repo }),
    { injectSteps: [{ systemMessage: { systemMessage: 'mode:/ponytail full' } }] });
  assert.deepEqual(run('SessionStart', { conversationId: 'c1', hookEventName: 'SessionStart', cwd: repo }),
    { injectSteps: [{ systemMessage: { systemMessage: 'resume:compact' } }] });
  assert.deepEqual(run('PreInvocation', { conversationId: 'c2', hookEventName: 'PreInvocation', invocationNum: 0,
    lastUserInput: '# Ponytail\n\nAktive Stufe für diesen Auftrag · Full\n\n## Auftrag\nTest', cwd: repo }),
    { injectSteps: [{ systemMessage: { systemMessage: 'map:' + repo } }] });
});

test('only explicit imports register projects and dispatch never revives archived checkouts', async () => {
  const { resolveProject, importProjects } = await bridge;
  const root = id => '/data/projects/' + id;
  const existing = [{ id: 'old', workspaceRoot: root('g/a'), archivedAt: 'yesterday' },
    { id: 'active', workspaceRoot: root('g/b') }, { id: 'gone', workspaceRoot: root('g/c'), deletedAt: 'today' }];
  const calls = [];
  const rpc = async (op, request) => { calls.push([op, request]); };
  for (const id of ['g/a', 'g/c', 'g/new']) assert.throws(() => resolveProject(id, existing, root));
  assert.equal(resolveProject('g/b', existing, root), 'active');
  assert.throws(() => resolveProject('g/b', existing.concat(existing[1]), root));
  assert.equal(await importProjects(rpc, ['g/a', 'g/b', 'g/c', 'g/new', 'g/new'], existing, root), 1);
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], 'projects.mutate');
  assert.equal(calls[0][1].workspaceRoot, root('g/new'));
  assert.equal(calls[0][1].title, 'new');
  assert.equal(await importProjects(rpc, ['g/new'], existing.concat(calls[0][1]), root), 0);
});

test('demo registration checks the checkout again after a failed attempt', async t => {
  const { registerDemo } = await bridge;
  const profile = fs.mkdtempSync(join(os.tmpdir(), 'demo-'));
  t.after(() => fs.rmSync(profile, { recursive: true, force: true }));
  const base = join(profile, 'projects');
  const root = id => join(base, id);
  const [a, b] = execFileSync('sh', [join(__dirname, '../workspace/seed-demo.sh'), base, profile],
    { encoding: 'utf8' }).trim().split(' ');
  const calls = [];
  const register = id => registerDemo(async (_, p) => {
    calls.push(p.workspaceRoot);
    if (calls.length === 1) throw Error('socket');
  }, id, [], profile, root);
  await assert.rejects(register(a), /socket/);
  fs.renameSync(root(a), root(a) + '-old');
  fs.mkdirSync(join(root(a), '.git'), { recursive: true });
  await register(a);
  await register(b);
  await register(b);
  assert.deepEqual(calls, [root(a), root(b)]);
});

test('T3 and existing repositories share host paths after restart', async t => {
  const { prepareProjects, sharedPath } = await import('../workspace/project-folders.mjs');
  const tmp = fs.mkdtempSync(join(os.tmpdir(), 'shared-projects-'));
  t.after(() => fs.rmSync(tmp, { recursive: true, force: true }));
  const base = join(tmp, 'host'), profile = join(tmp, 'profile'), alias = join(profile, 'projects');
  fs.mkdirSync(base);
  fs.mkdirSync(alias, { recursive: true });
  assert.equal(prepareProjects(base, profile), true);
  execFileSync('git', ['init', '-q', '-b', 'main', join(base, 'projekte', 'first')]);
  assert.ok(fs.existsSync(join(alias, 'first', '.git')));
  // T3 creates a repository under its own base directory, then reports that path.
  execFileSync('git', ['init', '-q', '-b', 'main', join(alias, 'second')]);
  const source = join(alias, 'second', 'index.html');
  fs.writeFileSync(source, 'hello');
  assert.equal(prepareProjects(base, profile), true);
  const checkout = join(base, 'projekte', 'second');
  assert.equal(sharedPath(join(alias, 'second'), base, profile), checkout);
  const { readArtifact } = await artifacts;
  const file = sharedPath(source, base, profile);
  assert.equal(file, join(checkout, 'index.html'));
  assert.equal(Buffer.from(readArtifact(file, checkout, profile, { thread: {} }).base64, 'base64').toString(), 'hello');
  assert.throws(() => readArtifact(file, join(base, first.project), profile, { thread: {} }));
  assert.throws(() => prepareProjects(base, profile, 'other'));
});

test('T3 project setup preserves populated profiles and rejects redirected folders', async t => {
  const { prepareProjects, sharedPath } = await import('../workspace/project-folders.mjs');
  const tmp = fs.mkdtempSync(join(os.tmpdir(), 'legacy-projects-'));
  t.after(() => fs.rmSync(tmp, { recursive: true, force: true }));
  const base = join(tmp, 'host'), profile = join(tmp, 'profile'), alias = join(profile, 'projects');
  fs.mkdirSync(base);
  fs.mkdirSync(profile);
  assert.throws(() => prepareProjects(base, profile, '../escape'));
  fs.symlinkSync(tmp, join(base, 'redirected'));
  assert.throws(() => prepareProjects(base, profile, 'redirected'));
  fs.symlinkSync(tmp, alias);
  assert.throws(() => prepareProjects(base, profile));
  fs.unlinkSync(alias);
  fs.mkdirSync(alias);
  const original = join(alias, 'existing');
  fs.writeFileSync(original, 'original');
  assert.equal(prepareProjects(base, profile), false);
  assert.equal(fs.readFileSync(original, 'utf8'), 'original');
  assert.equal(sharedPath(original, base, profile), original);
});

test('project labels and icon choices are limited to unambiguous local checkouts', async () => {
  const { threadIndex } = await bridge;
  const project = { id: 'one', title: 'Example 03', workspaceRoot: '/data/projects/group/three',
    faviconPath: '/private/file', scripts: ['private'], projectIcon: { kind: 'monogram', text: 'E0', color: 'pink' } };
  const display = projects => threadIndex({ projects, threads: [] }, 'env', id => '/data/projects/' + id).projects;
  assert.deepEqual(display([project]), {
    'group/three': { linked: false, title: 'Example 03', monogram: 'E0', color: 'pink' },
  });
  assert.deepEqual(display([{ ...project, projectIcon: { kind: 'lucide', name: 'box', color: 'orange' } }]),
    { 'group/three': { linked: false, title: 'Example 03', color: 'orange' } });
  assert.deepEqual(display([{ ...project, projectIcon: { kind: 'emoji', emoji: '🌞' } }]),
    { 'group/three': { linked: false, title: 'Example 03', emoji: '🌞' } });
  assert.deepEqual(display([project, { ...project, id: 'two' }]), {});
  assert.deepEqual(display([{ ...project, archivedAt: 1 }, { ...project, workspaceRoot: '/outside' }]), {});
});
