import { Alert, Badge, Button, ConflictPanel, ErrorState, PageLayout, Skeleton, Tabs } from '@ui';
import { useEffect, useMemo, useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { ApiError } from '../api/client';
import {
  type TaskMovePayload,
  type TaskRead,
  useBoardColumns,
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
import { TaskDetail } from '../components/TaskDetail';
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
  const tasks = useProjectTasks(projectId);

  const defaultBoardId = useMemo(() => {
    const items = boards.data?.items ?? [];
    return (items.find((board) => board.is_default) ?? items[0])?.id ?? null;
  }, [boards.data]);

  const columns = useBoardColumns(projectId, defaultBoardId);
  const moveTask = useMoveTask(projectId ?? -1, defaultBoardId);

  useProjectRealtime(projectId);

  const [view, setView] = useState<ProjectView>('board');
  const [searchParams, setSearchParams] = useSearchParams();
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
  const [statusFilterId, setStatusFilterId] = useState<number | null>(null);
  const [conflictMessage, setConflictMessage] = useState<string | null>(null);
  const [newTaskOpen, setNewTaskOpen] = useState(false);

  const projectData = project.data;
  const isArchived = projectData?.is_archived === true;
  const isViewer = projectData?.role === 'viewer';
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

  const filteredTasks = useMemo(() => {
    const items = tasks.data?.items ?? [];
    return statusFilterId === null
      ? items
      : items.filter((task) => task.status_id === statusFilterId);
  }, [tasks.data, statusFilterId]);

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
      title={projectData?.name ?? 'Project'}
      subtitle={
        <span className="inline-flex items-center gap-2">
          <Badge variant="neutral">{projectData?.key_prefix}</Badge>
          {isArchived ? <Badge variant="warning">Archived</Badge> : null}
        </span>
      }
      actions={
        <div className="flex items-center gap-3">
          <Tabs
            tabs={[
              { id: 'board', label: 'Board' },
              { id: 'list', label: 'List' },
            ]}
            activeTab={view}
            onChange={(id) => setView(id as ProjectView)}
            variant="segmented"
            label="Project view"
          />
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
        <div className="flex flex-wrap items-center gap-2">
          <span className="flex items-center gap-1" role="img" aria-label="Project members">
            {memberItems.slice(0, 8).map((member) => (
              <span
                key={member.user_id}
                role="img"
                title={member.display_name}
                aria-label={member.display_name}
                className="inline-flex h-7 w-7 items-center justify-center rounded-full bg-bg-muted text-caption font-semibold text-fg"
              >
                {initialsFor(member.display_name)}
              </span>
            ))}
            {memberItems.length > 8 ? (
              <span className="text-caption text-fg-muted">+{memberItems.length - 8}</span>
            ) : null}
          </span>
          <span className="mx-1 h-4 w-px bg-border" aria-hidden="true" />
          <span className="text-small text-fg-muted">Status:</span>
          <Button
            type="button"
            size="sm"
            variant={statusFilterId === null ? 'secondary' : 'ghost'}
            aria-pressed={statusFilterId === null}
            onClick={() => setStatusFilterId(null)}
          >
            All
          </Button>
          {statuses.map((status) => (
            <Button
              key={status.id}
              type="button"
              size="sm"
              variant={statusFilterId === status.id ? 'secondary' : 'ghost'}
              aria-pressed={statusFilterId === status.id}
              onClick={() => setStatusFilterId(statusFilterId === status.id ? null : status.id)}
            >
              {status.name}
            </Button>
          ))}
        </div>

        {isArchived ? (
          <Alert variant="warning" role="status">
            This project is archived. Tasks can be viewed, but drag, create, and move actions are
            disabled.
          </Alert>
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
              columns={columns.data.columns}
              readOnly={readOnly}
              readOnlyReason={readOnlyReason}
              highlightStatusId={statusFilterId}
              onMoveRequest={handleMoveRequest}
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
          projectTasks={tasks.data?.items ?? []}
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
