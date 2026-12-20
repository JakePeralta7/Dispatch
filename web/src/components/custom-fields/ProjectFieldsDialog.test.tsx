import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  type CustomFieldRead,
  createQueryClient,
  type ProjectCustomFieldRead,
} from '../../api/hooks';
import { installFetchStub, parseBody, setCsrfCookie } from '../../test/fetchStub';
import { ProjectFieldsDialog } from './ProjectFieldsDialog';

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

const LIBRARY_FIELD: CustomFieldRead = {
  id: 3,
  workspace_id: 1,
  name: 'Environment',
  field_type: 'single_select',
  description: null,
  options: [{ id: 'prod', label: 'Production', color: null }],
  is_archived: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

const ENABLED_FIELD: CustomFieldRead = {
  ...LIBRARY_FIELD,
  id: 5,
  name: 'Notes',
  field_type: 'text',
  options: [],
};

const PROJECT_FIELD: ProjectCustomFieldRead = {
  project_id: 1,
  field: ENABLED_FIELD,
  is_required: false,
  default_value: null,
  position_key: 'a',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function stubDialogApi(projectFields: ProjectCustomFieldRead[] = [PROJECT_FIELD]) {
  const captured: {
    enableBody?: Record<string, unknown>;
    patchBody?: Record<string, unknown>;
    deletedUrl?: string;
  } = {};
  installFetchStub({
    '/custom-fields': (init, url) => {
      const method = init.method ?? 'GET';
      if (url.includes('/workspaces/')) {
        if (method === 'PATCH') {
          captured.patchBody = parseBody(init);
          return { body: LIBRARY_FIELD };
        }
        if (method === 'DELETE') {
          captured.deletedUrl = url;
          return { status: 204, body: {} };
        }
        return { body: { items: [LIBRARY_FIELD] } };
      }
      if (method === 'POST') {
        captured.enableBody = parseBody(init);
        return { status: 201, body: { ...PROJECT_FIELD, field: LIBRARY_FIELD } };
      }
      if (method === 'PATCH') {
        captured.patchBody = parseBody(init);
        return { body: PROJECT_FIELD };
      }
      if (method === 'DELETE') {
        captured.deletedUrl = url;
        return { status: 204, body: {} };
      }
      return { body: { items: projectFields } };
    },
  });
  return captured;
}

function renderDialog() {
  return render(
    <QueryClientProvider client={createQueryClient()}>
      <ProjectFieldsDialog
        projectId={1}
        workspaceId={1}
        projectRole="admin"
        workspaceRole="admin"
        onClose={() => undefined}
      />
    </QueryClientProvider>,
  );
}

describe('ProjectFieldsDialog', () => {
  beforeEach(() => setCsrfCookie('test-csrf'));
  afterEach(() => vi.unstubAllGlobals());

  it('lists enabled fields and enables a library field', async () => {
    const captured = stubDialogApi();
    renderDialog();

    expect(await screen.findByText('Notes')).toBeInTheDocument();
    const select = await screen.findByLabelText('Enable a library field');
    fireEvent.change(select, { target: { value: String(LIBRARY_FIELD.id) } });
    fireEvent.click(screen.getByRole('button', { name: 'Enable field' }));

    await waitFor(() =>
      expect(captured.enableBody).toEqual({ field_id: LIBRARY_FIELD.id, is_required: false }),
    );
  });

  it('archives a library field after confirmation-free patch', async () => {
    const captured = stubDialogApi();
    renderDialog();

    await screen.findByText('Environment');
    fireEvent.click(screen.getByRole('button', { name: 'Archive' }));

    await waitFor(() => expect(captured.patchBody).toEqual({ is_archived: true }));
  });

  it('reorders an enabled field with the anchor patch', async () => {
    const second: ProjectCustomFieldRead = {
      ...PROJECT_FIELD,
      field: { ...ENABLED_FIELD, id: 6, name: 'Stage' },
      position_key: 'b',
    };
    const captured = stubDialogApi([PROJECT_FIELD, second]);
    renderDialog();

    await screen.findByText('Stage');
    fireEvent.click(screen.getByRole('button', { name: 'Move Stage up' }));

    await waitFor(() => expect(captured.patchBody).toEqual({ before_field_id: 5 }));
  });

  it('edits a library definition name through the inline editor', async () => {
    const captured = stubDialogApi();
    renderDialog();

    await screen.findByText('Environment');
    fireEvent.click(screen.getByRole('button', { name: 'Edit library field Environment' }));
    const group = await screen.findByRole('group', { name: 'Edit field definition' });
    fireEvent.change(within(group).getByLabelText('Name'), {
      target: { value: 'Environment v2' },
    });
    fireEvent.click(within(group).getByRole('button', { name: 'Save definition' }));

    await waitFor(() => expect(captured.patchBody).toMatchObject({ name: 'Environment v2' }));
  });

  it('disables an enabled field only after the confirm dialog', async () => {
    const captured = stubDialogApi();
    renderDialog();

    await screen.findByText('Notes');
    fireEvent.click(screen.getByRole('button', { name: 'Disable' }));
    expect(await screen.findByText('Disable Notes?')).toBeInTheDocument();
    expect(captured.deletedUrl).toBeUndefined();

    fireEvent.click(screen.getByRole('button', { name: 'Disable field' }));
    await waitFor(() => expect(captured.deletedUrl).toContain('/projects/1/custom-fields/5'));
  });
});
