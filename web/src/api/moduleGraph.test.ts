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
  for (const path of sourceFiles(boardDir)) {
    it(`${relativeLabel(path)} does not import the api hooks hub`, () => {
      const hooksImports = importSpecifiers(path).filter(
        (specifier) =>
          specifier === 'hooks' ||
          specifier.endsWith('/hooks') ||
          specifier === 'api/hooks' ||
          specifier.endsWith('/api/hooks'),
      );
      expect(hooksImports).toEqual([]);
    });
  }
});

describe('board type ownership', () => {
  const BOARD_WIRE_TYPES = ['BoardColumn', 'BoardColumns', 'TaskMovePayload'] as const;

  it('features/board declares the board wire types', () => {
    const board = readFileSync(join(boardDir, 'board.ts'), 'utf8');
    for (const name of BOARD_WIRE_TYPES) {
      expect(board, name).toMatch(new RegExp(`export type ${name}\\b`));
    }
  });

  it('api/types does not redeclare board wire types', () => {
    const types = readFileSync(join(srcRoot, 'api', 'types.ts'), 'utf8');
    for (const name of BOARD_WIRE_TYPES) {
      expect(types, name).not.toMatch(new RegExp(`export type ${name}\\b`));
    }
  });

  it('hooks hub does not re-export board wire types', () => {
    const hooks = readFileSync(hooksPath, 'utf8');
    for (const name of BOARD_WIRE_TYPES) {
      expect(hooks, name).not.toMatch(new RegExp('^\\s*' + name + ',$', 'm'));
    }
  });
});

describe('api query-key module boundary', () => {
  it('queryKeys.ts is a leaf module with no imports', () => {
    expect(importSpecifiers(queryKeysPath)).toEqual([]);
  });

  it('hooks.ts declares no query key', () => {
    const declarations = readFileSync(hooksPath, 'utf8')
      .split('\n')
      .filter((line) => /^export const \w+QueryKey\b/.test(line));
    expect(declarations).toEqual([]);
  });

  it('hooks.ts re-exports the query-key module', () => {
    expect(importSpecifiers(hooksPath)).toContain('./queryKeys');
    expect(readFileSync(hooksPath, 'utf8')).toMatch(/from '\.\/queryKeys'/);
  });
});
