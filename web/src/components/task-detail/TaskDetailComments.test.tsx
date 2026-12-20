/**
 * TaskDetailComments behaviour: thread grouping, resolve filter, reaction
 * toggling, resolve/reopen and per-comment attachments. The Lexical editor is
 * stubbed (same seam the TaskDetail section tests use) so the test stays on
 * the comment UI, not on editor internals.
 */
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AttachmentRead, CommentRead, ProjectMemberRead } from '../../api/hooks';
import { createQueryClient } from '../../api/hooks';
import type { AttachmentUploader } from '../../api/upload';
import { authRoutes, installFetchStub, makeUser, setCsrfCookie } from '../../test/fetchStub';
import { TaskDetailComments } from './TaskDetailComments';
import { useTaskDrafts } from './useTaskDrafts';

vi.mock('../RichTextEditor', async () => {
  const actual = await vi.importActual<typeof import('../RichTextEditor')>('../RichTextEditor');
  return {
    ...actual,
    RichTextEditor: ({
      ariaLabel,
      placeholder,
      onChange,
    }: {
      ariaLabel?: string;
      placeholder?: string;
      onChange?: (json: unknown) => void;
    }) => (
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
                    children: [
                      {
                        type: 'paragraph',
                        children: [{ type: 'text', text }],
                      },
                    ],
                  },
                },
          );
        }}
      />
    ),
  };
});

const MEMBERS: ProjectMemberRead[] = [
  {
    user_id: 1,
    username: 'alice',
    display_name: 'Alice Admin',
    role: 'member',
    created_at: '2026-01-01T00:00:00Z',
  },
];

function makeComment(overrides: Partial<CommentRead> = {}): CommentRead {
  return {
    id: 1,
    task_id: 42,
    author_id: 2,
    author: { id: 2, username: 'bob', display_name: 'Bob Builder' },
    parent_comment_id: null,
    body_json: null,
    body_text: 'Hello thread',
    edited_at: null,
    resolved_at: null,
    resolved_by_id: null,
    resolved_by: null,
    reactions: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

function makeAttachment(overrides: Partial<AttachmentRead> = {}): AttachmentRead {
  return {
    id: 7,
    task_id: 42,
    comment_id: null,
    uploaded_by: 1,
    uploader: { id: 1, username: 'alice', display_name: 'Alice Admin' },
    filename: 'notes.txt',
    content_type: 'text/plain',
    size_bytes: 2048,
    sha256: '0'.repeat(64),
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  };
}

interface StubState {
  comments: CommentRead[];
  attachments: AttachmentRead[];
  calls: { method: string; url: string; body: unknown }[];
}

function stubCommentsApi(comments: CommentRead[], attachments: AttachmentRead[] = []) {
  const state: StubState = { comments, attachments, calls: [] };
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/tasks/42/comments': (init, url) => {
      state.calls.push({
        method: init.method ?? 'GET',
        url: '/tasks/42/comments',
        body: init.body,
      });
      if ((init.method ?? 'GET') !== 'GET') {
        return { status: 201, body: makeComment({ id: 99, body_text: 'posted' }) };
      }
      // Mirror the server: `resolved` filters top-level threads and their replies.
      const resolvedParam = new URL(url, 'http://localhost').searchParams.get('resolved');
      if (resolvedParam === null) return { body: { items: state.comments } };
      const matching = new Set(
        state.comments
          .filter(
            (comment) =>
              comment.parent_comment_id === null &&
              (comment.resolved_at !== null) === (resolvedParam === 'true'),
          )
          .map((comment) => comment.id),
      );
      return {
        body: {
          items: state.comments.filter((comment) =>
            comment.parent_comment_id === null
              ? matching.has(comment.id)
              : matching.has(comment.parent_comment_id),
          ),
        },
      };
    },
    '/tasks/42/attachments': () => ({ body: { items: state.attachments } }),
    '/comments/1/reactions': (init) => {
      state.calls.push({
        method: init.method ?? 'GET',
        url: '/comments/1/reactions',
        body: init.body,
      });
      if ((init.method ?? 'GET') === 'DELETE') return { status: 204, body: {} };
      return { body: { emoji: '👍', count: 1, reacted_by_me: true } };
    },
    '/comments/1/resolve': (init) => {
      state.calls.push({ method: init.method ?? 'GET', url: '/comments/1/resolve', body: null });
      return { body: makeComment({ resolved_at: '2026-01-02T00:00:00Z' }) };
    },
    '/comments/1/unresolve': (init) => {
      state.calls.push({ method: init.method ?? 'GET', url: '/comments/1/unresolve', body: null });
      return { body: makeComment({ resolved_at: null }) };
    },
    '/comments/1': (init) => {
      state.calls.push({ method: init.method ?? 'GET', url: '/comments/1', body: init.body });
      return { body: makeComment({ body_text: 'Edited' }) };
    },
    '/projects/1/members': () => ({ body: { items: MEMBERS } }),
    // Keep the bare task route last: suffix matching would swallow the
    // /tasks/42/comments and /tasks/42/attachments routes above it.
    '/tasks/42': () => ({ body: { id: 42, project_id: 1 } }),
  });
  return state;
}

function Harness({ uploader }: { uploader?: AttachmentUploader }) {
  // The real drafts hook (no detail) gives stateful editing fields, so
  // clicking Edit actually opens the inline editor.
  const drafts = useTaskDrafts(undefined);
  return (
    <TaskDetailComments taskId={42} readOnly={false} meId={1} drafts={drafts} uploader={uploader} />
  );
}

function renderComments(uploader?: AttachmentUploader) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <Harness uploader={uploader} />
    </QueryClientProvider>,
  );
}

describe('TaskDetailComments', () => {
  beforeEach(() => setCsrfCookie('test-csrf'));
  afterEach(() => vi.unstubAllGlobals());

  it('groups replies under their thread and filters by resolved state', async () => {
    const parent = makeComment({ id: 1, body_text: 'Open thread' });
    const reply = makeComment({
      id: 2,
      parent_comment_id: 1,
      body_text: 'A reply',
    });
    const resolved = makeComment({
      id: 3,
      body_text: 'Resolved thread',
      resolved_at: '2026-01-02T00:00:00Z',
      resolved_by_id: 1,
      resolved_by: { id: 1, username: 'alice', display_name: 'Alice Admin' },
    });
    stubCommentsApi([parent, reply, resolved]);
    renderComments();

    expect(await screen.findByText('Open thread')).toBeInTheDocument();
    expect(screen.getByText('A reply')).toBeInTheDocument();
    expect(screen.getByText('Resolved thread')).toBeInTheDocument();
    expect(screen.getByText(/Resolved by Alice Admin/)).toBeInTheDocument();

    // The filter is a server query parameter, so the refetch is async.
    fireEvent.click(screen.getByRole('button', { name: 'Open' }));
    await waitFor(() => expect(screen.getByText('Open thread')).toBeInTheDocument());
    expect(screen.queryByText('Resolved thread')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Resolved' }));
    await waitFor(() => expect(screen.getByText('Resolved thread')).toBeInTheDocument());
    expect(screen.queryByText('Open thread')).toBeNull();
    expect(screen.queryByText('A reply')).toBeNull();
  });

  it('toggles a reaction through the reaction endpoint', async () => {
    const state = stubCommentsApi([
      makeComment({ reactions: [{ emoji: '👍', count: 1, reacted_by_me: false }] }),
    ]);
    renderComments();

    fireEvent.click(await screen.findByRole('button', { name: /Reaction 👍 \(1\)/ }));
    await waitFor(() =>
      expect(state.calls).toContainEqual({
        method: 'POST',
        url: '/comments/1/reactions',
        body: JSON.stringify({ emoji: '👍' }),
      }),
    );
  });

  it('resolves a thread through the resolve endpoint', async () => {
    const state = stubCommentsApi([makeComment()]);
    renderComments();

    fireEvent.click(await screen.findByRole('button', { name: 'Resolve thread' }));
    await waitFor(() =>
      expect(state.calls).toContainEqual({
        method: 'POST',
        url: '/comments/1/resolve',
        body: null,
      }),
    );
  });

  it('shows only comment-scoped attachments with an upload control', async () => {
    stubCommentsApi(
      [makeComment()],
      [
        makeAttachment({ id: 7, comment_id: 1, filename: 'thread-notes.txt' }),
        makeAttachment({ id: 8, comment_id: null, filename: 'task-level.txt' }),
      ],
    );
    renderComments();

    expect(
      await screen.findByRole('link', { name: 'Download thread-notes.txt' }),
    ).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Download task-level.txt' })).toBeNull();
    expect(screen.getByLabelText('Attach a file to comment 1')).toBeInTheDocument();
  });

  it('opens a reply composer under the thread', async () => {
    stubCommentsApi([makeComment()]);
    renderComments();

    fireEvent.click(await screen.findByRole('button', { name: 'Reply to comment by Bob Builder' }));
    expect(screen.getByRole('button', { name: 'Post reply' })).toBeInTheDocument();
  });

  it('posts a reply with the parent comment id', async () => {
    const state = stubCommentsApi([makeComment()]);
    renderComments();

    fireEvent.click(await screen.findByRole('button', { name: 'Reply to comment by Bob Builder' }));
    fireEvent.change(screen.getByLabelText('Reply body'), { target: { value: 'A reply' } });
    fireEvent.click(screen.getByRole('button', { name: 'Post reply' }));

    await waitFor(() => {
      const call = state.calls.find(
        (entry) => entry.method === 'POST' && entry.url === '/tasks/42/comments',
      );
      expect(call).toBeDefined();
      expect(JSON.parse(String(call?.body))).toEqual({
        body_json: {
          root: {
            type: 'root',
            children: [{ type: 'paragraph', children: [{ type: 'text', text: 'A reply' }] }],
          },
        },
        parent_comment_id: 1,
      });
    });
  });

  it('removes an existing reaction through the reaction endpoint', async () => {
    const state = stubCommentsApi([
      makeComment({ reactions: [{ emoji: '👍', count: 1, reacted_by_me: true }] }),
    ]);
    renderComments();

    fireEvent.click(await screen.findByRole('button', { name: /Reaction 👍 \(1\)/ }));
    await waitFor(() =>
      expect(state.calls).toContainEqual({
        method: 'DELETE',
        url: '/comments/1/reactions',
        body: undefined,
      }),
    );
  });

  it('reopens a resolved thread', async () => {
    const state = stubCommentsApi([
      makeComment({
        resolved_at: '2026-01-02T00:00:00Z',
        resolved_by_id: 1,
        resolved_by: { id: 1, username: 'alice', display_name: 'Alice Admin' },
      }),
    ]);
    renderComments();

    fireEvent.click(await screen.findByRole('button', { name: 'Reopen thread' }));
    await waitFor(() =>
      expect(state.calls).toContainEqual({
        method: 'POST',
        url: '/comments/1/unresolve',
        body: null,
      }),
    );
  });

  it('edits an own comment through the comment endpoint', async () => {
    const state = stubCommentsApi([
      makeComment({
        author_id: 1,
        author: { id: 1, username: 'alice', display_name: 'Alice Admin' },
      }),
    ]);
    renderComments();

    fireEvent.click(await screen.findByRole('button', { name: 'Edit comment by Alice Admin' }));
    fireEvent.change(screen.getByLabelText('Edit comment'), { target: { value: 'Edited body' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save comment' }));

    await waitFor(() => {
      const call = state.calls.find(
        (entry) => entry.method === 'PATCH' && entry.url === '/comments/1',
      );
      expect(call).toBeDefined();
      expect(JSON.parse(String(call?.body))).toEqual({
        body_json: {
          root: {
            type: 'root',
            children: [{ type: 'paragraph', children: [{ type: 'text', text: 'Edited body' }] }],
          },
        },
      });
    });
  });

  it('uploads a file attached to the comment through the injected uploader', async () => {
    stubCommentsApi([makeComment()]);
    const uploader = vi.fn(async (_args: Parameters<AttachmentUploader>[0]) =>
      makeAttachment({ id: 9, comment_id: 1 }),
    );
    renderComments(uploader);

    const input = await screen.findByLabelText('Attach a file to comment 1');
    fireEvent.change(input, {
      target: { files: [new File(['hello'], 'hello.txt', { type: 'text/plain' })] },
    });
    await waitFor(() => expect(uploader).toHaveBeenCalledTimes(1));
    expect(uploader.mock.calls[0]?.[0]).toMatchObject({ commentId: 1 });
  });
});
