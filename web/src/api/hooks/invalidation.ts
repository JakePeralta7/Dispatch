/**
 * Cross-resource cache invalidation shared by the hook modules. Keeping
 * these here (instead of in one resource module) lets every resource
 * invalidate board/list/detail data without importing a sibling hub.
 */
import type { QueryClient } from '@tanstack/react-query';
import {
  boardColumnsQueryKey,
  myTasksQueryKey,
  projectTasksQueryKey,
  taskDetailPrefixQueryKey,
} from '../queryKeys';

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

/** Prefix-invalidating every open task detail (parent rollups included). */
export function invalidateTaskDetails(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ queryKey: taskDetailPrefixQueryKey });
}
