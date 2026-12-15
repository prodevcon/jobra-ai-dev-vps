// Private, one-purpose socket. No commands or arguments are taken from callers.
import { createServer } from 'node:net';
import { execFile } from 'node:child_process';
import { rmSync } from 'node:fs';

const path = '/run/pairing/device.sock';
process.umask(0o077);
rmSync(path, { force: true });
// Throttle issuance across callers. A busy or rate-limited request gets an empty response.
let busy = false;
let next = 0;
createServer(socket => {
  socket.on('error', () => socket.destroy());
  if (busy || Date.now() < next) return socket.end();
  busy = true;
  next = Date.now() + 5000;
  execFile('t3', ['auth', 'pairing', 'create', '--json', '--ttl', '2m', '--label', 'Hub'],
    { timeout: 15000, maxBuffer: 16384 }, (error, stdout) => {
      busy = false;
      if (error) return socket.end();
      try {
        const token = JSON.parse(stdout).credential;
        socket.end(typeof token === 'string' ? token : '');
      } catch { socket.end(); }
    });
}).listen(path);
