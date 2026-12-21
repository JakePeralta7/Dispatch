/**
 * Goal/OKR and portfolio UI vocabulary/helpers (EAB-102).
 *
 * The server owns progress and health rollups; this module only maps
 * status/health vocabulary to labels and badge tones and groups goal
 * summaries into objective -> key-result sections.
 */

import type { GoalSummaryRead, PortfolioRead } from '../api/types';

export const GOAL_KINDS = ['objective', 'key_result'] as const;
export const GOAL_STATUSES = [
  'not_started',
  'on_track',
  'at_risk',
  'off_track',
  'completed',
  'cancelled',
] as const;
export const GOAL_PROGRESS_MODES = ['manual', 'projects', 'tasks'] as const;

export const GOAL_KIND_LABELS: Record<string, string> = {
  objective: 'Objective',
  key_result: 'Key result',
};

export const GOAL_STATUS_LABELS: Record<string, string> = {
  not_started: 'Not started',
  on_track: 'On track',
  at_risk: 'At risk',
  off_track: 'Off track',
  completed: 'Completed',
  cancelled: 'Cancelled',
};

export const GOAL_PROGRESS_MODE_LABELS: Record<string, string> = {
  manual: 'Manual progress',
  projects: 'Linked projects rollup',
  tasks: 'Linked tasks rollup',
};

export const HEALTH_LABELS: Record<string, string> = {
  on_track: 'On track',
  at_risk: 'At risk',
  off_track: 'Off track',
  no_tasks: 'No tasks',
  no_projects: 'No projects',
};

export type BadgeTone = 'neutral' | 'info' | 'success' | 'warning' | 'danger';

export function healthTone(health: string): BadgeTone {
  if (health === 'on_track' || health === 'completed') return 'success';
  if (health === 'at_risk') return 'warning';
  if (health === 'off_track' || health === 'cancelled') return 'danger';
  return 'neutral';
}

export function goalStatusTone(status: string): BadgeTone {
  if (status === 'on_track' || status === 'completed') return 'success';
  if (status === 'at_risk') return 'warning';
  if (status === 'off_track' || status === 'cancelled') return 'danger';
  return 'neutral';
}

export interface GoalGroups {
  objectives: GoalSummaryRead[];
  keyResults: Map<number | null, GoalSummaryRead[]>;
}

/** Group key results under their objective; orphan KRs land under null. */
export function groupGoals(goals: GoalSummaryRead[]): GoalGroups {
  const objectives = goals
    .filter((goal) => goal.kind === 'objective')
    .sort((a, b) => a.title.localeCompare(b.title) || a.id - b.id);
  const objectiveIds = new Set(objectives.map((goal) => goal.id));
  const keyResults = new Map<number | null, GoalSummaryRead[]>();
  for (const goal of goals) {
    if (goal.kind !== 'key_result') continue;
    const parent =
      goal.parent_goal_id !== null &&
      goal.parent_goal_id !== undefined &&
      objectiveIds.has(goal.parent_goal_id)
        ? goal.parent_goal_id
        : null;
    const bucket = keyResults.get(parent) ?? [];
    bucket.push(goal);
    keyResults.set(parent, bucket);
  }
  for (const bucket of keyResults.values()) {
    bucket.sort((a, b) => a.title.localeCompare(b.title) || a.id - b.id);
  }
  return { objectives, keyResults };
}

export function progressDescription(goal: GoalSummaryRead): string {
  if (goal.progress_mode === 'manual') return 'Manual progress';
  if (goal.progress_mode === 'projects') {
    return (
      goal.progress_completed +
      ' of ' +
      goal.progress_total +
      ' task(s) across ' +
      goal.linked_project_count +
      ' linked project(s)'
    );
  }
  return `${goal.progress_completed} of ${goal.progress_total} linked task(s) complete`;
}

export function portfolioMeta(portfolio: PortfolioRead): string {
  return (
    portfolio.completed_tasks +
    '/' +
    portfolio.task_count +
    ' tasks complete · ' +
    portfolio.project_count +
    ' project(s) · ' +
    portfolio.overdue_tasks +
    ' overdue'
  );
}
