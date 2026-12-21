import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../api/hooks';
import { installFetchStub, parseBody, setCsrfCookie } from '../test/fetchStub';
import { AcceptInvitationPage, ForgotPasswordPage, UnsubscribePage } from './AccountEmailPages';

function renderAt(path: string, node: ReactNode) {
  render(
    <MemoryRouter initialEntries={[path]}>
      <QueryClientProvider client={createQueryClient()}>{node}</QueryClientProvider>
    </MemoryRouter>,
  );
}

describe('account email pages', () => {
  beforeEach(() => setCsrfCookie(null));
  afterEach(() => vi.unstubAllGlobals());

  it('unsubscribes with the footer token', async () => {
    let body: Record<string, unknown> | undefined;
    installFetchStub({
      '/notifications/unsubscribe': (init) => {
        body = parseBody(init);
        return { body: { unsubscribed: true } };
      },
    });
    // Fragment link (the form the backend emails): never sent to a server.
    renderAt('/unsubscribe#token=dnu_abc', <UnsubscribePage />);
    fireEvent.click(
      await screen.findByRole('button', { name: 'Unsubscribe from notification email' }),
    );
    await waitFor(() => expect(body).toEqual({ token: 'dnu_abc' }));
    expect(
      await screen.findByText(/no longer receive Dispatch notification email/),
    ).toBeInTheDocument();
  });

  it('forgot-password always shows the generic answer', async () => {
    let body: Record<string, unknown> | undefined;
    installFetchStub({
      '/auth/password-reset/request': (init) => {
        body = parseBody(init);
        return { body: { status: 'accepted' } };
      },
    });
    renderAt('/forgot-password', <ForgotPasswordPage />);
    fireEvent.change(screen.getByLabelText('Username or email'), {
      target: { value: 'alice@example.com' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Send reset link' }));
    await waitFor(() => expect(body).toEqual({ username_or_email: 'alice@example.com' }));
    expect(await screen.findByText(/If that account exists/)).toBeInTheDocument();
  });

  it('accepts an invitation with the emailed token', async () => {
    let body: Record<string, unknown> | undefined;
    installFetchStub({
      '/auth/invitation/accept': (init) => {
        body = parseBody(init);
        return { body: { status: 'password_set' } };
      },
    });
    renderAt('/accept-invitation?token=dna_xyz', <AcceptInvitationPage />);
    fireEvent.change(screen.getByLabelText('Choose a password'), {
      target: { value: 'A-very-long-invitation-password-1' },
    });
    fireEvent.change(screen.getByLabelText('Confirm password'), {
      target: { value: 'A-very-long-invitation-password-1' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Set password and continue' }));
    await waitFor(() =>
      expect(body).toEqual({ token: 'dna_xyz', password: 'A-very-long-invitation-password-1' }),
    );
    expect(await screen.findByText(/Your password is set/)).toBeInTheDocument();
  });
});
