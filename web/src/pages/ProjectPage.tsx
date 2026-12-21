import {
  Alert,
  Badge,
  Button,
  ConflictPanel,
  Dialog,
  EmptyState,
  ErrorState,
  Menu,
  MenuContent,
  MenuItem,
  MenuTrigger,
  PageLayout,
  Skeleton,
  Tabs,
} from '@ui';
import {
  BarChart3,
  CheckSquare,
  ChevronDown,
  ClipboardList,
  Download,
  Settings,
  Settings2,
  Upload,
  Users,
  Webhook,
  Zap,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { ApiError } from '../api/client';
import { errorMessage } from '../api/errors';
import {
  type BulkTaskOperationPayload,
  type BulkTaskUpdateFieldsPayload,
  type SavedFilterRead,
  type TaskDetailRead,
  type TaskRead,
  useBoardColumns,
  useBulkTasks,
  useDeleteTask,
  useDuplicateTask,
  useMe,
  useMoveTask,
  usePatchTask,
  useProject,
  useProjectBoards,
  useProjectCustomFields,
  useProjectMembers,
  useProjectOverview,
  useProjectTasks,
  useRestoreTask,
  useSavedFilters,
  useWorkspaces,
  useWorkspaceTags,
} from '../api/hooks';
import { BoardView } from '../components/board/BoardView';
import { NewTaskDialog } from '../components/board/NewTaskDialog';
import { TaskListView } from '../components/board/TaskListView';
import { initialsFor } from '../components/board/taskBits';
import { BulkActionBar } from '../components/bulk/BulkActionBar';
import { ProjectCalendar } from '../components/calendar/ProjectCalendar';
import { ProjectFieldsDialog } from '../components/custom-fields/ProjectFieldsDialog';
import { ImportProjectDialog } from '../components/ImportProjectDialog';
import { ProjectHealthChip } from '../components/overview/ProjectHealthChip';
import { ProjectOverview } from '../components/overview/ProjectOverview';
import { ProjectFilterBar } from '../components/ProjectFilterBar';
import { TaskDetail } from '../components/TaskDetail';
import { TaskDetailActions } from '../components/task-detail/TaskDetailActions';
import { ProjectTimeline } from '../components/timeline/ProjectTimeline';
import type { TaskMovePayload } from '../features/board/board';
import {
  buildUndoPayload,
  bulkFailureDetail,
  bulkOutcomeMessage,
  failedTaskIds,
} from '../features/bulk/bulk';
import { anchorOrToday } from '../features/calendar';
import {
  applyFiltersToSearchParams,
  buildTaskFilterQuery,
  buildTaskSortQuery,
  EMPTY_FILTERS,
  filterBoardColumns,
  filtersFromSearchParams,
  isEmptyFilters,
  type ProjectTaskFilters,
  parseTaskSort,
  type TaskSort,
  taskSortParam,
} from '../features/project-filters';
import {
  applySavedViewToSearchParams,
  buildTaskGroupQuery,
  type CalendarMode,
  parseGroupBy,
  parseProjectView,
  parseVisibleColumns,
  visibleColumnsParam,
} from '../features/saved-views';
import { parseTimelineZoom, type TaskDatePatch } from '../features/timeline';
import { useProjectRealtime } from '../realtime';

type ProjectView = 'board' | 'list' | 'calendar' | 'timeline' | 'overview';

const NARROW_VIEWPORT = '(max-width: 767px)';

function useNarrowViewport() {
  const [isNarrow, setIsNarrow] = useState(
    () => typeof window !== 'undefined' && window.matchMedia?.(NARROW_VIEWPORT).matches === true,
  );

  useEffect(() => {
    const media = window.matchMedia?.(NARROW_VIEWPORT);
    if (!media) return;
    const update = () => setIsNarrow(media.matches);
    update();
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);

  return isNarrow;
}

/**
 * Project page: header (name, key-prefix chip, member initials, status
 * filter shortcuts), Board | List switcher, archived/read-only handling,
 * and the live-update subscription for this project.
 */
export function ProjectPage() {
  const navigate = useNavigate();
  const params = useParams();
  const rawId = params.projectId;
  const parsedId = rawId === undefined ? Number.NaN : Number(rawId);
  const projectId = Number.isInteger(parsedId) && parsedId > 0 ? parsedId : null;

  const project = useProject(projectId);
  const overview = useProjectOverview(projectId);
  const boards = useProjectBoards(projectId);
  const members = useProjectMembers(projectId);
  const customFields = useProjectCustomFields(projectId);
  const customFieldItems = useMemo(() => customFields.data?.items ?? [], [customFields.data]);
  const customFieldDefinitions = useMemo(
    () => customFieldItems.map((projectField) => projectField.field),
    [customFieldItems],
  );
  const [fieldsOpen, setFieldsOpen] = useState(false);
  const me = useMe();
  const [searchParams, setSearchParams] = useSearchParams();
  const isNarrowViewport = useNarrowViewport();
  // Filters are URL-derived on every render (Task 47): absent params are
  // EMPTY_FILTERS and nothing is written on mount. Discrete changes push a
  // history entry; text-search (q-only) changes replace, so typing does
  // not flood Back/Forward. Applying a saved filter materialises its
  // criteria into these same params (ProjectFilterBar onChange), so there
  // is no ?saved= marker to go stale when the user edits afterwards.
  const filters = filtersFromSearchParams(searchParams);
  const filtersActive = !isEmptyFilters(filters);
  const sort = parseTaskSort(searchParams.get('sort'));
  const groupBy = parseGroupBy(searchParams.get('group_by'));
  const listColumns = parseVisibleColumns(searchParams.get('columns'));
  const calendarMode: CalendarMode = searchParams.get('calendar') === 'week' ? 'week' : 'month';
  const timelineZoom = parseTimelineZoom(searchParams.get('zoom'));
  // The calendar and the timeline share one anchor parameter (they are never
  // shown at once), so switching views keeps the period you were looking at.
  const calendarAnchor = anchorOrToday(searchParams.get('date'));
  const setParam = (key: string, value: string | null) => {
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      if (value === null || value === '') next.delete(key);
      else next.set(key, value);
      return next;
    });
  };
  const handleFiltersChange = (next: ProjectTaskFilters) => {
    // Compare everything except q generically so a new filter field cannot
    // be forgotten here: text edits replace the history entry, the rest push.
    const { q: nextQ, ...nextRest } = next;
    const { q: previousQ, ...previousRest } = filters;
    const otherFieldsUnchanged = JSON.stringify(nextRest) === JSON.stringify(previousRest);
    if (otherFieldsUnchanged && nextQ === previousQ) return;
    setSearchParams((prev) => applyFiltersToSearchParams(prev, next), {
      replace: otherFieldsUnchanged,
    });
  };
  const clearFilters = () => handleFiltersChange(EMPTY_FILTERS);
  const handleSortChange = (next: TaskSort | null) => {
    setSearchParams((prev) => {
      const params = new URLSearchParams(prev);
      if (next === null) {
        params.delete('sort');
      } else {
        params.set('sort', taskSortParam(next));
      }
      return params;
    });
  };
  // The list view replays the shared filter state (plus the optional server
  // sort) as query params; the board applies the filters client-side.
  const tasks = useProjectTasks(
    projectId,
    buildTaskFilterQuery(filters) + buildTaskSortQuery(sort) + buildTaskGroupQuery(groupBy),
  );

  // Saved views: the URL stays the source of truth. Applying a view
  // materialises its state into params; a project's default view is applied
  // once on first load only when the URL carries no explicit view state.
  const savedViews = useSavedFilters();
  const appliedDefaultRef = useRef<number | null>(null);
  const defaultView = useMemo(
    () =>
      (savedViews.data?.items ?? []).find(
        (saved) => saved.is_default && saved.project_id === projectId,
      ),
    [projectId, savedViews.data],
  );
  const urlStateKey = searchParams.toString();
  useEffect(() => {
    if (projectId === null || defaultView === undefined) return;
    if (appliedDefaultRef.current === projectId) return;
    appliedDefaultRef.current = projectId;
    const params = new URLSearchParams(urlStateKey);
    const explicit =
      params.has('view') ||
      params.has('sort') ||
      params.has('group_by') ||
      params.has('columns') ||
      filtersActive;
    if (explicit) return;
    setSearchParams(applySavedViewToSearchParams(params, defaultView), { replace: true });
  }, [defaultView, filtersActive, projectId, setSearchParams, urlStateKey]);
  const handleApplySavedView = (saved: SavedFilterRead) => {
    setSearchParams((prev) => applySavedViewToSearchParams(new URLSearchParams(prev), saved));
  };

  // Calendar/timeline date changes: the ordinary version-checked task PATCH,
  // with the 409 surfaced in place instead of as a generic error.
  const patchTask = usePatchTask(projectId ?? -1);
  const [rescheduleError, setRescheduleError] = useState<string | null>(null);
  const handleDateChange = async (taskToMove: TaskRead, patch: TaskDatePatch) => {
    setRescheduleError(null);
    try {
      await patchTask.mutateAsync({
        taskId: taskToMove.id,
        payload: { ...patch, version: taskToMove.version },
      });
      const summary =
        patch.start_date === undefined && patch.due_date !== undefined
          ? `Rescheduled ${taskToMove.key} to ${patch.due_date ?? 'no due date'}`
          : `Updated dates for ${taskToMove.key}`;
      toast.success(summary);
    } catch (error) {
      if (
        error instanceof ApiError &&
        (error.status === 409 || error.code === 'version_conflict')
      ) {
        setRescheduleError(
          `${taskToMove.key} changed on the server. The view reloaded; try again.`,
        );
        // Wait for the refreshed versions before the dialog can retry.
        await tasks.refetch();
      } else {
        setRescheduleError(errorMessage(error, 'Could not change the task dates.'));
      }
      throw error;
    }
  };
  const handleReschedule = (taskToMove: TaskRead, dueDate: string) =>
    handleDateChange(taskToMove, { due_date: dueDate });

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
  const requestedView = parseProjectView(searchParams.get('view'));
  // The overview tab is page state, not a saved-view layout (saved views stay
  // list/board/calendar/timeline), so it is read from the raw param first.
  const view: ProjectView =
    searchParams.get('view') === 'overview'
      ? 'overview'
      : (requestedView ?? (isNarrowViewport ? 'list' : 'board'));
  const handleViewChange = (nextView: ProjectView) => {
    if (nextView === view) return;
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      if (nextView === 'board' && !isNarrowViewport) next.delete('view');
      else next.set('view', nextView);
      return next;
    });
  };
  const handleGroupByChange = (next: string | null) => setParam('group_by', next);
  const handleColumnsChange = (next: string[]) =>
    setParam('columns', next.length > 0 ? visibleColumnsParam(next) : null);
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
  // A blocked move under the `warn` policy: the server answered 409
  // task_blocked_warning and the same move may be retried with an explicit
  // acknowledgement. `block` is a hard refusal (toast only).
  const [blockedWarning, setBlockedWarning] = useState<{
    task: TaskRead;
    payload: TaskMovePayload;
    message: string;
  } | null>(null);
  const [newTaskOpen, setNewTaskOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  // Multi-select is page state: one mode spans both views, the set holds task
  // ids, and only ids still visible in the loaded data are acted on.
  const [selectionMode, setSelectionMode] = useState(false);
  const [selectedTaskIds, setSelectedTaskIds] = useState<ReadonlySet<number>>(new Set());
  // Import is workspace-scoped: the workspaces list both feeds the dialog
  // and decides whether the Import affordance applies to this project's
  // workspace, so it is fetched with the page.
  const workspaces = useWorkspaces(projectId !== null);
  const workspaceTags = useWorkspaceTags(project.data?.workspace_id ?? null);
  const bulkTasks = useBulkTasks(projectId ?? -1);
  const deleteTask = useDeleteTask(projectId ?? -1);
  const restoreTask = useRestoreTask(projectId ?? -1);
  const duplicateTask = useDuplicateTask(projectId ?? -1);

  const projectData = project.data;
  const isArchived = projectData?.is_archived === true;
  const isViewer = projectData?.role === 'viewer';
  const canManageWebhooks = projectData?.role === 'owner' || projectData?.role === 'admin';
  // Export is member+ server-side; viewers do not even see the buttons.
  const canExport = projectData !== undefined && !isViewer;
  // Import creates a project in the workspace and the endpoint authorizes
  // the workspace role, not the current project role. Gate on that role once
  // the workspace list is known, falling back to the project role while it
  // loads (or if it fails, where the dialog surfaces the error).
  const targetWorkspaceRole = workspaces.data?.items.find(
    (workspace) => workspace.id === projectData?.workspace_id,
  )?.role;
  const canImport =
    projectData !== undefined &&
    (workspaces.data === undefined
      ? !isViewer
      : targetWorkspaceRole !== undefined && targetWorkspaceRole !== 'viewer');
  const meId = me.data?.id ?? null;
  // The board predicate can only evaluate the caller's own watch flag; any
  // other numeric watcher is a list-view-only filter, so say so instead of
  // silently disagreeing between the two views.
  const watcherFilterApproximate =
    filters.watcherId !== null && filters.watcherId !== 'me' && filters.watcherId !== meId;
  const canManageFields =
    projectData !== undefined &&
    !isArchived &&
    (projectData.role === 'owner' || projectData.role === 'admin');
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
      ? filterBoardColumns(
          allColumns,
          filters,
          me.data?.id ?? null,
          undefined,
          customFieldDefinitions,
        )
      : allColumns;
  }, [columns.data, customFieldDefinitions, filters, filtersActive, me.data]);
  // Dragging over a filtered subset could misplace cards against hidden
  // neighbours, so an active filter makes the board read-only (list
  // filtering stays fully available).
  const boardReadOnlyReason = filtersActive
    ? 'Clear the active filters to rearrange tasks on the board.'
    : readOnlyReason;

  // Only tasks the active view actually shows count as selected: the board
  // prunes against its visible columns (filters can hide cards), the list
  // against its server-filtered page. A hidden id can never reach a bulk call.
  const visibleSelectionIds = useMemo(() => {
    const ids = new Set<number>();
    if (view === 'board') {
      for (const column of visibleColumns) {
        for (const task of column.tasks) ids.add(task.id);
      }
    } else {
      for (const task of filteredTasks) ids.add(task.id);
    }
    return ids;
  }, [view, visibleColumns, filteredTasks]);

  const listVisibleIds = useMemo(
    () => new Set(filteredTasks.map((task) => task.id)),
    [filteredTasks],
  );

  const selectedTasks = useMemo(() => {
    const byId = new Map<number, TaskRead>();
    for (const task of filteredTasks) byId.set(task.id, task);
    for (const column of columns.data?.columns ?? []) {
      for (const task of column.tasks) byId.set(task.id, task);
    }
    return [...selectedTaskIds].flatMap((id) => {
      if (!visibleSelectionIds.has(id)) return [];
      const task = byId.get(id);
      return task ? [task] : [];
    });
  }, [selectedTaskIds, filteredTasks, columns.data, visibleSelectionIds]);
  const effectiveSelectedIds = useMemo(
    () => new Set(selectedTasks.map((task) => task.id)),
    [selectedTasks],
  );

  const exitSelection = () => {
    setSelectionMode(false);
    setSelectedTaskIds(new Set());
  };

  const toggleTaskSelection = (taskId: number) => {
    setSelectedTaskIds((previous) => {
      const next = new Set(previous);
      if (next.has(taskId)) next.delete(taskId);
      else next.add(taskId);
      return next;
    });
  };

  const runBulk = (payload: BulkTaskOperationPayload, verb: string) => {
    if (payload.items.length > 100) {
      toast.warning('Apply bulk actions to at most 100 tasks at a time.');
      return;
    }
    bulkTasks.mutate(payload, {
      onSuccess: (result) => {
        const undo = buildUndoPayload(result);
        // Keep anything selected meanwhile, drop succeeded items and keep
        // failed ones selected for a retry.
        setSelectedTaskIds((current) => {
          const next = new Set(current);
          for (const item of result.results) {
            if (item.outcome === 'success') next.delete(item.task_id);
          }
          for (const taskId of failedTaskIds(result)) next.add(taskId);
          return next;
        });
        const failureDetail = bulkFailureDetail(
          result,
          new Map(selectedTasks.map((task) => [task.id, task.key])),
        );
        const options = {
          ...(failureDetail ? { description: failureDetail } : {}),
          ...(undo ? { action: { label: 'Undo', onClick: () => runBulk(undo, 'reverted') } } : {}),
        };
        const message = bulkOutcomeMessage(result, verb);
        if (result.conflicts > 0 || result.failed > 0) toast.warning(message, options);
        else toast.success(message, options);
      },
      onError: (error) => toast.error(errorMessage(error, 'Could not apply the bulk action.')),
    });
  };

  // Every bulk write carries the selected task's loaded version, so a stale
  // selection reports a per-item conflict instead of overwriting a change
  // made elsewhere.
  const bulkUpdate = (fields: BulkTaskUpdateFieldsPayload) =>
    runBulk(
      {
        operation: 'update',
        fields,
        items: selectedTasks.map((task) => ({
          task_id: task.id,
          expected_version: task.version,
        })),
      },
      'updated',
    );

  const bulkMove = (statusId: number) =>
    runBulk(
      {
        operation: 'move',
        items: selectedTasks.map((task) => ({
          task_id: task.id,
          status_id: statusId,
          expected_version: task.version,
        })),
      },
      'moved',
    );

  const bulkDelete = () =>
    runBulk(
      {
        operation: 'delete',
        items: selectedTasks.map((task) => ({
          task_id: task.id,
          expected_version: task.version,
        })),
      },
      'deleted',
    );

  const handleDeleteTask = (task: TaskDetailRead) => {
    deleteTask.mutate(task.id, {
      onSuccess: () => {
        closeTaskDetail();
        toast.success('Task ' + task.key + ' deleted.', {
          action: {
            label: 'Undo',
            onClick: () =>
              restoreTask.mutate(task.id, {
                onSuccess: () => toast.success('Task ' + task.key + ' restored.'),
                onError: (error) => toast.error(errorMessage(error, 'Could not restore the task.')),
              }),
          },
        });
      },
      onError: (error) => toast.error(errorMessage(error, 'Could not delete the task.')),
    });
  };

  const handleDuplicateTask = (task: TaskDetailRead) => {
    duplicateTask.mutate(task.id, {
      onSuccess: (copy) => {
        toast.success('Task duplicated as ' + copy.key + '.', {
          action: { label: 'Open', onClick: () => openTaskDetail(copy.id) },
        });
      },
      onError: (error) => toast.error(errorMessage(error, 'Could not duplicate the task.')),
    });
  };

  const submitMove = (task: TaskRead, payload: TaskMovePayload, acknowledged: boolean) => {
    setConflictMessage(null);
    moveTask.mutate(
      {
        taskId: task.id,
        payload: acknowledged ? { ...payload, acknowledge_blockers: true } : payload,
      },
      {
        onError: (error) => {
          if (error instanceof ApiError && error.code === 'task_blocked_warning') {
            setBlockedWarning({ task, payload, message: error.message });
            return;
          }
          if (error instanceof ApiError && error.code === 'task_blocked') {
            toast.error(error.message);
            return;
          }
          if (
            error instanceof ApiError &&
            (error.status === 409 || error.code === 'version_conflict')
          ) {
            setConflictMessage(
              error.message || 'This task changed on the server. Reload to see the latest version.',
            );
          } else {
            toast.error(errorMessage(error, 'Could not move the task.'));
          }
        },
      },
    );
  };

  const handleMoveRequest = (task: TaskRead, payload: TaskMovePayload) =>
    submitMove(task, payload, false);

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
          <ProjectHealthChip health={overview.data?.health} />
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
              { id: 'overview', label: 'Overview' },
              { id: 'board', label: 'Board' },
              { id: 'list', label: 'List' },
              { id: 'calendar', label: 'Calendar' },
              { id: 'timeline', label: 'Timeline' },
            ]}
            activeTab={view}
            onChange={(id) => handleViewChange(id as ProjectView)}
            variant="segmented"
            label="Project view"
          />
          <Button
            asChild
            variant="secondary"
            size="icon"
            className="touch-target"
            aria-label="Project forms"
            title="Project forms"
          >
            <Link to={`/projects/${projectId}/forms`}>
              <ClipboardList size={16} aria-hidden="true" />
            </Link>
          </Button>
          <Button
            asChild
            variant="secondary"
            size="icon"
            className="touch-target"
            aria-label="Project settings"
            title="Project settings"
          >
            <Link to={`/projects/${projectId}/settings`}>
              <Settings size={16} aria-hidden="true" />
            </Link>
          </Button>
          <Button
            type="button"
            variant="secondary"
            disabled={!canManageFields}
            title={canManageFields ? undefined : 'Only project admins can manage fields.'}
            onClick={() => setFieldsOpen(true)}
          >
            <Settings2 size={16} aria-hidden="true" />
            Fields
          </Button>
          <Button
            type="button"
            variant="secondary"
            onClick={() => navigate(`/projects/${projectId}/dashboard`)}
          >
            <BarChart3 size={16} aria-hidden="true" />
            Dashboard
          </Button>
          <Button
            type="button"
            variant="secondary"
            onClick={() => navigate(`/projects/${projectId}/workload`)}
          >
            <Users size={16} aria-hidden="true" />
            Workload
          </Button>
          {canManageWebhooks ? (
            <>
              <Button
                type="button"
                variant="secondary"
                onClick={() => navigate(`/projects/${projectId}/webhooks`)}
              >
                <Webhook size={16} aria-hidden="true" />
                Webhooks
              </Button>
              <Button
                type="button"
                variant="secondary"
                onClick={() => navigate(`/projects/${projectId}/automations`)}
              >
                <Zap size={16} aria-hidden="true" />
                Automations
              </Button>
            </>
          ) : null}
          {canImport ? (
            <Button type="button" variant="secondary" onClick={() => setImportOpen(true)}>
              <Upload size={16} aria-hidden="true" />
              Import
            </Button>
          ) : null}
          {canExport ? (
            <Menu>
              <MenuTrigger asChild>
                <Button type="button" variant="secondary">
                  <Download size={16} aria-hidden="true" />
                  Export
                  <ChevronDown size={14} aria-hidden="true" />
                </Button>
              </MenuTrigger>
              <MenuContent align="end">
                <MenuItem asChild>
                  <a
                    href={`/api/v1/projects/${projectId}/export?format=json`}
                    download={`dispatch-${projectData?.slug ?? 'project'}-export.json`}
                  >
                    Export JSON
                  </a>
                </MenuItem>
                <MenuItem asChild>
                  <a
                    href={`/api/v1/projects/${projectId}/export?format=csv`}
                    download={`dispatch-${projectData?.slug ?? 'project'}-export.csv`}
                  >
                    Export CSV
                  </a>
                </MenuItem>
              </MenuContent>
            </Menu>
          ) : null}
          {!readOnly ? (
            <Button
              type="button"
              variant={selectionMode ? 'primary' : 'secondary'}
              aria-pressed={selectionMode}
              onClick={() => {
                if (selectionMode) exitSelection();
                else setSelectionMode(true);
              }}
            >
              <CheckSquare size={16} aria-hidden="true" />
              Select
            </Button>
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
        {view !== 'overview' ? (
          <ProjectFilterBar
            projectId={projectId}
            workspaceId={projectData?.workspace_id ?? null}
            statuses={statuses}
            members={memberItems}
            fields={customFieldItems}
            value={filters}
            onChange={handleFiltersChange}
            sort={view === 'list' ? sort : undefined}
            onSortChange={view === 'list' ? handleSortChange : undefined}
            layout={view}
            groupBy={groupBy}
            columns={listColumns}
            onApplySaved={handleApplySavedView}
          />
        ) : null}

        {isArchived ? (
          <Alert variant="warning" role="status">
            This project is archived. Tasks can be viewed, but drag, create, and move actions are
            disabled.
          </Alert>
        ) : null}

        {view === 'board' && watcherFilterApproximate ? (
          <Alert variant="info" role="status">
            The watcher filter for another user applies to the list view only; the board can only
            filter tasks you watch.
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

        {blockedWarning !== null ? (
          <Dialog
            open
            onOpenChange={(open) => {
              if (!open && !moveTask.isPending) setBlockedWarning(null);
            }}
            title="This task is blocked"
            description={blockedWarning.message}
          >
            <div className="flex justify-end gap-2">
              <Button
                type="button"
                variant="secondary"
                className="touch-target"
                onClick={() => setBlockedWarning(null)}
                disabled={moveTask.isPending}
              >
                Cancel
              </Button>
              <Button
                type="button"
                className="touch-target"
                loading={moveTask.isPending}
                onClick={() => {
                  const warning = blockedWarning;
                  setBlockedWarning(null);
                  submitMove(warning.task, warning.payload, true);
                }}
              >
                Start anyway
              </Button>
            </div>
          </Dialog>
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

        <BulkActionBar
          selectedCount={selectedTasks.length}
          statuses={statuses}
          members={memberItems}
          tags={workspaceTags.data?.items ?? []}
          busy={bulkTasks.isPending}
          onUpdate={bulkUpdate}
          onMove={bulkMove}
          onDelete={bulkDelete}
          onClear={exitSelection}
        />

        {view === 'board' ? (
          columns.isLoading ? (
            <Skeleton lines={3} />
          ) : columns.isError ? (
            <ErrorState
              error={columns.error}
              title="Unable to load the board"
              onRetry={() => void columns.refetch()}
            />
          ) : columns.data && defaultBoardId !== null ? (
            filtersActive && visibleColumns.every((column) => column.tasks.length === 0) ? (
              <EmptyState
                title="No tasks match these filters"
                description="Try changing or clearing the active filters to see more project tasks."
                action={
                  <Button type="button" variant="secondary" onClick={clearFilters}>
                    Clear filters
                  </Button>
                }
              />
            ) : (
              <BoardView
                projectId={projectId}
                boardId={defaultBoardId}
                columns={visibleColumns}
                readOnly={readOnly || filtersActive}
                readOnlyReason={boardReadOnlyReason}
                highlightStatusId={null}
                onMoveRequest={handleMoveRequest}
                onOpenTask={openTaskDetail}
                selectionMode={selectionMode}
                selectedTaskIds={effectiveSelectedIds}
                onToggleTaskSelection={toggleTaskSelection}
              />
            )
          ) : (
            <ErrorState
              error={new Error('No board is available for this project.')}
              title="No board"
            />
          )
        ) : view === 'list' ? (
          <TaskListView
            tasks={filteredTasks}
            loading={tasks.isLoading}
            error={tasks.isError ? tasks.error : undefined}
            onRetry={() => void tasks.refetch()}
            selectedTaskId={selectedTaskId}
            onSelectTask={(task) => openTaskDetail(task.id)}
            filtersActive={filtersActive}
            onClearFilters={clearFilters}
            canCreate={!readOnly}
            onCreateTask={() => setNewTaskOpen(true)}
            fields={customFieldItems}
            groupBy={groupBy}
            onGroupByChange={handleGroupByChange}
            visibleColumns={listColumns}
            onVisibleColumnsChange={handleColumnsChange}
            {...(selectionMode
              ? {
                  selectedTaskIds: effectiveSelectedIds,
                  // DataTable reports the full next set for its visible
                  // rows; ids outside the list (a board selection) survive.
                  onSelectionChange: (ids: Set<number>) =>
                    setSelectedTaskIds((current) => {
                      const next = new Set([...current].filter((id) => !listVisibleIds.has(id)));
                      for (const id of ids) next.add(id);
                      return next;
                    }),
                }
              : {})}
          />
        ) : view === 'overview' ? (
          <ProjectOverview projectId={projectId} role={projectData?.role} isArchived={isArchived} />
        ) : view === 'calendar' ? (
          <ProjectCalendar
            tasks={filteredTasks}
            loading={tasks.isLoading}
            error={tasks.isError ? tasks.error : undefined}
            onRetry={() => void tasks.refetch()}
            mode={calendarMode}
            anchor={calendarAnchor}
            onModeChange={(mode) => setParam('calendar', mode === 'month' ? null : mode)}
            onAnchorChange={(anchor) => setParam('date', anchor)}
            onOpenTask={(task) => openTaskDetail(task.id)}
            canReschedule={!readOnly}
            onReschedule={handleReschedule}
            rescheduleError={rescheduleError}
            onDismissRescheduleError={() => setRescheduleError(null)}
          />
        ) : (
          <ProjectTimeline
            tasks={filteredTasks}
            loading={tasks.isLoading}
            error={tasks.isError ? tasks.error : undefined}
            onRetry={() => void tasks.refetch()}
            fields={customFieldItems}
            groupBy={groupBy}
            onGroupByChange={handleGroupByChange}
            zoom={timelineZoom}
            anchor={calendarAnchor}
            onZoomChange={(next) => setParam('zoom', next === 'week' ? null : next)}
            onAnchorChange={(anchor) => setParam('date', anchor)}
            onOpenTask={(task) => openTaskDetail(task.id)}
            canEdit={!readOnly}
            readOnlyReason={readOnlyReason}
            onReschedule={handleDateChange}
            rescheduleError={rescheduleError}
            onDismissRescheduleError={() => setRescheduleError(null)}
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
          actions={(task) => (
            <TaskDetailActions
              task={task}
              readOnly={readOnly}
              deleting={deleteTask.isPending}
              duplicating={duplicateTask.isPending}
              onDelete={() => handleDeleteTask(task)}
              onDuplicate={() => handleDuplicateTask(task)}
            />
          )}
        />
      ) : null}
      {importOpen ? (
        <ImportProjectDialog
          workspaces={workspaces.data?.items ?? []}
          workspacesLoading={workspaces.isLoading}
          workspacesError={workspaces.error}
          onClose={() => setImportOpen(false)}
        />
      ) : null}
      {newTaskOpen && projectData !== undefined ? (
        <NewTaskDialog
          projectId={projectId}
          workspaceId={projectData.workspace_id}
          boardId={defaultBoardId}
          statuses={statuses}
          members={memberItems}
          defaultStatusId={defaultStatusId}
          onClose={() => setNewTaskOpen(false)}
        />
      ) : null}
      {fieldsOpen && projectData !== undefined ? (
        <ProjectFieldsDialog
          projectId={projectId}
          workspaceId={projectData.workspace_id}
          projectRole={projectData.role}
          workspaceRole={targetWorkspaceRole}
          onClose={() => setFieldsOpen(false)}
        />
      ) : null}
    </PageLayout>
  );
}
