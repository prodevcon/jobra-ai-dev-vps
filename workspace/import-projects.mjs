// A separate entry point keeps setup imports away from the running Hub socket.
import { readFileSync } from 'node:fs';
import { importSelected } from './bridge.mjs';

try {
  const ids = JSON.parse(readFileSync(0, 'utf8'));
  console.log(await importSelected(ids));
} catch {
  console.error('T3 project import failed');
  process.exitCode = 1;
}
