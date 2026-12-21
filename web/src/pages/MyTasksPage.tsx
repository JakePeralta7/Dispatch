import { useQueries } from '@tanstack/react-query';
import { Alert, Badge, Button, EmptyState, ErrorState, PageLayout, Skeleton } from '@ui';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  myTasksQueryOptions,
  type ProjectRead,
  projectCustomFieldsQueryOptions,
  type TaskRead,
  useMe,
  useMyProjects,
  useSavedFilters,
} from '../api/hooks';
import { DueDateLabel } from '../components/board/taskBits';
import { SavedFilterChips } from '../components/ProjectFilterBar';
import { groupMyTasks } from '../features/my-tasks/grouping';
import {
  filtersFromCriteria,
  isEmptyFilters,
  type ProjectTaskFilters,
  type TaskFilterCriteria,
  taskMatchesFilters,
} from '../features/project-filters';
import { localTodayISO } from '../features/shared/dates';

/**
 * My Tasks: tasks assigned to me across visible projects, grouped
 * Overdue / Today / This week / Later / No date. Per-project fan-out
 * (one assignee_id=me list per visible project) is N+1, acceptable for
 * v1 instance sizes; grouping is the pure helper in features/my-tasks/grouping.
 * Archived projects are excluded from the fan-out (the home picker still
 * lists them). A failed project fetch never silently drops its tasks:
 * a banner names the failed project(s) with a Retry action while the
 * successful groups still render.
 */
export function MyTasksPage() {
  const me = useMe();
  const savedQuery = useSavedFilters();
  // Saved-filter application here is client-side over the already-fetched
  // groups (no extra fan-out). The assignee criterion is dropped: every
  // task in this view is already assigned to me, so replaying another
  // user's assignee would be meaningless (documented Task 12 behaviour).
  const [applied, setApplied] = useState<{
    filters: ProjectTaskFilters;
    projectId: number | null;
  } | null>(null);
  const projects = useMyProjects();
  const projectItems = projects.data?.items ?? [];
  const fanOutProjects = projectItems.filter((project) => !project.is_archived);

  const perProjectQueries = useQueries({
    queries: fanOutProjects.map((project) => myTasksQueryOptions(project.id)),
    combine: (results) => ({
      tasks: results.flatMap((result) => result.data?.items ?? []),
      isLoading: results.some((result) => result.isLoading),
      failures: results
        .map((result, index) => ({ project: fanOutProjects[index], error: result.error }))
        .filter(
          (entry): entry is { project: ProjectRead; error: Error } =>
            entry.project !== undefined && entry.error != null,
        ),
      refetchFailed: () =>
        Promise.all(results.filter((result) => result.isError).map((result) => result.refetch())),
    }),
  });

  // Field definitions for the client-side saved-filter replay: one query per
  // visible project (dynamic, so useQueries), flattened because a field id is
  // unique across the workspace even when several projects enable it.
  const fieldDefinitions = useQueries({
    queries: fanOutProjects.map((project) => projectCustomFieldsQueryOptions(project.id)),
    combine: (results) =>
      results.flatMap((result) => result.data?.items ?? []).map((entry) => entry.field),
  });

  const projectName = new Map<number, ProjectRead>(
    fanOutProjects.map((project) => [project.id, project]),
  );
  const visibleTasks =
    applied === null
      ? perProjectQueries.tasks
      : perProjectQueries.tasks.filter(
          (task) =>
            (applied.projectId === null || task.project_id === applied.projectId) &&
            taskMatchesFilters(
              task,
              applied.filters,
              me.data?.id ?? null,
              localTodayISO(),
              fieldDefinitions,
            ),
        );
  const groups = groupMyTasks(visibleTasks, localTodayISO());
  const hasAnyTasks = groups.some((group) => group.tasks.length > 0);
  const failureNames = perProjectQueries.failures.map((failure) => failure.project.name).join(', ');

  return (
    <PageLayout title="My Tasks" subtitle="Assigned to you across all projects">
      {projects.isLoading || perProjectQueries.isLoading ? (
        <Skeleton lines={3} />
      ) : projects.isError ? (
        <ErrorState
          error={projects.error}
          title="Unable to load projects"
          onRetry={() => void projects.refetch()}
        />
      ) : (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <SavedFilterChips
              filters={savedQuery.data?.items ?? []}
              currentUserId={me.data?.id ?? null}
              onApply={(saved) => {
                const criteria = saved.criteria as TaskFilterCriteria;
                const parsed = filtersFromCriteria(criteria);
                setApplied({
                  filters: { ...parsed, assigneeId: null },
                  // The saved filter's project scope wins; criteria
                  // project_ids remains as the fallback for older rows.
                  projectId: saved.project_id ?? criteria.project_ids?.[0] ?? null,
                });
              }}
            />
            {applied !== null && !isEmptyFilters(applied.filters) ? (
              <Button type="button" size="sm" variant="ghost" onClick={() => setApplied(null)}>
                Clear saved filter
              </Button>
            ) : null}
          </div>
          {perProjectQueries.failures.length > 0 ? (
            <Alert variant="warning" role="status">
              <span className="flex flex-wrap items-center gap-3">
                <span>
                  Couldn&rsquo;t load tasks for {failureNames}. Their tasks are missing from this
                  list until the retry succeeds.
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => void perProjectQueries.refetchFailed()}
                >
                  Retry
                </Button>
              </span>
            </Alert>
          ) : null}
          {!hasAnyTasks ? (
            <EmptyState
              title="No tasks assigned to you"
              description="Tasks assigned to you will appear here, grouped by due date."
            />
          ) : (
            <div className="space-y-6">
              {groups
                .filter((group) => group.tasks.length > 0)
                .map((group) => (
                  <section key={group.id} aria-label={group.label}>
                    <h2 className="mb-2 flex items-center gap-2 text-section-title text-fg">
                      {group.label}
                      <Badge variant="neutral">{group.tasks.length}</Badge>
                    </h2>
                    <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
                      {group.tasks.map((task: TaskRead) => {
                        const project = projectName.get(task.project_id);
                        return (
                          <li key={task.id}>
                            <Link
                              to={`/projects/${task.project_id}?task=${task.id}`}
                              className="flex flex-wrap items-center gap-3 px-4 py-3 hover:bg-bg-muted focus-ring"
                            >
                              <span className="text-caption font-medium text-fg-muted">
                                {task.key}
                              </span>
                              <span className="font-medium text-fg">{task.title}</span>
                              {project ? (
                                <span className="text-small text-fg-muted">
                                  {project.name} ({project.key_prefix})
                                </span>
                              ) : null}
                              <span className="ms-auto text-small">
                                <DueDateLabel dueDate={task.due_date} />
                              </span>
                            </Link>
                          </li>
                        );
                      })}
                    </ul>
                  </section>
                ))}
            </div>
          )}
        </div>
      )}
    </PageLayout>
  );
}
