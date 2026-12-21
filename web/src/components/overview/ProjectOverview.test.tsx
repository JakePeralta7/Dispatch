/**
 * Project overview tab behaviour: brief/facts rendering, resource management
 * with server-side URL validation, status-update composer/history, discussion
 * and the viewer read-only gate. The Lexical editor is stubbed at its seam so
 * the test stays on the overview UI.
 */

import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../../api/hooks';
import {
  authRoutes,
  errorBody,
  installFetchStub,
  makeUser,
  parseBody,
  setCsrfCookie,
} from '../../test/fetchStub';
import { ProjectOverview } from './ProjectOverview';

vi.mock('../RichTextEditor', async () => {
  const actual = await vi.importActual<typeof import('../RichTextEditor')>('../RichTextEditor');
  return {
    ...actual,
    RichTextEditor: ({
      ariaLabel,
      placeholder,
      onChange,
      initialJson,
    }: {
      ariaLabel?: string;
      placeholder?: string;
      onChange?: (json: unknown) => void;
      initialJson?: unknown;
    }) => (
      <div>
        {initialJson ? <p data-testid="editor-content">{JSON.stringify(initialJson)}</p> : null}
        <textarea
          aria-label={ariaLabel}
          placeholder={placeholder}
          onChange={(event) => {
            const text = event.target.value;
            onChange?.(
              text === ''
                ? null
                : {
                    root: {
                      type: 'root',
                      children: [{ type: 'paragraph', children: [{ type: 'text', text }] }],
                    },
                  },
            );
          }}
        />
      </div>
    ),
  };
});

const ISO = '2026-01-01T00:00:00Z';

function doc(text: string) {
  return {
    root: {
      type: 'root',
      children: [{ type: 'paragraph', children: [{ type: 'text', text }] }],
    },
  };
}

function makeMember(overrides: Record<string, unknown> = {}) {
  return {
    user_id: 1,
    username: 'alice',
    display_name: 'Alice Admin',
    role: 'owner',
    created_at: ISO,
    ...overrides,
  };
}

function makeResource(overrides: Record<string, unknown> = {}) {
  return {
    id: 3,
    project_id: 1,
    label: 'Docs',
    url: 'https://example.com/docs',
    position_key: 'a',
    created_by: makeUser(),
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

function makeStatusComment(overrides: Record<string, unknown> = {}) {
  return {
    id: 21,
    task_id: null,
    status_update_id: 7,
    author_id: 1,
    author: { id: 1, username: 'alice', display_name: 'Alice Admin' },
    parent_comment_id: null,
    body_json: doc('Looks risky'),
    body_text: 'Looks risky',
    edited_at: null,
    resolved_at: null,
    resolved_by_id: null,
    resolved_by: null,
    reactions: [],
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

function makeStatusUpdate(overrides: Record<string, unknown> = {}) {
  return {
    id: 7,
    project_id: 1,
    author_id: 1,
    author: { id: 1, username: 'alice', display_name: 'Alice Admin' },
    state: 'at_risk',
    title: 'Dependency slip',
    body_json: doc('Risk details'),
    body_text: 'Risk details',
    edited_at: null,
    version: 1,
    comment_count: 0,
    created_at: ISO,
    updated_at: ISO,
    ...overrides,
  };
}

function makeOverview(overrides: Record<string, unknown> = {}) {
  return {
    project_id: 1,
    brief_json: doc('Ship the overview'),
    brief_text: 'Ship the overview',
    key_facts: [{ label: 'Owner', value: 'Ada' }],
    resources: [makeResource()],
    health: 'at_risk',
    latest_status_update: {
      id: 7,
      state: 'at_risk',
      title: 'Dependency slip',
      author_id: 1,
      created_at: ISO,
    },
    version: 2,
    updated_by: makeUser(),
    updated_at: ISO,
    ...overrides,
  };
}

interface StubState {
  overview: Record<string, unknown>;
  updates: Record<string, unknown>[];
  comments: Record<string, unknown>[];
  calls: { method: string; url: string; body: unknown }[];
}

function stubOverviewApi(options: { failUpdates?: boolean } = {}): StubState {
  const state: StubState = {
    overview: makeOverview(),
    updates: [makeStatusUpdate()],
    comments: [makeStatusComment()],
    calls: [],
  };
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/projects/1/members': () => ({
      body: {
        items: [
          makeMember(),
          makeMember({ user_id: 2, username: 'bob', display_name: 'Bob Member', role: 'member' }),
        ],
      },
    }),
    '/projects/1/status-updates/7/comments/21': (init) => {
      state.calls.push({ method: init.method ?? 'GET', url: 'comment21', body: init.body });
      const body = parseBody(init);
      state.comments = state.comments.map((comment) =>
        comment.id === 21
          ? { ...comment, body_text: 'Edited', body_json: body.body_json }
          : comment,
      );
      return { body: state.comments[0] };
    },
    '/projects/1/status-updates/7/comments': (init) => {
      state.calls.push({ method: init.method ?? 'GET', url: 'comments', body: init.body });
      if ((init.method ?? 'GET') === 'POST') {
        const body = parseBody(init);
        const created = makeStatusComment({
          id: 22,
          parent_comment_id: body.parent_comment_id ?? null,
          body_json: body.body_json,
          body_text: 'posted',
        });
        state.comments = [...state.comments, created];
        return { status: 201, body: created };
      }
      return { body: { items: state.comments } };
    },
    // More specific than /projects/1/status-updates (suffix matching), so it
    // must be declared before the list route.
    '/projects/1/status-updates/7': (init) => {
      state.calls.push({ method: init.method ?? 'GET', url: 'update7', body: init.body });
      if ((init.method ?? 'GET') === 'DELETE') return { status: 204, body: {} };
      const body = parseBody(init);
      state.updates = state.updates.map((update) =>
        update.id === 7 ? { ...update, ...body, version: 2 } : update,
      );
      return { body: state.updates[0] };
    },
    '/projects/1/status-updates': (init) => {
      state.calls.push({ method: init.method ?? 'GET', url: 'updates', body: init.body });
      if (options.failUpdates) {
        return { status: 500, body: errorBody('internal_error', 'Internal server error.') };
      }
      if ((init.method ?? 'GET') === 'POST') {
        const body = parseBody(init);
        const created = makeStatusUpdate({
          id: 8,
          state: body.state,
          title: body.title,
          author_id: 2,
          author: { id: 2, username: 'bob', display_name: 'Bob Member' },
        });
        state.updates = [created, ...state.updates];
        state.overview = { ...state.overview, health: body.state };
        return { status: 201, body: created };
      }
      return { body: { items: state.updates } };
    },
    '/projects/1/overview/resources': (init) => {
      state.calls.push({ method: init.method ?? 'GET', url: 'resources', body: init.body });
      const body = parseBody(init);
      if (body.url === 'javascript:alert(1)') {
        return { status: 422, body: errorBody('invalid_resource_url', 'Resource URL is invalid.') };
      }
      return { status: 201, body: makeResource({ id: 4, label: body.label, url: body.url }) };
    },
    '/projects/1/overview': (init) => {
      state.calls.push({ method: init.method ?? 'GET', url: 'overview', body: init.body });
      if ((init.method ?? 'GET') === 'PATCH') {
        state.overview = { ...state.overview, ...parseBody(init), version: 3 };
      }
      return { body: state.overview };
    },
  });
  return state;
}
function renderOverview(props: { role?: string; isArchived?: boolean } = {}) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <ProjectOverview
        projectId={1}
        role={props.role ?? 'member'}
        isArchived={props.isArchived ?? false}
      />
    </QueryClientProvider>,
  );
}

describe('ProjectOverview', () => {
  beforeEach(() => setCsrfCookie('test-csrf'));
  afterEach(() => vi.unstubAllGlobals());

  it('renders the brief, key facts, resources, members and health chip', async () => {
    stubOverviewApi();
    renderOverview();
    expect(await screen.findByTestId('editor-content')).toHaveTextContent('Ship the overview');
    expect(screen.getByText('Owner')).toBeInTheDocument();
    expect(screen.getByText('Ada')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Docs/ })).toHaveAttribute(
      'href',
      'https://example.com/docs',
    );
    expect(screen.getByText('Alice Admin')).toBeInTheDocument();
    expect(screen.getAllByText('Health: At risk').length).toBeGreaterThan(0);
  });

  it('keeps viewers read-only', async () => {
    stubOverviewApi();
    renderOverview({ role: 'viewer' });
    await screen.findByText(/Ship the overview/);
    expect(screen.queryByRole('button', { name: /Edit brief/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add link' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Post update' })).not.toBeInTheDocument();
  });

  it('edits the brief with the current optimistic version', async () => {
    const state = stubOverviewApi();
    renderOverview();
    await screen.findByText(/Ship the overview/);
    fireEvent.click(screen.getByRole('button', { name: /Edit brief/ }));
    fireEvent.change(screen.getByLabelText('Project brief editor'), {
      target: { value: 'New brief' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save brief' }));
    await waitFor(() => {
      const patch = state.calls.find((call) => call.url === 'overview' && call.method === 'PATCH');
      expect(patch).toBeDefined();
      const body = JSON.parse(String(patch?.body));
      expect(body.version).toBe(2);
      expect(body.brief_json.root.children[0].children[0].text).toBe('New brief');
    });
  });

  it('edits and deletes a status update with its version', async () => {
    const state = stubOverviewApi();
    renderOverview();
    await screen.findByText('Dependency slip');
    fireEvent.click(screen.getByRole('button', { name: 'Edit status update' }));
    fireEvent.change(screen.getByLabelText('Edit title'), { target: { value: 'Recovered' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => {
      const patch = state.calls.find((call) => call.url === 'update7' && call.method === 'PATCH');
      expect(patch).toBeDefined();
      expect(JSON.parse(String(patch?.body))).toMatchObject({ title: 'Recovered', version: 1 });
    });
    fireEvent.click(screen.getByRole('button', { name: 'Delete status update' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Delete update' }));
    await waitFor(() =>
      expect(state.calls.some((call) => call.url === 'update7' && call.method === 'DELETE')).toBe(
        true,
      ),
    );
  });

  it('edits its own discussion comment', async () => {
    const state = stubOverviewApi();
    renderOverview();
    await screen.findByText('Dependency slip');
    fireEvent.click(await screen.findByRole('button', { name: 'Edit comment' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Edit comment' }), {
      target: { value: 'Edited text' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => {
      const patch = state.calls.find((call) => call.url === 'comment21' && call.method === 'PATCH');
      expect(patch).toBeDefined();
      expect(String(patch?.body)).toContain('Edited text');
    });
  });

  it('stays read-only for an archived project', async () => {
    stubOverviewApi();
    renderOverview({ isArchived: true });
    await screen.findByText(/Ship the overview/);
    expect(screen.queryByRole('button', { name: /Edit brief/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Add link' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Post update' })).not.toBeInTheDocument();
  });

  it('shows a retryable error when the status stream fails', async () => {
    stubOverviewApi({ failUpdates: true });
    renderOverview();
    expect(
      await screen.findByText('Unable to load status updates', {}, { timeout: 10000 }),
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Try again/ })).toBeInTheDocument();
  });
  it('adds a resource and surfaces the server URL validation', async () => {
    const state = stubOverviewApi();
    renderOverview();
    await screen.findByText(/Ship the overview/);
    fireEvent.change(screen.getByLabelText('Label'), { target: { value: 'Handbook' } });
    fireEvent.change(screen.getByLabelText('URL'), {
      target: { value: 'javascript:alert(1)' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Add link' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Resource URL is invalid.');
    expect(state.calls.some((call) => call.url === 'resources')).toBe(true);
    fireEvent.change(screen.getByLabelText('URL'), {
      target: { value: 'https://example.com/handbook' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Add link' }));
    await waitFor(() => {
      const posted = state.calls.filter(
        (call) => call.url === 'resources' && call.method === 'POST',
      );
      expect(posted).toHaveLength(2);
      expect(posted[1].body).toBe(
        JSON.stringify({ label: 'Handbook', url: 'https://example.com/handbook' }),
      );
    });
  });

  it('posts a status update and refreshes the health chip', async () => {
    const state = stubOverviewApi();
    renderOverview();
    await screen.findByText(/Ship the overview/);
    fireEvent.change(screen.getByLabelText('Title'), {
      target: { value: 'Recovered' },
    });
    fireEvent.change(screen.getByLabelText('Health'), { target: { value: 'on_track' } });
    fireEvent.change(screen.getByLabelText('Status update body'), {
      target: { value: 'Back on track' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Post update' }));
    await waitFor(() => {
      const posted = state.calls.find((call) => call.url === 'updates' && call.method === 'POST');
      expect(posted).toBeDefined();
      expect(JSON.parse(String(posted?.body))).toMatchObject({
        state: 'on_track',
        title: 'Recovered',
      });
    });
    expect(await screen.findByText('Recovered')).toBeInTheDocument();
  });

  it('comments on a status update with the mention-capable editor', async () => {
    const state = stubOverviewApi();
    renderOverview();
    await screen.findByText(/Ship the overview/);
    await screen.findByText('Dependency slip');
    fireEvent.change(screen.getByLabelText('Comment on status update'), {
      target: { value: '@bob looks risky' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Comment' }));
    await waitFor(() => {
      const posted = state.calls.find((call) => call.url === 'comments' && call.method === 'POST');
      expect(posted).toBeDefined();
      expect(String(posted?.body)).toContain('@bob looks risky');
    });
  });

  it('has no serious axe violations', async () => {
    stubOverviewApi();
    const { container } = renderOverview();
    await screen.findByText(/Ship the overview/);
    await expectNoSeriousAxeViolations(container);
  });
});
