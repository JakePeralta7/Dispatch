import { ErrorBoundary, Skeleton } from '@ui';
import { lazy, type ReactNode, Suspense } from 'react';
import { Navigate, Outlet, Route, Routes, useLocation } from 'react-router-dom';
import { AppShell } from './components/AppShell';
import { RequireAuth, RequireSetup } from './components/guards';
import { NotificationNavigator } from './components/NotificationNavigator';
import { LoginPage } from './pages/LoginPage';

// Heavy in-shell pages load on navigation so the entry chunk keeps only the
// shell, the guards and the pre-auth first paint (login). The landing page
// and first-run setup are lazy too: they pull hooks/dialogs not needed for
// the common authenticated shell paint.
const HomePage = lazy(() =>
  import('./pages/HomePage').then((module) => ({ default: module.HomePage })),
);
const SetupPage = lazy(() =>
  import('./pages/SetupPage').then((module) => ({ default: module.SetupPage })),
);
const ProjectPage = lazy(() =>
  import('./pages/ProjectPage').then((module) => ({ default: module.ProjectPage })),
);
const ProjectSettingsPage = lazy(() =>
  import('./pages/ProjectSettingsPage').then((module) => ({ default: module.ProjectSettingsPage })),
);
const ProjectFormsPage = lazy(() =>
  import('./pages/ProjectFormsPage').then((module) => ({ default: module.ProjectFormsPage })),
);
const PublicFormPage = lazy(() =>
  import('./pages/PublicFormPage').then((module) => ({ default: module.PublicFormPage })),
);
const PublicSharePage = lazy(() =>
  import('./pages/PublicSharePage').then((module) => ({ default: module.PublicSharePage })),
);
const WorkspaceSettingsPage = lazy(() =>
  import('./pages/WorkspaceSettingsPage').then((module) => ({
    default: module.WorkspaceSettingsPage,
  })),
);
const MyTasksPage = lazy(() =>
  import('./pages/MyTasksPage').then((module) => ({ default: module.MyTasksPage })),
);
const ApprovalsPage = lazy(() =>
  import('./pages/ApprovalsPage').then((module) => ({ default: module.ApprovalsPage })),
);
const InboxPage = lazy(() =>
  import('./pages/InboxPage').then((module) => ({ default: module.InboxPage })),
);
const SearchPage = lazy(() =>
  import('./pages/SearchPage').then((module) => ({ default: module.SearchPage })),
);
const TokensPage = lazy(() =>
  import('./pages/TokensPage').then((module) => ({ default: module.TokensPage })),
);
const AdminUsersPage = lazy(() =>
  import('./pages/AdminUsersPage').then((module) => ({ default: module.AdminUsersPage })),
);
const SettingsPage = lazy(() =>
  import('./pages/SettingsPage').then((module) => ({ default: module.SettingsPage })),
);
const SecurityPage = lazy(() =>
  import('./pages/SecurityPage').then((module) => ({ default: module.SecurityPage })),
);
const SecurityAuditPage = lazy(() =>
  import('./pages/SecurityAuditPage').then((module) => ({
    default: module.SecurityAuditPage,
  })),
);
const TemplatesPage = lazy(() =>
  import('./pages/TemplatesPage').then((module) => ({ default: module.TemplatesPage })),
);
const AdminSchedulerPage = lazy(() =>
  import('./pages/AdminSchedulerPage').then((module) => ({
    default: module.AdminSchedulerPage,
  })),
);
const WebhooksPage = lazy(() =>
  import('./pages/WebhooksPage').then((module) => ({ default: module.WebhooksPage })),
);
const AutomationsPage = lazy(() =>
  import('./pages/AutomationsPage').then((module) => ({ default: module.AutomationsPage })),
);
const NotificationPreferencesPage = lazy(() =>
  import('./pages/NotificationPreferencesPage').then((module) => ({
    default: module.NotificationPreferencesPage,
  })),
);
const UnsubscribePage = lazy(() =>
  import('./pages/AccountEmailPages').then((module) => ({ default: module.UnsubscribePage })),
);
const ForgotPasswordPage = lazy(() =>
  import('./pages/AccountEmailPages').then((module) => ({ default: module.ForgotPasswordPage })),
);
const ResetPasswordPage = lazy(() =>
  import('./pages/AccountEmailPages').then((module) => ({ default: module.ResetPasswordPage })),
);
const AcceptInvitationPage = lazy(() =>
  import('./pages/AccountEmailPages').then((module) => ({ default: module.AcceptInvitationPage })),
);
const TimesheetsPage = lazy(() =>
  import('./pages/TimesheetsPage').then((module) => ({ default: module.TimesheetsPage })),
);
const DashboardsPage = lazy(() =>
  import('./pages/DashboardsPage').then((module) => ({ default: module.DashboardsPage })),
);
const DashboardPage = lazy(() =>
  import('./pages/DashboardPage').then((module) => ({ default: module.DashboardPage })),
);
const ProjectDashboardPage = lazy(() =>
  import('./pages/ProjectDashboardPage').then((module) => ({
    default: module.ProjectDashboardPage,
  })),
);
const GoalsPage = lazy(() =>
  import('./pages/GoalsPage').then((module) => ({ default: module.GoalsPage })),
);
const PortfoliosPage = lazy(() =>
  import('./pages/PortfoliosPage').then((module) => ({ default: module.PortfoliosPage })),
);
const StrategyMapPage = lazy(() =>
  import('./pages/StrategyMapPage').then((module) => ({ default: module.StrategyMapPage })),
);
const WorkloadPage = lazy(() =>
  import('./pages/WorkloadPage').then((module) => ({ default: module.WorkloadPage })),
);

/** Shared non-blocking fallback for every lazily loaded route. */
function RouteFallback() {
  return (
    <div className="p-6 lg:p-8" aria-busy="true">
      <Skeleton lines={3} />
    </div>
  );
}

/** One Suspense boundary per lazy route element, all using RouteFallback. */
function withSuspense(node: ReactNode) {
  return <Suspense fallback={<RouteFallback />}>{node}</Suspense>;
}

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
    <>
      <NotificationNavigator />
      <Routes>
        <Route element={<RouteBoundary />}>
          <Route path="/setup" element={withSuspense(<SetupPage />)} />
          <Route path="/login" element={<LoginPage />} />
          <Route path="/unsubscribe" element={withSuspense(<UnsubscribePage />)} />
          <Route path="/forgot-password" element={withSuspense(<ForgotPasswordPage />)} />
          <Route path="/reset-password" element={withSuspense(<ResetPasswordPage />)} />
          <Route path="/accept-invitation" element={withSuspense(<AcceptInvitationPage />)} />
          {/* Capability link: the token authorizes the API calls; no shell or auth. */}
          <Route path="/forms/:token" element={withSuspense(<PublicFormPage />)} />
          {/* Read-only portal-lite: the share token authorizes the public API only. */}
          <Route path="/share/:token" element={withSuspense(<PublicSharePage />)} />
          <Route element={<RequireSetup />}>
            <Route element={<RequireAuth />}>
              <Route element={<AppShell />}>
                <Route index element={withSuspense(<HomePage />)} />
                <Route path="projects/:projectId" element={withSuspense(<ProjectPage />)} />
                <Route
                  path="projects/:projectId/settings"
                  element={withSuspense(<ProjectSettingsPage />)}
                />
                <Route
                  path="projects/:projectId/forms"
                  element={withSuspense(<ProjectFormsPage />)}
                />
                <Route
                  path="workspaces/:workspaceId/settings"
                  element={withSuspense(<WorkspaceSettingsPage />)}
                />
                <Route
                  path="projects/:projectId/webhooks"
                  element={withSuspense(<WebhooksPage />)}
                />
                <Route
                  path="projects/:projectId/dashboard"
                  element={withSuspense(<ProjectDashboardPage />)}
                />
                <Route path="timesheets" element={withSuspense(<TimesheetsPage />)} />
                <Route
                  path="projects/:projectId/workload"
                  element={withSuspense(<WorkloadPage />)}
                />
                <Route path="workload" element={withSuspense(<WorkloadPage />)} />
                <Route path="dashboards" element={withSuspense(<DashboardsPage />)} />
                <Route path="dashboards/:dashboardId" element={withSuspense(<DashboardPage />)} />
                <Route path="goals" element={withSuspense(<GoalsPage />)} />
                <Route path="portfolios" element={withSuspense(<PortfoliosPage />)} />
                <Route path="strategy" element={withSuspense(<StrategyMapPage />)} />
                <Route
                  path="projects/:projectId/automations"
                  element={withSuspense(<AutomationsPage />)}
                />
                <Route
                  path="workspaces/:workspaceId/templates"
                  element={withSuspense(<TemplatesPage />)}
                />
                <Route path="my-tasks" element={withSuspense(<MyTasksPage />)} />
                <Route path="approvals" element={withSuspense(<ApprovalsPage />)} />
                <Route path="inbox" element={withSuspense(<InboxPage />)} />
                <Route path="search" element={withSuspense(<SearchPage />)} />
                <Route path="settings/tokens" element={withSuspense(<TokensPage />)} />
                <Route
                  path="settings/notifications"
                  element={withSuspense(<NotificationPreferencesPage />)}
                />
                <Route path="settings" element={withSuspense(<SettingsPage />)} />
                <Route path="settings/security" element={withSuspense(<SecurityPage />)} />
                <Route path="security-audit" element={withSuspense(<SecurityAuditPage />)} />
                <Route path="users" element={withSuspense(<AdminUsersPage />)} />
                <Route path="scheduler" element={withSuspense(<AdminSchedulerPage />)} />
              </Route>
            </Route>
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </>
  );
}
