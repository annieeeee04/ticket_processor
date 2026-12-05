/// <reference types="vitest" />
import { readFileSync } from 'node:fs';
import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

const pkg = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')) as { version: string };
// A manual deploy of a work branch builds as e.g. 0.6.0-feature-x.abc1234 (pipeline.yml sets APP_VERSION).
const version = process.env.APP_VERSION || pkg.version;
const commit = (process.env.GITHUB_SHA ?? 'local').slice(0, 7);

// Writes /health.json into every build. The deploy workflow fetches it after each
// release to prove the new version is live, and anyone can open it to check health.
function healthFile(): Plugin {
  return {
    name: 'health-file',
    generateBundle() {
      this.emitFile({
        type: 'asset',
        fileName: 'health.json',
        source: JSON.stringify({ status: 'ok', app: 'ticket-radar', version, commit, builtAt: new Date().toISOString() }, null, 2),
      });
    },
  };
}

export default defineConfig({
  plugins: [react(), healthFile()],
  define: {
    __APP_VERSION__: JSON.stringify(version),
    __APP_COMMIT__: JSON.stringify(commit),
  },
  // /api goes to the backend from `cd backend && uv run python scripts/dev.py`. Without it
  // running, the app falls back to the bundled sample (src/api.ts).
  server: { port: 5173, proxy: { '/api': 'http://127.0.0.1:8000' } },
  test: { include: ['src/**/*.test.ts'] },
});
