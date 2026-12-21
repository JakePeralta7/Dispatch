import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../api/hooks';
import { authRoutes, installFetchStub, makeUser, setCsrfCookie } from '../test/fetchStub';
import { SecurityPage } from './SecurityPage';

function renderSecurity() {
  setCsrfCookie('test-csrf');
  return render(
    <MemoryRouter>
      <QueryClientProvider client={createQueryClient()}>
        <SecurityPage />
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
});