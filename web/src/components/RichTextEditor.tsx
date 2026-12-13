/**
 * RichTextEditor: the one Lexical wrapper used for task descriptions and
 * comments. Editor JSON is the source of truth — onChange emits Lexical
 * JSON (or null for an empty, paragraph-only editor) and the server derives
 * plain text; this component never sends derived text itself.
 *
 * Scope fences (Task 10): no @mentions, no inline images, no co-editing.
 * The compact variant (comments) drops the code/list toolbar buttons.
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
  type EditorState,
  FORMAT_TEXT_COMMAND,
  REDO_COMMAND,
  UNDO_COMMAND,
} from 'lexical';
import { Bold, Code, Italic, Link2, List, ListOrdered, Redo2, Undo2 } from 'lucide-react';
import { useId, useRef, useState } from 'react';

/** Wire shape shared with the API schemas (Record<string, unknown>). */
export type EditorJson = Record<string, unknown>;

function recordOf(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function childrenOf(node: Record<string, unknown>): Record<string, unknown>[] {
  const children = node.children;
  if (!Array.isArray(children)) return [];
  return children.flatMap((child) => {
    const record = recordOf(child);
    return record === null ? [] : [record];
  });
}

/**
 * True when a Lexical document carries no visible text: null, a missing or
 * empty root, or only empty paragraphs (the Lexical empty-editor shape).
 */
export function editorJsonIsEmpty(json: EditorJson | null | undefined): boolean {
  const root = recordOf(recordOf(json)?.root);
  if (root === null) return true;
  let hasText = false;
  const walk = (node: Record<string, unknown>): void => {
    if (node.type === 'text' && typeof node.text === 'string' && node.text.trim() !== '') {
      hasText = true;
    }
    for (const child of childrenOf(node)) walk(child);
  };
  walk(root);
  return !hasText;
}

/**
 * Canonical emit shape: an empty editor becomes null (the API stores null
 * and derives ""); anything else passes through unchanged. Non-object or
 * root-less input also normalizes to null so callers can treat every
 * "nothing to save" case uniformly.
 */
export function normalizeEditorJson(json: EditorJson | null | undefined): EditorJson | null {
  if (recordOf(json) === null || editorJsonIsEmpty(json)) return null;
  return json as EditorJson;
}

/** Plain-text lines of a Lexical document (client preview helper only). */
export function extractEditorText(json: EditorJson | null | undefined): string {
  const root = recordOf(recordOf(json)?.root);
  if (root === null) return '';
  const lines: string[] = [];
  const inlineText = (node: Record<string, unknown>): string => {
    if (node.type === 'text') return typeof node.text === 'string' ? node.text : '';
    if (node.type === 'linebreak') return '\n';
    return childrenOf(node).map(inlineText).join('');
  };
  const walk = (node: Record<string, unknown>): void => {
    const type = node.type;
    if (type === 'paragraph' || type === 'heading' || type === 'quote') {
      lines.push(inlineText(node));
      return;
    }
    if (type === 'listitem') {
      const text = inlineText(node);
      if (text) lines.push(text);
      for (const child of childrenOf(node)) walk(child);
      return;
    }
    if (type === 'code') {
      lines.push(inlineText(node));
      return;
    }
    for (const child of childrenOf(node)) walk(child);
  };
  walk(root);
  while (lines.length > 0 && lines[lines.length - 1] === '') lines.pop();
  return lines.join('\n');
}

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
      editor.dispatchCommand(TOGGLE_LINK_COMMAND, null);
      return;
    }
    let url: string | null = null;
    try {
      url = window.prompt('Link URL');
    } catch {
      url = null;
    }
    if (url !== null && url.trim() !== '') {
      editor.dispatchCommand(TOGGLE_LINK_COMMAND, url.trim());
    }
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
}

export function RichTextEditor({
  initialJson = null,
  onChange,
  editable = true,
  variant = 'full',
  placeholder,
  ariaLabel,
  className = '',
}: RichTextEditorProps) {
  const generatedId = useId().replace(/[^a-zA-Z0-9]/g, '');
  const namespace = `dispatch-${variant === 'compact' ? 'comment-' : 'rich-'}${generatedId}`;
  const [isEmpty, setIsEmpty] = useState(() => editorJsonIsEmpty(initialJson));
  const initialSerializedRef = useRef(JSON.stringify(normalizeEditorJson(initialJson)));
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
    ? `rounded-lg border border-border bg-bg-surface focus-within:border-accent-500 focus-within:ring-1 focus-within:ring-accent-500 ${className}`
    : className;
  const contentClass = `${variant === 'compact' ? 'min-h-16' : 'min-h-24'} px-3 py-2 text-base sm:text-sm text-fg outline-none`;

  return (
    <div className={shellClass}>
      <LexicalComposer
        initialConfig={{
          namespace,
          editable,
          editorState: initialJson === null ? undefined : JSON.stringify(initialJson),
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
        <OnChangePlugin ignoreSelectionChange={true} onChange={handleChange} />
      </LexicalComposer>
    </div>
  );
}
