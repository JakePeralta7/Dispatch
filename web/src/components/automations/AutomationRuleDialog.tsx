import { Alert, Badge, Button, Dialog, FormField, SelectField } from '@ui';
import { useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type AutomationAction,
  type AutomationCondition,
  type AutomationRuleRead,
  useAutomationCatalog,
  useCreateAutomationRule,
  useDryRunAutomationRule,
  useProject,
  useProjectBoards,
  useProjectCustomFields,
  useProjectMembers,
  useProjectStatuses,
  useUpdateAutomationRule,
  useWebhooks,
  useWorkspaceTags,
} from '../../api/hooks';
import {
  ACTION_OPTIONS,
  type AutomationTrigger,
  CONDITION_FIELD_OPTIONS,
  conditionValueKind,
  defaultAction,
  defaultCondition,
  draftFromRule,
  emptyDraft,
  normalizeCondition,
  OPERATOR_OPTIONS,
  PRIORITY_OPTIONS,
  parseIdList,
  type RuleDraft,
  scorePercent,
  TRIGGER_OPTIONS,
  validateDraft,
} from '../../features/automations';

export interface AutomationRuleDialogProps {
  projectId: number;
  rule: AutomationRuleRead | null;
  onClose: () => void;
}

const fieldClass =
  'w-full rounded-md border border-border bg-bg-surface px-3 py-2 text-small text-fg';

function move<T>(items: T[], index: number, delta: number): T[] {
  const target = index + delta;
  if (target < 0 || target >= items.length) return items;
  const next = [...items];
  const [item] = next.splice(index, 1);
  next.splice(target, 0, item);
  return next;
}

/**
 * Automation rule builder (EAB-91): trigger, AND/OR conditions, ordered
 * actions with reordering, client-side validation, enable flag and run-as
 * selection. For a saved rule it also simulates: the dry-run endpoint scores
 * every condition and validates the action plan without writing.
 */
export function AutomationRuleDialog({ projectId, rule, onClose }: AutomationRuleDialogProps) {
  const project = useProject(projectId);
  const workspaceId = project.data?.workspace_id ?? null;
  const catalog = useAutomationCatalog();
  const statuses = useProjectStatuses(projectId);
  const members = useProjectMembers(projectId);
  const boards = useProjectBoards(projectId);
  const fields = useProjectCustomFields(projectId);
  const tags = useWorkspaceTags(workspaceId);
  const webhooks = useWebhooks(projectId, true);
  const createRule = useCreateAutomationRule(projectId);
  const updateRule = useUpdateAutomationRule(projectId);
  const dryRun = useDryRunAutomationRule(rule?.id ?? -1);
  const [draft, setDraft] = useState<RuleDraft>(() =>
    rule === null ? emptyDraft() : draftFromRule(rule),
  );
  const [errors, setErrors] = useState<string[]>([]);
  const [taskId, setTaskId] = useState('');
  const [serverError, setServerError] = useState<string | null>(null);

  const statusOptions = (statuses.data?.items ?? []).map((status) => ({
    value: String(status.id),
    label: status.name,
  }));
  const memberOptions = (members.data?.items ?? []).map((member) => ({
    value: String(member.user_id),
    label: member.display_name,
  }));
  const boardOptions = (boards.data?.items ?? []).map((board) => ({
    value: String(board.id),
    label: board.name,
  }));
  const tagOptions = (tags.data?.items ?? []).map((tag) => ({
    value: String(tag.id),
    label: tag.name,
  }));
  const webhookOptions = (webhooks.data?.items ?? []).map((webhook) => ({
    value: String(webhook.id),
    label: webhook.url,
  }));
  const fieldOptions = (fields.data?.items ?? []).map((item) => ({
    value: item.field.name,
    label: item.field.name,
  }));

  const updateCondition = (index: number, patch: Partial<AutomationCondition>) => {
    setDraft((current) => ({
      ...current,
      conditions: current.conditions.map((item, itemIndex) =>
        itemIndex === index ? { ...item, ...patch } : item,
      ),
    }));
  };

  const conditionOptions = (field: string): { value: string; label: string }[] | null => {
    switch (field) {
      case 'status':
        return statusOptions;
      case 'assignee':
      case 'co_assignee':
        return memberOptions;
      case 'tags':
        return tagOptions;
      case 'priority':
        return PRIORITY_OPTIONS.map((value) => ({ value, label: value }));
      case 'category':
        return [
          { value: 'todo', label: 'To do' },
          { value: 'in_progress', label: 'In progress' },
          { value: 'done', label: 'Done' },
        ];
      default:
        return null;
    }
  };

  const conditionValueEditor = (condition: AutomationCondition, index: number) => {
    const kind = conditionValueKind(condition);
    const options = conditionOptions(condition.field);
    if (kind === 'int_list' || kind === 'str_list') {
      const selected = Array.isArray(condition.value) ? condition.value.map(String) : [];
      return (
        <label className="text-small">
          <span className="mb-1 block font-medium text-fg">Value (multi-select)</span>
          <select
            multiple
            size={Math.min(4, Math.max(2, options?.length ?? 2))}
            className={fieldClass}
            value={selected}
            onChange={(event) => {
              const values = [...event.target.selectedOptions].map((option) => option.value);
              updateCondition(index, {
                value: kind === 'int_list' ? values.map(Number) : values,
              });
            }}
          >
            {(options ?? []).map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      );
    }
    if (kind === 'date') {
      return (
        <label className="text-small">
          <span className="mb-1 block font-medium text-fg">Value (date)</span>
          <input
            id={'condition-value-' + index}
            type="date"
            className={fieldClass}
            value={condition.value == null ? '' : String(condition.value)}
            onChange={(event) => updateCondition(index, { value: event.target.value })}
          />
        </label>
      );
    }
    if (kind === 'days' || (kind === 'int' && options === null)) {
      return (
        <FormField
          id={'condition-value-' + index}
          label={kind === 'days' ? 'Value (days)' : 'Value (number)'}
          type="number"
          value={condition.value == null ? '' : String(condition.value)}
          onChange={(value) =>
            updateCondition(index, { value: value === '' ? undefined : Number(value) })
          }
        />
      );
    }
    if (options !== null) {
      return (
        <SelectField
          id={'condition-value-' + index}
          label="Value"
          value={condition.value == null ? '' : String(condition.value)}
          options={options}
          onChange={(value) =>
            updateCondition(index, {
              value: kind === 'int' ? Number(value) : value,
            })
          }
        />
      );
    }
    return (
      <FormField
        id={'condition-value-' + index}
        label="Value"
        value={condition.value == null ? '' : String(condition.value)}
        onChange={(value) => updateCondition(index, { value })}
      />
    );
  };

  const updateAction = (index: number, patch: Partial<AutomationAction>) => {
    setDraft((current) => ({
      ...current,
      actions: current.actions.map((item, itemIndex) =>
        itemIndex === index ? { ...item, ...patch } : item,
      ),
    }));
  };

  const handleSubmit = () => {
    const found = validateDraft(draft);
    setErrors(found);
    if (found.length > 0) return;
    setServerError(null);
    const payload = {
      name: draft.name.trim(),
      description: draft.description.trim() === '' ? null : draft.description.trim(),
      trigger: draft.trigger,
      trigger_config:
        draft.trigger === 'scheduled'
          ? { interval_minutes: Number(draft.intervalMinutes) }
          : draft.trigger === 'task.due_soon'
            ? { due_within_days: Number(draft.dueWithinDays) }
            : {},
      conditions: {
        match: draft.match,
        items: draft.conditions.map(normalizeCondition),
      },
      actions: draft.actions,
      is_enabled: draft.isEnabled,
      run_as_user_id: draft.runAsUserId === '' ? null : Number(draft.runAsUserId),
    };
    if (rule === null) {
      createRule.mutate(payload, {
        onSuccess: () => {
          toast.success('Automation rule created');
          onClose();
        },
        onError: (error) => setServerError(errorMessage(error, 'Could not create the rule.')),
      });
      return;
    }
    updateRule.mutate(
      { ruleId: rule.id, payload: { ...payload, version: rule.version } },
      {
        onSuccess: () => {
          toast.success('Automation rule updated');
          onClose();
        },
        onError: (error) => setServerError(errorMessage(error, 'Could not update the rule.')),
      },
    );
  };

  const actionInputs = (action: AutomationAction, index: number) => {
    switch (action.type) {
      case 'assign':
      case 'add_assignee':
      case 'add_watcher':
        return (
          <SelectField
            id={'action-user-' + index}
            label="User"
            value={String(action.user_id ?? '')}
            options={memberOptions}
            onChange={(value) => updateAction(index, { user_id: Number(value) })}
          />
        );
      case 'set_status':
        return (
          <div className="space-y-2">
            <SelectField
              id={'action-status-' + index}
              label="Status"
              value={String(action.status_id ?? '')}
              options={statusOptions}
              onChange={(value) => updateAction(index, { status_id: Number(value) })}
            />
            <label className="flex items-center gap-2 text-small text-fg">
              <input
                type="checkbox"
                checked={action.acknowledge_blockers === true}
                onChange={(event) =>
                  updateAction(index, { acknowledge_blockers: event.target.checked })
                }
              />
              Acknowledge blocked dependencies (warn policy)
            </label>
          </div>
        );
      case 'set_priority':
        return (
          <SelectField
            id={'action-priority-' + index}
            label="Priority"
            value={String(action.priority ?? 'medium')}
            options={PRIORITY_OPTIONS.map((value) => ({ value, label: value }))}
            onChange={(value) =>
              updateAction(index, { priority: value as AutomationAction['priority'] })
            }
          />
        );
      case 'set_due_date':
      case 'set_start_date':
        return (
          <FormField
            id={'action-days-' + index}
            label="Days from today (negative for the past)"
            type="number"
            value={String(action.date_offset_days ?? 0)}
            onChange={(value) => updateAction(index, { date_offset_days: Number(value) })}
          />
        );
      case 'add_tags':
      case 'remove_tags':
        return (
          <SelectField
            id={'action-tag-' + index}
            label="Tag"
            value={String(action.tag_ids?.[0] ?? '')}
            options={tagOptions}
            onChange={(value) => updateAction(index, { tag_ids: [Number(value)] })}
          />
        );
      case 'add_comment':
        return (
          <FormField
            id={'action-comment-' + index}
            label="Comment"
            type="textarea"
            value={action.comment_body ?? ''}
            onChange={(value) => updateAction(index, { comment_body: value })}
          />
        );
      case 'notify':
        return (
          <FormField
            id={'action-notify-' + index}
            label="Recipient user ids (comma separated)"
            value={(action.user_ids ?? []).join(',')}
            onChange={(value) => updateAction(index, { user_ids: parseIdList(value) })}
          />
        );
      case 'create_task':
        return (
          <div className="space-y-2">
            <FormField
              id={'action-title-' + index}
              label="Title (supports {task.title}, {task.key}, {project.name})"
              value={action.title ?? ''}
              onChange={(value) => updateAction(index, { title: value })}
            />
            <label className="flex items-center gap-2 text-small text-fg">
              <input
                type="checkbox"
                checked={action.subtask === true}
                onChange={(event) => updateAction(index, { subtask: event.target.checked })}
              />
              Create as a subtask of the triggering task
            </label>
          </div>
        );
      case 'call_webhook':
        return (
          <SelectField
            id={'action-webhook-' + index}
            label="Webhook"
            value={String(action.webhook_id ?? '')}
            options={webhookOptions}
            onChange={(value) => updateAction(index, { webhook_id: Number(value) })}
          />
        );
      case 'set_board':
        return (
          <SelectField
            id={'action-board-' + index}
            label="Board"
            value={String(action.board_id ?? '')}
            options={boardOptions}
            onChange={(value) => updateAction(index, { board_id: Number(value) })}
          />
        );
      case 'set_custom_field':
        return (
          <div className="space-y-2">
            <SelectField
              id={'action-field-' + index}
              label="Field"
              value={action.key ?? ''}
              options={fieldOptions}
              onChange={(value) => updateAction(index, { key: value })}
            />
            <FormField
              id={'action-field-value-' + index}
              label="Value"
              value={String(action.value ?? '')}
              onChange={(value) => updateAction(index, { value })}
            />
          </div>
        );
      default:
        return null;
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      title={rule === null ? 'New automation rule' : 'Edit automation rule'}
      description="When the trigger fires and the conditions match, the actions run in order as the chosen user."
    >
      <div className="max-h-dvh space-y-5 overflow-y-auto pe-1">
        {serverError !== null ? (
          <Alert variant="error" role="alert">
            {serverError}
          </Alert>
        ) : null}
        {errors.length > 0 ? (
          <Alert variant="error" role="alert">
            <ul className="list-disc space-y-1 ps-4">
              {errors.map((error) => (
                <li key={error}>{error}</li>
              ))}
            </ul>
          </Alert>
        ) : null}

        <FormField
          id="automation-name"
          label="Rule name"
          value={draft.name}
          onChange={(value) => setDraft((current) => ({ ...current, name: value }))}
          required
        />
        <FormField
          id="automation-description"
          label="Description (optional)"
          value={draft.description}
          onChange={(value) => setDraft((current) => ({ ...current, description: value }))}
        />

        <div className="grid gap-3 sm:grid-cols-2">
          <SelectField
            id="automation-trigger"
            label="Trigger"
            value={draft.trigger}
            options={TRIGGER_OPTIONS.map((item) => ({ value: item.value, label: item.label }))}
            onChange={(value) =>
              setDraft((current) => ({ ...current, trigger: value as AutomationTrigger }))
            }
          />
          {draft.trigger === 'scheduled' ? (
            <FormField
              id="automation-interval"
              label="Run every (minutes)"
              type="number"
              value={draft.intervalMinutes}
              onChange={(value) => setDraft((current) => ({ ...current, intervalMinutes: value }))}
            />
          ) : null}
          {draft.trigger === 'task.due_soon' ? (
            <FormField
              id="automation-window"
              label="Days before the due date"
              type="number"
              value={draft.dueWithinDays}
              onChange={(value) => setDraft((current) => ({ ...current, dueWithinDays: value }))}
            />
          ) : null}
          <SelectField
            id="automation-run-as"
            label="Run as (defaults to the creator)"
            value={draft.runAsUserId}
            options={[{ value: '', label: 'Rule creator' }, ...memberOptions]}
            onChange={(value) => setDraft((current) => ({ ...current, runAsUserId: value }))}
          />
        </div>
        <p className="text-caption text-fg-muted">
          {TRIGGER_OPTIONS.find((item) => item.value === draft.trigger)?.hint}
        </p>

        <fieldset className="space-y-3">
          <legend className="text-small font-medium text-fg">Conditions</legend>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-small text-fg-muted">Match</span>
            <select
              aria-label="Condition match mode"
              className={fieldClass + ' max-w-32'}
              value={draft.match}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  match: event.target.value as 'all' | 'any',
                }))
              }
            >
              <option value="all">all</option>
              <option value="any">any</option>
            </select>
            <Button
              type="button"
              size="sm"
              variant="secondary"
              className="touch-target"
              onClick={() =>
                setDraft((current) => ({
                  ...current,
                  conditions: [...current.conditions, defaultCondition()],
                }))
              }
            >
              Add condition
            </Button>
          </div>
          {draft.conditions.length === 0 ? (
            <p className="text-caption text-fg-muted">
              No conditions: the rule runs for every trigger event.
            </p>
          ) : null}
          {draft.conditions.map((condition, index) => (
            <div
              key={'condition-' + index}
              className="grid gap-2 rounded-md border border-border p-2 sm:grid-cols-2 lg:grid-cols-4"
            >
              <SelectField
                id={'condition-field-' + index}
                label="Field"
                value={condition.field}
                options={CONDITION_FIELD_OPTIONS}
                onChange={(value) =>
                  updateCondition(index, { field: value as AutomationCondition['field'] })
                }
              />
              <SelectField
                id={'condition-op-' + index}
                label="Operator"
                value={condition.op}
                options={OPERATOR_OPTIONS}
                onChange={(value) =>
                  updateCondition(index, { op: value as AutomationCondition['op'] })
                }
              />
              {condition.field === 'custom_field' ? (
                <FormField
                  id={'condition-key-' + index}
                  label="Custom field"
                  value={condition.key ?? ''}
                  onChange={(value) => updateCondition(index, { key: value })}
                />
              ) : null}
              {conditionValueEditor(condition, index)}
              <div className="flex items-center gap-1">
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  aria-label="Move condition up"
                  disabled={index === 0}
                  onClick={() =>
                    setDraft((current) => ({
                      ...current,
                      conditions: move(current.conditions, index, -1),
                    }))
                  }
                >
                  Up
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  aria-label="Move condition down"
                  disabled={index === draft.conditions.length - 1}
                  onClick={() =>
                    setDraft((current) => ({
                      ...current,
                      conditions: move(current.conditions, index, 1),
                    }))
                  }
                >
                  Down
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="danger-outline"
                  aria-label="Remove condition"
                  onClick={() =>
                    setDraft((current) => ({
                      ...current,
                      conditions: current.conditions.filter(
                        (_item, itemIndex) => itemIndex !== index,
                      ),
                    }))
                  }
                >
                  Remove
                </Button>
              </div>
            </div>
          ))}
        </fieldset>

        <fieldset className="space-y-3">
          <legend className="text-small font-medium text-fg">Actions</legend>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            className="touch-target"
            onClick={() =>
              setDraft((current) => ({
                ...current,
                actions: [...current.actions, defaultAction('set_priority')],
              }))
            }
          >
            Add action
          </Button>
          {draft.actions.map((action, index) => (
            <div key={'action-' + index} className="space-y-2 rounded-md border border-border p-2">
              <div className="flex flex-wrap items-end gap-2">
                <SelectField
                  id={'action-type-' + index}
                  label={'Action ' + (index + 1)}
                  value={action.type}
                  options={ACTION_OPTIONS.map((item) => ({
                    value: item.value,
                    label: item.label,
                  }))}
                  onChange={(value) => {
                    setDraft((current) => ({
                      ...current,
                      actions: current.actions.map((item, itemIndex) =>
                        itemIndex === index
                          ? defaultAction(value as AutomationAction['type'])
                          : item,
                      ),
                    }));
                  }}
                />
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  aria-label="Move action up"
                  disabled={index === 0}
                  onClick={() =>
                    setDraft((current) => ({
                      ...current,
                      actions: move(current.actions, index, -1),
                    }))
                  }
                >
                  Up
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  aria-label="Move action down"
                  disabled={index === draft.actions.length - 1}
                  onClick={() =>
                    setDraft((current) => ({
                      ...current,
                      actions: move(current.actions, index, 1),
                    }))
                  }
                >
                  Down
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="danger-outline"
                  aria-label="Remove action"
                  onClick={() =>
                    setDraft((current) => ({
                      ...current,
                      actions: current.actions.filter((_item, itemIndex) => itemIndex !== index),
                    }))
                  }
                >
                  Remove
                </Button>
              </div>
              {actionInputs(action, index)}
            </div>
          ))}
        </fieldset>

        <label className="flex items-center gap-2 text-small text-fg">
          <input
            type="checkbox"
            checked={draft.isEnabled}
            onChange={(event) =>
              setDraft((current) => ({ ...current, isEnabled: event.target.checked }))
            }
          />
          Enabled (paused rules keep their config but never fire)
        </label>

        {rule !== null ? (
          <fieldset className="space-y-2 rounded-md border border-border p-3">
            <legend className="px-1 text-small font-medium text-fg">Simulate</legend>
            <div className="flex flex-wrap items-end gap-2">
              <FormField
                id="automation-dry-run-task"
                label="Task id"
                type="number"
                value={taskId}
                onChange={setTaskId}
              />
              <Button
                type="button"
                variant="secondary"
                className="touch-target"
                loading={dryRun.isPending}
                disabled={taskId.trim() === ''}
                onClick={() =>
                  dryRun.mutate(
                    { task_id: Number(taskId) },
                    {
                      onError: (error) =>
                        toast.error(errorMessage(error, 'Could not simulate the rule.')),
                    },
                  )
                }
              >
                Dry run
              </Button>
            </div>
            {dryRun.data ? (
              <div className="space-y-2 text-small">
                <p>
                  <Badge variant={dryRun.data.matched ? 'success' : 'neutral'}>
                    {dryRun.data.matched ? 'Conditions match' : 'Conditions do not match'}
                  </Badge>{' '}
                  score {scorePercent(dryRun.data.score)}
                </p>
                <ul className="space-y-1">
                  {dryRun.data.conditions.map((item) => (
                    <li key={item.index} className="flex flex-wrap items-center gap-2">
                      <Badge variant={item.matched ? 'success' : 'neutral'}>
                        {item.matched ? 'match' : 'no match'}
                      </Badge>
                      <span className="font-mono text-caption">
                        {item.field} {item.op} {item.actual ?? ''}
                      </span>
                    </li>
                  ))}
                </ul>
                <ul className="space-y-1">
                  {dryRun.data.actions.map((item) => (
                    <li key={item.index} className="flex flex-wrap items-center gap-2">
                      <Badge variant={item.valid ? 'success' : 'danger'}>
                        {item.valid ? 'valid' : 'invalid'}
                      </Badge>
                      <span className="font-mono text-caption">
                        {item.type} {item.detail ?? ''}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {catalog.data ? (
              <p className="text-caption text-fg-muted">
                Triggers: {catalog.data.triggers.join(', ')}
              </p>
            ) : null}
          </fieldset>
        ) : null}
      </div>

      <div className="flex justify-end gap-2 pt-4">
        <Button type="button" variant="secondary" onClick={onClose}>
          Cancel
        </Button>
        <Button
          type="button"
          onClick={handleSubmit}
          loading={createRule.isPending || updateRule.isPending}
        >
          {rule === null ? 'Create rule' : 'Save changes'}
        </Button>
      </div>
    </Dialog>
  );
}
