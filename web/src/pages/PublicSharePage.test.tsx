import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient } from '../api/hooks';
import { errorBody, installFetchStub, parseBody } from '../test/fetchStub';

const SHARE = {
  scope: 'project',
  project: { name: 'Alpha site', key: 'ALP', description: 'Client work.' },
  board: null,
  statuses: [],
  tasks: [
    {
      key: 'ALP-1',
      title: 'Visible task',
      status: 'Todo',
      status_category: 'todo',
      priority: 'none',
      due_date: null,
      assignee: null,
      is_completed: false,
      updated_at: '2026-01-01T00:00:00Z',
    },
  ],
  task: null,
  truncated: false,
};

function renderPage(entry = '/share/tok') {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('PublicSharePage', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('renders the sanitized read-only project view accessibly', async () => {
    installFetchStub({ '/public/shares/tok': () => ({ body: SHARE }) });
    const view = renderPage();
    expect(await screen.findByRole('heading', { name: 'Alpha site' })).toBeInTheDocument();
    expect(screen.getByText('Visible task')).toBeInTheDocument();
    expect(screen.getByText('ALP-1')).toBeInTheDocument();
    // The public payload carries no people or discussion.
    expect(screen.queryByText(/@/)).not.toBeInTheDocument();
    await expectNoSeriousAxeViolations(view.container);
  });

  it('prompts for a password, sends the unlock token in a header and then renders', async () => {
    const seen: Array<string | null> = [];
    installFetchStub({
      '/public/shares/protected/unlock': (init) => {
        const body = parseBody(init);
        return body.password === 'open sesame 42'
          ? { body: { unlock_token: 'unlock-1', expires_at: '2026-01-01T02:00:00Z' } }
          : {
              status: 403,
              body: errorBody('share_password_invalid', 'The password is incorrect.'),
            };
      },
      '/public/shares/protected': (init) => {
        const token = new Headers(init.headers).get('X-Share-Unlock');
        seen.push(token);
        return token === 'unlock-1'
          ? { body: SHARE }
          : { status: 401, body: errorBody('share_password_required', 'Protected.') };
      },
    });
    renderPage('/share/protected');
    const field = await screen.findByLabelText('Password');
    fireEvent.change(field, { target: { value: 'open sesame 42' } });
    fireEvent.click(screen.getByRole('button', { name: 'Unlock' }));
    expect(await screen.findByText('Visible task')).toBeInTheDocument();
    expect(seen).toContain('unlock-1');
    // The password itself never travels on the read request.
    expect(seen.every((value) => value === null || value === 'unlock-1')).toBe(true);
  });

  it('shows one unavailable state for unknown, revoked or expired links', async () => {
    installFetchStub({
      '/public/shares/gone': () => ({
        status: 404,
        body: errorBody('not_found', 'Share link not found.'),
      }),
    });
    renderPage('/share/gone');
    expect(await screen.findByText('This shared view is unavailable.')).toBeInTheDocument();
    expect(screen.getByText(/revoked or expired/)).toBeInTheDocument();
  });
});
