/**
 * Type-appropriate editor for one enabled project custom field.
 *
 * Choice controls commit immediately; text/number/date keep a local draft
 * and commit on blur or Enter so each keystroke is not a PATCH. The parent
 * owns required validation and the versioned patch; this component only
 * canonicalises the draft (empty -> null, number parsing) and reports it.
 */
import { CheckboxField, Field, Input, MultiSelect, Select } from '@ui';
import { useState } from 'react';
import { toast } from 'sonner';
import type { CustomFieldRead } from '../../api/hooks';
import { formatCustomFieldValue, isSelectFieldType } from '../../features/custom-fields';

export interface CustomFieldValueInputProps {
  field: CustomFieldRead;
  required: boolean;
  value: unknown;
  readOnly: boolean;
  /** Canonical value; null clears the stored value. */
  onCommit: (value: unknown) => void;
}

const INVALID = Symbol('invalid');

function textValue(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (Array.isArray(value)) return value.map(String).join(', ');
  return String(value);
}

function parseDraft(field: CustomFieldRead, raw: string): unknown {
  if (field.field_type === 'number') {
    if (raw.trim() === '') return null;
    const parsed = Number(raw);
    return Number.isFinite(parsed) ? parsed : INVALID;
  }
  return raw === '' ? null : raw;
}

function inputType(field: CustomFieldRead): 'text' | 'number' | 'date' {
  if (field.field_type === 'number') return 'number';
  if (field.field_type === 'date') return 'date';
  return 'text';
}

export function CustomFieldValueInput({
  field,
  required,
  value,
  readOnly,
  onCommit,
}: CustomFieldValueInputProps) {
  const inputId = `custom-field-${field.id}`;
  const label = required ? `${field.name} *` : field.name;
  const hint = field.description ?? undefined;
  // The draft is tagged with the value it was typed against: a refetched
  // task value (successful save or external change) supersedes it, while a
  // failed save keeps it for retry. Choice controls never hold a draft.
  const [draftState, setDraftState] = useState<{ base: unknown; text: string } | null>(null);
  const draft = draftState !== null && draftState.base === value ? draftState.text : null;

  if (field.field_type === 'checkbox') {
    if (readOnly) {
      return (
        <Field id={inputId} label={label} hint={hint}>
          <p className="text-sm text-fg">{formatCustomFieldValue(field, value)}</p>
        </Field>
      );
    }
    return (
      <CheckboxField
        id={inputId}
        label={label}
        hint={hint}
        checked={value === true}
        onChange={(checked) => onCommit(checked)}
      />
    );
  }

  if (field.field_type === 'multi_select') {
    const selected = Array.isArray(value) ? value.map(String) : [];
    return (
      <fieldset className="space-y-1.5">
        <legend className="text-label font-medium text-fg-muted">{label}</legend>
        <MultiSelect
          aria-label={field.name}
          multiple
          disabled={readOnly}
          placeholder="Select values..."
          value={selected}
          options={field.options.map((option) => ({ value: option.id, label: option.label }))}
          onChange={(next) => onCommit(next.length === 0 ? null : next)}
        />
        {hint ? <p className="text-caption text-fg-faint">{hint}</p> : null}
      </fieldset>
    );
  }

  if (field.field_type === 'single_select') {
    return (
      <Field id={inputId} label={label} hint={hint}>
        <Select
          id={inputId}
          value={value === null || value === undefined ? '' : String(value)}
          disabled={readOnly}
          onChange={(event) => onCommit(event.target.value === '' ? null : event.target.value)}
        >
          <option value="">No value</option>
          {field.options.map((option) => (
            <option key={option.id} value={option.id}>
              {option.label}
            </option>
          ))}
        </Select>
      </Field>
    );
  }

  const current = textValue(value);
  const shown = draft ?? current;
  const commit = () => {
    if (draft === null) return;
    const parsed = parseDraft(field, draft);
    if (parsed === INVALID) {
      toast.error(`Enter a valid number for ${field.name}.`);
      return;
    }
    setDraftState(null);
    onCommit(parsed);
  };

  return (
    <Field id={inputId} label={label} hint={hint}>
      <Input
        id={inputId}
        type={inputType(field)}
        value={shown}
        disabled={readOnly}
        onChange={(event) => setDraftState({ base: value, text: event.target.value })}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.preventDefault();
            commit();
          }
        }}
      />
    </Field>
  );
}

/** One field's value as read-only text (used when a project field is disabled). */
export function CustomFieldValueText({ field, value }: { field: CustomFieldRead; value: unknown }) {
  return (
    <span className="text-sm text-fg">
      {isSelectFieldType(field.field_type) || field.field_type === 'checkbox'
        ? formatCustomFieldValue(field, value)
        : textValue(value) || formatCustomFieldValue(field, value)}
    </span>
  );
}
