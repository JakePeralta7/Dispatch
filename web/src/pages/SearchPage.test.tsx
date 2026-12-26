import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient, type SearchResultRead, type StatusSummary } from '../api/hooks';
import { authRoutes, installFetchStub, makeUser, setCsrfCookie } from '../test/fetchStub';

const TODO: StatusSummary = {
  id: 10,
  name: 'Todo',
  color: null,
  position_key: 'a',
  category: 'todo',
  wip_limit: null,
  is_default: true,
};

function makeResult(): SearchResultRead {
  return {
    task_id: 9,
    key: 'DSP-9',
    title: 'Fix the login bug',
    status: TODO,
    project_id: 3,
    project_name: 'Dispatch',
    project_key: 'DSP',
    matched_in: 'title',
  };
}

function renderAt(path: string) {
  installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/search': () => ({ body: { items: [makeResult()] } }),
    '/projects': () => ({ body: { items: [] } }),
    '/ws/tickets': () => ({ body: { ticket: 't', expires_in: 60 } }),
    '/activity': () => ({ body: { items: [] } }),
  });
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
}

describe('SearchPage and palette shortcut', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('searches and links results to the task deep link', async () => {
    renderAt('/search');
    const input = await screen.findByRole('textbox', { name: 'Search tasks' });
    fireEvent.change(input, { target: { value: 'login' } });
    const link = await screen.findByRole('link', { name: /Fix the login bug/ });
    expect(link).toHaveAttribute('href', '/projects/3?task=9');
  });

  it('opens the palette with Ctrl+K from the shell and closes it with Escape from the input', async () => {
    renderAt('/');
    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
    fireEvent.keyDown(document, { key: 'k', ctrlKey: true });
    const input = await screen.findByRole('textbox', { name: 'Search tasks' });
    expect(input).toBeInTheDocument();

    // Accepted shared AppLayout behavior: Ctrl+K inside a form field is
    // ignored, so it does not toggle the palette closed from its search input.
    input.focus();
    expect(input).toHaveFocus();
    fireEvent.keyDown(input, { key: 'k', ctrlKey: true });
    expect(screen.getByRole('textbox', { name: 'Search tasks' })).toBeInTheDocument();

    // Escape still dismisses the palette from the focused input.
    fireEvent.keyDown(input, { key: 'Escape' });
    await vi.waitFor(() => {
      expect(screen.queryByRole('textbox', { name: 'Search tasks' })).not.toBeInTheDocument();
    });
  });
});
