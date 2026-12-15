// Route the original hooks through isolated per-session state. Never pass credentials,
// plugin configuration, transcripts or a whole task prompt to a hook subprocess.
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdirSync, realpathSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const hooks = fileURLToPath(new URL('./ponytail/hooks/', import.meta.url));
const commandRe = /^(?:[/@$]ponytail(?::ponytail)?(?:\s+(?:lite|full|ultra|off))?|stop ponytail|normal mode)$/i;

/** Extract plain context text from upstream Claude/Codex hook JSON or raw output. */
function extractContext(raw) {
  if (!raw) return '';
  try {
    const text = JSON.parse(raw)?.hookSpecificOutput?.additionalContext;
    return typeof text === 'string' ? text : '';
  } catch {
    return raw;
  }
}

/** Format strict Antigravity protojson output for SessionStart and PreInvocation hooks. */
function agyOutput(text) {
  return JSON.stringify(text ? { injectSteps: [{ systemMessage: { systemMessage: text } }] } : {});
}

/** Verify a supplied working directory exists and is a directory before running git-based map hooks. */
function resolveWorkdir(data, agy) {
  if (!agy) return process.cwd();
  const candidate = typeof data.cwd === 'string' && data.cwd
    ? data.cwd
    : (Array.isArray(data.workspacePaths) && typeof data.workspacePaths[0] === 'string' ? data.workspacePaths[0] : '');
  try {
    return candidate && statSync(candidate).isDirectory() ? candidate : '';
  } catch {
    return '';
  }
}

/**
 * Run a recognized lifecycle event with state scoped to the supplied session.
 * Supports Claude/Codex (`<event>`) and Antigravity (`agy <event>`) protocols.
 * @param {string} event Expected hook event from the command line.
 * @param {object} data Client payload read from standard input.
 * @param {boolean} [agy=false] Use Antigravity's camelCase input and injectSteps output schema.
 * @returns {string|undefined} Hook output when applicable, otherwise empty or absent.
 */
function dispatch(event, data, agy = false) {
  const sessionId = agy ? data.conversationId : data.session_id;
  const eventName = agy ? data.hookEventName : data.hook_event_name;
  if (typeof sessionId !== 'string' || !sessionId || eventName !== event) return;
  // PreInvocation fires before every model call in a turn; only inspect the initial prompt.
  if (agy && event === 'PreInvocation' && data.invocationNum !== 0) return;
  const isPrompt = agy ? event === 'PreInvocation' : event === 'UserPromptSubmit';
  const rawPrompt = agy ? data.lastUserInput : data.prompt;
  const prompt = typeof rawPrompt === 'string' ? rawPrompt.trim() : '';
  const hub = prompt.startsWith('# Ponytail\n') && prompt.includes('\nAktive Stufe für diesen Auftrag · Full\n');
  const command = hub ? '/ponytail full' : prompt.replace(/^ponytail (?=lite$|full$|ultra$|off$)/i, '/ponytail ');
  if (isPrompt && !commandRe.test(command)) return;
  const id = createHash('sha256').update(sessionId).digest('hex');
  const state = join(homedir(), '.ponytail-sessions', id);
  if (!existsSync(state) && !isPrompt) return;
  process.umask(0o077);
  mkdirSync(state, { recursive: true, mode: 0o700 });
  if (realpathSync(state) !== state) return;
  const workdir = resolveWorkdir(data, agy);
  const map = Boolean(workdir && existsSync(join(workdir, '.git')));
  // PLUGIN_DATA selects the structured additionalContext protocol on upstream scripts.
  function call(script, payload) {
    const result = spawnSync(process.execPath, [join(hooks, 'ponytail-' + script + '.js')], {
      input: JSON.stringify(payload), encoding: 'utf8', timeout: 6000, maxBuffer: 128 * 1024,
      cwd: workdir || state,
      env: {
        PATH: '/usr/local/bin:/usr/bin:/bin', HOME: state, PLUGIN_DATA: state,
        PONYTAIL_DEFAULT_MODE: 'off', PONYTAIL_MAP: map ? '1' : '0',
      },
    });
    return result.status === 0 ? result.stdout.trim() : '';
  }
  if (event === 'SessionStart') {
    const source = agy ? 'compact' : (data.source === 'resume' ? 'compact' : data.source);
    const out = call('activate', { source });
    return agy ? agyOutput(extractContext(out)) : out;
  }
  if (!agy && event === 'SubagentStart') return call('subagent', { agent_type: data.agent_type });
  if (isPrompt) {
    const result = call('mode-tracker', { prompt: command });
    if (!hub) return agy ? agyOutput(extractContext(result)) : result;
    // Hub already supplied Full, including on clients without trusted hooks.
    const context = map && call('map', {});
    if (agy) return agyOutput(context || '');
    if (context) return JSON.stringify({ hookSpecificOutput: { hookEventName: event, additionalContext: context } });
  }
}

const agy = process.argv[2] === 'agy';
const event = agy ? process.argv[3] : process.argv[2];
try {
  let raw = '';
  for await (const chunk of process.stdin.setEncoding('utf8')) raw += chunk;
  const output = dispatch(event, JSON.parse(raw), agy);
  if (output) process.stdout.write(output);
  else if (agy) process.stdout.write('{}');
} catch {
  // Missing or malformed host metadata must not activate a shared fallback mode.
  if (agy) process.stdout.write('{}');
}
