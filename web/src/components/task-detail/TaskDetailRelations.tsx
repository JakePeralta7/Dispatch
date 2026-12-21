/** Relation list plus add-by-task-key form. */
import { Alert, Badge, Button, Field, Input, Select } from '@ui';
import { Plus, X } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { toast } from 'sonner';
import { ApiError } from '../../api/client';
import {
  fetchTaskByKey,
  type TaskDetailRead,
  type TaskKeyRead,
  useCreateTaskRelation,
  useDeleteTaskRelation,
} from '../../api/hooks';
import { Section } from './Section';

export interface TaskDetailRelationsProps {
  projectId: number;
  detail: TaskDetailRead;
  readOnly: boolean;
  onOpenTask: (taskId: number) => void;
}

export function TaskDetailRelations({
  projectId,
  detail,
  readOnly,
  onOpenTask,
}: TaskDetailRelationsProps) {
  const createRelation = useCreateTaskRelation(projectId);
  const deleteRelation = useDeleteTaskRelation(projectId);
  const [relationKey, setRelationKey] = useState('');
  const [relationKind, setRelationKind] = useState<'blocks' | 'blocked_by' | 'related'>('blocks');
  const [relationError, setRelationError] = useState<string | null>(null);
  const [relationResolving, setRelationResolving] = useState(false);

  const handleAddRelation = async (event: FormEvent) => {
    event.preventDefault();
    const key = relationKey.trim();
    if (key === '') {
      setRelationError('Enter the key of a task in this project, for example DSP-5.');
      return;
    }
    setRelationError(null);
    setRelationResolving(true);
    let target: TaskKeyRead;
    try {
      // Server-side by-key resolution: subtasks and tasks beyond any
      // fetched list resolve too, and the 404 copy is honest everywhere.
      target = await fetchTaskByKey(projectId, key);
    } catch (error) {
      setRelationResolving(false);
      if (error instanceof ApiError) {
        setRelationError(error.message);
      } else {
        toast.error(error instanceof Error ? error.message : 'Could not look up that task.');
      }
      return;
    }
    setRelationResolving(false);
    if (target.id === detail.id) {
      setRelationError('A task cannot relate to itself.');
      return;
    }
    // "Blocked by" is the inverse of a blocks row: the target is the
    // blocker, so the relation is created from the other task's endpoint.
    createRelation.mutate(
      relationKind === 'blocked_by'
        ? {
            taskId: target.id,
            payload: { related_task_id: detail.id, relation: 'blocks' as const },
          }
        : {
            taskId: detail.id,
            payload: {
              related_task_id: target.id,
              relation: relationKind === 'related' ? ('related' as const) : ('blocks' as const),
            },
          },
      {
        onSuccess: () => setRelationKey(''),
        onError: (error) => {
          if (error instanceof ApiError && error.status === 409) {
            setRelationError(error.message);
          } else {
            toast.error(error instanceof Error ? error.message : 'Could not add the relation.');
          }
        },
      },
    );
  };

  const handleDeleteRelation = (relationId: number) => {
    deleteRelation.mutate(
      { taskId: detail.id, relationId },
      {
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not remove the relation.'),
      },
    );
  };

  return (
    <Section title="Relations">
      {detail.is_blocked ? (
        <Alert variant="warning" role="status">
          This task is blocked: at least one blocking dependency is unfinished. Finish the blocking
          tasks or remove the relation to start it.
        </Alert>
      ) : null}
      {detail.relations.length === 0 ? (
        <p className="text-small text-fg-muted">No relations yet.</p>
      ) : (
        <ul className="space-y-1.5">
          {detail.relations.map((relation) => (
            <li key={relation.id} className="flex items-center gap-2">
              <Badge variant="neutral">
                {relation.direction === 'blocks'
                  ? 'Blocks'
                  : relation.direction === 'blocked_by'
                    ? 'Blocked by'
                    : 'Related'}
              </Badge>
              <button
                type="button"
                className="text-left text-small font-medium text-fg hover:underline"
                aria-label={'Open related task ' + relation.other_key}
                onClick={() => onOpenTask(relation.other_task_id)}
              >
                {relation.other_key} - {relation.other_title}
              </button>
              {readOnly ? null : (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={'Remove relation with ' + relation.other_key}
                  disabled={deleteRelation.isPending}
                  onClick={() => handleDeleteRelation(relation.id)}
                >
                  <X size={16} aria-hidden="true" />
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {readOnly ? null : (
        <form
          onSubmit={(event) => {
            void handleAddRelation(event);
          }}
          className="space-y-2"
        >
          <div className="grid grid-cols-2 gap-3">
            <Field id="task-relation-key" label="Task key">
              <Input
                aria-label="Related task key"
                placeholder="DSP-5"
                value={relationKey}
                onChange={(event) => {
                  setRelationKey(event.target.value);
                  setRelationError(null);
                }}
              />
            </Field>
            <Field id="task-relation-kind" label="Relation">
              <Select
                aria-label="Relation type"
                value={relationKind}
                onChange={(event) => {
                  const next = event.target.value;
                  setRelationKind(
                    next === 'related'
                      ? 'related'
                      : next === 'blocked_by'
                        ? 'blocked_by'
                        : 'blocks',
                  );
                }}
              >
                <option value="blocks">This task blocks</option>
                <option value="blocked_by">This task is blocked by</option>
                <option value="related">Related to</option>
              </Select>
            </Field>
          </div>
          {relationError !== null ? (
            <p className="text-small text-danger-700" role="alert">
              {relationError}
            </p>
          ) : null}
          <Button
            type="submit"
            size="sm"
            variant="secondary"
            disabled={!relationKey.trim()}
            loading={relationResolving || createRelation.isPending}
          >
            <Plus size={16} aria-hidden="true" />
            Add relation
          </Button>
        </form>
      )}
    </Section>
  );
}
