import { Alert, AppLayout, Button, type NavItem, useTheme } from '@ui';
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
import { useEffect, useState } from 'react';
import { Link, Navigate, Outlet, useLocation, useNavigate } from 'react-router-dom';
import { useInboxUnreadCount, useLogout, useMe, useMfaStatus } from '../api/hooks';
import { formatDateTime } from '../features/shared/dates';
import { readOfflineProfile, resolveOfflineQueueIdentity } from '../lib/offline/offlineProfile';
import { OfflineQueueProvider } from '../lib/offline/queueClient';
import { OfflineStatus } from './offline/OfflineStatus';
import { SearchPalette } from './SearchPalette';

// Sidebar sections, in the order people reach for them: daily work first,
// then planning views, personal account settings, and instance administration.
// Every item carries its group; the shared Nav renders a label only when the
// group changes, so reordering an item can never silently drop a section.
const workItems: NavItem[] = [
  { group: 'Work', path: '/', label: 'My Projects', icon: LayoutDashboard },
  { group: 'Work', path: '/my-tasks', label: 'My Tasks', icon: ListChecks },
  { group: 'Work', path: '/approvals', label: 'Approvals', icon: BadgeCheck },
  { group: 'Work', path: '/inbox', label: 'Inbox', icon: Inbox },
  // The header palette is the quick path; this keeps the full search page reachable.
  { group: 'Work', path: '/search', label: 'Search', icon: Search },
];

const planningItems: NavItem[] = [
  { group: 'Planning', path: '/dashboards', label: 'Dashboards', icon: BarChart3 },
  { group: 'Planning', path: '/goals', label: 'Goals', icon: Target },
  { group: 'Planning', path: '/portfolios', label: 'Portfolios', icon: Briefcase },
  { group: 'Planning', path: '/strategy', label: 'Strategy map', icon: MapIcon },
  { group: 'Planning', path: '/workload', label: 'Workload', icon: Gauge },
  { group: 'Planning', path: '/timesheets', label: 'Timesheets', icon: Clock },
];

const accountItems: NavItem[] = [
  { group: 'Account', path: '/settings/notifications', label: 'Notifications', icon: Bell },
  { group: 'Account', path: '/settings/security', label: 'Security', icon: ShieldCheck },
  { group: 'Account', path: '/settings/tokens', label: 'API tokens', icon: KeyRound },
];

const adminItems: NavItem[] = [
  { group: 'Administration', path: '/settings', label: 'Settings', icon: SettingsIcon },
  { group: 'Administration', path: '/users', label: 'Users', icon: Users },
  { group: 'Administration', path: '/scheduler', label: 'Scheduler', icon: Timer },
  { group: 'Administration', path: '/security-audit', label: 'Security audit', icon: ScrollText },
];

const baseItems: NavItem[] = [...workItems, ...planningItems, ...accountItems];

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
  // The shared NavItem has no badge slot; the count rides in the label so the
  // unread state is still announced by screen readers.
  const withBadge: NavItem[] = baseItems.map((item) =>
    item.path === '/inbox' && unreadCount > 0
      ? { ...item, label: `Inbox (${unreadCount > 99 ? '99+' : unreadCount})` }
      : item,
  );
  const items: NavItem[] = user?.is_instance_admin ? [...withBadge, ...adminItems] : withBadge;

  const handleLogout = () => {
    logout.mutate(undefined, {
      onSuccess: () => navigate('/login', { replace: true }),
    });
  };

  // A session past the MFA grace window may only manage MFA: pin it to the
  // security page instead of letting every other view fail request by request.
  if (mfa.data?.setup_required && location.pathname !== '/settings/security') {
    return <Navigate to="/settings/security?setup=1" replace />;
  }

  return (
    <OfflineQueueProvider userId={queueIdentity.userId} readOnly={queueIdentity.readOnly}>
      <AppLayout
        items={items}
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
        header={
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
        }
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
        <OfflineStatus />
        <Outlet />
        <SearchPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
      </AppLayout>
    </OfflineQueueProvider>
  );
}
