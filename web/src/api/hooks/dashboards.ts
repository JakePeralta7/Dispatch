/** Dashboards: saved reports, widgets, aggregate data and CSV export. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { apiDelete, apiGet, apiPatch, apiPost, apiPut } from '../client';
import {
  dashboardDataQueryKey,
  dashboardQueryKey,
  dashboardsPrefixQueryKey,
  dashboardsQueryKey,
  projectDashboardQueryKey,
} from '../queryKeys';
import type {
  DashboardCreatePayload,
  DashboardDataRead,
  DashboardDetailRead,
  DashboardPatchPayload,
  DashboardRead,
  DashboardWidgetCreatePayload,
  DashboardWidgetPatchPayload,
  DashboardWidgetRead,
  Items,
} from '../types';
import { primeCsrf } from './common';

/** Dashboards of one workspace the caller can read (GET .../dashboards). */
export function useDashboards(workspaceId: number | null) {
  return useQuery({
    queryKey: dashboardsQueryKey(workspaceId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<DashboardRead>>(`/workspaces/${workspaceId}/dashboards`, { signal }),
    enabled: workspaceId !== null,
  });
}

/** One dashboard with its ordered widgets (GET /dashboards/{id}). */
export function useDashboard(dashboardId: number | null) {
  return useQuery({
    queryKey: dashboardQueryKey(dashboardId ?? -1),
    queryFn: ({ signal }) => apiGet<DashboardDetailRead>(`/dashboards/${dashboardId}`, { signal }),
    enabled: dashboardId !== null,
  });
}

/** Every widget evaluated in one resolved scope (GET /dashboards/{id}/data). */
export function useDashboardData(dashboardId: number | null) {
  return useQuery({
    queryKey: dashboardDataQueryKey(dashboardId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<DashboardDataRead>(`/dashboards/${dashboardId}/data`, { signal }),
    enabled: dashboardId !== null,
  });
}

/** The built-in project report (GET /projects/{id}/dashboard). */
export function useProjectDashboard(projectId: number | null) {
  return useQuery({
    queryKey: projectDashboardQueryKey(projectId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<DashboardDataRead>(`/projects/${projectId}/dashboard`, { signal }),
    enabled: projectId !== null,
  });
}

function useInvalidateDashboard(dashboardId?: number) {
  const queryClient = useQueryClient();
  return () => {
    void queryClient.invalidateQueries({ queryKey: dashboardsPrefixQueryKey });
    if (dashboardId !== undefined) {
      void queryClient.invalidateQueries({ queryKey: dashboardQueryKey(dashboardId) });
      void queryClient.invalidateQueries({ queryKey: dashboardDataQueryKey(dashboardId) });
    }
  };
}

/** Save a dashboard (POST /workspaces/{id}/dashboards). */
export function useCreateDashboard(workspaceId: number) {
  const invalidate = useInvalidateDashboard();
  return useMutation({
    mutationFn: async (payload: DashboardCreatePayload) => {
      await primeCsrf();
      return apiPost<DashboardDetailRead>(`/workspaces/${workspaceId}/dashboards`, payload);
    },
    onSuccess: invalidate,
  });
}

/** Patch a dashboard; a stale version is a 409 (PATCH /dashboards/{id}). */
export function useUpdateDashboard(dashboardId: number) {
  const invalidate = useInvalidateDashboard(dashboardId);
  return useMutation({
    mutationFn: async (payload: DashboardPatchPayload) => {
      await primeCsrf();
      return apiPatch<DashboardDetailRead>(`/dashboards/${dashboardId}`, payload);
    },
    onSuccess: invalidate,
  });
}

/** Delete a dashboard (DELETE /dashboards/{id}). */
export function useDeleteDashboard() {
  const invalidate = useInvalidateDashboard();
  return useMutation({
    mutationFn: async (dashboardId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/dashboards/${dashboardId}`);
    },
    onSuccess: invalidate,
  });
}

/** Make a dashboard the caller's workspace default (PUT .../default). */
export function useSetDefaultDashboard() {
  const invalidate = useInvalidateDashboard();
  return useMutation({
    mutationFn: async (dashboardId: number) => {
      await primeCsrf();
      return apiPut<DashboardRead>(`/dashboards/${dashboardId}/default`);
    },
    onSuccess: invalidate,
  });
}

/** Clear the caller's default when it points here (DELETE .../default). */
export function useClearDefaultDashboard() {
  const invalidate = useInvalidateDashboard();
  return useMutation({
    mutationFn: async (dashboardId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/dashboards/${dashboardId}/default`);
    },
    onSuccess: invalidate,
  });
}

/** Add a widget (POST /dashboards/{id}/widgets). */
export function useCreateDashboardWidget(dashboardId: number) {
  const invalidate = useInvalidateDashboard(dashboardId);
  return useMutation({
    mutationFn: async (payload: DashboardWidgetCreatePayload) => {
      await primeCsrf();
      return apiPost<DashboardWidgetRead>(`/dashboards/${dashboardId}/widgets`, payload);
    },
    onSuccess: invalidate,
  });
}

/** Patch a widget; a stale version is a 409 (PATCH .../widgets/{widget_id}). */
export function useUpdateDashboardWidget(dashboardId: number) {
  const invalidate = useInvalidateDashboard(dashboardId);
  return useMutation({
    mutationFn: async ({
      widgetId,
      payload,
    }: {
      widgetId: number;
      payload: DashboardWidgetPatchPayload;
    }) => {
      await primeCsrf();
      return apiPatch<DashboardWidgetRead>(
        `/dashboards/${dashboardId}/widgets/${widgetId}`,
        payload,
      );
    },
    onSuccess: invalidate,
  });
}

/** Delete a widget (DELETE .../widgets/{widget_id}). */
export function useDeleteDashboardWidget(dashboardId: number) {
  const invalidate = useInvalidateDashboard(dashboardId);
  return useMutation({
    mutationFn: async (widgetId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/dashboards/${dashboardId}/widgets/${widgetId}`);
    },
    onSuccess: invalidate,
  });
}
