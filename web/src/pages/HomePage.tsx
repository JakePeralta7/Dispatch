import { Badge, Button, EmptyState, ErrorState, PageLayout, Skeleton } from '@ui';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useMyProjects, useWorkspaces } from '../api/hooks';
import { NewProjectDialog } from '../components/NewProjectDialog';
import { roleLabel } from '../features/admin/roles';

/**
 * Home: minimal My Projects picker plus the workspace entry points. The
 * project pages are otherwise unreachable, so each visible project links
 * straight to its board; each workspace links to its admin page. No widget
 * dashboard (YAGNI).
 */
export function HomePage() {
  const projects = useMyProjects();
  const workspaces = useWorkspaces();
  const [newProjectOpen, setNewProjectOpen] = useState(false);
  const projectItems = projects.data?.items ?? [];
  const workspaceItems = workspaces.data?.items ?? [];
  const hasProjects = projectItems.length > 0;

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
        {projects.isLoading ? (
          <Skeleton lines={3} />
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
        ) : (
          <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
            {projectItems.map((project) => (
              <li key={project.id}>
                <Link
                  to={`/projects/${project.id}`}
                  className="flex items-center gap-3 px-4 py-3 hover:bg-bg-muted focus-ring"
                >
                  <span className="font-medium text-fg">{project.name}</span>
                  <Badge variant="neutral">{project.key_prefix}</Badge>
                  {project.is_archived ? <Badge variant="warning">Archived</Badge> : null}
                </Link>
              </li>
            ))}
          </ul>
        )}
        {workspaces.isError ? (
          <p className="flex flex-wrap items-center gap-2 text-small text-fg-muted" role="status">
            Unable to load workspaces.
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={() => void workspaces.refetch()}
            >
              Retry
            </Button>
          </p>
        ) : null}
        {workspaceItems.length > 0 ? (
          <section aria-labelledby="workspaces-heading" className="space-y-2">
            <h2 id="workspaces-heading" className="text-label font-medium text-fg-muted">
              Workspaces
            </h2>
            <ul className="flex flex-wrap gap-2">
              {workspaceItems.map((workspace) => (
                <li key={workspace.id} className="flex flex-wrap items-center gap-2">
                  <Link
                    to={`/workspaces/${workspace.id}/settings`}
                    className="focus-ring inline-flex items-center gap-2 rounded-control border border-border bg-bg-surface px-3 py-2 text-small text-fg hover:bg-bg-muted"
                  >
                    {workspace.name}
                    <Badge variant="neutral">{roleLabel(workspace.role)}</Badge>
                  </Link>
                  <Link
                    to={`/workspaces/${workspace.id}/templates`}
                    className="focus-ring inline-flex items-center rounded-control border border-border bg-bg-surface px-3 py-2 text-small text-fg-muted hover:bg-bg-muted hover:text-fg"
                  >
                    Templates
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        ) : null}
      </div>
      {newProjectOpen ? (
        <NewProjectDialog workspaces={workspaceItems} onClose={() => setNewProjectOpen(false)} />
      ) : null}
    </PageLayout>
  );
}
