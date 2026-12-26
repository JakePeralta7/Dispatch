import { Dialog, Input } from '@ui';
import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { type SearchResultRead, useSearch } from '../api/hooks';
import { requestLeave } from '../features/settings/leaveGuardState';

/**
 * Dispatch search palette (Task 12): the shared ui-components
 * CommandPalette is navigation-only, so this variant queries the real
 * cross-project search endpoint and deep-links to
 * `/projects/{id}?task={taskId}`, which ProjectPage opens as detail.
 * AppLayout owns the header trigger and Cmd/Ctrl-K shortcut, rendering this
 * palette through its `renderPalette` slot. The shared shortcut ignores
 * form-field targets, so Escape or the dialog close button dismisses the
 * palette while its autofocused search input has focus.
 */
export function SearchPalette({ open, onClose }: { open: boolean; onClose: () => void }) {
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const navigate = useNavigate();
  const search = useSearch(query, open);
  const results: SearchResultRead[] = search.data?.items ?? [];

  // Reset the query whenever the palette (re)opens.
  useEffect(() => {
    if (open) {
      setQuery('');
      setActiveIndex(0);
    }
  }, [open]);

  const goTo = (result: SearchResultRead) => {
    onClose();
    // A settings draft can still be dirty behind the palette: let its leave
    // guard confirm before navigating (immediate when nothing is dirty).
    requestLeave(() => navigate(`/projects/${result.project_id}?task=${result.task_id}`));
  };

  const handleKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'ArrowDown' && results.length > 0) {
      event.preventDefault();
      setActiveIndex((index) => Math.min(index + 1, results.length - 1));
    } else if (event.key === 'ArrowUp' && results.length > 0) {
      event.preventDefault();
      setActiveIndex((index) => Math.max(index - 1, 0));
    } else if (event.key === 'Enter' && results.length > 0) {
      event.preventDefault();
      const result = results[Math.min(activeIndex, results.length - 1)];
      if (result) goTo(result);
    }
  };

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      title="Search tasks"
      description="Search by key, title, description, or comments across your projects."
    >
      <div className="space-y-3">
        <Input
          ref={inputRef}
          aria-label="Search tasks"
          placeholder="Search tasks… (e.g. DSP-12 or login)"
          value={query}
          autoFocus
          onChange={(event) => {
            setQuery(event.target.value);
            setActiveIndex(0);
          }}
          onKeyDown={handleKeyDown}
        />
        {query.trim() !== '' && results.length === 0 && !search.isLoading ? (
          <p className="text-body text-fg-muted">No tasks match “{query.trim()}”.</p>
        ) : null}
        {results.length > 0 ? (
          <ul className="max-h-80 overflow-y-auto">
            {results.map((result, index) => (
              <li key={result.task_id} aria-current={index === activeIndex || undefined}>
                <Link
                  to={`/projects/${result.project_id}?task=${result.task_id}`}
                  onClick={onClose}
                  onMouseEnter={() => setActiveIndex(index)}
                  className={`flex flex-wrap items-center gap-2 rounded-md px-2 py-2 hover:bg-bg-muted focus-ring ${
                    index === activeIndex ? 'bg-bg-muted' : ''
                  }`}
                >
                  <span className="text-caption font-medium text-fg-muted">{result.key}</span>
                  <span className="font-medium text-fg">{result.title}</span>
                  <span className="text-small text-fg-muted">
                    {result.project_name} ({result.project_key})
                  </span>
                  <span className="ms-auto text-caption text-fg-muted">
                    matched in {result.matched_in}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </Dialog>
  );
}
