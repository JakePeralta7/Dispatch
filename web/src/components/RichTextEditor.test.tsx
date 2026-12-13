/**
 * RichTextEditor coverage. Lexical (de)serialisation helpers are pure and
 * tested directly; the component itself is covered for read-only rendering
 * and an editable mount (toolbar + content). Simulated typing through
 * Lexical's contenteditable in jsdom is not reliable (no real selection /
 * beforeinput pipeline), so the TaskDetail suite drives the editor through
 * a stub instead and this file does not claim typing coverage.
 */

import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import {
  editorJsonIsEmpty,
  extractEditorText,
  normalizeEditorJson,
  RichTextEditor,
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

  it('extracts paragraph text as lines without trailing blanks', () => {
    expect(extractEditorText(docWithParagraphs(['One', 'Two']))).toBe('One\nTwo');
    expect(extractEditorText(docWithParagraphs(['One', '']))).toBe('One');
    expect(extractEditorText(null)).toBe('');
  });
});

describe('RichTextEditor rendering', () => {
  it('renders document text in read-only mode without a toolbar', () => {
    render(
      <RichTextEditor
        editable={false}
        initialJson={docWithParagraphs(['Hello read-only'])}
        ariaLabel="Preview"
      />,
    );
    expect(screen.getByText('Hello read-only')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Bold' })).not.toBeInTheDocument();
  });

  it('mounts an editable editor with toolbar and initial text', () => {
    const { container } = render(
      <RichTextEditor initialJson={docWithParagraphs(['Editable text'])} ariaLabel="Body" />,
    );
    expect(screen.getByRole('button', { name: 'Bold' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Italic' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Link' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Bulleted list' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Undo' })).toBeInTheDocument();
    expect(screen.getByText('Editable text')).toBeInTheDocument();
    expect(container.querySelector('[contenteditable="true"]')).not.toBeNull();
  });

  it('compact variant drops code and list buttons', () => {
    render(<RichTextEditor variant="compact" initialJson={null} ariaLabel="Comment body" />);
    expect(screen.getByRole('button', { name: 'Bold' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Code' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Bulleted list' })).not.toBeInTheDocument();
  });
});
