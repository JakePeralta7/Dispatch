/** Description editor with its explicit save + dirty indicator. */
import { Button } from '@ui';
import type { TaskDetailRead } from '../../api/hooks';
import { RichTextEditor } from '../RichTextEditor';
import { Section } from './Section';
import type { TaskDrafts } from './useTaskDrafts';

export interface TaskDetailDescriptionProps {
  taskId: number;
  detail: TaskDetailRead;
  readOnly: boolean;
  drafts: TaskDrafts;
  onSave: () => void;
}

export function TaskDetailDescription({
  taskId,
  detail,
  readOnly,
  drafts,
  onSave,
}: TaskDetailDescriptionProps) {
  return (
    <Section title="Description">
      <RichTextEditor
        key={'description-' + String(taskId) + '-' + String(drafts.editorNonce)}
        initialJson={detail.description_json}
        editable={!readOnly}
        ariaLabel="Description"
        placeholder="Add a description..."
        onChange={(json) => drafts.setDescriptionDraft(json)}
      />
      {readOnly ? null : (
        <div className="flex items-center gap-3">
          <Button
            type="button"
            size="sm"
            disabled={!drafts.descriptionDirty}
            loading={drafts.descriptionSaving}
            onClick={onSave}
          >
            Save description
          </Button>
          {drafts.descriptionDirty ? (
            <span className="text-small text-fg-muted" role="status">
              Unsaved changes
            </span>
          ) : null}
        </div>
      )}
    </Section>
  );
}
