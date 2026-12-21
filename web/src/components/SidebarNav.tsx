import { type NavItem, useNavState } from '@ui';
import { ChevronDown, LogOut, Menu, PanelLeftClose, PanelLeftOpen, X } from 'lucide-react';
import { type ReactNode, useId } from 'react';
import { Link } from 'react-router-dom';
import type { NavGroup } from './navGroups';

interface SidebarNavProps {
  groups: NavGroup[];
  expanded: ReadonlySet<string>;
  onToggleGroup: (groupId: string) => void;
  pathname: string;
  brand?: ReactNode;
  title: string;
  user: string | null;
  onLogout: () => void;
  storageKey: string;
}

/**
 * Local sidebar built from the shared Nav primitives (NavItem, useNavState)
 * instead of the shared Nav component. The shared Nav only renders a static
 * label for a group and gives renderLink no layout-mode context; owning the
 * markup lets each rendered copy (desktop aside and mobile drawer) scope its
 * disclosure ids with useId and lets collapsed mode be an explicit prop.
 */
export function SidebarNav({
  groups,
  expanded,
  onToggleGroup,
  pathname,
  brand,
  title,
  user,
  onLogout,
  storageKey,
}: SidebarNavProps) {
  const { collapsed, toggleCollapsed, mobileOpen, setMobileOpen, closeMobile } =
    useNavState(storageKey);
  const content = (
    <SidebarContent
      collapsed={collapsed}
      toggleCollapsed={toggleCollapsed}
      groups={groups}
      expanded={expanded}
      onToggleGroup={onToggleGroup}
      pathname={pathname}
      brand={brand}
      title={title}
      user={user}
      onLogout={onLogout}
      closeMobile={closeMobile}
    />
  );

  return (
    <>
      <button
        type="button"
        className="focus-ring fixed start-3 top-3 z-toast rounded-lg bg-bg-surface p-2 text-fg-muted shadow-sm sm:hidden"
        onClick={() => setMobileOpen((open) => !open)}
        aria-label={mobileOpen ? 'Close menu' : 'Open menu'}
        aria-expanded={mobileOpen}
      >
        {mobileOpen ? <X size={20} /> : <Menu size={20} />}
      </button>

      {mobileOpen ? (
        <div className="fixed inset-0 z-dropdown sm:hidden">
          <div
            className="absolute inset-0 bg-overlay-scrim/60"
            onClick={closeMobile}
            aria-hidden="true"
          />
          <nav
            className="relative flex h-full w-60 flex-col border-e border-border bg-bg-surface"
            aria-label="Mobile navigation"
          >
            <div className="flex flex-1 flex-col pt-14">{content}</div>
          </nav>
        </div>
      ) : null}

      <aside
        className={`hidden shrink-0 flex-col border-e border-border bg-bg-surface transition-all duration-base sm:flex ${
          collapsed ? 'w-16' : 'w-60'
        }`}
      >
        {content}
      </aside>
    </>
  );
}

interface SidebarContentProps extends Omit<SidebarNavProps, 'storageKey'> {
  collapsed: boolean;
  toggleCollapsed: () => void;
  closeMobile: () => void;
}

function SidebarContent({
  collapsed,
  toggleCollapsed,
  groups,
  expanded,
  onToggleGroup,
  pathname,
  brand,
  title,
  user,
  onLogout,
  closeMobile,
}: SidebarContentProps) {
  return (
    <>
      <div
        className="flex h-16 shrink-0 items-center gap-2 border-b border-border/60 bg-bg-app/80 px-4 backdrop-blur-md"
        title={collapsed ? title : undefined}
      >
        {brand ? <span className="shrink-0">{brand}</span> : null}
        {!collapsed ? (
          <div className="flex min-w-0 flex-col leading-tight">
            <span className="truncate font-bold text-accent-700">{title}</span>
          </div>
        ) : null}
      </div>

      <nav className="flex flex-col gap-1 px-2" aria-label="Main navigation">
        {groups.map((group) => (
          <GroupSection
            key={group.id}
            group={group}
            collapsed={collapsed}
            expanded={expanded}
            onToggleGroup={onToggleGroup}
            pathname={pathname}
            closeMobile={closeMobile}
          />
        ))}
      </nav>

      <div className="flex-1" />

      {user && onLogout ? (
        <div className="px-2 pb-2">
          {collapsed ? (
            <button
              type="button"
              onClick={onLogout}
              className="flex w-full items-center justify-center rounded-md p-2 text-fg-subtle transition-colors duration-fast hover:bg-bg-muted"
              title="Sign out"
              aria-label="Sign out"
            >
              <LogOut className="h-4 w-4" />
            </button>
          ) : (
            <div className="flex items-center gap-2 rounded-md bg-bg-muted px-3 py-2">
              <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-accent-100 text-xs font-medium text-accent-700">
                {user.charAt(0).toUpperCase()}
              </div>
              <span className="flex-1 truncate text-small text-fg-muted" title={user}>
                {user}
              </span>
              <button
                type="button"
                onClick={onLogout}
                className="rounded p-1 text-fg-subtle transition-colors duration-fast hover:bg-bg-surface hover:text-fg"
                title="Sign out"
                aria-label="Sign out"
              >
                <LogOut className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
        </div>
      ) : null}

      <button
        type="button"
        onClick={toggleCollapsed}
        aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        className="m-2 hidden self-start rounded-md p-2 text-fg-subtle transition-colors duration-fast hover:bg-bg-muted sm:block"
      >
        {collapsed ? (
          <PanelLeftOpen className="h-4 w-4" aria-hidden />
        ) : (
          <PanelLeftClose className="h-4 w-4" aria-hidden />
        )}
      </button>
    </>
  );
}

interface GroupSectionProps {
  group: NavGroup;
  collapsed: boolean;
  expanded: ReadonlySet<string>;
  onToggleGroup: (groupId: string) => void;
  pathname: string;
  closeMobile: () => void;
}

function GroupSection({
  group,
  collapsed,
  expanded,
  onToggleGroup,
  pathname,
  closeMobile,
}: GroupSectionProps) {
  // One id scope per rendered section instance: the desktop aside and the open
  // mobile drawer each get distinct toggle/panel ids.
  const baseId = useId();
  const toggleId = `${baseId}-toggle`;
  const panelId = `${baseId}-panel`;

  if (collapsed) {
    return (
      <>
        {group.items.map((item) => (
          <SidebarLink
            key={item.path}
            item={item}
            collapsed
            pathname={pathname}
            closeMobile={closeMobile}
          />
        ))}
      </>
    );
  }

  const isExpanded = expanded.has(group.id);
  return (
    <div>
      <button
        type="button"
        id={toggleId}
        aria-label={`${group.label} section`}
        aria-expanded={isExpanded}
        aria-controls={panelId}
        onClick={() => onToggleGroup(group.id)}
        className="focus-ring flex w-full items-center gap-1.5 rounded-md px-2.5 pb-1 pt-2 text-left text-caption font-medium uppercase tracking-caps text-fg-faint transition-colors duration-fast hover:bg-bg-muted hover:text-fg max-sm:min-h-11"
      >
        <ChevronDown
          aria-hidden
          className={`h-3.5 w-3.5 shrink-0 transition-transform duration-fast motion-reduce:transition-none ${
            isExpanded ? '' : '-rotate-90'
          }`}
        />
        <span className="truncate">{group.label}</span>
      </button>
      <div id={panelId} hidden={!isExpanded} className="flex flex-col gap-1">
        {group.items.map((item) => (
          <SidebarLink
            key={item.path}
            item={item}
            collapsed={false}
            pathname={pathname}
            closeMobile={closeMobile}
          />
        ))}
      </div>
    </div>
  );
}

interface SidebarLinkProps {
  item: NavItem;
  collapsed: boolean;
  pathname: string;
  closeMobile: () => void;
}

function SidebarLink({ item, collapsed, pathname, closeMobile }: SidebarLinkProps) {
  const Icon = item.icon;
  const active = pathname === item.path;
  return (
    <Link
      to={item.path}
      onClick={closeMobile}
      title={collapsed ? item.label : undefined}
      aria-current={active ? 'page' : undefined}
      className={[
        'flex h-8 items-center gap-3 rounded-md px-2.5 text-small transition-colors duration-fast max-sm:h-auto max-sm:min-h-11',
        'text-fg-muted hover:bg-bg-muted hover:text-fg',
        active && 'bg-accent-50 font-medium text-accent-700 dark:bg-accent-100/40',
        'focus-ring',
      ]
        .filter(Boolean)
        .join(' ')}
    >
      <Icon className="h-4 w-4 shrink-0" aria-hidden />
      {collapsed ? <span className="sr-only">{item.label}</span> : item.label}
    </Link>
  );
}
