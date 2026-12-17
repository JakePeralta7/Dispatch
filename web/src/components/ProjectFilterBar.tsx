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
  filtersFromCriteria,
  isEmptyFilters,
  type ProjectTaskFilters,
  type TaskFilterCriteria,
} from '../features/project-filters';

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
}

export function ProjectFilterBar({
  projectId,
  workspaceId,
  statuses,
  members,
  value,
  onChange,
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

  const activeFilterCount =
    Number(value.q.trim() !== '') +
    Number(value.assigneeId !== null) +
    Number(value.statusCategory !== null) +
    value.statusIds.length +
    value.tagIds.length +
    Number(value.due !== null);
  const clearFilters = () =>
    onChange({
      ...value,
      statusIds: [],
      statusCategory: null,
      assigneeId: null,
      tagIds: [],
      due: null,
      q: '',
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

  const assigneeOptions = [
    { value: '', label: 'Anyone' },
    { value: 'me', label: 'Assigned to me' },
    ...members.map((member) => ({
      value: String(member.user_id),
      label: member.display_name,
    })),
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
                { value: 'todo', label: 'To do' },
                { value: 'in_progress', label: 'In progress' },
                { value: 'done', label: 'Done' },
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
                { value: 'overdue', label: 'Overdue' },
                { value: 'today', label: 'Due today' },
                { value: 'week', label: 'Due this week' },
                { value: 'none', label: 'No due date' },
              ]}
            />
          </div>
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
