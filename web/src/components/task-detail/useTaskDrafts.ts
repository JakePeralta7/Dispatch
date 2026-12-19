/**
 * Every editable draft on the task detail surface plus the dirty flags the
 * close/reload confirmations read. Kept out of TaskDetail so the shell stays
 * a composition of sections and the draft rules have exactly one owner.
 */
import { useState } from 'react';
import type { TaskDetailRead } from '../../api/hooks';
import { type EditorJson, normalizeEditorJson } from '../RichTextEditor';

export interface TaskDrafts {
  titleDraft: string | null;
  setTitleDraft: (value: string | null) => void;
  dueDraft: string | null;
  setDueDraft: (value: string | null) => void;
  startDraft: string | null;
  setStartDraft: (value: string | null) => void;
  estimateDraft: string | null;
  setEstimateDraft: (value: string | null) => void;
  descriptionDraft: EditorJson | null | undefined;
  setDescriptionDraft: (value: EditorJson | null | undefined) => void;
  editorNonce: number;
  bumpEditorNonce: () => void;
  descriptionSaving: boolean;
  setDescriptionSaving: (value: boolean) => void;
  composerDraft: EditorJson | null;
  setComposerDraft: (value: EditorJson | null) => void;
  composerNonce: number;
  bumpComposerNonce: () => void;
  editingCommentId: number | null;
  setEditingCommentId: (value: number | null) => void;
  commentEditDraft: EditorJson | null | undefined;
  setCommentEditDraft: (value: EditorJson | null | undefined) => void;
  /** Effective description JSON (draft, else the loaded task). */
  descriptionValue: EditorJson | null;
  descriptionDirty: boolean;
  titleDirty: boolean;
  dateDirty: boolean;
  composerDirty: boolean;
  commentEditActive: boolean;
  /** Any unsaved work: closing/reloading must confirm first. */
  anyDirty: boolean;
  /** Drop every field draft (a successful reload or committed field). */
  resetDrafts: () => void;
}

export function useTaskDrafts(detail: TaskDetailRead | undefined): TaskDrafts {
  const [titleDraft, setTitleDraft] = useState<string | null>(null);
  const [dueDraft, setDueDraft] = useState<string | null>(null);
  const [startDraft, setStartDraft] = useState<string | null>(null);
  const [estimateDraft, setEstimateDraft] = useState<string | null>(null);
  const [descriptionDraft, setDescriptionDraft] = useState<EditorJson | null | undefined>(
    undefined,
  );
  const [editorNonce, setEditorNonce] = useState(0);
  const [descriptionSaving, setDescriptionSaving] = useState(false);
  const [composerDraft, setComposerDraft] = useState<EditorJson | null>(null);
  const [composerNonce, setComposerNonce] = useState(0);
  const [editingCommentId, setEditingCommentId] = useState<number | null>(null);
  const [commentEditDraft, setCommentEditDraft] = useState<EditorJson | null | undefined>(
    undefined,
  );

  const descriptionValue =
    descriptionDraft !== undefined ? descriptionDraft : (detail?.description_json ?? null);
  const descriptionDirty =
    detail !== undefined &&
    JSON.stringify(normalizeEditorJson(descriptionValue)) !==
      JSON.stringify(normalizeEditorJson(detail.description_json));
  const titleDirty =
    detail !== undefined &&
    titleDraft !== null &&
    titleDraft.trim() !== '' &&
    titleDraft.trim() !== detail.title;
  const dateDirty =
    detail !== undefined &&
    ((dueDraft !== null && dueDraft !== (detail.due_date ?? '')) ||
      (startDraft !== null && startDraft !== (detail.start_date ?? '')) ||
      (estimateDraft !== null &&
        estimateDraft !== (detail.estimate === null ? '' : String(detail.estimate))));
  // Comment composer text and any open inline comment-edit session also
  // count as unsaved work: closing must confirm before discarding them.
  const composerDirty = normalizeEditorJson(composerDraft) !== null;
  const commentEditActive = editingCommentId !== null;
  const anyDirty =
    descriptionDirty || titleDirty || dateDirty || composerDirty || commentEditActive;

  const resetDrafts = () => {
    setTitleDraft(null);
    setDueDraft(null);
    setStartDraft(null);
    setEstimateDraft(null);
    setDescriptionDraft(undefined);
  };

  return {
    titleDraft,
    setTitleDraft,
    dueDraft,
    setDueDraft,
    startDraft,
    setStartDraft,
    estimateDraft,
    setEstimateDraft,
    descriptionDraft,
    setDescriptionDraft,
    editorNonce,
    bumpEditorNonce: () => setEditorNonce((nonce) => nonce + 1),
    descriptionSaving,
    setDescriptionSaving,
    composerDraft,
    setComposerDraft,
    composerNonce,
    bumpComposerNonce: () => setComposerNonce((nonce) => nonce + 1),
    editingCommentId,
    setEditingCommentId,
    commentEditDraft,
    setCommentEditDraft,
    descriptionValue,
    descriptionDirty,
    titleDirty,
    dateDirty,
    composerDirty,
    commentEditActive,
    anyDirty,
    resetDrafts,
  };
}
