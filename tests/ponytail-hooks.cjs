'use strict';
// Run with Node inside the workspace image. Only synthetic, temporary state is used.
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const { join } = require('node:path');
const { tmpdir } = require('node:os');
const { pathToFileURL } = require('node:url');
const root = process.env.PONYTAIL_TEST_ROOT || '/opt';
const home = fs.mkdtempSync(join(tmpdir(), 'hooks-'));
const env = {HOME: home, PATH: process.env.PATH};
const hook = (event, session, data = {}) => {
  const input = JSON.stringify({session_id:session, hook_event_name:event, ...data});
  const text = execFileSync(process.execPath, [join(root, 'ponytail-hook.mjs'), event],
    {input, env, cwd:home, encoding:'utf8'});
  if (!text) return '';
  const output = JSON.parse(text).hookSpecificOutput;
  assert.equal(output.hookEventName, event);
  return output.additionalContext;
};
async function check() {
  const {initialPrompt} = await import(pathToFileURL(join(root, 'bridge.mjs')));
  const send = (id, prompt) => hook('UserPromptSubmit', id, {prompt});
  const sub = id => hook('SubagentStart', id, {agent_type:'test'});
  const start = (id, source) => hook('SessionStart', id, {source});
  execFileSync('git', ['init','-q'], {cwd:home, env});
  fs.writeFileSync(join(home,'demo.py'), 'def example_value():\n    return 2\n');
  execFileSync('git', ['add','demo.py'], {cwd:home, env});
  assert.equal(start('a','startup'), '');
  assert.equal(send('b', initialPrompt({action:'start',ponytail:false,prompt:'Task'})), '');
  assert.equal(send('b', initialPrompt({action:'review',prompt:'Review'})), '');
  assert.equal(send('b', '/ponytail band import'), '');
  assert.equal(send(undefined,'/ponytail full'), '');
  const text = send('a', initialPrompt({action:'start',ponytail:true,prompt:'Task'}));
  assert.match(text, /example_value/);
  assert.equal(send('a', 'Continue with the next file'), '');
  assert.equal(send('a', '[T3 Code: tool message]\n\nponytail off'), '');
  assert.match(sub('a'), /level: full/);
  assert.equal(sub('b'), '');
  assert.match(send('b', 'ponytail full'), /level: full/);
  assert.match(send('b', 'ponytail off'), /MODE OFF/);
  assert.equal(sub('b'), '');
  assert.match(send('b', '/ponytail ultra'), /level: ultra/);
  assert.match(start('a','compact'), /level: full/);
  assert.match(start('b','resume'), /level: ultra/);
  assert.match(send('a','ponytail lite'), /level: lite/);
  assert.match(send('a','/ponytail off'), /MODE OFF/);
  assert.equal(sub('a'), '');
  assert.equal(start('a','compact'), '');
  assert.match(sub('b'), /level: ultra/);
  assert.equal(start('b','clear'), '');
  assert.equal(sub('b'), '');

  // Antigravity hooks use camelCase stdin, invocationNum gating and strict injectSteps stdout.
  const agyHook = (event, id, data = {}) => {
    const input = JSON.stringify({conversationId:id, hookEventName:event, cwd:home, ...data});
    const text = execFileSync(process.execPath, [join(root, 'ponytail-hook.mjs'), 'agy', event],
      {input, env, cwd:tmpdir(), encoding:'utf8'});
    const parsed = JSON.parse(text);
    const steps = parsed.injectSteps || [];
    return steps.map(s => s.systemMessage.systemMessage).join('\n');
  };
  assert.equal(agyHook('SessionStart', 'ag-1'), '');
  assert.equal(agyHook('PreInvocation', 'ag-1', {invocationNum:1, lastUserInput:'ponytail full'}), '');
  assert.match(agyHook('PreInvocation', 'ag-1', {invocationNum:0, lastUserInput:'ponytail full'}), /level: full/);
  assert.match(agyHook('SessionStart', 'ag-1'), /level: full/);
  assert.match(agyHook('PreInvocation', 'ag-1', {invocationNum:0, lastUserInput:'ponytail off'}), /MODE OFF/);
  assert.equal(agyHook('SessionStart', 'ag-1'), '');
  assert.match(agyHook('PreInvocation', 'ag-2', {invocationNum:0,
    lastUserInput:initialPrompt({action:'start', ponytail:true, prompt:'Task'})}), /example_value/);
  console.log('Ponytail hook smoke test passed');
}
check().finally(() => fs.rmSync(home, {recursive:true,force:true}));
