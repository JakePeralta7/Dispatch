import { AppLayout, Button, type NavItem, useTheme } from '@ui';
import { Toaster } from '@ui/adapters/sonner';
import { Inbox, LayoutDashboard, ListChecks, Moon, Search, Sun, Users } from 'lucide-react';
import { Outlet, useNavigate } from 'react-router-dom';
import { useLogout, useMe } from '../api/hooks';

const baseItems: NavItem[] = [
  { path: '/', label: 'My Projects', icon: LayoutDashboard },
  { path: '/my-tasks', label: 'My Tasks', icon: ListChecks },
  { path: '/inbox', label: 'Inbox', icon: Inbox },
  { path: '/search', label: 'Search', icon: Search },
];

function ThemeToggle() {
  const { isDark, toggleTheme } = useTheme();
  return (
    <Button
      variant="ghost"
      size="icon"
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
  const me = useMe();
  const logout = useLogout();

  const user = me.data ?? null;
  const items: NavItem[] = user?.is_instance_admin
    ? [...baseItems, { path: '/users', label: 'Users', icon: Users }]
    : baseItems;

  const handleLogout = () => {
    logout.mutate(undefined, {
      onSuccess: () => navigate('/login', { replace: true }),
    });
  };

  return (
    <AppLayout
      items={items}
      brand={<span className="text-page-title text-fg">Dispatch</span>}
      title="Dispatch"
      user={user?.display_name ?? null}
      onLogout={handleLogout}
      storageKey="dispatch:sidebar-collapsed"
      header={
        <div className="flex justify-end px-4 pt-3">
          <ThemeToggle />
        </div>
      }
      toaster={<Toaster position="bottom-right" richColors closeButton duration={4000} />}
    >
      <Outlet />
    </AppLayout>
  );
}
