// Only the workspace may resolve a stored report reference against T3's checkout.
import { constants, closeSync, fstatSync, openSync, readSync, readlinkSync, realpathSync } from 'node:fs';
import { extname, join } from 'node:path';
import { createHash } from 'node:crypto';

const maxBytes = 5 * 1024 * 1024;
const raster = /^\.(?:png|jpe?g|webp|gif)$/i;
const document = /^\.(?:html?|css|js|mjs|ts|tsx|jsx|py|md|txt)$/i;
const brainImage = /^([a-f0-9]{64})\/antigravity-acp\/brain\/([a-f0-9-]{36})\/[^/]+$/;

/** Restrict report files to the active checkout or raster images tied to this provider thread. */
function allowed(path, projectRoot, t3, {thread, providerThreads}) {
  if (typeof path !== 'string' || !path.startsWith('/') || path.length > 4096 ||
      /[\\\x00-\x1f\x7f]/.test(path) || path.slice(1).split('/').some(p => !p || p.startsWith('.'))) return false;
  const ext = extname(path);
  if (!raster.test(ext) && !document.test(ext)) return false;
  const root = thread.worktreePath || projectRoot;
  if (root === projectRoot || root.startsWith(join(t3,'worktrees') + '/')) {
    if (path.startsWith(root + '/')) return true;
  }
  const provider = join(t3,'userdata/providers/antigravity') + '/';
  if (!raster.test(ext) || !path.startsWith(provider)) return false;
  const match = brainImage.exec(path.slice(provider.length));
  return match && providerThreads.some(p => p.appThreadId === thread.id && p.driver === 'antigravity' &&
    createHash('sha256').update(p.providerInstanceId).digest('hex') === match[1] &&
    p.nativeThreadRef?.driver === 'antigravity' && p.nativeThreadRef.nativeId === match[2]);
}

/**
 * Read one task artifact synchronously and close its descriptor on every exit.
 * @param {string} path Absolute path recovered from the stored report.
 * @param {string} projectRoot Verified project checkout.
 * @param {string} t3 T3 state directory containing worktrees and provider data.
 * @param {object} view Thread projection with provider bindings.
 * @returns {{base64: string}} File bytes encoded for the JSON bridge.
 * @throws {Error} The path, file type, link count, size or read fails validation.
 */
export function readArtifact(path, projectRoot, t3, view) {
  if (!allowed(path, projectRoot, t3, view) || realpathSync(path) !== path) throw Error('file');
  const fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const stat = fstatSync(fd);
    // Verify the opened descriptor too. The checkout can change concurrently.
    if (!stat.isFile() || stat.nlink !== 1 || stat.size > maxBytes ||
        readlinkSync('/proc/self/fd/' + fd) !== path) throw Error('file');
    const bytes = Buffer.alloc(stat.size);
    let offset = 0;
    while (offset < bytes.length) {
      const count = readSync(fd, bytes, offset, bytes.length - offset, null);
      if (!count) throw Error('file');
      offset += count;
    }
    return {base64:bytes.toString('base64')};
  } finally { closeSync(fd); }
}
