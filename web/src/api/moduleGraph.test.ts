import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/**
 * Module-graph ratchet for the query-key hub.
 *
 * 1. features/board must not import api/hooks again (it only needs wire types,
 *    which live in api/types), so the hooks <-> board cycle cannot come back.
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

describe('api query-key module boundary', () => {
  const extracted = existsSync(queryKeysPath);

  it.runIf(extracted)('queryKeys.ts is a leaf module with no imports', () => {
    expect(importSpecifiers(queryKeysPath)).toEqual([]);
  });

  it.runIf(extracted)('hooks.ts declares no query key', () => {
    const declarations = readFileSync(hooksPath, 'utf8')
      .split('\n')
      .filter((line) => /^export const \w+QueryKey\b/.test(line));
    expect(declarations).toEqual([]);
  });

  it.runIf(extracted)('hooks.ts re-exports the query-key module', () => {
    expect(importSpecifiers(hooksPath)).toContain('./queryKeys');
    expect(readFileSync(hooksPath, 'utf8')).toMatch(/from '\.\/queryKeys'/);
  });
});
