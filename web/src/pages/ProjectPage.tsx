import { Alert, Badge, Button, ConflictPanel, ErrorState, PageLayout, Skeleton, Tabs } from '@ui';
import { useEffect, useMemo, useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { ApiError } from '../api/client';
import {
  type TaskMovePayload,
  type TaskRead,
  useBoardColumns,
  useMe,
  useMoveTask,
  useProject,
  useProjectBoards,
  useProjectMembers,
  useProjectTasks,
} from '../api/hooks';
import { BoardView } from '../components/board/BoardView';
import { NewTaskDialog } from '../components/board/NewTaskDialog';
import { TaskListView } from '../components/board/TaskListView';
import { initialsFor } from '../components/board/taskBits';
import { ProjectFilterBar } from '../components/ProjectFilterBar';
import { TaskDetail } from '../components/TaskDetail';
import {
  applyFiltersToSearchParams,
  buildTaskFilterQuery,
  filterBoardColumns,
  filtersFromSearchParams,
  isEmptyFilters,
  type ProjectTaskFilters,
} from '../features/project-filters';
import { useProjectRealtime } from '../realtime';

type ProjectView = 'board' | 'list';

/**
 * Project page: header (name, key-prefix chip, member initials, status
 * filter shortcuts), Board | List switcher, archived/read-only handling,
 * and the live-update subscription for this project.
 */
export function ProjectPage() {
  const params = useParams();
  const rawId = params.projectId;
  const parsedId = rawId === undefined ? Number.NaN : Number(rawId);
  const projectId = Number.isInteger(parsedId) && parsedId > 0 ? parsedId : null;

  const project = useProject(projectId);
  const boards = useProjectBoards(projectId);
  const members = useProjectMembers(projectId);
  const me = useMe();
  const [searchParams, setSearchParams] = useSearchParams();
  // Filters are URL-derived on every render (Task 47): absent params are
  // EMPTY_FILTERS and nothing is written on mount. Discrete changes push a
  // history entry; text-search (q-only) changes replace, so typing does
  // not flood Back/Forward. Applying a saved filter materialises its
  // criteria into these same params (ProjectFilterBar onChange), so there
  // is no ?saved= marker to go stale when the user edits afterwards.
  const filters = filtersFromSearchParams(searchParams);
  const filtersActive = !isEmptyFilters(filters);
  const handleFiltersChange = (next: ProjectTaskFilters) => {
    const otherFieldsUnchanged =
      next.statusIds.length === filters.statusIds.length &&
      next.statusIds.every((id, index) => id === filters.statusIds[index]) &&
      next.statusCategory === filters.statusCategory &&
      next.assigneeId === filters.assigneeId &&
      next.tagIds.length === filters.tagIds.length &&
      next.tagIds.every((id, index) => id === filters.tagIds[index]) &&
      next.due === filters.due;
    const onlyQChanged = otherFieldsUnchanged && next.q !== filters.q;
    if (otherFieldsUnchanged && next.q === filters.q) return;
    setSearchParams((prev) => applyFiltersToSearchParams(prev, next), {
      replace: onlyQChanged,
    });
  };
  // The list view replays the shared filter state as server query params;
  // the board applies the same state client-side over its columns payload.
  const tasks = useProjectTasks(projectId, buildTaskFilterQuery(filters));

  const defaultBoardId = useMemo(() => {
    const items = boards.data?.items ?? [];
    return (items.find((board) => board.is_default) ?? items[0])?.id ?? null;
  }, [boards.data]);

  const columns = useBoardColumns(projectId, defaultBoardId);
  const moveTask = useMoveTask(projectId ?? -1, defaultBoardId);

  useProjectRealtime(projectId);

  // Board/list selection is URL-derived too (?view=list; absent/invalid =
  // board), so a bookmark restores the view it was taken from and switching
  // views pushes a discrete history entry while preserving filter params.
  const view: ProjectView = searchParams.get('view') === 'list' ? 'list' : 'board';
  const handleViewChange = (nextView: ProjectView) => {
    if (nextView === view) return;
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      if (nextView === 'list') next.set('view', 'list');
      else next.delete('view');
      return next;
    });
  };
  const taskParam = searchParams.get('task');
  const parsedTaskId = taskParam === null ? Number.NaN : Number(taskParam);
  const deepLinkTaskId = Number.isInteger(parsedTaskId) && parsedTaskId > 0 ? parsedTaskId : null;
  const [selectedTaskId, setSelectedTaskId] = useState<number | null>(deepLinkTaskId);
  // External navigation (deep links, search results, back/forward) drives
  // the open detail; local opens below write the ?task= param back.
  useEffect(() => {
    setSelectedTaskId(deepLinkTaskId);
  }, [deepLinkTaskId]);

  const openTaskDetail = (taskIdToOpen: number) => {
    setSelectedTaskId(taskIdToOpen);
    const next = new URLSearchParams(searchParams);
    next.set('task', String(taskIdToOpen));
    setSearchParams(next, { replace: true });
  };
  const closeTaskDetail = () => {
    setSelectedTaskId(null);
    if (searchParams.has('task')) {
      const next = new URLSearchParams(searchParams);
      next.delete('task');
      setSearchParams(next, { replace: true });
    }
  };
  const [conflictMessage, setConflictMessage] = useState<string | null>(null);
  const [newTaskOpen, setNewTaskOpen] = useState(false);

  const projectData = project.data;
  const isArchived = projectData?.is_archived === true;
  const isViewer = projectData?.role === 'viewer';
  // Export is member+ server-side; viewers do not even see the buttons.
  const canExport = projectData !== undefined && !isViewer;
  const readOnly = projectData === undefined || isArchived || isViewer;
  const readOnlyReason = isArchived
    ? 'This project is archived and read-only.'
    : isViewer
      ? 'Viewers cannot change tasks in this project.'
      : 'This project is read-only right now.';

  const statuses = useMemo(
    () => (columns.data?.columns ?? []).map((column) => column.status),
    [columns.data],
  );

  const filteredTasks = useMemo(() => tasks.data?.items ?? [], [tasks.data]);

  const visibleColumns = useMemo(() => {
    const allColumns = columns.data?.columns ?? [];
    return filtersActive
      ? filterBoardColumns(allColumns, filters, me.data?.id ?? null)
      : allColumns;
  }, [columns.data, filters, filtersActive, me.data]);
  // Dragging over a filtered subset could misplace cards against hidden
  // neighbours, so an active filter makes the board read-only (list
  // filtering stays fully available).
  const boardReadOnlyReason = filtersActive
    ? 'Clear the active filters to rearrange tasks on the board.'
    : readOnlyReason;

  const handleMoveRequest = (task: TaskRead, payload: TaskMovePayload) => {
    setConflictMessage(null);
    moveTask.mutate(
      { taskId: task.id, payload },
      {
        onError: (error) => {
          if (
            error instanceof ApiError &&
            (error.status === 409 || error.code === 'version_conflict')
          ) {
            setConflictMessage(
              error.message || 'This task changed on the server. Reload to see the latest version.',
            );
          } else {
            toast.error(error instanceof Error ? error.message : 'Could not move the task.');
          }
        },
      },
    );
  };

  const handleReloadAfterConflict = () => {
    setConflictMessage(null);
    void columns.refetch();
    void tasks.refetch();
  };

  if (projectId === null) {
    return (
      <PageLayout title="Project">
        <ErrorState error={new Error('Invalid project.')} title="Project not found" />
      </PageLayout>
    );
  }

  if (project.isLoading || boards.isLoading) {
    return (
      <PageLayout title="Project">
        <Skeleton lines={3} />
      </PageLayout>
    );
  }

  if (project.isError) {
    return (
      <PageLayout title="Project">
        <ErrorState
          error={project.error}
          title="Unable to load this project"
          onRetry={() => void project.refetch()}
        />
      </PageLayout>
    );
  }

  if (boards.isError) {
    return (
      <PageLayout title={projectData?.name ?? 'Project'}>
        <ErrorState
          error={boards.error}
          title="Unable to load boards"
          onRetry={() => void boards.refetch()}
        />
      </PageLayout>
    );
  }

  const memberItems = members.data?.items ?? [];
  const defaultStatusId =
    statuses.find((status) => status.is_default)?.id ?? statuses[0]?.id ?? null;

  return (
    <PageLayout
      maxWidth="xl"
      title={projectData?.name ?? 'Project'}
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-2">
          <Badge variant="neutral" className="font-mono tabular-nums">
            {projectData?.key_prefix}
          </Badge>
          {isArchived ? <Badge variant="warning">Archived</Badge> : null}
          <span className="ml-1 flex items-center gap-1" role="img" aria-label="Project members">
            {memberItems.slice(0, 8).map((member) => (
              <span
                key={member.user_id}
                role="img"
                title={member.display_name}
                aria-label={member.display_name}
                className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-bg-muted text-caption font-semibold text-fg"
              >
                {initialsFor(member.display_name)}
              </span>
            ))}
            {memberItems.length > 8 ? (
              <span className="text-caption text-fg-muted">+{memberItems.length - 8}</span>
            ) : null}
          </span>
        </span>
      }
      actions={
        <div
          className="flex max-w-[calc(100vw-3rem)] flex-wrap items-center gap-3 md:max-w-[calc(100vw-18rem)] lg:max-w-[calc(100vw-19rem)]" // ui-token-allow: arbitrary-layout
        >
          {/* PageLayout's actions wrapper is shrink-0, so cap this row to
              the content-box width per breakpoint or it overflows narrow
              viewports instead of wrapping (320px evidence in T74-D). */}
          <Tabs
            tabs={[
              { id: 'board', label: 'Board' },
              { id: 'list', label: 'List' },
            ]}
            activeTab={view}
            onChange={(id) => handleViewChange(id as ProjectView)}
            variant="segmented"
            label="Project view"
          />
          {canExport ? (
            <>
              <Button asChild variant="secondary">
                <a
                  href={`/api/v1/projects/${projectId}/export?format=json`}
                  download={`dispatch-${projectData?.slug ?? 'project'}-export.json`}
                >
                  Export JSON
                </a>
              </Button>
              <Button asChild variant="secondary">
                <a
                  href={`/api/v1/projects/${projectId}/export?format=csv`}
                  download={`dispatch-${projectData?.slug ?? 'project'}-export.csv`}
                >
                  Export CSV
                </a>
              </Button>
            </>
          ) : null}
          <Button
            type="button"
            disabled={readOnly}
            title={readOnly ? readOnlyReason : undefined}
            onClick={() => setNewTaskOpen(true)}
          >
            New task
          </Button>
        </div>
      }
    >
      <div className="space-y-4">
        <ProjectFilterBar
          projectId={projectId}
          workspaceId={projectData?.workspace_id ?? null}
          statuses={statuses}
          members={memberItems}
          value={filters}
          onChange={handleFiltersChange}
        />

        {isArchived ? (
          <Alert variant="warning" role="status">
            This project is archived. Tasks can be viewed, but drag, create, and move actions are
            disabled.
          </Alert>
        ) : null}

        {view === 'board' ? (
          <div className="md:hidden">
            <Alert variant="info" role="status">
              <span className="flex flex-wrap items-center gap-3">
                <span>
                  Board drag is easiest on a wider screen. Here the columns stack vertically — the
                  list view is simpler at this width, and every card menu can still move a task by
                  status.
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => handleViewChange('list')}
                >
                  Switch to list view
                </Button>
              </span>
            </Alert>
          </div>
        ) : null}

        {conflictMessage !== null ? (
          <ConflictPanel>
            <span className="flex flex-wrap items-center gap-3">
              <span>{conflictMessage}</span>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={handleReloadAfterConflict}
              >
                Reload
              </Button>
            </span>
          </ConflictPanel>
        ) : null}

        {columns.isLoading ? (
          <Skeleton lines={3} />
        ) : columns.isError ? (
          <ErrorState
            error={columns.error}
            title="Unable to load the board"
            onRetry={() => void columns.refetch()}
          />
        ) : columns.data && defaultBoardId !== null ? (
          view === 'board' ? (
            <BoardView
              projectId={projectId}
              boardId={defaultBoardId}
              columns={visibleColumns}
              readOnly={readOnly || filtersActive}
              readOnlyReason={boardReadOnlyReason}
              highlightStatusId={null}
              onMoveRequest={handleMoveRequest}
              onOpenTask={openTaskDetail}
            />
          ) : (
            <TaskListView
              tasks={filteredTasks}
              loading={tasks.isLoading}
              error={tasks.isError ? tasks.error : undefined}
              onRetry={() => void tasks.refetch()}
              selectedTaskId={selectedTaskId}
              onSelectTask={(task) => openTaskDetail(task.id)}
            />
          )
        ) : (
          <ErrorState
            error={new Error('No board is available for this project.')}
            title="No board"
          />
        )}
      </div>
      {selectedTaskId !== null ? (
        <TaskDetail
          key={selectedTaskId}
          projectId={projectId}
          taskId={selectedTaskId}
          statuses={statuses}
          members={memberItems}
          readOnly={readOnly}
          readOnlyReason={readOnlyReason}
          onClose={closeTaskDetail}
          onOpenTask={openTaskDetail}
        />
      ) : null}
      {newTaskOpen ? (
        <NewTaskDialog
          projectId={projectId}
          boardId={defaultBoardId}
          statuses={statuses}
          members={memberItems}
          defaultStatusId={defaultStatusId}
          onClose={() => setNewTaskOpen(false)}
        />
      ) : null}
    </PageLayout>
  );
}
