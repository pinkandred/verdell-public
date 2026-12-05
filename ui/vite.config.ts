import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';
import fs from 'fs';
import os from 'os';
import path from 'path';

/**
 * Where the Verdell daemon is, and how to prove we are allowed to talk to it.
 *
 * The daemon is loopback-only and behind a bearer token. The browser never
 * sees that token: the dev server holds it and stamps it onto every request it
 * forwards. That keeps the secret out of committed source, out of the bundle,
 * and out of anything the page could read — which is the only reason it is
 * safe to point a web UI at a daemon that can spend the GPU.
 *
 *   VERDELL_API_URL   default http://127.0.0.1:17622
 *   VERDELL_TOKEN     the token itself; normally left unset
 *   VERDELL_TOKEN_FILE  where to read it from instead
 *                     (default ~/.config/verdell/token, mode 600)
 */
const backendUrl = process.env.VERDELL_API_URL || 'http://127.0.0.1:17650';

const tokenFile =
  process.env.VERDELL_TOKEN_FILE ||
  path.join(os.homedir(), '.config', 'verdell', 'token');

function readToken(): string {
  if (process.env.VERDELL_TOKEN) return process.env.VERDELL_TOKEN.trim();
  try {
    return fs.readFileSync(tokenFile, 'utf8').trim();
  } catch {
    // Not fatal. The UI starts, the proxy forwards without credentials, and
    // the daemon answers 401 — which the UI reports as "not authorised"
    // rather than as a mystery. A dev server that refused to boot over this
    // would be harder to diagnose, not safer.
    console.warn(
      `[verdell] no bearer token: set VERDELL_TOKEN or create ${tokenFile}. ` +
        'Requests to the daemon will be rejected until then.'
    );
    return '';
  }
}

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      '@': path.resolve(__dirname, './src'),
    },
  },
  server: {
    port: 3001,
    open: false,
    proxy: {
      '/api': {
        target: backendUrl,
        changeOrigin: true,
        rewrite: (requestPath) => requestPath.replace(/^\/api/, ''),
        configure: (proxy) => {
          proxy.on('proxyReq', (proxyRequest) => {
            // Read per request rather than at boot: rotating the token should
            // not mean restarting the dev server.
            const token = readToken();
            if (token) {
              proxyRequest.setHeader('Authorization', `Bearer ${token}`);
            }
          });
        },
      },
    },
  },
  test: {
    environment: 'happy-dom',
    // Use browser storage from happy-dom, not Node's process-wide web storage.
    execArgv: ['--no-experimental-webstorage'],
    globals: true,
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
