/** Intake-form builder helpers: draft shape, payload mapping and validation. */

import type {
  FormCreatePayload,
  FormFieldInput,
  FormPatchPayload,
  FormPriority,
  FormRead,
} from '../api/types';

export type FormFieldKind = 'title' | 'description' | 'custom_field';

export interface FormFieldDraft {
  id: number | null;
  kind: FormFieldKind;
  customFieldId: number | null;
  label: string;
  helpText: string;
  isRequired: boolean;
}

export interface FormDraft {
  name: string;
  description: string;
  isActive: boolean;
  expiresAt: string;
  submissionLimit: string;
  confirmationMessage: string;
  redirectUrl: string;
  defaultTitle: string;
  defaultDescription: string;
  defaultPriority: FormPriority;
  defaultAssigneeId: number | null;
  defaultTagIds: number[];
  defaultDueDays: string;
  fields: FormFieldDraft[];
}

export const PRIORITIES: FormPriority[] = ['none', 'low', 'medium', 'high', 'urgent'];

export function emptyDraft(): FormDraft {
  return {
    name: '',
    description: '',
    isActive: true,
    expiresAt: '',
    submissionLimit: '',
    confirmationMessage: 'Thanks! Your request was received.',
    redirectUrl: '',
    defaultTitle: '',
    defaultDescription: '',
    defaultPriority: 'none',
    defaultAssigneeId: null,
    defaultTagIds: [],
    defaultDueDays: '',
    fields: [
      {
        id: null,
        kind: 'title',
        customFieldId: null,
        label: 'Title',
        helpText: '',
        isRequired: true,
      },
      {
        id: null,
        kind: 'description',
        customFieldId: null,
        label: 'Description',
        helpText: '',
        isRequired: false,
      },
    ],
  };
}

/** datetime-local input value (local clock) for an ISO timestamp. */
export function toDateTimeInput(iso: string | null): string {
  if (!iso) return '';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

/** ISO timestamp for a datetime-local input value (empty means no expiry). */
export function fromDateTimeInput(value: string): string | null {
  if (!value) return null;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return date.toISOString();
}

export function draftFromForm(form: FormRead): FormDraft {
  return {
    name: form.name,
    description: form.description ?? '',
    isActive: form.is_active,
    expiresAt: toDateTimeInput(form.expires_at),
    submissionLimit: form.submission_limit === null ? '' : String(form.submission_limit),
    confirmationMessage: form.confirmation_message,
    redirectUrl: form.redirect_url ?? '',
    defaultTitle: form.default_title ?? '',
    defaultDescription: form.default_description ?? '',
    defaultPriority: form.default_priority,
    defaultAssigneeId: form.default_assignee_id,
    defaultTagIds: form.default_tag_ids,
    defaultDueDays: form.default_due_days === null ? '' : String(form.default_due_days),
    fields: form.fields.map((field) => ({
      id: field.id,
      kind: field.kind,
      customFieldId: field.custom_field_id,
      label: field.label,
      helpText: field.help_text ?? '',
      isRequired: field.is_required,
    })),
  };
}

function fieldPayload(field: FormFieldDraft, keepId: boolean): FormFieldInput {
  return {
    ...(keepId && field.id !== null ? { id: field.id } : {}),
    kind: field.kind,
    ...(field.kind === 'custom_field' && field.customFieldId !== null
      ? { custom_field_id: field.customFieldId }
      : {}),
    label: field.label.trim(),
    ...(field.helpText.trim() ? { help_text: field.helpText.trim() } : {}),
    is_required: field.isRequired,
  };
}

function nullableInt(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isInteger(parsed) && parsed >= 0 ? parsed : null;
}

export function validateDraft(draft: FormDraft): string | null {
  if (!draft.name.trim()) return 'Give the form a name.';
  if (draft.fields.length === 0) return 'Add at least one question.';
  const customIds = new Set<number>();
  let titles = 0;
  let descriptions = 0;
  for (const field of draft.fields) {
    if (!field.label.trim()) return 'Every question needs a label.';
    if (field.kind === 'custom_field') {
      if (field.customFieldId === null) return 'Choose a custom field for each field question.';
      if (customIds.has(field.customFieldId)) return 'A custom field can appear only once.';
      customIds.add(field.customFieldId);
    }
    if (field.kind === 'title') titles += 1;
    if (field.kind === 'description') descriptions += 1;
  }
  if (titles > 1) return 'Use at most one title question.';
  if (descriptions > 1) return 'Use at most one description question.';
  return null;
}

/** Full create body; the API mints the first public token. */
export function buildCreatePayload(draft: FormDraft): FormCreatePayload {
  return {
    name: draft.name.trim(),
    ...(draft.description.trim() ? { description: draft.description.trim() } : {}),
    fields: draft.fields.map((field) => fieldPayload(field, false)),
    is_active: draft.isActive,
    ...(fromDateTimeInput(draft.expiresAt)
      ? { expires_at: fromDateTimeInput(draft.expiresAt) as string }
      : {}),
    ...(nullableInt(draft.submissionLimit) !== null
      ? { submission_limit: nullableInt(draft.submissionLimit) as number }
      : {}),
    confirmation_message: draft.confirmationMessage.trim() || 'Thanks! Your request was received.',
    ...(draft.redirectUrl.trim() ? { redirect_url: draft.redirectUrl.trim() } : {}),
    ...(draft.defaultTitle.trim() ? { default_title: draft.defaultTitle.trim() } : {}),
    ...(draft.defaultDescription.trim()
      ? { default_description: draft.defaultDescription.trim() }
      : {}),
    default_priority: draft.defaultPriority,
    ...(draft.defaultAssigneeId !== null ? { default_assignee_id: draft.defaultAssigneeId } : {}),
    ...(draft.defaultTagIds.length > 0 ? { default_tag_ids: draft.defaultTagIds } : {}),
    ...(nullableInt(draft.defaultDueDays) !== null
      ? { default_due_days: nullableInt(draft.defaultDueDays) as number }
      : {}),
  };
}

/** Patch body: fields replace the list; nulls clear nullable members. */
export function buildPatchPayload(draft: FormDraft): FormPatchPayload {
  return {
    name: draft.name.trim(),
    description: draft.description.trim() || null,
    fields: draft.fields.map((field) => fieldPayload(field, true)),
    is_active: draft.isActive,
    expires_at: fromDateTimeInput(draft.expiresAt),
    submission_limit: nullableInt(draft.submissionLimit),
    confirmation_message: draft.confirmationMessage.trim() || 'Thanks! Your request was received.',
    redirect_url: draft.redirectUrl.trim() || null,
    default_title: draft.defaultTitle.trim() || null,
    default_description: draft.defaultDescription.trim() || null,
    default_priority: draft.defaultPriority,
    default_assignee_id: draft.defaultAssigneeId,
    default_tag_ids: draft.defaultTagIds,
    default_due_days: nullableInt(draft.defaultDueDays),
  };
}

/** Absolute public link for a path returned by the API (origin at runtime). */
export function absolutePublicUrl(path: string | null | undefined): string | null {
  if (!path) return null;
  if (typeof window === 'undefined') return path;
  return new URL(path, window.location.origin).toString();
}
