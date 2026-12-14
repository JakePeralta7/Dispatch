import { fileURLToPath } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';
import { createHostViteConfig } from './ui-components/tooling/host-vite.mjs';

const webDir = (p: string) => fileURLToPath(new URL(p, import.meta.url));

// Shared host shell (shared-icons + theme-init plugins, peer dedupe, '@ui'
// regex alias, /api proxy, dist defaults) from ui-components tooling;
// Dispatch-specific values are the factory parameters below. uiSource and
// nodeModulesDir use the factory defaults, which resolve to
// ./ui-components/src and ./node_modules in this submodule layout — the
// same paths this config previously computed by hand. publicDir is a
// string, so the factory leaves Vite's top-level publicDir unset (its
// 'public' default), which is what the explicit 'public' set before.
export default defineConfig(
  createHostViteConfig({
    base: '/',
    iconsDir: webDir('./icons'),
    publicDir: webDir('./public'),
    theme: { storageKey: 'ui-components:theme' },
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
    server: { port: 5173, host: '127.0.0.1' },
    // Spread: react()/tailwindcss() return plugin arrays and the shipped
    // factory typing is Plugin[] (Vite itself flattens either form).
    plugins: [...react(), ...tailwindcss()],
    aliasStyle: 'regex',
  }),
);
