import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  type CustomFieldRead,
  createQueryClient,
  type StatusSummary,
  type TaskDetailRead,
  type TaskPatchPayload,
} from '../../api/hooks';
import { installFetchStub, setCsrfCookie } from '../../test/fetchStub';
import { TaskDetailCustomFields } from './TaskDetailCustomFields';

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

const TODO: StatusSummary = {
  id: 10,
  name: 'Todo',
  color: null,
  position_key: 'a',
  category: 'todo',
  wip_limit: null,
  is_default: true,
};

const TEXT_FIELD: CustomFieldRead = {
  id: 5,
  workspace_id: 1,
  name: 'Notes',
  field_type: 'text',
  description: 'Free-form notes',
  options: [],
  is_archived: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const SELECT_FIELD: CustomFieldRead = {
  ...TEXT_FIELD,
  id: 6,
  name: 'Environment',
  field_type: 'single_select',
  description: null,
  options: [
    { id: 'prod', label: 'Production', color: null },
    { id: 'dev', label: 'Dev', color: null },
  ],
};

const DETAIL: TaskDetailRead = {
  id: 42,
  key: 'DSP-42',
  task_number: 42,
  project_id: 1,
  workspace_id: 1,
  board_id: 7,
  parent_task_id: null,
  approval_state: 'not_required',
  approval_pending: false,
  approval_approver_ids: [],
  my_approval_decision: null,
  approval: {
    task_id: 42,
    state: 'not_required',
    policy: null,
    round: 0,
    requested_by: null,
    requested_at: null,
    decided_by: null,
    decided_at: null,
    decision_note: null,
    approvers: [],
    my_decision: null,
    can_decide: false,
    can_cancel: false,
    version: 3,
    history: [],
  },
  title: 'Task',
  description_json: null,
  description_text: '',
  priority: 'none',
  status: TODO,
  status_id: TODO.id,
  assignee: null,
  assignee_id: null,
  assignees: [],
  creator_id: 1,
  due_date: null,
  start_date: null,
  estimate: null,
  reminder_lead_minutes: null,
  completed_at: null,
  position_key: 'p1',
  version: 3,
  custom_fields: null,
  custom_field_values: [{ field_id: 6, value: 'prod' }],
  is_milestone: false,
  is_blocked: false,
  blocked_by_count: 0,
  blocks_count: 0,
  subtask_total: 0,
  subtask_done: 0,
  subtasks: [],
  attachment_count: 0,
  time_tracked_seconds: 0,
  tag_ids: [],
  tags: [],
  watcher_ids: [],
  watchers: [],
  relations: [],
  watching: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function stubProjectFields(fields: CustomFieldRead[]) {
  installFetchStub({
    '/custom-fields': () => ({
      body: {
        items: fields.map((field) => ({
          project_id: 1,
          field,
          is_required: field.id === SELECT_FIELD.id,
          default_value: null,
          position_key: 'a',
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
        })),
      },
    }),
  });
}

function renderFields(patchDetail: (payload: TaskPatchPayload) => void) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <TaskDetailCustomFields detail={DETAIL} readOnly={false} patchDetail={patchDetail} />
    </QueryClientProvider>,
  );
}

describe('TaskDetailCustomFields', () => {
  beforeEach(() => setCsrfCookie(null));
  afterEach(() => vi.unstubAllGlobals());

  it('renders each enabled field and patches text on blur', async () => {
    stubProjectFields([TEXT_FIELD, SELECT_FIELD]);
    const patchDetail = vi.fn();
    renderFields(patchDetail);

    const input = await screen.findByLabelText('Notes');
    expect(screen.getByText('Free-form notes')).toBeInTheDocument();
    expect(screen.getByLabelText('Environment *')).toHaveValue('prod');

    fireEvent.change(input, { target: { value: 'hello' } });
    fireEvent.blur(input);
    expect(patchDetail).toHaveBeenCalledWith({
      custom_field_values: [{ field_id: TEXT_FIELD.id, value: 'hello' }],
    });
  });

  it('blocks clearing a required field but patches optional selects', async () => {
    stubProjectFields([SELECT_FIELD]);
    const patchDetail = vi.fn();
    renderFields(patchDetail);

    const select = await screen.findByLabelText('Environment *');
    fireEvent.change(select, { target: { value: '' } });
    expect(patchDetail).not.toHaveBeenCalled();

    fireEvent.change(select, { target: { value: 'dev' } });
    await waitFor(() =>
      expect(patchDetail).toHaveBeenCalledWith({
        custom_field_values: [{ field_id: SELECT_FIELD.id, value: 'dev' }],
      }),
    );
  });
});
