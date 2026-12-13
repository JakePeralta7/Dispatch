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
  useMutation,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query';
import { applyMovePayloadToColumns } from '../features/board/board';
import { ApiError, apiGet, apiPatch, apiPost, CSRF_COOKIE } from './client';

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

export const myProjectsQueryKey = ['my-projects'] as const;
export const projectQueryKey = (projectId: number) => ['project', projectId] as const;
export const projectBoardsQueryKey = (projectId: number) => ['project-boards', projectId] as const;
export const boardColumnsQueryKey = (projectId: number, boardId?: number | null) =>
  boardId == null
    ? (['board-columns', projectId] as const)
    : (['board-columns', projectId, boardId] as const);
export const projectTasksQueryKey = (projectId: number) => ['project-tasks', projectId] as const;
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

/** Top-level project tasks for the list view (server order, capped page). */
export function useProjectTasks(projectId: number | null) {
  return useQuery({
    queryKey: projectTasksQueryKey(projectId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<TaskRead>>(`/projects/${projectId}/tasks?parent_task_id=none&limit=500`, {
        signal,
      }),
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
