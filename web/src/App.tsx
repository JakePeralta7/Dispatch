import { ErrorBoundary } from '@ui';
import { AppRoutes } from './router';

/**
 * Outermost boundary: catches render errors anywhere in the routed tree
 * (guards, shell, /setup, /login, pages) instead of a blank screen.
 * Reset-on-navigation is handled app-side by the pathname-keyed
 * boundary in router.tsx, which lives inside the router.
 */
export default function App() {
  return (
    <ErrorBoundary>
      <AppRoutes />
    </ErrorBoundary>
  );
}
