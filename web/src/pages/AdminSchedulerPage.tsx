/**
 * Instance-admin scheduler visibility: loop state, bounded job counts and
 * the newest-first job history with a dead-letter requeue action. The nav
 * entry is hidden for non-admins and the API enforces the same rule.
 */
import { Badge, Button, type Column, DataTable, PageLayout, SelectField, Skeleton } from '@ui';
import { useState } from 'react';
import { Navigate } from 'react-router-dom';
import { toast } from 'sonner';
import { useMe, useRetrySchedulerJob, useSchedulerJobs, useSchedulerStatus } from '../api/hooks';
import type { SchedulerJobRead } from '../api/types';

const STATUSES = ['pending', 'running', 'succeeded', 'failed', 'dead_letter'] as const;
const PAGE_SIZE = 100;

function statusBadge(status: SchedulerJobRead['status']) {
  switch (status) {
    case 'dead_letter':
      return <Badge variant="danger">Dead letter</Badge>;
    case 'failed':
      return <Badge variant="warning">Retrying</Badge>;
    case 'running':
      return <Badge variant="info">Running</Badge>;
    case 'succeeded':
      return <Badge variant="success">Succeeded</Badge>;
    default:
      return <Badge variant="neutral">Pending</Badge>;
  }
}

function when(value: string | null | undefined): string {
  return value ? new Date(value).toLocaleString() : '—';
}

export function AdminSchedulerPage() {
  const me = useMe();
  const isAdmin = me.data?.is_instance_admin === true;
  const [status, setStatus] = useState<string>('');
  const [offset, setOffset] = useState(0);
  const statusQuery = useSchedulerStatus(isAdmin);
  const jobs = useSchedulerJobs({ status: status || undefined, limit: PAGE_SIZE, offset }, isAdmin);
  const retry = useRetrySchedulerJob();

  if (me.isLoading) {
    return (
      <PageLayout title="Scheduler">
        <Skeleton lines={2} />
      </PageLayout>
    );
  }
  if (!isAdmin) {
    return <Navigate to="/" replace />;
  }

  const summary = statusQuery.data;

  const retryJob = (job: SchedulerJobRead) => {
    retry.mutate(job.id, {
      onSuccess: () => toast.success(`Job ${job.id} requeued`),
      onError: (error) =>
        toast.error(error instanceof Error ? error.message : 'Could not requeue the job.'),
    });
  };

  const columns: Column<SchedulerJobRead>[] = [
    { id: 'id', header: 'Id', sortable: true, cell: (job) => job.id },
    { id: 'kind', header: 'Kind', sortable: true, cell: (job) => job.kind },
    { id: 'status', header: 'Status', cell: (job) => statusBadge(job.status) },
    { id: 'run_at', header: 'Run at', cell: (job) => when(job.run_at) },
    {
      id: 'attempts',
      header: 'Attempts',
      cell: (job) => `${job.attempts}/${job.max_attempts}`,
    },
    {
      id: 'last_error',
      header: 'Last error',
      cell: (job) => (
        <span
          className="line-clamp-2 max-w-xs text-small text-fg-muted"
          title={job.last_error ?? ''}
        >
          {job.last_error ?? '—'}
        </span>
      ),
    },
    {
      id: 'actions',
      header: 'Actions',
      cell: (job) =>
        job.status === 'failed' || job.status === 'dead_letter' ? (
          <Button
            type="button"
            size="sm"
            variant="secondary"
            className="touch-target"
            disabled={retry.isPending}
            onClick={() => retryJob(job)}
          >
            Retry
          </Button>
        ) : (
          '—'
        ),
    },
  ];

  return (
    <PageLayout
      title="Scheduler"
      actions={
        <SelectField
          id="scheduler-status-filter"
          label="Status filter"
          value={status}
          options={[
            { value: '', label: 'All statuses' },
            ...STATUSES.map((value) => ({ value, label: value })),
          ]}
          onChange={(value) => {
            setStatus(value);
            setOffset(0);
          }}
        />
      }
    >
      {summary === undefined ? (
        <Skeleton lines={1} />
      ) : (
        <div className="mb-4 grid grid-cols-2 gap-2 text-sm sm:grid-cols-4 lg:grid-cols-8">
          {[
            ['Enabled', summary.enabled ? 'yes' : 'no'],
            ['Running', summary.running ? 'yes' : 'no'],
            ['Leader', summary.leader ? 'yes' : 'no'],
            ['Pending', String(summary.pending)],
            ['Running jobs', String(summary.running_jobs)],
            ['Succeeded', String(summary.succeeded)],
            ['Failed', String(summary.failed)],
            ['Dead letter', String(summary.dead_letter)],
          ].map(([label, value]) => (
            <div key={label} className="rounded-md border border-border p-2">
              <div className="text-xs text-fg-muted">{label}</div>
              <div className="font-medium text-fg">{value}</div>
            </div>
          ))}
          <div className="col-span-2 rounded-md border border-border p-2 sm:col-span-4 lg:col-span-8">
            <div className="text-xs text-fg-muted">Last tick</div>
            <div className="font-medium text-fg">{when(summary.last_tick_at)}</div>
          </div>
        </div>
      )}
      <DataTable
        columns={columns}
        data={jobs.data?.items ?? []}
        keyExtractor={(job) => job.id}
        loading={jobs.isLoading}
        error={jobs.isError ? jobs.error : undefined}
        onRetry={() => void jobs.refetch()}
        caption="Scheduler jobs"
        emptyMessage="No scheduler jobs yet"
        renderCard={(job) => (
          <div className="space-y-1 px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium text-fg">#{job.id}</span>
              <span className="text-fg-muted">{job.kind}</span>
              {statusBadge(job.status)}
            </div>
            <p className="text-small text-fg-muted">
              run {when(job.run_at)} · attempts {job.attempts}/{job.max_attempts}
            </p>
            {job.last_error ? <p className="text-small text-danger-700">{job.last_error}</p> : null}
            {job.status === 'failed' || job.status === 'dead_letter' ? (
              <Button
                type="button"
                size="sm"
                variant="secondary"
                disabled={retry.isPending}
                onClick={() => retryJob(job)}
              >
                Retry
              </Button>
            ) : null}
          </div>
        )}
      />
      <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm text-fg-muted">
          {jobs.data === undefined || jobs.data.items.length === 0
            ? 'No rows'
            : `Showing ${offset + 1}-${offset + jobs.data.items.length}`}
        </span>
        <div className="flex gap-2">
          <Button
            type="button"
            size="sm"
            variant="secondary"
            className="touch-target"
            disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
          >
            Newer
          </Button>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            className="touch-target"
            disabled={(jobs.data?.items.length ?? 0) < PAGE_SIZE}
            onClick={() => setOffset(offset + PAGE_SIZE)}
          >
            Older
          </Button>
        </div>
      </div>
    </PageLayout>
  );
}
