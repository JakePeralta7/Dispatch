import { Alert, Button, CheckboxField, Dialog, Field, FormField, Input, SelectField } from '@ui';
import { type FormEvent, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../../api/errors';
import {
  type ProjectTemplateRead,
  useInstantiateProjectTemplate,
  useWorkspaceMembers,
} from '../../api/hooks';
import { ASSIGNEE_POLICY_OPTIONS, newIdempotencyKey } from '../../features/templates';

export interface InstantiateProjectTemplateDialogProps {
  workspaceId: number;
  template: ProjectTemplateRead;
  onClose: () => void;
}

function todayIso(): string {
  const now = new Date();
  const month = String(now.getMonth() + 1).padStart(2, '0');
  const day = String(now.getDate()).padStart(2, '0');
  return `${now.getFullYear()}-${month}-${day}`;
}

/**
 * Instantiate dialog: project name, start date (relative dates shift from
 * it), owner, weekend skipping and the assignee policy. The idempotency key
 * is minted once per dialog so a retry after a network error replays the
 * first result instead of creating a second project.
 */
export function InstantiateProjectTemplateDialog({
  workspaceId,
  template,
  onClose,
}: InstantiateProjectTemplateDialogProps) {
  const navigate = useNavigate();
  const instantiate = useInstantiateProjectTemplate(workspaceId);
  const members = useWorkspaceMembers(workspaceId);
  const idempotencyKey = useRef(newIdempotencyKey());
  const [name, setName] = useState(template.name);
  const [startDate, setStartDate] = useState(todayIso());
  const [ownerId, setOwnerId] = useState('');
  const [skipWeekends, setSkipWeekends] = useState(false);
  const [assigneePolicy, setAssigneePolicy] = useState<string>('drop');
  const [serverError, setServerError] = useState<string | null>(null);

  const memberOptions = (members.data?.items ?? []).map((member) => ({
    value: String(member.user_id),
    label: member.display_name,
  }));

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (!name.trim()) return;
    setServerError(null);
    const parsedOwner = Number.parseInt(ownerId, 10);
    instantiate.mutate(
      {
        templateId: template.id,
        idempotencyKey: idempotencyKey.current,
        payload: {
          name: name.trim(),
          ...(startDate ? { start_date: startDate } : {}),
          ...(Number.isFinite(parsedOwner) ? { owner_id: parsedOwner } : {}),
          skip_weekends: skipWeekends,
          assignee_policy: assigneePolicy as 'drop' | 'owner' | 'caller' | 'preserve',
        },
      },
      {
        onSuccess: (result) => {
          toast.success(`Created ${result.project.name}`);
          onClose();
          navigate(`/projects/${result.project.id}`);
        },
        onError: (error) =>
          setServerError(errorMessage(error, 'Could not create the project from template.')),
      },
    );
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !instantiate.isPending) onClose();
      }}
      title="New project from template"
      description={`Create a project from ${template.name}.`}
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        {serverError !== null ? (
          <Alert variant="error" role="alert">
            {serverError}
          </Alert>
        ) : null}
        <FormField
          id="instantiate-project-name"
          label="Project name"
          value={name}
          onChange={(value) => {
            setName(value);
            setServerError(null);
          }}
          required
        />
        <Field id="instantiate-project-start" label="Start date">
          <Input
            id="instantiate-project-start"
            type="date"
            value={startDate}
            onChange={(event) => setStartDate(event.target.value)}
            aria-describedby="instantiate-project-start-hint"
          />
          <p id="instantiate-project-start-hint" className="text-caption text-fg-faint">
            Template dates shift relative to this date.
          </p>
        </Field>
        <SelectField
          id="instantiate-project-owner"
          label="Owner (optional)"
          value={ownerId}
          onChange={setOwnerId}
          options={[{ value: '', label: 'Me' }, ...memberOptions]}
        />
        <CheckboxField
          id="instantiate-project-weekends"
          label="Skip weekends when shifting dates"
          checked={skipWeekends}
          onChange={setSkipWeekends}
        />
        <SelectField
          id="instantiate-project-assignees"
          label="Assignees"
          value={assigneePolicy}
          onChange={setAssigneePolicy}
          options={ASSIGNEE_POLICY_OPTIONS}
        />
        <div className="flex justify-end gap-2 pt-2">
          <Button
            type="button"
            variant="secondary"
            onClick={onClose}
            disabled={instantiate.isPending}
          >
            Cancel
          </Button>
          <Button type="submit" disabled={!name.trim()} loading={instantiate.isPending}>
            Create project
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
