import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { type ApiTokenRead, createQueryClient } from '../api/hooks';
import {
  authRoutes,
  installFetchStub,
  makeUser,
  parseBody,
  setCsrfCookie,
} from '../test/fetchStub';

function makeToken(overrides: Partial<ApiTokenRead> = {}): ApiTokenRead {
  return {
    id: 4,
    name: 'CI pipeline',
    scopes: ['read'],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    last_used_at: '2026-01-02T00:00:00Z',
    expires_at: null,
    revoked_at: null,
    age_days: 0,
    days_until_expiry: null,
    rotation_due: false,
    rotation_reasons: [],
    ...overrides,
  };
}

function renderTokens(tokenItems: ApiTokenRead[] = [makeToken()]) {
  const captured: { createBody?: Record<string, unknown>; revokedIds: number[] } = {
    revokedIds: [],
  };
  const fetchMock = installFetchStub({
    ...authRoutes(() => ({ body: makeUser() })),
    '/auth/tokens': (init, url) => {
      const method = init.method ?? 'GET';
      if (method === 'POST') {
        captured.createBody = parseBody(init);
        return {
          status: 201,
          body: { ...makeToken({ id: 7, name: 'Fresh token' }), token: 'dsp_secret-once-only' },
        };
      }
      if (method === 'DELETE') {
        const match = /\/auth\/tokens\/(\d+)$/.exec(url);
        if (match) captured.revokedIds.push(Number(match[1]));
        return { status: 204, body: {} };
      }
      const revoked = new Set(captured.revokedIds);
      return {
        body: {
          items: tokenItems.map((token) =>
            revoked.has(token.id) ? { ...token, revoked_at: '2026-01-03T00:00:00Z' } : token,
          ),
        },
      };
    },
  });
  render(
    <MemoryRouter initialEntries={['/settings/tokens']}>
      <ReactRouterUiProvider>
        <QueryClientProvider client={createQueryClient()}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </MemoryRouter>,
  );
  return { captured, fetchMock };
}

describe('TokensPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('shows the plaintext once, then hides it on dismiss', async () => {
    const { captured } = renderTokens();
    expect(await screen.findByText('CI pipeline')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Fresh token' } });
    fireEvent.click(screen.getByRole('button', { name: 'Create token' }));

    expect(await screen.findByText('dsp_secret-once-only')).toBeInTheDocument();
    expect(captured.createBody).toEqual({ name: 'Fresh token', scopes: ['read'] });

    fireEvent.click(screen.getByRole('button', { name: /saved it/ }));
    await waitFor(() => {
      expect(screen.queryByText('dsp_secret-once-only')).not.toBeInTheDocument();
    });
  });

  it('renders revoked tokens as Revoked with no Revoke button (fix round 1)', async () => {
    renderTokens([makeToken({ revoked_at: '2026-01-03T00:00:00Z' })]);
    expect(await screen.findByText('CI pipeline')).toBeInTheDocument();
    expect(screen.getByText('Revoked')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Revoke CI pipeline' })).not.toBeInTheDocument();
  });

  it('revokes a token behind the confirmation dialog and shows it as revoked', async () => {
    const { captured, fetchMock } = renderTokens();
    expect(await screen.findByText('CI pipeline')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Revoke CI pipeline' }));
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    fireEvent.click(await screen.findByRole('button', { name: 'Revoke token' }));

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(captured.revokedIds).toEqual([4]);
    expect(await screen.findByText('Revoked')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Revoke CI pipeline' })).not.toBeInTheDocument();
    const deleteCalls = fetchMock.mock.calls.filter(
      ([url, init]) => String(url).endsWith('/auth/tokens/4') && init?.method === 'DELETE',
    );
    expect(deleteCalls).toHaveLength(1);
  });

  it('shows a rotation-due warning badge for an aged token (D9)', async () => {
    renderTokens([
      makeToken({ rotation_due: true, rotation_reasons: ['age_exceeded'], age_days: 120 }),
    ]);
    expect(await screen.findByText('Rotation due — 120 days old')).toBeInTheDocument();
  });

  it('shows the expiring-soon reason in the rotation badge (D9)', async () => {
    renderTokens([
      makeToken({
        rotation_due: true,
        rotation_reasons: ['expiring_soon'],
        age_days: 10,
        days_until_expiry: 6,
      }),
    ]);
    expect(await screen.findByText('Rotation due — expires in 6 days')).toBeInTheDocument();
  });

  it('shows no rotation badge for a young token or a revoked due token (D9)', async () => {
    renderTokens();
    expect(await screen.findByText('CI pipeline')).toBeInTheDocument();
    expect(screen.queryByText(/Rotation due/)).not.toBeInTheDocument();
  });

  it('does not badge a revoked token as rotation-due (D9)', async () => {
    renderTokens([
      makeToken({
        revoked_at: '2026-01-03T00:00:00Z',
        rotation_due: true,
        rotation_reasons: ['age_exceeded'],
        age_days: 120,
      }),
    ]);
    expect(await screen.findByText('Revoked')).toBeInTheDocument();
    expect(screen.queryByText(/Rotation due/)).not.toBeInTheDocument();
  });
});
