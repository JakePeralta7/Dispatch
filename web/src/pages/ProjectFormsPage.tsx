import {
  Alert,
  Badge,
  Breadcrumbs,
  Button,
  Dialog,
  EmptyState,
  ErrorState,
  Field,
  Input,
  PageLayout,
  Select,
  Skeleton,
  Switch,
  Tabs,
} from '@ui';
import { ArrowDown, ArrowUp, Copy, ExternalLink, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { type FormEvent, useEffect, useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  useCreateForm,
  useDeleteForm,
  useForm,
  useFormSubmissions,
  useForms,
  useProject,
  useProjectCustomFields,
  useProjectMembers,
  useRegenerateFormToken,
  useRevokeFormToken,
  useSubmitForm,
  useUpdateForm,
  useWorkspaceTags,
} from '../api/hooks';
import {
  AnswerField,
  type Answers,
  answerPayload,
  hasAnswer,
  initialValue,
} from '../components/forms/AnswerField';
import type { FormDraft, FormFieldDraft, FormFieldKind } from '../features/forms';
import {
  absolutePublicUrl,
  buildCreatePayload,
  buildPatchPayload,
  draftFromForm,
  emptyDraft,
  PRIORITIES,
  validateDraft,
} from '../features/forms';

function parseId(raw: string | undefined): number | null {
  const parsed = raw === undefined ? Number.NaN : Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

const MAX_FILES = 5;

const FIELD_KIND_LABELS: Record<FormFieldKind, string> = {
  title: 'Title',
  description: 'Description',
  custom_field: 'Custom field',
};

/**
 * Project intake forms (E12): a form list plus a builder/editor with ordered
 * questions, task defaults, the public-link lifecycle, a preview, internal
 * fill and the submission history. Project-private rules apply throughout:
 * invisible projects are a 404 page and role-limited controls are hidden,
 * with server 403s surfaced inline.
 */
export function ProjectFormsPage() {
  const params = useParams();
  const projectId = parseId(params.projectId);
  const project = useProject(projectId);
  const forms = useForms(projectId);
  const [searchParams, setSearchParams] = useSearchParams();
  const [createdToken, setCreatedToken] = useState<{ formId: number; token: string } | null>(null);
  const requestedFormId = Number(searchParams.get('form'));
  const selectedId =
    Number.isInteger(requestedFormId) && requestedFormId > 0
      ? requestedFormId
      : (forms.data?.items[0]?.id ?? null);
  const tab = searchParams.get('tab') ?? 'builder';
  const form = useForm(projectId, selectedId);
  const customFields = useProjectCustomFields(projectId);
  const members = useProjectMembers(projectId);
  const tags = useWorkspaceTags(project?.data?.workspace_id ?? null);
  const createForm = useCreateForm(projectId ?? -1);

  if (projectId === null) {
    return (
      <PageLayout title="Forms">
        <ErrorState error={new Error('Invalid project.')} title="Project not found" />
      </PageLayout>
    );
  }
  if (project.isLoading) {
    return (
      <PageLayout title="Forms">
        <Skeleton lines={4} />
      </PageLayout>
    );
  }
  if (project.isError || project.data === undefined) {
    return (
      <PageLayout title="Forms">
        <ErrorState
          error={project.error}
          title="Unable to load this project"
          onRetry={() => void project.refetch()}
        />
      </PageLayout>
    );
  }

  const canManage = project.data.role === 'admin' || project.data.role === 'owner';
  const canSubmit = project.data.role !== 'viewer';

  const selectForm = (id: number) => {
    // The selected form (and its tab) is URL state so an internal link is
    // shareable; switching forms resets the tab to the builder.
    setSearchParams((current) => {
      const next = new URLSearchParams(current);
      next.set('form', String(id));
      next.delete('tab');
      return next;
    });
    // A one-time token belongs to the form that minted it; never show it
    // again after the user navigates away.
    setCreatedToken((current) => (current?.formId === id ? current : null));
  };

  const create = () => {
    const draft = emptyDraft();
    draft.name = 'Untitled form';
    createForm.mutate(buildCreatePayload(draft), {
      onSuccess: (created) => {
        selectForm(created.id);
        if (created.public_token) {
          setCreatedToken({ formId: created.id, token: created.public_token });
        }
        toast.success('Form created with a public link');
      },
      onError: (error) => toast.error(errorMessage(error, 'Could not create the form.')),
    });
  };

  return (
    <PageLayout
      maxWidth="lg"
      title={`${project.data.name} forms`}
      subtitle="Collect structured requests from teammates or anyone with a public link, and turn them into tasks."
      breadcrumbs={
        <Breadcrumbs
          items={[
            { label: 'My Projects', to: '/' },
            { label: project.data.name, to: `/projects/${projectId}` },
            { label: 'Forms' },
          ]}
        />
      }
      actions={
        canManage ? (
          <Button
            type="button"
            className="touch-target"
            onClick={create}
            loading={createForm.isPending}
          >
            <Plus size={16} aria-hidden="true" /> New form
          </Button>
        ) : null
      }
    >
      <div className="grid gap-6 lg:grid-cols-[minmax(0,16rem)_minmax(0,1fr)]">
        <nav aria-label="Forms" className="space-y-2">
          {forms.isLoading ? <Skeleton lines={3} /> : null}
          {forms.isError ? (
            <ErrorState
              error={forms.error}
              title="Unable to load forms"
              onRetry={() => void forms.refetch()}
            />
          ) : null}
          {forms.data?.items.length === 0 ? (
            <p className="rounded-lg border border-border p-3 text-sm text-fg-muted">
              No forms yet. Create one to start collecting requests.
            </p>
          ) : null}
          <ul className="space-y-1">
            {forms.data?.items.map((item) => (
              <li key={item.id}>
                <button
                  type="button"
                  onClick={() => selectForm(item.id)}
                  aria-current={item.id === selectedId ? 'true' : undefined}
                  className={`flex w-full flex-wrap items-center gap-2 rounded-md border px-3 py-2 text-left text-sm transition-colors ${
                    item.id === selectedId
                      ? 'border-accent-500 bg-accent-500/10 text-fg'
                      : 'border-border text-fg-muted hover:bg-bg-muted'
                  }`}
                >
                  <span className="min-w-0 flex-1 truncate font-medium">{item.name}</span>
                  {item.is_active ? null : <Badge variant="warning">Off</Badge>}
                  {item.has_public_token ? <Badge variant="neutral">Link</Badge> : null}
                  <span className="text-caption text-fg-faint">{item.submission_count}</span>
                </button>
              </li>
            ))}
          </ul>
        </nav>

        <section aria-label="Form editor" className="min-w-0">
          {selectedId === null ? (
            <EmptyState
              title="Choose a form"
              description="Select a form on the left, or create a new one."
            />
          ) : form.isLoading ? (
            <Skeleton lines={6} />
          ) : form.isError || !form.data ? (
            <ErrorState
              error={form.error}
              title="Unable to load this form"
              onRetry={() => void form.refetch()}
            />
          ) : (
            <FormEditor
              key={form.data.id}
              projectId={projectId}
              form={form.data}
              canManage={canManage}
              canSubmit={canSubmit}
              customFields={customFields.data?.items ?? []}
              members={members.data?.items ?? []}
              tags={tags.data?.items ?? []}
              initialToken={
                createdToken !== null && createdToken.formId === form.data.id
                  ? createdToken.token
                  : null
              }
              tab={tab}
              onTabChange={(nextTab) =>
                setSearchParams((current) => {
                  const next = new URLSearchParams(current);
                  next.set('form', String(form.data.id));
                  if (nextTab === 'builder') next.delete('tab');
                  else next.set('tab', nextTab);
                  return next;
                })
              }
              onDeleted={() =>
                setSearchParams((current) => {
                  const next = new URLSearchParams(current);
                  next.delete('form');
                  next.delete('tab');
                  return next;
                })
              }
            />
          )}
        </section>
      </div>
    </PageLayout>
  );
}

interface FormEditorProps {
  projectId: number;
  form: NonNullable<ReturnType<typeof useForm>['data']>;
  canManage: boolean;
  canSubmit: boolean;
  customFields: NonNullable<ReturnType<typeof useProjectCustomFields>['data']>['items'];
  members: NonNullable<ReturnType<typeof useProjectMembers>['data']>['items'];
  tags: NonNullable<ReturnType<typeof useWorkspaceTags>['data']>['items'];
  initialToken: string | null;
  tab: string;
  onTabChange: (tab: string) => void;
  onDeleted: () => void;
}

function FormEditor({
  projectId,
  form,
  canManage,
  canSubmit,
  customFields,
  members,
  tags,
  initialToken,
  tab,
  onTabChange,
  onDeleted,
}: FormEditorProps) {
  const [draft, setDraft] = useState<FormDraft>(() => draftFromForm(form));
  const [token, setToken] = useState<string | null>(initialToken);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const update = useUpdateForm(projectId);
  const remove = useDeleteForm(projectId);
  const regenerate = useRegenerateFormToken(projectId, form.id);
  const revoke = useRevokeFormToken(projectId, form.id);

  useEffect(() => {
    setDraft(draftFromForm(form));
  }, [form]);

  const enabledFields = customFields.filter((entry) => !entry.field.is_archived);
  const usedCustomIds = new Set(
    draft.fields
      .filter((field) => field.kind === 'custom_field')
      .map((field) => field.customFieldId),
  );
  const availableCustom = enabledFields.filter((entry) => !usedCustomIds.has(entry.field.id));
  const missingRequiredFields = enabledFields.filter(
    (entry) => entry.is_required && !usedCustomIds.has(entry.field.id),
  );
  const publicUrl = token ? absolutePublicUrl(`/forms/${token}`) : null;

  const setField = (index: number, patch: Partial<FormFieldDraft>) => {
    setDraft((current) => ({
      ...current,
      fields: current.fields.map((field, position) =>
        position === index ? { ...field, ...patch } : field,
      ),
    }));
  };

  const addField = (kind: FormFieldKind, customFieldId: number | null = null) => {
    setDraft((current) => ({
      ...current,
      fields: [
        ...current.fields,
        {
          id: null,
          kind,
          customFieldId,
          label:
            kind === 'custom_field'
              ? (enabledFields.find((entry) => entry.field.id === customFieldId)?.field.name ??
                'Question')
              : kind === 'title'
                ? 'Title'
                : 'Description',
          helpText: '',
          isRequired: false,
        },
      ],
    }));
  };

  const moveField = (index: number, delta: number) => {
    setDraft((current) => {
      const next = [...current.fields];
      const target = index + delta;
      if (target < 0 || target >= next.length) return current;
      [next[index], next[target]] = [next[target], next[index]];
      return { ...current, fields: next };
    });
  };

  const save = (event?: FormEvent) => {
    event?.preventDefault();
    const problem = validateDraft(draft);
    if (problem !== null) {
      setSaveError(problem);
      return;
    }
    setSaveError(null);
    update.mutate(
      { formId: form.id, payload: buildPatchPayload(draft) },
      {
        onSuccess: () => toast.success('Form saved'),
        onError: (error) => setSaveError(errorMessage(error, 'Could not save the form.')),
      },
    );
  };

  const copyLink = async () => {
    if (!publicUrl) return;
    try {
      await navigator.clipboard.writeText(publicUrl);
      toast.success('Public link copied');
    } catch {
      toast.error('Could not copy the link.');
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <h2 className="truncate text-section-title text-fg">{form.name}</h2>
          <div className="flex flex-wrap gap-2">
            <Badge variant={form.is_active ? 'success' : 'warning'}>
              {form.is_active ? 'Active' : 'Inactive'}
            </Badge>
            <Badge variant="neutral">{form.submission_count} submissions</Badge>
            <Badge variant="neutral">
              {form.has_public_token ? `Link ${form.public_token_prefix}…` : 'No public link'}
            </Badge>
          </div>
        </div>
        {canManage ? (
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              className="touch-target"
              onClick={() => save()}
              loading={update.isPending}
            >
              Save
            </Button>
            <Button
              type="button"
              variant="secondary"
              className="touch-target"
              onClick={() => setDeleteOpen(true)}
            >
              <Trash2 size={16} aria-hidden="true" /> Delete
            </Button>
          </div>
        ) : null}
      </div>

      <Tabs
        tabs={[
          { id: 'builder', label: 'Builder' },
          { id: 'preview', label: 'Preview' },
          { id: 'fill', label: 'Internal fill' },
          { id: 'submissions', label: 'Submissions' },
        ]}
        activeTab={tab}
        onChange={onTabChange}
        label="Form sections"
      />

      {saveError !== null ? (
        <p
          role="alert"
          className="rounded-md border border-danger-500/40 bg-danger-500/10 p-3 text-sm"
        >
          {saveError}
        </p>
      ) : null}

      {tab === 'builder' ? (
        <form onSubmit={save} className="space-y-6" noValidate>
          <section
            aria-labelledby="form-basics"
            className="space-y-4 rounded-lg border border-border p-4"
          >
            <h3 id="form-basics" className="text-sm font-semibold text-fg">
              Basics
            </h3>
            <Field id="form-name" label="Name">
              <Input
                id="form-name"
                maxLength={150}
                value={draft.name}
                onChange={(event) => setDraft({ ...draft, name: event.target.value })}
              />
            </Field>
            <Field
              id="form-description"
              label="Description"
              hint="Shown to submitters above the questions."
            >
              <textarea
                id="form-description"
                className="min-h-20 w-full rounded-md border border-border bg-bg-surface px-3 py-2 text-sm text-fg"
                maxLength={5000}
                value={draft.description}
                onChange={(event) => setDraft({ ...draft, description: event.target.value })}
              />
            </Field>
            <div className="flex items-center justify-between gap-3">
              <span className="text-sm font-medium text-fg">Accepting submissions</span>
              <Switch
                aria-label="Accepting submissions"
                checked={draft.isActive}
                onCheckedChange={(checked) => setDraft({ ...draft, isActive: checked })}
              />
            </div>
          </section>

          {missingRequiredFields.length > 0 ? (
            <Alert variant="warning" role="status">
              This project requires{' '}
              {missingRequiredFields.map((entry) => entry.field.name).join(', ')}. Add{' '}
              {missingRequiredFields.length === 1 ? 'it' : 'them'} as a question or the form cannot
              be saved or submitted.
            </Alert>
          ) : null}

          <section
            aria-labelledby="form-fields"
            className="space-y-3 rounded-lg border border-border p-4"
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 id="form-fields" className="text-sm font-semibold text-fg">
                Questions
              </h3>
              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => addField('title')}
                  disabled={draft.fields.some((field) => field.kind === 'title')}
                >
                  Add title
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => addField('description')}
                  disabled={draft.fields.some((field) => field.kind === 'description')}
                >
                  Add description
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    const next = availableCustom[0];
                    if (next) addField('custom_field', next.field.id);
                  }}
                  disabled={availableCustom.length === 0}
                >
                  Add custom field
                </Button>
              </div>
            </div>
            {draft.fields.length === 0 ? (
              <p className="text-sm text-fg-muted">Add at least one question.</p>
            ) : null}
            <ol className="space-y-3">
              {draft.fields.map((field, index) => (
                <li
                  key={field.id ?? `new-${index}`}
                  className="rounded-md border border-border p-3"
                >
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <Badge variant="neutral">{FIELD_KIND_LABELS[field.kind]}</Badge>
                    <div className="flex gap-1">
                      <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        className="touch-target"
                        aria-label={`Move ${field.label} up`}
                        onClick={() => moveField(index, -1)}
                        disabled={index === 0}
                      >
                        <ArrowUp size={16} aria-hidden="true" />
                      </Button>
                      <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        className="touch-target"
                        aria-label={`Move ${field.label} down`}
                        onClick={() => moveField(index, 1)}
                        disabled={index === draft.fields.length - 1}
                      >
                        <ArrowDown size={16} aria-hidden="true" />
                      </Button>
                      <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        className="touch-target"
                        aria-label={`Remove ${field.label}`}
                        onClick={() =>
                          setDraft((current) => ({
                            ...current,
                            fields: current.fields.filter((_item, position) => position !== index),
                          }))
                        }
                      >
                        <Trash2 size={16} aria-hidden="true" />
                      </Button>
                    </div>
                  </div>
                  <div className="mt-3 grid gap-3 sm:grid-cols-2">
                    {field.kind === 'custom_field' ? (
                      <Field id={`field-source-${index}`} label="Custom field">
                        <Select
                          id={`field-source-${index}`}
                          value={field.customFieldId === null ? '' : String(field.customFieldId)}
                          onChange={(event) =>
                            setField(index, {
                              customFieldId:
                                event.target.value === '' ? null : Number(event.target.value),
                            })
                          }
                        >
                          <option value="">Choose…</option>
                          {enabledFields.map((entry) => (
                            <option key={entry.field.id} value={entry.field.id}>
                              {entry.field.name}
                            </option>
                          ))}
                        </Select>
                      </Field>
                    ) : null}
                    <Field id={`field-label-${index}`} label="Label">
                      <Input
                        id={`field-label-${index}`}
                        maxLength={150}
                        value={field.label}
                        onChange={(event) => setField(index, { label: event.target.value })}
                      />
                    </Field>
                    <Field id={`field-help-${index}`} label="Help text">
                      <Input
                        id={`field-help-${index}`}
                        maxLength={2000}
                        value={field.helpText}
                        onChange={(event) => setField(index, { helpText: event.target.value })}
                      />
                    </Field>
                    <label className="flex items-center gap-2 text-sm text-fg">
                      <input
                        type="checkbox"
                        checked={field.isRequired}
                        onChange={(event) => setField(index, { isRequired: event.target.checked })}
                      />
                      Required
                    </label>
                  </div>
                </li>
              ))}
            </ol>
          </section>

          <section
            aria-labelledby="form-defaults"
            className="space-y-4 rounded-lg border border-border p-4"
          >
            <h3 id="form-defaults" className="text-sm font-semibold text-fg">
              Task defaults
            </h3>
            <p className="text-xs text-fg-muted">
              Applied to every task this form creates; never shown on the public form.
            </p>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="form-default-title" label="Title fallback">
                <Input
                  id="form-default-title"
                  maxLength={500}
                  value={draft.defaultTitle}
                  onChange={(event) => setDraft({ ...draft, defaultTitle: event.target.value })}
                />
              </Field>
              <Field id="form-default-priority" label="Priority">
                <Select
                  id="form-default-priority"
                  value={draft.defaultPriority}
                  onChange={(event) =>
                    setDraft({
                      ...draft,
                      defaultPriority: event.target.value as FormDraft['defaultPriority'],
                    })
                  }
                >
                  {PRIORITIES.map((priority) => (
                    <option key={priority} value={priority}>
                      {priority}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field id="form-default-assignee" label="Assignee">
                <Select
                  id="form-default-assignee"
                  value={draft.defaultAssigneeId === null ? '' : String(draft.defaultAssigneeId)}
                  onChange={(event) =>
                    setDraft({
                      ...draft,
                      defaultAssigneeId:
                        event.target.value === '' ? null : Number(event.target.value),
                    })
                  }
                >
                  <option value="">Unassigned</option>
                  {members.map((member) => (
                    <option key={member.user_id} value={member.user_id}>
                      {member.display_name}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field id="form-default-due" label="Due in days" hint="From the submission date.">
                <Input
                  id="form-default-due"
                  type="number"
                  min={0}
                  max={3650}
                  value={draft.defaultDueDays}
                  onChange={(event) => setDraft({ ...draft, defaultDueDays: event.target.value })}
                />
              </Field>
            </div>
            <Field id="form-default-description" label="Description fallback">
              <textarea
                id="form-default-description"
                className="min-h-20 w-full rounded-md border border-border bg-bg-surface px-3 py-2 text-sm text-fg"
                value={draft.defaultDescription}
                onChange={(event) => setDraft({ ...draft, defaultDescription: event.target.value })}
              />
            </Field>
            <fieldset className="space-y-2">
              <legend className="text-sm font-medium text-fg">Default tags</legend>
              {tags.length === 0 ? (
                <p className="text-xs text-fg-faint">No workspace tags yet.</p>
              ) : (
                <div className="flex flex-wrap gap-3">
                  {tags.map((tag) => (
                    <label key={tag.id} className="flex items-center gap-2 text-sm text-fg">
                      <input
                        type="checkbox"
                        checked={draft.defaultTagIds.includes(tag.id)}
                        onChange={(event) =>
                          setDraft({
                            ...draft,
                            defaultTagIds: event.target.checked
                              ? [...draft.defaultTagIds, tag.id]
                              : draft.defaultTagIds.filter((id) => id !== tag.id),
                          })
                        }
                      />
                      {tag.name}
                    </label>
                  ))}
                </div>
              )}
            </fieldset>
          </section>

          <section
            aria-labelledby="form-settings"
            className="space-y-4 rounded-lg border border-border p-4"
          >
            <h3 id="form-settings" className="text-sm font-semibold text-fg">
              Link and limits
            </h3>
            <div className="grid gap-4 sm:grid-cols-2">
              <Field id="form-expires" label="Close at" hint="Expired links answer 404.">
                <Input
                  id="form-expires"
                  type="datetime-local"
                  value={draft.expiresAt}
                  onChange={(event) => setDraft({ ...draft, expiresAt: event.target.value })}
                />
              </Field>
              <Field id="form-limit" label="Submission limit">
                <Input
                  id="form-limit"
                  type="number"
                  min={1}
                  value={draft.submissionLimit}
                  onChange={(event) => setDraft({ ...draft, submissionLimit: event.target.value })}
                />
              </Field>
              <Field id="form-confirmation" label="Confirmation message">
                <Input
                  id="form-confirmation"
                  maxLength={2000}
                  value={draft.confirmationMessage}
                  onChange={(event) =>
                    setDraft({ ...draft, confirmationMessage: event.target.value })
                  }
                />
              </Field>
              <Field id="form-redirect" label="Redirect after submit" hint="Absolute http(s) URL.">
                <Input
                  id="form-redirect"
                  type="url"
                  maxLength={500}
                  value={draft.redirectUrl}
                  onChange={(event) => setDraft({ ...draft, redirectUrl: event.target.value })}
                />
              </Field>
            </div>
          </section>

          <div className="flex justify-end">
            <Button type="submit" loading={update.isPending} disabled={!canManage}>
              Save form
            </Button>
          </div>
        </form>
      ) : null}

      {tab === 'preview' ? <FormPreview draft={draft} /> : null}

      {tab === 'fill' ? (
        canSubmit ? (
          <InternalFill projectId={projectId} form={form} />
        ) : (
          <p className="text-sm text-fg-muted">Viewers cannot submit forms.</p>
        )
      ) : null}

      {tab === 'submissions' ? <SubmissionsTable projectId={projectId} formId={form.id} /> : null}

      <section
        aria-labelledby="form-link"
        className="space-y-3 rounded-lg border border-border p-4"
      >
        <h3 id="form-link" className="text-sm font-semibold text-fg">
          Public link
        </h3>
        <p className="text-xs text-fg-muted">
          {form.public_token_last_used_at
            ? `Last used ${new Date(form.public_token_last_used_at).toLocaleString()}`
            : 'Never used'}
        </p>
        {publicUrl ? (
          <div className="space-y-2">
            <p className="text-xs text-fg-muted">
              This is the only time the full link is shown; copy it now.
            </p>
            <div className="flex flex-wrap gap-2">
              <Input
                readOnly
                value={publicUrl}
                aria-label="Public form link"
                className="min-w-0 flex-1"
              />
              <Button type="button" variant="secondary" onClick={() => void copyLink()}>
                <Copy size={16} aria-hidden="true" /> Copy
              </Button>
            </div>
            <Button asChild variant="secondary" size="sm">
              <a href={publicUrl} target="_blank" rel="noreferrer">
                <ExternalLink size={16} aria-hidden="true" /> Open
              </a>
            </Button>
          </div>
        ) : form.has_public_token ? (
          <div className="space-y-2">
            <p className="text-sm text-fg-muted">
              A public link is active (prefix <code>{form.public_token_prefix}</code>…).
              Regenerating invalidates the old link; the new one is shown once.
            </p>
            <div className="flex flex-wrap gap-2">
              <Button
                type="button"
                variant="secondary"
                disabled={!canManage}
                loading={regenerate.isPending}
                onClick={() =>
                  regenerate.mutate(undefined, {
                    onSuccess: (result) => {
                      setToken(result.public_token);
                      toast.success('New public link generated');
                    },
                    onError: (error) =>
                      toast.error(errorMessage(error, 'Could not regenerate the link.')),
                  })
                }
              >
                <RefreshCw size={16} aria-hidden="true" /> Regenerate
              </Button>
              <Button
                type="button"
                variant="secondary"
                disabled={!canManage}
                loading={revoke.isPending}
                onClick={() =>
                  revoke.mutate(undefined, {
                    onSuccess: () => {
                      setToken(null);
                      toast.success('Public link revoked');
                    },
                    onError: (error) =>
                      toast.error(errorMessage(error, 'Could not revoke the link.')),
                  })
                }
              >
                Revoke
              </Button>
            </div>
          </div>
        ) : (
          <div className="space-y-2">
            <p className="text-sm text-fg-muted">No public link. Anyone with one can submit.</p>
            <Button
              type="button"
              disabled={!canManage}
              loading={regenerate.isPending}
              onClick={() =>
                regenerate.mutate(undefined, {
                  onSuccess: (result) => {
                    setToken(result.public_token);
                    toast.success('Public link generated');
                  },
                  onError: (error) =>
                    toast.error(errorMessage(error, 'Could not generate the link.')),
                })
              }
            >
              Generate public link
            </Button>
          </div>
        )}
      </section>

      <Dialog
        open={deleteOpen}
        onOpenChange={(open) => {
          if (!open && !remove.isPending) setDeleteOpen(false);
        }}
        title="Delete form"
        description="This deletes the form and all of its submission history. Tasks already created are kept."
      >
        <div className="flex justify-end gap-2 pt-2">
          <Button
            type="button"
            variant="secondary"
            onClick={() => setDeleteOpen(false)}
            disabled={remove.isPending}
          >
            Cancel
          </Button>
          <Button
            type="button"
            variant="danger"
            loading={remove.isPending}
            onClick={() =>
              remove.mutate(form.id, {
                onSuccess: () => {
                  toast.success('Form deleted');
                  setDeleteOpen(false);
                  onDeleted();
                },
                onError: (error) => toast.error(errorMessage(error, 'Could not delete the form.')),
              })
            }
          >
            Delete form
          </Button>
        </div>
      </Dialog>
    </div>
  );
}

function FormPreview({ draft }: { draft: FormDraft }) {
  return (
    <div className="space-y-4 rounded-lg border border-border p-4">
      <div className="space-y-1">
        <h3 className="text-lg font-semibold text-fg">{draft.name || 'Untitled form'}</h3>
        {draft.description ? <p className="text-sm text-fg-muted">{draft.description}</p> : null}
      </div>
      {draft.fields.map((field) => (
        <div key={field.id ?? field.label} className="space-y-1">
          <p className="text-sm font-medium text-fg">
            {field.label}
            {field.isRequired ? <span className="text-danger-500"> *</span> : null}
          </p>
          {field.helpText ? <p className="text-xs text-fg-faint">{field.helpText}</p> : null}
          <div className="h-9 rounded-md border border-dashed border-border" aria-hidden="true" />
        </div>
      ))}
      <p className="text-xs text-fg-faint">
        Confirmation: {draft.confirmationMessage || 'Thanks! Your request was received.'}
      </p>
    </div>
  );
}

async function fileToBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = '';
  const chunk = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunk) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunk));
  }
  return btoa(binary);
}

function InternalFill({
  projectId,
  form,
}: {
  projectId: number;
  form: NonNullable<ReturnType<typeof useForm>['data']>;
}) {
  const submit = useSubmitForm(projectId, form.id);
  const [answers, setAnswers] = useState<Answers>({});
  const [files, setFiles] = useState<File[]>([]);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    setAnswers((current) => {
      const next: Answers = { ...current };
      for (const field of form.fields) {
        if (!(field.id in next)) next[field.id] = initialValue(field);
      }
      return next;
    });
  }, [form.fields]);

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setMessage(null);
    const values = form.fields
      .filter((field) => hasAnswer(answers[field.id]))
      .map((field) => ({ field_id: field.id, value: answerPayload(field, answers[field.id]) }));
    const attachments = await Promise.all(
      files.map(async (file) => ({
        filename: file.name,
        content_type: file.type || null,
        data_base64: await fileToBase64(file),
      })),
    );
    submit.mutate(
      { values, ...(attachments.length > 0 ? { attachments } : {}) },
      {
        onSuccess: (submission) => {
          setAnswers({});
          setFiles([]);
          setMessage(
            submission.task_key ? `Submitted; created ${submission.task_key}.` : 'Submitted.',
          );
        },
        onError: (error) => setMessage(errorMessage(error, 'Could not submit the form.')),
      },
    );
  };

  return (
    <form
      onSubmit={(event) => void handleSubmit(event)}
      className="space-y-4 rounded-lg border border-border p-4"
      noValidate
    >
      <p className="text-xs text-fg-muted">
        Signed-in members can submit this form without a public link.
      </p>
      {form.fields.map((field) => (
        <AnswerField
          key={field.id}
          field={field}
          value={answers[field.id]}
          onChange={(value) => setAnswers((current) => ({ ...current, [field.id]: value }))}
        />
      ))}
      <Field id="internal-form-files" label="Attachments" hint="Optional; stored with the task.">
        <Input
          id="internal-form-files"
          type="file"
          multiple
          onChange={(event) => setFiles(Array.from(event.target.files ?? []).slice(0, MAX_FILES))}
        />
      </Field>
      {message ? (
        <p role="status" className="text-sm text-fg-muted">
          {message}
        </p>
      ) : null}
      <Button type="submit" loading={submit.isPending}>
        Submit
      </Button>
    </form>
  );
}

function SubmissionsTable({ projectId, formId }: { projectId: number; formId: number }) {
  const submissions = useFormSubmissions(projectId, formId);
  const items = submissions.data?.items ?? [];
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-semibold text-fg">Submissions</h3>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={() => void submissions.refetch()}
          loading={submissions.isFetching}
        >
          Refresh
        </Button>
      </div>
      {submissions.isError ? (
        <ErrorState
          error={submissions.error}
          title="Unable to load submissions"
          onRetry={() => void submissions.refetch()}
        />
      ) : items.length === 0 ? (
        <p className="text-sm text-fg-muted">No submissions yet.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border border-border">
          <table className="w-full min-w-0 text-left text-sm">
            <thead className="bg-bg-muted text-caption uppercase text-fg-faint">
              <tr>
                <th scope="col" className="px-3 py-2">
                  #
                </th>
                <th scope="col" className="px-3 py-2">
                  Received
                </th>
                <th scope="col" className="px-3 py-2">
                  Source
                </th>
                <th scope="col" className="px-3 py-2">
                  Status
                </th>
                <th scope="col" className="px-3 py-2">
                  Task
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map((row) => (
                <tr key={row.id} className="border-t border-border">
                  <td className="px-3 py-2 tabular-nums">{row.id}</td>
                  <td className="px-3 py-2">{new Date(row.created_at).toLocaleString()}</td>
                  <td className="px-3 py-2">{row.source}</td>
                  <td className="px-3 py-2">
                    <Badge variant={row.status === 'accepted' ? 'success' : 'warning'}>
                      {row.status}
                    </Badge>
                  </td>
                  <td className="px-3 py-2">
                    {row.task_id !== null ? (
                      <Link className="underline" to={`/projects/${projectId}?task=${row.task_id}`}>
                        {row.task_key ?? `#${row.task_id}`}
                      </Link>
                    ) : (
                      '—'
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
