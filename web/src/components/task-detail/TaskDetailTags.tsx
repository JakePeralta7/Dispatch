/** Tag picker plus create-on-type for a workspace tag. */
import { Button, Input, MultiSelect } from '@ui';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import { ApiError } from '../../api/client';
import {
  type TaskDetailRead,
  useAttachTaskTag,
  useCreateTag,
  useDetachTaskTag,
  useWorkspaceTags,
} from '../../api/hooks';

export interface TaskDetailTagsProps {
  projectId: number;
  detail: TaskDetailRead;
  readOnly: boolean;
}

export function TaskDetailTags({ projectId, detail, readOnly }: TaskDetailTagsProps) {
  const tagsQuery = useWorkspaceTags(detail.workspace_id);
  const createTag = useCreateTag(detail.workspace_id);
  const attachTag = useAttachTaskTag(projectId);
  const detachTag = useDetachTaskTag(projectId);
  const [newTagName, setNewTagName] = useState('');

  const handleTagsChange = (next: string[]) => {
    const selected = detail.tags.map((tag) => String(tag.id));
    for (const tagId of next.filter((id) => !selected.includes(id))) {
      attachTag.mutate(
        { taskId: detail.id, tagId: Number(tagId) },
        {
          onError: (error) =>
            toast.error(error instanceof Error ? error.message : 'Could not add the tag.'),
        },
      );
    }
    for (const tagId of selected.filter((id) => !next.includes(id))) {
      detachTag.mutate(
        { taskId: detail.id, tagId: Number(tagId) },
        {
          onError: (error) =>
            toast.error(error instanceof Error ? error.message : 'Could not remove the tag.'),
        },
      );
    }
  };

  const handleAddTag = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = newTagName.trim();
    if (trimmed === '') return;
    createTag.mutate(
      { name: trimmed },
      {
        onSuccess: (tag) => {
          attachTag.mutate({ taskId: detail.id, tagId: tag.id });
          setNewTagName('');
        },
        onError: (error) => {
          // tag_exists: attach the existing workspace tag with this name.
          if (error instanceof ApiError && error.code === 'tag_exists') {
            const existing = (tagsQuery.data?.items ?? []).find((tag) => tag.name === trimmed);
            if (existing !== undefined) {
              attachTag.mutate({ taskId: detail.id, tagId: existing.id });
              setNewTagName('');
              return;
            }
          }
          toast.error(error instanceof Error ? error.message : 'Could not create the tag.');
        },
      },
    );
  };

  return (
    <div className="space-y-2">
      <span className="block text-sm font-medium text-fg-muted">Tags</span>
      <MultiSelect
        aria-label="Tags"
        placeholder="Select tags..."
        disabled={readOnly}
        multiple={true}
        value={detail.tags.map((tag) => String(tag.id))}
        options={[
          ...(tagsQuery.data?.items ?? []),
          ...detail.tags.filter(
            (tag) => !(tagsQuery.data?.items ?? []).some((known) => known.id === tag.id),
          ),
        ].map((tag) => ({
          value: String(tag.id),
          label: tag.name,
        }))}
        onChange={handleTagsChange}
      />
      {readOnly ? null : (
        <form onSubmit={handleAddTag} className="flex items-center gap-2">
          <Input
            aria-label="New tag name"
            placeholder="New tag name"
            value={newTagName}
            onChange={(event) => setNewTagName(event.target.value)}
          />
          <Button
            type="submit"
            size="sm"
            variant="secondary"
            disabled={!newTagName.trim()}
            loading={createTag.isPending}
          >
            Add tag
          </Button>
        </form>
      )}
    </div>
  );
}
