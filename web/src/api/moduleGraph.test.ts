import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/**
 * Module-graph ratchet for the query-key hub.
 *
 * 1. features/board must not import api/hooks again (it owns its wire types
 *    on top of the generated schema), so the hooks <-> board cycle cannot
 *    come back.
 * 2. api/queryKeys.ts stays a leaf: no imports at all.
 * 3. api/hooks.ts owns no query key anymore; it re-exports the key module.
 *
 * The source root comes from import.meta.url, never process.cwd(), so the
 * assertions hold wherever vitest is started from.
 */
// Under the jsdom environment `new URL('..', import.meta.url)` resolves against the
// document origin, so walk up from the real file path instead.
const srcRoot = dirname(dirname(fileURLToPath(import.meta.url)));
const boardDir = join(srcRoot, 'features', 'board');
const hooksPath = join(srcRoot, 'api', 'hooks.ts');
const queryKeysPath = join(srcRoot, 'api', 'queryKeys.ts');

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sourceFiles(path);
    return /\.(ts|tsx)$/.test(name) ? [path] : [];
  });
}

function importSpecifiers(path: string): string[] {
  const text = readFileSync(path, 'utf8');
  return [...text.matchAll(/(?:from|import)\s*\(?\s*['"]([^'"]+)['"]/g)].map((match) => match[1]);
}

function relativeLabel(path: string): string {
  return path.slice(srcRoot.length).replace(/\\/g, '/');
}

describe('features/board import graph', () => {
  it('does not import the api hooks hub from any board source file', () => {
    const violations = sourceFiles(boardDir).flatMap((path) =>
      importSpecifiers(path)
        .filter(
          (specifier) =>
            specifier === 'hooks' ||
            specifier.endsWith('/hooks') ||
            specifier === 'api/hooks' ||
            specifier.endsWith('/api/hooks'),
        )
        .map((specifier) => `${relativeLabel(path)} imports ${specifier}`),
    );
    expect(violations).toEqual([]);
  });
});

describe('board type ownership', () => {
  const BOARD_WIRE_TYPES = ['BoardColumn', 'BoardColumns', 'TaskMovePayload'] as const;

  it('features/board owns the board wire types and no other module redeclares them', () => {
    const board = readFileSync(join(boardDir, 'board.ts'), 'utf8');
    const types = readFileSync(join(srcRoot, 'api', 'types.ts'), 'utf8');
    const hooks = readFileSync(hooksPath, 'utf8');
    for (const name of BOARD_WIRE_TYPES) {
      expect(board, `features/board/board.ts must declare ${name}`).toMatch(
        new RegExp(`export type ${name}\\b`),
      );
      expect(types, `api/types.ts must not redeclare ${name}`).not.toMatch(
        new RegExp(`export type ${name}\\b`),
      );
      expect(hooks, `hooks.ts must not re-export ${name}`).not.toMatch(
        new RegExp(`^\\s*${name},$`, 'm'),
      );
    }
  });
});

describe('api type barrel', () => {
  it('hooks.ts re-exports the generated type aliases from ./types without a hand list', () => {
    const hooks = readFileSync(hooksPath, 'utf8');

    expect(hooks).toMatch(/export type \* from '\.\/types';/);
    expect(importSpecifiers(hooksPath)).toContain('./types');
    expect(hooks).not.toMatch(/^export type \{\s*$/m);
  });
});

describe('api query-key module boundary', () => {
  it('queryKeys.ts is the leaf owner and hooks.ts only re-exports it', () => {
    expect(importSpecifiers(queryKeysPath)).toEqual([]);

    const hooks = readFileSync(hooksPath, 'utf8');
    const declarations = hooks
      .split('\n')
      .filter((line) => /^export const \w+QueryKey\b/.test(line));
    expect(declarations).toEqual([]);
    expect(importSpecifiers(hooksPath)).toContain('./queryKeys');
    expect(hooks).toMatch(/from '\.\/queryKeys'/);
  });
});
