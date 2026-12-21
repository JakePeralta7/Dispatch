import { describe, expect, it } from 'vitest';
import type { GoalSummaryRead, PortfolioRead } from '../api/types';
import {
  GOAL_STATUS_LABELS,
  goalStatusTone,
  groupGoals,
  HEALTH_LABELS,
  healthTone,
  portfolioMeta,
  progressDescription,
} from './goals';

const base: GoalSummaryRead = {
  id: 1,
  workspace_id: 1,
  title: 'Retention',
  description: null,
  kind: 'objective',
  parent_goal_id: null,
  owner_id: 1,
  owner_display_name: 'Alice',
  status: 'on_track',
  progress_mode: 'manual',
  progress: 40,
  progress_total: 0,
  progress_completed: 0,
  linked_project_count: 0,
  linked_task_count: 0,
  can_write: true,
  version: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

describe('goal helpers', () => {
  it('groups key results under their objective and keeps orphans separate', () => {
    const groups = groupGoals([
      { ...base, id: 2, title: 'NRR', kind: 'key_result', parent_goal_id: 1 },
      base,
      { ...base, id: 3, title: 'Loose KR', kind: 'key_result', parent_goal_id: null },
      { ...base, id: 4, title: 'Missing parent', kind: 'key_result', parent_goal_id: 99 },
    ]);
    expect(groups.objectives.map((goal) => goal.id)).toEqual([1]);
    expect(groups.keyResults.get(1)?.map((goal) => goal.title)).toEqual(['NRR']);
    expect(groups.keyResults.get(null)?.map((goal) => goal.title)).toEqual([
      'Loose KR',
      'Missing parent',
    ]);
  });

  it('describes manual, project and task rollups', () => {
    expect(progressDescription(base)).toBe('Manual progress');
    expect(
      progressDescription({
        ...base,
        progress_mode: 'projects',
        progress_total: 5,
        progress_completed: 2,
        linked_project_count: 2,
      }),
    ).toContain('2 of 5');
    expect(
      progressDescription({
        ...base,
        progress_mode: 'tasks',
        progress_total: 3,
        progress_completed: 1,
      }),
    ).toBe('1 of 3 linked task(s) complete');
  });

  it('maps health and status to badge tones and labels', () => {
    expect(goalStatusTone('on_track')).toBe('success');
    expect(goalStatusTone('at_risk')).toBe('warning');
    expect(goalStatusTone('off_track')).toBe('danger');
    expect(goalStatusTone('not_started')).toBe('neutral');
    expect(healthTone('no_projects')).toBe('neutral');
    expect(GOAL_STATUS_LABELS.off_track).toBe('Off track');
    expect(HEALTH_LABELS.no_tasks).toBe('No tasks');
  });

  it('summarises portfolio counts', () => {
    const portfolio: PortfolioRead = {
      id: 1,
      workspace_id: 1,
      name: 'Core',
      description: null,
      owner_id: 1,
      owner_display_name: 'Alice',
      health: 'on_track',
      project_count: 2,
      task_count: 4,
      completed_tasks: 3,
      open_tasks: 1,
      overdue_tasks: 0,
      completion_percent: 75,
      can_write: true,
      version: 1,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    };
    expect(portfolioMeta(portfolio)).toBe('3/4 tasks complete · 2 project(s) · 0 overdue');
  });
});
