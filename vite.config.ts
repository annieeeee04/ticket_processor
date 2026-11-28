/// <reference types="vitest" />
import { readFileSync } from 'node:fs';
import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

const { version } = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8')) as { version: string };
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
  server: { port: 5173 },
  test: { include: ['src/**/*.test.ts'] },
});
