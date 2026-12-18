#!/usr/bin/env node
/**
 * Proves every TanStack query key comes from the single owner module,
 * src/api/queryKeys.ts, which exports the named *QueryKey constants and
 * factories (Dispatch's equivalent of Gateway's QUERY_KEYS object;
 * Gateway's scripts/check-api.mjs is the reference guard).
 *
 * Rules, applied to every .ts/.tsx file under src/ (owner included):
 * 1. Every `queryKey:` value (useQuery/queryOptions/useInfiniteQuery,
 *    invalidateQueries, removeQueries, cancelQueries, ...) must reference
 *    a *QueryKey constant/factory and must not contain an array literal.
 * 2. No file - owner included - may reference a *QueryKey name that the
 *    owner does not export, so a key defined ad hoc elsewhere fails even
 *    when rule 1's shape is satisfied.
 * 3. Outside the owner, no *QueryKey may be spread (...xQueryKey); add a
 *    named factory instead (Gateway's ...QUERY_KEYS rule).
 *
 * Known scope delta vs Gateway: positional key arguments that are not
 * `queryKey:` properties (setQueryData(key, ...), getQueryData(key))
 * are not scanned - the same limitation as Gateway's guard, which scans
 * only `queryKey:` occurrences. All Dispatch positional uses pass an
 * owner constant/factory or a local derived from one.
 *
 * Wired into `pnpm check:api` (Dispatch's check:api was previously only
 * the OpenAPI gen + git-diff chain; this script is appended to it).
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const webRoot = dirname(dirname(fileURLToPath(import.meta.url)));
const ownerPath = join(webRoot, 'src', 'api', 'queryKeys.ts');
const sourceDir = join(webRoot, 'src');
const errors = [];

const ownerSource = readFileSync(ownerPath, 'utf8');
const declaredKeys = new Set(
  [...ownerSource.matchAll(/export const ([A-Za-z_$][\w$]*QueryKey)\b/g)].map((m) => m[1]),
);
if (declaredKeys.size === 0) {
  errors.push('src/api/queryKeys.ts: no exported *QueryKey constants/factories found');
}

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return walk(path);
    return /\.(ts|tsx)$/.test(name) ? [path] : [];
  });
}

const keyRef = /\b([A-Za-z_$][\w$]*QueryKey)\b/g;
let scanned = 0;
for (const path of walk(sourceDir)) {
  const text = readFileSync(path, 'utf8');
  const label = path.slice(webRoot.length + 1).replace(/\\/g, '/');
  scanned += 1;

  let position = 0;
  while (true) {
    const match = /queryKey\s*:/g.exec(text.slice(position));
    if (!match) break;
    const start = position + match.index;
    // Value runs to the first depth-0 ',', '}' or unmatched ')'. (Gateway's
    // plain next-property split also works there, but a trailing
    // `queryKey: x });` would let the window swallow later array literals.)
    const rest = text.slice(start + match[0].length, start + match[0].length + 260);
    let depth = 0;
    let end = rest.length;
    for (let i = 0; i < rest.length; i += 1) {
      const ch = rest[i];
      if (ch === '(' || ch === '{' || ch === '[') depth += 1;
      else if (ch === ')' || ch === '}') {
        if (depth === 0) {
          end = i;
          break;
        }
        depth -= 1;
      } else if (ch === ']' && depth === 0) {
        end = i;
        break;
      } else if (ch === ',' && depth === 0) {
        end = i;
        break;
      }
    }
    const value = rest.slice(0, end);
    keyRef.lastIndex = 0;
    if (!keyRef.test(value) || /\[/.test(value)) {
      const line = text.slice(0, start).split('\n').length;
      errors.push(
        `${label}:${line} declares an ad-hoc queryKey outside the queryKeys.ts key owner`,
      );
    }
    position = start + match[0].length;
  }

  if (/\.\.\.[A-Za-z_$][\w$]*QueryKey\b/.test(text) && path !== ownerPath) {
    errors.push(
      `${label} spreads a *QueryKey; add a named factory in src/api/queryKeys.ts instead`,
    );
  }

  keyRef.lastIndex = 0;
  const reported = new Set();
  for (const match of text.matchAll(keyRef)) {
    if (!declaredKeys.has(match[1]) && !reported.has(match[1])) {
      reported.add(match[1]);
      errors.push(
        `${label} references unknown ${match[1]}; query keys are owned by src/api/queryKeys.ts`,
      );
    }
  }
}

if (errors.length > 0) {
  console.error('Query-key ownership check failed:');
  for (const error of errors) console.error(`  -${error}`);
  process.exit(1);
}
console.log(
  `Query-key ownership OK: ${declaredKeys.size} *QueryKey exports in src/api/queryKeys.ts, ${scanned} files scanned.`,
);
