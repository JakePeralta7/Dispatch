import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  Dialog,
  EmptyState,
  ErrorState,
  FormField,
  Meter,
  PageLayout,
  SelectField,
  Skeleton,
} from '@ui';
import { Link2, Pencil, Plus, Trash2, Unlink } from 'lucide-react';
import { type FormEvent, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import type { GoalKind, GoalProgressMode, GoalStatus } from '../api/hooks';
import {
  fetchTaskByKey,
  type GoalRead,
  type GoalSummaryRead,
  useCreateGoal,
  useDeleteGoal,
  useGoal,
  useGoals,
  useLinkGoalProject,
  useLinkGoalTask,
  useMyProjects,
  useProjectTasksForLink,
  useUnlinkGoalProject,
  useUnlinkGoalTask,
  useUpdateGoal,
  useWorkspaceMembers,
  useWorkspaces,
} from '../api/hooks';
import {
  GOAL_KIND_LABELS,
  GOAL_KINDS,
  GOAL_PROGRESS_MODE_LABELS,
  GOAL_PROGRESS_MODES,
  GOAL_STATUS_LABELS,
  GOAL_STATUSES,
  goalStatusTone,
  groupGoals,
  HEALTH_LABELS,
  healthTone,
  progressDescription,
} from '../features/goals';

const STATUS_OPTIONS = GOAL_STATUSES.map((value) => ({
  value,
  label: GOAL_STATUS_LABELS[value] ?? value,
}));
const KIND_OPTIONS = GOAL_KINDS.map((value) => ({
  value,
  label: GOAL_KIND_LABELS[value] ?? value,
}));
const MODE_OPTIONS = GOAL_PROGRESS_MODES.map((value) => ({
  value,
  label: GOAL_PROGRESS_MODE_LABELS[value] ?? value,
}));

interface GoalFormProps {
  workspaceId: number;
  goal: GoalRead | null;
  objectives: GoalSummaryRead[];
  projects: { id: number; name: string }[];
  members: { user_id: number; display_name: string }[];
  onClose: () => void;
}

function GoalFormDialog({
  workspaceId,
  goal,
  objectives,
  projects,
  members,
  onClose,
}: GoalFormProps) {
  const createGoal = useCreateGoal(workspaceId);
  const updateGoal = useUpdateGoal(goal?.id ?? -1);
  const [title, setTitle] = useState(goal?.title ?? '');
  const [description, setDescription] = useState(goal?.description ?? '');
  const [kind, setKind] = useState<GoalKind>(goal?.kind ?? 'objective');
  const [parentId, setParentId] = useState(goal?.parent_goal_id ? String(goal.parent_goal_id) : '');
  const [ownerId, setOwnerId] = useState(goal ? String(goal.owner_id) : '');
  const [status, setStatus] = useState<GoalStatus>(goal?.status ?? 'not_started');
  const [progressMode, setProgressMode] = useState<GoalProgressMode>(
    goal?.progress_mode ?? 'manual',
  );
  const [progress, setProgress] = useState(String(goal?.progress ?? 0));
  const [projectIds, setProjectIds] = useState<number[]>([]);
  const pending = createGoal.isPending || updateGoal.isPending;
  const parentOptions = objectives.filter((item) => item.id !== goal?.id);

  const toggleProject = (projectId: number) =>
    setProjectIds((current) =>
      current.includes(projectId)
        ? current.filter((id) => id !== projectId)
        : [...current, projectId],
    );

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = title.trim();
    if (trimmed === '') return;
    const trimmedDescription = description.trim();
    const base = {
      title: trimmed,
      description: trimmedDescription === '' ? null : trimmedDescription,
      kind,
      parent_goal_id: kind === 'key_result' && parentId !== '' ? Number(parentId) : null,
      ...(ownerId !== '' ? { owner_id: Number(ownerId) } : {}),
      status,
      progress_mode: progressMode,
    };
    // The API rejects progress writes in rollup modes (progress_mode != manual),
    // so the PATCH/POST payload omits progress unless the goal is manual.
    const manualProgress = Math.min(100, Math.max(0, Math.round(Number(progress) || 0)));
    const progressPayload = progressMode === 'manual' ? { progress: manualProgress } : {};
    const onError = (error: unknown) =>
      toast.error(errorMessage(error, 'Could not save the goal.'));
    if (goal === null) {
      createGoal.mutate(
        {
          ...base,
          ...progressPayload,
          project_ids: projectIds,
        },
        {
          onSuccess: () => {
            toast.success('Goal created');
            onClose();
          },
          onError,
        },
      );
      return;
    }
    updateGoal.mutate(
      { ...base, ...progressPayload, version: goal.version },
      {
        onSuccess: () => {
          toast.success('Goal updated');
          onClose();
        },
        onError,
      },
    );
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title={goal === null ? 'New goal' : 'Edit goal'}
      description="Objectives group key results; progress can be manual or rolled up from linked projects/tasks."
    >
      <form onSubmit={submit} className="space-y-4" noValidate>
        <FormField
          id="goal-title"
          label="Title"
          value={title}
          onChange={setTitle}
          required
          autoComplete="off"
        />
        <FormField
          id="goal-description"
          label="Description"
          value={description}
          onChange={setDescription}
          type="textarea"
          autoComplete="off"
        />
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField
            id="goal-kind"
            label="Kind"
            value={kind}
            onChange={(value) => setKind(value as GoalKind)}
            options={KIND_OPTIONS}
          />
          <SelectField
            id="goal-status"
            label="Status"
            value={status}
            onChange={(value) => setStatus(value as GoalStatus)}
            options={STATUS_OPTIONS}
          />
        </div>
        {kind === 'key_result' ? (
          <SelectField
            id="goal-parent"
            label="Parent objective"
            value={parentId}
            onChange={setParentId}
            options={[
              { value: '', label: 'No parent objective' },
              ...parentOptions.map((objective) => ({
                value: String(objective.id),
                label: objective.title,
              })),
            ]}
          />
        ) : null}
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField
            id="goal-owner"
            label="Owner"
            value={ownerId}
            onChange={setOwnerId}
            options={[
              { value: '', label: 'Me' },
              ...members.map((member) => ({
                value: String(member.user_id),
                label: member.display_name,
              })),
            ]}
          />
          <SelectField
            id="goal-progress-mode"
            label="Progress source"
            value={progressMode}
            onChange={(value) => setProgressMode(value as GoalProgressMode)}
            options={MODE_OPTIONS}
          />
        </div>
        {progressMode === 'manual' ? (
          <FormField
            id="goal-progress"
            label="Progress (%)"
            value={progress}
            onChange={setProgress}
            type="number"
            min={0}
          />
        ) : (
          <p className="text-caption text-fg-muted">
            {GOAL_PROGRESS_MODE_LABELS[progressMode] ?? 'Progress is computed from visible links.'}
          </p>
        )}
        {goal === null ? (
          <fieldset className="space-y-2 rounded-md border border-border p-3">
            <legend className="px-1 text-label font-medium text-fg-muted">
              Link projects (optional)
            </legend>
            {projects.length === 0 ? (
              <p className="text-caption text-fg-muted">No visible projects to link.</p>
            ) : (
              <div className="grid gap-2 sm:grid-cols-2">
                {projects.map((project) => (
                  <label key={project.id} className="flex items-center gap-2 text-small text-fg">
                    <input
                      type="checkbox"
                      className="size-4 rounded border-border"
                      checked={projectIds.includes(project.id)}
                      onChange={() => toggleProject(project.id)}
                    />
                    {project.name}
                  </label>
                ))}
              </div>
            )}
          </fieldset>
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
            disabled={title.trim() === ''}
          >
            {goal === null ? 'Create goal' : 'Save goal'}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

interface DetailProps {
  goalId: number;
  projects: { id: number; name: string }[];
  onEdit: (goal: GoalRead) => void;
  onDeleted: () => void;
}

function GoalDetailPanel({ goalId, projects, onEdit, onDeleted }: DetailProps) {
  const goal = useGoal(goalId);
  const linkProject = useLinkGoalProject(goalId);
  const unlinkProject = useUnlinkGoalProject(goalId);
  const linkTask = useLinkGoalTask(goalId);
  const unlinkTask = useUnlinkGoalTask(goalId);
  const deleteGoal = useDeleteGoal();
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [projectId, setProjectId] = useState('');
  const [taskProjectId, setTaskProjectId] = useState('');
  const [taskId, setTaskId] = useState('');
  const [taskKey, setTaskKey] = useState('');
  const tasks = useProjectTasksForLink(taskProjectId === '' ? null : Number(taskProjectId));

  useEffect(() => {
    setTaskId('');
    setTaskKey('');
  }, []);

  if (goal.isLoading) return <Skeleton lines={5} />;
  if (goal.isError) {
    return (
      <ErrorState
        error={goal.error}
        title="Unable to load this goal"
        onRetry={() => void goal.refetch()}
      />
    );
  }
  const detail = goal.data;
  if (detail === undefined) return null;
  const linkedProjects = detail.linked_projects ?? [];
  const linkedTasks = detail.linked_tasks ?? [];
  const linkedProjectIds = new Set(linkedProjects.map((project) => project.id));
  const linkableProjects = projects.filter((project) => !linkedProjectIds.has(project.id));
  const linkedTaskIds = new Set(linkedTasks.map((task) => task.id));
  const linkableTasks = (tasks.data?.items ?? []).filter((task) => !linkedTaskIds.has(task.id));

  const linkProjectNow = () => {
    if (projectId === '') return;
    linkProject.mutate(Number(projectId), {
      onSuccess: () => {
        setProjectId('');
        toast.success('Project linked');
      },
      onError: (error) => toast.error(errorMessage(error, 'Could not link the project.')),
    });
  };

  const linkTaskNow = () => {
    if (taskId === '') return;
    linkTask.mutate(Number(taskId), {
      onSuccess: () => {
        setTaskId('');
        toast.success('Task linked');
      },
      onError: (error) => toast.error(errorMessage(error, 'Could not link the task.')),
    });
  };

  const linkTaskByKey = async () => {
    const key = taskKey.trim();
    if (taskProjectId === '' || key === '') return;
    try {
      const resolved = await fetchTaskByKey(Number(taskProjectId), key);
      linkTask.mutate(resolved.id, {
        onSuccess: () => {
          setTaskKey('');
          setTaskId('');
          toast.success('Task linked');
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not link the task.')),
      });
    } catch (error) {
      toast.error(errorMessage(error, 'Could not find that task in this project.'));
    }
  };

  return (
    <Card className="space-y-4 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-lg font-semibold text-fg">{detail.title}</h3>
            <Badge variant="neutral">{GOAL_KIND_LABELS[detail.kind] ?? detail.kind}</Badge>
            <Badge variant={goalStatusTone(detail.status)}>
              {GOAL_STATUS_LABELS[detail.status] ?? detail.status}
            </Badge>
          </div>
          {detail.description ? (
            <p className="text-small text-fg-muted">{detail.description}</p>
          ) : null}
          <p className="text-caption text-fg-muted">
            Owned by {detail.owner_display_name ?? 'Unknown'}
            {detail.can_write ? '' : ' · read-only'}
          </p>
        </div>
        {detail.can_write ? (
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="secondary"
              className="touch-target"
              onClick={() => onEdit(detail)}
            >
              <Pencil size={14} aria-hidden="true" /> Edit goal
            </Button>
            <Button
              type="button"
              variant="danger-outline"
              className="touch-target"
              onClick={() => setDeleteOpen(true)}
            >
              <Trash2 size={14} aria-hidden="true" /> Delete goal
            </Button>
          </div>
        ) : null}
      </div>

      <div className="space-y-1">
        <Meter
          label="Progress"
          value={detail.progress}
          max={100}
          tone={
            detail.status === 'off_track'
              ? 'danger'
              : detail.status === 'at_risk'
                ? 'warning'
                : 'info'
          }
          showValue
        />
        <p className="text-caption text-fg-muted">{progressDescription(detail)}</p>
      </div>

      <section className="space-y-2" aria-labelledby="goal-linked-projects">
        <h4 id="goal-linked-projects" className="text-base font-semibold text-fg">
          Linked projects ({linkedProjects.length})
        </h4>
        {linkedProjects.length === 0 ? (
          <p className="text-small text-fg-muted">No linked projects visible.</p>
        ) : (
          <ul className="space-y-2">
            {linkedProjects.map((project) => (
              <li
                key={project.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border px-3 py-2 text-small"
              >
                <span className="min-w-0">
                  <span className="font-medium text-fg">{project.name}</span>{' '}
                  <span className="text-fg-muted">
                    {project.key_prefix} · {project.completion_percent}% complete ·{' '}
                    {project.overdue_tasks} overdue
                  </span>{' '}
                  <Badge variant={healthTone(project.health)}>
                    {HEALTH_LABELS[project.health] ?? project.health}
                  </Badge>
                </span>
                {detail.can_write ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="touch-target"
                    aria-label={`Unlink project ${project.name}`}
                    onClick={() =>
                      unlinkProject.mutate(project.id, {
                        onSuccess: () => toast.success('Project unlinked'),
                        onError: (error) =>
                          toast.error(errorMessage(error, 'Could not unlink the project.')),
                      })
                    }
                  >
                    <Unlink size={14} aria-hidden="true" /> Unlink
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        {detail.can_write && linkableProjects.length > 0 ? (
          <div className="flex flex-wrap items-end gap-2">
            <div className="min-w-48 flex-1">
              <SelectField
                id="goal-link-project"
                label="Add project"
                value={projectId}
                onChange={setProjectId}
                options={[
                  { value: '', label: 'Choose a project…' },
                  ...linkableProjects.map((project) => ({
                    value: String(project.id),
                    label: project.name,
                  })),
                ]}
              />
            </div>
            <Button
              type="button"
              className="touch-target"
              onClick={linkProjectNow}
              disabled={projectId === ''}
              loading={linkProject.isPending}
            >
              <Link2 size={14} aria-hidden="true" /> Link project
            </Button>
          </div>
        ) : null}
      </section>

      <section className="space-y-2" aria-labelledby="goal-linked-tasks">
        <h4 id="goal-linked-tasks" className="text-base font-semibold text-fg">
          Linked tasks ({linkedTasks.length})
        </h4>
        {linkedTasks.length === 0 ? (
          <p className="text-small text-fg-muted">No linked tasks visible.</p>
        ) : (
          <ul className="space-y-2">
            {linkedTasks.map((task) => (
              <li
                key={task.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border px-3 py-2 text-small"
              >
                <span className="min-w-0">
                  <span className="font-mono text-caption text-fg-muted">{task.key}</span>{' '}
                  <span className="font-medium text-fg">{task.title}</span>{' '}
                  <Badge variant={task.completed ? 'success' : 'neutral'}>
                    {task.completed ? 'Done' : task.status_name}
                  </Badge>
                </span>
                {detail.can_write ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="touch-target"
                    aria-label={`Unlink task ${task.key}`}
                    onClick={() =>
                      unlinkTask.mutate(task.id, {
                        onSuccess: () => toast.success('Task unlinked'),
                        onError: (error) =>
                          toast.error(errorMessage(error, 'Could not unlink the task.')),
                      })
                    }
                  >
                    <Unlink size={14} aria-hidden="true" /> Unlink
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        {detail.can_write && projects.length > 0 ? (
          <div className="grid gap-2 sm:grid-cols-3">
            <SelectField
              id="goal-task-project"
              label="Project for task"
              value={taskProjectId}
              onChange={(value) => {
                setTaskProjectId(value);
                setTaskId('');
                setTaskKey('');
              }}
              options={[
                { value: '', label: 'Choose a project…' },
                ...projects.map((project) => ({
                  value: String(project.id),
                  label: project.name,
                })),
              ]}
            />
            <SelectField
              id="goal-link-task"
              label="Add task"
              value={taskId}
              onChange={setTaskId}
              disabled={taskProjectId === ''}
              options={[
                {
                  value: '',
                  label: taskProjectId === '' ? 'Pick a project first' : 'Choose a task…',
                },
                ...linkableTasks.map((task) => ({
                  value: String(task.id),
                  label: `${task.key} · ${task.title}`,
                })),
              ]}
            />
            <div className="flex items-end">
              <Button
                type="button"
                className="touch-target"
                onClick={linkTaskNow}
                disabled={taskId === ''}
                loading={linkTask.isPending}
              >
                <Link2 size={14} aria-hidden="true" /> Link task
              </Button>
            </div>
            <div className="min-w-48 flex-1">
              <FormField
                id="goal-task-key"
                label="Or link by task key"
                value={taskKey}
                onChange={setTaskKey}
                placeholder="OPS-123"
                autoComplete="off"
              />
            </div>
            <div className="flex items-end">
              <Button
                type="button"
                variant="secondary"
                className="touch-target"
                onClick={() => void linkTaskByKey()}
                disabled={taskProjectId === '' || taskKey.trim() === ''}
                loading={linkTask.isPending}
              >
                <Link2 size={14} aria-hidden="true" /> Link by key
              </Button>
            </div>
          </div>
        ) : null}
      </section>

      <ConfirmDialog
        open={deleteOpen}
        title="Delete this goal?"
        description={`"${detail.title}" and its links are removed. This cannot be undone.`}
        confirmLabel="Delete goal"
        loading={deleteGoal.isPending}
        onCancel={() => setDeleteOpen(false)}
        onConfirm={() =>
          deleteGoal.mutate(detail.id, {
            onSuccess: () => {
              setDeleteOpen(false);
              toast.success('Goal deleted');
              onDeleted();
            },
            onError: (error) => toast.error(errorMessage(error, 'Could not delete the goal.')),
          })
        }
      />
    </Card>
  );
}

function GoalRow({
  goal,
  onSelect,
  selected,
}: {
  goal: GoalSummaryRead;
  onSelect: (id: number) => void;
  selected: boolean;
}) {
  return (
    <Card className={`space-y-2 p-3 ${selected ? 'ring-2 ring-accent-500' : ''}`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium text-fg">{goal.title}</span>
            <Badge variant={goalStatusTone(goal.status)}>
              {GOAL_STATUS_LABELS[goal.status] ?? goal.status}
            </Badge>
            <Badge variant="neutral">{GOAL_KIND_LABELS[goal.kind] ?? goal.kind}</Badge>
          </div>
          <p className="text-caption text-fg-muted">
            {progressDescription(goal)}
            {goal.owner_display_name ? ` · ${goal.owner_display_name}` : ''}
          </p>
        </div>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          className="touch-target"
          aria-label={`Details for ${goal.title}`}
          onClick={() => onSelect(goal.id)}
        >
          Details
        </Button>
      </div>
      <Meter
        label="Progress"
        value={goal.progress}
        max={100}
        tone={
          goal.status === 'off_track' ? 'danger' : goal.status === 'at_risk' ? 'warning' : 'info'
        }
        showValue
      />
    </Card>
  );
}

export function GoalsPage() {
  const workspaces = useWorkspaces();
  const projects = useMyProjects();
  const [searchParams, setSearchParams] = useSearchParams();
  const workspaceItems = workspaces.data?.items ?? [];
  const parsedWorkspace = Number(searchParams.get('workspace'));
  const workspaceId =
    Number.isInteger(parsedWorkspace) && parsedWorkspace > 0
      ? parsedWorkspace
      : (workspaceItems[0]?.id ?? null);
  const kindParam = searchParams.get('kind') ?? '';
  const kindFilter = (GOAL_KINDS as readonly string[]).includes(kindParam) ? kindParam : '';
  const statusParam = searchParams.get('status') ?? '';
  const statusFilter = (GOAL_STATUSES as readonly string[]).includes(statusParam)
    ? statusParam
    : '';
  const parsedGoal = Number(searchParams.get('goal'));
  const selectedGoalId = Number.isInteger(parsedGoal) && parsedGoal > 0 ? parsedGoal : null;
  const workspaceVisible = workspaceItems.some((item) => item.id === workspaceId);
  const members = useWorkspaceMembers(workspaceId, workspaceVisible);
  const goals = useGoals(workspaceId, {
    kind: kindFilter as GoalKind | '',
    status: statusFilter as GoalStatus | '',
  });
  const [formGoal, setFormGoal] = useState<GoalRead | null | 'create'>(null);
  const objectivesQuery = useGoals(workspaceId, { kind: 'objective' }, formGoal !== null);
  const workspaceProjects = (projects.data?.items ?? []).filter(
    (project) => project.workspace_id === workspaceId && project.role !== 'viewer',
  );
  const visibleMembers = (members.data?.items ?? [])
    .filter((member) => member.role !== 'viewer')
    .map((member) => ({
      user_id: member.user_id,
      display_name: member.display_name,
    }));
  const grouped = groupGoals(goals.data?.items ?? []);
  const ungrouped = grouped.keyResults.get(null) ?? [];
  const objectives = objectivesQuery.data?.items ?? grouped.objectives;
  const updateUrl = (updates: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(updates)) {
      if (value === null || value === '') next.delete(key);
      else next.set(key, value);
    }
    setSearchParams(next, { replace: true });
  };
  const setSelectedGoalId = (id: number | null) =>
    updateUrl({ goal: id === null ? null : String(id) });

  return (
    <PageLayout
      maxWidth="xl"
      title="Goals & OKRs"
      subtitle="Objectives and key results with manual or linked-project/task progress."
      actions={
        <Button
          type="button"
          className="touch-target"
          onClick={() => setFormGoal('create')}
          disabled={workspaceId === null}
        >
          <Plus size={16} aria-hidden="true" /> New goal
        </Button>
      }
    >
      {workspaces.isLoading ? (
        <Skeleton lines={3} />
      ) : workspaces.isError ? (
        <ErrorState
          error={workspaces.error}
          title="Unable to load workspaces"
          onRetry={() => void workspaces.refetch()}
        />
      ) : workspaceItems.length === 0 ? (
        <EmptyState
          title="No workspaces yet"
          description="Create a project first; goals live inside a workspace."
        />
      ) : (
        <div className="space-y-5">
          <div className="grid gap-3 sm:grid-cols-3">
            <SelectField
              id="goals-workspace"
              label="Workspace"
              value={String(workspaceId ?? '')}
              onChange={(value) => updateUrl({ workspace: value, goal: null })}
              options={workspaceItems.map((item) => ({
                value: String(item.id),
                label: item.name,
              }))}
            />
            <SelectField
              id="goals-kind-filter"
              label="Kind"
              value={kindFilter}
              onChange={(value) => updateUrl({ kind: value || null, goal: null })}
              options={[{ value: '', label: 'All kinds' }, ...KIND_OPTIONS]}
            />
            <SelectField
              id="goals-status-filter"
              label="Status"
              value={statusFilter}
              onChange={(value) => updateUrl({ status: value || null, goal: null })}
              options={[{ value: '', label: 'All statuses' }, ...STATUS_OPTIONS]}
            />
          </div>

          <div className="grid gap-5 lg:grid-cols-5">
            <div className="space-y-4 lg:col-span-3">
              {goals.isLoading ? (
                <Skeleton lines={4} />
              ) : goals.isError ? (
                <ErrorState
                  error={goals.error}
                  title="Unable to load goals"
                  onRetry={() => void goals.refetch()}
                />
              ) : grouped.objectives.length === 0 && ungrouped.length === 0 ? (
                <EmptyState
                  title="No goals yet"
                  description="Create an objective, then add key results under it."
                />
              ) : (
                <>
                  {grouped.objectives.map((objective) => {
                    const results = grouped.keyResults.get(objective.id) ?? [];
                    return (
                      <section key={objective.id} className="space-y-2">
                        <GoalRow
                          goal={objective}
                          onSelect={setSelectedGoalId}
                          selected={objective.id === selectedGoalId}
                        />
                        {results.length > 0 ? (
                          <div className="space-y-2 border-s-2 border-border ps-3">
                            {results.map((result) => (
                              <GoalRow
                                key={result.id}
                                goal={result}
                                onSelect={setSelectedGoalId}
                                selected={result.id === selectedGoalId}
                              />
                            ))}
                          </div>
                        ) : null}
                      </section>
                    );
                  })}
                  {ungrouped.length > 0 ? (
                    <section className="space-y-2">
                      <h2 className="text-base font-semibold text-fg">
                        Key results without an objective
                      </h2>
                      {ungrouped.map((result) => (
                        <GoalRow
                          key={result.id}
                          goal={result}
                          onSelect={setSelectedGoalId}
                          selected={result.id === selectedGoalId}
                        />
                      ))}
                    </section>
                  ) : null}
                </>
              )}
            </div>
            <div className="space-y-3 lg:col-span-2">
              {selectedGoalId === null ? (
                <Card className="p-4 text-small text-fg-muted">
                  Select a goal to see its details and linked projects/tasks.
                </Card>
              ) : (
                <GoalDetailPanel
                  goalId={selectedGoalId}
                  projects={workspaceProjects.map((project) => ({
                    id: project.id,
                    name: project.name,
                  }))}
                  onEdit={(detail) => setFormGoal(detail)}
                  onDeleted={() => setSelectedGoalId(null)}
                />
              )}
            </div>
          </div>
        </div>
      )}

      {formGoal !== null && workspaceId !== null ? (
        <GoalFormDialog
          key={formGoal === 'create' ? 'create' : formGoal.id}
          workspaceId={workspaceId}
          goal={formGoal === 'create' ? null : formGoal}
          objectives={objectives}
          projects={workspaceProjects.map((project) => ({
            id: project.id,
            name: project.name,
          }))}
          members={visibleMembers}
          onClose={() => setFormGoal(null)}
        />
      ) : null}
    </PageLayout>
  );
}
