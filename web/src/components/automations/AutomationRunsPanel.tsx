import { Badge, Button, EmptyState, ErrorState, FormField, Skeleton } from '@ui';
import { useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type AutomationRunRead,
  useAutomationRuns,
  useRetryAutomationRun,
  useRunAutomationRule,
} from '../../api/hooks';
import { runStatusTone } from '../../features/automations';
import { formatDateTime } from '../../features/shared/dates';

const PAGE_SIZE = 25;

const STATUS_OPTIONS = ['', 'pending', 'running', 'succeeded', 'failed', 'skipped', 'dead_letter'];

function RunStatus({ run }: { run: AutomationRunRead }) {
  return <Badge variant={runStatusTone(run.status)}>{run.status}</Badge>;
}

export interface AutomationRunsPanelProps {
  ruleId: number;
  status: string;
  onStatusChange: (status: string) => void;
}

/**
 * Run-log viewer (EAB-91): newest-first runs with status filter, pagination,
 * per-action results, error text and a retry action. A manual run can be
 * queued for one task id; the scheduler executes it.
 */
export function AutomationRunsPanel({ ruleId, status, onStatusChange }: AutomationRunsPanelProps) {
  const [page, setPage] = useState(0);
  const [expanded, setExpanded] = useState<number | null>(null);
  const [taskId, setTaskId] = useState('');
  const runs = useAutomationRuns(ruleId, { status, page, limit: PAGE_SIZE });
  const retry = useRetryAutomationRun(ruleId);
  const runNow = useRunAutomationRule(ruleId);
  const items = runs.data?.items ?? [];

  return (
    <div className="space-y-3 rounded-md border border-border bg-bg-muted p-3">
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-small text-fg">
          <span className="mb-1 block font-medium">Status filter</span>
          <select
            className="rounded-md border border-border bg-bg-surface px-3 py-2 text-small"
            value={status}
            onChange={(event) => {
              setPage(0);
              setExpanded(null);
              onStatusChange(event.target.value);
            }}
          >
            {STATUS_OPTIONS.map((value) => (
              <option key={value || 'all'} value={value}>
                {value || 'All statuses'}
              </option>
            ))}
          </select>
        </label>
        <FormField
          id={'run-now-task-' + ruleId}
          label="Manual run on task id (optional)"
          type="number"
          value={taskId}
          onChange={setTaskId}
        />
        <Button
          type="button"
          size="sm"
          variant="secondary"
          className="touch-target"
          loading={runNow.isPending}
          onClick={() =>
            runNow.mutate(taskId.trim() === '' ? null : Number(taskId), {
              onSuccess: () => toast.success('Run queued'),
              onError: (error) => toast.error(errorMessage(error, 'Could not queue the run.')),
            })
          }
        >
          Run now
        </Button>
      </div>

      {runs.isLoading ? (
        <Skeleton lines={2} />
      ) : runs.isError ? (
        <ErrorState
          error={runs.error}
          title="Unable to load the run log"
          onRetry={() => void runs.refetch()}
        />
      ) : items.length === 0 ? (
        <EmptyState
          title="No runs yet"
          description="Runs appear here when the trigger fires, with per-action outcomes and errors."
        />
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-small">
            <thead>
              <tr className="text-left text-caption uppercase text-fg-muted">
                <th className="px-2 py-1">Run</th>
                <th className="px-2 py-1">Status</th>
                <th className="px-2 py-1">Source</th>
                <th className="px-2 py-1">Task</th>
                <th className="px-2 py-1">Duration</th>
                <th className="px-2 py-1">Created</th>
                <th className="px-2 py-1">Actions</th>
              </tr>
            </thead>
            <tbody>
              {items.map((run) => (
                <tr key={run.id} className="border-t border-border align-top">
                  <td className="px-2 py-1 font-mono">#{run.id}</td>
                  <td className="px-2 py-1">
                    <RunStatus run={run} />
                  </td>
                  <td className="px-2 py-1">{run.source}</td>
                  <td className="px-2 py-1">{run.task_id ?? '—'}</td>
                  <td className="px-2 py-1 tabular-nums">
                    {run.duration_ms === null ? '—' : run.duration_ms + ' ms'}
                  </td>
                  <td className="px-2 py-1 text-fg-muted">{formatDateTime(run.created_at)}</td>
                  <td className="px-2 py-1">
                    <span className="flex flex-wrap gap-1">
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          setExpanded((current) => (current === run.id ? null : run.id))
                        }
                      >
                        {expanded === run.id ? 'Hide' : 'Details'}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        loading={retry.isPending}
                        disabled={run.status === 'pending' || run.status === 'running'}
                        onClick={() =>
                          retry.mutate(run.id, {
                            onSuccess: () => toast.success('Run requeued'),
                            onError: (error) =>
                              toast.error(errorMessage(error, 'Could not retry the run.')),
                          })
                        }
                      >
                        Retry
                      </Button>
                    </span>
                  </td>
                </tr>
              ))}
              {items.map((run) =>
                expanded === run.id ? (
                  <tr key={'detail-' + run.id} className="border-t border-border">
                    <td colSpan={7} className="px-2 py-2">
                      <div className="space-y-2">
                        <p className="text-caption text-fg-muted">
                          trigger {run.trigger} · depth {run.depth} · attempt {run.attempt}
                          {run.error ? ' · error: ' + run.error : ''}
                        </p>
                        <ul className="space-y-1">
                          {run.actions.map((action, index) => (
                            <li
                              key={index}
                              className="flex flex-wrap items-center gap-2 text-caption"
                            >
                              <Badge
                                variant={
                                  action.status === 'succeeded'
                                    ? 'success'
                                    : action.status === 'failed'
                                      ? 'danger'
                                      : 'neutral'
                                }
                              >
                                {String(action.status)}
                              </Badge>
                              <span className="font-mono">
                                {String(action.type)} {String(action.detail ?? '')}
                              </span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    </td>
                  </tr>
                ) : null,
              )}
            </tbody>
          </table>
        </div>
      )}

      <div className="flex items-center justify-between gap-2">
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={page === 0}
          onClick={() => {
            setExpanded(null);
            setPage((current) => Math.max(0, current - 1));
          }}
        >
          Previous
        </Button>
        <span className="text-caption text-fg-muted">Page {page + 1}</span>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          disabled={items.length < PAGE_SIZE}
          onClick={() => {
            setExpanded(null);
            setPage((current) => current + 1);
          }}
        >
          Next
        </Button>
      </div>
    </div>
  );
}
