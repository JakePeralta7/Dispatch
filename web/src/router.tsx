import { Navigate, Route, Routes } from 'react-router-dom';
import { AppShell } from './components/AppShell';
import { RequireAuth, RequireSetup } from './components/guards';
import { AdminUsersPage } from './pages/AdminUsersPage';
import { HomePage } from './pages/HomePage';
import { LoginPage } from './pages/LoginPage';
import { MyTasksPage } from './pages/MyTasksPage';
import { PlaceholderPage } from './pages/PlaceholderPage';
import { ProjectPage } from './pages/ProjectPage';
import { SetupPage } from './pages/SetupPage';

const PLACEHOLDER = 'This screen is a scaffold placeholder; the real page lands in a later task.';

/**
 * Route tree: /setup and /login live outside the app shell; every other
 * screen sits behind RequireSetup (incomplete setup bounces to /setup) and
 * RequireAuth (signed-out bounces to /login with a `next` target).
 */
export function AppRoutes() {
  return (
    <Routes>
      <Route path="/setup" element={<SetupPage />} />
      <Route path="/login" element={<LoginPage />} />
      <Route element={<RequireSetup />}>
        <Route element={<RequireAuth />}>
          <Route element={<AppShell />}>
            <Route index element={<HomePage />} />
            <Route path="projects/:projectId" element={<ProjectPage />} />
            <Route path="my-tasks" element={<MyTasksPage />} />
            <Route
              path="inbox"
              element={<PlaceholderPage title="Inbox" description={PLACEHOLDER} />}
            />
            <Route
              path="search"
              element={<PlaceholderPage title="Search" description={PLACEHOLDER} />}
            />
            <Route path="users" element={<AdminUsersPage />} />
          </Route>
        </Route>
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
