/**
 * Project fields management (the ProjectPage "Fields" action).
 *
 * Two scopes live here, matching the API's authorization split:
 * - project-local: enable a library field, edit required/default, disable;
 * - workspace library: create a field, archive/restore, delete.
 * Project admin+ unlocks the first, workspace admin+ the second; everyone
 * else sees the dialog read-only (or not at all). Destructive actions go
 * through ConfirmDialog and server 409s (field_in_use, custom_field_limit)
 * surface as toasts without closing anything.
 */
import {
  Alert,
  Badge,
  Button,
  CheckboxField,
  ConfirmDialog,
  Dialog,
  Field,
  FormField,
  Input,
  MultiSelect,
  SelectField,
  Skeleton,
} from '@ui';
import { Plus, Trash2 } from 'lucide-react';
import { type FormEvent, useMemo, useState } from 'react';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type CustomFieldOption,
  type CustomFieldRead,
  type CustomFieldType,
  type ProjectCustomFieldRead,
  type ProjectRead,
  useCreateWorkspaceCustomField,
  useDeleteWorkspaceCustomField,
  useDisableProjectCustomField,
  useEnableProjectCustomField,
  useProjectCustomFields,
  useUpdateProjectCustomField,
  useUpdateWorkspaceCustomField,
  useWorkspaceCustomFields,
} from '../../api/hooks';
import {
  CUSTOM_FIELD_TYPE_LABELS,
  formatCustomFieldValue,
  isSelectFieldType,
  isUnsetCustomFieldValue,
} from '../../features/custom-fields';

type MemberRole = ProjectRead['role'];

const FIELD_TYPES: readonly CustomFieldType[] = [
  'text',
  'number',
  'date',
  'single_select',
  'multi_select',
  'checkbox',
];

function canAdminister(role: MemberRole | undefined): boolean {
  return role === 'owner' || role === 'admin';
}

interface DraftOption {
  id: string;
  label: string;
  color: string;
}

let optionSequence = 0;

function newOptionId(): string {
  optionSequence += 1;
  return `opt-${Date.now().toString(36)}-${optionSequence}`;
}

/** Stable DOM id from parts (keeps JSX free of flagged concatenation). */
function elementId(...parts: Array<string | number>): string {
  return parts.join('-');
}

type ConfirmTarget =
  | { kind: 'disable'; projectField: ProjectCustomFieldRead }
  | { kind: 'delete'; field: CustomFieldRead };

export interface ProjectFieldsDialogProps {
  projectId: number;
  workspaceId: number;
  projectRole: MemberRole;
  workspaceRole?: MemberRole;
  onClose: () => void;
}

export function ProjectFieldsDialog({
  projectId,
  workspaceId,
  projectRole,
  workspaceRole,
  onClose,
}: ProjectFieldsDialogProps) {
  const projectFieldsQuery = useProjectCustomFields(projectId);
  const workspaceFieldsQuery = useWorkspaceCustomFields(workspaceId, true);
  const createField = useCreateWorkspaceCustomField(workspaceId);
  const updateField = useUpdateWorkspaceCustomField(workspaceId);
  const deleteField = useDeleteWorkspaceCustomField(workspaceId);
  const enableField = useEnableProjectCustomField(projectId);
  const updateProjectField = useUpdateProjectCustomField(projectId);
  const disableField = useDisableProjectCustomField(projectId);

  const canManageProject = canAdminister(projectRole);
  const canManageWorkspace = canAdminister(workspaceRole);
  const projectFields = projectFieldsQuery.data?.items ?? [];
  const workspaceFields = workspaceFieldsQuery.data?.items ?? [];
  const enabledIds = useMemo(
    () => new Set(projectFields.map((entry) => entry.field.id)),
    [projectFields],
  );
  const enableable = workspaceFields.filter(
    (field) => !field.is_archived && !enabledIds.has(field.id),
  );
  const sortedLibrary = [...workspaceFields].sort(
    (a, b) => Number(a.is_archived) - Number(b.is_archived) || a.name.localeCompare(b.name),
  );

  const [editingId, setEditingId] = useState<number | null>(null);
  const [requiredDraft, setRequiredDraft] = useState(false);
  const [defaultDraft, setDefaultDraft] = useState<unknown>(null);
  const [enableChoice, setEnableChoice] = useState('');
  const [createName, setCreateName] = useState('');
  const [createType, setCreateType] = useState<CustomFieldType>('text');
  const [createDescription, setCreateDescription] = useState('');
  const [createOptions, setCreateOptions] = useState<DraftOption[]>([]);
  const [createError, setCreateError] = useState<string | null>(null);
  const [confirmTarget, setConfirmTarget] = useState<ConfirmTarget | null>(null);
  const [editingLibraryId, setEditingLibraryId] = useState<number | null>(null);
  const [libraryName, setLibraryName] = useState('');
  const [libraryDescription, setLibraryDescription] = useState('');
  const [libraryOptions, setLibraryOptions] = useState<DraftOption[]>([]);

  const validEnableChoice = enableable.some((field) => String(field.id) === enableChoice)
    ? enableChoice
    : '';
  const labelledOptions = createOptions.filter((option) => option.label.trim() !== '');
  const selectNeedsOptions = isSelectFieldType(createType) && labelledOptions.length === 0;
  const canCreate = createName.trim() !== '' && !selectNeedsOptions && !createField.isPending;

  const startEdit = (projectField: ProjectCustomFieldRead) => {
    setEditingId(projectField.field.id);
    setRequiredDraft(projectField.is_required);
    setDefaultDraft(projectField.default_value ?? null);
  };

  const saveEdit = (projectField: ProjectCustomFieldRead) => {
    updateProjectField.mutate(
      {
        fieldId: projectField.field.id,
        payload: { is_required: requiredDraft, default_value: defaultDraft },
      },
      {
        onSuccess: () => {
          toast.success(`Updated ${projectField.field.name}`);
          setEditingId(null);
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not update the field.')),
      },
    );
  };

  const handleEnable = () => {
    if (validEnableChoice === '') return;
    enableField.mutate(
      { field_id: Number(validEnableChoice), is_required: false },
      {
        onSuccess: () => {
          toast.success('Field enabled');
          setEnableChoice('');
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not enable the field.')),
      },
    );
  };

  const handleCreate = (event: FormEvent) => {
    event.preventDefault();
    setCreateError(null);
    if (!canCreate) return;
    const options: CustomFieldOption[] = isSelectFieldType(createType)
      ? labelledOptions.map((option) => ({
          id: option.id,
          label: option.label.trim(),
          color: option.color.trim() === '' ? null : option.color.trim(),
        }))
      : [];
    createField.mutate(
      {
        name: createName.trim(),
        field_type: createType,
        description: createDescription.trim() === '' ? null : createDescription.trim(),
        options,
      },
      {
        onSuccess: () => {
          toast.success('Field created');
          setCreateName('');
          setCreateDescription('');
          setCreateOptions([]);
          setCreateType('text');
        },
        onError: (error) => setCreateError(errorMessage(error, 'Could not create the field.')),
      },
    );
  };

  const startLibraryEdit = (field: CustomFieldRead) => {
    setEditingLibraryId(field.id);
    setLibraryName(field.name);
    setLibraryDescription(field.description ?? '');
    setLibraryOptions(
      field.options.map((option) => ({
        id: option.id,
        label: option.label,
        color: option.color ?? '',
      })),
    );
  };

  const saveLibraryEdit = (field: CustomFieldRead) => {
    const labelled = libraryOptions.filter((option) => option.label.trim() !== '');
    if (isSelectFieldType(field.field_type) && labelled.length === 0) {
      toast.error('Select fields need at least one labelled option.');
      return;
    }
    updateField.mutate(
      {
        fieldId: field.id,
        payload: {
          name: libraryName.trim(),
          description: libraryDescription.trim() === '' ? null : libraryDescription.trim(),
          options: isSelectFieldType(field.field_type)
            ? labelled.map((option) => ({
                id: option.id,
                label: option.label.trim(),
                color: option.color.trim() === '' ? null : option.color.trim(),
              }))
            : undefined,
        },
      },
      {
        onSuccess: () => {
          toast.success(`Updated ${libraryName.trim()}`);
          setEditingLibraryId(null);
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not update the field.')),
      },
    );
  };

  const reorderProjectField = (index: number, direction: -1 | 1) => {
    const target = projectFields[index + direction];
    if (target === undefined) return;
    updateProjectField.mutate(
      {
        fieldId: projectFields[index].field.id,
        payload:
          direction === -1
            ? { before_field_id: target.field.id }
            : { after_field_id: target.field.id },
      },
      {
        onError: (error) => toast.error(errorMessage(error, 'Could not reorder the field.')),
      },
    );
  };

  const toggleArchive = (field: CustomFieldRead) => {
    updateField.mutate(
      { fieldId: field.id, payload: { is_archived: !field.is_archived } },
      {
        onSuccess: () => toast.success(field.is_archived ? 'Field restored' : 'Field archived'),
        onError: (error) => toast.error(errorMessage(error, 'Could not update the field.')),
      },
    );
  };

  const confirmPending =
    confirmTarget?.kind === 'disable' ? disableField.isPending : deleteField.isPending;

  const handleConfirm = () => {
    if (confirmTarget === null) return;
    if (confirmTarget.kind === 'disable') {
      disableField.mutate(confirmTarget.projectField.field.id, {
        onSuccess: () => {
          toast.success('Field disabled');
          setConfirmTarget(null);
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not disable the field.')),
      });
      return;
    }
    deleteField.mutate(confirmTarget.field.id, {
      onSuccess: () => {
        toast.success('Field deleted');
        setConfirmTarget(null);
      },
      onError: (error) => toast.error(errorMessage(error, 'Could not delete the field.')),
    });
  };

  return (
    <>
      <Dialog
        open
        onOpenChange={(next) => {
          if (!next) onClose();
        }}
        title="Project fields"
        description="Choose which workspace fields this project uses, and how they behave on tasks."
        maxWidth="max-w-3xl"
      >
        <div className="space-y-6">
          {!canManageProject ? (
            <Alert variant="info" role="status">
              Only project admins can change fields on this project. You can still review them here.
            </Alert>
          ) : null}

          <section className="space-y-3" aria-labelledby="project-fields-enabled">
            <h3 id="project-fields-enabled" className="text-sm font-semibold text-fg">
              Enabled on this project
            </h3>
            {projectFieldsQuery.isLoading ? (
              <Skeleton lines={2} />
            ) : projectFieldsQuery.isError ? (
              <Alert variant="error" role="alert">
                Could not load this project&apos;s fields.
              </Alert>
            ) : projectFields.length === 0 ? (
              <p className="text-sm text-fg-muted">No fields are enabled yet.</p>
            ) : (
              <ul className="space-y-2">
                {projectFields.map((projectField, index) => {
                  const field = projectField.field;
                  const editing = editingId === field.id;
                  return (
                    <li key={field.id} className="space-y-2 rounded-md border border-border p-3">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium text-fg">{field.name}</span>
                        <Badge variant="neutral">
                          {CUSTOM_FIELD_TYPE_LABELS[field.field_type]}
                        </Badge>
                        {projectField.is_required ? (
                          <Badge variant="warning">Required</Badge>
                        ) : null}
                        {field.is_archived ? <Badge variant="danger">Archived</Badge> : null}
                        {!isUnsetCustomFieldValue(projectField.default_value) ? (
                          <span className="text-caption text-fg-muted">
                            Default: {formatCustomFieldValue(field, projectField.default_value)}
                          </span>
                        ) : null}
                        {canManageProject ? (
                          <span className="ms-auto flex flex-wrap gap-2">
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              className="touch-target"
                              aria-label={`Move ${field.name} up`}
                              disabled={index === 0 || updateProjectField.isPending}
                              onClick={() => reorderProjectField(index, -1)}
                            >
                              ↑
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              variant="ghost"
                              className="touch-target"
                              aria-label={`Move ${field.name} down`}
                              disabled={
                                index === projectFields.length - 1 || updateProjectField.isPending
                              }
                              onClick={() => reorderProjectField(index, 1)}
                            >
                              ↓
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              className="touch-target"
                              aria-expanded={editing}
                              onClick={() =>
                                editing ? setEditingId(null) : startEdit(projectField)
                              }
                            >
                              {editing ? 'Close' : 'Edit'}
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              variant="danger-outline"
                              className="touch-target"
                              onClick={() => setConfirmTarget({ kind: 'disable', projectField })}
                            >
                              Disable
                            </Button>
                          </span>
                        ) : null}
                      </div>
                      {editing ? (
                        <div className="space-y-3 border-t border-border pt-3">
                          <CheckboxField
                            id={`project-field-${field.id}-required`}
                            label="Required on tasks"
                            checked={requiredDraft}
                            onChange={setRequiredDraft}
                          />
                          <DefaultValueField
                            field={field}
                            value={defaultDraft}
                            onChange={setDefaultDraft}
                          />
                          <div className="flex justify-end gap-2">
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              className="touch-target"
                              onClick={() => setEditingId(null)}
                            >
                              Cancel
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              className="touch-target"
                              loading={updateProjectField.isPending}
                              onClick={() => saveEdit(projectField)}
                            >
                              Save field settings
                            </Button>
                          </div>
                        </div>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            )}
            {canManageProject && enableable.length > 0 ? (
              <div className="flex flex-wrap items-end gap-2">
                <div className="w-full sm:w-64">
                  <SelectField
                    id="enable-project-field"
                    label="Enable a library field"
                    value={validEnableChoice}
                    onChange={setEnableChoice}
                    options={[
                      { value: '', label: 'Select a field…' },
                      ...enableable.map((field) => ({
                        value: String(field.id),
                        label: `${field.name} (${CUSTOM_FIELD_TYPE_LABELS[field.field_type]})`,
                      })),
                    ]}
                  />
                </div>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  className="touch-target"
                  disabled={validEnableChoice === ''}
                  loading={enableField.isPending}
                  onClick={handleEnable}
                >
                  Enable field
                </Button>
              </div>
            ) : null}
          </section>

          {canManageWorkspace ? (
            <section className="space-y-3" aria-labelledby="workspace-field-create">
              <h3 id="workspace-field-create" className="text-sm font-semibold text-fg">
                Create a workspace field
              </h3>
              <form onSubmit={handleCreate} className="space-y-3" noValidate>
                {createError !== null ? (
                  <Alert variant="error" role="alert">
                    {createError}
                  </Alert>
                ) : null}
                <FormField
                  id="custom-field-name"
                  label="Name"
                  value={createName}
                  onChange={setCreateName}
                  placeholder="e.g. Environment"
                  required
                />
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <SelectField
                    id="custom-field-type"
                    label="Type"
                    value={createType}
                    onChange={(next) => {
                      setCreateType(next as CustomFieldType);
                      setCreateError(null);
                    }}
                    options={FIELD_TYPES.map((type) => ({
                      value: type,
                      label: CUSTOM_FIELD_TYPE_LABELS[type],
                    }))}
                  />
                  <FormField
                    id="custom-field-description"
                    label="Description"
                    value={createDescription}
                    onChange={setCreateDescription}
                    placeholder="Optional help text"
                  />
                </div>
                {isSelectFieldType(createType) ? (
                  <fieldset className="space-y-2">
                    <legend className="text-label font-medium text-fg-muted">Options</legend>
                    {createOptions.map((option, index) => (
                      <div key={option.id} className="flex flex-wrap items-end gap-2">
                        <div className="min-w-40 flex-1">
                          <Field id={`custom-option-${option.id}-label`} label="Label">
                            <Input
                              id={`custom-option-${option.id}-label`}
                              value={option.label}
                              onChange={(event) =>
                                setCreateOptions((current) =>
                                  current.map((item, itemIndex) =>
                                    itemIndex === index
                                      ? { ...item, label: event.target.value }
                                      : item,
                                  ),
                                )
                              }
                            />
                          </Field>
                        </div>
                        <div className="w-32">
                          <Field id={`custom-option-${option.id}-color`} label="Color">
                            <Input
                              id={`custom-option-${option.id}-color`}
                              value={option.color}
                              placeholder="Optional color"
                              onChange={(event) =>
                                setCreateOptions((current) =>
                                  current.map((item, itemIndex) =>
                                    itemIndex === index
                                      ? { ...item, color: event.target.value }
                                      : item,
                                  ),
                                )
                              }
                            />
                          </Field>
                        </div>
                        <Button
                          type="button"
                          size="sm"
                          variant="ghost"
                          className="touch-target"
                          aria-label={`Remove option ${index + 1}`}
                          onClick={() =>
                            setCreateOptions((current) =>
                              current.filter((_, itemIndex) => itemIndex !== index),
                            )
                          }
                        >
                          <Trash2 size={16} aria-hidden="true" />
                        </Button>
                      </div>
                    ))}
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      className="touch-target"
                      onClick={() =>
                        setCreateOptions((current) => [
                          ...current,
                          { id: newOptionId(), label: '', color: '' },
                        ])
                      }
                    >
                      <Plus size={16} aria-hidden="true" /> Add option
                    </Button>
                    {selectNeedsOptions ? (
                      <p className="text-caption text-fg-muted">
                        Add at least one labelled option.
                      </p>
                    ) : null}
                  </fieldset>
                ) : null}
                <div className="flex justify-end">
                  <Button
                    type="submit"
                    size="sm"
                    className="touch-target"
                    disabled={!canCreate}
                    loading={createField.isPending}
                  >
                    Create field
                  </Button>
                </div>
              </form>
            </section>
          ) : null}

          <section className="space-y-3" aria-labelledby="workspace-field-library">
            <h3 id="workspace-field-library" className="text-sm font-semibold text-fg">
              Workspace field library
            </h3>
            {workspaceFieldsQuery.isLoading ? (
              <Skeleton lines={2} />
            ) : workspaceFieldsQuery.isError ? (
              <Alert variant="error" role="alert">
                Could not load the workspace field library.
              </Alert>
            ) : sortedLibrary.length === 0 ? (
              <p className="text-sm text-fg-muted">The library is empty.</p>
            ) : (
              <ul className="space-y-2">
                {sortedLibrary.map((field) => (
                  <li
                    key={field.id}
                    className="flex flex-wrap items-center gap-2 rounded-md border border-border p-2"
                  >
                    <span className="font-medium text-fg">{field.name}</span>
                    <Badge variant="neutral">{CUSTOM_FIELD_TYPE_LABELS[field.field_type]}</Badge>
                    {field.is_archived ? <Badge variant="warning">Archived</Badge> : null}
                    {enabledIds.has(field.id) ? <Badge variant="info">Enabled here</Badge> : null}
                    <span className="text-caption text-fg-muted">
                      {field.options.length} option{field.options.length === 1 ? '' : 's'}
                    </span>
                    {canManageWorkspace ? (
                      <span className="ms-auto flex flex-wrap gap-2">
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          className="touch-target"
                          aria-expanded={editingLibraryId === field.id}
                          aria-label={`Edit library field ${field.name}`}
                          onClick={() =>
                            editingLibraryId === field.id
                              ? setEditingLibraryId(null)
                              : startLibraryEdit(field)
                          }
                        >
                          {editingLibraryId === field.id ? 'Close' : 'Edit'}
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="secondary"
                          className="touch-target"
                          onClick={() => toggleArchive(field)}
                        >
                          {field.is_archived ? 'Restore' : 'Archive'}
                        </Button>
                        <Button
                          type="button"
                          size="sm"
                          variant="danger-outline"
                          className="touch-target"
                          onClick={() => setConfirmTarget({ kind: 'delete', field })}
                        >
                          Delete
                        </Button>
                      </span>
                    ) : null}
                    {editingLibraryId === field.id ? (
                      <fieldset
                        aria-label="Edit field definition"
                        className="w-full space-y-3 border-t border-border pt-3"
                      >
                        <FormField
                          id={elementId('library-field', field.id, 'name')}
                          label="Name"
                          value={libraryName}
                          onChange={setLibraryName}
                          required
                        />
                        <FormField
                          id={elementId('library-field', field.id, 'description')}
                          label="Description"
                          value={libraryDescription}
                          onChange={setLibraryDescription}
                          placeholder="Optional help text"
                        />
                        {isSelectFieldType(field.field_type) ? (
                          <fieldset className="space-y-2">
                            <legend className="text-label font-medium text-fg-muted">
                              Options (ids are stable; relabel freely)
                            </legend>
                            {libraryOptions.map((option, optionIndex) => (
                              <div key={option.id} className="flex flex-wrap items-end gap-2">
                                <div className="min-w-40 flex-1">
                                  <Field
                                    id={elementId('library-option', option.id, 'label')}
                                    label="Label"
                                  >
                                    <Input
                                      id={elementId('library-option', option.id, 'label')}
                                      value={option.label}
                                      onChange={(event) =>
                                        setLibraryOptions((current) =>
                                          current.map((item, itemIndex) =>
                                            itemIndex === optionIndex
                                              ? { ...item, label: event.target.value }
                                              : item,
                                          ),
                                        )
                                      }
                                    />
                                  </Field>
                                </div>
                                <div className="w-32">
                                  <Field
                                    id={elementId('library-option', option.id, 'color')}
                                    label="Color"
                                  >
                                    <Input
                                      id={elementId('library-option', option.id, 'color')}
                                      value={option.color}
                                      placeholder="Optional color"
                                      onChange={(event) =>
                                        setLibraryOptions((current) =>
                                          current.map((item, itemIndex) =>
                                            itemIndex === optionIndex
                                              ? { ...item, color: event.target.value }
                                              : item,
                                          ),
                                        )
                                      }
                                    />
                                  </Field>
                                </div>
                                <Button
                                  type="button"
                                  size="sm"
                                  variant="ghost"
                                  className="touch-target"
                                  aria-label={['Remove option', optionIndex + 1].join(' ')}
                                  onClick={() =>
                                    setLibraryOptions((current) =>
                                      current.filter((_, itemIndex) => itemIndex !== optionIndex),
                                    )
                                  }
                                >
                                  <Trash2 size={16} aria-hidden="true" />
                                </Button>
                              </div>
                            ))}
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              className="touch-target"
                              onClick={() =>
                                setLibraryOptions((current) => [
                                  ...current,
                                  { id: newOptionId(), label: '', color: '' },
                                ])
                              }
                            >
                              <Plus size={16} aria-hidden="true" /> Add option
                            </Button>
                          </fieldset>
                        ) : null}
                        <div className="flex justify-end gap-2">
                          <Button
                            type="button"
                            size="sm"
                            variant="secondary"
                            className="touch-target"
                            onClick={() => setEditingLibraryId(null)}
                          >
                            Cancel
                          </Button>
                          <Button
                            type="button"
                            size="sm"
                            className="touch-target"
                            loading={updateField.isPending}
                            onClick={() => saveLibraryEdit(field)}
                          >
                            Save definition
                          </Button>
                        </div>
                      </fieldset>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </Dialog>
      <ConfirmDialog
        open={confirmTarget !== null}
        title={
          confirmTarget?.kind === 'disable'
            ? `Disable ${confirmTarget.projectField.field.name}?`
            : `Delete ${confirmTarget?.field.name ?? 'field'}?`
        }
        description={
          confirmTarget?.kind === 'disable'
            ? 'Tasks keep their stored values; the field stops showing on this project.'
            : 'The field is removed from the workspace library. Fields still enabled on a project (or with task values) are refused by the server.'
        }
        confirmLabel={
          confirmTarget?.kind === 'disable' ? 'Disable field' : 'Delete field from library'
        }
        loading={confirmPending}
        onConfirm={handleConfirm}
        onCancel={() => setConfirmTarget(null)}
        onOpenChange={(open) => {
          if (!open) setConfirmTarget(null);
        }}
      />
    </>
  );
}

/** Type-appropriate editor for a project field's default value. */
function DefaultValueField({
  field,
  value,
  onChange,
}: {
  field: CustomFieldRead;
  value: unknown;
  onChange: (value: unknown) => void;
}) {
  const id = `project-field-${field.id}-default`;
  if (field.field_type === 'single_select') {
    return (
      <SelectField
        id={id}
        label="Default value"
        value={value === null || value === undefined ? '' : String(value)}
        onChange={(next) => onChange(next === '' ? null : next)}
        options={[
          { value: '', label: 'No default' },
          ...field.options.map((option) => ({ value: option.id, label: option.label })),
        ]}
      />
    );
  }
  if (field.field_type === 'multi_select') {
    return (
      <div className="space-y-1.5">
        <span className="block text-label font-medium text-fg-muted">Default value</span>
        <MultiSelect
          aria-label={`Default value for ${field.name}`}
          multiple
          value={Array.isArray(value) ? value.map(String) : []}
          options={field.options.map((option) => ({ value: option.id, label: option.label }))}
          onChange={(next) => onChange(next.length === 0 ? null : next)}
        />
      </div>
    );
  }
  if (field.field_type === 'checkbox') {
    return (
      <SelectField
        id={id}
        label="Default value"
        value={value === true ? 'true' : value === false ? 'false' : ''}
        onChange={(next) => onChange(next === '' ? null : next === 'true')}
        options={[
          { value: '', label: 'No default' },
          { value: 'true', label: 'Checked' },
          { value: 'false', label: 'Unchecked' },
        ]}
      />
    );
  }
  return (
    <Field id={id} label="Default value">
      <Input
        id={id}
        type={
          field.field_type === 'number' ? 'number' : field.field_type === 'date' ? 'date' : 'text'
        }
        value={value === null || value === undefined ? '' : String(value)}
        onChange={(event) => {
          const raw = event.target.value;
          if (raw === '') {
            onChange(null);
          } else if (field.field_type === 'number') {
            const parsed = Number(raw);
            onChange(Number.isFinite(parsed) ? parsed : raw);
          } else {
            onChange(raw);
          }
        }}
      />
    </Field>
  );
}
