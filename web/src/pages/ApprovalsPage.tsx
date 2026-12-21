/**
 * Approvals (EAB-103): pending sign-offs across visible projects.
 *
 * One list serves the workspace, project and My Approvals views through the
 * same filters the API exposes. The dashboard widget (EAB-96) can reuse
 * useApprovals with a limit later; this page is the full surface today.
 */

import { Badge, Button, EmptyState, ErrorState, PageLayout, SelectField, Skeleton } from '@ui';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { type ApprovalListState, useApprovals, useMyProjects, useWorkspaces } from '../api/hooks';
import { DueDateLabel } from '../components/board/taskBits';

const STATE_OPTIONS: { value: ApprovalListState; label: string }[] = [
  { value: 'pending', label: 'Pending' },
  { value: 'approved', label: 'Approved' },
  { value: 'changes_requested', label: 'Changes requested' },
  { value: 'rejected', label: 'Rejected' },
  { value: 'cancelled', label: 'Cancelled' },
  { value: 'all', label: 'All states' },
];

const STATE_VARIANTS: Record<string, 'neutral' | 'warning' | 'info' | 'danger' | 'success'> = {
  pending: 'warning',
  approved: 'success',
  changes_requested: 'warning',
  rejected: 'danger',
  cancelled: 'neutral',
};

export function ApprovalsPage() {
  const [state, setState] = useState<ApprovalListState>('pending');
  const [mineOnly, setMineOnly] = useState(false);
  const [projectId, setProjectId] = useState<number | null>(null);
  const [workspaceId, setWorkspaceId] = useState<number | null>(null);
  const projects = useMyProjects();
  const workspaces = useWorkspaces();
  const approvals = useApprovals({
    state,
    approverId: mineOnly ? 'me' : undefined,
    projectId: projectId ?? undefined,
    workspaceId: workspaceId ?? undefined,
    limit: 100,
  });
  const items = approvals.data?.items ?? [];

  return (
    <PageLayout title="Approvals" subtitle="Sign-off requests across the projects you can see">
      <div className="space-y-4">
        <div className="flex flex-wrap items-end gap-2">
          <div className="w-full sm:w-44">
            <SelectField
              id="approvals-state"
              label="State"
              value={state}
              onChange={(value) => setState(value as ApprovalListState)}
              options={STATE_OPTIONS}
            />
          </div>
          <div className="w-full sm:w-52">
            <SelectField
              id="approvals-workspace"
              label="Workspace"
              value={workspaceId === null ? '' : String(workspaceId)}
              onChange={(value) => setWorkspaceId(value === '' ? null : Number(value))}
              options={[
                { value: '', label: 'All workspaces' },
                ...(workspaces.data?.items ?? []).map((workspace) => ({
                  value: String(workspace.id),
                  label: workspace.name,
                })),
              ]}
            />
          </div>
          <div className="w-full sm:w-56">
            <SelectField
              id="approvals-project"
              label="Project"
              value={projectId === null ? '' : String(projectId)}
              onChange={(value) => setProjectId(value === '' ? null : Number(value))}
              options={[
                { value: '', label: 'All projects' },
                ...(projects.data?.items ?? []).map((project) => ({
                  value: String(project.id),
                  label: project.name,
                })),
              ]}
            />
          </div>
          <Button
            type="button"
            size="sm"
            variant={mineOnly ? 'primary' : 'outline'}
            aria-pressed={mineOnly}
            onClick={() => setMineOnly((current) => !current)}
          >
            My approvals
          </Button>
        </div>

        {approvals.isLoading ? (
          <Skeleton lines={4} />
        ) : approvals.isError ? (
          <ErrorState
            error={approvals.error}
            title="Unable to load approvals"
            onRetry={() => void approvals.refetch()}
          />
        ) : items.length === 0 ? (
          <EmptyState
            title={mineOnly ? 'Nothing waiting on you' : 'No approvals'}
            description={
              state === 'pending'
                ? 'Approval requests needing a decision will appear here.'
                : 'No approval requests match this filter.'
            }
          />
        ) : (
          <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
            {items.map((item) => (
              <li key={item.task_id + ':' + item.round} className="px-4 py-3">
                <div className="flex flex-wrap items-center gap-2">
                  <Link
                    to={'/projects/' + item.project_id + '?task=' + item.task_id}
                    className="font-medium text-fg hover:underline"
                  >
                    {item.task_key} · {item.task_title}
                  </Link>
                  <Badge variant={STATE_VARIANTS[item.state] ?? 'neutral'}>
                    {item.state.replaceAll('_', ' ')}
                  </Badge>
                  <span className="text-small text-fg-muted">
                    {item.project_name} ({item.project_key})
                  </span>
                  <span className="ms-auto text-small">
                    <DueDateLabel dueDate={item.due_date} />
                  </span>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-small text-fg-muted">
                  <span>
                    Requested by {item.requested_by?.display_name ?? 'a removed user'} on{' '}
                    {new Date(item.requested_at).toLocaleString()}
                  </span>
                  {(item.approvers ?? []).map((entry) => (
                    <Badge
                      key={entry.user.id}
                      variant={
                        entry.decision === 'approved'
                          ? 'success'
                          : entry.decision === 'pending'
                            ? 'neutral'
                            : 'danger'
                      }
                    >
                      {entry.user.display_name}: {entry.decision.replaceAll('_', ' ')}
                    </Badge>
                  ))}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
    </PageLayout>
  );
}
