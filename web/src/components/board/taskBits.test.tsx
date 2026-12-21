import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { TaskRead } from '../../api/hooks';
import { BlockedBadge, MilestoneBadge } from './taskBits';

function makeTask(overrides: Partial<TaskRead> = {}): TaskRead {
  return {
    is_milestone: false,
    is_blocked: false,
    blocked_by_count: 0,
    blocks_count: 0,
    ...overrides,
  } as TaskRead;
}

describe('dependency badges', () => {
  it('renders a milestone badge only for milestones', () => {
    const { rerender } = render(<MilestoneBadge task={makeTask()} />);
    expect(screen.queryByText('Milestone')).toBeNull();
    rerender(<MilestoneBadge task={makeTask({ is_milestone: true })} />);
    expect(screen.getByText('Milestone')).toBeInTheDocument();
  });

  it('renders a blocked badge with the blocker count only when blocked', () => {
    const { rerender } = render(<BlockedBadge task={makeTask()} />);
    expect(screen.queryByText('Blocked')).toBeNull();
    rerender(<BlockedBadge task={makeTask({ is_blocked: true, blocked_by_count: 2 })} />);
    expect(screen.getByText('Blocked')).toBeInTheDocument();
    expect(screen.getByTitle('2 blocking dependencies')).toBeInTheDocument();
  });
});
