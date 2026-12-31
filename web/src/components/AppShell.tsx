import {
  Alert,
  AppLayout,
  Button,
  ConfirmDialog,
  type NavGroup,
  type NavItem,
  useTheme,
} from '@ui';
import { ThemedToaster } from '@ui/adapters/themed-sonner';
import {
  BadgeCheck,
  BarChart3,
  Bell,
  Briefcase,
  Clock,
  Gauge,
  Inbox,
  KeyRound,
  LayoutDashboard,
  ListChecks,
  Map as MapIcon,
  Moon,
  RadioTower,
  ScrollText,
  Search,
  Settings as SettingsIcon,
  ShieldCheck,
  Sun,
  Target,
  Timer,
  Users,
} from 'lucide-react';
import { lazy, Suspense, useState } from 'react';
import { Link, Navigate, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useInboxUnreadCount, useLogout, useMe, useMfaStatus } from '../api/hooks';
import { hasUnsavedSettingsDraft } from '../features/settings/leaveGuardState';
import { formatDateTime } from '../features/shared/dates';
import { readOfflineProfile, resolveOfflineQueueIdentity } from '../lib/offline/offlineProfile';
import { OfflineQueueProvider } from '../lib/offline/queueClient';
import { OfflineSyncOwner } from './offline/OfflineSyncOwner';

const OfflineStatus = lazy(() =>
  import('./offline/OfflineStatus').then((m) => ({ default: m.OfflineStatus })),
);

const SearchPalette = lazy(() =>
  import('./SearchPalette').then((m) => ({ default: m.SearchPalette })),
);

export const DISPATCH_NAV_GROUPS_STORAGE_KEY = 'dispatch:nav-groups:v1';
const SIDEBAR_STORAGE_KEY = 'dispatch:sidebar-collapsed';

// Sidebar sections, in the order people reach for them: daily work first,
// then planning views, personal account settings, and instance administration.
// The shared AppLayout/Nav owns the header, drawer, collapse state and
// collapsible group disclosure; the item lists below stay plain NavItems so
// labels, icons and paths are unchanged.
const workItems: NavItem[] = [
  { path: '/', label: 'My Projects', icon: LayoutDashboard },
  { path: '/my-tasks', label: 'My Tasks', icon: ListChecks },
  { path: '/approvals', label: 'Approvals', icon: BadgeCheck },
  { path: '/inbox', label: 'Inbox', icon: Inbox },
  // The header palette is the quick path; this keeps the full search page reachable.
  { path: '/search', label: 'Search', icon: Search },
];

const planningItems: NavItem[] = [
  { path: '/dashboards', label: 'Dashboards', icon: BarChart3 },
  { path: '/goals', label: 'Goals', icon: Target },
  { path: '/portfolios', label: 'Portfolios', icon: Briefcase },
  { path: '/strategy', label: 'Strategy map', icon: MapIcon },
  { path: '/workload', label: 'Workload', icon: Gauge },
  { path: '/timesheets', label: 'Timesheets', icon: Clock },
];

const accountItems: NavItem[] = [
  { path: '/settings/notifications', label: 'Notifications', icon: Bell },
  { path: '/settings/security', label: 'Security', icon: ShieldCheck },
  { path: '/settings/tokens', label: 'API tokens', icon: KeyRound },
];

const adminItems: NavItem[] = [
  { path: '/settings', label: 'Settings', icon: SettingsIcon },
  { path: '/users', label: 'Users', icon: Users },
  { path: '/scheduler', label: 'Scheduler', icon: Timer },
  { path: '/security-audit', label: 'Security audit', icon: ScrollText },
];

// The shared NavItem has no badge slot; the count rides in the label so the
// unread state is still announced by screen readers.
function withInboxBadge(items: NavItem[], unreadCount: number): NavItem[] {
  return items.map((item) =>
    item.path === '/inbox' && unreadCount > 0
      ? { ...item, label: `Inbox (${unreadCount > 99 ? '99+' : unreadCount})` }
      : item,
  );
}

function ThemeToggle() {
  const { isDark, toggleTheme } = useTheme();
  return (
    <Button
      variant="ghost"
      size="icon"
      className="touch-target"
      onClick={toggleTheme}
      aria-label={isDark ? 'Switch to light theme' : 'Switch to dark theme'}
      title={isDark ? 'Switch to light theme' : 'Switch to dark theme'}
    >
      {isDark ? <Sun size={18} /> : <Moon size={18} />}
    </Button>
  );
}

export function AppShell() {
  const navigate = useNavigate();
  const location = useLocation();
  const me = useMe();
  const mfa = useMfaStatus(me.data != null);
  const unread = useInboxUnreadCount(me.data != null);
  const logout = useLogout();
  const [logoutConfirmOpen, setLogoutConfirmOpen] = useState(false);

  const user = me.data ?? null;
  // Cold offline reopen: the guard trusts the stored profile, so the queue
  // must be that profile's (never the shared anonymous one) and writes are
  // read-only until /auth/me verifies the session again.
  const offlineProfile =
    user === null && typeof navigator !== 'undefined' && navigator.onLine === false
      ? readOfflineProfile()
      : null;
  const queueIdentity = resolveOfflineQueueIdentity(user, offlineProfile);
  const unreadCount = unread.data?.unread ?? 0;

  const groups: NavGroup[] = [
    { id: 'work', label: 'Work', items: withInboxBadge(workItems, unreadCount) },
    { id: 'planning', label: 'Planning', items: planningItems },
    { id: 'account', label: 'Account', items: accountItems },
    ...(user?.is_instance_admin
      ? [{ id: 'administration', label: 'Administration', items: adminItems }]
      : []),
  ];

  // Signing out throws away any settings draft, and the logout itself clears
  // the query cache (unmounting the settings page), so confirm here before the
  // API call instead of letting the page's leave guard race the cache clear.
  const performLogout = () => {
    setLogoutConfirmOpen(false);
    logout.mutate(undefined, {
      onSuccess: () => {
        void navigate('/login', { replace: true });
      },
    });
  };

  const handleLogout = () => {
    if (hasUnsavedSettingsDraft()) {
      setLogoutConfirmOpen(true);
      return;
    }
    performLogout();
  };

  // A session past the MFA grace window may only manage MFA: pin it to the
  // security page instead of letting every other view fail request by request.
  if (mfa.data?.setup_required && location.pathname !== '/settings/security') {
    return <Navigate to="/settings/security?setup=1" replace />;
  }

  return (
    <OfflineQueueProvider userId={queueIdentity.userId} readOnly={queueIdentity.readOnly}>
      <OfflineSyncOwner />
      <AppLayout
        groups={groups}
        // useMe() is async and owns the Administration group: the shared Nav
        // must not prune or persist stored group state until the role is known.
        groupExpansionReady={!me.isPending}
        groupStorageKey={DISPATCH_NAV_GROUPS_STORAGE_KEY}
        storageKey={SIDEBAR_STORAGE_KEY}
        brand={
          <span
            aria-hidden="true"
            className="flex h-8 w-8 items-center justify-center rounded-md bg-accent-500 text-accent-fg"
          >
            <RadioTower size={18} />
          </span>
        }
        title="Dispatch"
        user={user?.display_name ?? null}
        onLogout={handleLogout}
        header={<ThemeToggle />}
        showCommandPaletteTrigger
        renderPalette={({ open, onClose }) => (
          <Suspense fallback={null}>
            <SearchPalette open={open} onClose={onClose} />
          </Suspense>
        )}
        toaster={<ThemedToaster position="bottom-right" richColors closeButton duration={4000} />}
      >
        {mfa.data?.required && !mfa.data.enabled && !mfa.data.setup_required ? (
          <div className="px-4 pt-3">
            <Alert variant="warning" role="status">
              Multi-factor authentication is required for your account.{' '}
              <Link className="underline" to="/settings/security">
                Set it up
              </Link>
              {mfa.data.grace_expires_at
                ? ` before ${formatDateTime(mfa.data.grace_expires_at)}.`
                : '.'}
            </Alert>
          </div>
        ) : null}
        <Suspense fallback={null}>
          <OfflineStatus />
        </Suspense>
        <Outlet />
      </AppLayout>
      {logoutConfirmOpen ? (
        <ConfirmDialog
          open
          title="Sign out with unsaved changes?"
          description="Your unsaved settings edits, including a pending secret replacement or clear, will be lost."
          confirmLabel="Discard and sign out"
          variant="danger"
          onConfirm={performLogout}
          onCancel={() => setLogoutConfirmOpen(false)}
        />
      ) : null}
    </OfflineQueueProvider>
  );
}
