import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createQueryClient } from '../api/hooks';
import { authRoutes, installFetchStub, makeUser } from '../test/fetchStub';
import { SecurityAuditPage } from './SecurityAuditPage';

function renderAudit() {
  return render(
    <MemoryRouter initialEntries={['/security-audit']}>
      <QueryClientProvider client={createQueryClient()}>
        <Routes>
          <Route path="/" element={<h1>Home</h1>} />
          <Route path="/security-audit" element={<SecurityAuditPage />} />
        </Routes>
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

const event = {
  id: 7,
  created_at: '2026-12-21T10:00:00Z',
  event_type: 'auth.login',
  outcome: 'failure',
  user_id: null,
  actor_id: null,
  ip_address: '127.0.0.1',
  user_agent: 'test',
  request_id: 'req-1',
  detail: { reason: 'invalid_credentials' },
};

describe('SecurityAuditPage', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('renders events for an admin and sends the applied filters', async () => {
    const urls: string[] = [];
    installFetchStub({
      ...authRoutes(() => ({ body: makeUser({ is_instance_admin: true }) })),
      '/admin/security-events': (_init, url) => {
        urls.push(String(url));
        return { body: { items: [event], next_before_id: null } };
      },
    });
    renderAudit();

    expect((await screen.findAllByText('auth.login')).length).toBeGreaterThan(0);
    expect(screen.getByText('failure')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Event type'), {
      target: { value: 'auth.login' },
    });
    fireEvent.change(screen.getByLabelText('Actor id'), { target: { value: '3' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
    const filtered = urls.some(
      (url) => url.includes('event_type=auth.login') && url.includes('actor_id=3'),
    );
    expect(filtered).toBe(true);
  });

  it('has no serious axe violations', async () => {
    installFetchStub({
      ...authRoutes(() => ({ body: makeUser({ is_instance_admin: true }) })),
      '/admin/security-events': () => ({ body: { items: [event], next_before_id: null } }),
    });
    renderAudit();
    await screen.findAllByText('auth.login');
    await expectNoSeriousAxeViolations(document.body);
  });

  it('redirects a non-admin away from the audit page', async () => {
    installFetchStub({
      ...authRoutes(() => ({ body: makeUser({ is_instance_admin: false }) })),
      '/admin/security-events': () => ({ body: { items: [], next_before_id: null } }),
    });
    renderAudit();
    expect(await screen.findByRole('heading', { name: 'Home' })).toBeInTheDocument();
  });
});
