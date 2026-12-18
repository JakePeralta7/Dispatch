import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';

const read = (relative: string) => readFileSync(new URL(relative, import.meta.url), 'utf8');

describe('shared presentation helpers', () => {
  it('keeps date formatting in features/shared/dates.ts', () => {
    expect(read('../my-tasks/grouping.ts')).not.toMatch(/addDaysToISODate/);
    expect(read('../../pages/InboxPage.tsx')).not.toMatch(/function formatWhen/);
    expect(read('../../pages/TokensPage.tsx')).not.toMatch(
      /function formatWhen|function formatDay/,
    );
  });

  it('keeps errorMessage in api/errors.ts', () => {
    expect(read('../../components/guards.tsx')).not.toMatch(/function errorMessage/);
    expect(read('../../components/board/BoardView.tsx')).not.toMatch(/function errorMessage/);
    for (const file of [
      '../../pages/InboxPage.tsx',
      '../../pages/TokensPage.tsx',
      '../../pages/ProjectPage.tsx',
      '../../components/NewProjectDialog.tsx',
      '../../components/board/NewTaskDialog.tsx',
      '../../components/TaskDetailSubtaskForm.tsx',
      '../../components/TaskAttachments.tsx',
    ]) {
      expect(read(file)).not.toMatch(/instanceof Error\s*\?\s*error\.message/);
    }
  });
});
