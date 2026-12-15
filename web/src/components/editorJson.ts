/**
 * Pure editor-JSON helpers shared by the rich-text editor seam
 * (RichTextEditor.tsx) and its Lexical implementation
 * (RichTextEditorImpl.tsx). Split out of RichTextEditor.tsx so callers that
 * only need the JSON helpers (TaskDetail's draft/dirty checks) never pull
 * Lexical into the entry chunk: this module has no Lexical imports.
 * Behaviour is byte-identical to the helpers' previous home in
 * RichTextEditor.tsx; RichTextEditor.tsx re-exports them for compatibility.
 */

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

const ALLOWED_LINK_PROTOCOLS = new Set(['http:', 'https:', 'mailto:']);

/**
 * Link URL allowlist (insertion + render defence): only http:, https: and
 * mailto: URLs may become links. Returns the normalized href, or null for
 * anything else — javascript:/data:/vbscript: URLs, scheme-less strings
 * and other garbage never produce a link node.
 */
export function allowedLinkUrl(raw: string): string | null {
  const trimmed = raw.trim();
  if (trimmed === '') return null;
  let url: URL;
  try {
    url = new URL(trimmed);
  } catch {
    return null;
  }
  if (!ALLOWED_LINK_PROTOCOLS.has(url.protocol)) return null;
  if ((url.protocol === 'http:' || url.protocol === 'https:') && url.hostname === '') {
    return null;
  }
  if (url.protocol === 'mailto:' && url.pathname === '') return null;
  return url.href;
}

export function isAllowedLinkHref(href: string): boolean {
  return allowedLinkUrl(href) !== null;
}

/**
 * Strip disallowed link nodes from a serialized document, keeping their
 * children as plain inline content. Applied to initialJson at mount so
 * stored or imported documents cannot smuggle a javascript:/data: href
 * into the DOM; formatting inside allowed links is untouched.
 */
export function sanitizeEditorLinks(json: EditorJson): EditorJson {
  const visitValue = (value: unknown): unknown => {
    const record = recordOf(value);
    if (record === null) return value;
    const copy: Record<string, unknown> = {};
    for (const [key, entry] of Object.entries(record)) {
      copy[key] = key === 'children' && Array.isArray(entry) ? visitList(entry) : visitValue(entry);
    }
    return copy;
  };
  const visitList = (nodes: unknown[]): unknown[] => {
    const out: unknown[] = [];
    for (const node of nodes) {
      const record = recordOf(node);
      if (record !== null && record.type === 'link') {
        const href = typeof record.url === 'string' ? record.url : '';
        const rawChildren = Array.isArray(record.children) ? record.children : [];
        const kids = visitList(rawChildren);
        if (isAllowedLinkHref(href)) {
          out.push({ ...record, children: kids });
        } else {
          out.push(...kids);
        }
        continue;
      }
      out.push(visitValue(node));
    }
    return out;
  };
  return visitValue(json) as EditorJson;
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
