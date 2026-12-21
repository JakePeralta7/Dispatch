import { existsSync } from 'node:fs';
import path from 'node:path';

/**
 * Absolute web/ root for tests that read built inputs (public/, index.html).
 * Vitest runs with cwd = web/ in package scripts, but a workspace-root run
 * or an editor runner may start higher up, so probe for the marker file.
 */
export function webRoot(): string {
  const candidates = [process.cwd(), path.join(process.cwd(), 'web')];
  for (const candidate of candidates) {
    if (existsSync(path.join(candidate, 'public', 'manifest.json'))) return candidate;
  }
  throw new Error(`Cannot locate the web root from ${process.cwd()}`);
}
