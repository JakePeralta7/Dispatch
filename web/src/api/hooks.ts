/**
 * TanStack Query hooks: the shared QueryClient defaults plus domain hooks
 * for health, setup/auth, and instance-admin user management. Every hook is
 * a typed apiRequest call behind useQuery/useMutation; mutations prime the
 * CSRF cookie when absent (the client also retries once on a csrf_invalid
 * 403) and invalidate the keys they make stale.
 */

import {
  QueryClient,
  queryOptions,
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { applyMovePayloadToColumns } from '../features/board/board';
import { ApiError, apiDelete, apiGet, apiPatch, apiPost, apiPut, CSRF_COOKIE } from './client';
import type {
  ActivityRead,
  AdminUserCreatePayload,
  AdminUserPatchPayload,
  ApiTokenCreatedRead,
  ApiTokenCreatePayload,
  ApiTokenRead,
  AttachmentRead,
  BoardColumns,
  BoardRead,
  BootstrapPayload,
  CommentRead,
  CsrfRead,
  HealthStatus,
  InboxEntryRead,
  InboxMarkReadPayload,
  InboxMarkResult,
  Items,
  LoginPayload,
  OidcConfig,
  ProjectCreatePayload,
  ProjectMemberRead,
  ProjectRead,
  RelationCreatePayload,
  RelationRead,
  SavedFilterCreatePayload,
  SavedFilterRead,
  SearchResultRead,
  SettingsRead,
  SettingsUpdateOut,
  SettingsUpdatePayload,
  SetupStatus,
  TagCreatePayload,
  TagRead,
  TaskCreatePayload,
  TaskDetailRead,
  TaskKeyRead,
  TaskMovePayload,
  TaskPatchPayload,
  TaskRead,
  User,
  WorkspaceCreatePayload,
  WorkspaceRead,
} from './types';
import { type AttachmentUploader, xhrUploadAttachment } from './upload';

/**
 * Generated-type aliases (./types) re-exported under their previous
 * hand-mirrored names so existing imports from './hooks' keep working.
 */
export type {
  ActivityRead,
  AdminUserCreatePayload,
  AdminUserPatchPayload,
  ApiTokenCreatedRead,
  ApiTokenRead,
  AttachmentRead,
  BoardColumn,
  BoardColumns,
  BoardRead,
  BootstrapPayload,
  CommentRead,
  HealthStatus,
  InboxEntryRead,
  Items,
  LoginPayload,
  OidcConfig,
  ProjectCreatePayload,
  ProjectMemberRead,
  ProjectRead,
  RelationCreatePayload,
  RelationDirection,
  RelationRead,
  SavedFilterRead,
  SearchResultRead,
  SettingsFieldRead,
  SettingsRead,
  SettingsSectionRead,
  SettingsUpdateOut,
  SettingsUpdatePayload,
  SetupStatus,
  StatusCategory,
  StatusSummary,
  TagCreatePayload,
  TagRead,
  TaskCreatePayload,
  TaskDetailRead,
  TaskKeyRead,
  TaskMovePayload,
  TaskPatchPayload,
  TaskPriority,
  TaskRead,
  User,
  UserRef,
  WorkspaceRead,
} from './types';

/**
 * Client-level failures (4xx ApiErrors) are deterministic — retrying them
 * only delays the error state. Transient failures retry twice with backoff.
 */
function shouldRetry(failureCount: number, error: Error): boolean {
  if (error instanceof ApiError && error.status < 500) return false;
  return failureCount < 2;
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        retry: shouldRetry,
      },
      mutations: {
        retry: false,
      },
    },
  });
}

export const healthzQueryKey = ['healthz'] as const;

/** Liveness probe (GET /api/v1/healthz); has no database dependency. */
export function useHealthQuery() {
  return useQuery({
    queryKey: healthzQueryKey,
    queryFn: ({ signal }) => apiGet<HealthStatus>('/healthz', { signal }),
  });
}

export const setupStatusQueryKey = ['setup-status'] as const;
export const meQueryKey = ['me'] as const;
export const adminUsersQueryKey = ['admin-users'] as const;

function hasCsrfCookie(): boolean {
  // Presence check only; the GET in primeCsrf mints the cookie.
  return document.cookie.includes(`${CSRF_COOKIE}=`);
}

/**
 * Ensure the dispatch_csrf cookie exists before a mutation. The GET sets a
 * fresh cookie; failures are swallowed because the client retries once on
 * csrf_invalid and surfaces a genuine failure as an ApiError.
 */
async function primeCsrf(): Promise<void> {
  if (hasCsrfCookie()) return;
  try {
    await apiGet('/auth/csrf');
  } catch {
    // Forgiving by design: the mutation's own csrf_invalid retry recovers.
  }
}

/** First-run state (GET /setup/status); safe to call before auth. */
export function useSetupStatus() {
  return useQuery({
    queryKey: setupStatusQueryKey,
    queryFn: ({ signal }) => apiGet<SetupStatus>('/setup/status', { signal }),
  });
}

export const oidcConfigQueryKey = ['oidc-config'] as const;

/** Public single-sign-on probe (GET /auth/oidc/config); drives the login-page SSO button. */
export function useOidcConfig() {
  return useQuery({
    queryKey: oidcConfigQueryKey,
    queryFn: ({ signal }) => apiGet<OidcConfig>('/auth/oidc/config', { signal }),
  });
}

export const csrfQueryKey = ['csrf'] as const;

/**
 * Issue/refresh the CSRF cookie (GET /auth/csrf). Disabled by default: it is
 * a priming action, not mounted state; mutation hooks prime on demand.
 */
export function useCsrf() {
  return useQuery({
    queryKey: csrfQueryKey,
    queryFn: ({ signal }) => apiGet<CsrfRead>('/auth/csrf', { signal }),
    enabled: false,
    staleTime: 0,
    gcTime: 0,
  });
}

/** The signed-in user (GET /auth/me); 401 throws ApiError when signed out. */
export function useMe() {
  return useQuery({
    queryKey: meQueryKey,
    queryFn: ({ signal }) => apiGet<User>('/auth/me', { signal }),
  });
}

/** Claim first-admin setup (POST /setup/bootstrap); sets session + CSRF cookies. */
export function useBootstrap() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: BootstrapPayload) => {
      await primeCsrf();
      return apiPost<User>('/setup/bootstrap', payload);
    },
    onSuccess: (user) => {
      queryClient.setQueryData(meQueryKey, user);
      void queryClient.invalidateQueries({ queryKey: setupStatusQueryKey });
    },
  });
}

/** Sign in (POST /auth/login); primes CSRF first. */
export function useLogin() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: LoginPayload) => {
      await primeCsrf();
      return apiPost<User>('/auth/login', payload);
    },
    onSuccess: (user) => {
      queryClient.setQueryData(meQueryKey, user);
      void queryClient.invalidateQueries({ queryKey: setupStatusQueryKey });
    },
  });
}

/** Sign out (POST /auth/logout); drops the cached current user. */
export function useLogout() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await primeCsrf();
      await apiPost<void>('/auth/logout');
    },
    onSuccess: () => {
      queryClient.removeQueries({ queryKey: meQueryKey });
    },
  });
}

/** All instance users (GET /admin/users, instance admins only). */
export function useAdminUsers(enabled = true) {
  return useQuery({
    queryKey: adminUsersQueryKey,
    queryFn: ({ signal }) => apiGet<Items<User>>('/admin/users', { signal }),
    enabled,
  });
}

/** Create a user (POST /admin/users); invalidates the admin list. */
export function useCreateAdminUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: AdminUserCreatePayload) => {
      await primeCsrf();
      return apiPost<User>('/admin/users', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminUsersQueryKey });
    },
  });
}

/** Patch a user (PATCH /admin/users/{id}); invalidates list and me. */
export function usePatchAdminUser() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, payload }: { id: number; payload: AdminUserPatchPayload }) => {
      await primeCsrf();
      return apiPatch<User>(`/admin/users/${id}`, payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminUsersQueryKey });
      void queryClient.invalidateQueries({ queryKey: meQueryKey });
    },
  });
}

/** Reset a user's password (POST /admin/users/{id}/reset-password). */
export function useResetAdminUserPassword() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ id, password }: { id: number; password: string }) => {
      await primeCsrf();
      return apiPost<User>(`/admin/users/${id}/reset-password`, { password });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: adminUsersQueryKey });
      void queryClient.invalidateQueries({ queryKey: meQueryKey });
    },
  });
}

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

export const myProjectsQueryKey = ['my-projects'] as const;
export const projectQueryKey = (projectId: number) => ['project', projectId] as const;
export const projectBoardsQueryKey = (projectId: number) => ['project-boards', projectId] as const;
export const boardColumnsQueryKey = (projectId: number, boardId?: number | null) =>
  boardId == null
    ? (['board-columns', projectId] as const)
    : (['board-columns', projectId, boardId] as const);
export const projectTasksQueryKey = (projectId: number, taskQuery = '') =>
  taskQuery === ''
    ? (['project-tasks', projectId] as const)
    : (['project-tasks', projectId, taskQuery] as const);
export const projectMembersQueryKey = (projectId: number) =>
  ['project-members', projectId] as const;
export const myTasksQueryKey = (projectId: number) => ['my-tasks', projectId] as const;

/**
 * Invalidate every task-bearing query for one project (prefix matching, so
 * any board of the project is covered). Used by create/move mutations and
 * by the realtime flush.
 */
export function invalidateProjectTaskQueries(queryClient: QueryClient, projectId: number): void {
  void queryClient.invalidateQueries({ queryKey: boardColumnsQueryKey(projectId) });
  void queryClient.invalidateQueries({ queryKey: projectTasksQueryKey(projectId) });
  void queryClient.invalidateQueries({ queryKey: myTasksQueryKey(projectId) });
}

/** Every project the caller can see, across workspaces (GET /projects). */
export function useMyProjects(enabled = true) {
  return useQuery({
    queryKey: myProjectsQueryKey,
    queryFn: ({ signal }) => apiGet<Items<ProjectRead>>('/projects', { signal }),
    enabled,
  });
}

export const workspacesQueryKey = ['workspaces'] as const;

/** Workspaces the caller belongs to (GET /workspaces). */
export function useWorkspaces(enabled = true) {
  return useQuery({
    queryKey: workspacesQueryKey,
    queryFn: ({ signal }) => apiGet<Items<WorkspaceRead>>('/workspaces', { signal }),
    enabled,
  });
}

/** Create a workspace (POST /workspaces); the slug is derived server-side
 *  when omitted, so callers send the name only. */
export function useCreateWorkspace() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: WorkspaceCreatePayload) => {
      await primeCsrf();
      return apiPost<WorkspaceRead>('/workspaces', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: workspacesQueryKey });
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
    },
  });
}

/** Create a project in a workspace (POST /workspaces/{id}/projects). */
export function useCreateProject() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      workspaceId,
      payload,
    }: {
      workspaceId: number;
      payload: ProjectCreatePayload;
    }) => {
      await primeCsrf();
      return apiPost<ProjectRead>('/workspaces/' + workspaceId + '/projects', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
      void queryClient.invalidateQueries({ queryKey: workspacesQueryKey });
    },
  });
}

/** One visible project (GET /projects/{id}). */
export function useProject(projectId: number | null) {
  return useQuery({
    queryKey: projectQueryKey(projectId ?? -1),
    queryFn: ({ signal }) => apiGet<ProjectRead>(`/projects/${projectId}`, { signal }),
    enabled: projectId !== null,
  });
}

/** A project's boards in API order (default first). */
export function useProjectBoards(projectId: number | null) {
  return useQuery({
    queryKey: projectBoardsQueryKey(projectId ?? -1),
    queryFn: ({ signal }) => apiGet<Items<BoardRead>>(`/projects/${projectId}/boards`, { signal }),
    enabled: projectId !== null,
  });
}

/** Board columns payload: ordered statuses, top-level tasks, counts. */
export function useBoardColumns(projectId: number | null, boardId: number | null) {
  return useQuery({
    queryKey: boardColumnsQueryKey(projectId ?? -1, boardId),
    queryFn: ({ signal }) =>
      apiGet<BoardColumns>(`/projects/${projectId}/boards/${boardId}/columns`, {
        signal,
      }),
    enabled: projectId !== null && boardId !== null,
  });
}

/**
 * Top-level project tasks for the list view (server order, capped page).
 * `taskQuery` is a pre-built filter suffix (`&status_id=…&tag_id=…` from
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

/** Project members (assignee options and header avatars). */
export function useProjectMembers(projectId: number | null) {
  return useQuery({
    queryKey: projectMembersQueryKey(projectId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<ProjectMemberRead>>(`/projects/${projectId}/members`, { signal }),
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

/** Create a task (POST /projects/{id}/tasks); invalidates board/list/my-tasks. */
export function useCreateTask(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: TaskCreatePayload) => {
      await primeCsrf();
      return apiPost<TaskRead>(`/projects/${projectId}/tasks`, payload);
    },
    onSuccess: () => invalidateProjectTaskQueries(queryClient, projectId),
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

// --- task detail / comments ------------------------------------------------

export const taskDetailQueryKey = (taskId: number) => ['task-detail', taskId] as const;
/** Prefix matching every task detail (parent rollups included); invalidation only. */
export const taskDetailPrefixQueryKey = ['task-detail'] as const;
export const taskCommentsQueryKey = (taskId: number) => ['task-comments', taskId] as const;
export const taskActivityQueryKey = (taskId: number) => ['task-activity', taskId] as const;
export const taskAttachmentsQueryKey = (taskId: number) => ['task-attachments', taskId] as const;
export const workspaceTagsQueryKey = (workspaceId: number) =>
  ['workspace-tags', workspaceId] as const;

/** Prefix-invalidating every open task detail (parent rollups included). */
function invalidateTaskDetails(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: taskDetailPrefixQueryKey });
}

/** One task with subtasks, watchers, tags and relations (detail slideover). */
export function useTaskDetail(taskId: number | null) {
  return useQuery({
    queryKey: taskDetailQueryKey(taskId ?? -1),
    queryFn: ({ signal }) => apiGet<TaskDetailRead>('/tasks/' + taskId, { signal }),
    enabled: taskId !== null,
  });
}

/** Comment thread for one task, oldest first (server order). */
export function useTaskComments(taskId: number | null) {
  return useQuery({
    queryKey: taskCommentsQueryKey(taskId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<CommentRead>>('/tasks/' + taskId + '/comments', { signal }),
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

/**
 * Patch any task field set (title, description, status, dates, ...).
 * Invalidates the detail queries plus board/list/my-tasks so rollups and
 * the watching flag stay consistent everywhere they are shown.
 */
export function usePatchTask(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, payload }: PatchTaskVariables) => {
      await primeCsrf();
      return apiPatch<TaskRead>('/tasks/' + taskId, payload);
    },
    onSuccess: () => {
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

/** Post a comment on a task; invalidates the thread and its activity feed. */
export function useCreateComment(taskId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (bodyJson: Record<string, unknown> | null) => {
      await primeCsrf();
      return apiPost<CommentRead>('/tasks/' + taskId + '/comments', { body_json: bodyJson });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: taskCommentsQueryKey(taskId) });
      void queryClient.invalidateQueries({ queryKey: taskActivityQueryKey(taskId) });
    },
  });
}

/** Replace a comment body (author only, enforced server-side too). */
export function useUpdateComment(taskId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      commentId,
      bodyJson,
    }: {
      commentId: number;
      bodyJson: Record<string, unknown> | null;
    }) => {
      await primeCsrf();
      return apiPatch<CommentRead>('/comments/' + commentId, { body_json: bodyJson });
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: taskCommentsQueryKey(taskId) });
      void queryClient.invalidateQueries({ queryKey: taskActivityQueryKey(taskId) });
    },
  });
}

/** Soft-delete a comment (author only, enforced server-side too). */
export function useDeleteComment(taskId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (commentId: number) => {
      await primeCsrf();
      await apiDelete<void>('/comments/' + commentId);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: taskCommentsQueryKey(taskId) });
      void queryClient.invalidateQueries({ queryKey: taskActivityQueryKey(taskId) });
    },
  });
}

// --- task attachments (Task 11) ---------------------------------------------
//
// Uploads go through the injectable uploader seam (web/src/api/upload.ts):
// XHR with progress by default, a fake in tests. Mutations invalidate the
// attachment list, the task detail + activity, and the board/list/my-tasks
// queries so attachment_count stays correct everywhere it is shown.

export interface UploadAttachmentVariables {
  file: File;
  onProgress?: (fraction: number) => void;
}

/** Attachment metadata for one task, oldest first (server order). */
export function useTaskAttachments(taskId: number | null) {
  return useQuery({
    queryKey: taskAttachmentsQueryKey(taskId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<AttachmentRead>>('/tasks/' + taskId + '/attachments', { signal }),
    enabled: taskId !== null,
  });
}

function invalidateAttachmentQueries(
  queryClient: QueryClient,
  taskId: number,
  projectId: number,
): void {
  void queryClient.invalidateQueries({ queryKey: taskAttachmentsQueryKey(taskId) });
  void queryClient.invalidateQueries({ queryKey: taskActivityQueryKey(taskId) });
  invalidateTaskDetails(queryClient);
  invalidateProjectTaskQueries(queryClient, projectId);
}

/** Upload one file to a task (member+); progress comes from the uploader. */
export function useUploadAttachment(
  taskId: number,
  projectId: number,
  uploader?: AttachmentUploader,
) {
  const queryClient = useQueryClient();
  const upload = uploader ?? xhrUploadAttachment;
  return useMutation({
    mutationFn: async ({ file, onProgress }: UploadAttachmentVariables) => {
      await primeCsrf();
      return upload({ taskId, file, onProgress });
    },
    onSuccess: () => invalidateAttachmentQueries(queryClient, taskId, projectId),
  });
}

// --- search, saved filters, inbox, API tokens (Task 12) -----------------------
//
// The board/list TaskRead gains tag_ids server-side (Task 12), so the
// shared filter bar can apply tag
// criteria client-side over the columns payload as well as server-side.

export const searchQueryKey = (q: string) => ['search', q] as const;

/** Cross-project task search (GET /search); empty queries stay disabled. */
export function useSearch(q: string, enabled = true) {
  const trimmed = q.trim();
  return useQuery({
    queryKey: searchQueryKey(trimmed),
    queryFn: ({ signal }) =>
      apiGet<Items<SearchResultRead>>(`/search?q=${encodeURIComponent(trimmed)}&limit=20`, {
        signal,
      }),
    enabled: enabled && trimmed !== '',
  });
}

export const savedFiltersQueryKey = ['saved-filters'] as const;

/** The caller's saved filters (GET /saved-filters). */
export function useSavedFilters() {
  return useQuery({
    queryKey: savedFiltersQueryKey,
    queryFn: ({ signal }) => apiGet<Items<SavedFilterRead>>('/saved-filters', { signal }),
  });
}

/** Store a saved filter (POST /saved-filters). */
export function useCreateSavedFilter() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: SavedFilterCreatePayload) => {
      await primeCsrf();
      return apiPost<SavedFilterRead>('/saved-filters', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: savedFiltersQueryKey });
    },
  });
}

/** Delete a saved filter (DELETE /saved-filters/{id}). */
export function useDeleteSavedFilter() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (filterId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/saved-filters/${filterId}`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: savedFiltersQueryKey });
    },
  });
}

export const inboxQueryKey = ['inbox'] as const;

/** One derived inbox page (GET /inbox), newest first with cursor. */
export function fetchInboxPage(
  beforeId?: number,
  signal?: AbortSignal,
): Promise<Items<InboxEntryRead>> {
  const cursor = beforeId === undefined ? '' : `&before_id=${beforeId}`;
  return apiGet<Items<InboxEntryRead>>(`/inbox?limit=50${cursor}`, { signal });
}

/** Derived inbox entries as pages walked by `before_id` (GET /inbox). */
export function useInbox() {
  return useInfiniteQuery({
    queryKey: inboxQueryKey,
    queryFn: ({ signal, pageParam }) => fetchInboxPage(pageParam as number | undefined, signal),
    initialPageParam: undefined as number | undefined,
    getNextPageParam: (lastPage) => {
      const items = lastPage.items;
      return items.length === 50 ? items[items.length - 1]?.id : undefined;
    },
  });
}

/** Mark specific inbox entries read (POST /inbox/read). */
export function useMarkInboxRead() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (activityIds: number[]) => {
      await primeCsrf();
      const payload: InboxMarkReadPayload = { activity_ids: activityIds };
      return apiPost<InboxMarkResult>('/inbox/read', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: inboxQueryKey });
    },
  });
}

/** Mark every matching inbox entry read (POST /inbox/read-all). */
export function useMarkAllInboxRead() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      await primeCsrf();
      return apiPost<InboxMarkResult>('/inbox/read-all');
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: inboxQueryKey });
    },
  });
}

export const apiTokensQueryKey = ['api-tokens'] as const;

/** The caller's API tokens (GET /auth/tokens; metadata only). */
export function useApiTokens() {
  return useQuery({
    queryKey: apiTokensQueryKey,
    queryFn: ({ signal }) => apiGet<Items<ApiTokenRead>>('/auth/tokens', { signal }),
  });
}

/** Create an API token (POST /auth/tokens); plaintext returned once. */
export function useCreateApiToken() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: ApiTokenCreatePayload) => {
      await primeCsrf();
      return apiPost<ApiTokenCreatedRead>('/auth/tokens', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: apiTokensQueryKey });
    },
  });
}

/** Revoke an API token (DELETE /auth/tokens/{id}). */
export function useRevokeApiToken() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (tokenId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/auth/tokens/${tokenId}`);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: apiTokensQueryKey });
    },
  });
}

export const settingsQueryKey = ['settings'] as const;

/** Instance-admin runtime settings (GET /settings; metadata + safe values). */
export function useSettings(enabled = true) {
  return useQuery({
    queryKey: settingsQueryKey,
    queryFn: ({ signal }) => apiGet<SettingsRead>('/settings', { signal }),
    enabled,
  });
}

/** Save runtime settings (PUT /settings); replaces the cached revision/values. */
export function useUpdateSettings() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: SettingsUpdatePayload) => {
      await primeCsrf();
      return apiPut<SettingsUpdateOut>('/settings', payload);
    },
    onSuccess: (updated) => {
      queryClient.setQueryData(settingsQueryKey, updated);
    },
  });
}

/** Soft-delete an attachment (uploader or project admin+, enforced server-side). */
export function useDeleteAttachment(taskId: number, projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (attachmentId: number) => {
      await primeCsrf();
      await apiDelete<void>('/attachments/' + attachmentId);
    },
    onSuccess: () => invalidateAttachmentQueries(queryClient, taskId, projectId),
  });
}
