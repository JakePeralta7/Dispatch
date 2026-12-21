import { describe, expect, it } from 'vitest';
import type { FormRead } from '../api/types';
import {
  buildCreatePayload,
  buildPatchPayload,
  draftFromForm,
  emptyDraft,
  fromDateTimeInput,
  toDateTimeInput,
  validateDraft,
} from './forms';

const FORM: FormRead = {
  id: 5,
  project_id: 1,
  name: 'Bug intake',
  description: null,
  is_active: true,
  has_public_token: true,
  public_token_prefix: 'abcd1234',
  token_created_at: '2026-01-01T00:00:00Z',
  public_token_last_used_at: null,
  expires_at: '2026-02-01T10:30:00Z',
  submission_limit: null,
  submission_count: 1,
  confirmation_message: 'Got it!',
  redirect_url: null,
  default_title: null,
  default_description: null,
  default_priority: 'high',
  default_assignee_id: null,
  default_tag_ids: [],
  default_due_days: null,
  fields: [
    {
      id: 10,
      kind: 'title',
      custom_field_id: null,
      label: 'Title',
      help_text: null,
      is_required: true,
      position_key: 'a0',
      field_type: null,
      options: [],
    },
  ],
  created_by_id: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

describe('form draft helpers', () => {
  it('round-trips a form into a draft and back into a patch', () => {
    const draft = draftFromForm(FORM);
    expect(draft.name).toBe('Bug intake');
    expect(draft.defaultPriority).toBe('high');
    expect(draft.fields).toHaveLength(1);
    const patch = buildPatchPayload(draft);
    expect(patch.name).toBe('Bug intake');
    expect(patch.default_priority).toBe('high');
    expect(patch.fields).toEqual([{ id: 10, kind: 'title', label: 'Title', is_required: true }]);
    // Nullable members round-trip as null (clear), not as a dropped key.
    expect(patch.expires_at).not.toBeNull();
    expect(patch.redirect_url).toBeNull();
  });

  it('builds a create body from the empty draft', () => {
    const draft = emptyDraft();
    draft.name = 'New intake';
    const body = buildCreatePayload(draft);
    expect(body.name).toBe('New intake');
    expect(body.fields.map((field) => field.kind)).toEqual(['title', 'description']);
    expect(body.is_active).toBe(true);
  });

  it('rejects duplicate custom fields, multiple title questions and an empty name', () => {
    const draft = emptyDraft();
    draft.name = '';
    expect(validateDraft(draft)).toMatch(/name/);
    draft.name = 'Form';
    draft.fields.push({
      id: null,
      kind: 'title',
      customFieldId: null,
      label: 'Second title',
      helpText: '',
      isRequired: false,
    });
    expect(validateDraft(draft)).toMatch(/one title/);
    draft.fields = [
      {
        id: null,
        kind: 'custom_field',
        customFieldId: 7,
        label: 'Severity',
        helpText: '',
        isRequired: false,
      },
      {
        id: null,
        kind: 'custom_field',
        customFieldId: 7,
        label: 'Severity again',
        helpText: '',
        isRequired: false,
      },
    ];
    expect(validateDraft(draft)).toMatch(/only once/);
  });

  it('converts datetime-local values to and from ISO', () => {
    const iso = fromDateTimeInput('2026-02-01T10:30');
    expect(iso).not.toBeNull();
    expect(toDateTimeInput(iso)).toBe('2026-02-01T10:30');
    expect(fromDateTimeInput('')).toBeNull();
    expect(toDateTimeInput(null)).toBe('');
  });
});
