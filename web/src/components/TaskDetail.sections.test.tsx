/**
 * FE-03 pre-split characterization: pins TaskDetail's six Section
 * boundaries (document order + landmark ownership) and the pre-useTaskDrafts
 * dirty sources (title, due/start date, estimate, description) behind the
 * close-confirmation contract. DB-free and network-free: fetch is stubbed and
 * the Lexical editor is replaced by a textarea emitting realistic documents.
 */

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient, type ProjectMemberRead, type StatusSummary } from '../api/hooks';
import {
  authRoutes,
  installFetchStub,
  makeUser,
  parseBody,
  setCsrfCookie,
} from '../test/fetchStub';
import { TaskDetail } from './TaskDetail';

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

  function StubEditor(props: {
    initialJson?: Record<string, unknown> | null;
    onChange?: (json: Record<string, unknown> | null) => void;
    editable?: boolean;
    ariaLabel?: string;
  }) {
    const [value, setValue] = React.useState(() => collectText(props.initialJson));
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

  return { ...actual, RichTextEditor: StubEditor };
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

const MEMBERS: ProjectMemberRead[] = [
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
];

const TAG = {
  id: 5,
  workspace_id: 1,
  name: 'marketing',
  color: null,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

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

function makeTask(overrides: Record<string, unknown> = {}) {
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
    version: 7,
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

function stubDetailApi() {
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
    tags: [TAG],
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
  const comments = [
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
  const activity = [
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
  ];
  const captured: { patch42?: Record<string, unknown> } = {};

  const applyPatch = (target: Record<string, unknown>, body: Record<string, unknown>) => {
    if (typeof body.title === 'string') target.title = body.title;
    if ('description_json' in body) target.description_json = body.description_json;
    if ('due_date' in body) target.due_date = body.due_date;
    if ('start_date' in body) target.start_date = body.start_date;
    if ('estimate' in body) target.estimate = body.estimate;
    if (typeof body.status_id === 'number') target.status_id = body.status_id;
    if (typeof body.priority === 'string') target.priority = body.priority;
    target.version = Number(target.version) + 1;
  };

  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/comments': () => ({ body: { items: comments } }),
    '/activity': () => ({ body: { items: activity } }),
    '/tags': () => ({ body: { items: [TAG] } }),
    '/attachments': () => ({ body: { items: [] } }),
    '/tasks/42': (init) => {
      if ((init.method ?? 'GET') === 'PATCH') {
        const body = parseBody(init);
        captured.patch42 = body;
        applyPatch(serverDetail, body);
        return { body: serverDetail };
      }
      return { body: serverDetail };
    },
  });
  return { captured, serverDetail };
}

function renderDetail(onClose = vi.fn()) {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <TaskDetail
        projectId={1}
        taskId={42}
        statuses={STATUSES}
        members={MEMBERS}
        readOnly={false}
        onClose={onClose}
        onOpenTask={() => {}}
      />
    </QueryClientProvider>,
  );
  return onClose;
}

/**
 * The subtask form is lazy-loaded behind a disabled shell fallback with the
 * same aria-label, so wait until the real (enabled) form replaces it.
 */
async function findRealSubtaskInput() {
  await screen.findByLabelText('New subtask title');
  await waitFor(() => {
    expect(screen.getByLabelText('New subtask title')).not.toBeDisabled();
  });
  return screen.getByLabelText('New subtask title');
}

function sectionQueries(name: string) {
  const heading = screen.getByRole('heading', { level: 3, name });
  const section = heading.closest('section');
  if (section === null) throw new Error(`No <section> owns the ${name} heading`);
  return within(section);
}

function closeButton() {
  return screen.getByRole('button', { name: 'Close' });
}

describe('TaskDetail sections', () => {
  beforeEach(() => setCsrfCookie(null));
  afterEach(() => vi.unstubAllGlobals());

  it('renders the sections once each in document order', async () => {
    stubDetailApi();
    renderDetail();
    await screen.findByText('DSP-42');

    const headings = screen
      .getAllByRole('heading', { level: 3 })
      .map((heading) => heading.textContent);
    // TaskAttachments renders its own <section> + h3 between Fields and
    // Subtasks (TaskAttachments.tsx:127-128); it is not one of the six
    // TaskDetail <Section> boundaries and the brief's matrix excludes it.
    expect(headings).toEqual([
      'Description',
      'Fields',
      'Repeat & reminders',
      'Time tracking',
      'Attachments',
      'Subtasks',
      'Relations',
      'Comments',
      'Activity',
    ]);
    expect(headings.filter((title) => title !== 'Attachments')).toEqual([
      'Description',
      'Fields',
      'Repeat & reminders',
      'Time tracking',
      'Subtasks',
      'Relations',
      'Comments',
      'Activity',
    ]);
  });

  it('each section owns its landmarks', async () => {
    stubDetailApi();
    renderDetail();
    await screen.findByText('DSP-42');
    await findRealSubtaskInput();

    const description = sectionQueries('Description');
    expect(description.getByLabelText('Description')).toBeInTheDocument();
    expect(description.getByRole('button', { name: 'Save description' })).toBeInTheDocument();
    expect(description.queryByLabelText('Title')).toBeNull();
    expect(description.queryByLabelText('Due date')).toBeNull();

    const fields = sectionQueries('Fields');
    expect(fields.getByLabelText('Due date')).toBeInTheDocument();
    expect(fields.getByLabelText('Start date')).toBeInTheDocument();
    expect(fields.getByLabelText('Estimate')).toBeInTheDocument();
    expect(fields.queryByLabelText('Description')).toBeNull();
    expect(fields.queryByLabelText('Related task key')).toBeNull();

    const subtasks = sectionQueries('Subtasks');
    expect(subtasks.getByLabelText('New subtask title')).toBeInTheDocument();
    expect(subtasks.getByText('1/2 done')).toBeInTheDocument();
    expect(subtasks.getByRole('button', { name: 'Open subtask DSP-43' })).toBeInTheDocument();
    expect(subtasks.queryByLabelText('Related task key')).toBeNull();

    // Brief 24 lists Tags under Subtasks, but on this base the Tags block is
    // a sibling after </Section> (TaskDetail.tsx:854-892). Pin the real
    // ownership instead of the brief's assumed one.
    expect(screen.getByLabelText('Tags').closest('section')).toBeNull();
    expect(screen.getByLabelText('New tag name').closest('section')).toBeNull();
    expect(subtasks.queryByLabelText('Tags')).toBeNull();

    const relations = sectionQueries('Relations');
    expect(relations.getByLabelText('Related task key')).toBeInTheDocument();
    expect(relations.getByLabelText('Relation type')).toBeInTheDocument();
    expect(relations.getByRole('button', { name: 'Add relation' })).toBeInTheDocument();
    expect(relations.getByRole('button', { name: 'Open related task DSP-77' })).toBeInTheDocument();
    expect(relations.queryByLabelText('Comment body')).toBeNull();

    const comments = sectionQueries('Comments');
    expect(comments.getByLabelText('Comment body')).toBeInTheDocument();
    expect(comments.getByText('Ship it Friday')).toBeInTheDocument();
    expect(comments.getByText('Needs legal pass')).toBeInTheDocument();
    expect(comments.getByText('(edited)')).toBeInTheDocument();
    expect(comments.queryByText(/created this task/)).toBeNull();

    const activity = sectionQueries('Activity');
    expect(activity.getByText(/created this task/)).toBeInTheDocument();
    expect(activity.getByText(/added a comment/)).toBeInTheDocument();
    expect(activity.queryByLabelText('Comment body')).toBeNull();
  });
});

describe('TaskDetail draft sources (pre-useTaskDrafts close contract)', () => {
  beforeEach(() => setCsrfCookie(null));
  afterEach(() => vi.unstubAllGlobals());

  it('closes without confirmation when nothing is dirty', async () => {
    stubDetailApi();
    const onClose = renderDetail();
    await screen.findByText('DSP-42');

    fireEvent.click(closeButton());

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('Discard unsaved changes?')).not.toBeInTheDocument();
  });

  it('title edit opens the discard dialog; keep editing preserves it; discard closes', async () => {
    stubDetailApi();
    const onClose = renderDetail();
    await screen.findByText('DSP-42');

    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Changed title' } });
    fireEvent.click(closeButton());

    expect(await screen.findByText('Discard unsaved changes?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Keep editing' }));
    await waitFor(() => {
      expect(screen.queryByText('Discard unsaved changes?')).not.toBeInTheDocument();
    });
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Title')).toHaveValue('Changed title');

    fireEvent.click(closeButton());
    fireEvent.click(await screen.findByRole('button', { name: 'Discard changes' }));
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
  });

  it('whitespace-only title is not dirty', async () => {
    stubDetailApi();
    const onClose = renderDetail();
    await screen.findByText('DSP-42');

    fireEvent.change(screen.getByLabelText('Title'), { target: { value: '   ' } });
    fireEvent.click(closeButton());

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(screen.queryByText('Discard unsaved changes?')).not.toBeInTheDocument();
  });

  it('committed title clears the dirty state', async () => {
    const { captured } = stubDetailApi();
    const onClose = renderDetail();
    await screen.findByText('DSP-42');

    fireEvent.change(screen.getByLabelText('Title'), { target: { value: 'Changed title' } });
    // The draft is dirty before the commit...
    fireEvent.click(closeButton());
    expect(await screen.findByText('Discard unsaved changes?')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Keep editing' }));
    await waitFor(() => {
      expect(screen.queryByText('Discard unsaved changes?')).not.toBeInTheDocument();
    });

    fireEvent.keyDown(screen.getByLabelText('Title'), { key: 'Enter' });

    await waitFor(() => expect(captured.patch42).toBeDefined());
    expect(captured.patch42).toEqual({ title: 'Changed title', version: 7 });
    await waitFor(() => expect(screen.getByLabelText('Title')).toHaveValue('Changed title'));

    fireEvent.click(closeButton());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(screen.queryByText('Discard unsaved changes?')).not.toBeInTheDocument();
  });

  it('due date edit opens the discard dialog', async () => {
    stubDetailApi();
    renderDetail();
    await screen.findByText('DSP-42');

    fireEvent.change(screen.getByLabelText('Due date'), { target: { value: '2026-03-01' } });
    fireEvent.click(closeButton());

    expect(await screen.findByText('Discard unsaved changes?')).toBeInTheDocument();
  });

  it('reverting the due date clears the dirty state', async () => {
    stubDetailApi();
    const onClose = renderDetail();
    await screen.findByText('DSP-42');

    const due = screen.getByLabelText('Due date');
    fireEvent.change(due, { target: { value: '2026-03-01' } });
    fireEvent.change(due, { target: { value: '2026-02-01' } });
    fireEvent.click(closeButton());

    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(screen.queryByText('Discard unsaved changes?')).not.toBeInTheDocument();
  });

  it('start date edit opens the discard dialog', async () => {
    stubDetailApi();
    renderDetail();
    await screen.findByText('DSP-42');

    fireEvent.change(screen.getByLabelText('Start date'), { target: { value: '2026-02-15' } });
    fireEvent.click(closeButton());

    expect(await screen.findByText('Discard unsaved changes?')).toBeInTheDocument();
  });

  it('estimate edit opens the discard dialog', async () => {
    stubDetailApi();
    renderDetail();
    await screen.findByText('DSP-42');

    fireEvent.change(screen.getByLabelText('Estimate'), { target: { value: '5' } });
    expect(screen.getByRole('button', { name: 'Save estimate' })).toBeInTheDocument();
    fireEvent.click(closeButton());

    expect(await screen.findByText('Discard unsaved changes?')).toBeInTheDocument();
  });

  it('description edit opens the discard dialog', async () => {
    stubDetailApi();
    renderDetail();
    await screen.findByText('DSP-42');

    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Changed copy' } });
    expect(await screen.findByText('Unsaved changes')).toBeInTheDocument();
    fireEvent.click(closeButton());

    expect(await screen.findByText('Discard unsaved changes?')).toBeInTheDocument();
  });

  it('saved description clears the dirty state', async () => {
    const { captured } = stubDetailApi();
    const onClose = renderDetail();
    await screen.findByText('DSP-42');

    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Changed copy' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save description' }));

    await waitFor(() => expect(captured.patch42).toBeDefined());
    await waitFor(() => {
      expect(screen.queryByText('Unsaved changes')).not.toBeInTheDocument();
    });

    fireEvent.click(closeButton());
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(screen.queryByText('Discard unsaved changes?')).not.toBeInTheDocument();
  });
});
