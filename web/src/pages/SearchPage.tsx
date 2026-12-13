import { Badge, EmptyState, Input, PageLayout, Skeleton } from '@ui';
import { useState } from 'react';
import { Link } from 'react-router-dom';
import { type SearchResultRead, useSearch } from '../api/hooks';

function ResultRow({ result }: { result: SearchResultRead }) {
  return (
    <li>
      <Link
        to={`/projects/${result.project_id}?task=${result.task_id}`}
        className="flex flex-wrap items-center gap-3 px-4 py-3 hover:bg-bg-muted focus-ring"
      >
        <span className="text-caption font-medium text-fg-muted">{result.key}</span>
        <span className="font-medium text-fg">{result.title}</span>
        <Badge variant="neutral">{result.status.name}</Badge>
        <span className="text-small text-fg-muted">
          {result.project_name} ({result.project_key})
        </span>
        <span className="ms-auto text-caption text-fg-muted">matched in {result.matched_in}</span>
      </Link>
    </li>
  );
}

/**
 * Cross-project task search page (Task 12): the full-page counterpart of
 * the Cmd/Ctrl-K palette. Results deep-link to the project page with the
 * task detail opened via `?task=`.
 */
export function SearchPage() {
  const [query, setQuery] = useState('');
  const search = useSearch(query);
  const results = search.data?.items ?? [];
  const trimmed = query.trim();

  return (
    <PageLayout title="Search" subtitle="Find tasks by key, title, description, or comments">
      <div className="space-y-4">
        <Input
          aria-label="Search tasks"
          placeholder="Search tasks… (e.g. DSP-12 or login)"
          value={query}
          autoFocus
          onChange={(event) => setQuery(event.target.value)}
        />
        {trimmed === '' ? (
          <EmptyState
            title="Search across your projects"
            description="Type a task key like DSP-12, or words from a title, description, or comment. Only projects you can access are searched."
          />
        ) : search.isLoading ? (
          <Skeleton lines={3} />
        ) : search.isError ? (
          <p className="text-body text-danger-700">Search failed. Please try again.</p>
        ) : results.length === 0 ? (
          <EmptyState
            title="No tasks match"
            description={`Nothing matched “${trimmed}” in the projects you can access.`}
          />
        ) : (
          <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
            {results.map((result) => (
              <ResultRow key={result.task_id} result={result} />
            ))}
          </ul>
        )}
      </div>
    </PageLayout>
  );
}
