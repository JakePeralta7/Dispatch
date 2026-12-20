/**
 * Bulk action bar for a project task selection: status, assignee,
 * priority, due date, tags, move and delete, each applied through the
 * parent's bulk runner (which owns the mutation, toasts and undo).
 * Dialogs collect the values that need more than a menu item.
 */
import {
  Button,
  Combobox,
  ConfirmDialog,
  Dialog,
  Input,
  Menu,
  MenuContent,
  MenuItem,
  MenuLabel,
  MenuTrigger,
} from '@ui';
import { CalendarDays, ChevronDown, Tags, Trash2, UserRound, X } from 'lucide-react';
import { useState } from 'react';
import type {
  BulkTaskUpdateFieldsPayload,
  ProjectMemberRead,
  StatusSummary,
  TagRead,
} from '../../api/hooks';
import { TASK_PRIORITIES, TASK_PRIORITY_LABELS } from '../../features/task-vocabulary';

export interface BulkActionBarProps {
  selectedCount: number;
  statuses: readonly StatusSummary[];
  members: readonly ProjectMemberRead[];
  tags: readonly TagRead[];
  busy: boolean;
  onUpdate: (fields: BulkTaskUpdateFieldsPayload) => void;
  onMove: (statusId: number) => void;
  onDelete: () => void;
  onClear: () => void;
}

function isoOffset(days: number): string {
  const now = new Date();
  const date = new Date(now.getFullYear(), now.getMonth(), now.getDate() + days);
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return date.getFullYear() + '-' + month + '-' + day;
}

export function BulkActionBar({
  selectedCount,
  statuses,
  members,
  tags,
  busy,
  onUpdate,
  onMove,
  onDelete,
  onClear,
}: BulkActionBarProps) {
  const [dueOpen, setDueOpen] = useState(false);
  const [dueDate, setDueDate] = useState('');
  const [tagMode, setTagMode] = useState<'add' | 'remove' | null>(null);
  const [tagIds, setTagIds] = useState<string[]>([]);
  const [deleteOpen, setDeleteOpen] = useState(false);

  if (selectedCount === 0) return null;
  const overLimit = selectedCount > 100;
  const actionsDisabled = busy || overLimit;

  const tagOptions = tags.map((tag) => ({ value: String(tag.id), label: tag.name }));

  const applyTags = () => {
    if (tagIds.length === 0) return;
    const ids = tagIds.map((value) => Number(value)).filter((id) => Number.isFinite(id));
    onUpdate(tagMode === 'add' ? { add_tag_ids: ids } : { remove_tag_ids: ids });
    setTagMode(null);
    setTagIds([]);
  };

  return (
    <section
      aria-label="Bulk actions"
      className="sticky bottom-4 z-sticky flex flex-wrap items-center gap-2 rounded-md border border-border bg-bg-surface p-2 shadow-overlay"
    >
      <span className="px-2 text-sm font-medium text-fg" aria-live="polite">
        {selectedCount} selected
      </span>
      {overLimit ? (
        <span className="text-caption font-medium text-danger-700" role="status">
          Select at most 100 tasks per action.
        </span>
      ) : null}

      <Menu>
        <MenuTrigger asChild>
          <Button type="button" size="sm" variant="secondary" disabled={actionsDisabled}>
            Status
            <ChevronDown size={14} aria-hidden="true" />
          </Button>
        </MenuTrigger>
        <MenuContent align="start">
          <MenuLabel>Set status</MenuLabel>
          {statuses.map((status) => (
            <MenuItem key={status.id} onSelect={() => onUpdate({ status_id: status.id })}>
              {status.name}
            </MenuItem>
          ))}
        </MenuContent>
      </Menu>

      <Menu>
        <MenuTrigger asChild>
          <Button type="button" size="sm" variant="secondary" disabled={actionsDisabled}>
            <UserRound size={14} aria-hidden="true" />
            Assignee
            <ChevronDown size={14} aria-hidden="true" />
          </Button>
        </MenuTrigger>
        <MenuContent align="start">
          <MenuLabel>Set assignee</MenuLabel>
          <MenuItem onSelect={() => onUpdate({ assignee_id: null })}>Unassigned</MenuItem>
          {members.map((member) => (
            <MenuItem
              key={member.user_id}
              onSelect={() => onUpdate({ assignee_id: member.user_id })}
            >
              {member.display_name}
            </MenuItem>
          ))}
        </MenuContent>
      </Menu>

      <Menu>
        <MenuTrigger asChild>
          <Button type="button" size="sm" variant="secondary" disabled={actionsDisabled}>
            Priority
            <ChevronDown size={14} aria-hidden="true" />
          </Button>
        </MenuTrigger>
        <MenuContent align="start">
          <MenuLabel>Set priority</MenuLabel>
          {TASK_PRIORITIES.map((priority) => (
            <MenuItem key={priority} onSelect={() => onUpdate({ priority })}>
              {TASK_PRIORITY_LABELS[priority]}
            </MenuItem>
          ))}
        </MenuContent>
      </Menu>

      <Menu>
        <MenuTrigger asChild>
          <Button type="button" size="sm" variant="secondary" disabled={actionsDisabled}>
            <CalendarDays size={14} aria-hidden="true" />
            Due
            <ChevronDown size={14} aria-hidden="true" />
          </Button>
        </MenuTrigger>
        <MenuContent align="start">
          <MenuLabel>Set due date</MenuLabel>
          <MenuItem onSelect={() => onUpdate({ due_date: isoOffset(0) })}>Today</MenuItem>
          <MenuItem onSelect={() => onUpdate({ due_date: isoOffset(1) })}>Tomorrow</MenuItem>
          <MenuItem onSelect={() => onUpdate({ due_date: isoOffset(7) })}>Next week</MenuItem>
          <MenuItem onSelect={() => onUpdate({ due_date: null })}>Clear due date</MenuItem>
          <MenuItem
            onSelect={() => {
              setDueDate('');
              setDueOpen(true);
            }}
          >
            Pick a date…
          </MenuItem>
        </MenuContent>
      </Menu>

      <Menu>
        <MenuTrigger asChild>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            disabled={actionsDisabled || tags.length === 0}
          >
            <Tags size={14} aria-hidden="true" />
            Tags
            <ChevronDown size={14} aria-hidden="true" />
          </Button>
        </MenuTrigger>
        <MenuContent align="start">
          <MenuLabel>Tags</MenuLabel>
          <MenuItem
            onSelect={() => {
              setTagIds([]);
              setTagMode('add');
            }}
          >
            Add tags…
          </MenuItem>
          <MenuItem
            onSelect={() => {
              setTagIds([]);
              setTagMode('remove');
            }}
          >
            Remove tags…
          </MenuItem>
        </MenuContent>
      </Menu>

      <Menu>
        <MenuTrigger asChild>
          <Button type="button" size="sm" variant="secondary" disabled={actionsDisabled}>
            Move
            <ChevronDown size={14} aria-hidden="true" />
          </Button>
        </MenuTrigger>
        <MenuContent align="start">
          <MenuLabel>Move to status</MenuLabel>
          {statuses.map((status) => (
            <MenuItem key={status.id} onSelect={() => onMove(status.id)}>
              {status.name}
            </MenuItem>
          ))}
        </MenuContent>
      </Menu>

      <div className="ms-auto flex items-center gap-2">
        <Button
          type="button"
          size="sm"
          variant="danger"
          disabled={actionsDisabled}
          onClick={() => setDeleteOpen(true)}
        >
          <Trash2 size={14} aria-hidden="true" />
          Delete
        </Button>
        <Button
          type="button"
          size="sm"
          variant="ghost"
          onClick={onClear}
          aria-label="Clear selection"
        >
          <X size={14} aria-hidden="true" />
          Clear
        </Button>
      </div>

      <Dialog
        open={dueOpen}
        onOpenChange={setDueOpen}
        title="Set due date"
        description="Applies to every selected task."
        footer={
          <>
            <Button type="button" variant="secondary" onClick={() => setDueOpen(false)}>
              Cancel
            </Button>
            <Button
              type="button"
              disabled={dueDate === ''}
              onClick={() => {
                onUpdate({ due_date: dueDate });
                setDueOpen(false);
              }}
            >
              Set due date
            </Button>
          </>
        }
      >
        <Input
          aria-label="Due date"
          type="date"
          value={dueDate}
          onChange={(event) => setDueDate(event.target.value)}
        />
      </Dialog>

      <Dialog
        open={tagMode !== null}
        onOpenChange={(open) => {
          if (!open) setTagMode(null);
        }}
        title={tagMode === 'add' ? 'Add tags' : 'Remove tags'}
        description="Applies to every selected task."
        footer={
          <>
            <Button type="button" variant="secondary" onClick={() => setTagMode(null)}>
              Cancel
            </Button>
            <Button type="button" disabled={tagIds.length === 0} onClick={applyTags}>
              {tagMode === 'add' ? 'Add tags' : 'Remove tags'}
            </Button>
          </>
        }
      >
        <Combobox
          multiple
          aria-label="Tags"
          options={tagOptions}
          value={tagIds}
          onChange={setTagIds}
          placeholder="Choose tags…"
        />
      </Dialog>

      <ConfirmDialog
        open={deleteOpen}
        title="Delete selected tasks?"
        description="The tasks are soft-deleted and can be restored with Undo or the restore API."
        confirmLabel="Delete tasks"
        variant="danger"
        loading={busy}
        onConfirm={() => {
          setDeleteOpen(false);
          onDelete();
        }}
        onOpenChange={setDeleteOpen}
      />
    </section>
  );
}
