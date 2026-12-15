// T3 0.1.16 always creates named projects under <base-dir>/projects.
import { lstatSync, mkdirSync, readdirSync, readlinkSync, realpathSync, rmdirSync, symlinkSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

export const projectGroup = process.env.AIDEV_PROJECT_GROUP || 'projekte';
const root = '/data/projects';
const home = process.env.T3CODE_HOME || '/data/work-state/t3';

/**
 * Point T3 at a single real group below the shared checkout root before startup.
 * @param {string} base Absolute host-backed directory inside the workspace.
 * @param {string} profile T3 base directory on the profile volume.
 * @param {string} group One directory name, chosen on first installation.
 * @returns {boolean} False if existing independent repositories need manual migration.
 * @throws {Error} Reject invalid names or redirects instead of changing project identity.
 */
export function prepareProjects(base = root, profile = home, group = projectGroup) {
  if (!/^[a-z0-9][a-z0-9_-]{0,63}$/.test(group) || realpathSync(base) !== base ||
      realpathSync(profile) !== profile) throw Error('Invalid project group or profile path');
  const alias = join(profile, 'projects'), target = join(base, group);
  const current = lstatSync(alias, { throwIfNoEntry: false });
  if (current?.isSymbolicLink()) {
    if (readlinkSync(alias) !== target) throw Error('T3 project link differs from AIDEV_PROJECT_GROUP');
  } else if (current) {
    if (!current.isDirectory()) throw Error('Invalid T3 project directory');
    if (readdirSync(alias).length) {
      console.warn('Existing T3 projects kept in profiles. See docs/workspace.md before migrating.');
      return false;
    }
  }
  if (!lstatSync(target, { throwIfNoEntry: false })) mkdirSync(target, { mode: 0o700 });
  if (!lstatSync(target).isDirectory() || realpathSync(target) !== target) throw Error('Invalid project directory');
  if (!current?.isSymbolicLink()) {
    // rmdir fails if the directory gained any files since the check above.
    if (current) rmdirSync(alias);
    symlinkSync(target, alias);
  }
  return true;
}

/** Translate only the managed alias, preserving suffixes for checkout and artifact validation. */
export function sharedPath(path, base = root, profile = home, group = projectGroup) {
  const alias = join(profile, 'projects'), target = join(base, group);
  if (typeof path !== 'string' || !path.startsWith(alias + '/')) return path;
  try {
    if (readlinkSync(alias) === target && realpathSync(alias) === target) return target + path.slice(alias.length);
  } catch { /* A legacy profile may still contain an independent directory. */ }
  return path;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) prepareProjects();
