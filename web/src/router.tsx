import { ErrorBoundary } from '@ui';
import { Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import { AppShell } from './components/AppShell';
import { RequireAuth, RequireSetup } from './components/guards';
import { AdminUsersPage } from './pages/AdminUsersPage';
import { HomePage } from './pages/HomePage';
import { InboxPage } from './pages/InboxPage';
import { LoginPage } from './pages/LoginPage';
import { MyTasksPage } from './pages/MyTasksPage';
import { ProjectPage } from './pages/ProjectPage';
import { SearchPage } from './pages/SearchPage';
import { SetupPage } from './pages/SetupPage';
import { TokensPage } from './pages/TokensPage';

/**
 * Pathname-keyed boundary around the whole route tree (the G/A pattern):
 * a render error in the guards, the shell chrome, /setup or /login shows
 * the shared fallback instead of a blank screen, and navigating to a new
 * pathname remounts the boundary so the fallback never sticks.
 */
export function RouteBoundary() {
  const { pathname } = useLocation();
  return (
    <ErrorBoundary key={pathname}>
      <Outlet />
    </ErrorBoundary>
  );
}

/**
 * Route tree: /setup and /login live outside the app shell; every other
 * screen sits behind RequireSetup (incomplete setup bounces to /setup) and
 * RequireAuth (signed-out bounces to /login with a `next` target).
 */
export function AppRoutes() {
  return (
    <Routes>
      <Route element={<RouteBoundary />}>
        <Route path="/setup" element={<SetupPage />} />
        <Route path="/login" element={<LoginPage />} />
        <Route element={<RequireSetup />}>
          <Route element={<RequireAuth />}>
            <Route element={<AppShell />}>
              <Route index element={<HomePage />} />
              <Route path="projects/:projectId" element={<ProjectPage />} />
              <Route path="my-tasks" element={<MyTasksPage />} />
              <Route path="inbox" element={<InboxPage />} />
              <Route path="search" element={<SearchPage />} />
              <Route path="settings/tokens" element={<TokensPage />} />
              <Route path="users" element={<AdminUsersPage />} />
            </Route>
          </Route>
        </Route>
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
