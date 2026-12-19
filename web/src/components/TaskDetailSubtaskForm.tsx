/**
 * New-subtask form: the only React Hook Form + Zod consumer in Dispatch
 * (Wave 4 bridge pilot, T54). TaskDetail lazy-loads this module behind a
 * static shell fallback (see TaskDetailSubtaskFormShell there), following
 * the T43 RichTextEditor lazy seam in the same component, so
 * react-hook-form/zod stay out of the entry chunk for one small form.
 *
 * Wiring is identical to the pre-pilot manual form: submits through
 * useCreateTask with {title, parent_task_id}, resets the title and
 * invalidates every task detail on success, and toasts on failure —
 * except 422 field errors, which the bridge mapper lands on the title
 * field with first-error focus instead of the generic toast message.
 */

import { useQueryClient } from '@tanstack/react-query';
import { Button, Input } from '@ui';
import { applyServerFieldErrors, RhfField, zodResolver } from '@ui/forms';
import { Plus } from 'lucide-react';
import { useForm } from 'react-hook-form';
import { toast } from 'sonner';
import { z } from 'zod';
import { ApiError } from '../api/client';
import { errorMessage } from '../api/errors';
import { taskDetailPrefixQueryKey, useCreateTask } from '../api/hooks';

/**
 * Mirrors the server's Title500 (strip_whitespace, min 1, max 500 —
 * app/schemas/common.py). The min message is new validation copy: the
 * manual form silently kept submit disabled on an empty title.
 */
const newSubtaskSchema = z.object({
  title: z
    .string()
    .trim()
    .min(1, 'Enter a subtask title.')
    .max(500, 'Subtask title must be 500 characters or fewer.'),
});
type NewSubtaskValues = z.infer<typeof newSubtaskSchema>;

export interface TaskDetailSubtaskFormProps {
  projectId: number;
  parentTaskId: number;
}

export default function TaskDetailSubtaskForm({
  projectId,
  parentTaskId,
}: TaskDetailSubtaskFormProps) {
  const queryClient = useQueryClient();
  const createTask = useCreateTask(projectId);
  const form = useForm<NewSubtaskValues>({
    resolver: zodResolver(newSubtaskSchema),
    defaultValues: { title: '' },
    mode: 'onChange',
  });
  const title = form.watch('title');

  const handleSubmit = form.handleSubmit((values) => {
    createTask.mutate(
      { title: values.title, parent_task_id: parentTaskId },
      {
        onSuccess: () => {
          form.reset();
          void queryClient.invalidateQueries({ queryKey: taskDetailPrefixQueryKey });
        },
        onError: (error) => {
          // 422 field errors land on the field (first-error focus via the
          // bridge mapper); errors without usable fields keep the prior
          // toast behaviour byte-for-byte.
          if (error instanceof ApiError && Object.keys(error.fields).length > 0) {
            if (applyServerFieldErrors(form, error.fields, { order: ['title'] }) !== null) {
              return;
            }
          }
          toast.error(errorMessage(error, 'Could not add the subtask.'));
        },
      },
    );
  });

  return (
    <form onSubmit={handleSubmit} className="flex items-center gap-2">
      <RhfField
        name="title"
        control={form.control}
        id="task-detail-new-subtask-title"
        className="min-w-0 flex-1"
      >
        {(field) => (
          <Input
            ref={field.ref}
            id={field.id}
            name={field.name}
            aria-label="New subtask title"
            placeholder="New subtask title"
            value={field.value}
            onChange={field.onChange}
            onBlur={field.onBlur}
            aria-invalid={field.invalid || undefined}
            aria-describedby={field.describedBy}
          />
        )}
      </RhfField>
      <Button type="submit" size="sm" disabled={!title.trim()} loading={createTask.isPending}>
        <Plus size={16} aria-hidden="true" />
        Add subtask
      </Button>
    </form>
  );
}
