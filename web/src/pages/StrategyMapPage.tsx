import { Badge, Card, EmptyState, ErrorState, Meter, PageLayout, SelectField, Skeleton } from '@ui';
import { Link, useSearchParams } from 'react-router-dom';
import type { GoalSummaryRead } from '../api/hooks';
import { useStrategyMap, useWorkspaces } from '../api/hooks';
import {
  GOAL_KIND_LABELS,
  GOAL_STATUS_LABELS,
  goalStatusTone,
  HEALTH_LABELS,
  healthTone,
  progressDescription,
} from '../features/goals';

function GoalNode({ goal }: { goal: GoalSummaryRead }) {
  return (
    <Card className="space-y-2 p-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium text-fg">{goal.title}</span>
        <Badge variant="neutral">{GOAL_KIND_LABELS[goal.kind] ?? goal.kind}</Badge>
        <Badge variant={goalStatusTone(goal.status)}>
          {GOAL_STATUS_LABELS[goal.status] ?? goal.status}
        </Badge>
      </div>
      <p className="text-caption text-fg-muted">
        {progressDescription(goal)}
        {goal.owner_display_name ? ` · ${goal.owner_display_name}` : ''}
      </p>
      <Meter
        label={`${goal.title} progress`}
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

export function StrategyMapPage() {
  const workspaces = useWorkspaces();
  const [searchParams, setSearchParams] = useSearchParams();
  const workspaceItems = workspaces.data?.items ?? [];
  const parsedWorkspace = Number(searchParams.get('workspace'));
  const workspaceId =
    Number.isInteger(parsedWorkspace) && parsedWorkspace > 0
      ? parsedWorkspace
      : (workspaceItems[0]?.id ?? null);
  const strategy = useStrategyMap(workspaceId);
  const goals = strategy.data?.goals ?? [];
  const portfolioItems = strategy.data?.portfolios ?? [];

  return (
    <PageLayout
      maxWidth="xl"
      title="Strategy map"
      subtitle="Objectives and key results linked to the portfolios rolling them up."
      actions={
        <div className="flex flex-wrap gap-2">
          <Link
            to="/goals"
            className="focus-ring rounded-md px-3 py-1.5 text-small font-medium text-accent-700 hover:underline"
          >
            Manage goals
          </Link>
          <Link
            to="/portfolios"
            className="focus-ring rounded-md px-3 py-1.5 text-small font-medium text-accent-700 hover:underline"
          >
            Manage portfolios
          </Link>
        </div>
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
          description="Create a project first; the strategy map lives inside a workspace."
        />
      ) : (
        <div className="space-y-5">
          <div className="max-w-sm">
            <SelectField
              id="strategy-workspace"
              label="Workspace"
              value={String(workspaceId ?? '')}
              onChange={(value) => {
                const next = new URLSearchParams(searchParams);
                next.set('workspace', value);
                setSearchParams(next, { replace: true });
              }}
              options={workspaceItems.map((item) => ({
                value: String(item.id),
                label: item.name,
              }))}
            />
          </div>

          {strategy.isLoading ? (
            <Skeleton lines={6} />
          ) : strategy.isError ? (
            <ErrorState
              error={strategy.error}
              title="Unable to load the strategy map"
              onRetry={() => void strategy.refetch()}
            />
          ) : strategy.data === undefined ? null : (
            <div className="space-y-6">
              <section className="space-y-3" aria-labelledby="strategy-objectives">
                <h2 id="strategy-objectives" className="text-lg font-semibold text-fg">
                  Objectives & key results
                </h2>
                {goals.length === 0 ? (
                  <EmptyState
                    title="No goals yet"
                    description="Add objectives and key results to see them on the strategy map."
                  />
                ) : (
                  <div className="space-y-4">
                    {goals
                      .filter((goal) => goal.kind === 'objective')
                      .map((objective) => {
                        const results = goals.filter(
                          (goal) =>
                            goal.kind === 'key_result' && goal.parent_goal_id === objective.id,
                        );
                        return (
                          <section key={objective.id} className="space-y-2">
                            <GoalNode goal={objective} />
                            {results.length > 0 ? (
                              <div className="ms-4 space-y-2 border-s-2 border-border ps-4">
                                {results.map((result) => (
                                  <GoalNode key={result.id} goal={result} />
                                ))}
                              </div>
                            ) : (
                              <p className="ms-4 text-caption text-fg-muted">
                                No key results linked to this objective yet.
                              </p>
                            )}
                          </section>
                        );
                      })}
                    {goals
                      .filter(
                        (goal) =>
                          goal.kind === 'key_result' &&
                          (goal.parent_goal_id === null ||
                            !goals.some(
                              (parent) =>
                                parent.id === goal.parent_goal_id && parent.kind === 'objective',
                            )),
                      )
                      .map((result) => (
                        <GoalNode key={result.id} goal={result} />
                      ))}
                  </div>
                )}
              </section>

              <section className="space-y-3" aria-labelledby="strategy-portfolios">
                <h2 id="strategy-portfolios" className="text-lg font-semibold text-fg">
                  Portfolio health
                </h2>
                {portfolioItems.length === 0 ? (
                  <EmptyState
                    title="No portfolios yet"
                    description="Group projects into a portfolio to roll up delivery health here."
                  />
                ) : (
                  <div className="grid gap-3 md:grid-cols-2">
                    {portfolioItems.map((portfolio) => (
                      <Card key={portfolio.id} className="space-y-2 p-4">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-medium text-fg">{portfolio.name}</span>
                          <Badge variant={healthTone(portfolio.health)}>
                            {HEALTH_LABELS[portfolio.health] ?? portfolio.health}
                          </Badge>
                        </div>
                        <p className="text-caption text-fg-muted">
                          {portfolio.project_count} project(s) · {portfolio.completed_tasks}/
                          {portfolio.task_count} tasks done · {portfolio.overdue_tasks} overdue
                        </p>
                        <Meter
                          label={`${portfolio.name} completion`}
                          value={portfolio.completion_percent}
                          max={100}
                          showValue
                        />
                      </Card>
                    ))}
                  </div>
                )}
              </section>
            </div>
          )}
        </div>
      )}
    </PageLayout>
  );
}
