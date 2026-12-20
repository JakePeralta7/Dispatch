/**
 * ImportProjectDialog behaviour with the fetch stub: multipart fields,
 * dry-run preview rendering, real-import navigation, invalid previews and
 * RFC 9457 error display. No backend is involved.
 */

import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient, type ProjectRead, type WorkspaceRead } from '../api/hooks';
import type { ProjectImportRead } from '../api/project-import';
import { errorBody, installFetchStub, setCsrfCookie } from '../test/fetchStub';
import { ImportProjectDialog } from './ImportProjectDialog';

const WORKSPACES: WorkspaceRead[] = [
  {
    id: 1,
    name: 'Alpha Workspace',
    slug: 'alpha',
    description: null,
    role: 'member',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
  {
    id: 2,
    name: 'Read-only Workspace',
    slug: 'read-only',
    description: null,
    role: 'viewer',
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  },
];

const IMPORTED_PROJECT: ProjectRead = {
  id: 42,
  workspace_id: 1,
  name: 'Imported Project',
  slug: 'imported-project',
  key_prefix: 'IMP',
  description: null,
  is_archived: false,
  role: 'member',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function previewBody(overrides: Partial<ProjectImportRead> = {}): ProjectImportRead {
  return {
    dry_run: true,
    valid: true,
    project: null,
    counts: {
      statuses: 3,
      boards: 1,
      tasks: 2,
      subtasks: 1,
      tags_created: 1,
      tags_reused: 0,
      comments: 2,
      attachments: 1,
      relations: 1,
      watchers: 1,
    },
    warnings: [{ code: 'user_unmapped', message: 'Assignee bob was dropped (unmapped user).' }],
    errors: [],
    id_map: {
      statuses: { '10': 1 },
      boards: { '7': 1 },
      tasks: { '1': 11 },
      comments: {},
      attachments: {},
      tags: { '3': 2 },
      users: { '9': 1 },
      task_keys: { 'DSP-1': 'IMP-1' },
    },
    ...overrides,
  };
}

function exportFile(name = 'dispatch-export.json'): File {
  return new File([JSON.stringify({ format_version: '1.0.0' })], name, {
    type: 'application/json',
  });
}

function LocationProbe() {
  const location = useLocation();
  return <span data-testid="location">{location.pathname}</span>;
}

function renderDialog(workspaces: WorkspaceRead[] = WORKSPACES) {
  const onClose = vi.fn();
  const view = render(
    <MemoryRouter initialEntries={['/projects/1']}>
      <QueryClientProvider client={createQueryClient()}>
        <Routes>
          <Route
            path="/projects/1"
            element={
              <>
                <ImportProjectDialog workspaces={workspaces} onClose={onClose} />
                <LocationProbe />
              </>
            }
          />
          <Route path="/projects/:projectId" element={<LocationProbe />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
  return { ...view, onClose };
}

function selectFile(file: File) {
  // The Dialog portals outside the render container, so query the document.
  const input = document.querySelector('input[type="file"]');
  if (!(input instanceof HTMLInputElement)) throw new Error('file input not found');
  fireEvent.change(input, { target: { files: [file] } });
}

describe('ImportProjectDialog', () => {
  beforeEach(() => {
    setCsrfCookie('test-csrf');
  });
  afterEach(() => vi.unstubAllGlobals());

  it('previews with multipart fields and renders counts and warnings', async () => {
    const captured: FormData[] = [];
    installFetchStub({
      '/auth/csrf': () => ({ body: { csrf_token: 'test-csrf' } }),
      '/projects/import': (init) => {
        captured.push(init.body as FormData);
        return { body: previewBody() };
      },
    });
    renderDialog();
    selectFile(exportFile());
    fireEvent.change(screen.getByLabelText('User mapping (optional)'), {
      target: { value: '{"alice@example.com": "alice"}' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(captured).toHaveLength(1));
    const form = captured[0] as FormData;
    expect((form.get('file') as File).name).toBe('dispatch-export.json');
    expect(form.get('workspace_id')).toBe('1');
    expect(form.get('dry_run')).toBe('true');
    expect(form.get('user_map')).toBe('{"alice@example.com":"alice"}');

    expect(
      await screen.findByText('Preview ready. Nothing has been written yet.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Tasks: 2')).toBeInTheDocument();
    expect(screen.getByText('Subtasks: 1')).toBeInTheDocument();
    expect(screen.getByText(/Assignee bob was dropped/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Import' })).toBeEnabled();
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/1');
  });

  it('omits user_map when the field is empty', async () => {
    const captured: FormData[] = [];
    installFetchStub({
      '/projects/import': (init) => {
        captured.push(init.body as FormData);
        return { body: previewBody() };
      },
    });
    renderDialog();
    selectFile(exportFile());
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(captured).toHaveLength(1));
    expect((captured[0] as FormData).has('user_map')).toBe(false);
  });

  it('imports for real, closes the dialog and navigates to the new project', async () => {
    const captured: FormData[] = [];
    installFetchStub({
      '/projects/import': (init) => {
        captured.push(init.body as FormData);
        return {
          body: previewBody({ dry_run: false, project: IMPORTED_PROJECT }),
        };
      },
    });
    const { onClose } = renderDialog();
    selectFile(exportFile());
    fireEvent.click(screen.getByRole('button', { name: 'Import' }));

    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/projects/42'));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect((captured[0] as FormData).get('dry_run')).toBe('false');
  });

  it('keeps the dialog open and shows the problem detail on a 422', async () => {
    installFetchStub({
      '/projects/import': () => ({
        status: 422,
        body: errorBody('import_invalid', 'The export has 2 invalid rows.'),
      }),
    });
    const { onClose } = renderDialog();
    selectFile(exportFile());
    fireEvent.click(screen.getByRole('button', { name: 'Import' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('The export has 2 invalid rows.');
    expect(screen.getByRole('heading', { name: 'Import project' })).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/1');
  });

  it('disables Import when the preview reports errors', async () => {
    installFetchStub({
      '/projects/import': () => ({
        body: previewBody({
          valid: false,
          errors: [
            { code: 'task_parent_missing', message: 'Task DSP-2 references a missing parent.' },
          ],
        }),
      }),
    });
    renderDialog();
    selectFile(exportFile());
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));

    expect(await screen.findByText('Fix the errors below before importing.')).toBeInTheDocument();
    expect(screen.getByText(/missing parent/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Import' })).toBeDisabled();
  });

  it('rejects a malformed user map without calling the API', async () => {
    const fetchMock = installFetchStub({
      '/projects/import': () => ({ body: previewBody() }),
    });
    renderDialog();
    selectFile(exportFile());
    fireEvent.change(screen.getByLabelText('User mapping (optional)'), {
      target: { value: '{not json' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));

    expect(
      await screen.findByText(
        'Enter a JSON object mapping source users to target usernames or emails.',
      ),
    ).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('has no serious axe violations', async () => {
    installFetchStub({ '/projects/import': () => ({ body: previewBody() }) });
    renderDialog();
    expect(await screen.findByRole('heading', { name: 'Import project' })).toBeInTheDocument();
    await expectNoSeriousAxeViolations(document.body);
  });

  it('offers no import controls when every workspace is viewer-only', () => {
    renderDialog([WORKSPACES[1] as WorkspaceRead]);

    expect(screen.getByText('No workspace to import into')).toBeInTheDocument();
    expect(screen.queryByLabelText('Workspace')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Import' })).not.toBeInTheDocument();
  });
});
