/** Task list/board, detail, moves, tags, relations and activity. */
import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  applyMovePayloadToColumns,
  type BoardColumns,
  type TaskMovePayload,
} from '../../features/board/board';
import { useOfflineQueueInstance, useOfflineQueueReadOnly } from '../../lib/offline/queueClient';
import {
  createTaskOperation,
  isQueuedWrite,
  newIdempotencyKey,
  runOrQueue,
  updateTaskOperation,
} from '../../lib/offline/writes';
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from '../client';
import {
  approvalsPrefixQueryKey,
  approvalsQueryKey,
  boardColumnsQueryKey,
  myTasksQueryKey,
  projectTasksQueryKey,
  taskActivityQueryKey,
  taskDetailQueryKey,
  taskRecurrenceQueryKey,
  workspaceTagsQueryKey,
} from '../queryKeys';
import type {
  ActivityRead,
  ApprovalCancelPayload,
  ApprovalDecisionPayload,
  ApprovalListItemRead,
  ApprovalListState,
  ApprovalRequestPayload,
  BulkTaskOperationPayload,
  BulkTaskResult,
  Items,
  RecurrenceRead,
  RecurrenceUpsertPayload,
  RelationCreatePayload,
  RelationRead,
  TagCreatePayload,
  TagRead,
  TaskApprovalRead,
  TaskCreatePayload,
  TaskDetailRead,
  TaskKeyRead,
  TaskPatchPayload,
  TaskRead,
} from '../types';
import { primeCsrf } from './common';
import { invalidateProjectTaskQueries, invalidateTaskDetails } from './invalidation';

/**
 * Resolve a rendered task key inside one project via
 * GET /projects/{id}/tasks/key/{key}. Any miss (unknown, malformed,
 * deleted, other-project or invisible project) rejects with the API
 * 404 task_not_found; callers surface its message verbatim.
 */
export async function fetchTaskByKey(projectId: number, key: string): Promise<TaskKeyRead> {
  return apiGet<TaskKeyRead>(
    '/projects/' + projectId + '/tasks/key/' + encodeURIComponent(key.trim()),
  );
}

/**
 * Top-level project tasks for the list view (server order, capped page).
 * `taskQuery` is a pre-built filter suffix (`&status_id=...&tag_id=...` from
 * features/project-filters) replayed against the server list endpoint.
 */
export function useProjectTasks(projectId: number | null, taskQuery = '') {
  return useQuery({
    queryKey: projectTasksQueryKey(projectId ?? -1, taskQuery),
    queryFn: ({ signal }) =>
      apiGet<Items<TaskRead>>(
        `/projects/${projectId}/tasks?parent_task_id=none&limit=500${taskQuery}`,
        {
          signal,
        },
      ),
    enabled: projectId !== null,
  });
}

/** Query options for tasks assigned to me in one project (My Tasks fan-out). */
export function myTasksQueryOptions(projectId: number) {
  return queryOptions({
    queryKey: myTasksQueryKey(projectId),
    queryFn: ({ signal }: { signal?: AbortSignal }) =>
      apiGet<Items<TaskRead>>(
        `/projects/${projectId}/tasks?assignee_id=me&parent_task_id=none&limit=500`,
        { signal },
      ),
  });
}

/** Tasks assigned to me in one project (GET ...?assignee_id=me). */
export function useMyTasksForProject(projectId: number | null) {
  return useQuery({
    ...myTasksQueryOptions(projectId ?? -1),
    enabled: projectId !== null,
  });
}

/**
 * One page of the project activity cursor feed (id ascending, id greater
 * than afterId). This is the WS resync source of truth: callers advance
 * their cursor only to ids returned here.
 */
export async function fetchProjectActivity(
  projectId: number,
  afterId = 0,
  limit = 100,
  signal?: AbortSignal,
): Promise<Items<ActivityRead>> {
  return apiGet<Items<ActivityRead>>(
    `/projects/${projectId}/activity?after_id=${afterId}&limit=${limit}`,
    { signal },
  );
}

/**
 * Create a task (POST /projects/{id}/tasks); invalidates board/list/my-tasks.
 * Offline (or on a network failure) the write is queued instead and replays
 * later with the same idempotency key, so a lost response cannot duplicate it.
 */
export function useCreateTask(projectId: number) {
  const queryClient = useQueryClient();
  const offlineQueue = useOfflineQueueInstance();
  const offlineReadOnly = useOfflineQueueReadOnly();
  return useMutation({
    mutationFn: async (payload: TaskCreatePayload) =>
      runOrQueue<TaskRead>({
        request: async () => {
          await primeCsrf();
          return apiPost<TaskRead>(`/projects/${projectId}/tasks`, payload);
        },
        queue: () => createTaskOperation(projectId, payload, newIdempotencyKey()),
        offlineQueue,
        allowQueue: !offlineReadOnly,
      }),
    // A queued write changed nothing server-side: skip the offline refetch
    // churn. The replay refreshes every query once it actually syncs.
    onSuccess: (result) => {
      if (!isQueuedWrite(result)) invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

export interface MoveTaskVariables {
  taskId: number;
  payload: TaskMovePayload;
}

/**
 * Move a task (POST /tasks/{id}/move) with optimistic board update:
 * snapshot the columns cache, apply the move locally, roll back on any
 * error (the caller surfaces 409 version_conflict distinctly), and
 * invalidate on settle so the server payload (new version/position)
 * replaces the optimistic copy.
 */
export function useMoveTask(projectId: number, boardId: number | null) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, payload }: MoveTaskVariables) => {
      await primeCsrf();
      return apiPost<TaskRead>(`/tasks/${taskId}/move`, payload);
    },
    onMutate: async ({ taskId, payload }: MoveTaskVariables) => {
      if (boardId === null) return { key: null, previous: undefined as BoardColumns | undefined };
      const key = boardColumnsQueryKey(projectId, boardId);
      await queryClient.cancelQueries({ queryKey: boardColumnsQueryKey(projectId, boardId) });
      const previous = queryClient.getQueryData<BoardColumns>(key);
      if (previous) {
        queryClient.setQueryData(key, applyMovePayloadToColumns(previous, taskId, payload));
      }
      return { key, previous };
    },
    onError: (_error: Error, _variables: MoveTaskVariables, context) => {
      if (context?.key && context.previous) {
        queryClient.setQueryData(context.key, context.previous);
      }
    },
    onSettled: () => invalidateProjectTaskQueries(queryClient, projectId),
  });
}

/** One task with subtasks, watchers, tags and relations (detail slideover). */
export function useTaskDetail(taskId: number | null) {
  return useQuery({
    queryKey: taskDetailQueryKey(taskId ?? -1),
    queryFn: ({ signal }) => apiGet<TaskDetailRead>('/tasks/' + taskId, { signal }),
    enabled: taskId !== null,
  });
}

/** One task's activity entries (id ascending; UI reverses for display). */
export function useTaskActivity(taskId: number | null) {
  return useQuery({
    queryKey: taskActivityQueryKey(taskId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<ActivityRead>>('/tasks/' + taskId + '/activity?limit=100', { signal }),
    enabled: taskId !== null,
  });
}

/** A task's recurrence rule (404 is mapped to `null` by the caller). */
export function useTaskRecurrence(taskId: number | null) {
  return useQuery({
    queryKey: taskRecurrenceQueryKey(taskId ?? -1),
    queryFn: ({ signal }) => apiGet<RecurrenceRead>('/tasks/' + taskId + '/recurrence', { signal }),
    enabled: taskId !== null,
    retry: false,
  });
}

/** Create/replace a task's recurrence rule (version is the task's). */
export function useSetTaskRecurrence(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      taskId,
      payload,
    }: {
      taskId: number;
      payload: RecurrenceUpsertPayload;
    }) => {
      await primeCsrf();
      return apiPut<RecurrenceRead>('/tasks/' + taskId + '/recurrence', payload);
    },
    onSuccess: (_rule, variables) => {
      void queryClient.invalidateQueries({ queryKey: taskRecurrenceQueryKey(variables.taskId) });
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

/** Remove a task's recurrence rule; the task version is required. */
export function useDeleteTaskRecurrence(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, version }: { taskId: number; version: number }) => {
      await primeCsrf();
      await apiDelete<void>('/tasks/' + taskId + '/recurrence?version=' + version);
    },
    onSuccess: (_result, variables) => {
      void queryClient.invalidateQueries({ queryKey: taskRecurrenceQueryKey(variables.taskId) });
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

/** Workspace tags for the tag picker (viewer+). */
export function useWorkspaceTags(workspaceId: number | null) {
  return useQuery({
    queryKey: workspaceTagsQueryKey(workspaceId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<TagRead>>('/workspaces/' + workspaceId + '/tags', { signal }),
    enabled: workspaceId !== null,
  });
}

export interface PatchTaskVariables {
  taskId: number;
  payload: TaskPatchPayload;
}

/** Merge a queued patch into the cached detail so the UI shows the edit. */
function applyQueuedPatch(
  queryClient: ReturnType<typeof useQueryClient>,
  taskId: number,
  payload: TaskPatchPayload,
): void {
  queryClient.setQueryData<TaskDetailRead>(taskDetailQueryKey(taskId), (current) => {
    if (current === undefined) return current;
    const fields: Record<string, unknown> = { ...payload };
    delete fields.version;
    const defined = Object.fromEntries(
      Object.entries(fields).filter(([, value]) => value !== undefined),
    );
    return { ...current, ...defined } as TaskDetailRead;
  });
}

/**
 * Patch any task field set (title, description, status, dates, ...).
 * Invalidates the detail queries plus board/list/my-tasks so rollups and
 * the watching flag stay consistent everywhere they are shown.
 *
 * Offline the patch is queued (carrying the loaded version) and applied to
 * the cached detail optimistically; the queue panel owns the pending state
 * and a version conflict is reported there instead of being overwritten.
 */
export function usePatchTask(projectId: number) {
  const queryClient = useQueryClient();
  const offlineQueue = useOfflineQueueInstance();
  const offlineReadOnly = useOfflineQueueReadOnly();
  return useMutation({
    mutationFn: async ({ taskId, payload }: PatchTaskVariables) =>
      runOrQueue<TaskRead>({
        request: async () => {
          await primeCsrf();
          return apiPatch<TaskRead>(`/tasks/${taskId}`, payload);
        },
        queue: () => updateTaskOperation(taskId, projectId, payload),
        offlineQueue,
        allowQueue: !offlineReadOnly,
      }),
    onSuccess: (result, { taskId, payload }) => {
      if (isQueuedWrite(result)) {
        applyQueuedPatch(queryClient, taskId, payload);
        return;
      }
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

export interface SetWatcherVariables {
  taskId: number;
  userId: number;
  watching: boolean;
}

/** Watch/unwatch a task (self-service; viewers may watch too). */
export function useSetTaskWatcher(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, userId, watching }: SetWatcherVariables) => {
      await primeCsrf();
      const path = '/tasks/' + taskId + '/watchers/' + userId;
      if (watching) {
        await apiPut<void>(path);
      } else {
        await apiDelete<void>(path);
      }
    },
    onSuccess: () => {
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

/** Create a workspace tag (create-on-type path for the tag picker). */
export function useCreateTag(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: TagCreatePayload) => {
      await primeCsrf();
      return apiPost<TagRead>('/workspaces/' + workspaceId + '/tags', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: workspaceTagsQueryKey(workspaceId) });
    },
  });
}

/** Attach one tag to a task (idempotent server-side). */
export function useAttachTaskTag(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, tagId }: { taskId: number; tagId: number }) => {
      await primeCsrf();
      await apiPut<void>('/tasks/' + taskId + '/tags/' + tagId);
    },
    onSuccess: () => {
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

/** Detach one tag from a task (idempotent server-side). */
export function useDetachTaskTag(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, tagId }: { taskId: number; tagId: number }) => {
      await primeCsrf();
      await apiDelete<void>('/tasks/' + taskId + '/tags/' + tagId);
    },
    onSuccess: () => {
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

/** Soft-delete a task (DELETE /tasks/{id}); the caller offers restore as undo. */
export function useDeleteTask(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (taskId: number) => {
      await primeCsrf();
      await apiDelete<void>('/tasks/' + taskId);
    },
    onSuccess: () => {
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

/** Restore a soft-deleted task (POST /tasks/{id}/restore). */
export function useRestoreTask(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (taskId: number) => {
      await primeCsrf();
      return apiPost<TaskRead>('/tasks/' + taskId + '/restore');
    },
    onSuccess: () => {
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

/** Duplicate a task's fields into a new task (POST /tasks/{id}/duplicate). */
export function useDuplicateTask(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (taskId: number) => {
      await primeCsrf();
      return apiPost<TaskRead>('/tasks/' + taskId + '/duplicate');
    },
    onSuccess: () => {
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

/**
 * One bulk operation over many tasks (POST .../tasks/bulk): the server
 * reports every item as success/conflict/error, so callers must surface
 * the per-item outcome instead of assuming all-or-nothing.
 */
export function useBulkTasks(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: BulkTaskOperationPayload) => {
      await primeCsrf();
      return apiPost<BulkTaskResult>('/projects/' + projectId + '/tasks/bulk', payload);
    },
    onSuccess: () => {
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

/** Link a task to another task in the same project (blocks/related). */
export function useCreateTaskRelation(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, payload }: { taskId: number; payload: RelationCreatePayload }) => {
      await primeCsrf();
      return apiPost<RelationRead>('/tasks/' + taskId + '/relations', payload);
    },
    onSuccess: () => {
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

/** Remove one relation touching the task. */
export function useDeleteTaskRelation(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, relationId }: { taskId: number; relationId: number }) => {
      await primeCsrf();
      await apiDelete<void>('/tasks/' + taskId + '/relations/' + relationId);
    },
    onSuccess: () => {
      invalidateTaskDetails(queryClient);
      invalidateProjectTaskQueries(queryClient, projectId);
    },
  });
}

// --- approvals (EAB-103) ----------------------------------------------------

export interface ApprovalListFilters {
  workspaceId?: number;
  projectId?: number;
  state?: ApprovalListState;
  approverId?: string;
  limit?: number;
  offset?: number;
}

function approvalListQuery(filters: ApprovalListFilters): string {
  const params = new URLSearchParams();
  if (filters.workspaceId !== undefined) params.set('workspace_id', String(filters.workspaceId));
  if (filters.projectId !== undefined) params.set('project_id', String(filters.projectId));
  if (filters.state !== undefined) params.set('state', filters.state);
  if (filters.approverId !== undefined) params.set('approver_id', filters.approverId);
  if (filters.limit !== undefined) params.set('limit', String(filters.limit));
  if (filters.offset !== undefined) params.set('offset', String(filters.offset));
  return params.toString();
}

/** Approval requests across visible projects (GET /approvals). */
export function useApprovals(filters: ApprovalListFilters = {}) {
  const query = approvalListQuery(filters);
  return useQuery({
    queryKey: approvalsQueryKey(query),
    queryFn: ({ signal }) =>
      apiGet<Items<ApprovalListItemRead>>('/approvals' + (query === '' ? '' : '?' + query), {
        signal,
      }),
  });
}

function invalidateApprovals(
  queryClient: ReturnType<typeof useQueryClient>,
  projectId: number,
): void {
  invalidateTaskDetails(queryClient);
  invalidateProjectTaskQueries(queryClient, projectId);
  void queryClient.invalidateQueries({ queryKey: approvalsPrefixQueryKey });
}

/** Open (or re-open) approval on a task; expected_version is the task's. */
export function useRequestTaskApproval(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      taskId,
      payload,
    }: {
      taskId: number;
      payload: ApprovalRequestPayload;
    }) => {
      await primeCsrf();
      return apiPost<TaskApprovalRead>('/tasks/' + taskId + '/approval/request', payload);
    },
    // Refresh after a conflict too: the panel's next action needs the
    // server's current version, not the stale one that just 409'd.
    onSettled: () => invalidateApprovals(queryClient, projectId),
  });
}

/** Approve, request changes or reject; admins may override. */
export function useDecideTaskApproval(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      taskId,
      payload,
    }: {
      taskId: number;
      payload: ApprovalDecisionPayload;
    }) => {
      await primeCsrf();
      return apiPost<TaskApprovalRead>('/tasks/' + taskId + '/approval/decide', payload);
    },
    // Refresh after a conflict too: the panel's next action needs the
    // server's current version, not the stale one that just 409'd.
    onSettled: () => invalidateApprovals(queryClient, projectId),
  });
}

/** Cancel a pending request (requester, creator or admin). */
export function useCancelTaskApproval(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, payload }: { taskId: number; payload: ApprovalCancelPayload }) => {
      await primeCsrf();
      return apiPost<TaskApprovalRead>('/tasks/' + taskId + '/approval/cancel', payload);
    },
    // Refresh after a conflict too: the panel's next action needs the
    // server's current version, not the stale one that just 409'd.
    onSettled: () => invalidateApprovals(queryClient, projectId),
  });
}
