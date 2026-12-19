import { parseApiErrorBody } from '@jakeperalta7/ui-components/lib/http';
import { describe, expect, it } from 'vitest';
import contract from '../test/error-envelopes.contract.json';

interface ContractEnvelope {
  type: string;
  title: string;
  status: number;
  detail: string;
  instance: string;
  code: string;
  request_id: string;
  errors?: { field: string; code: string; detail: string }[];
}

const table = contract as Record<string, ContractEnvelope>;

describe('canonical error envelope contract', () => {
  it.each(Object.entries(table))('parses the %s envelope', (statusKey, body) => {
    const status = Number(statusKey);
    const error = parseApiErrorBody(body, { status });

    expect(error.status).toBe(status);
    expect(error.status).toBe(body.status);
    expect(error.title).toBe(body.title);
    expect(error.detail).toBe(body.detail);
    expect(error.requestId).toBe(body.request_id);
    for (const expected of body.errors ?? []) {
      expect(error.errors).toContainEqual(expected);
    }
  });
});
