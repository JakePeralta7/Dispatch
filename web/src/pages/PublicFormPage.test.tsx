import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient } from '../api/hooks';
import { errorBody, installFetchStub } from '../test/fetchStub';

const PUBLIC_FORM = {
  name: 'Bug intake',
  description: 'Tell us what broke.',
  confirmation_message: 'Got it!',
  fields: [
    {
      id: 1,
      kind: 'title',
      label: 'Title',
      help_text: 'Short summary',
      is_required: true,
      field_type: null,
      options: [],
    },
    {
      id: 2,
      kind: 'custom_field',
      label: 'Severity',
      help_text: null,
      is_required: false,
      field_type: 'single_select',
      options: [
        { id: 'low', label: 'Low', color: null },
        { id: 'high', label: 'High', color: null },
      ],
    },
  ],
};

function renderPage() {
  const captured: { values?: string } = {};
  installFetchStub({
    '/public/forms/pub-token': (init) => {
      if ((init.method ?? 'GET') === 'POST') {
        const body = init.body as FormData;
        captured.values = String(body.get('values'));
        return {
          status: 201,
          body: {
            submitted: true,
            confirmation_message: 'Got it!',
            redirect_url: null,
          },
        };
      }
      return { body: PUBLIC_FORM };
    },
  });
  const view = render(
    <MemoryRouter initialEntries={['/forms/pub-token']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
  return { captured, ...view };
}

describe('PublicFormPage', () => {
  beforeEach(() => localStorage.clear());
  afterEach(() => vi.unstubAllGlobals());

  it('renders the sanitized form and submits multipart answers', async () => {
    const { captured } = renderPage();
    expect(await screen.findByText('Bug intake')).toBeInTheDocument();
    expect(screen.getByText('Tell us what broke.')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Title/), {
      target: { value: 'Export is broken' },
    });
    fireEvent.change(screen.getByLabelText('Severity'), { target: { value: 'high' } });
    fireEvent.click(screen.getByRole('button', { name: 'Submit' }));

    expect(await screen.findByText('Got it!')).toBeInTheDocument();
    await waitFor(() => expect(captured.values).toBeDefined());
    expect(JSON.parse(captured.values ?? '[]')).toEqual([
      { field_id: 1, value: 'Export is broken' },
      { field_id: 2, value: 'high' },
    ]);
  });

  it('shows the generic unavailable state for a revoked token', async () => {
    installFetchStub({
      '/public/forms/gone': () => ({
        status: 404,
        body: errorBody('not_found', 'Form not found.'),
      }),
    });
    render(
      <MemoryRouter initialEntries={['/forms/gone']}>
        <ReactRouterUiProvider>
          <QueryClientProvider client={createQueryClient()}>
            <App />
          </QueryClientProvider>
        </ReactRouterUiProvider>
      </MemoryRouter>,
    );
    expect(await screen.findByText('This form is unavailable.')).toBeInTheDocument();
    expect(screen.getByText(/revoked or expired/)).toBeInTheDocument();
  });

  it('renders hostile labels as text, never as markup', async () => {
    const hostile = '<img src=x onerror="window.__xss=1">';
    installFetchStub({
      '/public/forms/xss': () => ({
        body: {
          ...PUBLIC_FORM,
          fields: [
            {
              id: 3,
              kind: 'title',
              label: hostile,
              help_text: null,
              is_required: false,
              field_type: null,
              options: [],
            },
          ],
        },
      }),
    });
    const { container } = render(
      <MemoryRouter initialEntries={['/forms/xss']}>
        <ReactRouterUiProvider>
          <QueryClientProvider client={createQueryClient()}>
            <App />
          </QueryClientProvider>
        </ReactRouterUiProvider>
      </MemoryRouter>,
    );
    expect(await screen.findByText(hostile)).toBeInTheDocument();
    expect(container.querySelector('img')).toBeNull();
  });

  it('has no serious axe violations', async () => {
    const { container } = renderPage();
    await screen.findByText('Bug intake');
    await expectNoSeriousAxeViolations(container);
  });
});
