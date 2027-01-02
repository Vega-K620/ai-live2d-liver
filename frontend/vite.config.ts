import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

const PIXI_CORE_PACKAGES = new Set([
  '@pixi/app',
  '@pixi/assets',
  '@pixi/color',
  '@pixi/colord',
  '@pixi/compressed-textures',
  '@pixi/constants',
  '@pixi/core',
  '@pixi/display',
  '@pixi/events',
  '@pixi/extensions',
  '@pixi/math',
  '@pixi/runner',
  '@pixi/settings',
  '@pixi/sprite',
  '@pixi/ticker',
  '@pixi/utils',
]);

function getNodeModulePackageName(id: string): string | null {
  const normalized = id.replace(/\\/g, '/');
  const idx = normalized.lastIndexOf('/node_modules/');
  if (idx === -1) return null;
  const sub = normalized.slice(idx + '/node_modules/'.length);
  if (sub.startsWith('.pnpm/')) {
    const innerIdx = sub.indexOf('/node_modules/');
    if (innerIdx === -1) return null;
    const inner = sub.slice(innerIdx + '/node_modules/'.length);
    const parts = inner.split('/');
    return inner.startsWith('@') ? `${parts[0]}/${parts[1]}` : parts[0];
  }
  const parts = sub.split('/');
  return sub.startsWith('@') ? `${parts[0]}/${parts[1]}` : parts[0];
}

export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          const pkg = getNodeModulePackageName(id);
          if (!pkg) return undefined;

          if (pkg === 'pixi-live2d-display-lipsyncpatch') {
            return 'vendor-live2d';
          }
          if (PIXI_CORE_PACKAGES.has(pkg)) {
            return 'vendor-pixi-core';
          }
          if (pkg === 'pixi.js' || pkg.startsWith('@pixi/')) {
            return 'vendor-pixi-extras';
          }
          if (pkg === 'lucide-react') {
            return 'vendor-icons';
          }
          if (
            pkg === 'react' ||
            pkg === 'react-dom' ||
            pkg === 'react-router' ||
            pkg === 'react-router-dom' ||
            pkg === '@remix-run/router' ||
            pkg === 'scheduler'
          ) {
            return 'vendor-react';
          }
          return undefined;
        },
      },
    },
  },
  server: {
    host: '0.0.0.0',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/static': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/ws': {
        target: 'ws://127.0.0.1:8000',
        ws: true,
        changeOrigin: true,
      },
    },
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts'],
  },
});
