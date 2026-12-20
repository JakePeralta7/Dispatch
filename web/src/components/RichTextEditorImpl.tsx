/**
 * RichTextEditorImpl: the Lexical implementation behind the
 * RichTextEditor lazy seam (RichTextEditor.tsx), dynamically imported so
 * Lexical stays out of the entry chunk. The one Lexical wrapper used for
 * task descriptions and comments. Editor JSON is the source of truth — onChange emits Lexical
 * JSON (or null for an empty, paragraph-only editor) and the server derives
 * plain text; this component never sends derived text itself.
 *
 * Scope fences (Task 10): no inline images, no co-editing. Mentions are
 * plain @username text with an autocomplete helper (the server resolves them);
 * there is no custom Lexical mention node. The compact variant (comments)
 * drops the code/list toolbar buttons.
 * Read-only mode renders the same Lexical tree with editable=false and no
 * toolbar. Callers remount via React key when the initial document changes
 * (different task/comment, or a conflict reload); Lexical only applies
 * initialJson at mount.
 */

import { CodeHighlightNode, CodeNode } from '@lexical/code';
import { $isLinkNode, LinkNode, TOGGLE_LINK_COMMAND } from '@lexical/link';
import {
  INSERT_ORDERED_LIST_COMMAND,
  INSERT_UNORDERED_LIST_COMMAND,
  ListItemNode,
  ListNode,
} from '@lexical/list';
import { LexicalComposer } from '@lexical/react/LexicalComposer';
import { useLexicalComposerContext } from '@lexical/react/LexicalComposerContext';
import { ContentEditable } from '@lexical/react/LexicalContentEditable';
import { LexicalErrorBoundary } from '@lexical/react/LexicalErrorBoundary';
import { HistoryPlugin } from '@lexical/react/LexicalHistoryPlugin';
import { LinkPlugin } from '@lexical/react/LexicalLinkPlugin';
import { ListPlugin } from '@lexical/react/LexicalListPlugin';
import { OnChangePlugin } from '@lexical/react/LexicalOnChangePlugin';
import { RichTextPlugin } from '@lexical/react/LexicalRichTextPlugin';
import { HeadingNode, QuoteNode } from '@lexical/rich-text';
import { Button } from '@ui';
import {
  $getSelection,
  $isRangeSelection,
  $isTextNode,
  COMMAND_PRIORITY_HIGH,
  type EditorState,
  FORMAT_TEXT_COMMAND,
  KEY_DOWN_COMMAND,
  REDO_COMMAND,
  UNDO_COMMAND,
} from 'lexical';
import { Bold, Code, Italic, Link2, List, ListOrdered, Redo2, Undo2 } from 'lucide-react';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import {
  allowedLinkUrl,
  type EditorJson,
  editorJsonIsEmpty,
  isAllowedLinkHref,
  normalizeEditorJson,
  sanitizeEditorLinks,
} from './editorJson';
import { mentionQueryBeforeCaret } from './mentionQuery';
import type { Mentionable, RichTextEditorProps } from './RichTextEditor';

const EDITOR_THEME = {
  paragraph: 'mb-2 last:mb-0',
  heading: {
    h1: 'text-xl font-semibold mb-2',
    h2: 'text-lg font-semibold mb-2',
    h3: 'text-base font-semibold mb-1',
  },
  quote: 'border-l-2 border-border pl-3 text-fg-muted mb-2',
  list: {
    ul: 'list-disc pl-5 mb-2',
    ol: 'list-decimal pl-5 mb-2',
    listitem: 'mb-0.5',
  },
  link: 'text-accent-600 underline',
  code: 'block rounded-md bg-bg-muted p-3 font-mono text-sm whitespace-pre-wrap mb-2',
  text: {
    bold: 'font-bold',
    italic: 'italic',
    code: 'rounded bg-bg-muted px-1 font-mono text-sm',
  },
} as const;

const EDITOR_NODES = [
  HeadingNode,
  QuoteNode,
  ListNode,
  ListItemNode,
  LinkNode,
  CodeNode,
  CodeHighlightNode,
];

function handleEditorError(error: Error): void {
  // Lexical surfaces invariant violations here; keep production quiet and
  // leave the console signal for development.
  if (import.meta.env.DEV) {
    console.error(error);
  }
}

function ToolbarButton({
  label,
  onClick,
  children,
}: {
  label: string;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      aria-label={label}
      title={label}
      onClick={onClick}
    >
      {children}
    </Button>
  );
}

function EditorToolbar({ compact }: { compact: boolean }) {
  const [editor] = useLexicalComposerContext();
  const [linkError, setLinkError] = useState<string | null>(null);

  const toggleLink = () => {
    let hasLink = false;
    editor.getEditorState().read(() => {
      const selection = $getSelection();
      if (!$isRangeSelection(selection)) return;
      let node: ReturnType<typeof selection.anchor.getNode> | null = selection.anchor.getNode();
      while (node !== null) {
        if ($isLinkNode(node)) {
          hasLink = true;
          break;
        }
        node = node.getParent();
      }
    });
    if (hasLink) {
      setLinkError(null);
      editor.dispatchCommand(TOGGLE_LINK_COMMAND, null);
      return;
    }
    let url: string | null = null;
    try {
      url = window.prompt('Link URL');
    } catch {
      url = null;
    }
    if (url === null || url.trim() === '') return;
    const accepted = allowedLinkUrl(url);
    if (accepted === null) {
      setLinkError('Links must start with http://, https://, or mailto:');
      return;
    }
    setLinkError(null);
    editor.dispatchCommand(TOGGLE_LINK_COMMAND, accepted);
  };

  return (
    <div className="flex flex-wrap items-center gap-0.5 border-b border-border px-1.5 py-1">
      <ToolbarButton
        label="Bold"
        onClick={() => editor.dispatchCommand(FORMAT_TEXT_COMMAND, 'bold')}
      >
        <Bold size={16} aria-hidden="true" />
      </ToolbarButton>
      <ToolbarButton
        label="Italic"
        onClick={() => editor.dispatchCommand(FORMAT_TEXT_COMMAND, 'italic')}
      >
        <Italic size={16} aria-hidden="true" />
      </ToolbarButton>
      {compact ? null : (
        <ToolbarButton
          label="Code"
          onClick={() => editor.dispatchCommand(FORMAT_TEXT_COMMAND, 'code')}
        >
          <Code size={16} aria-hidden="true" />
        </ToolbarButton>
      )}
      <ToolbarButton label="Link" onClick={toggleLink}>
        <Link2 size={16} aria-hidden="true" />
      </ToolbarButton>
      {linkError !== null ? (
        <span role="alert" className="px-1 text-caption text-danger-700">
          {linkError}
        </span>
      ) : null}
      {compact ? null : (
        <>
          <ToolbarButton
            label="Bulleted list"
            onClick={() => editor.dispatchCommand(INSERT_UNORDERED_LIST_COMMAND, undefined)}
          >
            <List size={16} aria-hidden="true" />
          </ToolbarButton>
          <ToolbarButton
            label="Numbered list"
            onClick={() => editor.dispatchCommand(INSERT_ORDERED_LIST_COMMAND, undefined)}
          >
            <ListOrdered size={16} aria-hidden="true" />
          </ToolbarButton>
        </>
      )}
      <span className="mx-1 h-4 w-px bg-border" aria-hidden="true" />
      <ToolbarButton label="Undo" onClick={() => editor.dispatchCommand(UNDO_COMMAND, undefined)}>
        <Undo2 size={16} aria-hidden="true" />
      </ToolbarButton>
      <ToolbarButton label="Redo" onClick={() => editor.dispatchCommand(REDO_COMMAND, undefined)}>
        <Redo2 size={16} aria-hidden="true" />
      </ToolbarButton>
    </div>
  );
}

/**
 * Session-side link defence: pasted or otherwise inserted link nodes with
 * a non-allowlisted href are unwrapped (children kept, anchor dropped).
 * Stored documents are additionally sanitized at mount (see
 * sanitizeEditorLinks), which covers the read-only rendering path.
 */
function LinkSafetyPlugin() {
  const [editor] = useLexicalComposerContext();
  useEffect(() => {
    return editor.registerNodeTransform(LinkNode, (node) => {
      if (isAllowedLinkHref(node.getURL())) return;
      for (const child of node.getChildren()) {
        node.insertBefore(child);
      }
      node.remove();
    });
  }, [editor]);
  return null;
}

/**
 * Plain-text @mention autocomplete: watches the text before the caret for an
 * @token, lists matching members below the editor and replaces the token with
 * @username when picked. The document stays ordinary text; the server parses
 * and resolves mentions, so no custom Lexical node is involved.
 */
function MentionAutocompletePlugin({ mentionables }: { mentionables: readonly Mentionable[] }) {
  const [editor] = useLexicalComposerContext();
  const [query, setQuery] = useState<string | null>(null);
  const [activeIndex, setActiveIndex] = useState(0);

  useEffect(() => {
    return editor.registerUpdateListener(({ editorState }) => {
      editorState.read(() => {
        const selection = $getSelection();
        if (!$isRangeSelection(selection) || !selection.isCollapsed()) {
          setQuery(null);
          return;
        }
        const node = selection.anchor.getNode();
        if (!$isTextNode(node)) {
          setQuery(null);
          return;
        }
        const before = node.getTextContent().slice(0, selection.anchor.offset);
        setQuery(mentionQueryBeforeCaret(before));
        setActiveIndex(0);
      });
    });
  }, [editor]);

  const needle = (query ?? '').toLowerCase();
  const matches =
    query === null
      ? []
      : mentionables
          .filter((mentionable) => mentionable.username.toLowerCase().startsWith(needle))
          .slice(0, 5);

  const insert = useCallback(
    (mentionable: Mentionable) => {
      editor.update(() => {
        const selection = $getSelection();
        if (!$isRangeSelection(selection)) return;
        // Remove the typed "@query" before inserting the full mention.
        for (let index = 0; index < (query?.length ?? 0) + 1; index += 1) {
          selection.deleteCharacter(true);
        }
        selection.insertText('@' + mentionable.username + ' ');
      });
      setQuery(null);
    },
    [editor, query],
  );

  // Keyboard access: arrows move the active option, Enter inserts, Escape
  // dismisses. Registered as a Lexical command so the editable keeps focus.
  useEffect(() => {
    if (query === null || matches.length === 0) return;
    return editor.registerCommand(
      KEY_DOWN_COMMAND,
      (event: KeyboardEvent) => {
        if (event.key === 'ArrowDown') {
          event.preventDefault();
          setActiveIndex((index) => (index + 1) % matches.length);
          return true;
        }
        if (event.key === 'ArrowUp') {
          event.preventDefault();
          setActiveIndex((index) => (index - 1 + matches.length) % matches.length);
          return true;
        }
        if (event.key === 'Enter') {
          event.preventDefault();
          insert(matches[activeIndex] ?? matches[0]);
          return true;
        }
        if (event.key === 'Escape') {
          event.preventDefault();
          setQuery(null);
          return true;
        }
        return false;
      },
      COMMAND_PRIORITY_HIGH,
    );
  }, [editor, query, matches, activeIndex, insert]);

  if (matches.length === 0) return null;

  return (
    <div
      role="listbox"
      aria-label="Mention suggestions"
      className="border-t border-border px-1.5 py-1"
    >
      {matches.map((mentionable, index) => (
        <div key={mentionable.id}>
          <button
            type="button"
            role="option"
            aria-selected={index === activeIndex}
            className={
              'flex w-full items-center gap-2 rounded px-2 py-1 text-left text-sm text-fg focus-ring ' +
              (index === activeIndex ? 'bg-bg-muted' : 'hover:bg-bg-muted')
            }
            onMouseEnter={() => setActiveIndex(index)}
            onClick={() => insert(mentionable)}
          >
            <span className="font-medium">{mentionable.displayName}</span>
            <span className="text-fg-muted">@{mentionable.username}</span>
          </button>
        </div>
      ))}
    </div>
  );
}

export default function RichTextEditorImpl({
  initialJson = null,
  onChange,
  editable = true,
  variant = 'full',
  placeholder,
  ariaLabel,
  className = '',
  mentionables,
}: RichTextEditorProps) {
  const generatedId = useId().replace(/[^a-zA-Z0-9]/g, '');
  const namespace = `dispatch-${variant === 'compact' ? 'comment-' : 'rich-'}${generatedId}`;
  const safeInitialJson = initialJson === null ? null : sanitizeEditorLinks(initialJson);
  const [isEmpty, setIsEmpty] = useState(() => editorJsonIsEmpty(safeInitialJson));
  const initialSerializedRef = useRef(JSON.stringify(normalizeEditorJson(safeInitialJson)));
  const hasEmittedRef = useRef(false);

  const handleChange = (editorState: EditorState) => {
    const json = normalizeEditorJson(editorState.toJSON() as unknown as EditorJson);
    setIsEmpty(json === null);
    if (onChange === undefined) return;
    // Suppress a mount-time echo of the initial document so mounting an
    // editor never marks a pristine form dirty.
    if (!hasEmittedRef.current && JSON.stringify(json) === initialSerializedRef.current) {
      return;
    }
    hasEmittedRef.current = true;
    onChange(json);
  };

  const shellClass = editable
    ? `rounded-lg border border-border bg-bg-surface focus-within:border-border-focus focus-within:ring-1 focus-within:ring-border-focus ${className}`
    : className;
  // The contenteditable carries the shared focus-ring itself: when it
  // takes focus the ring is visible on the editing surface, inside the
  // shell's focus-within border.
  const contentClass = `${variant === 'compact' ? 'min-h-16' : 'min-h-24'} px-3 py-2 text-base sm:text-sm text-fg focus-ring`;

  return (
    <div className={shellClass}>
      <LexicalComposer
        initialConfig={{
          namespace,
          editable,
          editorState: safeInitialJson === null ? undefined : JSON.stringify(safeInitialJson),
          onError: handleEditorError,
          theme: EDITOR_THEME,
          nodes: EDITOR_NODES,
        }}
      >
        {editable ? <EditorToolbar compact={variant === 'compact'} /> : null}
        <div className="relative">
          <RichTextPlugin
            contentEditable={<ContentEditable aria-label={ariaLabel} className={contentClass} />}
            placeholder={null}
            ErrorBoundary={LexicalErrorBoundary}
          />
          {editable && isEmpty && placeholder ? (
            <span className="pointer-events-none absolute left-3 top-2 text-sm text-fg-faint">
              {placeholder}
            </span>
          ) : null}
        </div>
        {editable ? (
          <>
            <HistoryPlugin />
            <ListPlugin />
            <LinkPlugin />
          </>
        ) : null}
        {editable && mentionables !== undefined && mentionables.length > 0 ? (
          <MentionAutocompletePlugin mentionables={mentionables} />
        ) : null}
        <LinkSafetyPlugin />
        <OnChangePlugin ignoreSelectionChange={true} onChange={handleChange} />
      </LexicalComposer>
    </div>
  );
}
