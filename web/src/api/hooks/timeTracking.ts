/** Time tracking: entries, timers, task totals and weekly timesheets. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost } from '../client';
import {
  dashboardDataPrefixQueryKey,
  dashboardsPrefixQueryKey,
  projectDashboardPrefixQueryKey,
  projectTasksPrefixQueryKey,
  runningTimerQueryKey,
  taskDetailPrefixQueryKey,
  taskTimeEntriesQueryKey,
  taskTimePrefixQueryKey,
  taskTimeSummaryQueryKey,
  timeEntriesPrefixQueryKey,
  timesheetDetailPrefixQueryKey,
  timesheetQueryKey,
  timesheetsPrefixQueryKey,
  timesheetsQueryKey,
} from '../queryKeys';
import type {
  Items,
  RunningTimerRead,
  TaskTimeSummaryRead,
  TimeEntryCreatePayload,
  TimeEntryPatchPayload,
  TimeEntryRead,
  TimerStartPayload,
  TimerStopPayload,
  TimesheetRead,
  TimesheetReviewPayload,
  TimesheetSummaryRead,
} from '../types';
import { primeCsrf } from './common';

function useInvalidateTime() {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: timeEntriesPrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: taskTimePrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: runningTimerQueryKey });
    void queryClient.invalidateQueries({ queryKey: timesheetsPrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: timesheetDetailPrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: taskDetailPrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: projectTasksPrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: dashboardDataPrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: projectDashboardPrefixQueryKey });
    void queryClient.invalidateQueries({ queryKey: dashboardsPrefixQueryKey });
  };
}

/** Readable time entries for one task. */
export function useTaskTimeEntries(taskId: number | null, limit = 101) {
  return useQuery({
    queryKey: taskTimeEntriesQueryKey(taskId ?? -1, limit),
    queryFn: ({ signal }) =>
      apiGet<Items<TimeEntryRead>>(
        '/tasks/' + String(taskId) + '/time-entries?limit=' + String(limit),
        { signal },
      ),
    enabled: taskId !== null,
  });
}

/** Task tracked total vs estimate (viewer+ aggregate). */
export function useTaskTimeSummary(taskId: number | null) {
  return useQuery({
    queryKey: taskTimeSummaryQueryKey(taskId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<TaskTimeSummaryRead>('/tasks/' + String(taskId) + '/time-summary', { signal }),
    enabled: taskId !== null,
  });
}

/** The caller's active timer, if any. */
export function useRunningTimer(enabled = true) {
  return useQuery({
    queryKey: runningTimerQueryKey,
    queryFn: ({ signal }) => apiGet<RunningTimerRead>('/timer', { signal }),
    enabled,
  });
}

/** Log a manual entry on a task. */
export function useCreateTimeEntry(taskId: number) {
  const invalidate = useInvalidateTime();
  return useMutation({
    mutationFn: async (payload: TimeEntryCreatePayload) => {
      await primeCsrf();
      return apiPost<TimeEntryRead>('/tasks/' + String(taskId) + '/time-entries', payload);
    },
    onSuccess: invalidate,
  });
}

/** Start the caller's timer on a task. */
export function useStartTimer(taskId: number) {
  const invalidate = useInvalidateTime();
  return useMutation({
    mutationFn: async (payload: TimerStartPayload) => {
      await primeCsrf();
      return apiPost<TimeEntryRead>('/tasks/' + String(taskId) + '/timer/start', payload);
    },
    onSuccess: invalidate,
  });
}

/** Stop the caller's active timer. */
export function useStopTimer() {
  const invalidate = useInvalidateTime();
  return useMutation({
    mutationFn: async (payload: TimerStopPayload = {}) => {
      await primeCsrf();
      return apiPost<TimeEntryRead>('/timer/stop', payload);
    },
    onSuccess: invalidate,
  });
}

/** Stop a specific running entry (owner or project admin+). */
export function useStopTimeEntry() {
  const invalidate = useInvalidateTime();
  return useMutation({
    mutationFn: async ({
      entryId,
      payload = {},
    }: {
      entryId: number;
      payload?: TimerStopPayload;
    }) => {
      await primeCsrf();
      return apiPost<TimeEntryRead>('/time-entries/' + String(entryId) + '/stop', payload);
    },
    onSuccess: invalidate,
  });
}

/** Patch a time entry (version required; stale is 409). */
export function useUpdateTimeEntry() {
  const invalidate = useInvalidateTime();
  return useMutation({
    mutationFn: async ({
      entryId,
      payload,
    }: {
      entryId: number;
      payload: TimeEntryPatchPayload;
    }) => {
      await primeCsrf();
      return apiPatch<TimeEntryRead>('/time-entries/' + String(entryId), payload);
    },
    onSuccess: invalidate,
  });
}

/** Delete a time entry, optionally version-guarded. */
export function useDeleteTimeEntry() {
  const invalidate = useInvalidateTime();
  return useMutation({
    mutationFn: async ({ entryId, version }: { entryId: number; version?: number }) => {
      await primeCsrf();
      const suffix = version === undefined ? '' : '?version=' + String(version);
      await apiDelete<void>('/time-entries/' + String(entryId) + suffix);
    },
    onSuccess: invalidate,
  });
}

export interface TimesheetFilters {
  userId?: number;
  status?: string;
  fromWeek?: string;
  toWeek?: string;
}

export function timesheetFilterString(filters: TimesheetFilters): string {
  const params = new URLSearchParams();
  if (filters.userId !== undefined) params.set('user_id', String(filters.userId));
  if (filters.status) params.set('status', filters.status);
  if (filters.fromWeek) params.set('from_week', filters.fromWeek);
  if (filters.toWeek) params.set('to_week', filters.toWeek);
  return params.toString();
}

/** Persisted weekly timesheets of a workspace (admin+ all, members own). */
export function useTimesheets(
  workspaceId: number | null,
  filters: TimesheetFilters = {},
  page = 1,
  pageSize = 50,
) {
  const params = new URLSearchParams(timesheetFilterString(filters));
  params.set('limit', String(pageSize + 1));
  params.set('offset', String(Math.max(0, page - 1) * pageSize));
  const query = params.toString();
  return useQuery({
    queryKey: timesheetsQueryKey(workspaceId ?? -1, query),
    queryFn: ({ signal }) =>
      apiGet<Items<TimesheetSummaryRead>>(
        '/workspaces/' + String(workspaceId) + '/timesheets?' + query,
        { signal },
      ),
    enabled: workspaceId !== null,
  });
}

/** One user's weekly timesheet with entries and permission flags. */
export function useTimesheet(
  workspaceId: number | null,
  userId: number | null,
  weekStart: string | null,
) {
  return useQuery({
    queryKey: timesheetQueryKey(workspaceId ?? -1, userId ?? -1, weekStart ?? ''),
    queryFn: ({ signal }) =>
      apiGet<TimesheetRead>(
        '/workspaces/' +
          String(workspaceId) +
          '/timesheets/' +
          String(userId) +
          '/' +
          String(weekStart),
        { signal },
      ),
    enabled: workspaceId !== null && userId !== null && weekStart !== null,
  });
}

/** Submit the caller's weekly timesheet (locks the week). */
export function useSubmitTimesheet(workspaceId: number, userId: number, weekStart: string) {
  const invalidate = useInvalidateTime();
  return useMutation({
    mutationFn: async (version?: number) => {
      await primeCsrf();
      const body = version === undefined ? {} : { version };
      return apiPost<TimesheetRead>(
        '/workspaces/' +
          String(workspaceId) +
          '/timesheets/' +
          String(userId) +
          '/' +
          weekStart +
          '/submit',
        body,
      );
    },
    onSuccess: invalidate,
  });
}

/** Withdraw a submitted timesheet back to draft. */
export function useWithdrawTimesheet(workspaceId: number, userId: number, weekStart: string) {
  const invalidate = useInvalidateTime();
  return useMutation({
    mutationFn: async (version: number) => {
      await primeCsrf();
      return apiPost<TimesheetRead>(
        '/workspaces/' +
          String(workspaceId) +
          '/timesheets/' +
          String(userId) +
          '/' +
          weekStart +
          '/withdraw',
        { version },
      );
    },
    onSuccess: invalidate,
  });
}

/** Approve a submitted timesheet (workspace admin+, never own). */
export function useApproveTimesheet(workspaceId: number, userId: number, weekStart: string) {
  const invalidate = useInvalidateTime();
  return useMutation({
    mutationFn: async (payload: TimesheetReviewPayload) => {
      await primeCsrf();
      return apiPost<TimesheetRead>(
        '/workspaces/' +
          String(workspaceId) +
          '/timesheets/' +
          String(userId) +
          '/' +
          weekStart +
          '/approve',
        payload,
      );
    },
    onSuccess: invalidate,
  });
}

/** Reject a submitted timesheet (workspace admin+, never own). */
export function useRejectTimesheet(workspaceId: number, userId: number, weekStart: string) {
  const invalidate = useInvalidateTime();
  return useMutation({
    mutationFn: async (payload: TimesheetReviewPayload) => {
      await primeCsrf();
      return apiPost<TimesheetRead>(
        '/workspaces/' +
          String(workspaceId) +
          '/timesheets/' +
          String(userId) +
          '/' +
          weekStart +
          '/reject',
        payload,
      );
    },
    onSuccess: invalidate,
  });
}
