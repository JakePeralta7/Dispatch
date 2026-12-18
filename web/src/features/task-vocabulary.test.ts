import { describe, expect, it } from 'vitest';
import {
  DUE_LABELS,
  DUE_VALUES,
  isDueFilter,
  isStatusCategory,
  STATUS_CATEGORIES,
  STATUS_CATEGORY_LABELS,
  TASK_PRIORITIES,
  TASK_PRIORITY_LABELS,
} from './task-vocabulary';

function assertVocabulary<T extends string>(values: readonly T[], labels: Record<T, string>): void {
  expect(new Set(values).size).toBe(values.length);
  expect(Object.keys(labels).sort()).toEqual([...values].sort());
}

describe('task vocabulary', () => {
  it('status categories are unique and fully labelled', () => {
    assertVocabulary(STATUS_CATEGORIES, STATUS_CATEGORY_LABELS);
  });

  it('task priorities are unique and fully labelled', () => {
    assertVocabulary(TASK_PRIORITIES, TASK_PRIORITY_LABELS);
  });

  it('due filters are unique and fully labelled', () => {
    assertVocabulary(DUE_VALUES, DUE_LABELS);
  });

  it('status category guard accepts canonical values only', () => {
    for (const value of STATUS_CATEGORIES) expect(isStatusCategory(value)).toBe(true);
    for (const value of ['bogus', '', null, 1]) expect(isStatusCategory(value)).toBe(false);
  });

  it('due filter guard accepts canonical values only', () => {
    for (const value of DUE_VALUES) expect(isDueFilter(value)).toBe(true);
    for (const value of ['bogus', '', null, 1]) expect(isDueFilter(value)).toBe(false);
  });
});
