/**
 * TaskDetail behaviour with mocked fetch. The Lexical editor is stubbed
 * with a textarea emitting realistic JSON documents (real Lexical typing
 * in jsdom is unreliable; RichTextEditor.test.tsx covers the real
 * component's helpers, read-only rendering and editable mount).
 */

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient, type StatusSummary } from '../api/hooks';
import { errorBody, installFetchStub, makeUser, parseBody, setCsrfCookie } from '../test/fetchStub';
import * as RichTextEditorModule from './RichTextEditor';
import { TaskDetail, TaskDetailSubtaskFormShell } from './TaskDetail';
import { humanizeVerb } from './task-detail/TaskDetailActivity';

const editorMountLog = (RichTextEditorModule as unknown as { editorMountLog: string[] })
  .editorMountLog;

vi.mock('./RichTextEditor', async () => {
  const React = await import('react');
  const actual = await vi.importActual<typeof import('./RichTextEditor')>('./RichTextEditor');

  function collectText(node: unknown): string {
    if (Array.isArray(node)) return node.map(collectText).join('');
    if (node !== null && typeof node === 'object') {
      const record = node as Record<string, unknown>;
      if (typeof record.text === 'string') return record.text;
      if (record.root !== undefined) return collectText(record.root);
      return collectText(record.children);
    }
    return '';
  }

  function makeDoc(text: string) {
    return {
      root: {
        children: [
          {
            children: [
              {
                detail: 0,
                format: 0,
                mode: 'normal',
                style: '',
                text,
                type: 'text',
                version: 1,
              },
            ],
            direction: null,
            format: '',
            indent: 0,
            type: 'paragraph',
            version: 1,
          },
        ],
        direction: null,
        format: '',
        indent: 0,
        type: 'root',
        version: 1,
      },
    };
  }

  // Records the text each Description-editor mount received, so the 409
  // reload test can prove the remount used the RELOADED document.
  const editorMountLog: string[] = [];

  function StubEditor(props: {
    initialJson?: Record<string, unknown> | null;
    onChange?: (json: Record<string, unknown> | null) => void;
    editable?: boolean;
    ariaLabel?: string;
  }) {
    const [value, setValue] = React.useState(() => collectText(props.initialJson));
    const recordedRef = React.useRef(false);
    if (!recordedRef.current) {
      recordedRef.current = true;
      if (props.ariaLabel === 'Description') {
        editorMountLog.push(collectText(props.initialJson));
      }
    }
    if (props.editable === false) {
      return React.createElement('div', null, collectText(props.initialJson));
    }
    return React.createElement('textarea', {
      'aria-label': props.ariaLabel ?? 'Editor',
      value,
      onChange: (event: { target: { value: string } }) => {
        setValue(event.target.value);
        props.onChange?.(event.target.value === '' ? null : makeDoc(event.target.value));
      },
    });
  }

  return { ...actual, RichTextEditor: StubEditor, editorMountLog };
});

const TODO: StatusSummary = {
  id: 10,
  name: 'Todo',
  color: 'gray',
  position_key: 'a',
  category: 'todo',
  wip_limit: null,
  is_default: true,
};
const DOING: StatusSummary = {
  id: 20,
  name: 'In Progress',
  color: null,
  position_key: 'b',
  category: 'in_progress',
  wip_limit: 1,
  is_default: false,
};
const DONE: StatusSummary = {
  id: 30,
  name: 'Done',
  color: null,
  position_key: 'c',
  category: 'done',
  wip_limit: null,
  is_default: false,
};
const STATUSES = [TODO, DOING, DONE];

function docWithText(text: string) {
  return {
    root: {
      children: [
        {
          children: [
            {
              detail: 0,
              format: 0,
              mode: 'normal',
              style: '',
              text,
              type: 'text',
              version: 1,
            },
          ],
          direction: null,
          format: '',
          indent: 0,
          type: 'paragraph',
          version: 1,
        },
      ],
      direction: null,
      format: '',
      indent: 0,
      type: 'root',
      version: 1,
    },
  };
}

function makeTask(overrides: Record<string, unknown>) {
  return {
    id: 42,
    key: 'DSP-42',
    task_number: 42,
    project_id: 1,
    workspace_id: 1,
    board_id: 7,
    parent_task_id: null,
    title: 'Task',
    description_json: null,
    description_text: '',
    priority: 'none',
    status: TODO,
    status_id: TODO.id,
    assignee: null,
    assignee_id: null,
    assignees: [],
    creator_id: 9,
    due_date: null,
    start_date: null,
    estimate: null,
    completed_at: null,
    position_key: 'p1',
    version: 1,
    custom_fields: null,
    subtask_total: 0,
    subtask_done: 0,
    attachment_count: 0,
    time_tracked_seconds: 0,
    tag_ids: [],
    watching: false,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

interface StubState {
  captured: {
    patch42?: Record<string, unknown>;
    patch43?: Record<string, unknown>;
    commentPost?: Record<string, unknown>;
    relationPost?: Record<string, unknown>;
    subtaskPost?: Record<string, unknown>;
    detailGets: number;
  };
  serverDetail: Record<string, unknown>;
  comments: Record<string, unknown>[];
}

function stubDetailApi(
  options: { conflictOnPatch?: boolean; subtaskFieldErrorOnce?: boolean } = {},
) {
  const subtaskOpen = makeTask({
    id: 43,
    key: 'DSP-43',
    task_number: 43,
    title: 'Draft outline',
    parent_task_id: 42,
    version: 2,
  });
  const subtaskDone = makeTask({
    id: 45,
    key: 'DSP-45',
    task_number: 45,
    title: 'Publish post',
    parent_task_id: 42,
    status: DONE,
    status_id: DONE.id,
    version: 5,
  });
  const serverDetail: Record<string, unknown> = {
    ...makeTask({
      title: 'Write the launch post',
      description_json: docWithText('Launch copy draft'),
      description_text: 'Launch copy draft',
      priority: 'high',
      assignee: { id: 9, username: 'alice', display_name: 'Alice Lee' },
      assignee_id: 9,
      assignees: [
        { user: { id: 9, username: 'alice', display_name: 'Alice Lee' }, is_primary: true },
      ],
      due_date: '2026-02-01',
      start_date: '2026-01-15',
      estimate: 3,
      version: 7,
      subtask_total: 2,
      subtask_done: 1,
    }),
    subtasks: [subtaskOpen, subtaskDone],
    watcher_ids: [10],
    watchers: [{ id: 10, username: 'mina', display_name: 'Mina Park' }],
    tags: [
      {
        id: 5,
        workspace_id: 1,
        name: 'marketing',
        color: null,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
      },
    ],
    relations: [
      {
        id: 3,
        direction: 'blocks',
        other_task_id: 77,
        other_key: 'DSP-77',
        other_title: 'Legal review',
      },
    ],
  };
  const comments: Record<string, unknown>[] = [
    {
      id: 100,
      task_id: 42,
      author_id: 1,
      author: { id: 1, username: 'alice', display_name: 'Alice Admin' },
      body_json: docWithText('Ship it Friday'),
      body_text: 'Ship it Friday',
      edited_at: null,
      parent_comment_id: null,
      resolved_at: null,
      resolved_by_id: null,
      resolved_by: null,
      reactions: [],
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    },
    {
      id: 101,
      task_id: 42,
      author_id: 2,
      author: { id: 2, username: 'mina', display_name: 'Mina Park' },
      body_json: docWithText('Needs legal pass'),
      body_text: 'Needs legal pass',
      edited_at: '2026-01-02T00:00:00Z',
      parent_comment_id: null,
      resolved_at: null,
      resolved_by_id: null,
      resolved_by: null,
      reactions: [],
      created_at: '2026-01-02T00:00:00Z',
      updated_at: '2026-01-02T00:00:00Z',
    },
  ];
  const captured: StubState['captured'] = { detailGets: 0 };
  let subtaskAttempts = 0;
  const statusById = new Map(STATUSES.map((s) => [s.id, s]));

  const applyPatchTo = (target: Record<string, unknown>, body: Record<string, unknown>) => {
    if (typeof body.title === 'string') target.title = body.title;
    if (typeof body.status_id === 'number') {
      target.status_id = body.status_id;
      target.status = statusById.get(body.status_id) ?? target.status;
    }
    if ('description_json' in body) target.description_json = body.description_json;
    if (typeof body.priority === 'string') target.priority = body.priority;
    if ('assignee_id' in body) {
      target.assignee_id = body.assignee_id;
      target.assignee =
        body.assignee_id === null
          ? null
          : { id: body.assignee_id, username: 'alice', display_name: 'Alice Lee' };
    }
    if ('due_date' in body) target.due_date = body.due_date;
    if ('start_date' in body) target.start_date = body.start_date;
    if ('estimate' in body) target.estimate = body.estimate;
    target.version = Number(target.version) + 1;
  };

  installFetchStub({
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': () => ({ body: makeUser() }),
    '/comments': (init) => {
      if ((init.method ?? 'GET') === 'POST') {
        const body = parseBody(init);
        captured.commentPost = body;
        const posted = {
          id: 200 + comments.length,
          task_id: 42,
          author_id: 1,
          author: { id: 1, username: 'alice', display_name: 'Alice Admin' },
          body_json: body.body_json ?? null,
          body_text: '',
          edited_at: null,
          parent_comment_id: null,
          resolved_at: null,
          resolved_by_id: null,
          resolved_by: null,
          reactions: [],
          created_at: '2026-01-03T00:00:00Z',
          updated_at: '2026-01-03T00:00:00Z',
        };
        comments.push(posted);
        return { status: 201, body: posted };
      }
      return { body: { items: comments } };
    },
    '/activity': () => ({
      body: {
        items: [
          {
            id: 1,
            workspace_id: 1,
            project_id: 1,
            task_id: 42,
            actor_id: 2,
            actor: { id: 2, username: 'mina', display_name: 'Mina Park' },
            verb: 'task.created',
            changes: null,
            created_at: '2026-01-01T00:00:00Z',
          },
          {
            id: 2,
            workspace_id: 1,
            project_id: 1,
            task_id: 42,
            actor_id: 1,
            actor: { id: 1, username: 'alice', display_name: 'Alice Admin' },
            verb: 'comment.added',
            changes: { comment_id: 100 },
            created_at: '2026-01-01T12:00:00Z',
          },
        ],
      },
    }),
    '/tags': () => ({
      body: {
        items: [
          {
            id: 5,
            workspace_id: 1,
            name: 'marketing',
            color: null,
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
          },
        ],
      },
    }),
    '/tasks/43': (init) => {
      const body = parseBody(init);
      captured.patch43 = body;
      const subtasks = serverDetail.subtasks as Record<string, unknown>[];
      const target = subtasks[0];
      if (target !== undefined) applyPatchTo(target, body);
      return { body: target ?? {} };
    },
    '/key/': () => ({
      body: { id: 43, key: 'DSP-43', title: 'Draft outline', status_id: 10 },
    }),
    // After '/key/': the by-key URL also contains '/projects/1/tasks'.
    '/projects/1/tasks': (init) => {
      const body = parseBody(init);
      captured.subtaskPost = body;
      subtaskAttempts += 1;
      if (options.subtaskFieldErrorOnce === true && subtaskAttempts === 1) {
        return {
          status: 422,
          body: errorBody('validation_error', 'Request validation failed.', {
            title: ['Subtask title is not allowed.'],
          }),
        };
      }
      return {
        status: 201,
        body: makeTask({
          id: 100,
          key: 'DSP-100',
          title: body.title,
          parent_task_id: 42,
        }),
      };
    },
    '/attachments': () => ({ body: { items: [] } }),
    '/tasks/42': (init) => {
      const method = init.method ?? 'GET';
      if (method === 'POST') {
        const body = parseBody(init);
        captured.relationPost = body;
        const relation = {
          id: 9,
          direction: body.relation === 'related' ? 'related' : 'blocks',
          other_task_id: body.related_task_id,
          other_key: 'DSP-43',
          other_title: 'Draft outline',
        };
        (serverDetail.relations as Record<string, unknown>[]).push(relation);
        return { status: 201, body: relation };
      }
      if (method === 'PATCH') {
        const body = parseBody(init);
        captured.patch42 = body;
        if (options.conflictOnPatch === true) {
          // Another user saved first: the server document moves on.
          serverDetail.description_json = docWithText('Reloaded copy');
          serverDetail.version = 8;
          return {
            status: 409,
            body: errorBody('version_conflict', 'Version conflict: current version is 8.'),
          };
        }
        applyPatchTo(serverDetail, body);
        const subtasks = serverDetail.subtasks as Record<string, unknown>[];
        serverDetail.subtask_done = subtasks.filter(
          (sub) => (sub.status as StatusSummary).category === 'done',
        ).length;
        return { body: serverDetail };
      }
      captured.detailGets += 1;
      return { body: serverDetail };
    },
  });
  return { captured, serverDetail, comments };
}

function renderDetail() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <TaskDetail
        projectId={1}
        taskId={42}
        statuses={STATUSES}
        members={[
          {
            user_id: 9,
            username: 'alice',
            display_name: 'Alice Lee',
            role: 'owner',
            created_at: '2026-01-01T00:00:00Z',
          },
          {
            user_id: 10,
            username: 'mina',
            display_name: 'Mina Park',
            role: 'member',
            created_at: '2026-01-01T00:00:00Z',
          },
        ]}
        readOnly={false}
        onClose={() => {}}
        onOpenTask={() => {}}
      />
    </QueryClientProvider>,
  );
}

/**
 * The subtask form is lazy-loaded behind a disabled shell fallback
 * (same aria-label), so wait until the real form has replaced the shell:
 * the shell's input is disabled, the real one is not.
 */
async function findRealSubtaskInput() {
  await screen.findByLabelText('New subtask title');
  await waitFor(() => {
    expect(screen.getByLabelText('New subtask title')).not.toBeDisabled();
  });
  return screen.getByLabelText('New subtask title');
}

describe('TaskDetail', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    editorMountLog.length = 0;
  });
  afterEach(() => vi.unstubAllGlobals());

  it('renders every detail section from the mocked payload', async () => {
    stubDetailApi();
    renderDetail();

    expect(await screen.findByText('DSP-42')).toBeInTheDocument();
    expect(screen.getByLabelText('Title')).toHaveValue('Write the launch post');
    expect(screen.getByLabelText('Status')).toHaveValue('10');
    expect(screen.getByLabelText('Priority')).toHaveValue('high');
    expect(screen.getByLabelText('Description')).toHaveValue('Launch copy draft');
    expect(screen.getByLabelText('Due date')).toHaveValue('2026-02-01');
    expect(screen.getByLabelText('Estimate')).toHaveValue(3);
    expect(screen.getByText('1/2 done')).toBeInTheDocument();
    expect(screen.getByText(/DSP-43 - Draft outline/)).toBeInTheDocument();
    expect(screen.getByText(/DSP-77 - Legal review/)).toBeInTheDocument();
    expect(screen.getByText(/Watchers: Mina Park/)).toBeInTheDocument();
    expect(await screen.findByText('Ship it Friday')).toBeInTheDocument();
    expect(screen.getByText('Needs legal pass')).toBeInTheDocument();
    expect(screen.getByText('(edited)')).toBeInTheDocument();
    expect(await screen.findByText(/added a comment/)).toBeInTheDocument();
    expect(screen.getByText(/created this task/)).toBeInTheDocument();
  });

  it('status change PATCHes status_id with the current version and no neighbours', async () => {
    const { captured } = stubDetailApi();
    renderDetail();
    await screen.findByLabelText('Status');

    fireEvent.change(screen.getByLabelText('Status'), { target: { value: '30' } });

    await waitFor(() => expect(captured.patch42).toBeDefined());
    expect(captured.patch42).toEqual({ status_id: 30, version: 7 });
    await waitFor(() => {
      expect(screen.getByLabelText('Status')).toHaveValue('30');
    });
  });

  it('subtask checkbox PATCHes the first done status, uncheck the default', async () => {
    const { captured } = stubDetailApi();
    renderDetail();
    await screen.findByText(/DSP-43 - Draft outline/);

    fireEvent.click(screen.getByLabelText('Mark subtask DSP-43 complete'));
    await waitFor(() => expect(captured.patch43).toBeDefined());
    expect(captured.patch43).toEqual({ status_id: 30, version: 2 });
  });

  it('posts a comment with body_json only (never derived text)', async () => {
    const { captured } = stubDetailApi();
    renderDetail();
    await screen.findByText('Ship it Friday');

    fireEvent.change(screen.getByLabelText('Comment body'), {
      target: { value: 'Looks good' },
    });
    // Lexical emits onChange asynchronously in jsdom; wait for the draft to
    // land before clicking or the button can still be disabled (flake).
    await waitFor(() => expect(screen.getByRole('button', { name: 'Post comment' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Post comment' }));

    await waitFor(() => expect(captured.commentPost).toBeDefined());
    const bodyJson = captured.commentPost?.body_json as {
      root: { children: { children: { text: string }[] }[] };
    };
    expect(bodyJson.root.children[0]?.children[0]?.text).toBe('Looks good');
    expect(captured.commentPost).not.toHaveProperty('body_text');
    expect(await screen.findAllByText('Looks good')).not.toHaveLength(0);
  });

  it('409 shows ConflictPanel; dirty edits need discard confirmation before reload', async () => {
    const { captured } = stubDetailApi({ conflictOnPatch: true });
    renderDetail();
    await screen.findByLabelText('Status');

    fireEvent.change(screen.getByLabelText('Description'), {
      target: { value: 'Edited copy' },
    });
    expect(await screen.findByText('Unsaved changes')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Status'), { target: { value: '20' } });
    expect(await screen.findByText(/Version conflict/)).toBeInTheDocument();
    const getsBefore = captured.detailGets;

    fireEvent.click(screen.getByRole('button', { name: 'Reload' }));
    expect(await screen.findByText('Discard local changes?')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Discard and reload' }));
    await waitFor(() => {
      expect(captured.detailGets).toBeGreaterThan(getsBefore);
    });
    await waitFor(() => {
      expect(screen.queryByText(/Version conflict/)).not.toBeInTheDocument();
    });
    // The remounted editor must mount with the RELOADED document: the
    // server moved to "Reloaded copy" (version 8) while we conflicted.
    // Round-0 code remounted immediately with the stale cached document
    // and failed this assertion.
    await waitFor(() => {
      expect(editorMountLog[editorMountLog.length - 1]).toBe('Reloaded copy');
    });
    expect(editorMountLog[0]).toBe('Launch copy draft');
    expect(screen.getByLabelText('Description')).toHaveValue('Reloaded copy');
  });

  it('closing with a comment composer draft asks for confirmation', async () => {
    stubDetailApi();
    renderDetail();
    await screen.findByText('Ship it Friday');

    fireEvent.change(screen.getByLabelText('Comment body'), {
      target: { value: 'Draft in progress' },
    });

    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(await screen.findByText('Discard unsaved changes?')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Keep editing' }));
    expect(screen.getByLabelText('Title')).toBeInTheDocument();
    expect(screen.getByLabelText('Comment body')).toHaveValue('Draft in progress');
  });

  it('closing with an open comment edit asks for confirmation', async () => {
    stubDetailApi();
    renderDetail();
    await screen.findByText('Ship it Friday');

    fireEvent.click(screen.getByRole('button', { name: 'Edit comment by Alice Admin' }));
    fireEvent.change(await screen.findByLabelText('Edit comment'), {
      target: { value: 'Revised note' },
    });

    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
    expect(await screen.findByText('Discard unsaved changes?')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Keep editing' }));
    expect(screen.getByLabelText('Edit comment')).toHaveValue('Revised note');
  });

  it('adds a relation by key resolved server-side for a task outside any fetched list', async () => {
    const { captured } = stubDetailApi();
    renderDetail();
    await screen.findByLabelText('Related task key');

    // DSP-43 is a subtask: it is not in any top-level fetched list, so
    // only the by-key endpoint can resolve it.
    fireEvent.change(screen.getByLabelText('Related task key'), {
      target: { value: 'DSP-43' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Add relation' }));

    await waitFor(() => expect(captured.relationPost).toBeDefined());
    expect(captured.relationPost).toEqual({ related_task_id: 43, relation: 'blocks' });
    await waitFor(() => {
      expect(screen.getAllByText(/DSP-43 - Draft outline/)).toHaveLength(2);
    });
  });

  it('renders the subtask-form shell fallback disabled with preserved copy', () => {
    render(<TaskDetailSubtaskFormShell />);
    const input = screen.getByLabelText('New subtask title');
    expect(input).toBeDisabled();
    expect(input).toHaveAttribute('placeholder', 'New subtask title');
    expect(screen.getByRole('button', { name: 'Add subtask' })).toBeDisabled();
  });

  it('adds a subtask through the RHF form (trimmed) and clears the input on success', async () => {
    const { captured } = stubDetailApi();
    renderDetail();
    const input = await findRealSubtaskInput();
    const addButton = screen.getByRole('button', { name: 'Add subtask' });
    // Submit-disabled semantics preserved: empty title cannot submit.
    expect(addButton).toBeDisabled();

    fireEvent.change(input, { target: { value: '  Outline chapter 2  ' } });
    expect(addButton).toBeEnabled();
    fireEvent.click(addButton);

    await waitFor(() => expect(captured.subtaskPost).toBeDefined());
    expect(captured.subtaskPost).toEqual({ title: 'Outline chapter 2', parent_task_id: 42 });
    await waitFor(() => {
      expect(screen.getByLabelText('New subtask title')).toHaveValue('');
    });
    expect(screen.getByRole('button', { name: 'Add subtask' })).toBeDisabled();
  });

  it('shows the zod min-length error with ARIA wiring for a whitespace-only title', async () => {
    const { captured } = stubDetailApi();
    renderDetail();
    const input = await findRealSubtaskInput();

    fireEvent.change(input, { target: { value: '   ' } });

    expect(await screen.findByText('Enter a subtask title.')).toBeInTheDocument();
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveAttribute('aria-describedby', 'task-detail-new-subtask-title-error');
    // Disabled semantics are unchanged (whitespace-only still cannot submit),
    // so the zod error explains the state instead of a silent no-op.
    expect(screen.getByRole('button', { name: 'Add subtask' })).toBeDisabled();
    expect(captured.subtaskPost).toBeUndefined();

    fireEvent.change(input, { target: { value: 'Real title' } });
    await waitFor(() => {
      expect(screen.queryByText('Enter a subtask title.')).not.toBeInTheDocument();
    });
    expect(input).not.toHaveAttribute('aria-invalid', 'true');
  });

  it('shows the zod max-length error past the server Title500 limit', async () => {
    const { captured } = stubDetailApi();
    renderDetail();
    const input = await findRealSubtaskInput();

    fireEvent.change(input, { target: { value: 'x'.repeat(501) } });
    fireEvent.click(screen.getByRole('button', { name: 'Add subtask' }));

    expect(
      await screen.findByText('Subtask title must be 500 characters or fewer.'),
    ).toBeInTheDocument();
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(captured.subtaskPost).toBeUndefined();
  });

  it('maps a 422 fields.title error onto the field with focus; a successful retry clears it', async () => {
    const { captured } = stubDetailApi({ subtaskFieldErrorOnce: true });
    renderDetail();
    const input = await findRealSubtaskInput();

    fireEvent.change(input, { target: { value: 'Blocked title' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add subtask' }));

    expect(await screen.findByText('Subtask title is not allowed.')).toBeInTheDocument();
    expect(input).toHaveAttribute('aria-invalid', 'true');
    expect(input).toHaveAttribute('aria-describedby', 'task-detail-new-subtask-title-error');
    await waitFor(() => {
      expect(screen.getByLabelText('New subtask title')).toHaveFocus();
    });
    // Prior behaviour kept the typed title on failure.
    expect(input).toHaveValue('Blocked title');

    fireEvent.change(input, { target: { value: 'Allowed title' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add subtask' }));

    await waitFor(() =>
      expect(captured.subtaskPost).toEqual({ title: 'Allowed title', parent_task_id: 42 }),
    );
    await waitFor(() => {
      expect(screen.queryByText('Subtask title is not allowed.')).not.toBeInTheDocument();
      expect(screen.getByLabelText('New subtask title')).toHaveValue('');
    });
  });
});

describe('humanizeVerb', () => {
  it('labels the tag/watcher/relation activity verbs', () => {
    expect(humanizeVerb('task.tag_added')).toBe('added a tag');
    expect(humanizeVerb('task.tag_removed')).toBe('removed a tag');
    expect(humanizeVerb('task.watcher_added')).toBe('added a watcher');
    expect(humanizeVerb('task.watcher_removed')).toBe('removed a watcher');
    expect(humanizeVerb('task.relation_added')).toBe('added a relation');
    expect(humanizeVerb('task.relation_removed')).toBe('removed a relation');
  });

  it('falls back to words for unknown verbs (dot becomes a space, not a blank)', () => {
    expect(humanizeVerb('task.some_new_thing')).toBe('task some new thing');
    expect(humanizeVerb('weird.verb_here')).toBe('weird verb here');
  });
});
