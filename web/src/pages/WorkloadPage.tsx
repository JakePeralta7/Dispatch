import {
  Alert,
  Badge,
  Button,
  Card,
  Dialog,
  EmptyState,
  ErrorState,
  Input,
  PageLayout,
  SelectField,
  Skeleton,
} from '@ui';
import { AlertTriangle, GripVertical, RefreshCw } from 'lucide-react';
import { type DragEvent, useMemo, useState } from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { ApiError } from '../api/client';
import { errorMessage } from '../api/errors';
import {
  useClearWorkloadCapacity,
  useMyProjects,
  useProject,
  useProjectMembers,
  useProjectWorkload,
  useReassignWorkloadTask,
  useSetWorkloadCapacity,
  useUpdateWorkloadSettings,
  useWorkloadCapacities,
  useWorkloadSettings,
  useWorkspaceMembers,
  useWorkspaces,
  useWorkspaceWorkload,
  type WorkloadCapacityRead,
  type WorkloadRead,
  type WorkloadRowRead,
  type WorkloadSettingRead,
  type WorkloadTaskRead,
} from '../api/hooks';
import { TASK_PRIORITIES, TASK_PRIORITY_LABELS } from '../features/task-vocabulary';
import {
  buildWorkloadQueryString,
  ESTIMATE_UNIT_LABELS,
  formatLoad,
  formatPeriod,
  GRANULARITY_LABELS,
  overCapacityPercent,
  parseWorkloadUrlState,
  unitLabel,
  type WorkloadUrlState,
} from '../features/workload';

function parseId(raw: string | undefined): number | null {
  if (raw === undefined) return null;
  const parsed = Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

function CapacitySettingsCard({
  data,
  settings,
  pending,
  onSave,
}: {
  data: WorkloadRead;
  settings: WorkloadSettingRead;
  pending: boolean;
  onSave: (payload: {
    estimate_unit: WorkloadRead['estimate_unit'];
    default_weekly_capacity: number;
    version: number;
  }) => void;
}) {
  const [unit, setUnit] = useState(settings.estimate_unit);
  const [capacity, setCapacity] = useState(String(settings.default_weekly_capacity));
  const capacityNumber = Number(capacity);
  const valid =
    /^\d+$/.test(capacity) &&
    Number.isInteger(capacityNumber) &&
    capacityNumber >= 1 &&
    capacityNumber <= 10000;
  const dirty =
    unit !== settings.estimate_unit || capacityNumber !== settings.default_weekly_capacity;
  return (
    <Card className="space-y-3 p-4">
      <div>
        <h2 className="text-base font-semibold text-fg">Capacity planning settings</h2>
        <p className="text-small text-fg-muted">
          Choose what task estimates count (
          {ESTIMATE_UNIT_LABELS[settings.estimate_unit].toLowerCase()}) and the default weekly
          capacity for everyone in this workspace. Admins can override an individual below.
        </p>
      </div>
      <form
        className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3 lg:items-end"
        aria-label="Capacity planning settings"
        onSubmit={(event) => {
          event.preventDefault();
          if (!valid) return;
          onSave({
            estimate_unit: unit,
            default_weekly_capacity: capacityNumber,
            version: settings.version,
          });
        }}
      >
        <SelectField
          id="workload-estimate-unit"
          label="Estimate unit"
          value={unit}
          onChange={(value) => setUnit(value as WorkloadRead['estimate_unit'])}
          options={[
            { value: 'points', label: ESTIMATE_UNIT_LABELS.points },
            { value: 'hours', label: ESTIMATE_UNIT_LABELS.hours },
          ]}
        />
        <div className="space-y-1.5">
          <label
            htmlFor="workload-default-capacity"
            className="block text-label font-medium text-fg-muted"
          >
            Default weekly capacity
          </label>
          <Input
            id="workload-default-capacity"
            type="number"
            min={1}
            max={10000}
            value={capacity}
            onChange={(event) => setCapacity(event.target.value)}
            aria-invalid={!valid}
          />
        </div>
        <Button
          type="submit"
          className="touch-target"
          loading={pending}
          disabled={!valid || !dirty || pending}
        >
          Save settings
        </Button>
      </form>
      {!valid ? (
        <Alert variant="error" role="alert">
          Weekly capacity must be a whole number between 1 and 10000.
        </Alert>
      ) : null}
      <p className="text-caption text-fg-muted">
        Current workspace default: {formatLoad(data.default_weekly_capacity, data.estimate_unit)}{' '}
        per person per week (version {settings.version}).
      </p>
    </Card>
  );
}

function CapacityDialog({
  row,
  capacity,
  unit,
  defaultCapacity,
  pending,
  onClose,
  onSave,
  onClear,
}: {
  row: WorkloadRowRead;
  capacity: WorkloadCapacityRead | undefined;
  unit: WorkloadRead['estimate_unit'];
  defaultCapacity: number;
  pending: boolean;
  onClose: () => void;
  onSave: (weeklyCapacity: number, version: number | null) => void;
  onClear: (version: number | null) => void;
}) {
  const [value, setValue] = useState(
    String(capacity?.override_weekly_capacity ?? row.weekly_capacity ?? ''),
  );
  const numberValue = Number(value);
  const valid =
    /^\d+$/.test(value) &&
    Number.isInteger(numberValue) &&
    numberValue >= 1 &&
    numberValue <= 10000;
  if (row.user_id === null) return null;
  const editable = capacity !== undefined;
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title={`Capacity for ${row.display_name}`}
      description="Set a weekly capacity override in the workspace estimate unit; clearing it restores the workspace default."
    >
      {!editable ? (
        <Alert variant="info" role="status">
          Only workspace admins can set capacity for workspace members. This person uses the
          workspace default of {formatLoad(defaultCapacity, unit)}.
        </Alert>
      ) : (
        <form
          className="space-y-4"
          onSubmit={(event) => {
            event.preventDefault();
            if (!valid) return;
            onSave(numberValue, capacity?.version ?? null);
          }}
        >
          <div className="space-y-1.5">
            <label
              htmlFor="workload-capacity-value"
              className="block text-label font-medium text-fg-muted"
            >
              Weekly capacity
            </label>
            <Input
              id="workload-capacity-value"
              type="number"
              min={1}
              max={10000}
              value={value}
              onChange={(event) => setValue(event.target.value)}
              aria-invalid={!valid}
            />
            {!valid ? (
              <p className="text-caption text-danger-700" role="alert">
                Weekly capacity must be a whole number between 1 and 10000.
              </p>
            ) : null}
            <p className="text-caption text-fg-muted">
              Workspace default: {formatLoad(defaultCapacity, unit)} per week
              {capacity?.is_override
                ? `; current override: ${formatLoad(capacity.weekly_capacity, unit)}`
                : ''}
              .
            </p>
          </div>
          <div className="flex flex-wrap justify-end gap-2">
            {capacity?.is_override ? (
              <Button
                type="button"
                variant="ghost"
                className="touch-target"
                onClick={() => onClear(capacity.version ?? null)}
                disabled={pending}
              >
                Clear override
              </Button>
            ) : null}
            <Button
              type="button"
              variant="ghost"
              className="touch-target"
              onClick={onClose}
              disabled={pending}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              className="touch-target"
              loading={pending}
              disabled={!valid || pending}
            >
              Save capacity
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

function ReassignDialog({
  task,
  rows,
  unit,
  pending,
  onClose,
  onSubmit,
}: {
  task: WorkloadTaskRead;
  rows: WorkloadRowRead[];
  unit: WorkloadRead['estimate_unit'];
  pending: boolean;
  onClose: () => void;
  onSubmit: (userId: number) => void;
}) {
  const candidates = rows.filter((row) => row.user_id !== null);
  const [target, setTarget] = useState(() => {
    const current = task.assignee_ids[0];
    if (current !== undefined && candidates.some((row) => row.user_id === current)) {
      return String(current);
    }
    return candidates[0]?.user_id != null ? String(candidates[0].user_id) : '';
  });
  const targetId = target === '' ? null : Number(target);
  const unchanged =
    task.assignee_ids.length === 1 && targetId !== null && task.assignee_ids[0] === targetId;
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title={`Reassign ${task.key}`}
      description="Reassigning replaces the task's current assignees with the chosen person. The task's version is checked; a concurrent change returns a conflict."
    >
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          if (targetId === null || unchanged) return;
          onSubmit(targetId);
        }}
      >
        <div className="space-y-1">
          <p className="font-medium text-fg">{task.title}</p>
          <p className="text-small text-fg-muted">
            {task.project_name} · due {task.due_date} ·{' '}
            {task.estimate === null ? 'No estimate' : formatLoad(task.estimate, unit)}
          </p>
        </div>
        <SelectField
          id="workload-reassign-user"
          label="Assign to"
          value={target}
          onChange={setTarget}
          options={candidates.map((row) => ({
            value: String(row.user_id),
            label: row.display_name,
          }))}
        />
        {unchanged ? (
          <Alert variant="info" role="status">
            {task.key} is already assigned only to this person.
          </Alert>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button
            type="button"
            variant="ghost"
            className="touch-target"
            onClick={onClose}
            disabled={pending}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            className="touch-target"
            loading={pending}
            disabled={targetId === null || unchanged || pending}
          >
            Reassign task
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/**
 * Workload & capacity planning view (E20): per project or workspace, by
 * assignee, in calendar week or month buckets. Over-capacity rows/buckets are
 * highlighted, task chips drag between assignee rows (and open an accessible
 * reassign dialog) through the version-checked task PATCH, and workspace
 * admins edit the estimate unit, default weekly capacity and per-user
 * overrides.
 */
export function WorkloadPage() {
  const params = useParams();
  const routeProjectRaw = params.projectId;
  const routeProjectId = parseId(routeProjectRaw);
  const isProjectRoute = routeProjectRaw !== undefined;
  const [searchParams, setSearchParams] = useSearchParams();
  const state = parseWorkloadUrlState(searchParams);

  const workspaces = useWorkspaces();
  const projects = useMyProjects();
  const project = useProject(isProjectRoute ? routeProjectId : null);
  const workspaceItems = workspaces.data?.items ?? [];
  const urlWorkspaceId = parseId(searchParams.get('ws') ?? undefined);
  const selectedWorkspaceId =
    urlWorkspaceId !== null && workspaceItems.some((item) => item.id === urlWorkspaceId)
      ? urlWorkspaceId
      : (workspaceItems[0]?.id ?? null);
  const workspaceId = isProjectRoute ? null : selectedWorkspaceId;

  const workloadQuery = buildWorkloadQueryString(state, { includeProject: !isProjectRoute });
  const workspaceWorkload = useWorkspaceWorkload(workspaceId, workloadQuery);
  const projectWorkload = useProjectWorkload(isProjectRoute ? routeProjectId : null, workloadQuery);
  const workload = isProjectRoute ? projectWorkload : workspaceWorkload;
  const data = workload.data;

  const dataWorkspaceId = data?.workspace_id ?? project.data?.workspace_id ?? workspaceId;
  const settings = useWorkloadSettings(data?.can_manage ? dataWorkspaceId : null);
  const capacities = useWorkloadCapacities(data?.can_manage ? dataWorkspaceId : null);
  const workspaceMembers = useWorkspaceMembers(isProjectRoute ? null : workspaceId);
  const projectMembers = useProjectMembers(isProjectRoute ? routeProjectId : null);
  const memberItems = isProjectRoute
    ? (projectMembers.data?.items ?? [])
    : (workspaceMembers.data?.items ?? []);

  const updateSettings = useUpdateWorkloadSettings(dataWorkspaceId ?? -1);
  const setCapacity = useSetWorkloadCapacity(dataWorkspaceId ?? -1);
  const clearCapacity = useClearWorkloadCapacity(dataWorkspaceId ?? -1);
  const reassign = useReassignWorkloadTask();

  const [reassignTarget, setReassignTarget] = useState<WorkloadTaskRead | null>(null);
  const [capacityTarget, setCapacityTarget] = useState<WorkloadRowRead | null>(null);
  const [dragTask, setDragTask] = useState<WorkloadTaskRead | null>(null);
  const [dragOverUser, setDragOverUser] = useState<number | null>(null);

  const workspaceProjects = useMemo(
    () => (projects.data?.items ?? []).filter((item) => item.workspace_id === workspaceId),
    [projects.data, workspaceId],
  );
  const capacityByUser = useMemo(() => {
    const map = new Map<number, WorkloadCapacityRead>();
    for (const item of capacities.data?.items ?? []) map.set(item.user_id, item);
    return map;
  }, [capacities.data]);

  const updateState = (patch: Partial<WorkloadUrlState>) => {
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      const put = (key: string, value: string | null) => {
        if (value === null || value === '') next.delete(key);
        else next.set(key, value);
      };
      if (patch.granularity !== undefined) put('granularity', patch.granularity);
      if (patch.from !== undefined) put('from', patch.from);
      if (patch.to !== undefined) put('to', patch.to);
      if (patch.projectId !== undefined)
        put('project', patch.projectId === null ? null : String(patch.projectId));
      if (patch.priority !== undefined) put('priority', patch.priority);
      if (patch.assigneeId !== undefined)
        put('assignee', patch.assigneeId === null ? null : String(patch.assigneeId));
      if (patch.includeSubtasks !== undefined) put('subtasks', patch.includeSubtasks ? '1' : null);
      if (patch.includeUnassigned !== undefined)
        put('unassigned', patch.includeUnassigned ? null : '0');
      return next;
    });
  };

  // A stale version (409) is recoverable: refresh every query that carries a
  // version so the next attempt submits the current one instead of repeating
  // the conflict. Returns true when the error was a conflict.
  const handleVersionConflict = (error: unknown, what: string): boolean => {
    if (!(error instanceof ApiError) || error.status !== 409) return false;
    toast.error(`${what} changed elsewhere; reloaded the latest version. Retry your edit.`);
    void workload.refetch();
    void settings.refetch();
    void capacities.refetch();
    return true;
  };

  const runReassign = (task: WorkloadTaskRead, userId: number) => {
    const target = data?.rows.find((row) => row.user_id === userId);
    if (task.assignee_ids.length === 1 && task.assignee_ids[0] === userId) {
      toast.info(`${task.key} is already assigned to ${target?.display_name ?? 'that person'}.`);
      return;
    }
    reassign.mutate(
      { taskId: task.id, projectId: task.project_id, userId, version: task.version },
      {
        onSuccess: () => {
          setReassignTarget(null);
          toast.success(
            `${task.key} reassigned to ${target?.display_name ?? 'the selected person'}.`,
          );
        },
        onError: (error) => {
          toast.error(errorMessage(error, 'Could not reassign the task.'));
          void workload.refetch();
        },
      },
    );
  };

  if (isProjectRoute && routeProjectId === null) {
    return (
      <PageLayout title="Workload">
        <ErrorState error={new Error('Invalid project.')} title="Project not found" />
      </PageLayout>
    );
  }

  const title =
    isProjectRoute && project.data ? `${project.data.name} workload` : 'Workload & capacity';
  const subtitle = isProjectRoute
    ? 'Per-assignee load for this project in calendar week or month buckets.'
    : 'Per-assignee load across the projects you can see, with weekly capacity planning.';

  return (
    <PageLayout
      maxWidth="xl"
      title={title}
      subtitle={subtitle}
      actions={
        <Button
          type="button"
          variant="secondary"
          className="touch-target"
          onClick={() => void workload.refetch()}
          disabled={workload.isFetching}
          aria-label="Refresh workload"
        >
          <RefreshCw size={16} aria-hidden="true" />
          Refresh
        </Button>
      }
    >
      {!isProjectRoute && workspaces.isLoading ? (
        <Skeleton lines={4} />
      ) : !isProjectRoute && workspaceItems.length === 0 ? (
        <EmptyState
          title="No workspace workload to show"
          description="Workspace workload needs workspace membership. Open one of your projects and use its Workload button (project members can plan there), or ask a workspace admin to add you."
        />
      ) : (
        <div className="space-y-4">
          <Card className="space-y-3 p-4">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              {!isProjectRoute ? (
                <SelectField
                  id="workload-workspace"
                  label="Workspace"
                  value={String(workspaceId ?? '')}
                  onChange={(value) => {
                    setSearchParams((prev) => {
                      const next = new URLSearchParams(prev);
                      next.set('ws', value);
                      next.delete('project');
                      return next;
                    });
                  }}
                  options={workspaceItems.map((item) => ({
                    value: String(item.id),
                    label: item.name,
                  }))}
                />
              ) : null}
              {!isProjectRoute ? (
                <SelectField
                  id="workload-project"
                  label="Project"
                  value={state.projectId === null ? '' : String(state.projectId)}
                  onChange={(value) =>
                    updateState({ projectId: value === '' ? null : Number(value) })
                  }
                  options={[
                    { value: '', label: 'All visible projects' },
                    ...workspaceProjects.map((item) => ({
                      value: String(item.id),
                      label: item.name,
                    })),
                  ]}
                />
              ) : null}
              <SelectField
                id="workload-granularity"
                label="Buckets"
                value={state.granularity}
                onChange={(value) =>
                  updateState({
                    granularity: value === 'month' ? 'month' : 'week',
                    from: '',
                    to: '',
                  })
                }
                options={[
                  { value: 'week', label: GRANULARITY_LABELS.week },
                  { value: 'month', label: GRANULARITY_LABELS.month },
                ]}
              />
              <div className="space-y-1.5">
                <label
                  htmlFor="workload-date-from"
                  className="block text-label font-medium text-fg-muted"
                >
                  From
                </label>
                <Input
                  id="workload-date-from"
                  type="date"
                  value={state.from}
                  onChange={(event) => updateState({ from: event.target.value })}
                />
                {state.from === '' && data ? (
                  <p className="text-caption text-fg-muted">Defaults to {data.date_from}</p>
                ) : null}
              </div>
              <div className="space-y-1.5">
                <label
                  htmlFor="workload-date-to"
                  className="block text-label font-medium text-fg-muted"
                >
                  To
                </label>
                <Input
                  id="workload-date-to"
                  type="date"
                  value={state.to}
                  onChange={(event) => updateState({ to: event.target.value })}
                />
                {state.to === '' && data ? (
                  <p className="text-caption text-fg-muted">Defaults to {data.date_to}</p>
                ) : null}
              </div>
              <SelectField
                id="workload-assignee"
                label="Assignee"
                value={state.assigneeId === null ? '' : String(state.assigneeId)}
                onChange={(value) =>
                  updateState({ assigneeId: value === '' ? null : Number(value) })
                }
                options={[
                  { value: '', label: 'Anyone' },
                  ...memberItems.map((member) => ({
                    value: String(member.user_id),
                    label: member.display_name,
                  })),
                ]}
              />
              <SelectField
                id="workload-priority"
                label="Priority"
                value={state.priority}
                onChange={(value) =>
                  updateState({ priority: value as WorkloadUrlState['priority'] })
                }
                options={[
                  { value: '', label: 'Any priority' },
                  ...TASK_PRIORITIES.map((priority) => ({
                    value: priority,
                    label: TASK_PRIORITY_LABELS[priority],
                  })),
                ]}
              />
              <div className="flex flex-wrap items-center gap-4 sm:col-span-2 lg:col-span-2">
                <label className="flex items-center gap-2 text-small text-fg">
                  <input
                    type="checkbox"
                    className="size-4 rounded border-border"
                    checked={state.includeSubtasks}
                    onChange={(event) => updateState({ includeSubtasks: event.target.checked })}
                  />
                  Include subtasks
                </label>
                <label className="flex items-center gap-2 text-small text-fg">
                  <input
                    type="checkbox"
                    className="size-4 rounded border-border"
                    checked={state.includeUnassigned}
                    onChange={(event) => updateState({ includeUnassigned: event.target.checked })}
                  />
                  Include unassigned
                </label>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="touch-target"
                  onClick={() => {
                    const next = new URLSearchParams();
                    if (!isProjectRoute && workspaceId !== null)
                      next.set('ws', String(workspaceId));
                    setSearchParams(next);
                  }}
                >
                  Reset filters
                </Button>
              </div>
            </div>
          </Card>

          {workload.isLoading ? (
            <Skeleton lines={6} />
          ) : workload.isError ? (
            <ErrorState
              error={workload.error}
              title="Unable to load workload"
              onRetry={() => void workload.refetch()}
            />
          ) : data === undefined ? (
            <Skeleton lines={6} />
          ) : (
            <>
              {data.can_manage && settings.data ? (
                <CapacitySettingsCard
                  key={
                    settings.data.version +
                    ':' +
                    settings.data.estimate_unit +
                    ':' +
                    settings.data.default_weekly_capacity
                  }
                  data={data}
                  settings={settings.data}
                  pending={updateSettings.isPending}
                  onSave={(payload) =>
                    updateSettings.mutate(payload, {
                      onSuccess: () => toast.success('Workload settings saved'),
                      onError: (error) => {
                        if (handleVersionConflict(error, 'Workload settings')) return;
                        toast.error(errorMessage(error, 'Could not save workload settings.'));
                      },
                    })
                  }
                />
              ) : null}
              <Card className="space-y-3 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-base font-semibold text-fg">
                      {formatPeriod(data.date_from, data.date_to)}
                    </h2>
                    <p className="text-small text-fg-muted">
                      {data.granularity === 'week' ? 'Weekly' : 'Monthly'} buckets · estimates in{' '}
                      {unitLabel(data.estimate_unit)} · total{' '}
                      {formatLoad(data.estimate_total, data.estimate_unit)} across {data.open_tasks}{' '}
                      assignment(s)
                    </p>
                  </div>
                  {data.rows_truncated ? (
                    <Badge variant="warning">Showing the first 200 assignees</Badge>
                  ) : null}
                </div>
                {data.rows.length === 0 ? (
                  <EmptyState
                    title="No people in this scope"
                    description="Adjust the filters or add project/workspace members to plan capacity."
                  />
                ) : (
                  <section className="overflow-x-auto" aria-label="Workload grid">
                    <table className="w-full min-w-160 text-small">
                      <caption className="sr-only">
                        Workload by assignee and {data.granularity}
                      </caption>
                      <thead>
                        <tr className="text-left text-caption uppercase text-fg-muted">
                          <th scope="col" className="py-2 pe-3 font-medium">
                            Assignee
                          </th>
                          {data.rows[0]?.buckets.map((bucket) => (
                            <th key={bucket.start} scope="col" className="py-2 pe-3 font-medium">
                              <span className="block normal-case">{bucket.start}</span>
                              <span className="block normal-case text-fg-muted">
                                to {bucket.end}
                              </span>
                            </th>
                          ))}
                          <th scope="col" className="py-2 font-medium">
                            Total
                          </th>
                        </tr>
                      </thead>
                      <tbody>
                        {data.rows.map((row) => {
                          const rowKey = row.user_id ?? 'unassigned';
                          const isDropTarget =
                            row.user_id !== null &&
                            dragTask !== null &&
                            dragOverUser === row.user_id;
                          return (
                            <tr
                              key={rowKey}
                              className={
                                'border-t border-border align-top' +
                                (isDropTarget ? ' bg-accent-50' : '') +
                                (row.over_capacity ? ' bg-danger-50' : '')
                              }
                              onDragOver={(event) => {
                                if (row.user_id === null || dragTask === null) return;
                                event.preventDefault();
                                event.dataTransfer.dropEffect = 'move';
                                setDragOverUser(row.user_id);
                              }}
                              onDragLeave={() => {
                                if (dragOverUser === row.user_id) setDragOverUser(null);
                              }}
                              onDrop={(event) => {
                                event.preventDefault();
                                setDragOverUser(null);
                                if (row.user_id === null || dragTask === null) return;
                                const dropped = dragTask;
                                setDragTask(null);
                                runReassign(dropped, row.user_id);
                              }}
                            >
                              <th
                                scope="row"
                                className="min-w-40 py-2 pe-3 text-left font-normal text-fg"
                              >
                                <span className="flex flex-wrap items-center gap-2">
                                  <span className="font-medium">{row.display_name}</span>
                                  {row.over_capacity ? (
                                    <Badge variant="warning">
                                      <AlertTriangle size={12} aria-hidden="true" /> Over capacity
                                    </Badge>
                                  ) : null}
                                </span>
                                <span className="mt-1 block text-caption text-fg-muted">
                                  {row.user_id === null
                                    ? 'No assignee'
                                    : 'Weekly capacity: ' +
                                      formatLoad(row.weekly_capacity ?? 0, data.estimate_unit) +
                                      (row.is_override ? ' (custom)' : '')}
                                </span>
                                {data.can_manage &&
                                row.user_id !== null &&
                                capacityByUser.has(row.user_id) ? (
                                  <Button
                                    type="button"
                                    variant="ghost"
                                    size="xs"
                                    className="mt-1 touch-target"
                                    aria-label={`Edit capacity for ${row.display_name}`}
                                    onClick={() => setCapacityTarget(row)}
                                  >
                                    Edit capacity
                                  </Button>
                                ) : null}
                              </th>
                              {row.buckets.map((bucket) => {
                                const tasks = bucket.tasks ?? [];
                                return (
                                  <td key={bucket.start} className="min-w-40 py-2 pe-3 align-top">
                                    <div className="flex flex-wrap items-center gap-1">
                                      <span
                                        className={
                                          'tabular-nums ' +
                                          (bucket.over_capacity
                                            ? 'font-semibold text-danger-700'
                                            : '')
                                        }
                                      >
                                        {formatLoad(bucket.estimate_total, data.estimate_unit)}
                                        {row.user_id === null
                                          ? ''
                                          : ` / ${formatLoad(bucket.capacity, data.estimate_unit)}`}
                                      </span>
                                      {bucket.over_capacity ? (
                                        <Badge variant="danger">Over capacity</Badge>
                                      ) : null}
                                    </div>
                                    {row.user_id !== null ? (
                                      <div
                                        className="mt-1 h-1.5 w-full max-w-36 overflow-hidden rounded-full bg-bg-muted"
                                        aria-hidden="true"
                                      >
                                        <div
                                          className={
                                            'h-full rounded-full ' +
                                            (bucket.over_capacity
                                              ? 'bg-danger-500'
                                              : 'bg-accent-500')
                                          }
                                          style={{
                                            width: `${overCapacityPercent(
                                              bucket.estimate_total,
                                              bucket.capacity,
                                            )}%`,
                                          }}
                                        />
                                      </div>
                                    ) : null}
                                    <p className="mt-1 text-caption text-fg-muted">
                                      {bucket.open_tasks} open
                                      {bucket.overdue_tasks > 0
                                        ? `, ${bucket.overdue_tasks} overdue`
                                        : ''}
                                    </p>
                                    {tasks.length > 0 ? (
                                      <ul className="mt-1 space-y-1">
                                        {tasks.map((task) => (
                                          <li key={task.id}>
                                            <button
                                              type="button"
                                              draggable
                                              onDragStart={(
                                                event: DragEvent<HTMLButtonElement>,
                                              ) => {
                                                setDragTask(task);
                                                event.dataTransfer.effectAllowed = 'move';
                                                event.dataTransfer.setData(
                                                  'text/plain',
                                                  String(task.id),
                                                );
                                              }}
                                              onDragEnd={() => {
                                                setDragTask(null);
                                                setDragOverUser(null);
                                              }}
                                              onClick={() => setReassignTarget(task)}
                                              title={`${task.key} ${task.title}`}
                                              className="focus-ring flex w-full max-w-48 cursor-grab items-center gap-1 rounded border border-border bg-bg-surface px-1.5 py-1 text-left text-caption hover:bg-bg-muted"
                                            >
                                              <GripVertical size={12} aria-hidden="true" />
                                              <span className="font-mono">{task.key}</span>
                                              <span className="truncate">{task.title}</span>
                                              <span className="sr-only"> (reassign)</span>
                                            </button>
                                          </li>
                                        ))}
                                      </ul>
                                    ) : null}
                                    {bucket.tasks_truncated ? (
                                      <p className="mt-1 text-caption text-fg-muted">
                                        +{bucket.tasks_total - tasks.length} more (bounded list)
                                      </p>
                                    ) : null}
                                  </td>
                                );
                              })}
                              <td className="py-2 align-top">
                                <span className="tabular-nums font-medium">
                                  {formatLoad(row.estimate_total, data.estimate_unit)}
                                  {row.user_id === null
                                    ? ''
                                    : ` / ${formatLoad(row.capacity_total, data.estimate_unit)}`}
                                </span>
                                {row.over_capacity ? (
                                  <Badge variant="warning" className="ms-1">
                                    Over capacity
                                  </Badge>
                                ) : null}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </section>
                )}
                <p className="text-caption text-fg-muted">
                  Open tasks with due dates in {formatPeriod(data.date_from, data.date_to)}; a
                  shared task credits each assignee. Drag a task onto another assignee row or click
                  it to reassign. Weekly capacity is prorated by bucket days.
                </p>
              </Card>
            </>
          )}
        </div>
      )}

      {reassignTarget !== null && data !== undefined ? (
        <ReassignDialog
          task={reassignTarget}
          rows={data.rows}
          unit={data.estimate_unit}
          pending={reassign.isPending}
          onClose={() => setReassignTarget(null)}
          onSubmit={(userId) => runReassign(reassignTarget, userId)}
        />
      ) : null}
      {capacityTarget !== null && capacityTarget.user_id !== null ? (
        <CapacityDialog
          row={capacityTarget}
          capacity={capacityByUser.get(capacityTarget.user_id)}
          unit={data?.estimate_unit ?? 'points'}
          defaultCapacity={data?.default_weekly_capacity ?? 40}
          pending={setCapacity.isPending || clearCapacity.isPending}
          onClose={() => setCapacityTarget(null)}
          onSave={(weeklyCapacity, version) => {
            if (capacityTarget.user_id === null) return;
            setCapacity.mutate(
              {
                userId: capacityTarget.user_id,
                payload: {
                  weekly_capacity: weeklyCapacity,
                  ...(version === null ? {} : { version }),
                },
              },
              {
                onSuccess: () => {
                  setCapacityTarget(null);
                  toast.success('Capacity saved');
                },
                onError: (error) => {
                  if (handleVersionConflict(error, 'Capacity')) {
                    setCapacityTarget(null);
                    return;
                  }
                  toast.error(errorMessage(error, 'Could not save capacity.'));
                },
              },
            );
          }}
          onClear={(version) => {
            if (capacityTarget.user_id === null) return;
            clearCapacity.mutate(
              { userId: capacityTarget.user_id, version },
              {
                onSuccess: () => {
                  setCapacityTarget(null);
                  toast.success('Capacity override cleared');
                },
                onError: (error) => {
                  if (handleVersionConflict(error, 'Capacity')) {
                    setCapacityTarget(null);
                    return;
                  }
                  toast.error(errorMessage(error, 'Could not clear capacity.'));
                },
              },
            );
          }}
        />
      ) : null}
    </PageLayout>
  );
}

export default WorkloadPage;
