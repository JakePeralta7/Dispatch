/** Approvals page (EAB-103): list rendering and empty state. */

import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../api/hooks';
import { ApprovalsPage } from './ApprovalsPage';

const useApprovals = vi.fn();
const useMyProjects = vi.fn();
const useWorkspaces = vi.fn();

vi.mock('../api/hooks', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../api/hooks')>();
  return {
    ...actual,
    useApprovals: (...args: unknown[]) => useApprovals(...args),
    useMyProjects: (...args: unknown[]) => useMyProjects(...args),
    useWorkspaces: (...args: unknown[]) => useWorkspaces(...args),
  };
});

function renderPage() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <ApprovalsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('ApprovalsPage', () => {
  beforeEach(() => {
    useMyProjects.mockReturnValue({ data: { items: [] } });
    useWorkspaces.mockReturnValue({ data: { items: [] } });
  });

  it('lists pending approvals with project and approver context', () => {
    useApprovals.mockReturnValue({
      data: {
        items: [
          {
            task_id: 42,
            task_key: 'DSP-42',
            task_title: 'Ship approvals',
            project_id: 1,
            project_name: 'Dispatch',
            project_key: 'DSP',
            workspace_id: 1,
            state: 'pending',
            policy: 'any',
            round: 1,
            requested_by: { id: 1, username: 'owner', display_name: 'Owner One' },
            requested_at: '2026-01-01T00:00:00Z',
            decided_at: null,
            due_date: null,
            priority: 'none',
            approvers: [
              {
                user: { id: 7, username: 'approver', display_name: 'Alice Approver' },
                decision: 'pending',
                decided_at: null,
                decision_note: null,
              },
            ],
            my_decision: 'pending',
            version: 3,
          },
        ],
      },
      isLoading: false,
      isError: false,
    });
    renderPage();
    expect(screen.getByRole('link', { name: /DSP-42/ })).toHaveAttribute(
      'href',
      '/projects/1?task=42',
    );
    expect(screen.getByText('Dispatch (DSP)')).toBeInTheDocument();
    expect(screen.getByText('Alice Approver: pending')).toBeInTheDocument();
  });

  it('shows the empty state when nothing matches', () => {
    useApprovals.mockReturnValue({ data: { items: [] }, isLoading: false, isError: false });
    renderPage();
    expect(screen.getByText('No approvals')).toBeInTheDocument();
  });
});
