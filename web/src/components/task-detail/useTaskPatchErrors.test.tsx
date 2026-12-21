import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../api/client';
import type { TaskPatchPayload } from '../../api/hooks';
import { useTaskPatchErrors } from './useTaskPatchErrors';

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

function blockedWarning(): ApiError {
  return new ApiError({
    status: 409,
    code: 'task_blocked_warning',
    message: 'This task is blocked by unfinished dependencies.',
  });
}

function Harness({
  patch,
}: {
  patch: (taskId: number, payload: TaskPatchPayload) => Promise<unknown>;
}) {
  const errors = useTaskPatchErrors({
    patch,
    version: (partial) => (typeof partial.version === 'number' ? partial.version : 7),
  });
  return (
    <div>
      <button
        type="button"
        onClick={() => errors.handleError(blockedWarning(), 'fallback', { status_id: 20 }, 1)}
      >
        trigger
      </button>
      <span data-testid="retrying">{String(errors.retrying)}</span>
      {errors.blockedDialog}
    </div>
  );
}

describe('useTaskPatchErrors', () => {
  it('resets the retry state after a successful acknowledgement', async () => {
    const patch = vi.fn().mockResolvedValue({ id: 1 });
    render(<Harness patch={patch} />);

    fireEvent.click(screen.getByText('trigger'));
    fireEvent.click(await screen.findByRole('button', { name: 'Start anyway' }));

    await waitFor(() => expect(screen.getByTestId('retrying')).toHaveTextContent('false'));
    expect(patch).toHaveBeenCalledWith(
      1,
      expect.objectContaining({ acknowledge_blockers: true, version: 7 }),
    );

    // A second blocked start must not inherit a stuck `retrying` flag.
    fireEvent.click(screen.getByText('trigger'));
    const retry = await screen.findByRole('button', { name: 'Start anyway' });
    expect(retry).not.toBeDisabled();
    expect(screen.getByRole('button', { name: 'Cancel' })).not.toBeDisabled();
  });

  it('returns to an idle dialog when the acknowledgement fails', async () => {
    const patch = vi.fn().mockRejectedValue(new Error('network down'));
    render(<Harness patch={patch} />);

    fireEvent.click(screen.getByText('trigger'));
    fireEvent.click(await screen.findByRole('button', { name: 'Start anyway' }));

    await waitFor(() => expect(screen.getByTestId('retrying')).toHaveTextContent('false'));
    expect(screen.queryByRole('button', { name: 'Start anyway' })).toBeNull();
  });
});
