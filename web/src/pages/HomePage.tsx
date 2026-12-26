import { Badge, Button, EmptyState, ErrorState, PageLayout, Skeleton } from '@ui';
import { ChevronRight } from 'lucide-react';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import type { ProjectRead, WorkspaceRead } from '../api/hooks';
import { useMyProjects, useWorkspaces } from '../api/hooks';
import { NewProjectDialog } from '../components/NewProjectDialog';
import { roleLabel } from '../features/admin/roles';
import { formatDateTime, formatRelativeTime } from '../features/shared/dates';

interface WorkspaceGroup {
  key: string;
  workspaceId: number;
  /** Null when the project's workspace is absent from the loaded workspace list. */
  workspace: WorkspaceRead | null;
  projects: ProjectRead[];
}

/**
 * Group projects under their workspace (project.workspace_id) while keeping
 * the workspace API order and each workspace's project API order. Workspaces
 * with no projects stay in the result so their settings/templates remain
 * reachable; projects whose workspace is missing get a fallback group so they
 * never disappear.
 */
function groupProjectsByWorkspace(
  workspaces: readonly WorkspaceRead[],
  projects: readonly ProjectRead[],
): WorkspaceGroup[] {
  const projectsByWorkspace = new Map<number, ProjectRead[]>();
  for (const project of projects) {
    const list = projectsByWorkspace.get(project.workspace_id);
    if (list) list.push(project);
    else projectsByWorkspace.set(project.workspace_id, [project]);
  }

  const knownWorkspaceIds = new Set(workspaces.map((workspace) => workspace.id));
  const groups: WorkspaceGroup[] = workspaces.map((workspace) => ({
    key: `workspace-${workspace.id}`,
    workspaceId: workspace.id,
    workspace,
    projects: projectsByWorkspace.get(workspace.id) ?? [],
  }));

  const missingWorkspaceOrder: number[] = [];
  for (const project of projects) {
    if (
      !knownWorkspaceIds.has(project.workspace_id) &&
      !missingWorkspaceOrder.includes(project.workspace_id)
    ) {
      missingWorkspaceOrder.push(project.workspace_id);
    }
  }
  for (const workspaceId of missingWorkspaceOrder) {
    groups.push({
      key: `missing-workspace-${workspaceId}`,
      workspaceId,
      workspace: null,
      projects: projectsByWorkspace.get(workspaceId) ?? [],
    });
  }

  return groups;
}

/**
 * Effective project roles come from backend `project_role_from`:
 * - instance admins get workspace `owner` + project `owner`
 * - workspace `owner`/`admin` resolve to project `admin`
 * - guests are capped at project `commenter`
 * - other workspace roles keep the project membership role
 *
 * Hide project roles implied by the workspace membership so rows only surface
 * meaningful differences: owner workspaces hide `owner` (instance-admin shape)
 * and `admin` (workspace-admin bypass), admin workspaces hide `admin`, guest
 * workspaces hide `guest`/`commenter` (guest cap), and other workspace roles
 * hide only their matching project role. The missing-workspace fallback has
 * no workspace role, so treat `owner`/`admin` as implied defaults and show
 * member/viewer/commenter/guest.
 */
function shouldShowProjectRole(
  projectRole: ProjectRead['role'],
  workspaceRole: WorkspaceRead['role'] | null,
): boolean {
  if (workspaceRole === null) return projectRole !== 'owner' && projectRole !== 'admin';
  switch (workspaceRole) {
    case 'owner':
      return projectRole !== 'owner' && projectRole !== 'admin';
    case 'admin':
      return projectRole !== 'admin';
    case 'guest':
      return projectRole !== 'guest' && projectRole !== 'commenter';
    default:
      return projectRole !== workspaceRole;
  }
}

/** Owner is the common workspace role and stays implicit in section headers. */
function shouldShowWorkspaceRole(role: WorkspaceRead['role']): boolean {
  return role !== 'owner';
}

function ProjectRow({
  project,
  workspaceRole,
}: {
  project: ProjectRead;
  workspaceRole: WorkspaceRead['role'] | null;
}) {
  const description = project.description?.trim();
  const showRole = shouldShowProjectRole(project.role, workspaceRole);
  return (
    <li>
      <Link
        to={`/projects/${project.id}`}
        className="focus-ring-inset group flex items-start gap-3 px-4 py-2.5 transition-colors duration-hover hover:bg-bg-muted/60 focus-visible:bg-bg-muted/60 sm:px-5"
      >
        <span className="min-w-0 flex-1 space-y-0.5">
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <span className="min-w-0 break-words text-body font-medium text-fg group-hover:text-accent-700">
              {project.name}
            </span>
            <span className="rounded-sm bg-bg-muted px-1.5 py-0.5 font-mono text-caption text-fg-muted">
              {project.key_prefix}
            </span>
            {project.is_archived ? <Badge variant="warning">Archived</Badge> : null}
          </span>
          {description ? (
            <span
              title={description}
              className="line-clamp-2 max-w-prose wrap-anywhere text-small text-fg-muted"
            >
              {description}
            </span>
          ) : null}
          <span className="flex flex-wrap items-center gap-x-2 gap-y-1 text-caption text-fg-muted">
            {showRole ? (
              <>
                <span title="Your role in this project">{roleLabel(project.role)}</span>
                <span aria-hidden="true" className="text-fg-subtle">
                  ·
                </span>
              </>
            ) : null}
            <time dateTime={project.updated_at} title={formatDateTime(project.updated_at)}>
              Updated {formatRelativeTime(project.updated_at)}
            </time>
          </span>
        </span>
        <ChevronRight
          size={18}
          aria-hidden="true"
          className="mt-0.5 shrink-0 text-fg-subtle transition-transform duration-hover group-hover:translate-x-0.5 group-hover:text-accent-700"
        />
      </Link>
    </li>
  );
}

type ProjectsState = 'ready' | 'empty' | 'error';

interface WorkspaceSectionProps {
  group: WorkspaceGroup;
  projectsState: ProjectsState;
}

function WorkspaceSection({ group, projectsState }: WorkspaceSectionProps) {
  const { workspace, workspaceId, projects } = group;
  const headingId = `${group.key}-heading`;
  const projectCountLabel = `${projects.length} ${projects.length === 1 ? 'project' : 'projects'}`;
  const hasProjectRows = projectsState === 'ready' && projects.length > 0;
  const showBody = projectsState === 'error' || hasProjectRows;
  // Global empty state already explains there are no projects; ready-state
  // empty workspaces stay header-only with a compact inline note instead.
  const projectSummary =
    projectsState !== 'ready' ? null : projects.length === 0 ? 'No projects' : projectCountLabel;

  if (workspace === null) {
    return (
      <section
        aria-labelledby={headingId}
        className="overflow-hidden rounded-card border border-dashed border-border bg-bg-surface"
      >
        <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1 border-b border-border/60 bg-bg-muted/30 px-4 py-2 sm:px-5">
          <div className="min-w-0 flex-1 space-y-0.5">
            <h2 id={headingId} className="break-words text-body font-semibold text-fg">
              Workspace #{workspaceId}
            </h2>
            <p className="text-small text-fg-muted">
              Workspace details are unavailable, but these projects are still accessible.
            </p>
          </div>
        </div>
        <ul className="divide-y divide-border/60">
          {projects.map((project) => (
            <ProjectRow key={project.id} project={project} workspaceRole={null} />
          ))}
        </ul>
      </section>
    );
  }

  const initial = workspace.name.trim().slice(0, 1).toUpperCase() || '?';
  const workspaceDescription = workspace.description?.trim();

  return (
    <section
      aria-labelledby={headingId}
      className="overflow-hidden rounded-card border border-border bg-bg-surface shadow-xs dark:shadow-sm"
    >
      <div
        className={`flex flex-wrap items-center justify-between gap-x-3 gap-y-1.5 bg-bg-muted/40 px-4 py-2 sm:px-5 ${
          showBody ? 'border-b border-border/60' : ''
        }`}
      >
        <div className="flex min-w-0 flex-1 basis-64 items-center gap-2.5">
          <span
            aria-hidden="true"
            className="flex size-6 shrink-0 items-center justify-center rounded-control bg-accent-500/10 text-caption font-semibold text-accent-700"
          >
            {initial}
          </span>
          <div className="min-w-0 flex-1 space-y-0.5">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
              <h2 id={headingId} className="min-w-0 break-words text-body font-semibold">
                <Link
                  to={`/workspaces/${workspace.id}/settings`}
                  title="Workspace settings"
                  className="focus-ring -mx-1 inline-flex items-center rounded-sm px-1 py-0.5 text-fg underline decoration-border-strong decoration-1 underline-offset-4 transition-colors duration-hover hover:text-accent-700 hover:decoration-accent-500 pointer-coarse:touch-target"
                >
                  {workspace.name}
                </Link>
              </h2>
              {shouldShowWorkspaceRole(workspace.role) ? (
                <Badge variant="info">{roleLabel(workspace.role)}</Badge>
              ) : null}
              {projectSummary ? (
                <span className="text-caption text-fg-muted">{projectSummary}</span>
              ) : null}
            </div>
            {workspaceDescription ? (
              <p
                title={workspaceDescription}
                className="line-clamp-1 max-w-prose wrap-anywhere text-caption text-fg-muted"
              >
                {workspaceDescription}
              </p>
            ) : null}
          </div>
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-1">
          <Link
            to={`/workspaces/${workspace.id}/templates`}
            aria-label={`Templates for ${workspace.name}`}
            title={`Templates for ${workspace.name}`}
            className="focus-ring inline-flex items-center rounded-control px-2 py-1 text-small font-medium text-accent-700 transition-colors duration-hover hover:bg-accent-500/10 pointer-coarse:touch-target"
          >
            Templates
          </Link>
        </div>
      </div>
      {projectsState === 'error' ? (
        <p className="px-4 py-3 text-small text-fg-muted sm:px-5">Projects could not be loaded.</p>
      ) : hasProjectRows ? (
        <ul className="divide-y divide-border/60">
          {projects.map((project) => (
            <ProjectRow key={project.id} project={project} workspaceRole={workspace.role} />
          ))}
        </ul>
      ) : null}
    </section>
  );
}

/**
 * Home: the workspace-grouped "My Projects" picker. Each workspace section
 * owns its identity, actions (settings via the workspace name, templates)
 * and its project rows so the relationship between workspaces and projects is
 * the primary structure. No widget dashboard (YAGNI).
 */
export function HomePage() {
  const projects = useMyProjects();
  const workspaces = useWorkspaces();
  const [newProjectOpen, setNewProjectOpen] = useState(false);
  const cachedProjectItems = projects.data?.items ?? [];
  const workspaceItems = workspaces.data?.items ?? [];
  const projectsFailed = projects.isError;
  // Never render cached project rows/counts alongside the project ErrorState.
  const projectItems = projectsFailed ? [] : cachedProjectItems;
  const hasProjects = cachedProjectItems.length > 0;
  const loading = projects.isLoading || workspaces.isLoading;
  const projectsState: ProjectsState = projectsFailed
    ? 'error'
    : projects.isSuccess && cachedProjectItems.length === 0
      ? 'empty'
      : 'ready';
  const groups = groupProjectsByWorkspace(workspaceItems, projectItems);

  const newProjectButton = (
    <Button type="button" className="touch-target" onClick={() => setNewProjectOpen(true)}>
      New project
    </Button>
  );

  return (
    <PageLayout
      title="My Projects"
      subtitle="Projects you can access"
      actions={hasProjects ? newProjectButton : undefined}
    >
      <div className="space-y-6">
        {loading ? (
          <Skeleton lines={4} />
        ) : projects.isError ? (
          <ErrorState
            error={projects.error}
            title="Unable to load projects"
            onRetry={() => void projects.refetch()}
          />
        ) : projectItems.length === 0 ? (
          <EmptyState
            title="No projects yet"
            description="Create your first project, or projects you are a member of will appear here."
            action={newProjectButton}
          />
        ) : null}
        {workspaces.isError ? (
          <p className="flex flex-wrap items-center gap-2 text-small text-fg-muted" role="status">
            Unable to load workspaces.
            <Button
              type="button"
              variant="secondary"
              size="sm"
              className="touch-target"
              onClick={() => void workspaces.refetch()}
            >
              Retry
            </Button>
          </p>
        ) : null}
        {!loading && groups.length > 0 ? (
          <div className="space-y-4">
            {groups.map((group) => (
              <WorkspaceSection key={group.key} group={group} projectsState={projectsState} />
            ))}
          </div>
        ) : null}
      </div>
      {newProjectOpen ? (
        <NewProjectDialog workspaces={workspaceItems} onClose={() => setNewProjectOpen(false)} />
      ) : null}
    </PageLayout>
  );
}
