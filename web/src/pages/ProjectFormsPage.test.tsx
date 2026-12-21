import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient } from '../api/hooks';
import { authRoutes, installFetchStub, makeUser, parseBody } from '../test/fetchStub';

const PROJECT = {
  id: 1,
  workspace_id: 2,
  name: 'Requests',
  slug: 'requests',
  key_prefix: 'REQ',
  description: null,
  is_archived: false,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  role: 'owner',
};

const FORM = {
  id: 5,
  project_id: 1,
  name: 'Bug intake',
  description: null,
  is_active: true,
  has_public_token: true,
  public_token_prefix: 'abcd1234',
  token_created_at: '2026-01-01T00:00:00Z',
  expires_at: null,
  submission_limit: null,
  submission_count: 1,
  confirmation_message: 'Got it!',
  redirect_url: null,
  default_title: null,
  default_description: null,
  default_priority: 'none',
  default_assignee_id: null,
  default_tag_ids: [],
  default_due_days: null,
  fields: [
    {
      id: 10,
      kind: 'title',
      custom_field_id: null,
      label: 'Title',
      help_text: null,
      is_required: true,
      position_key: 'a0',
      field_type: null,
      options: [],
    },
  ],
  created_by_id: 1,
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
};

function renderPage() {
  const captured: { patch?: Record<string, unknown> } = {};
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/projects/1/forms/5/submissions': () => ({ body: { items: [] } }),
    '/projects/1/forms/5/token': () => ({
      body: {
        public_token: 'brand-new-token-value',
        public_path: '/forms/brand-new-token-value',
        token_prefix: 'brand-ne',
        token_created_at: '2026-01-02T00:00:00Z',
      },
    }),
    '/projects/1/forms/5': (init) => {
      if ((init.method ?? 'GET') === 'PATCH') {
        captured.patch = parseBody(init);
        return { body: { ...FORM, ...captured.patch } };
      }
      return { body: FORM };
    },
    '/projects/1/forms': () => ({ body: { items: [FORM] } }),
    '/projects/1/custom-fields': () => ({ body: { items: [] } }),
    '/projects/1/members': () => ({ body: { items: [] } }),
    '/workspaces/2/tags': () => ({ body: { items: [] } }),
    '/projects/1': () => ({ body: PROJECT }),
  });
  const view = render(
    <MemoryRouter initialEntries={['/projects/1/forms']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
  return { captured, ...view };
}

describe('ProjectFormsPage', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.unstubAllGlobals());

  it('edits the builder and regenerates the public link once', async () => {
    const { captured } = renderPage();
    expect(await screen.findByText('Requests forms')).toBeInTheDocument();
    const nameInput = await screen.findByLabelText('Name');
    expect(screen.getAllByText('Bug intake').length).toBeGreaterThan(0);
    expect(screen.getByText('Never used')).toBeInTheDocument();

    fireEvent.change(nameInput, { target: { value: 'Bug reports' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save form' }));
    await waitFor(() => expect(captured.patch).toBeDefined());
    expect(captured.patch).toMatchObject({
      name: 'Bug reports',
      fields: [{ id: 10, kind: 'title', label: 'Title', is_required: true }],
    });

    fireEvent.click(screen.getByRole('button', { name: /Regenerate/ }));
    expect(await screen.findByDisplayValue(/brand-new-token-value/)).toBeInTheDocument();
  });

  it('has no serious axe violations', async () => {
    const { container } = renderPage();
    await screen.findByLabelText('Name');
    await expectNoSeriousAxeViolations(container);
  });
});
