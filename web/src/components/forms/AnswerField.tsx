import { Field, Input, Select } from '@ui';

/**
 * One typed question control shared by the public form and the authenticated
 * internal fill tab: text, long description, number, date, single/multi select
 * and checkbox, with label/help/required semantics and no HTML injection.
 */

export interface AnswerFieldSpec {
  id: number;
  kind: 'title' | 'description' | 'custom_field';
  label: string;
  help_text: string | null;
  is_required: boolean;
  field_type?: string | null;
  options: { id: string; label: string }[];
}

export type AnswerValue = string | string[] | boolean;
export type Answers = Record<number, AnswerValue>;

export function initialValue(field: AnswerFieldSpec): AnswerValue {
  if (field.field_type === 'multi_select') return [];
  if (field.field_type === 'checkbox') return false;
  return '';
}

export function hasAnswer(value: AnswerValue | undefined): boolean {
  if (Array.isArray(value)) return value.length > 0;
  if (typeof value === 'boolean') return value;
  return typeof value === 'string' && value.trim() !== '';
}

/** Wire value for one answered field: HTML inputs yield strings for numbers. */
export function answerPayload(field: AnswerFieldSpec, value: AnswerValue | undefined): unknown {
  if (field.field_type === 'number' && typeof value === 'string' && value.trim() !== '') {
    return Number(value);
  }
  if (field.field_type === 'checkbox') return value === true;
  if (field.field_type === 'multi_select') return Array.isArray(value) ? value : [];
  return value === undefined ? null : value;
}

interface AnswerFieldProps {
  field: AnswerFieldSpec;
  value: AnswerValue | undefined;
  onChange: (value: AnswerValue) => void;
}

export function AnswerField({ field, value, onChange }: AnswerFieldProps) {
  const id = `public-form-field-${field.id}`;
  const hintId = field.help_text ? `${id}-help` : undefined;
  const label = field.is_required ? `${field.label} (required)` : field.label;

  if (field.kind === 'description' || field.field_type === 'text') {
    return (
      <Field id={id} label={label} hint={field.help_text ?? undefined}>
        {field.kind === 'description' ? (
          <textarea
            id={id}
            className="min-h-24 w-full rounded-md border border-border bg-bg-surface px-3 py-2 text-sm text-fg"
            aria-describedby={hintId}
            aria-required={field.is_required}
            maxLength={10_000}
            value={typeof value === 'string' ? value : ''}
            onChange={(event) => onChange(event.target.value)}
          />
        ) : (
          <Input
            id={id}
            aria-describedby={hintId}
            aria-required={field.is_required}
            maxLength={2_000}
            value={typeof value === 'string' ? value : ''}
            onChange={(event) => onChange(event.target.value)}
          />
        )}
      </Field>
    );
  }
  if (field.kind === 'title') {
    return (
      <Field id={id} label={label} hint={field.help_text ?? undefined}>
        <Input
          id={id}
          aria-describedby={hintId}
          aria-required={field.is_required}
          maxLength={500}
          value={typeof value === 'string' ? value : ''}
          onChange={(event) => onChange(event.target.value)}
        />
      </Field>
    );
  }
  switch (field.field_type) {
    case 'number':
      return (
        <Field id={id} label={label} hint={field.help_text ?? undefined}>
          <Input
            id={id}
            type="number"
            aria-describedby={hintId}
            aria-required={field.is_required}
            value={typeof value === 'string' ? value : ''}
            onChange={(event) => onChange(event.target.value)}
          />
        </Field>
      );
    case 'date':
      return (
        <Field id={id} label={label} hint={field.help_text ?? undefined}>
          <Input
            id={id}
            type="date"
            aria-describedby={hintId}
            aria-required={field.is_required}
            value={typeof value === 'string' ? value : ''}
            onChange={(event) => onChange(event.target.value)}
          />
        </Field>
      );
    case 'single_select':
      return (
        <Field id={id} label={label} hint={field.help_text ?? undefined}>
          <Select
            id={id}
            aria-describedby={hintId}
            aria-required={field.is_required}
            value={typeof value === 'string' ? value : ''}
            onChange={(event) => onChange(event.target.value)}
          >
            <option value="">Choose…</option>
            {field.options.map((option) => (
              <option key={option.id} value={option.id}>
                {option.label}
              </option>
            ))}
          </Select>
        </Field>
      );
    case 'multi_select': {
      const selected = Array.isArray(value) ? value : [];
      return (
        <fieldset key={field.id} className="space-y-2">
          <legend className="text-sm font-medium text-fg">{label}</legend>
          {field.help_text ? (
            <p id={hintId} className="text-xs text-fg-faint">
              {field.help_text}
            </p>
          ) : null}
          {field.options.map((option) => (
            <label key={option.id} className="flex items-center gap-2 text-sm text-fg">
              <input
                type="checkbox"
                value={option.id}
                checked={selected.includes(option.id)}
                onChange={(event) =>
                  onChange(
                    event.target.checked
                      ? [...selected, option.id]
                      : selected.filter((item) => item !== option.id),
                  )
                }
              />
              {option.label}
            </label>
          ))}
        </fieldset>
      );
    }
    case 'checkbox':
      return (
        <div className="space-y-1" key={field.id}>
          <label className="flex items-center gap-2 text-sm font-medium text-fg">
            <input
              id={id}
              type="checkbox"
              checked={value === true}
              aria-describedby={hintId}
              onChange={(event) => onChange(event.target.checked)}
            />
            {label}
          </label>
          {field.help_text ? (
            <p id={hintId} className="text-xs text-fg-faint">
              {field.help_text}
            </p>
          ) : null}
        </div>
      );
    default:
      return (
        <Field id={id} label={label} hint={field.help_text ?? undefined}>
          <Input
            id={id}
            aria-describedby={hintId}
            value={typeof value === 'string' ? value : ''}
            onChange={(event) => onChange(event.target.value)}
          />
        </Field>
      );
  }
}
