/**
 * ImportProjectDialog behaviour with the fetch stub: multipart fields,
 * dry-run preview rendering, real-import navigation, invalid previews and
 * RFC 9457 error display. No backend is involved.
 */

import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { toast } from 'sonner';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient, type ProjectRead, type WorkspaceRead } from '../api/hooks';
import type { ProjectImportRead } from '../api/project-import';
import { errorBody, installFetchStub, jsonResponse, setCsrfCookie } from '../test/fetchStub';
import {
  autoMapping,
  columnMapPayload,
  ImportProjectDialog,
  parseCsvHeader,
} from './ImportProjectDialog';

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
  dependency_enforcement: 'warn',
  role: 'member',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function previewBody(overrides: Partial<ProjectImportRead> = {}): ProjectImportRead {
  return {
    dry_run: true,
    valid: true,
    source: 'dispatch',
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
      time_entries: 0,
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

interface DialogOptions {
  workspacesError?: Error | null;
  workspacesLoading?: boolean;
}

function renderDialog(workspaces: WorkspaceRead[] = WORKSPACES, options: DialogOptions = {}) {
  const onClose = vi.fn();
  const view = render(
    <MemoryRouter initialEntries={['/projects/1']}>
      <QueryClientProvider client={createQueryClient()}>
        <Routes>
          <Route
            path="/projects/1"
            element={
              <>
                <ImportProjectDialog
                  workspaces={workspaces}
                  workspacesError={options.workspacesError ?? null}
                  workspacesLoading={options.workspacesLoading ?? false}
                  onClose={onClose}
                />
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

function installPendingImport() {
  let resolveImport: (response: Response) => void = () => {};
  const importCalls: RequestInit[] = [];
  const fetchMock = vi.fn((url: string, init: RequestInit = {}) => {
    if (String(url).includes('/projects/import')) {
      importCalls.push(init);
      return new Promise<Response>((resolve) => {
        resolveImport = resolve;
      });
    }
    if (String(url).includes('/auth/csrf')) {
      return Promise.resolve(jsonResponse({ csrf_token: 'test-csrf' }));
    }
    return Promise.resolve(jsonResponse(errorBody('not_found', 'Not Found'), 404, 'Not Found'));
  });
  vi.stubGlobal('fetch', fetchMock);
  return {
    importCalls,
    resolve: () => resolveImport(jsonResponse(previewBody())),
  };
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
    expect(screen.queryByRole('option', { name: 'Read-only Workspace' })).not.toBeInTheDocument();
    await expectNoSeriousAxeViolations(document.body);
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
    const successSpy = vi.spyOn(toast, 'success');
    const { onClose } = renderDialog();
    selectFile(exportFile());
    fireEvent.click(screen.getByRole('button', { name: 'Import' }));

    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/projects/42'));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect((captured[0] as FormData).get('dry_run')).toBe('false');
    expect(successSpy).toHaveBeenCalledWith('Imported "Imported Project".');
    successSpy.mockRestore();
  });

  it('keeps the dialog open and shows the problem detail and field errors on a 422', async () => {
    installFetchStub({
      '/projects/import': () => ({
        status: 422,
        body: errorBody('import_invalid', 'The export has 2 invalid rows.', {
          file: [
            'task_parent_missing: Task DSP-2 references a missing parent.',
            'unknown_status: Status "Blocked" does not exist.',
          ],
        }),
      }),
    });
    const { onClose } = renderDialog();
    selectFile(exportFile());
    fireEvent.click(screen.getByRole('button', { name: 'Import' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('The export has 2 invalid rows.');
    expect(screen.getByText(/missing parent/)).toBeInTheDocument();
    expect(screen.getByText(/unknown_status/)).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Import project' })).toBeInTheDocument();
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByTestId('location')).toHaveTextContent('/projects/1');
    await expectNoSeriousAxeViolations(document.body);
  });

  it('shows the server 413 detail', async () => {
    installFetchStub({
      '/projects/import': () => ({
        status: 413,
        body: errorBody('file_too_large', 'The import file exceeds the 64 MiB limit.'),
      }),
    });
    renderDialog();
    selectFile(exportFile());
    fireEvent.click(screen.getByRole('button', { name: 'Import' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('exceeds the 64 MiB limit');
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

  it('shows a workspace load error instead of the form', () => {
    renderDialog(WORKSPACES, { workspacesError: new Error('boom') });
    expect(
      screen.getByText('Could not load your workspaces. Close this dialog and try again.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Preview' })).not.toBeInTheDocument();
  });

  it('rejects a non-JSON file without uploading', async () => {
    const fetchMock = installFetchStub({ '/projects/import': () => ({ body: previewBody() }) });
    renderDialog();
    selectFile(new File(['hello'], 'notes.txt', { type: 'text/plain' }));
    expect(
      await screen.findByText('Only Dispatch JSON exports (.json) are supported for this source.'),
    ).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Preview' })).toBeDisabled();
  });

  it('rejects an oversize file before upload', async () => {
    const fetchMock = installFetchStub({ '/projects/import': () => ({ body: previewBody() }) });
    renderDialog();
    const oversize = exportFile('oversize.json');
    Object.defineProperty(oversize, 'size', { value: 64 * 1024 * 1024 + 1 });
    selectFile(oversize);
    expect(
      await screen.findByText('The import file exceeds the 64 MiB limit.'),
    ).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it.each([
    ['a numeric value', '{"alice": 1}'],
    ['an array value', '{"alice": ["bob"]}'],
    ['a null value', '{"alice": null}'],
    ['a blank value', '{"alice": "   "}'],
  ])('rejects a user map with %s', async (_label, value) => {
    const fetchMock = installFetchStub({ '/projects/import': () => ({ body: previewBody() }) });
    renderDialog();
    selectFile(exportFile());
    fireEvent.change(screen.getByLabelText('User mapping (optional)'), { target: { value } });
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(
      await screen.findByText(
        'Enter a JSON object mapping source users to target usernames or emails.',
      ),
    ).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('trims user map values before sending', async () => {
    const captured: FormData[] = [];
    installFetchStub({
      '/projects/import': (init) => {
        captured.push(init.body as FormData);
        return { body: previewBody() };
      },
    });
    renderDialog();
    selectFile(exportFile());
    fireEvent.change(screen.getByLabelText('User mapping (optional)'), {
      target: { value: '{"alice@example.com": "  alice  "}' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await waitFor(() => expect(captured).toHaveLength(1));
    expect((captured[0] as FormData).get('user_map')).toBe('{"alice@example.com":"alice"}');
  });

  it('clears the preview when the user map, workspace or file changes', async () => {
    installFetchStub({ '/projects/import': () => ({ body: previewBody() }) });
    const memberWorkspaces: WorkspaceRead[] = [
      WORKSPACES[0] as WorkspaceRead,
      { ...(WORKSPACES[0] as WorkspaceRead), id: 3, name: 'Beta Workspace', slug: 'beta' },
    ];
    renderDialog(memberWorkspaces);
    selectFile(exportFile());
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByTestId('import-preview')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('User mapping (optional)'), {
      target: { value: '{"alice": "bob"}' },
    });
    expect(screen.queryByTestId('import-preview')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByTestId('import-preview')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Workspace'), { target: { value: '3' } });
    expect(screen.queryByTestId('import-preview')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    expect(await screen.findByTestId('import-preview')).toBeInTheDocument();
    selectFile(exportFile('other-export.json'));
    expect(screen.queryByTestId('import-preview')).not.toBeInTheDocument();
  });

  it('disables inputs while pending and ignores a second submit', async () => {
    const pendingImport = installPendingImport();
    renderDialog();
    selectFile(exportFile());
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    await waitFor(() => expect(pendingImport.importCalls).toHaveLength(1));

    expect(screen.getByLabelText('User mapping (optional)')).toBeDisabled();
    expect(screen.getByLabelText('Workspace')).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));
    fireEvent.click(screen.getByRole('button', { name: 'Import' }));
    expect(pendingImport.importCalls).toHaveLength(1);

    pendingImport.resolve();
    expect(
      await screen.findByText('Preview ready. Nothing has been written yet.'),
    ).toBeInTheDocument();
  });
});

describe('CSV import mapping', () => {
  beforeEach(() => {
    setCsrfCookie('test-csrf');
  });
  afterEach(() => vi.unstubAllGlobals());

  function csvFile(name = 'export.csv', body = 'Task,State\nHello,Doing\n'): File {
    return new File([body], name, { type: 'text/csv' });
  }

  it('reads CSV headers and pre-fills the mapping from common names', async () => {
    installFetchStub({ '/projects/import': () => ({ body: previewBody() }) });
    renderDialog();
    fireEvent.change(screen.getByLabelText('Source'), { target: { value: 'csv' } });
    selectFile(csvFile());
    expect(await screen.findByLabelText('Title (required)')).toBeInTheDocument();
    expect(screen.getByLabelText('Title (required)')).toHaveValue('Task');
    expect(screen.getByLabelText('Status')).toHaveValue('State');
    expect(screen.getByLabelText('Project name (optional)')).toBeInTheDocument();
  });

  it('sends source, column_map and project_name on preview', async () => {
    const captured: FormData[] = [];
    installFetchStub({
      '/projects/import': (init) => {
        captured.push(init.body as FormData);
        return { body: previewBody({ source: 'csv', mapping: { title: 'Task' } }) };
      },
    });
    renderDialog();
    fireEvent.change(screen.getByLabelText('Source'), { target: { value: 'csv' } });
    selectFile(csvFile());
    fireEvent.change(await screen.findByLabelText('Project name (optional)'), {
      target: { value: 'CSV Project' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));

    await waitFor(() => expect(captured).toHaveLength(1));
    const form = captured[0] as FormData;
    expect(form.get('source')).toBe('csv');
    expect(JSON.parse(form.get('column_map') as string)).toEqual({
      title: 'Task',
      status: 'State',
    });
    expect(form.get('project_name')).toBe('CSV Project');
  });

  it('does not let an explicit "Not mapped" title bypass the guard', async () => {
    installFetchStub({ '/projects/import': () => ({ body: previewBody() }) });
    renderDialog();
    fireEvent.change(screen.getByLabelText('Source'), { target: { value: 'csv' } });
    selectFile(csvFile());
    const title = await screen.findByLabelText('Title (required)');
    expect(title).toHaveValue('Task');
    fireEvent.change(title, { target: { value: '' } });

    expect(screen.getByText('Map a column to Title before previewing.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Preview' })).toBeDisabled();
  });

  it('requires a title mapping before previewing', async () => {
    const fetchMock = installFetchStub({ '/projects/import': () => ({ body: previewBody() }) });
    renderDialog();
    fireEvent.change(screen.getByLabelText('Source'), { target: { value: 'csv' } });
    selectFile(csvFile('export.csv', 'Foo,Bar\nA,B\n'));

    expect(await screen.findByText('Map a column to Title before previewing.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Preview' })).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('renders per-row errors from the preview', async () => {
    installFetchStub({
      '/projects/import': () => ({
        body: previewBody({
          valid: false,
          errors: [
            {
              code: 'row_missing_title',
              message: 'The title column is empty; the row was skipped.',
              row: 3,
            },
          ],
        }),
      }),
    });
    renderDialog();
    selectFile(exportFile());
    fireEvent.click(screen.getByRole('button', { name: 'Preview' }));

    expect(await screen.findByText(/The title column is empty/)).toHaveTextContent('Row 3:');
    expect(screen.getByRole('button', { name: 'Import' })).toBeDisabled();
  });

  it('parses quoted headers with the detected delimiter', () => {
    expect(parseCsvHeader('"Name, full";Status;Owner\nA;Todo;x')).toEqual([
      'Name, full',
      'Status',
      'Owner',
    ]);
    expect(parseCsvHeader('a,b\n1,2')).toEqual(['a', 'b']);
  });

  it('auto-maps aliases without reusing one column for two fields', () => {
    const mapping = autoMapping(['Name', 'Status']);
    expect(mapping.title).toBe('Name');
    expect(mapping.status).toBe('Status');
    expect(columnMapPayload({ ...mapping, comment: '' })).not.toHaveProperty('comment');
  });
});
