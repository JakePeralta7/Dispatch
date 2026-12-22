import { Alert, Button, ConfirmDialog, ErrorBoundary, type NavItem, useTheme } from '@ui';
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
import { useEffect, useRef, useState } from 'react';
import { Link, Navigate, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useInboxUnreadCount, useLogout, useMe, useMfaStatus } from '../api/hooks';
import { hasUnsavedSettingsDraft } from '../features/settings/leaveGuardState';
import { formatDateTime } from '../features/shared/dates';
import { readOfflineProfile, resolveOfflineQueueIdentity } from '../lib/offline/offlineProfile';
import { OfflineQueueProvider } from '../lib/offline/queueClient';
import { type NavGroup, useNavGroupExpansion } from './navGroups';
import { OfflineStatus } from './offline/OfflineStatus';
import { SearchPalette } from './SearchPalette';
import { SidebarNav } from './SidebarNav';

// Sidebar sections, in the order people reach for them: daily work first,
// then planning views, personal account settings, and instance administration.
// Each section is a collapsible subtab group. The shared Nav only renders a
// static label for NavItem.group, so the local SidebarNav composes the shared
// NavItem/useNavState primitives and owns the disclosure markup; the item
// lists below stay plain NavItems so labels, icons and paths are unchanged.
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
  const [paletteOpen, setPaletteOpen] = useState(false);
  const [logoutConfirmOpen, setLogoutConfirmOpen] = useState(false);
  const mainRef = useRef<HTMLElement>(null);
  const previousPathRef = useRef(location.pathname);

  // Cmd/Ctrl-K toggles the task search palette from anywhere in the shell.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        setPaletteOpen((current) => !current);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  // Keep the page scroll position from leaking between routes.
  useEffect(() => {
    if (previousPathRef.current === location.pathname) return;
    previousPathRef.current = location.pathname;
    const main = mainRef.current;
    if (!main) return;
    if (typeof main.scrollTo === 'function') main.scrollTo({ top: 0, left: 0 });
    main.scrollTop = 0;
    main.scrollLeft = 0;
  }, [location.pathname]);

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
  const { expanded, toggleGroup } = useNavGroupExpansion(groups, location.pathname, {
    // useMe() is async and owns the Administration group: do not prune or
    // persist stored group state until the role is known.
    ready: !me.isPending,
  });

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
      <div className="flex h-dvh bg-bg-app">
        <a href="#main-content" className="skip-link">
          Skip to content
        </a>
        <div
          key={location.pathname}
          role="status"
          aria-live="polite"
          aria-atomic="true"
          className="sr-only"
        >
          Navigated to {location.pathname}
        </div>
        <SidebarNav
          groups={groups}
          expanded={expanded}
          onToggleGroup={toggleGroup}
          pathname={location.pathname}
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
          storageKey="dispatch:sidebar-collapsed"
        />
        <main
          ref={mainRef}
          id="main-content"
          className="scrollbar-thin flex min-w-0 flex-1 flex-col overflow-y-auto pt-12 sm:pt-0"
        >
          <div className="flex items-center justify-end gap-1 px-4 pt-3">
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="touch-target"
              aria-label="Search tasks"
              title="Search tasks (Ctrl+K)"
              onClick={() => setPaletteOpen(true)}
            >
              <Search size={16} aria-hidden="true" /> Search…
            </Button>
            <ThemeToggle />
          </div>
          <ErrorBoundary>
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
            <OfflineStatus />
            <Outlet />
          </ErrorBoundary>
        </main>
        <ThemedToaster position="bottom-right" richColors closeButton duration={4000} />
        <SearchPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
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
      </div>
    </OfflineQueueProvider>
  );
}
