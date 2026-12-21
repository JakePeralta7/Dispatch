import {
  Alert,
  Badge,
  Button,
  ErrorState,
  ErrorSummary,
  type ErrorSummaryItem,
  Field,
  Input,
  PageLayout,
  Select,
  Skeleton,
  Switch,
} from '@ui';
import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Navigate } from 'react-router-dom';
import { toast } from 'sonner';
import { ApiError } from '../api/client';
import { toErrorSummaryItems } from '../api/errors';
import {
  type SettingsFieldRead,
  type SettingsRead,
  type SettingsSectionRead,
  useMe,
  useSettings,
  useUpdateSettings,
} from '../api/hooks';
import { EmailDeliveryPanel } from '../components/EmailDeliveryPanel';

type NonSecretDraft = string | boolean;

interface SecretDraft {
  value: string;
  clear: boolean;
}

const EMPTY_SECRET: SecretDraft = { value: '', clear: false };

function fieldValue(field: SettingsFieldRead, values: Record<string, unknown>): unknown {
  return Object.hasOwn(values, field.key) ? values[field.key] : field.default;
}

/** Display/base draft for a non-secret field (booleans stay booleans). */
function toDraft(field: SettingsFieldRead, values: Record<string, unknown>): NonSecretDraft {
  const raw = fieldValue(field, values);
  if (field.type === 'boolean') return raw === true;
  if (field.type === 'list') {
    return Array.isArray(raw)
      ? raw.filter((item): item is string => typeof item === 'string').join(', ')
      : '';
  }
  return raw === null || raw === undefined ? '' : String(raw);
}

function listFromDraft(value: string): string[] {
  return value
    .split(',')
    .map((item) => item.trim())
    .filter((item) => item !== '');
}

function draftsFromSnapshot(snapshot: SettingsRead): Record<string, NonSecretDraft> {
  const drafts: Record<string, NonSecretDraft> = {};
  for (const section of snapshot.sections) {
    for (const field of section.fields) {
      if (!field.secret) drafts[field.key] = toDraft(field, snapshot.values);
    }
  }
  return drafts;
}

function freshSecrets(snapshot: SettingsRead): Record<string, SecretDraft> {
  const secrets: Record<string, SecretDraft> = {};
  for (const section of snapshot.sections) {
    for (const field of section.fields) {
      if (field.secret) secrets[field.key] = { ...EMPTY_SECRET };
    }
  }
  return secrets;
}

function allFields(sections: SettingsSectionRead[]): SettingsFieldRead[] {
  return sections.flatMap((section) => section.fields);
}

function isFieldDirty(
  field: SettingsFieldRead,
  draft: NonSecretDraft | undefined,
  values: Record<string, unknown>,
  secretDraft: SecretDraft | undefined,
): boolean {
  if (field.secret) {
    return secretDraft?.clear === true || (secretDraft?.value ?? '') !== '';
  }
  if (draft === undefined) return false;
  if (field.type === 'boolean') return draft !== toDraft(field, values);
  if (field.type === 'list') {
    return (
      listFromDraft(String(draft)).join('\n') !==
      listFromDraft(String(toDraft(field, values))).join('\n')
    );
  }
  return String(draft) !== String(toDraft(field, values));
}

/**
 * Build the partial PUT values: every changed non-secret field plus
 * write-only secret actions. Secret semantics: a non-empty typed value
 * replaces, an explicit Clear sends null, and an untouched/blank input is
 * omitted so the stored secret is kept. Stored secret values are never
 * read or echoed into any draft.
 */
function buildUpdateValues(
  snapshot: SettingsRead,
  drafts: Record<string, NonSecretDraft>,
  secretDrafts: Record<string, SecretDraft>,
): Record<string, unknown> {
  const values: Record<string, unknown> = {};
  for (const field of allFields(snapshot.sections)) {
    if (field.secret) {
      const secretDraft = secretDrafts[field.key] ?? EMPTY_SECRET;
      if (secretDraft.clear) {
        values[field.key] = null;
      } else if (secretDraft.value !== '') {
        values[field.key] = secretDraft.value;
      }
      continue;
    }
    const draft = drafts[field.key];
    if (
      draft === undefined ||
      !isFieldDirty(field, draft, snapshot.values, secretDrafts[field.key])
    ) {
      continue;
    }
    if (field.type === 'boolean') {
      values[field.key] = Boolean(draft);
    } else if (field.type === 'integer') {
      const text = String(draft).trim();
      // Leave malformed integers as text so the server answers 422 with a
      // field-keyed validation error in the same shape as every other error.
      values[field.key] = /^-?\d+$/.test(text) ? Number(text) : text;
    } else if (field.type === 'list') {
      values[field.key] = listFromDraft(String(draft));
    } else {
      values[field.key] = String(draft);
    }
  }
  return values;
}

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

interface SettingFieldControlProps {
  field: SettingsFieldRead;
  draft: NonSecretDraft | undefined;
  secretDraft: SecretDraft;
  error?: string;
  dirty: boolean;
  onDraftChange: (value: NonSecretDraft) => void;
  onSecretChange: (value: SecretDraft) => void;
}

function SettingFieldControl({
  field,
  draft,
  secretDraft,
  error,
  dirty,
  onDraftChange,
  onSecretChange,
}: SettingFieldControlProps) {
  const fieldId = `setting-${field.key}`;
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
            onClick={() => onSecretChange({ ...EMPTY_SECRET })}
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

/**
 * Instance-admin runtime settings (Task 9): one explicit whole-form Save
 * sends only the changed fields with the loaded revision; Discard resets
 * the draft. Sections and field metadata come from GET /settings. Secrets
 * are write-only (Configured / Replace / Clear), never populated from the
 * server, and cleared from local state on every save attempt. A 409
 * revision conflict offers a reload instead of overwriting, and the PUT
 * response's restart_required keys drive the post-save restart banner.
 */
export function SettingsPage() {
  const me = useMe();
  const isAdmin = me.data?.is_instance_admin === true;
  const settings = useSettings(isAdmin);
  const updateSettings = useUpdateSettings();

  const [drafts, setDrafts] = useState<Record<string, NonSecretDraft>>({});
  const [secretDrafts, setSecretDrafts] = useState<Record<string, SecretDraft>>({});
  const [errors, setErrors] = useState<ErrorSummaryItem[]>([]);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [conflict, setConflict] = useState(false);
  const [restartKeys, setRestartKeys] = useState<string[]>([]);
  const syncedRevisionRef = useRef<number | null>(null);

  const data = settings.data;

  const applySnapshot = useCallback((snapshot: SettingsRead) => {
    syncedRevisionRef.current = snapshot.revision;
    setDrafts(draftsFromSnapshot(snapshot));
    setSecretDrafts(freshSecrets(snapshot));
    setErrors([]);
    setFieldErrors({});
    setConflict(false);
  }, []);

  useEffect(() => {
    if (!data) return;
    if (syncedRevisionRef.current === data.revision) return;
    applySnapshot(data);
  }, [data, applySnapshot]);

  const fieldIds = useMemo(() => {
    const ids: Record<string, string> = {};
    if (data) {
      for (const field of allFields(data.sections)) {
        ids[field.key] = `setting-${field.key}`;
      }
    }
    return ids;
  }, [data]);

  const dirtyFields = useMemo(() => {
    if (!data) return new Set<string>();
    const dirty = new Set<string>();
    for (const field of allFields(data.sections)) {
      if (isFieldDirty(field, drafts[field.key], data.values, secretDrafts[field.key])) {
        dirty.add(field.key);
      }
    }
    return dirty;
  }, [data, drafts, secretDrafts]);

  const dirty = dirtyFields.size > 0;

  if (me.isLoading) {
    return (
      <PageLayout title="Settings" maxWidth="md">
        <Skeleton lines={4} />
      </PageLayout>
    );
  }
  if (!isAdmin) {
    return <Navigate to="/" replace />;
  }
  if (settings.isLoading) {
    return (
      <PageLayout title="Settings" maxWidth="md">
        <Skeleton lines={6} />
      </PageLayout>
    );
  }
  if (settings.isError || !data) {
    return (
      <PageLayout title="Settings" maxWidth="md">
        <ErrorState
          error={settings.error}
          title="Unable to load settings"
          onRetry={() => void settings.refetch()}
        />
      </PageLayout>
    );
  }

  const settingLabel = (key: string): string =>
    allFields(data.sections).find((field) => field.key === key)?.label ?? key;

  const setDraft = (key: string, value: NonSecretDraft) => {
    setDrafts((current) => ({ ...current, [key]: value }));
    setFieldErrors((current) => {
      if (!(key in current)) return current;
      const next = { ...current };
      delete next[key];
      return next;
    });
    setErrors((current) => current.filter((item) => item.fieldId !== fieldIds[key]));
  };

  const setSecretDraft = (key: string, value: SecretDraft) => {
    setSecretDrafts((current) => ({ ...current, [key]: value }));
    setFieldErrors((current) => {
      if (!(key in current)) return current;
      const next = { ...current };
      delete next[key];
      return next;
    });
    setErrors((current) => current.filter((item) => item.fieldId !== fieldIds[key]));
  };

  const handleDiscard = () => {
    if (!data) return;
    setDrafts(draftsFromSnapshot(data));
    setSecretDrafts(freshSecrets(data));
    setErrors([]);
    setFieldErrors({});
    setConflict(false);
  };

  const handleReload = () => {
    void settings.refetch().then((result) => {
      if (result.data) {
        applySnapshot(result.data);
        setRestartKeys([]);
      }
    });
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!data || updateSettings.isPending || !dirty) return;
    setErrors([]);
    setFieldErrors({});
    setConflict(false);
    const values = buildUpdateValues(data, drafts, secretDrafts);
    if (Object.keys(values).length === 0) return;
    // Secrets leave component state as soon as the save attempt is made;
    // the payload copy is handed to the mutation and never rendered.
    setSecretDrafts(freshSecrets(data));
    updateSettings.mutate(
      { expected_revision: data.revision, values },
      {
        onSuccess: (updated) => {
          applySnapshot(updated);
          setRestartKeys(updated.restart_required);
          toast.success('Settings saved');
        },
        onError: (error) => {
          if (error instanceof ApiError && error.status === 409) {
            setConflict(true);
            setErrors([]);
            setFieldErrors({});
            return;
          }
          setErrors(toErrorSummaryItems(error, fieldIds));
          if (error instanceof ApiError && Object.keys(error.fields).length > 0) {
            const inline: Record<string, string> = {};
            for (const [key, messages] of Object.entries(error.fields)) {
              if (messages.length > 0) inline[key] = messages.join(' ');
            }
            setFieldErrors(inline);
          }
        },
      },
    );
  };

  const restartLabels = restartKeys.map(settingLabel);

  return (
    <PageLayout
      title="Settings"
      subtitle="Runtime settings for this Dispatch instance, stored in the database and editable only by instance admins."
      maxWidth="md"
    >
      <form onSubmit={handleSubmit} noValidate className="space-y-6">
        <ErrorSummary errors={errors} documentTitle="Settings" />

        {conflict ? (
          <Alert variant="warning" role="alert">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <p className="font-medium">Settings changed elsewhere</p>
                <p>Your draft was not saved. Reload the latest values before editing again.</p>
              </div>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                className="touch-target"
                onClick={handleReload}
                loading={settings.isFetching}
              >
                Reload settings
              </Button>
            </div>
          </Alert>
        ) : null}

        {restartKeys.length > 0 ? (
          <Alert variant="warning" role="status">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="space-y-1">
                <p className="font-medium">
                  Restart the Dispatch app process to apply: {restartLabels.join(', ')}
                </p>
                <p>
                  Saved values are stored now; startup-only settings take effect when the app
                  process restarts. Other saved fields apply without a restart.
                </p>
              </div>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                className="touch-target"
                onClick={() => setRestartKeys([])}
              >
                Dismiss
              </Button>
            </div>
          </Alert>
        ) : null}

        <div className="space-y-6">
          {data.sections.map((section) => {
            const sectionDirty = section.fields.some((field) => dirtyFields.has(field.key));
            const headingId = `settings-section-${section.id}`;
            return (
              <section
                key={section.id}
                aria-labelledby={headingId}
                className="space-y-5 rounded-lg border border-border bg-bg-surface p-4 sm:p-6"
              >
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 id={headingId} className="text-section-title text-fg">
                      {section.title}
                    </h2>
                    {sectionDirty ? <Badge variant="warning">Unsaved changes</Badge> : null}
                  </div>
                  <p className="break-words text-small text-fg-muted">{section.description}</p>
                </div>
                <div className="space-y-5">
                  {section.fields.map((field) => (
                    <SettingFieldControl
                      key={field.key}
                      field={field}
                      draft={drafts[field.key]}
                      secretDraft={secretDrafts[field.key] ?? EMPTY_SECRET}
                      error={fieldErrors[field.key]}
                      dirty={dirtyFields.has(field.key)}
                      onDraftChange={(value) => setDraft(field.key, value)}
                      onSecretChange={(value) => setSecretDraft(field.key, value)}
                    />
                  ))}
                </div>
              </section>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-border bg-bg-surface p-4">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-small text-fg-muted">Revision {data.revision}</span>
            {dirty ? <Badge variant="warning">Unsaved changes</Badge> : null}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="secondary"
              className="touch-target"
              onClick={handleDiscard}
              disabled={!dirty || updateSettings.isPending}
            >
              Discard changes
            </Button>
            <Button
              type="submit"
              className="touch-target"
              disabled={!dirty}
              loading={updateSettings.isPending}
            >
              Save changes
            </Button>
          </div>
        </div>
      </form>

      <div className="mt-6">
        <EmailDeliveryPanel />
      </div>
    </PageLayout>
  );
}
