/**
 * TanStack Query scaffolding: the shared QueryClient defaults plus the first
 * domain hook. Later tasks add their hooks here (or in feature modules)
 * following the same pattern: a typed `apiRequest` call behind `useQuery`.
 */

import { QueryClient, useQuery } from '@tanstack/react-query';
import { ApiError, apiGet } from './client';

/**
 * Client-level failures (4xx `ApiError`s) are deterministic — retrying them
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

/** Liveness probe (`GET /api/v1/healthz`); has no database dependency. */
export function useHealthQuery() {
  return useQuery({
    queryKey: ['healthz'],
    queryFn: ({ signal }) => apiGet<HealthStatus>('/healthz', { signal }),
  });
}
