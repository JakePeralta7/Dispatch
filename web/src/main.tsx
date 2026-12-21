import { installVitePreloadErrorHandler } from '@jakeperalta7/ui-components/lib/preloadError';
import { QueryClientProvider } from '@tanstack/react-query';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import App from './App';
import { createQueryClient } from './api/hooks';
import { registerServiceWorker } from './lib/pwa/register';
import './globals.css';

const root = document.getElementById('root');
if (!root) {
  throw new Error('Root element not found');
}

// Reload once on a stale-chunk preload error after a deploy (guarded
// against reload loops by the shared handler, keyed per app).
installVitePreloadErrorHandler({ storageKey: 'dispatch:vite-preload-error-reload-at' });

// Installable/offline shell: no-op in dev and without service-worker support.
registerServiceWorker();

createRoot(root).render(
  <StrictMode>
    <BrowserRouter basename={import.meta.env.BASE_URL}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </BrowserRouter>
  </StrictMode>,
);
