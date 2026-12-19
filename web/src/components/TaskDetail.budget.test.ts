/**
 * FE-03 post-split ratchet for TaskDetail. This module documents and
 * enforces the "TaskDetail under a size budget" acceptance clause, the
 * stable consumer export contract and the lazy subtask-form boundary.
 *
 * Lower the budgets in the same PR as each split move; never raise a
 * budget to make a change pass.
 */

import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const HERE = dirname(fileURLToPath(import.meta.url));
const COMPONENT = join(HERE, 'TaskDetail.tsx');
const SUBTASK_FORM_OWNER = join(HERE, 'task-detail', 'TaskDetailSubtasks.tsx');
const PROJECT_PAGE = join(HERE, '..', 'pages', 'ProjectPage.tsx');
const LINE_BUDGET = 256; // shell lines after the section split; only lower
const STATE_BUDGET = 1; // useState calls left in the shell (conflict message)
const STABLE_RUNTIME_EXPORTS = ['TaskDetail', 'TaskDetailSubtaskFormShell'] as const;

/** Lines in a source file; a single trailing newline does not count as a line. */
function lineCount(source: string): number {
  if (source === '') return 0;
  const body = source.endsWith('\n') ? source.slice(0, -1) : source;
  return body.split('\n').length;
}

/** How many lines a source is over its budget; 0 when within. */
function overBudget(source: string, budget: number): number {
  return Math.max(0, lineCount(source) - budget);
}

/** Index just past a balanced <...> starting at start, or start when none. */
function skipTypeArguments(source: string, start: number): number {
  if (source[start] !== '<') return start;
  let depth = 0;
  for (let index = start; index < source.length; index += 1) {
    const char = source[index];
    if (char === '<') depth += 1;
    else if (char === '>' && source[index - 1] !== '=') {
      depth -= 1;
      if (depth === 0) return index + 1;
    }
  }
  return source.length;
}

/** useState hook calls in a source; the import binding is never counted. */
function countUseState(source: string): number {
  let count = 0;
  const identifier = /\buseState\b/g;
  for (let match = identifier.exec(source); match !== null; match = identifier.exec(source)) {
    let index = skipTypeArguments(source, match.index + match[0].length);
    while (index < source.length && /\s/.test(source[index])) index += 1;
    if (source[index] === '(') count += 1;
  }
  return count;
}

/** Pinned export names absent from a module surface, in declaration order. */
function missingExports(surface: Record<string, unknown>, names: readonly string[]): string[] {
  return names.filter((name) => !Object.hasOwn(surface, name));
}

/** Whether a source keeps the specifier behind lazy(() => import(...)). */
function hasLazyImport(source: string, specifier: string): boolean {
  const escaped = specifier.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const pattern = new RegExp(
    `lazy\\(\\s*(?:\\(\\s*\\)\\s*=>\\s*)?import\\(\\s*['"]${escaped}['"]\\s*\\)`,
  );
  return pattern.test(source);
}

describe('TaskDetail size budget', () => {
  it('test_task_detail_is_within_the_documented_budget', () => {
    const source = readFileSync(COMPONENT, 'utf8');
    const over = overBudget(source, LINE_BUDGET);
    expect(
      over,
      `TaskDetail.tsx is ${over} line(s) over its ${LINE_BUDGET}-line budget. Lower LINE_BUDGET in the split PR; do not raise it.`,
    ).toBe(0);
  });

  it('test_budget_helper_reports_growth', () => {
    expect(overBudget('one\ntwo\nthree\n', 2)).toBe(1);
    expect(overBudget('one\ntwo\nthree\n', 3)).toBe(0);
  });

  it('test_task_detail_state_budget_does_not_grow', () => {
    const source = readFileSync(COMPONENT, 'utf8');
    const states = countUseState(source);
    expect(
      states,
      `TaskDetail.tsx has ${states} useState calls, over STATE_BUDGET=${STATE_BUDGET}. Lower the budget when useTaskDrafts lands.`,
    ).toBeLessThanOrEqual(STATE_BUDGET);
  });

  it('test_state_helper_counts_calls_not_the_import', () => {
    const source = "import { useState } from 'react';\nconst [a, setA] = useState(0);\n";
    expect(countUseState(source)).toBe(1);
  });

  it('test_stable_consumer_exports_remain', async () => {
    const module = { ...(await import('./TaskDetail')) };
    expect(missingExports(module, STABLE_RUNTIME_EXPORTS)).toEqual([]);
    for (const name of STABLE_RUNTIME_EXPORTS) {
      expect(typeof module[name]).toBe('function');
    }
    expect(readFileSync(PROJECT_PAGE, 'utf8')).toContain(
      "import { TaskDetail } from '../components/TaskDetail';",
    );
  });

  it('test_missing_export_helper_flags_a_removed_export', () => {
    expect(missingExports({ TaskDetail: () => null }, STABLE_RUNTIME_EXPORTS)).toEqual([
      'TaskDetailSubtaskFormShell',
    ]);
  });

  it('test_subtask_form_stays_lazily_loaded', () => {
    // The lazy boundary moved with the Subtasks section; the shell still
    // re-exports its loading shell for consumers.
    const source = readFileSync(SUBTASK_FORM_OWNER, 'utf8');
    expect(
      hasLazyImport(source, '../TaskDetailSubtaskForm'),
      'TaskDetailSubtaskForm must stay behind lazy(() => import(...)); a split must not turn the boundary into a static import.',
    ).toBe(true);
  });

  it('test_lazy_helper_rejects_a_static_import', () => {
    const source = "import TaskDetailSubtaskForm from './TaskDetailSubtaskForm';\n";
    expect(hasLazyImport(source, './TaskDetailSubtaskForm')).toBe(false);
  });
});
