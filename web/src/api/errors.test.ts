import { describe, expect, it } from 'vitest';
import { ApiError } from './client';
import { errorMessage } from './errors';

describe('errorMessage', () => {
  it('prefers the ApiError message', () => {
    expect(
      errorMessage(new ApiError({ status: 409, code: 'conflict', message: 'Taken.' }), 'fb'),
    ).toBe('Taken.');
  });
  it('uses any Error message', () => {
    expect(errorMessage(new Error('boom'), 'fb')).toBe('boom');
  });
  it('falls back for non-errors', () => {
    expect(errorMessage('nope', 'fb')).toBe('fb');
    expect(errorMessage(undefined, 'fb')).toBe('fb');
  });
});
