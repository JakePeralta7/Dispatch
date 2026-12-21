import { Badge, Button, CheckboxField, Dialog, FormField, Input, SelectField } from '@ui';
import { BookmarkPlus, ChevronDown, SlidersHorizontal, Star, X } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import {
  type CustomFieldRead,
  type ProjectCustomFieldRead,
  type ProjectMemberRead,
  type SavedFilterRead,
  type StatusSummary,
  useClearDefaultSavedView,
  useCreateSavedFilter,
  useDeleteSavedFilter,
  useMe,
  useSavedFilters,
  useSetDefaultSavedView,
  useWorkspaceTags,
} from '../api/hooks';
import {
  APPROVAL_STATES,
  type ApprovalState,
  criteriaFromFilters,
  defaultSortDirection,
  EMPTY_FILTERS,
  filtersFromCriteria,
  isEmptyFilters,
  type ProjectTaskFilters,
  TASK_SORT_FIELDS,
  TASK_SORT_LABELS,
  type TaskFilterCriteria,
  type TaskSort,
  taskSortParam,
} from '../features/project-filters';
import {
  type SavedViewLayout,
  type SavedViewSharing,
  savedSortValue,
} from '../features/saved-views';
import {
  DUE_LABELS,
  DUE_VALUES,
  STATUS_CATEGORIES,
  STATUS_CATEGORY_LABELS,
  TASK_PRIORITIES,
  TASK_PRIORITY_LABELS,
} from '../features/task-vocabulary';

function ToggleChip({
  label,
  active,
  onToggle,
}: {
  label: string;
  active: boolean;
  onToggle: () => void;
}) {
  return (
    <Button
      type="button"
      size="sm"
      variant={active ? 'primary' : 'outline'}
      aria-pressed={active}
      onClick={onToggle}
    >
      {label}
    </Button>
  );
}

/**
 * Saved-filter chips: click applies the stored criteria, the × deletes.
 * Shared by the project filter bar (project-scoped + global filters) and
 * My Tasks (all owned filters applied client-side over fetched groups).
 */
export function SavedFilterChips({
  filters,
  onApply,
  onSetDefault,
  onClearDefault,
  currentUserId,
}: {
  filters: SavedFilterRead[];
  /** Receives the whole saved filter so callers can honour its project scope. */
  onApply: (saved: SavedFilterRead) => void;
  onSetDefault?: (saved: SavedFilterRead) => void;
  onClearDefault?: (saved: SavedFilterRead) => void;
  /** When known, the delete affordance is owner-only (shared views are read-only). */
  currentUserId?: number | null;
}) {
  const deleteFilter = useDeleteSavedFilter();
  if (filters.length === 0) return null;
  return (
    <fieldset className="flex flex-wrap items-center gap-1" aria-label="Saved filters">
      <span className="text-sm font-medium text-fg-muted">Saved:</span>
      {filters.map((saved) => (
        <span
          key={saved.id}
          className="inline-flex items-center gap-1 rounded-md border border-border bg-bg-surface px-1"
        >
          <Button type="button" size="xs" variant="ghost" onClick={() => onApply(saved)}>
            {saved.name}
          </Button>
          {saved.sharing === 'project' ? <Badge variant="info">Shared</Badge> : null}
          {onSetDefault !== undefined && saved.project_id !== null ? (
            <Button
              type="button"
              size="xs"
              variant="ghost"
              aria-pressed={saved.is_default}
              aria-label={
                saved.is_default
                  ? `Clear default view ${saved.name}`
                  : `Set ${saved.name} as default view`
              }
              onClick={() => {
                if (saved.is_default) onClearDefault?.(saved);
                else onSetDefault(saved);
              }}
            >
              <Star
                size={12}
                aria-hidden="true"
                fill={saved.is_default ? 'currentColor' : 'none'}
              />
            </Button>
          ) : null}
          {currentUserId === undefined || saved.owner_id === currentUserId ? (
            <Button
              type="button"
              size="xs"
              variant="ghost"
              aria-label={`Delete saved filter ${saved.name}`}
              onClick={() =>
                deleteFilter.mutate(saved.id, {
                  onError: (error) =>
                    toast.error(
                      error instanceof Error ? error.message : 'Could not delete filter.',
                    ),
                })
              }
            >
              <X size={12} aria-hidden="true" />
            </Button>
          ) : null}
        </span>
      ))}
    </fieldset>
  );
}

const EMPTY_FILTER_OPTION = '__empty__';

/**
 * One enabled field's filter control: free-text-ish fields get an input plus
 * an explicit "is empty" checkbox, option fields a select including the
 * empty sentinel. Values are the raw strings the server list expects.
 */
function CustomFieldFilterControl({
  field,
  value,
  empty,
  onValueChange,
  onEmptyChange,
}: {
  field: CustomFieldRead;
  value: string;
  empty: boolean;
  onValueChange: (value: string) => void;
  onEmptyChange: (empty: boolean) => void;
}) {
  const id = `filter-custom-field-${field.id}`;
  if (
    field.field_type === 'single_select' ||
    field.field_type === 'multi_select' ||
    field.field_type === 'checkbox'
  ) {
    const options =
      field.field_type === 'checkbox'
        ? [
            { value: 'true', label: 'Checked' },
            { value: 'false', label: 'Unchecked' },
          ]
        : field.options.map((option) => ({ value: option.id, label: option.label }));
    return (
      <div className="w-full sm:w-44">
        <SelectField
          id={id}
          label={field.name}
          value={empty ? EMPTY_FILTER_OPTION : value}
          onChange={(next) => {
            if (next === EMPTY_FILTER_OPTION) {
              onEmptyChange(true);
              return;
            }
            onEmptyChange(false);
            onValueChange(next);
          }}
          options={[
            { value: '', label: 'Any' },
            ...options,
            { value: EMPTY_FILTER_OPTION, label: 'Is empty' },
          ]}
        />
      </div>
    );
  }
  return (
    <div className="w-full space-y-1.5 sm:w-44">
      <label htmlFor={id} className="block text-sm font-medium text-fg-muted">
        {field.name}
      </label>
      <Input
        id={id}
        type={
          field.field_type === 'number' ? 'number' : field.field_type === 'date' ? 'date' : 'text'
        }
        value={empty ? '' : value}
        disabled={empty}
        placeholder="Any"
        onChange={(event) => onValueChange(event.target.value)}
      />
      <CheckboxField id={`${id}-empty`} label="Is empty" checked={empty} onChange={onEmptyChange} />
    </div>
  );
}

function SaveFilterDialog({
  onClose,
  onSave,
}: {
  onClose: () => void;
  onSave: (options: { name: string; sharing: SavedViewSharing; isDefault: boolean }) => void;
}) {
  const [name, setName] = useState('');
  const [sharing, setSharing] = useState<SavedViewSharing>('private');
  const [makeDefault, setMakeDefault] = useState(false);
  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (name.trim() !== '') onSave({ name: name.trim(), sharing, isDefault: makeDefault });
  };
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      title="Save current view"
      description="A saved view stores the filters, layout, sort, grouping and columns. Private views are visible only to you; project views are readable by everyone on this project."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        <FormField
          id="save-filter-name"
          label="View name"
          autoComplete="off"
          value={name}
          onChange={setName}
          required
        />
        <SelectField
          id="save-filter-sharing"
          label="Who can see it"
          value={sharing}
          onChange={(next) => setSharing(next === 'project' ? 'project' : 'private')}
          options={[
            { value: 'private', label: 'Only me' },
            { value: 'project', label: 'Everyone on this project' },
          ]}
        />
        <CheckboxField
          id="save-filter-default"
          label="Make this my default view for this project"
          checked={makeDefault}
          onChange={setMakeDefault}
        />
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={name.trim() === ''}>
            Save view
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/**
 * Shared project filter bar (Task 12): text, status (chips + category),
 * assignee, tags, and due window, plus saved-filter apply/save/delete.
 * The board applies this state client-side over the columns payload;
 * the list view replays it as server query params (see ProjectPage).
 */
export interface ProjectFilterBarProps {
  projectId: number;
  workspaceId: number | null;
  statuses: readonly StatusSummary[];
  members: readonly ProjectMemberRead[];
  /** Enabled project fields, in display order (drives filter/sort controls). */
  fields?: readonly ProjectCustomFieldRead[];
  value: ProjectTaskFilters;
  onChange: (filters: ProjectTaskFilters) => void;
  /** Server-side sort state; omitted hides the sort controls (board view). */
  sort?: TaskSort | null;
  onSortChange?: (sort: TaskSort | null) => void;
  /** Presentation state captured when the current view is saved. */
  layout?: SavedViewLayout;
  groupBy?: string | null;
  columns?: readonly string[];
  /** Apply a saved view; defaults to applying only its criteria. */
  onApplySaved?: (saved: SavedFilterRead) => void;
}

export function ProjectFilterBar({
  projectId,
  workspaceId,
  statuses,
  members,
  fields = [],
  value,
  onChange,
  sort = null,
  onSortChange,
  layout = 'list',
  groupBy = null,
  columns = [],
  onApplySaved,
}: ProjectFilterBarProps) {
  const tagsQuery = useWorkspaceTags(workspaceId);
  const tags = tagsQuery.data?.items ?? [];
  const me = useMe();
  const savedQuery = useSavedFilters();
  const createSaved = useCreateSavedFilter();
  const setDefault = useSetDefaultSavedView();
  const clearDefault = useClearDefaultSavedView();
  const [saveOpen, setSaveOpen] = useState(false);
  const [filtersExpanded, setFiltersExpanded] = useState(false);

  const savedForProject = (savedQuery.data?.items ?? []).filter(
    (saved) => saved.project_id === null || saved.project_id === projectId,
  );

  const set = (patch: Partial<ProjectTaskFilters>) => onChange({ ...value, ...patch });
  const toggleStatus = (statusId: number) =>
    set({
      statusIds: value.statusIds.includes(statusId)
        ? value.statusIds.filter((id) => id !== statusId)
        : [...value.statusIds, statusId],
    });
  const toggleTag = (tagId: number) =>
    set({
      tagIds: value.tagIds.includes(tagId)
        ? value.tagIds.filter((id) => id !== tagId)
        : [...value.tagIds, tagId],
    });
  const togglePriority = (priority: ProjectTaskFilters['priority'][number]) =>
    set({
      priority: value.priority.includes(priority)
        ? value.priority.filter((item) => item !== priority)
        : [...value.priority, priority],
    });
  const setDate = (
    field: 'dueAfter' | 'dueBefore' | 'startAfter' | 'startBefore',
    next: string,
  ) => {
    const patch =
      field === 'dueAfter'
        ? { dueAfter: next }
        : field === 'dueBefore'
          ? { dueBefore: next }
          : field === 'startAfter'
            ? { startAfter: next }
            : { startBefore: next };
    set(patch);
  };
  // One value per field: setting a value drops an "is empty" marker and
  // vice versa, so the two controls can never contradict each other.
  const setCustomFieldValue = (fieldId: number, nextValue: string) => {
    const others = value.customFieldFilters.filter((pair) => pair.fieldId !== fieldId);
    set({
      customFieldFilters: nextValue === '' ? others : [...others, { fieldId, value: nextValue }],
      customFieldEmpty:
        nextValue === ''
          ? value.customFieldEmpty
          : value.customFieldEmpty.filter((id) => id !== fieldId),
    });
  };
  const setCustomFieldEmpty = (fieldId: number, empty: boolean) => {
    set({
      customFieldFilters: empty
        ? value.customFieldFilters.filter((pair) => pair.fieldId !== fieldId)
        : value.customFieldFilters,
      customFieldEmpty: empty
        ? [...new Set([...value.customFieldEmpty, fieldId])]
        : value.customFieldEmpty.filter((id) => id !== fieldId),
    });
  };

  const activeFilterCount =
    Number(value.q.trim() !== '') +
    Number(value.assigneeId !== null) +
    Number(value.statusCategory !== null) +
    value.statusIds.length +
    value.tagIds.length +
    Number(value.due !== null) +
    value.priority.length +
    Number(value.dueBefore !== '') +
    Number(value.dueAfter !== '') +
    Number(value.startBefore !== '') +
    Number(value.startAfter !== '') +
    Number(value.createdById !== null) +
    Number(value.watcherId !== null) +
    Number(value.completed !== null) +
    Number(value.milestone !== null) +
    value.approvalStates.length +
    Number(value.approverId !== null) +
    value.customFieldFilters.length +
    value.customFieldEmpty.length;
  const clearFilters = () => onChange({ ...EMPTY_FILTERS });

  const handleSave = ({
    name,
    sharing,
    isDefault,
  }: {
    name: string;
    sharing: SavedViewSharing;
    isDefault: boolean;
  }) => {
    createSaved.mutate(
      {
        name,
        project_id: projectId,
        criteria: criteriaFromFilters(value) as unknown as Record<string, unknown>,
        layout,
        sort: savedSortValue(sort, value.customSort) ?? undefined,
        group_by: groupBy ?? undefined,
        visible_columns: [...columns],
        sharing,
      },
      {
        onSuccess: (created) => {
          if (isDefault) setDefault.mutate(created.id);
          toast.success(`Saved view “${name}”`);
          setSaveOpen(false);
        },
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not save the view.'),
      },
    );
  };

  const memberChoices = members.map((member) => ({
    value: String(member.user_id),
    label: member.display_name,
  }));
  const assigneeOptions = [
    { value: '', label: 'Anyone' },
    { value: 'me', label: 'Assigned to me' },
    ...memberChoices,
  ];
  const memberOptions = [
    { value: '', label: 'Anyone' },
    { value: 'me', label: 'Me' },
    ...memberChoices,
  ];

  return (
    <fieldset className="space-y-2" aria-label="Task filters">
      <div className="flex flex-wrap items-end gap-2">
        <div className="w-full space-y-1.5 sm:w-64">
          <label htmlFor="filter-q" className="block text-sm font-medium text-fg-muted">
            Search
          </label>
          <Input
            id="filter-q"
            aria-label="Filter tasks by text"
            placeholder="Filter by text…"
            value={value.q}
            onChange={(event) => set({ q: event.target.value })}
          />
        </div>
        <Button
          type="button"
          size="sm"
          variant="secondary"
          className="md:hidden"
          aria-expanded={filtersExpanded}
          aria-controls="project-filter-options"
          onClick={() => setFiltersExpanded((expanded) => !expanded)}
        >
          <SlidersHorizontal size={14} aria-hidden="true" />
          Filters{activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}
          <ChevronDown
            size={14}
            aria-hidden="true"
            className={filtersExpanded ? 'rotate-180 transition-transform' : 'transition-transform'}
          />
        </Button>
        {activeFilterCount > 0 ? (
          <Button
            type="button"
            size="sm"
            variant="ghost"
            className="md:hidden"
            onClick={clearFilters}
          >
            Clear
          </Button>
        ) : null}
        <div
          id="project-filter-options"
          className={`${filtersExpanded ? 'flex' : 'hidden'} w-full flex-wrap items-end gap-2 md:flex`}
        >
          <div className="w-full sm:w-48">
            <SelectField
              id="filter-assignee"
              label="Assignee"
              value={value.assigneeId === null ? '' : String(value.assigneeId)}
              onChange={(next) =>
                set({ assigneeId: next === '' ? null : next === 'me' ? 'me' : Number(next) })
              }
              options={assigneeOptions}
            />
          </div>
          <div className="w-full sm:w-44">
            <SelectField
              id="filter-category"
              label="Category"
              value={value.statusCategory ?? ''}
              onChange={(next) =>
                set({
                  statusCategory:
                    next === '' ? null : (next as ProjectTaskFilters['statusCategory']),
                })
              }
              options={[
                { value: '', label: 'Any category' },
                ...STATUS_CATEGORIES.map((category) => ({
                  value: category,
                  label: STATUS_CATEGORY_LABELS[category],
                })),
              ]}
            />
          </div>
          <div className="w-full sm:w-44">
            <SelectField
              id="filter-due"
              label="Due"
              value={value.due ?? ''}
              onChange={(next) =>
                set({ due: next === '' ? null : (next as ProjectTaskFilters['due']) })
              }
              options={[
                { value: '', label: 'Any due date' },
                ...DUE_VALUES.map((due) => ({ value: due, label: DUE_LABELS[due] })),
              ]}
            />
          </div>
          <div className="w-full sm:w-44">
            <SelectField
              id="filter-completed"
              label="Completion"
              value={value.completed === null ? '' : String(value.completed)}
              onChange={(next) => set({ completed: next === '' ? null : next === 'true' })}
              options={[
                { value: '', label: 'Any completion' },
                { value: 'false', label: 'Open' },
                { value: 'true', label: 'Completed' },
              ]}
            />
          </div>
          <div className="w-full sm:w-44">
            <SelectField
              id="filter-milestone"
              label="Milestone"
              value={value.milestone === null ? '' : String(value.milestone)}
              onChange={(next) => set({ milestone: next === '' ? null : next === 'true' })}
              options={[
                { value: '', label: 'Any task' },
                { value: 'true', label: 'Milestones only' },
                { value: 'false', label: 'Non-milestones' },
              ]}
            />
          </div>
          <div className="w-full sm:w-44">
            <SelectField
              id="filter-creator"
              label="Creator"
              value={value.createdById === null ? '' : String(value.createdById)}
              onChange={(next) =>
                set({
                  createdById: next === '' ? null : next === 'me' ? 'me' : Number(next),
                })
              }
              options={memberOptions}
            />
          </div>
          <div className="w-full sm:w-44">
            <SelectField
              id="filter-watcher"
              label="Watcher"
              value={value.watcherId === null ? '' : String(value.watcherId)}
              onChange={(next) =>
                set({ watcherId: next === '' ? null : next === 'me' ? 'me' : Number(next) })
              }
              options={[
                { value: '', label: 'Anyone' },
                { value: 'me', label: 'Tasks I watch' },
              ]}
            />
          </div>
          <div className="w-full sm:w-44">
            <SelectField
              id="filter-approval"
              label="Approval"
              value={value.approvalStates[0] ?? ''}
              onChange={(next) =>
                set({
                  approvalStates: next === '' ? [] : [next as ApprovalState],
                })
              }
              options={[
                { value: '', label: 'Any approval' },
                ...APPROVAL_STATES.map((state) => ({
                  value: state,
                  label: state.replaceAll('_', ' '),
                })),
              ]}
            />
          </div>
          <div className="w-full sm:w-44">
            <SelectField
              id="filter-approver"
              label="Approver"
              value={value.approverId === null ? '' : String(value.approverId)}
              onChange={(next) =>
                set({
                  approverId: next === '' ? null : next === 'me' ? 'me' : Number(next),
                })
              }
              options={memberOptions}
            />
          </div>
          {(
            [
              ['due-after', 'Due on/after', 'dueAfter'],
              ['due-before', 'Due on/before', 'dueBefore'],
              ['start-after', 'Start on/after', 'startAfter'],
              ['start-before', 'Start on/before', 'startBefore'],
            ] as const
          ).map(([id, label, field]) => (
            <div key={id} className="w-full space-y-1.5 sm:w-40">
              <label htmlFor={`filter-${id}`} className="block text-sm font-medium text-fg-muted">
                {label}
              </label>
              <Input
                id={`filter-${id}`}
                type="date"
                value={value[field]}
                onChange={(event) => setDate(field, event.target.value)}
              />
            </div>
          ))}
          {fields.map((projectField) => (
            <CustomFieldFilterControl
              key={projectField.field.id}
              field={projectField.field}
              value={
                value.customFieldFilters.find((pair) => pair.fieldId === projectField.field.id)
                  ?.value ?? ''
              }
              empty={value.customFieldEmpty.includes(projectField.field.id)}
              onValueChange={(next) => setCustomFieldValue(projectField.field.id, next)}
              onEmptyChange={(empty) => setCustomFieldEmpty(projectField.field.id, empty)}
            />
          ))}
          {fields.length > 0 ? (
            <div className="w-full sm:w-52">
              <SelectField
                id="filter-custom-sort"
                label="Sort by field"
                value={value.customSort ?? ''}
                onChange={(next) => set({ customSort: next === '' ? null : next })}
                options={[
                  { value: '', label: 'Default order' },
                  ...fields.flatMap((projectField) => [
                    {
                      value: `${projectField.field.id}:asc`,
                      label: `${projectField.field.name} (ascending)`,
                    },
                    {
                      value: `${projectField.field.id}:desc`,
                      label: `${projectField.field.name} (descending)`,
                    },
                  ]),
                ]}
              />
            </div>
          ) : null}
          {!isEmptyFilters(value) ? (
            <Button type="button" size="sm" variant="ghost" onClick={clearFilters}>
              Clear filters
            </Button>
          ) : null}
          <Button type="button" size="sm" variant="secondary" onClick={() => setSaveOpen(true)}>
            <BookmarkPlus size={14} aria-hidden="true" /> Save view
          </Button>
          <div className="flex w-full flex-wrap items-center gap-1 border-t border-border pt-2">
            <span className="text-sm font-medium text-fg-muted">Priority:</span>
            {TASK_PRIORITIES.map((priority) => (
              <ToggleChip
                key={priority}
                label={TASK_PRIORITY_LABELS[priority]}
                active={value.priority.includes(priority)}
                onToggle={() => togglePriority(priority)}
              />
            ))}
            <span className="text-sm font-medium text-fg-muted">Status:</span>
            {statuses.map((status) => (
              <ToggleChip
                key={status.id}
                label={status.name}
                active={value.statusIds.includes(status.id)}
                onToggle={() => toggleStatus(status.id)}
              />
            ))}
            {tags.length > 0 ? (
              <span className="text-sm font-medium text-fg-muted">Tags:</span>
            ) : null}
            {tags.map((tag) => (
              <ToggleChip
                key={tag.id}
                label={tag.name}
                active={value.tagIds.includes(tag.id)}
                onToggle={() => toggleTag(tag.id)}
              />
            ))}
            {value.tagIds.length > 0 ? (
              <Badge variant="info">{value.tagIds.length} selected</Badge>
            ) : null}
          </div>
          {onSortChange ? (
            <div className="flex w-full flex-wrap items-end gap-2 border-t border-border pt-2">
              <div className="w-full sm:w-48">
                <SelectField
                  id="sort-field"
                  label="Sort by"
                  value={sort?.field ?? ''}
                  onChange={(next) => {
                    if (next === '') {
                      onSortChange(null);
                      return;
                    }
                    const field = next as TaskSort['field'];
                    onSortChange({
                      field,
                      direction:
                        sort?.field === field ? sort.direction : defaultSortDirection(field),
                    });
                  }}
                  options={[
                    { value: '', label: 'Default order' },
                    ...TASK_SORT_FIELDS.map((field) => ({
                      value: field,
                      label: TASK_SORT_LABELS[field],
                    })),
                  ]}
                />
              </div>
              {sort !== null ? (
                <div className="w-full sm:w-40">
                  <SelectField
                    id="sort-direction"
                    label="Direction"
                    value={sort.direction}
                    onChange={(next) =>
                      onSortChange({ ...sort, direction: next === 'desc' ? 'desc' : 'asc' })
                    }
                    options={[
                      { value: 'asc', label: 'Ascending' },
                      { value: 'desc', label: 'Descending' },
                    ]}
                  />
                </div>
              ) : null}
              {sort !== null ? (
                <span className="text-caption text-fg-muted">
                  Server sort (list view): {taskSortParam(sort)}
                </span>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>
      <SavedFilterChips
        filters={savedForProject}
        onApply={(saved) => {
          if (onApplySaved !== undefined) onApplySaved(saved);
          else onChange(filtersFromCriteria(saved.criteria as TaskFilterCriteria));
        }}
        onSetDefault={(saved) =>
          setDefault.mutate(saved.id, {
            onError: (error) =>
              toast.error(error instanceof Error ? error.message : 'Could not set the default.'),
          })
        }
        onClearDefault={(saved) =>
          clearDefault.mutate(saved.id, {
            onError: (error) =>
              toast.error(error instanceof Error ? error.message : 'Could not clear the default.'),
          })
        }
        currentUserId={me.data?.id ?? null}
      />
      {saveOpen ? (
        <SaveFilterDialog onClose={() => setSaveOpen(false)} onSave={handleSave} />
      ) : null}
    </fieldset>
  );
}
