import { fileURLToPath } from 'node:url';
import { createHostViteConfig } from '@jakeperalta7/ui-components/tooling/host-vite.mjs';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

const webDir = (p: string) => fileURLToPath(new URL(p, import.meta.url));

// Shared host shell (shared-icons + theme-init plugins, peer dedupe, '@ui'
// regex alias, /api proxy, dist defaults) from the ui-components package
// tooling; Dispatch-specific values are the factory parameters below.
// uiSource and nodeModulesDir are passed explicitly because the package is
// installed under node_modules/@jakeperalta7/ui-components: the factory
// defaults assume the legacy submodule layout (../src and ../../node_modules
// relative to the tooling directory). publicDir is a string, so the factory
// leaves Vite's top-level publicDir unset (its 'public' default), which is
// what the explicit 'public' set before.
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
    uiSource: webDir('./node_modules/@jakeperalta7/ui-components/src'),
    nodeModulesDir: webDir('./node_modules'),
  }),
);
