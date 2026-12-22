import { Badge, Button, Field, Input, Select, Switch } from '@ui';
import type { SettingsFieldRead } from '../../api/hooks';
import type { NonSecretDraft, SecretDraft } from '../../features/settings/drafts';
import { fieldId as fieldIdFor } from '../../features/settings/groups';

function FieldBadges({ dirty, restartRequired }: { dirty: boolean; restartRequired: boolean }) {
  if (!dirty && !restartRequired) return null;
  return (
    <div className="flex flex-wrap items-center gap-2">
      {dirty ? <Badge variant="warning">Unsaved changes</Badge> : null}
      {restartRequired ? <Badge variant="warning">Restart required</Badge> : null}
    </div>
  );
}

function optionLabel(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1);
}

export interface SettingFieldControlProps {
  field: SettingsFieldRead;
  draft: NonSecretDraft | undefined;
  secretDraft: SecretDraft;
  error?: string;
  dirty: boolean;
  onDraftChange: (value: NonSecretDraft) => void;
  onSecretChange: (value: SecretDraft) => void;
}

export function SettingFieldControl({
  field,
  draft,
  secretDraft,
  error,
  dirty,
  onDraftChange,
  onSecretChange,
}: SettingFieldControlProps) {
  const fieldId = fieldIdFor(field.key);
  const hintId = `${fieldId}-hint`;
  const errorId = `${fieldId}-error`;

  if (field.secret) {
    const configured = field.configured;
    const descriptionIds = [hintId, error ? errorId : null].filter(Boolean).join(' ');
    return (
      <div className="space-y-2">
        <FieldBadges dirty={dirty} restartRequired={field.restart_required} />
        <div className="flex flex-wrap items-center gap-2">
          <label htmlFor={fieldId} className="block text-sm font-medium text-fg-muted">
            {field.label}
          </label>
          {secretDraft.clear ? (
            <Badge variant="warning">Will clear on save</Badge>
          ) : secretDraft.value !== '' ? (
            <Badge variant="info">Will replace on save</Badge>
          ) : configured ? (
            <Badge variant="success">Configured</Badge>
          ) : (
            <Badge variant="neutral">Not configured</Badge>
          )}
        </div>
        <p id={hintId} className="break-words text-xs text-fg-faint">
          {field.description}
        </p>
        <Input
          id={fieldId}
          type="password"
          autoComplete="new-password"
          value={secretDraft.value}
          disabled={secretDraft.clear}
          placeholder={
            secretDraft.clear
              ? 'Secret will be cleared on save'
              : configured
                ? 'Enter a new secret to replace'
                : 'Enter secret'
          }
          onChange={(event) => onSecretChange({ value: event.target.value, clear: false })}
          aria-describedby={descriptionIds || undefined}
          aria-invalid={error ? true : undefined}
        />
        {configured && !secretDraft.clear ? (
          <Button
            type="button"
            variant="danger-outline"
            size="sm"
            className="touch-target"
            onClick={() => onSecretChange({ value: '', clear: true })}
          >
            Clear secret
          </Button>
        ) : null}
        {secretDraft.clear ? (
          <Button
            type="button"
            variant="secondary"
            size="sm"
            className="touch-target"
            onClick={() => onSecretChange({ value: '', clear: false })}
          >
            Keep current secret
          </Button>
        ) : null}
        {error ? (
          <p id={errorId} role="alert" className="text-xs text-danger-700">
            {error}
          </p>
        ) : null}
      </div>
    );
  }

  if (field.type === 'boolean') {
    const describedBy = [hintId, error ? errorId : null].filter(Boolean).join(' ') || undefined;
    return (
      <div className="space-y-2">
        <FieldBadges dirty={dirty} restartRequired={field.restart_required} />
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 space-y-1">
            <label htmlFor={fieldId} className="block text-sm font-medium text-fg-muted">
              {field.label}
            </label>
            <p id={hintId} className="break-words text-xs text-fg-faint">
              {field.description}
            </p>
          </div>
          <Switch
            id={fieldId}
            checked={draft === true}
            onCheckedChange={(checked) => onDraftChange(checked)}
            aria-label={field.label}
            aria-describedby={describedBy}
            aria-invalid={error ? true : undefined}
          />
        </div>
        {error ? (
          <p id={errorId} role="alert" className="text-xs text-danger-700">
            {error}
          </p>
        ) : null}
      </div>
    );
  }

  const hint =
    field.type === 'list' ? `${field.description} Comma-separated values.` : field.description;

  if (field.type === 'enum') {
    return (
      <div className="space-y-2">
        <FieldBadges dirty={dirty} restartRequired={field.restart_required} />
        <Field id={fieldId} label={field.label} hint={hint} error={error}>
          <Select
            id={fieldId}
            value={String(draft ?? '')}
            onChange={(event) => onDraftChange(event.target.value)}
          >
            {(field.options ?? []).map((option) => (
              <option key={option} value={option}>
                {optionLabel(option)}
              </option>
            ))}
          </Select>
        </Field>
      </div>
    );
  }

  const numeric = field.type === 'integer';
  return (
    <div className="space-y-2">
      <FieldBadges dirty={dirty} restartRequired={field.restart_required} />
      <Field id={fieldId} label={field.label} hint={hint} error={error}>
        <Input
          id={fieldId}
          type={numeric ? 'number' : 'text'}
          min={numeric ? (field.min ?? undefined) : undefined}
          max={numeric ? (field.max ?? undefined) : undefined}
          step={numeric ? 1 : undefined}
          value={String(draft ?? '')}
          onChange={(event) => onDraftChange(event.target.value)}
          autoComplete="off"
        />
      </Field>
    </div>
  );
}
