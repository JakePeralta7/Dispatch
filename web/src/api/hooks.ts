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
import { type AttachmentRead, type AttachmentUploader, xhrUploadAttachment } from './upload';

export type { AttachmentRead } from './upload';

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

export interface HealthStatus {
  status: string;
  version: string;
}

/** Liveness probe (GET /api/v1/healthz); has no database dependency. */
export function useHealthQuery() {
  return useQuery({
    queryKey: ['healthz'],
    queryFn: ({ signal }) => apiGet<HealthStatus>('/healthz', { signal }),
  });
}

// --- auth / setup types (mirror app/api/schemas.py exactly) ----------------

/** UserRead from the backend schemas. */
export interface User {
  id: number;
  username: string;
  email: string | null;
  display_name: string;
  is_instance_admin: boolean;
  is_disabled: boolean;
  last_login_at: string | null;
  created_at: string;
  updated_at: string;
}

/** SetupStatusRead from the backend schemas. */
export interface SetupStatus {
  needs_admin: boolean;
  setup_completed: boolean;
}

export interface LoginPayload {
  username: string;
  password: string;
}

export interface BootstrapPayload {
  setup_token: string;
  username: string;
  display_name: string;
  password: string;
  email?: string | null;
}

export interface AdminUserCreatePayload {
  username: string;
  display_name: string;
  password: string;
  email?: string | null;
  is_instance_admin?: boolean;
}

export interface AdminUserPatchPayload {
  display_name?: string;
  email?: string | null;
  is_disabled?: boolean;
  is_instance_admin?: boolean;
}

/** List envelope used by every collection endpoint (Items[T] in schemas.py). */
export interface Items<T> {
  items: T[];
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

/**
 * Issue/refresh the CSRF cookie (GET /auth/csrf). Disabled by default: it is
 * a priming action, not mounted state; mutation hooks prime on demand.
 */
export function useCsrf() {
  return useQuery({
    queryKey: ['csrf'],
    queryFn: ({ signal }) => apiGet<{ csrf_token: string }>('/auth/csrf', { signal }),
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

// --- projects / boards / tasks (mirror app/api/schemas.py exactly) -----------

export interface ProjectRead {
  id: number;
  workspace_id: number;
  name: string;
  slug: string;
  key_prefix: string;
  description: string | null;
  is_archived: boolean;
  created_at: string;
  updated_at: string;
  role: 'owner' | 'admin' | 'member' | 'viewer';
}

export interface BoardRead {
  id: number;
  project_id: number;
  name: string;
  is_default: boolean;
  created_at: string;
  updated_at: string;
}

export interface UserRef {
  id: number;
  username: string;
  display_name: string;
}

export type StatusCategory = 'todo' | 'in_progress' | 'done';

export interface StatusSummary {
  id: number;
  name: string;
  color: string | null;
  position_key: string;
  category: StatusCategory;
  wip_limit: number | null;
  is_default: boolean;
}

export type TaskPriority = 'none' | 'low' | 'medium' | 'high' | 'urgent';

export interface TaskRead {
  id: number;
  key: string;
  task_number: number;
  project_id: number;
  workspace_id: number;
  board_id: number | null;
  parent_task_id: number | null;
  title: string;
  description_json: Record<string, unknown> | null;
  description_text: string;
  priority: TaskPriority;
  status: StatusSummary;
  status_id: number;
  assignee: UserRef | null;
  assignee_id: number | null;
  creator_id: number;
  due_date: string | null;
  start_date: string | null;
  estimate: number | null;
  completed_at: string | null;
  position_key: string;
  version: number;
  custom_fields: Record<string, unknown> | null;
  subtask_total: number;
  subtask_done: number;
  attachment_count: number;
  tag_ids: number[];
  watching: boolean;
  created_at: string;
  updated_at: string;
}

export interface BoardColumn {
  status: StatusSummary;
  wip_limit: number | null;
  task_count: number;
  tasks: TaskRead[];
}

/** BoardColumnsRead from the backend schemas. */
export interface BoardColumns {
  board_id: number;
  project_id: number;
  columns: BoardColumn[];
}

export interface ProjectMemberRead {
  user_id: number;
  username: string;
  display_name: string;
  role: 'owner' | 'admin' | 'member' | 'viewer';
  created_at: string;
}

export interface ActivityRead {
  id: number;
  workspace_id: number | null;
  project_id: number | null;
  task_id: number | null;
  actor_id: number | null;
  actor: UserRef | null;
  verb: string;
  changes: Record<string, unknown> | null;
  created_at: string;
}

export interface TaskCreatePayload {
  title: string;
  status_id?: number;
  board_id?: number;
  parent_task_id?: number;
  description_json?: Record<string, unknown> | null;
  assignee_id?: number;
  priority?: TaskPriority;
}

/** TaskMove from the backend schemas; version is always sent by this UI. */
export interface TaskMovePayload {
  status_id: number;
  before_task_id?: number;
  after_task_id?: number;
  version?: number;
}

export interface TagRead {
  id: number;
  workspace_id: number;
  name: string;
  color: string | null;
  created_at: string;
  updated_at: string;
}

export type RelationDirection = 'blocks' | 'blocked_by' | 'related';

export interface RelationRead {
  id: number;
  direction: RelationDirection;
  other_task_id: number;
  other_key: string;
  other_title: string;
}

/** TaskDetailRead from the backend schemas: TaskRead plus detail sections. */
export interface TaskDetailRead extends TaskRead {
  subtasks: TaskRead[];
  watcher_ids: number[];
  watchers: UserRef[];
  tags: TagRead[];
  relations: RelationRead[];
}

/** CommentRead from the backend schemas (Task 10 backend addition). */
export interface CommentRead {
  id: number;
  task_id: number;
  author_id: number;
  author: UserRef;
  body_json: Record<string, unknown> | null;
  body_text: string;
  edited_at: string | null;
  created_at: string;
  updated_at: string;
}

/** TaskPatch from the backend schemas; version is always sent by this UI. */
export interface TaskPatchPayload {
  title?: string;
  description_json?: Record<string, unknown> | null;
  priority?: TaskPriority;
  assignee_id?: number | null;
  due_date?: string | null;
  start_date?: string | null;
  estimate?: number | null;
  status_id?: number;
  version?: number;
}

export interface TagCreatePayload {
  name: string;
  color?: string | null;
}

export interface RelationCreatePayload {
  related_task_id: number;
  relation: 'blocks' | 'related';
}

/** TaskKeyRead: lite by-key summary (relations add-by-key lookup). */
export interface TaskKeyRead {
  id: number;
  key: string;
  title: string;
  status_id: number;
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
  void queryClient.invalidateQueries({ queryKey: ['board-columns', projectId] });
  void queryClient.invalidateQueries({ queryKey: ['project-tasks', projectId] });
  void queryClient.invalidateQueries({ queryKey: ['my-tasks', projectId] });
}

/** Every project the caller can see, across workspaces (GET /projects). */
export function useMyProjects(enabled = true) {
  return useQuery({
    queryKey: myProjectsQueryKey,
    queryFn: ({ signal }) => apiGet<Items<ProjectRead>>('/projects', { signal }),
    enabled,
  });
}

/** WorkspaceRead from the backend schemas. */
export interface WorkspaceRead {
  id: number;
  name: string;
  slug: string;
  description: string | null;
  created_at: string;
  updated_at: string;
  role: 'owner' | 'admin' | 'member' | 'viewer';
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
    mutationFn: async (payload: { name: string }) => {
      await primeCsrf();
      return apiPost<WorkspaceRead>('/workspaces', payload);
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: workspacesQueryKey });
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
    },
  });
}

/** ProjectCreate payload (mirrors app/api/schemas.py; slug may be omitted). */
export interface ProjectCreatePayload {
  name: string;
  key_prefix: string;
  slug?: string;
  description?: string | null;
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
      await queryClient.cancelQueries({ queryKey: key });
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

// --- task detail / comments (Task 10; mirror app/api/schemas.py exactly) ----

export const taskDetailQueryKey = (taskId: number) => ['task-detail', taskId] as const;
export const taskCommentsQueryKey = (taskId: number) => ['task-comments', taskId] as const;
export const taskActivityQueryKey = (taskId: number) => ['task-activity', taskId] as const;
export const taskAttachmentsQueryKey = (taskId: number) => ['task-attachments', taskId] as const;
export const workspaceTagsQueryKey = (workspaceId: number) =>
  ['workspace-tags', workspaceId] as const;

/** Prefix-invalidating every open task detail (parent rollups included). */
function invalidateTaskDetails(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: ['task-detail'] });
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
// Mirror app/api/schemas.py exactly. The board/list TaskRead gains
// `tag_ids` server-side (Task 12), so the shared filter bar can apply tag
// criteria client-side over the columns payload as well as server-side.

export interface SearchResultRead {
  task_id: number;
  key: string;
  title: string;
  status: StatusSummary;
  project_id: number;
  project_name: string;
  project_key: string;
  matched_in: 'key' | 'title' | 'description' | 'comment';
}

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

export interface SavedFilterRead {
  id: number;
  name: string;
  project_id: number | null;
  criteria: Record<string, unknown>;
  created_at: string;
  updated_at: string;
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
    mutationFn: async (payload: {
      name: string;
      project_id?: number | null;
      criteria: Record<string, unknown>;
    }) => {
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

export interface InboxEntryRead {
  id: number;
  workspace_id: number | null;
  project_id: number;
  project_name: string;
  project_key: string;
  task_id: number;
  task_key: string;
  task_title: string;
  actor_id: number | null;
  actor: UserRef | null;
  verb: string;
  changes: Record<string, unknown> | null;
  is_read: boolean;
  created_at: string;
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
      return apiPost<{ marked: number }>('/inbox/read', { activity_ids: activityIds });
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
      return apiPost<{ marked: number }>('/inbox/read-all');
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: inboxQueryKey });
    },
  });
}

export interface ApiTokenRead {
  id: number;
  name: string;
  scopes: string[];
  created_at: string;
  updated_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
}

export interface ApiTokenCreatedRead extends ApiTokenRead {
  /** Plaintext, present only in the single creation response. */
  token: string;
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
    mutationFn: async (payload: { name: string; scopes?: string[] }) => {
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
