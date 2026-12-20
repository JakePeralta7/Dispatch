/**
 * RichTextEditor coverage. Lexical (de)serialisation helpers are pure and
 * tested directly; the component itself is covered for read-only rendering
 * and an editable mount (toolbar + content), exercised through the
 * RichTextEditor lazy seam (RichTextEditor.tsx), so rendering assertions
 * await the dynamically imported implementation via findBy queries.
 * Simulated typing through
 * Lexical's contenteditable in jsdom is not reliable (no real selection /
 * beforeinput pipeline), so the TaskDetail suite drives the editor through
 * a stub instead and this file does not claim typing coverage.
 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { mentionQueryBeforeCaret } from './mentionQuery';
import {
  allowedLinkUrl,
  editorJsonIsEmpty,
  isAllowedLinkHref,
  normalizeEditorJson,
  RichTextEditor,
  sanitizeEditorLinks,
} from './RichTextEditor';

function textNode(text: string) {
  return {
    detail: 0,
    format: 0,
    mode: 'normal',
    style: '',
    text,
    type: 'text',
    version: 1,
  };
}

function paragraph(children: unknown[]) {
  return {
    children,
    direction: null,
    format: '',
    indent: 0,
    type: 'paragraph',
    version: 1,
  };
}

function linkNode(url: string, text: string) {
  return {
    children: [textNode(text)],
    direction: null,
    format: 0,
    indent: 0,
    type: 'link',
    url,
    version: 1,
  };
}

function docWithNodes(nodes: unknown[]) {
  return {
    root: {
      children: [paragraph(nodes)],
      direction: null,
      format: '',
      indent: 0,
      type: 'root',
      version: 1,
    },
  };
}

function docWithParagraphs(paragraphs: string[]) {
  return {
    root: {
      children: paragraphs.map((text) => paragraph(text === '' ? [] : [textNode(text)])),
      direction: null,
      format: '',
      indent: 0,
      type: 'root',
      version: 1,
    },
  };
}

describe('editor JSON helpers', () => {
  it('normalizes null and paragraph-only empty documents to null', () => {
    expect(normalizeEditorJson(null)).toBeNull();
    expect(normalizeEditorJson(undefined)).toBeNull();
    expect(normalizeEditorJson(docWithParagraphs(['']))).toBeNull();
    expect(normalizeEditorJson(docWithParagraphs([]))).toBeNull();
  });

  it('reports emptiness for null, root-less and blank documents', () => {
    expect(editorJsonIsEmpty(null)).toBe(true);
    expect(editorJsonIsEmpty({})).toBe(true);
    expect(editorJsonIsEmpty(docWithParagraphs(['']))).toBe(true);
    expect(editorJsonIsEmpty(docWithParagraphs(['  ']))).toBe(true);
  });

  it('passes a document with text through unchanged', () => {
    const doc = docWithParagraphs(['Hello world']);
    expect(editorJsonIsEmpty(doc)).toBe(false);
    expect(normalizeEditorJson(doc)).toEqual(doc);
  });
});

describe('RichTextEditor rendering', () => {
  it('renders document text in read-only mode without a toolbar', async () => {
    render(
      <RichTextEditor
        editable={false}
        initialJson={docWithParagraphs(['Hello read-only'])}
        ariaLabel="Preview"
      />,
    );
    expect(await screen.findByText('Hello read-only')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Bold' })).not.toBeInTheDocument();
  });

  it('mounts an editable editor with toolbar and initial text', async () => {
    const { container } = render(
      <RichTextEditor initialJson={docWithParagraphs(['Editable text'])} ariaLabel="Body" />,
    );
    expect(await screen.findByRole('button', { name: 'Bold' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Italic' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Link' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Bulleted list' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument();
    expect(screen.getByText('Editable text')).toBeInTheDocument();
    expect(container.querySelector('[contenteditable="true"]')).not.toBeNull();
  });

  it('compact variant drops code and list buttons', async () => {
    render(<RichTextEditor variant="compact" initialJson={null} ariaLabel="Comment body" />);
    expect(await screen.findByRole('button', { name: 'Bold' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Code' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Bulleted list' })).not.toBeInTheDocument();
  });
});

describe('mention query helper', () => {
  it('extracts the token after an @ trigger at the caret', () => {
    expect(mentionQueryBeforeCaret('Hi @')).toBe('');
    expect(mentionQueryBeforeCaret('Hi @ali')).toBe('ali');
    expect(mentionQueryBeforeCaret('@a.b-c_1')).toBe('a.b-c_1');
  });

  it('keeps internal punctuation but stops at whitespace', () => {
    expect(mentionQueryBeforeCaret('Hi @alice.')).toBe('alice.');
    expect(mentionQueryBeforeCaret('Hi @alice and')).toBeNull();
    expect(mentionQueryBeforeCaret('mail a@b.com')).toBeNull();
    expect(mentionQueryBeforeCaret('plain text')).toBeNull();
  });
});

describe('link URL allowlist', () => {
  it('accepts http, https and mailto URLs (normalized)', () => {
    expect(allowedLinkUrl('https://example.com/page')).toBe('https://example.com/page');
    expect(allowedLinkUrl('http://example.com')).toBe('http://example.com/');
    expect(allowedLinkUrl('  mailto:alice@example.com  ')).toBe('mailto:alice@example.com');
    expect(isAllowedLinkHref('https://example.com')).toBe(true);
  });

  it('rejects javascript:, data: and scheme-less garbage', () => {
    expect(allowedLinkUrl('javascript:alert(1)')).toBeNull();
    expect(allowedLinkUrl('data:text/html,<b>x</b>')).toBeNull();
    expect(allowedLinkUrl('vbscript:msgbox(1)')).toBeNull();
    expect(allowedLinkUrl('example.com')).toBeNull();
    expect(allowedLinkUrl('www.example.com/page')).toBeNull();
    expect(allowedLinkUrl('/relative/path')).toBeNull();
    expect(allowedLinkUrl('')).toBeNull();
    expect(isAllowedLinkHref('javascript:alert(1)')).toBe(false);
  });

  it('sanitizes disallowed link nodes out of a stored document, keeping text', () => {
    const doc = docWithNodes([
      linkNode('javascript:alert(1)', 'click me'),
      textNode(' tail'),
      linkNode('https://example.com', 'Example'),
    ]);
    const sanitized = sanitizeEditorLinks(doc);
    expect(JSON.stringify(sanitized)).not.toContain('javascript:');
    const rootNode = sanitized.root as { children: { children: { type: string }[] }[] };
    const paragraphNode = rootNode.children[0];
    expect(paragraphNode?.children.map((node) => node.type)).toEqual(['text', 'text', 'link']);
  });

  it('read-only rendering shows no anchor for a stored javascript: link', async () => {
    const { container } = render(
      <RichTextEditor
        editable={false}
        initialJson={docWithNodes([linkNode('javascript:alert(1)', 'evil text')])}
        ariaLabel="Preview"
      />,
    );
    expect(await screen.findByText('evil text')).toBeInTheDocument();
    expect(container.querySelector('a')).toBeNull();
  });

  it('read-only rendering keeps an allowed https link as an anchor', async () => {
    const { container } = render(
      <RichTextEditor
        editable={false}
        initialJson={docWithNodes([linkNode('https://example.com', 'Example')])}
        ariaLabel="Preview"
      />,
    );
    expect(await screen.findByText('Example')).toBeInTheDocument();
    const anchor = container.querySelector('a');
    expect(anchor?.getAttribute('href')).toContain('https://example.com');
  });
});
