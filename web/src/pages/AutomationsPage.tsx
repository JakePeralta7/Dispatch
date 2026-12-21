import {
  Alert,
  Badge,
  Button,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  PageLayout,
  Skeleton,
} from '@ui';
import { ArrowLeft, Play, Plus, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  type AutomationRuleRead,
  useAutomationRules,
  useDeleteAutomationRule,
  useDuplicateAutomationRule,
  useProject,
  useUpdateAutomationRule,
} from '../api/hooks';
import { AutomationRuleDialog } from '../components/automations/AutomationRuleDialog';
import { AutomationRunsPanel } from '../components/automations/AutomationRunsPanel';
import { TRIGGER_OPTIONS } from '../features/automations';
import { formatDateTime } from '../features/shared/dates';

function triggerLabel(trigger: string): string {
  return TRIGGER_OPTIONS.find((item) => item.value === trigger)?.label ?? trigger;
}

function RuleBadges({ rule }: { rule: AutomationRuleRead }) {
  return (
    <span className="flex flex-wrap items-center gap-1">
      <Badge variant={rule.is_enabled ? 'success' : 'neutral'}>
        {rule.is_enabled ? 'Enabled' : 'Paused'}
      </Badge>
      <Badge variant="info">{triggerLabel(rule.trigger)}</Badge>
      <Badge variant="neutral">
        {rule.project_id === null ? 'Workspace rule' : 'Project rule'}
      </Badge>
      <Badge variant="neutral">{rule.actions.length} action(s)</Badge>
      <Badge variant="neutral">v{rule.version}</Badge>
    </span>
  );
}

/**
 * Project automation rules page (EAB-91): list, builder dialog, enable/pause,
 * duplicate, delete and the run-log viewer. Project admins/owners manage
 * project rules; workspace-wide rules that also apply here are listed
 * read-only because their management scope is the workspace. Selection lives
 * in the URL (?rule=, ?runs=, ?runStatus=) so a view is deep-linkable.
 */
export function AutomationsPage() {
  const params = useParams();
  const parsedId = Number(params.projectId);
  const projectId = Number.isInteger(parsedId) && parsedId > 0 ? parsedId : null;
  const project = useProject(projectId);
  const role = project.data?.role;
  const canManage = role === 'owner' || role === 'admin';
  const rules = useAutomationRules(projectId, canManage);
  const updateRule = useUpdateAutomationRule(projectId ?? -1);
  const deleteRule = useDeleteAutomationRule(projectId ?? -1);
  const duplicateRule = useDuplicateAutomationRule(projectId ?? -1);
  const [searchParams, setSearchParams] = useSearchParams();
  const [pendingDelete, setPendingDelete] = useState<AutomationRuleRead | null>(null);

  const ruleParam = searchParams.get('rule');
  const runsParam = searchParams.get('runs');
  const statusFilter = searchParams.get('runStatus') ?? '';
  const items = rules.data?.items ?? [];
  const editing =
    ruleParam !== null && ruleParam !== 'new'
      ? (items.find((item) => String(item.id) === ruleParam) ?? null)
      : null;
  const creating = ruleParam === 'new';
  const runsRuleId = runsParam === null ? null : Number(runsParam);
  const runsRule =
    runsRuleId === null ? null : (items.find((item) => item.id === runsRuleId) ?? null);

  const setParam = (key: string, value: string | null) => {
    const next = new URLSearchParams(searchParams);
    if (value === null) next.delete(key);
    else next.set(key, value);
    setSearchParams(next, { replace: true });
  };

  if (projectId === null) {
    return (
      <PageLayout title="Automations">
        <ErrorState error={new Error('Invalid project.')} title="Project not found" />
      </PageLayout>
    );
  }

  if (project.isError) {
    return (
      <PageLayout title="Automations">
        <ErrorState
          error={project.error}
          title="Unable to load this project"
          onRetry={() => void project.refetch()}
        />
      </PageLayout>
    );
  }

  return (
    <PageLayout
      maxWidth="xl"
      title="Automations"
      subtitle={
        <span className="flex flex-wrap items-center gap-2">
          <Link
            to={'/projects/' + projectId}
            className="inline-flex items-center gap-1 text-accent-600"
          >
            <ArrowLeft size={14} aria-hidden="true" />
            {project.data?.name ?? 'Back to project'}
          </Link>
          <span className="text-fg-muted">
            Rules that react to task, comment and schedule events in this project.
          </span>
        </span>
      }
    >
      <div className="space-y-6">
        {!canManage ? (
          <Alert variant="warning" role="status">
            Project admins and owners manage automation rules. Your role in this project is{' '}
            <span className="font-medium">{role ?? 'unknown'}</span>.
          </Alert>
        ) : null}

        {canManage ? (
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" className="touch-target" onClick={() => setParam('rule', 'new')}>
              <Plus size={14} aria-hidden="true" /> New rule
            </Button>
            <p className="text-caption text-fg-muted">
              Workspace-wide rules are managed at{' '}
              <Link
                to={'/workspaces/' + String(project.data?.workspace_id ?? '') + '/settings'}
                className="text-accent-600"
              >
                workspace settings
              </Link>{' '}
              or through the API.
            </p>
          </div>
        ) : null}

        {!canManage ? null : rules.isLoading ? (
          <Skeleton lines={3} />
        ) : rules.isError ? (
          <ErrorState
            error={rules.error}
            title="Unable to load automation rules"
            onRetry={() => void rules.refetch()}
          />
        ) : items.length === 0 ? (
          <EmptyState
            title="No automation rules yet"
            description="Create a rule to react to task creation, updates, status changes, comments, due dates or a schedule."
          />
        ) : (
          <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
            {items.map((rule) => {
              const isWorkspaceRule = rule.project_id === null;
              return (
                <li key={rule.id} className="space-y-3 px-4 py-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-medium text-fg">{rule.name}</span>
                    <RuleBadges rule={rule} />
                    <span className="ms-auto flex flex-wrap items-center gap-2">
                      {isWorkspaceRule ? null : (
                        <>
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            className="touch-target"
                            onClick={() => setParam('rule', String(rule.id))}
                          >
                            Edit
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            className="touch-target"
                            loading={updateRule.isPending}
                            onClick={() =>
                              updateRule.mutate(
                                {
                                  ruleId: rule.id,
                                  payload: {
                                    is_enabled: !rule.is_enabled,
                                    version: rule.version,
                                  },
                                },
                                {
                                  onSuccess: () =>
                                    toast.success(rule.is_enabled ? 'Rule paused' : 'Rule enabled'),
                                  onError: (error) =>
                                    toast.error(errorMessage(error, 'Could not update the rule.')),
                                },
                              )
                            }
                          >
                            {rule.is_enabled ? 'Pause' : 'Enable'}
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            className="touch-target"
                            loading={duplicateRule.isPending}
                            onClick={() =>
                              duplicateRule.mutate(rule.id, {
                                onSuccess: () => toast.success('Rule duplicated as a draft'),
                                onError: (error) =>
                                  toast.error(errorMessage(error, 'Could not duplicate.')),
                              })
                            }
                          >
                            Duplicate
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            variant="danger-outline"
                            className="touch-target"
                            onClick={() => setPendingDelete(rule)}
                          >
                            <Trash2 size={14} aria-hidden="true" /> Delete
                          </Button>
                        </>
                      )}
                      {isWorkspaceRule ? (
                        <span className="text-caption text-fg-muted">
                          Managed at the workspace scope (API/MCP)
                        </span>
                      ) : (
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          className="touch-target"
                          onClick={() =>
                            setParam('runs', runsParam === String(rule.id) ? null : String(rule.id))
                          }
                        >
                          <Play size={14} aria-hidden="true" />
                          {runsParam === String(rule.id) ? 'Hide runs' : 'Run log'}
                        </Button>
                      )}
                    </span>
                  </div>
                  {rule.description ? (
                    <p className="text-small text-fg-muted">{rule.description}</p>
                  ) : null}
                  <p className="text-caption text-fg-muted">
                    Last run {rule.last_run_at ? formatDateTime(rule.last_run_at) : 'never'}
                    {rule.last_triggered_at
                      ? ' · last scheduled trigger ' + formatDateTime(rule.last_triggered_at)
                      : ''}
                  </p>
                  {runsRule?.id === rule.id ? (
                    <AutomationRunsPanel
                      ruleId={rule.id}
                      status={statusFilter}
                      onStatusChange={(status) => setParam('runStatus', status || null)}
                    />
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </div>

      {creating || editing !== null ? (
        <AutomationRuleDialog
          key={creating ? 'new' : String(editing?.id)}
          projectId={projectId}
          rule={editing}
          onClose={() => setParam('rule', null)}
        />
      ) : null}

      <ConfirmDialog
        open={pendingDelete !== null}
        title="Delete this automation rule?"
        description="Its run log is deleted too and it stops firing immediately."
        confirmLabel="Delete rule"
        loading={deleteRule.isPending}
        onConfirm={() => {
          if (pendingDelete === null) return;
          deleteRule.mutate(
            { ruleId: pendingDelete.id, version: pendingDelete.version },
            {
              onSuccess: () => {
                toast.success('Automation rule deleted');
                if (runsParam === String(pendingDelete.id)) setParam('runs', null);
                setPendingDelete(null);
              },
              onError: (error) => toast.error(errorMessage(error, 'Could not delete the rule.')),
            },
          );
        }}
        onCancel={() => setPendingDelete(null)}
        onOpenChange={(open) => {
          if (!open) setPendingDelete(null);
        }}
      />
    </PageLayout>
  );
}
