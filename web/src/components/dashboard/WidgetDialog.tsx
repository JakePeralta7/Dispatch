/**
 * Widget create/edit dialog (EAB-96). The form is driven by the widget kind:
 * each kind exposes only its documented config keys, which the server
 * validates again (app/services/dashboards.py).
 */

import { Button, Dialog, FormField, SelectField } from '@ui';
import { type FormEvent, useState } from 'react';
import {
  type DashboardWidgetCreatePayload,
  type DashboardWidgetKind,
  type DashboardWidgetPatchPayload,
  type DashboardWidgetRead,
  useGoals,
  usePortfolios,
  useWorkspaceCustomFields,
} from '../../api/hooks';
import {
  COUNT_GROUP_LABELS,
  COUNT_GROUPS,
  type CountGroup,
  type DashboardInterval,
  INTERVALS,
  OVERDUE_MODES,
  type OverdueMode,
  TIME_GROUP_LABELS,
  TIME_GROUPS,
  type TimeGroup,
  WIDGET_KIND_LABELS,
  WIDGET_KINDS,
} from '../../features/dashboards';

interface WidgetDialogProps {
  widget: DashboardWidgetRead | null;
  workspaceId: number;
  onClose: () => void;
  onSubmit: (payload: DashboardWidgetCreatePayload | DashboardWidgetPatchPayload) => void;
  pending: boolean;
}

export function WidgetDialog({
  widget,
  workspaceId,
  onClose,
  onSubmit,
  pending,
}: WidgetDialogProps) {
  const config = widget?.config ?? {};
  const [kind, setKind] = useState<DashboardWidgetKind>(widget?.kind ?? 'count');
  const [title, setTitle] = useState(widget?.title ?? '');
  const [countGroup, setCountGroup] = useState<CountGroup>(
    (config.group_by as CountGroup | undefined) ?? 'status',
  );
  const [fieldId, setFieldId] = useState(
    config.field_id === undefined ? '' : String(config.field_id),
  );
  const [interval, setInterval] = useState<DashboardInterval>(
    (config.interval as DashboardInterval | undefined) ?? 'day',
  );
  const [windowDays, setWindowDays] = useState(String(config.window_days ?? 30));
  const [mode, setMode] = useState<OverdueMode>(
    (config.mode as OverdueMode | undefined) ?? 'overdue',
  );
  const [horizonDays, setHorizonDays] = useState(String(config.horizon_days ?? 7));
  const [limit, setLimit] = useState(String(config.limit ?? 10));
  const [includeEstimate, setIncludeEstimate] = useState(
    config.include_estimate === undefined ? true : config.include_estimate === true,
  );
  const [timeGroup, setTimeGroup] = useState<TimeGroup>(
    (config.group_by as TimeGroup | undefined) ?? 'user',
  );
  const [goalId, setGoalId] = useState(config.goal_id === undefined ? '' : String(config.goal_id));
  const [portfolioId, setPortfolioId] = useState(
    config.portfolio_id === undefined ? '' : String(config.portfolio_id),
  );
  const fields = useWorkspaceCustomFields(workspaceId);
  // Fetch target lists only for the kind being edited (no extra requests for
  // count/completion/overdue/workload widgets).
  const goals = useGoals(workspaceId, {}, kind === 'goal');
  const portfolios = usePortfolios(workspaceId, kind === 'portfolio');
  const goalItems = goals.data?.items ?? [];
  const portfolioItems = portfolios.data?.items ?? [];
  const goalAvailable = goalItems.some((goal) => String(goal.id) === goalId);
  const portfolioAvailable = portfolioItems.some(
    (portfolio) => String(portfolio.id) === portfolioId,
  );
  const goalMissing = kind === 'goal' && goalId !== '' && goals.isSuccess && !goalAvailable;
  const portfolioMissing =
    kind === 'portfolio' && portfolioId !== '' && portfolios.isSuccess && !portfolioAvailable;
  const targetReady =
    (kind !== 'goal' || (goals.isSuccess && goalAvailable)) &&
    (kind !== 'portfolio' || (portfolios.isSuccess && portfolioAvailable));

  const buildConfig = (): Record<string, unknown> => {
    if (kind === 'count') {
      return countGroup === 'custom_field'
        ? { group_by: countGroup, field_id: Number(fieldId) }
        : { group_by: countGroup };
    }
    if (kind === 'completion') {
      return { interval, window_days: Number(windowDays) };
    }
    if (kind === 'overdue') {
      return { mode, horizon_days: Number(horizonDays), limit: Number(limit) };
    }
    if (kind === 'workload') return { include_estimate: includeEstimate };
    if (kind === 'time') return { group_by: timeGroup };
    if (kind === 'goal') return { goal_id: Number(goalId) };
    return { portfolio_id: Number(portfolioId) };
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    const nextConfig = buildConfig();
    const trimmed = title.trim();
    if (widget !== null) {
      onSubmit({
        ...(trimmed !== '' ? { title: trimmed } : {}),
        config: nextConfig,
        version: widget.version,
      });
      return;
    }
    onSubmit({
      kind,
      ...(trimmed !== '' ? { title: trimmed } : {}),
      config: nextConfig,
    });
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title={widget === null ? 'Add widget' : 'Edit widget'}
      description="Widgets aggregate the dashboard's filtered task scope."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {widget === null ? (
          <SelectField
            id="widget-kind"
            label="Kind"
            value={kind}
            onChange={(value) => setKind(value as DashboardWidgetKind)}
            options={WIDGET_KINDS.map((value) => ({
              value,
              label: WIDGET_KIND_LABELS[value],
            }))}
          />
        ) : (
          <p className="text-small text-fg-muted">
            Kind: <span className="font-medium text-fg">{WIDGET_KIND_LABELS[kind]}</span>
          </p>
        )}
        <FormField
          id="widget-title"
          label="Title"
          value={title}
          onChange={setTitle}
          placeholder="Optional; a kind-specific default is used"
          autoComplete="off"
        />
        {kind === 'count' ? (
          <>
            <SelectField
              id="widget-count-group"
              label="Group by"
              value={countGroup}
              onChange={(value) => setCountGroup(value as CountGroup)}
              options={COUNT_GROUPS.map((value) => ({
                value,
                label: COUNT_GROUP_LABELS[value],
              }))}
            />
            {countGroup === 'custom_field' ? (
              <SelectField
                id="widget-field"
                label="Custom field"
                value={fieldId}
                onChange={setFieldId}
                options={[
                  { value: '', label: 'Choose a field…' },
                  ...(fields.data?.items ?? [])
                    .filter((field) => !field.is_archived)
                    .map((field) => ({ value: String(field.id), label: field.name })),
                ]}
              />
            ) : null}
          </>
        ) : null}
        {kind === 'completion' ? (
          <>
            <SelectField
              id="widget-interval"
              label="Bucket"
              value={interval}
              onChange={(value) => setInterval(value as DashboardInterval)}
              options={INTERVALS.map((value) => ({ value, label: value }))}
            />
            <FormField
              id="widget-window"
              label="Window (days)"
              type="number"
              min={1}
              value={windowDays}
              onChange={setWindowDays}
            />
          </>
        ) : null}
        {kind === 'overdue' ? (
          <>
            <SelectField
              id="widget-mode"
              label="List"
              value={mode}
              onChange={(value) => setMode(value as OverdueMode)}
              options={OVERDUE_MODES.map((value) => ({ value, label: value }))}
            />
            <FormField
              id="widget-horizon"
              label="Upcoming horizon (days)"
              type="number"
              min={1}
              value={horizonDays}
              onChange={setHorizonDays}
            />
            <FormField
              id="widget-limit"
              label="Rows"
              type="number"
              min={1}
              value={limit}
              onChange={setLimit}
            />
          </>
        ) : null}
        {kind === 'workload' ? (
          <label className="flex items-center gap-2 text-small text-fg">
            <input
              type="checkbox"
              className="size-4 rounded border-border"
              checked={includeEstimate}
              onChange={(event) => setIncludeEstimate(event.target.checked)}
            />
            Sum task estimates per assignee
          </label>
        ) : null}
        {kind === 'time' ? (
          <SelectField
            id="widget-time-group"
            label="Group by"
            value={timeGroup}
            onChange={(value) => setTimeGroup(value as TimeGroup)}
            options={TIME_GROUPS.map((value) => ({ value, label: TIME_GROUP_LABELS[value] }))}
          />
        ) : null}
        {kind === 'goal' ? (
          <>
            <SelectField
              id="widget-goal"
              label="Goal"
              value={goalId}
              onChange={setGoalId}
              options={[
                { value: '', label: 'Choose a goal…' },
                ...(goalMissing ? [{ value: goalId, label: `Unavailable goal #${goalId}` }] : []),
                ...goalItems.map((goal) => ({
                  value: String(goal.id),
                  label: `${goal.title} (${String(goal.progress)}%)`,
                })),
              ]}
            />
            {goalMissing ? (
              <p className="text-caption text-danger-700">
                This goal is no longer available; choose another goal to save the widget.
              </p>
            ) : null}
          </>
        ) : null}
        {kind === 'portfolio' ? (
          <>
            <SelectField
              id="widget-portfolio"
              label="Portfolio"
              value={portfolioId}
              onChange={setPortfolioId}
              options={[
                { value: '', label: 'Choose a portfolio…' },
                ...(portfolioMissing
                  ? [{ value: portfolioId, label: `Unavailable portfolio #${portfolioId}` }]
                  : []),
                ...portfolioItems.map((portfolio) => ({
                  value: String(portfolio.id),
                  label: `${portfolio.name} (${portfolio.health.replace('_', ' ')})`,
                })),
              ]}
            />
            {portfolioMissing ? (
              <p className="text-caption text-danger-700">
                This portfolio is no longer available; choose another portfolio to save the widget.
              </p>
            ) : null}
          </>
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
            disabled={
              (kind === 'count' && countGroup === 'custom_field' && fieldId === '') ||
              ((kind === 'goal' || kind === 'portfolio') && !targetReady)
            }
          >
            {widget === null ? 'Add widget' : 'Save widget'}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
