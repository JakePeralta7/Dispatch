import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient, type SearchResultRead, type StatusSummary } from '../api/hooks';
import { installFetchStub, setCsrfCookie } from '../test/fetchStub';
import { SearchPalette } from './SearchPalette';

const TODO: StatusSummary = {
  id: 10,
  name: 'Todo',
  color: null,
  position_key: 'a',
  category: 'todo',
  wip_limit: null,
  is_default: true,
};

function makeResult(overrides: Partial<SearchResultRead> = {}): SearchResultRead {
  return {
    task_id: 9,
    key: 'DSP-9',
    title: 'Fix the login bug',
    status: TODO,
    project_id: 3,
    project_name: 'Dispatch',
    project_key: 'DSP',
    matched_in: 'title',
    ...overrides,
  };
}

function LocationProbe() {
  const location = useLocation();
  return <output data-testid="location">{`${location.pathname}${location.search}`}</output>;
}

function renderPalette() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <QueryClientProvider client={createQueryClient()}>
        <Routes>
          <Route
            path="/"
            element={
              <>
                <SearchPalette open onClose={() => {}} />
                <LocationProbe />
              </>
            }
          />
          <Route path="/projects/:projectId" element={<LocationProbe />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

describe('SearchPalette', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('navigates to the project task deep link on Enter', async () => {
    installFetchStub({
      '/search': () => ({ body: { items: [makeResult()] } }),
    });
    renderPalette();

    const input = await screen.findByRole('textbox', { name: 'Search tasks' });
    fireEvent.change(input, { target: { value: 'login' } });
    const link = await screen.findByRole('link', { name: /Fix the login bug/ });
    expect(link).toHaveAttribute('href', '/projects/3?task=9');

    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/projects/3?task=9'),
    );
  });

  it('clicking a result navigates to the same deep link', async () => {
    installFetchStub({
      '/search': () => ({
        body: { items: [makeResult({ task_id: 12, key: 'DSP-12', title: 'Twelve' })] },
      }),
    });
    renderPalette();

    const input = await screen.findByRole('textbox', { name: 'Search tasks' });
    fireEvent.change(input, { target: { value: 'DSP-12' } });
    fireEvent.click(await screen.findByRole('link', { name: /Twelve/ }));
    await waitFor(() =>
      expect(screen.getByTestId('location')).toHaveTextContent('/projects/3?task=12'),
    );
  });
});
