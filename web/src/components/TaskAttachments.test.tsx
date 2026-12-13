/**
 * TaskAttachments behaviour with the fetch stub plus an injected fake
 * uploader (the seam that keeps jsdom XHR out of these tests): list
 * rendering, drop-to-upload with progress plumbing, and delete confirm.
 */

import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { AttachmentRead, TaskRead } from '../api/hooks';
import { createQueryClient } from '../api/hooks';
import { installFetchStub, makeUser, setCsrfCookie } from '../test/fetchStub';
import { AttachmentCount } from './board/taskBits';
import { formatBytes, TaskAttachments } from './TaskAttachments';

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
  items: AttachmentRead[];
  deleteCalls: number;
}

function stubAttachmentsApi(initial: AttachmentRead[]) {
  const state: StubState = { items: [...initial], deleteCalls: 0 };
  installFetchStub({
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': () => ({ body: makeUser() }),
    '/attachments': (init) => {
      if ((init.method ?? 'GET') === 'DELETE') {
        state.deleteCalls += 1;
        state.items = [];
        return { status: 204, body: {} };
      }
      return { body: { items: state.items } };
    },
  });
  return state;
}

function renderSection(
  props: Partial<{
    readOnly: boolean;
    meId: number | null;
    myRole: string | null;
    uploader: Parameters<typeof TaskAttachments>[0]['uploader'];
  }> = {},
) {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <TaskAttachments
        taskId={42}
        projectId={1}
        readOnly={props.readOnly ?? false}
        meId={props.meId === undefined ? 1 : props.meId}
        myRole={props.myRole === undefined ? 'member' : props.myRole}
        uploader={props.uploader}
      />
    </QueryClientProvider>,
  );
}

describe('TaskAttachments', () => {
  beforeEach(() => {
    setCsrfCookie('test-csrf');
  });
  afterEach(() => vi.unstubAllGlobals());

  it('renders the list with size, uploader, download link, own-only delete', async () => {
    stubAttachmentsApi([
      makeAttachment(),
      makeAttachment({
        id: 8,
        filename: 'pic.png',
        content_type: 'image/png',
        size_bytes: 1024,
        uploaded_by: 2,
        uploader: { id: 2, username: 'mina', display_name: 'Mina Park' },
      }),
    ]);
    renderSection();

    const download = await screen.findByRole('link', { name: 'Download notes.txt' });
    expect(download).toHaveAttribute('href', '/api/v1/attachments/7/download');
    expect(screen.getByText('2 KiB')).toBeInTheDocument();
    expect(screen.getByText('Alice Admin')).toBeInTheDocument();
    expect(screen.getByText('Mina Park')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Delete attachment notes.txt' })).toBeInTheDocument();
    // Another member's file: visible/downloadable, but no delete affordance.
    expect(screen.getByRole('link', { name: 'Download pic.png' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Delete attachment pic.png' })).toBeNull();
  });

  it('drop calls the injected uploader with progress and shows the new file', async () => {
    const state = stubAttachmentsApi([]);
    const progressSeen: number[] = [];
    const uploader = vi.fn(
      async (args: { file: File; onProgress?: (fraction: number) => void }) => {
        args.onProgress?.(0.5);
        args.onProgress?.(1);
        progressSeen.push(0.5, 1);
        const created = makeAttachment({
          id: 9,
          filename: args.file.name,
          size_bytes: args.file.size,
        });
        state.items = [...state.items, created];
        return created;
      },
    );
    renderSection({ uploader });
    expect(await screen.findByText('No attachments yet.')).toBeInTheDocument();

    const zone = screen.getByText('Drop files here or click to browse').closest('label');
    if (!zone) throw new Error('drop zone label not found');
    const file = new File(['hello'], 'dropped.txt', { type: 'text/plain' });
    fireEvent.drop(zone, { dataTransfer: { files: [file] } });

    await waitFor(() => expect(uploader).toHaveBeenCalledTimes(1));
    expect(uploader).toHaveBeenCalledWith(expect.objectContaining({ taskId: 42, file }));
    expect(progressSeen).toEqual([0.5, 1]);
    expect(await screen.findByRole('link', { name: 'Download dropped.txt' })).toBeInTheDocument();
  });

  it('delete requires the confirm dialog, then calls DELETE once', async () => {
    const state = stubAttachmentsApi([makeAttachment()]);
    renderSection();
    fireEvent.click(await screen.findByRole('button', { name: 'Delete attachment notes.txt' }));

    expect(await screen.findByText(/will be removed from this task/)).toBeInTheDocument();
    expect(state.deleteCalls).toBe(0);

    fireEvent.click(screen.getByRole('button', { name: 'Delete attachment' }));
    await waitFor(() => expect(state.deleteCalls).toBe(1));
    expect(await screen.findByText('No attachments yet.')).toBeInTheDocument();
  });

  it('read-only hides the drop zone but still lists files', async () => {
    stubAttachmentsApi([makeAttachment()]);
    renderSection({ readOnly: true, meId: 2, myRole: 'viewer' });

    expect(await screen.findByRole('link', { name: 'Download notes.txt' })).toBeInTheDocument();
    expect(screen.queryByText('Drop files here or click to browse')).toBeNull();
  });
});

describe('formatBytes', () => {
  it('humanises common sizes', () => {
    expect(formatBytes(0)).toBe('0 B');
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(2048)).toBe('2 KiB');
    expect(formatBytes(1536)).toBe('1.5 KiB');
    expect(formatBytes(1024 * 1024)).toBe('1 MiB');
  });
});

describe('AttachmentCount (board card fragment)', () => {
  function taskWithCount(count: number): TaskRead {
    return { attachment_count: count } as unknown as TaskRead;
  }

  it('shows paperclip + count only when positive', () => {
    const withFiles = render(<AttachmentCount task={taskWithCount(3)} />);
    expect(withFiles.container.textContent).toContain('3');
    expect(withFiles.container.querySelector('svg')).not.toBeNull();
    withFiles.unmount();

    const empty = render(<AttachmentCount task={taskWithCount(0)} />);
    expect(empty.container.textContent).toBe('');
  });
});
