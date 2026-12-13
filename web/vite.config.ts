import { readdirSync, readFileSync } from 'node:fs';
import { basename, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import { defineConfig, type Plugin } from 'vite';

const uiSource = fileURLToPath(new URL('./ui-components/src', import.meta.url));
const iconsDir = fileURLToPath(new URL('./icons', import.meta.url));
const rootReact = fileURLToPath(new URL('./node_modules/react', import.meta.url));
const rootReactDom = fileURLToPath(new URL('./node_modules/react-dom', import.meta.url));

/**
 * Serves and emits only the SVGs from the shared icons submodule. The built-in
 * `publicDir` is therefore pointed at our own `public/` folder (which holds
 * only theme-init.js, the pre-paint theme script) instead of the submodule
 * root: copying that root would drag its `.git` directory and docs into
 * `dist`, which is both slow and unsafe on Windows.
 */
function sharedIcons(dir: string): Plugin {
  const svgFiles = () => readdirSync(dir).filter((file) => file.endsWith('.svg'));

  return {
    name: 'shared-icons',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        if (!req.url) return next();
        let pathname: string;
        try {
          pathname = decodeURIComponent(req.url.split('?')[0]);
        } catch {
          return next();
        }
        if (!pathname.startsWith('/') || !pathname.endsWith('.svg')) return next();
        const name = pathname.slice(1);
        if (name !== basename(name)) return next();
        try {
          const svg = readFileSync(join(dir, name));
          res.setHeader('Content-Type', 'image/svg+xml');
          res.end(svg);
        } catch {
          next();
        }
      });
    },
    generateBundle() {
      for (const file of svgFiles()) {
        this.emitFile({ type: 'asset', fileName: file, source: readFileSync(join(dir, file)) });
      }
    },
  };
}

export default defineConfig({
  base: '/',
  plugins: [sharedIcons(iconsDir), react(), tailwindcss()],
  publicDir: 'public',
  resolve: {
    // Sources imported from the ui-components submodule resolve their peer deps
    // from the submodule's own node_modules unless explicitly deduped; a second
    // React copy breaks hooks (e.g. "Cannot read properties of null (reading
    // 'useId')"). Dedupe aliases copied from mcp-gateway's web/vite.config.ts.
    dedupe: [
      'react',
      'react-dom',
      '@radix-ui/react-dialog',
      '@radix-ui/react-dropdown-menu',
      '@radix-ui/react-popover',
      '@radix-ui/react-slot',
      '@radix-ui/react-switch',
      'lucide-react',
    ],
    alias: [
      // Regex deep-import alias (Ampy3 pattern): `@ui` is the barrel,
      // `@ui/...` maps into the submodule source tree.
      { find: /^@ui$/, replacement: `${uiSource}/index.ts` },
      { find: /^@ui\//, replacement: `${uiSource}/` },
      { find: /^react$/, replacement: rootReact },
      { find: /^react\/jsx-runtime$/, replacement: `${rootReact}/jsx-runtime.js` },
      { find: /^react\/jsx-dev-runtime$/, replacement: `${rootReact}/jsx-dev-runtime.js` },
      { find: /^react-dom$/, replacement: rootReactDom },
      { find: /^react-dom\/client$/, replacement: `${rootReactDom}/client.js` },
    ],
  },
  server: {
    port: 5173,
    host: '127.0.0.1',
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
});
