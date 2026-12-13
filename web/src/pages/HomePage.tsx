import { Badge, EmptyState, ErrorState, PageLayout, Skeleton } from '@ui';
import { Link } from 'react-router-dom';
import { useMyProjects } from '../api/hooks';

/**
 * Home: minimal My Projects picker. The project pages are otherwise
 * unreachable, so each visible project links straight to its board.
 * No widget dashboard (YAGNI).
 */
export function HomePage() {
  const projects = useMyProjects();

  return (
    <PageLayout title="My Projects" subtitle="Projects you can access">
      {projects.isLoading ? (
        <Skeleton lines={3} />
      ) : projects.isError ? (
        <ErrorState
          error={projects.error}
          title="Unable to load projects"
          onRetry={() => void projects.refetch()}
        />
      ) : (projects.data?.items.length ?? 0) === 0 ? (
        <EmptyState
          title="No projects yet"
          description="Projects you are a member of will appear here."
        />
      ) : (
        <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
          {projects.data?.items.map((project) => (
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
    </PageLayout>
  );
}
