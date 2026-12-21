import { ApiError } from '@jakeperalta7/ui-components/lib/http';
import { shouldRetryQuery } from '@jakeperalta7/ui-components/lib/query-client';
import { describe, expect, it } from 'vitest';
import { csrfQueryKey } from '../queryKeys';
import { createQueryClient } from './common';

describe('createQueryClient', () => {
  it('uses the shared fleet defaults with no Dispatch override', () => {
    const defaults = createQueryClient().getDefaultOptions();

    expect(defaults.queries?.staleTime).toBe(30_000);
    expect(defaults.queries?.refetchOnWindowFocus).toBe(false);
    expect(defaults.queries?.retry).toBe(shouldRetryQuery);
    expect(defaults.mutations?.retry).toBe(false);
    // Dispatch override: requests run offline so the SW cache and the
    // offline queue (not TanStack's pause) decide what happens.
    expect(defaults.queries?.networkMode).toBe('always');
    expect(defaults.mutations?.networkMode).toBe('always');
  });

  it('keeps a per-query gcTime override working (the CSRF query escape hatch)', async () => {
    const client = createQueryClient();

    await client.fetchQuery({ queryKey: csrfQueryKey, queryFn: async () => 'ok', gcTime: 0 });

    expect(client.getQueryCache().find({ queryKey: csrfQueryKey })?.gcTime).toBe(0);
  });
});

describe('shouldRetryQuery', () => {
  it('does not retry 4xx client errors', () => {
    const unauthorized = new ApiError({ status: 401, code: 'unauthorized', message: 'no' });
    const validation = new ApiError({ status: 422, code: 'validation_error', message: 'bad' });

    expect(shouldRetryQuery(0, unauthorized)).toBe(false);
    expect(shouldRetryQuery(0, validation)).toBe(false);
  });

  it('retries 5xx and network failures at most twice', () => {
    const server = new ApiError({ status: 500, code: 'server_error', message: 'boom' });
    const network = new ApiError({ status: 0, code: 'network_error', message: 'offline' });

    expect(shouldRetryQuery(0, server)).toBe(true);
    expect(shouldRetryQuery(1, server)).toBe(true);
    expect(shouldRetryQuery(2, server)).toBe(false);
    expect(shouldRetryQuery(0, network)).toBe(true);
  });
});
