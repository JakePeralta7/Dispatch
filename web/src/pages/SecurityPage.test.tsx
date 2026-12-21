import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../api/hooks';
import { authRoutes, installFetchStub, makeUser, setCsrfCookie } from '../test/fetchStub';
import { SecurityPage } from './SecurityPage';

function renderSecurity() {
  setCsrfCookie('test-csrf');
  return render(
    <MemoryRouter initialEntries={['/settings/security']}>
      <QueryClientProvider client={createQueryClient()}>
        <Routes>
          <Route path="/settings/security" element={<SecurityPage />} />
          <Route path="/login" element={<h1>Login page</h1>} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

const baseMfa = {
  enabled: false,
  required: false,
  setup_required: false,
  pending_challenge: false,
  grace_expires_at: null,
  recovery_codes_remaining: 0,
};

describe('SecurityPage', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('enrolls MFA and shows recovery codes once', async () => {
    installFetchStub({
      ...authRoutes(() => ({ body: makeUser() })),
      '/auth/mfa/enroll/verify': () => ({
        body: { enabled: true, recovery_codes: ['AAAAA-BBBBB', 'CCCCC-DDDDD'] },
      }),
      '/auth/mfa/enroll': () => ({
        body: { secret: 'JBSWY3DPEHPK3PXP', provisioning_uri: 'otpauth://totp/x?secret=y' },
      }),
      '/auth/mfa': () => ({ body: baseMfa }),
      '/auth/sessions': () => ({
        body: { items: [{ id: 1, is_current: true, mfa_verified: true }] },
      }),
    });
    renderSecurity();

    fireEvent.click(await screen.findByRole('button', { name: 'Set up MFA' }));
    expect(await screen.findByText('JBSWY3DPEHPK3PXP')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Authentication code'), {
      target: { value: '123456' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Enable MFA' }));
    expect(await screen.findByText(/AAAAA-BBBBB/)).toBeInTheDocument();
  });

  it('has no serious axe violations', async () => {
    installFetchStub({
      ...authRoutes(() => ({ body: makeUser() })),
      '/auth/mfa': () => ({ body: baseMfa }),
      '/auth/sessions': () => ({ body: { items: [] } }),
    });
    renderSecurity();
    await screen.findByRole('heading', { name: 'Multi-factor authentication' });
    await expectNoSeriousAxeViolations(document.body);
  });

  it('lists sessions and revokes the others after confirmation', async () => {
    let revokeOthersCalled = false;
    installFetchStub({
      ...authRoutes(() => ({ body: makeUser() })),
      '/auth/sessions/revoke-others': () => {
        revokeOthersCalled = true;
        return { body: {} };
      },
      '/auth/mfa': () => ({ body: baseMfa }),
      '/auth/sessions': () => ({
        body: {
          items: [
            { id: 2, is_current: false, mfa_verified: true },
            { id: 1, is_current: true, mfa_verified: true },
          ],
        },
      }),
    });
    renderSecurity();

    expect(await screen.findByText('#2')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Revoke other sessions' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Revoke' }));
    await waitFor(() => expect(revokeOthersCalled).toBe(true));
  });

  it('regenerates recovery codes and disables MFA for an enabled account', async () => {
    let disabled = false;
    installFetchStub({
      ...authRoutes(() => ({ body: makeUser() })),
      '/auth/mfa/recovery-codes': () => ({ body: { recovery_codes: ['NEWAA-BBBBB'] } }),
      '/auth/mfa/disable': () => {
        disabled = true;
        return { body: {} };
      },
      '/auth/mfa': () => ({
        body: { ...baseMfa, enabled: true, recovery_codes_remaining: 9 },
      }),
      '/auth/sessions': () => ({ body: { items: [] } }),
    });
    renderSecurity();

    fireEvent.change(await screen.findByLabelText('Password'), {
      target: { value: 'some-password-12345' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Regenerate recovery codes' }));
    expect(await screen.findByText(/NEWAA-BBBBB/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'I have saved my codes' }));

    fireEvent.change(await screen.findByLabelText('Password to disable MFA'), {
      target: { value: 'some-password-12345' },
    });
    fireEvent.change(screen.getByLabelText('Current code'), {
      target: { value: '123456' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Disable MFA' }));
    await waitFor(() => expect(disabled).toBe(true));
  });

  it('asks SSO-only accounts for a code instead of a password', async () => {
    let regenerated = false;
    installFetchStub({
      ...authRoutes(() => ({ body: makeUser({ has_password: false }) })),
      '/auth/mfa/recovery-codes': () => {
        regenerated = true;
        return { body: { recovery_codes: ['SSOAA-BBBBB'] } };
      },
      '/auth/mfa': () => ({
        body: { ...baseMfa, enabled: true, recovery_codes_remaining: 9 },
      }),
      '/auth/sessions': () => ({ body: { items: [] } }),
    });
    renderSecurity();

    expect(await screen.findByLabelText('Authentication code')).toBeInTheDocument();
    expect(screen.queryByLabelText('Password')).toBeNull();
    fireEvent.change(screen.getByLabelText('Authentication code'), {
      target: { value: 'ABCDE-FGHIJ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Regenerate recovery codes' }));
    await waitFor(() => expect(regenerated).toBe(true));
  });

  it('returns to the login page after revoking the current session', async () => {
    installFetchStub({
      ...authRoutes(() => ({ body: makeUser() })),
      '/auth/mfa': () => ({ body: baseMfa }),
      '/auth/sessions/1': () => ({ body: {} }),
      '/auth/sessions': () => ({
        body: {
          items: [
            {
              id: 1,
              is_current: true,
              mfa_verified: true,
              created_at: '2026-01-01T00:00:00Z',
              last_seen_at: '2026-01-01T00:00:00Z',
              expires_at: '2026-01-08T00:00:00Z',
              ip_address: null,
              user_agent: null,
            },
          ],
        },
      }),
    });
    renderSecurity();

    fireEvent.click(await screen.findByRole('button', { name: 'Revoke session 1' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Revoke' }));
    expect(await screen.findByRole('heading', { name: 'Login page' })).toBeInTheDocument();
  });
});
