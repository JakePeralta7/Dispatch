/**
 * RichTextEditor: the lazy seam for the one Lexical wrapper used for task
 * descriptions and comments. The Lexical implementation lives in
 * RichTextEditorImpl.tsx and is dynamically imported here, so Lexical
 * leaves the entry chunk and loads only when an editor actually mounts
 * (TaskDetail's description, comment edit/read-only and composer editors
 * all route through this seam). Editor state ownership is unchanged:
 * callers (TaskDetail) still own the draft JSON via initialJson/onChange;
 * this seam forwards every prop verbatim and adds only the Suspense
 * fallback and the @ui ErrorBoundary below. The pure JSON helpers live in
 * editorJson.ts (no Lexical imports) and are re-exported here so existing
 * imports keep working without pulling Lexical into the entry chunk.
 *
 * Loading fallback: an editor-area-only shell with the same border,
 * toolbar height and content min-height as the real editor, so nothing
 * outside the editor area shifts; the placeholder (pure-JSON chrome, no
 * Lexical needed) renders immediately. Load failure reuses the shared
 * @ui ErrorBoundary (the same component App.tsx and router.tsx use),
 * scoped to this editor with a geometry-preserving fallback and a
 * user-triggered Reload; stale-chunk failures are normally recovered
 * earlier by the vite:preloadError handler (see preloadError.ts).
 */

import { Button, ErrorBoundary } from '@ui';
import { lazy, Suspense } from 'react';
import { type EditorJson, editorJsonIsEmpty } from './editorJson';

export type { EditorJson } from './editorJson';
export {
  allowedLinkUrl,
  editorJsonIsEmpty,
  isAllowedLinkHref,
  normalizeEditorJson,
  sanitizeEditorLinks,
} from './editorJson';

/** One user the composer can autocomplete after an @ trigger. */
export interface Mentionable {
  id: number;
  username: string;
  displayName: string;
}

export interface RichTextEditorProps {
  /** Document to load at mount; ignored on later prop changes (remount via key). */
  initialJson?: EditorJson | null;
  /** Emits normalized Lexical JSON, or null when the editor becomes empty. */
  onChange?: (json: EditorJson | null) => void;
  editable?: boolean;
  /** compact drops code/list buttons (comment composer). */
  variant?: 'full' | 'compact';
  placeholder?: string;
  ariaLabel?: string;
  className?: string;
  /** When set, typing @ offers these users and inserts @username as text. */
  mentionables?: readonly Mentionable[];
}

const RichTextEditorImpl = lazy(() => import('./RichTextEditorImpl'));

// Shell/content classes mirror RichTextEditorImpl's so the fallback
// occupies exactly the editor's geometry. Keep the two in step.
function editorShellClass(editable: boolean, className: string): string {
  return editable
    ? `rounded-lg border border-border bg-bg-surface focus-within:border-border-focus focus-within:ring-1 focus-within:ring-border-focus ${className}`
    : className;
}

function editorContentClass(variant: 'full' | 'compact'): string {
  return `${variant === 'compact' ? 'min-h-16' : 'min-h-24'} px-3 py-2 text-base sm:text-sm text-fg focus-ring`;
}

function EditorToolbarPlaceholder() {
  // h-11 matches the icon buttons' height inside the real toolbar row.
  return (
    <div
      className="flex flex-wrap items-center gap-0.5 border-b border-border px-1.5 py-1"
      aria-hidden="true"
    >
      <span className="h-11 w-11 shrink-0" />
    </div>
  );
}

function EditorLoadingFallback({
  initialJson = null,
  editable = true,
  variant = 'full',
  placeholder,
  className = '',
}: RichTextEditorProps) {
  const showPlaceholder =
    editable && placeholder !== undefined && placeholder !== '' && editorJsonIsEmpty(initialJson);
  return (
    <div className={editorShellClass(editable, className)}>
      {editable ? <EditorToolbarPlaceholder /> : null}
      <div className="relative">
        <div className={editorContentClass(variant)} aria-hidden="true" />
        {showPlaceholder ? (
          <span className="pointer-events-none absolute left-3 top-2 text-sm text-fg-faint">
            {placeholder}
          </span>
        ) : null}
      </div>
    </div>
  );
}

function EditorErrorFallback({
  editable = true,
  variant = 'full',
  className = '',
}: RichTextEditorProps) {
  return (
    <div className={editorShellClass(editable, className)} role="alert">
      {editable ? <EditorToolbarPlaceholder /> : null}
      <div className={editorContentClass(variant)}>
        <p className="text-sm text-danger-700">Could not load the editor.</p>
        <div className="mt-2">
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => window.location.reload()}
          >
            Reload
          </Button>
        </div>
      </div>
    </div>
  );
}

export function RichTextEditor(props: RichTextEditorProps) {
  return (
    <ErrorBoundary fallback={<EditorErrorFallback {...props} />}>
      <Suspense fallback={<EditorLoadingFallback {...props} />}>
        <RichTextEditorImpl {...props} />
      </Suspense>
    </ErrorBoundary>
  );
}
