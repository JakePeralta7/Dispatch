/** Multi-assignee editor: avatar chips, primary marker and a member picker. */
import { Badge, Combobox, Field, Select } from '@ui';
import type { ProjectMemberRead, TaskDetailRead, TaskPatchPayload } from '../../api/hooks';
import { initialsFor } from '../board/taskBits';

export interface TaskDetailAssigneesProps {
  detail: TaskDetailRead;
  members: readonly ProjectMemberRead[];
  readOnly: boolean;
  patchDetail: (partial: TaskPatchPayload) => void;
}

/**
 * Assignees are edited as a full set through PATCH (assignees[] plus the
 * primary assignee_id), so every change stays version-checked. The primary
 * marker mirrors the legacy assignee_id field the API keeps for clients that
 * have not moved to the set yet.
 */
export function TaskDetailAssignees({
  detail,
  members,
  readOnly,
  patchDetail,
}: TaskDetailAssigneesProps) {
  const assignees = detail.assignees;
  const ids = assignees.map((entry) => entry.user.id);
  const primaryId = detail.assignee_id;
  const options = members
    .filter((member) => !ids.includes(member.user_id))
    .map((member) => ({
      value: String(member.user_id),
      label: member.display_name,
      description: '@' + member.username,
    }));

  const commit = (nextIds: number[], nextPrimary: number | null) => {
    patchDetail({
      assignees: nextIds,
      assignee_id: nextIds.length === 0 ? null : nextPrimary,
    });
  };

  const add = (values: string[]) => {
    const next = [...ids];
    for (const raw of values) {
      const id = Number.parseInt(raw, 10);
      if (Number.isFinite(id) && !next.includes(id)) next.push(id);
    }
    if (next.length === ids.length) return;
    commit(next, primaryId ?? next[0] ?? null);
  };

  const remove = (userId: number) => {
    const next = ids.filter((id) => id !== userId);
    commit(next, primaryId === userId ? (next[0] ?? null) : primaryId);
  };

  const makePrimary = (userId: number) => patchDetail({ assignee_id: userId });

  return (
    <fieldset className="space-y-2">
      <legend className="block text-sm font-medium text-fg-muted">Assignees</legend>
      {assignees.length === 0 ? (
        <p className="text-small text-fg-muted">Unassigned</p>
      ) : (
        <ul aria-label="Assigned people" className="flex flex-wrap gap-2">
          {assignees.map((entry) => (
            <li
              key={entry.user.id}
              className="inline-flex items-center gap-1.5 rounded-full border border-border bg-bg-surface py-1 pe-1 ps-2"
            >
              <span
                aria-hidden="true"
                className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-bg-muted text-caption font-semibold text-fg"
              >
                {initialsFor(entry.user.display_name)}
              </span>
              <span className="text-small text-fg">{entry.user.display_name}</span>
              {entry.is_primary ? (
                <Badge variant="info">Primary</Badge>
              ) : (
                <button
                  type="button"
                  disabled={readOnly}
                  aria-label={`Make ${entry.user.display_name} the primary assignee`}
                  onClick={() => makePrimary(entry.user.id)}
                  className="focus-ring rounded-full px-1 text-caption text-fg-muted hover:text-fg disabled:opacity-50"
                >
                  Make primary
                </button>
              )}
              <button
                type="button"
                disabled={readOnly}
                aria-label={`Remove ${entry.user.display_name}`}
                onClick={() => remove(entry.user.id)}
                className="focus-ring inline-flex h-6 w-6 items-center justify-center rounded-full text-fg-muted hover:bg-bg-muted hover:text-fg disabled:opacity-50"
              >
                <span aria-hidden="true">&times;</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <Combobox
        multiple
        aria-label="Add assignees"
        placeholder={options.length === 0 ? 'Everyone is assigned' : 'Add assignees'}
        disabled={readOnly || options.length === 0}
        value={[]}
        options={options}
        onChange={add}
      />
      {assignees.length > 1 ? (
        <Field id="task-detail-primary-assignee" label="Primary assignee">
          <Select
            aria-label="Primary assignee"
            value={primaryId === null ? '' : String(primaryId)}
            disabled={readOnly}
            onChange={(event) => {
              const id = Number.parseInt(event.target.value, 10);
              if (Number.isFinite(id)) makePrimary(id);
            }}
          >
            {assignees.map((entry) => (
              <option key={entry.user.id} value={entry.user.id}>
                {entry.user.display_name}
              </option>
            ))}
          </Select>
        </Field>
      ) : null}
    </fieldset>
  );
}
