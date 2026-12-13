import { Navigate, Route, Routes } from 'react-router-dom';
import { AppShell } from './components/AppShell';
import { PlaceholderPage } from './pages/PlaceholderPage';

const PLACEHOLDER = 'This screen is a scaffold placeholder; the real page lands in a later task.';

/**
 * Declarative placeholder routes. Guards (setup/auth) and real pages land in
 * Task 8; until then `/login` and `/setup` render outside the app shell.
 */
export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<PlaceholderPage title="Log in" description={PLACEHOLDER} />} />
      <Route
        path="/setup"
        element={<PlaceholderPage title="Set up Dispatch" description={PLACEHOLDER} />}
      />
      <Route element={<AppShell />}>
        <Route index element={<PlaceholderPage title="Dashboard" description={PLACEHOLDER} />} />
        <Route
          path="my-tasks"
          element={<PlaceholderPage title="My Tasks" description={PLACEHOLDER} />}
        />
        <Route path="inbox" element={<PlaceholderPage title="Inbox" description={PLACEHOLDER} />} />
        <Route
          path="search"
          element={<PlaceholderPage title="Search" description={PLACEHOLDER} />}
        />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
