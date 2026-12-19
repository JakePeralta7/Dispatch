import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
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

const BACKEND_VOCABULARIES = join(
  dirname(fileURLToPath(import.meta.url)),
  '..',
  '..',
  '..',
  'app',
  'vocabularies.py',
);

/** Values of one `Name = Literal[...]` declaration in app/vocabularies.py. */
function backendLiteralValues(
  name: 'StatusCategory' | 'TaskPriority' | 'DueFilter',
): readonly string[] {
  const source = readFileSync(BACKEND_VOCABULARIES, 'utf8');
  const match = new RegExp(`${name} = Literal\\[([^\\]]+)\\]`).exec(source);
  if (match === null) throw new Error(`No ${name} Literal in app/vocabularies.py`);
  return [...match[1].matchAll(/"([^"]+)"/g)].map((entry) => entry[1]);
}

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

  it.each([
    ['StatusCategory', STATUS_CATEGORIES],
    ['TaskPriority', TASK_PRIORITIES],
    ['DueFilter', DUE_VALUES],
  ] as const)('%s matches the backend vocabulary', (name, values) => {
    expect([...values]).toEqual(backendLiteralValues(name));
  });
});
