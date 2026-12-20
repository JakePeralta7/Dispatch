import { Badge, Button, Dialog, FormField, Input, SelectField } from '@ui';
import { BookmarkPlus, ChevronDown, SlidersHorizontal, X } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import {
  type ProjectMemberRead,
  type SavedFilterRead,
  type StatusSummary,
  useCreateSavedFilter,
  useDeleteSavedFilter,
  useSavedFilters,
  useWorkspaceTags,
} from '../api/hooks';
import {
  criteriaFromFilters,
  defaultSortDirection,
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
}: {
  filters: SavedFilterRead[];
  /** Receives the whole saved filter so callers can honour its project scope. */
  onApply: (saved: SavedFilterRead) => void;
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
          <Button
            type="button"
            size="xs"
            variant="ghost"
            aria-label={`Delete saved filter ${saved.name}`}
            onClick={() =>
              deleteFilter.mutate(saved.id, {
                onError: (error) =>
                  toast.error(error instanceof Error ? error.message : 'Could not delete filter.'),
              })
            }
          >
            <X size={12} aria-hidden="true" />
          </Button>
        </span>
      ))}
    </fieldset>
  );
}

function SaveFilterDialog({
  onClose,
  onSave,
}: {
  onClose: () => void;
  onSave: (name: string) => void;
}) {
  const [name, setName] = useState('');
  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (name.trim() !== '') onSave(name.trim());
  };
  return (
    <Dialog
      open
      onOpenChange={(next) => {
        if (!next) onClose();
      }}
      title="Save current filters"
      description="Saved filters are private to you and replay against this project's task list."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        <FormField
          id="save-filter-name"
          label="Filter name"
          autoComplete="off"
          value={name}
          onChange={setName}
          required
        />
        <div className="flex justify-end gap-2">
          <Button type="button" variant="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button type="submit" disabled={name.trim() === ''}>
            Save filter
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
  value: ProjectTaskFilters;
  onChange: (filters: ProjectTaskFilters) => void;
  /** Server-side sort state; omitted hides the sort controls (board view). */
  sort?: TaskSort | null;
  onSortChange?: (sort: TaskSort | null) => void;
}

export function ProjectFilterBar({
  projectId,
  workspaceId,
  statuses,
  members,
  value,
  onChange,
  sort = null,
  onSortChange,
}: ProjectFilterBarProps) {
  const tagsQuery = useWorkspaceTags(workspaceId);
  const tags = tagsQuery.data?.items ?? [];
  const savedQuery = useSavedFilters();
  const createSaved = useCreateSavedFilter();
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
    Number(value.completed !== null);
  const clearFilters = () =>
    onChange({
      ...value,
      statusIds: [],
      statusCategory: null,
      assigneeId: null,
      tagIds: [],
      due: null,
      q: '',
      priority: [],
      dueBefore: '',
      dueAfter: '',
      startBefore: '',
      startAfter: '',
      createdById: null,
      watcherId: null,
      completed: null,
    });

  const handleSave = (name: string) => {
    createSaved.mutate(
      {
        name,
        project_id: projectId,
        criteria: criteriaFromFilters(value) as unknown as Record<string, unknown>,
      },
      {
        onSuccess: () => {
          toast.success(`Saved filter “${name}”`);
          setSaveOpen(false);
        },
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not save the filter.'),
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
          {!isEmptyFilters(value) ? (
            <Button type="button" size="sm" variant="ghost" onClick={clearFilters}>
              Clear filters
            </Button>
          ) : null}
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={isEmptyFilters(value)}
            onClick={() => setSaveOpen(true)}
          >
            <BookmarkPlus size={14} aria-hidden="true" /> Save filters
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
        onApply={(saved) => onChange(filtersFromCriteria(saved.criteria as TaskFilterCriteria))}
      />
      {saveOpen ? (
        <SaveFilterDialog onClose={() => setSaveOpen(false)} onSave={handleSave} />
      ) : null}
    </fieldset>
  );
}
