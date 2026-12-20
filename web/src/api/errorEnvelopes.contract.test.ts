import { parseApiErrorBody } from '@jakeperalta7/ui-components/lib/http';
import {
  errorEnvelopeStatuses,
  errorEnvelopes,
} from '@jakeperalta7/ui-components/test/errorEnvelopes';
import { describe, expect, it } from 'vitest';

/**
 * The six-status error-envelope contract runs over the shared fixture from
 * ui-components (EAB-53), so every host asserts the same canonical table
 * instead of keeping its own JSON copy. Values are illustrative: this checks
 * parser passthrough and canonical-only shape, not Dispatch's exact wire copy.
 */
describe('canonical error envelope contract (shared fixture)', () => {
  it.each(errorEnvelopeStatuses)('parses the %s envelope', (statusKey) => {
    const envelope = errorEnvelopes[statusKey];
    const status = Number(statusKey);
    const error = parseApiErrorBody(envelope, { status });

    expect(error.status).toBe(status);
    expect(error.status).toBe(envelope.status);
    expect(error.title).toBe(envelope.title);
    expect(error.detail).toBe(envelope.detail);
    expect(error.requestId).toBe(envelope.request_id);
    expect(error.code).toBe(envelope.code);

    // Canonical-only: the shared table has no legacy aliases.
    expect(envelope).not.toHaveProperty('message');
    expect(envelope).not.toHaveProperty('fields');

    for (const expected of envelope.errors ?? []) {
      expect(error.errors).toContainEqual(expected);
    }
    if (statusKey === '422') {
      // 422 carries the canonical errors array (and no fields map); the
      // parser's fields view is derived from it.
      expect(envelope.errors?.length).toBeGreaterThan(0);
      expect(error.fields).toEqual({ name: ['Name is required'] });
    } else {
      expect(error.errors).toEqual([]);
      expect(error.fields).toEqual({});
    }
  });
});
