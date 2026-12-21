/**
 * Dashboard filter form (EAB-96): projects, statuses, assignees, priority,
 * date range, timezone and subtask inclusion. Status options fan out over the
 * pinned projects only (statuses are project-scoped), so the picker never
 * pretends a cross-project status list exists.
 */

import { useQueries } from '@tanstack/react-query';
import { Button, Card, Combobox, FormField, Input } from '@ui';
import { useState } from 'react';
import {
  type DashboardFilters,
  projectStatusesQueryOptions,
  useMyProjects,
  useWorkspaceMembers,
  useWorkspaces,
} from '../../api/hooks';
import { EMPTY_DASHBOARD_FILTERS } from '../../features/dashboards';
import { TASK_PRIORITY_LABELS } from '../../features/task-vocabulary';

interface DashboardFiltersBarProps {
  workspaceId: number;
  initial: DashboardFilters;
  onApply: (filters: DashboardFilters) => void;
  pending: boolean;
}

const PRIORITY_OPTIONS = Object.entries(TASK_PRIORITY_LABELS).map(([value, label]) => ({
  value,
  label,
}));

export function DashboardFiltersBar({
  workspaceId,
  initial,
  onApply,
  pending,
}: DashboardFiltersBarProps) {
  // Generated filter fields are optional; the form always works on the
  // resolved shape so every control has a real value.
  const [draft, setDraft] = useState<Required<DashboardFilters>>(
    () => ({ ...EMPTY_DASHBOARD_FILTERS, ...initial }) as Required<DashboardFilters>,
  );
  const projects = useMyProjects();
  const workspaces = useWorkspaces();
  // A project-only reader of a project-shared dashboard is not a workspace
  // member, so the members list would 404: fan it only when the workspace is
  // actually visible (assignee options stay empty otherwise).
  const workspaceVisible = (workspaces.data?.items ?? []).some((item) => item.id === workspaceId);
  const members = useWorkspaceMembers(workspaceId, workspaceVisible);
  const workspaceProjects = (projects.data?.items ?? []).filter(
    (project) => project.workspace_id === workspaceId,
  );
  const statusQueries = useQueries({
    queries: draft.project_ids.map((projectId) => projectStatusesQueryOptions(projectId)),
  });
  const statusOptions = (() => {
    const seen = new Set<number>();
    const options: { value: string; label: string }[] = [];
    for (const query of statusQueries) {
      for (const status of query.data?.items ?? []) {
        if (seen.has(status.id)) continue;
        seen.add(status.id);
        options.push({ value: String(status.id), label: status.name });
      }
    }
    return options;
  })();
  const memberOptions = (members.data?.items ?? []).map((member) => ({
    value: String(member.user_id),
    label: member.display_name,
  }));

  const update = (patch: Partial<DashboardFilters>) =>
    setDraft((current) => ({ ...current, ...patch }));

  return (
    <Card className="space-y-3 p-4">
      <form
        className="space-y-3"
        onSubmit={(event) => {
          event.preventDefault();
          onApply(draft);
        }}
        aria-label="Dashboard filters"
      >
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          <Combobox
            multiple
            label="Projects"
            placeholder="All visible projects"
            options={workspaceProjects.map((project) => ({
              value: String(project.id),
              label: project.name,
            }))}
            value={draft.project_ids.map(String)}
            onChange={(values) =>
              update({
                project_ids: values.map(Number),
                // Statuses belong to projects; drop choices that no longer apply.
                status_ids: [],
              })
            }
          />
          <Combobox
            multiple
            label="Statuses"
            placeholder={draft.project_ids.length === 0 ? 'Pick projects first' : 'Any status'}
            options={statusOptions}
            value={draft.status_ids.map(String)}
            onChange={(values) => update({ status_ids: values.map(Number) })}
            disabled={draft.project_ids.length === 0}
          />
          <Combobox
            multiple
            label="Assignees"
            placeholder="Anyone"
            options={memberOptions}
            value={draft.assignee_ids.map(String)}
            onChange={(values) => update({ assignee_ids: values.map(Number) })}
          />
          <Combobox
            multiple
            label="Priority"
            placeholder="Any priority"
            options={PRIORITY_OPTIONS}
            value={draft.priority}
            onChange={(values) => update({ priority: values as DashboardFilters['priority'] })}
          />
          <div className="space-y-1.5">
            <label
              htmlFor="dashboard-date-from"
              className="block text-label font-medium text-fg-muted"
            >
              From
            </label>
            <Input
              id="dashboard-date-from"
              type="date"
              value={draft.date_from ?? ''}
              onChange={(event) =>
                update({ date_from: event.target.value === '' ? null : event.target.value })
              }
            />
          </div>
          <div className="space-y-1.5">
            <label
              htmlFor="dashboard-date-to"
              className="block text-label font-medium text-fg-muted"
            >
              To
            </label>
            <Input
              id="dashboard-date-to"
              type="date"
              value={draft.date_to ?? ''}
              onChange={(event) =>
                update({ date_to: event.target.value === '' ? null : event.target.value })
              }
            />
          </div>
          <FormField
            id="dashboard-timezone"
            label="Timezone"
            value={draft.timezone}
            onChange={(value) => update({ timezone: value })}
            hint="IANA name, e.g. UTC or Europe/Berlin"
          />
        </div>
        <label className="flex items-center gap-2 text-small text-fg">
          <input
            type="checkbox"
            className="size-4 rounded border-border"
            checked={draft.include_subtasks}
            onChange={(event) => update({ include_subtasks: event.target.checked })}
          />
          Include subtasks
        </label>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" className="touch-target" loading={pending}>
            Apply filters
          </Button>
          <Button
            type="button"
            variant="ghost"
            className="touch-target"
            onClick={() => setDraft({ ...EMPTY_DASHBOARD_FILTERS } as Required<DashboardFilters>)}
          >
            Reset
          </Button>
        </div>
      </form>
    </Card>
  );
}
