/**
 * One dashboard widget's result, rendered as an accessible table plus a
 * colour-bar visual (the number is always text, so meaning never depends on
 * colour alone). No chart library: plain tables and CSS bars keep the lazy
 * dashboard chunk inside the bundle budget.
 */

import { Badge, Card, Meter } from '@ui';
import type { ReactNode } from 'react';
import type { WidgetDataRead } from '../../api/hooks';
import { WIDGET_KIND_LABELS } from '../../features/dashboards';
import {
  GOAL_STATUS_LABELS,
  goalStatusTone,
  HEALTH_LABELS,
  healthTone,
} from '../../features/goals';
import { formatHours } from '../../features/timeTracking';

interface WidgetChartProps {
  widget: WidgetDataRead;
  /** Header controls (edit/delete/export) supplied by the owning page. */
  actions?: ReactNode;
}

interface BarRow {
  key: string;
  label: string;
  count: number;
}

function BarTable({ caption, rows }: { caption: string; rows: BarRow[] }) {
  if (rows.length === 0) {
    return (
      <p role="status" className="text-small text-fg-muted">
        No matching tasks.
      </p>
    );
  }
  const max = Math.max(1, ...rows.map((row) => row.count));
  return (
    <table className="w-full text-small">
      <caption className="sr-only">{caption}</caption>
      <thead>
        <tr className="text-left text-caption uppercase text-fg-muted">
          <th scope="col" className="py-1 pe-2 font-medium">
            Group
          </th>
          <th scope="col" className="py-1 font-medium">
            Tasks
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.key} className="border-t border-border align-middle">
            <th scope="row" className="max-w-64 truncate py-1 pe-2 text-left font-normal text-fg">
              {row.label}
            </th>
            <td className="py-1">
              <span className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className="h-2 rounded-full bg-accent-500"
                  style={{ width: Math.max(4, (row.count / max) * 100) + '%', maxWidth: '10rem' }}
                />
                <span className="tabular-nums text-fg">{row.count}</span>
              </span>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function OverduePanel({ widget }: { widget: WidgetDataRead }) {
  const overdue = widget.overdue;
  if (!overdue) return null;
  return (
    <div className="space-y-3">
      <dl className="flex flex-wrap gap-4 text-small">
        <div>
          <dt className="text-fg-muted">Overdue</dt>
          <dd className="text-lg font-semibold text-fg">{overdue.overdue_count}</dd>
        </div>
        <div>
          <dt className="text-fg-muted">Upcoming</dt>
          <dd className="text-lg font-semibold text-fg">{overdue.upcoming_count}</dd>
        </div>
      </dl>
      {overdue.tasks.length === 0 ? (
        <p role="status" className="text-small text-fg-muted">
          Nothing {overdue.mode === 'overdue' ? 'overdue' : 'upcoming'}.
        </p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-small">
            <caption className="sr-only">
              {overdue.mode === 'overdue' ? 'Overdue' : 'Upcoming'} tasks
            </caption>
            <thead>
              <tr className="text-left text-caption uppercase text-fg-muted">
                <th scope="col" className="py-1 pe-2 font-medium">
                  Key
                </th>
                <th scope="col" className="py-1 pe-2 font-medium">
                  Title
                </th>
                <th scope="col" className="py-1 pe-2 font-medium">
                  Project
                </th>
                <th scope="col" className="py-1 pe-2 font-medium">
                  Due
                </th>
                <th scope="col" className="py-1 pe-2 font-medium">
                  Status
                </th>
                <th scope="col" className="py-1 font-medium">
                  Assignees
                </th>
              </tr>
            </thead>
            <tbody>
              {overdue.tasks.map((task) => (
                <tr key={task.id} className="border-t border-border">
                  <td className="py-1 pe-2 font-mono">{task.key}</td>
                  <td className="max-w-64 truncate py-1 pe-2">{task.title}</td>
                  <td className="py-1 pe-2">{task.project_name}</td>
                  <td className="py-1 pe-2 tabular-nums">{task.due_date}</td>
                  <td className="py-1 pe-2">{task.status_name}</td>
                  <td className="py-1">{task.assignee_names.join(', ') || 'Unassigned'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function WorkloadTable({ widget }: { widget: WidgetDataRead }) {
  const workload = widget.workload ?? [];
  if (workload.length === 0) {
    return (
      <p role="status" className="text-small text-fg-muted">
        No open tasks in scope.
      </p>
    );
  }
  const max = Math.max(1, ...workload.map((row) => row.open_tasks));
  // include_estimate=false reports null for every row: omit the column
  // instead of showing a meaningless zero.
  const showEstimate = workload.some((row) => row.estimate_total !== null);
  const showCapacity = workload.some((row) => row.capacity_total != null);
  return (
    <table className="w-full text-small">
      <caption className="sr-only">Open workload by assignee</caption>
      <thead>
        <tr className="text-left text-caption uppercase text-fg-muted">
          <th scope="col" className="py-1 pe-2 font-medium">
            Assignee
          </th>
          <th scope="col" className="py-1 pe-2 font-medium">
            Open
          </th>
          {showEstimate ? (
            <th scope="col" className="py-1 pe-2 font-medium">
              Estimate
            </th>
          ) : null}
          {showCapacity ? (
            <th scope="col" className="py-1 pe-2 font-medium">
              Capacity
            </th>
          ) : null}
          <th scope="col" className="py-1 pe-2 font-medium">
            Overdue
          </th>
          <th scope="col" className="py-1 font-medium">
            Next due
          </th>
        </tr>
      </thead>
      <tbody>
        {workload.map((row) => (
          <tr key={row.user_id ?? 'unassigned'} className="border-t border-border">
            <th scope="row" className="py-1 pe-2 text-left font-normal text-fg">
              <span className="flex flex-wrap items-center gap-1">
                {row.display_name}
                {row.over_capacity ? <Badge variant="warning">Over capacity</Badge> : null}
              </span>
            </th>
            <td className="py-1 pe-2">
              <span className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className="h-2 rounded-full bg-accent-500"
                  style={{
                    width: Math.max(4, (row.open_tasks / max) * 100) + '%',
                    maxWidth: '7rem',
                  }}
                />
                <span className="tabular-nums">{row.open_tasks}</span>
              </span>
            </td>
            {showEstimate ? (
              <td className="py-1 pe-2 tabular-nums">{row.estimate_total ?? '—'}</td>
            ) : null}
            {showCapacity ? (
              <td className="py-1 pe-2 tabular-nums">{row.capacity_total ?? '—'}</td>
            ) : null}
            <td className="py-1 pe-2 tabular-nums">{row.overdue_tasks}</td>
            <td className="py-1 tabular-nums">{row.next_due_date ?? '—'}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function GoalPanel({ widget }: { widget: WidgetDataRead }) {
  if (!widget.goal) {
    return (
      <p role="status" className="text-small text-fg-muted">
        This goal is no longer available.
      </p>
    );
  }
  const goal = widget.goal;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-fg">{goal.title}</span>
        <Badge variant={goalStatusTone(goal.status)}>
          {GOAL_STATUS_LABELS[goal.status] ?? goal.status}
        </Badge>
      </div>
      <Meter
        label="Progress"
        value={goal.progress}
        max={100}
        tone={goalStatusTone(goal.status) === 'neutral' ? 'info' : goalStatusTone(goal.status)}
        showValue
      />
      <p className="text-caption text-fg-muted">
        {goal.progress_mode === 'manual'
          ? 'Manual progress'
          : String(goal.progress_completed) +
            ' of ' +
            String(goal.progress_total) +
            ' task(s) complete'}
        {goal.owner_display_name ? ` · owned by ${goal.owner_display_name}` : ''}
      </p>
    </div>
  );
}

function PortfolioPanel({ widget }: { widget: WidgetDataRead }) {
  if (!widget.portfolio) {
    return (
      <p role="status" className="text-small text-fg-muted">
        This portfolio is no longer available.
      </p>
    );
  }
  const portfolio = widget.portfolio;
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-fg">{portfolio.name}</span>
        <Badge variant={healthTone(portfolio.health)}>
          {HEALTH_LABELS[portfolio.health] ?? portfolio.health}
        </Badge>
      </div>
      <Meter label="Completion" value={portfolio.completion_percent} max={100} showValue />
      <dl className="flex flex-wrap gap-4 text-small">
        <div>
          <dt className="text-fg-muted">Projects</dt>
          <dd className="font-semibold text-fg">{portfolio.project_count}</dd>
        </div>
        <div>
          <dt className="text-fg-muted">Open tasks</dt>
          <dd className="font-semibold text-fg">{portfolio.open_tasks}</dd>
        </div>
        <div>
          <dt className="text-fg-muted">Overdue</dt>
          <dd className="font-semibold text-fg">{portfolio.overdue_tasks}</dd>
        </div>
      </dl>
    </div>
  );
}

function TimeTable({ widget }: { widget: WidgetDataRead }) {
  const rows = widget.time ?? [];
  if (rows.length === 0) {
    return (
      <p role="status" className="text-small text-fg-muted">
        No tracked time in scope.
      </p>
    );
  }
  const max = Math.max(1, ...rows.map((row) => row.total_seconds));
  return (
    <table className="w-full text-small">
      <caption className="sr-only">Tracked time by group</caption>
      <thead>
        <tr className="text-left text-caption uppercase text-fg-muted">
          <th scope="col" className="py-1 pe-2 font-medium">
            Group
          </th>
          <th scope="col" className="py-1 pe-2 font-medium">
            Time
          </th>
          <th scope="col" className="py-1 font-medium">
            Entries
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.key ?? row.label} className="border-t border-border">
            <th scope="row" className="max-w-64 truncate py-1 pe-2 text-left font-normal text-fg">
              {row.label}
            </th>
            <td className="py-1 pe-2">
              <span className="flex items-center gap-2">
                <span
                  aria-hidden="true"
                  className="h-2 rounded-full bg-accent-500"
                  style={{
                    width: Math.max(4, (row.total_seconds / max) * 100) + '%',
                    maxWidth: '8rem',
                  }}
                />
                <span className="tabular-nums text-fg" title={formatHours(row.total_seconds)}>
                  {formatHours(row.total_seconds)}
                </span>
              </span>
            </td>
            <td className="py-1 tabular-nums">{row.entry_count}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Render one widget result; the kind picks the section. */
export function WidgetChart({ widget, actions }: WidgetChartProps) {
  return (
    <Card className="flex h-full flex-col gap-3 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="truncate text-base font-semibold text-fg">{widget.title}</h3>
          <p className="text-caption text-fg-muted">
            <Badge variant="neutral">{WIDGET_KIND_LABELS[widget.kind]}</Badge>
            {widget.total !== null ? (
              <span className="ms-2 tabular-nums">
                {widget.kind === 'time'
                  ? formatHours(widget.total) + ' total'
                  : String(widget.total) + ' total'}
              </span>
            ) : null}
          </p>
        </div>
        {actions}
      </div>
      <div className="min-h-0 flex-1">
        {widget.kind === 'count' ? (
          <BarTable
            caption={widget.title + ' by group'}
            rows={(widget.buckets ?? []).map((bucket) => ({
              key: bucket.key ?? 'none',
              label: bucket.label,
              count: bucket.count,
            }))}
          />
        ) : null}
        {widget.kind === 'completion' ? (
          <BarTable
            caption={widget.title + ' per period'}
            rows={(widget.completion ?? []).map((point) => ({
              key: point.bucket,
              label: point.bucket,
              count: point.completed,
            }))}
          />
        ) : null}
        {widget.kind === 'overdue' ? <OverduePanel widget={widget} /> : null}
        {widget.kind === 'workload' ? <WorkloadTable widget={widget} /> : null}
        {widget.kind === 'time' ? <TimeTable widget={widget} /> : null}
        {widget.kind === 'goal' ? <GoalPanel widget={widget} /> : null}
        {widget.kind === 'portfolio' ? <PortfolioPanel widget={widget} /> : null}
      </div>
    </Card>
  );
}
