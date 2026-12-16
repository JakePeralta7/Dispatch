import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { createQueryClient, type User } from '../api/hooks';
import {
  errorBody,
  installFetchStub,
  makeUser,
  parseBody,
  type StubHandler,
  setCsrfCookie,
} from '../test/fetchStub';

const admin: User = makeUser({ id: 1, username: 'alice', display_name: 'Alice Admin' });
const member: User = makeUser({
  id: 2,
  username: 'bob',
  display_name: 'Bob Member',
  is_instance_admin: false,
});

function field(overrides: Record<string, unknown>): Record<string, unknown> {
  return {
    description: 'Setting description.',
    options: null,
    min: null,
    max: null,
    default: '',
    restart_required: false,
    secret: false,
    configured: false,
    ...overrides,
  };
}

const sections = [
  {
    id: 'general',
    title: 'General',
    description: 'Runtime logging and documentation controls.',
    fields: [
      field({
        key: 'log_level',
        label: 'Log level',
        type: 'enum',
        options: ['debug', 'info', 'warning', 'error', 'critical'],
        default: 'info',
        restart_required: true,
        description:
          'Minimum level for structured application logs. Restart the app process to apply.',
      }),
      field({
        key: 'enable_docs',
        label: 'Serve API documentation',
        type: 'boolean',
        default: false,
        restart_required: true,
      }),
    ],
  },
  {
    id: 'oidc',
    title: 'Single sign-on',
    description: 'Optional OpenID Connect single sign-on.',
    fields: [
      field({
        key: 'oidc_enabled',
        label: 'Enable single sign-on',
        type: 'boolean',
        default: false,
      }),
      field({
        key: 'oidc_issuer_url',
        label: 'Issuer URL',
        type: 'string',
        default: '',
      }),
      field({
        key: 'oidc_client_id',
        label: 'Client ID',
        type: 'string',
        default: '',
      }),
      field({
        key: 'oidc_client_secret',
        label: 'Client secret',
        type: 'string',
        default: '',
        secret: true,
        description: 'Confidential-client secret. Write-only: stored encrypted and never returned.',
      }),
      field({
        key: 'oidc_redirect_uri',
        label: 'Redirect URI',
        type: 'string',
        default: '',
      }),
    ],
  },
  {
    id: 'network',
    title: 'Network and cookies',
    description: 'Request-time proxy trust and secure-cookie posture.',
    fields: [
      field({
        key: 'trusted_proxies',
        label: 'Trusted proxies',
        type: 'list',
        default: [],
        description: 'Reverse proxy addresses/CIDRs.',
      }),
      field({
        key: 'cookie_secure',
        label: 'Secure cookies',
        type: 'boolean',
        default: false,
      }),
    ],
  },
  {
    id: 'attachments',
    title: 'Attachments',
    description: 'Attachment upload limits.',
    fields: [
      field({
        key: 'attachment_max_bytes',
        label: 'Maximum upload size (bytes)',
        type: 'integer',
        default: 26214400,
        min: 1,
      }),
    ],
  },
  {
    id: 'retention',
    title: 'Retention',
    description: 'Finite-retention sweep scheduling and bounds.',
    fields: [
      field({
        key: 'retention_enabled',
        label: 'Enable retention sweeps',
        type: 'boolean',
        default: true,
        restart_required: true,
      }),
      field({
        key: 'retention_activity_days',
        label: 'Activity retention (days)',
        type: 'integer',
        default: 90,
        min: 0,
        restart_required: true,
      }),
      field({
        key: 'retention_interval_seconds',
        label: 'Sweep interval (seconds)',
        type: 'integer',
        default: 900,
        min: 1,
        restart_required: true,
      }),
      field({
        key: 'retention_batch_size',
        label: 'Batch size',
        type: 'integer',
        default: 500,
        min: 1,
        restart_required: true,
      }),
      field({
        key: 'retention_max_per_run',
        label: 'Maximum rows per tick',
        type: 'integer',
        default: 5000,
        min: 1,
        restart_required: true,
      }),
    ],
  },
];

function makeSettings(
  options: { revision?: number; values?: Record<string, unknown>; secretConfigured?: boolean } = {},
) {
  const { revision = 1, values = {}, secretConfigured = true } = options;
  const merged: Record<string, unknown> = {
    log_level: 'info',
    enable_docs: false,
    oidc_enabled: false,
    oidc_issuer_url: '',
    oidc_client_id: '',
    oidc_redirect_uri: '',
    trusted_proxies: [],
    cookie_secure: false,
    attachment_max_bytes: 26214400,
    retention_enabled: true,
    retention_activity_days: 90,
    retention_interval_seconds: 900,
    retention_batch_size: 500,
    retention_max_per_run: 5000,
    oidc_client_secret_configured: secretConfigured,
    ...values,
  };
  const configured = Boolean(merged.oidc_client_secret_configured);
  return {
    revision,
    sections: sections.map((section) => ({
      ...section,
      fields: section.fields.map((entry) =>
        entry.key === 'oidc_client_secret' ? { ...entry, configured } : entry,
      ),
    })),
    values: merged,
  };
}

function makeUpdateOut(
  input: { revision: number; values?: Record<string, unknown>; secretConfigured?: boolean },
  restartRequired: string[] = [],
) {
  return { ...makeSettings(input), restart_required: restartRequired };
}

function renderAt(path = '/settings') {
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

function stubSettings(
  me: User,
  handlers: {
    get?: (init: RequestInit) => { status?: number; body: unknown };
    put?: (init: RequestInit) => { status?: number; body: unknown };
  } = {},
) {
  const getHandler: StubHandler = (init) => {
    if ((init.method ?? 'GET').toUpperCase() === 'PUT') {
      return handlers.put ? handlers.put(init) : { body: makeUpdateOut({ revision: 2 }) };
    }
    return handlers.get ? handlers.get(init) : { body: makeSettings() };
  };
  const fetchMock = installFetchStub({
    '/setup/status': () => ({ body: { needs_admin: false, setup_completed: true } }),
    '/auth/csrf': () => {
      setCsrfCookie('test-csrf');
      return { body: { csrf_token: 'test-csrf' } };
    },
    '/auth/me': () => ({ body: me }),
    '/settings': getHandler,
  });
  return fetchMock;
}

function callsTo(fetchMock: ReturnType<typeof installFetchStub>, method: string) {
  return fetchMock.mock.calls.filter(([url, init]) => {
    const callMethod = ((init as RequestInit | undefined)?.method ?? 'GET').toUpperCase();
    return String(url).includes('/api/v1/settings') && callMethod === method;
  });
}

describe('SettingsPage', () => {
  beforeEach(() => {
    setCsrfCookie(null);
    localStorage.clear();
  });
  afterEach(() => vi.unstubAllGlobals());

  it('loads grouped settings for an admin, shows the nav item, and never renders a secret', async () => {
    stubSettings(admin);
    renderAt();

    await screen.findByLabelText('Log level');
    expect(screen.getByRole('heading', { name: 'Settings' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute('href', '/settings');
    expect(screen.getByRole('heading', { name: 'General' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Single sign-on' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Network and cookies' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Attachments' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Retention' })).toBeInTheDocument();

    expect(screen.getByLabelText('Log level')).toHaveValue('info');
    expect(screen.getByLabelText('Maximum upload size (bytes)')).toHaveValue(26214400);
    expect(screen.getByLabelText('Client secret')).toHaveValue('');
    expect(screen.getByText('Configured')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Discard changes' })).toBeDisabled();
  });

  it('redirects non-admins away without calling the settings endpoint or showing the nav item', async () => {
    const fetchMock = stubSettings(member);
    renderAt();

    expect(await screen.findByRole('heading', { name: 'My Projects' })).toBeInTheDocument();
    expect(callsTo(fetchMock, 'GET')).toHaveLength(0);
    expect(screen.queryByRole('link', { name: 'Settings' })).not.toBeInTheDocument();
  });

  it('tracks dirty fields and saves only changed values with the loaded revision', async () => {
    let putPayload: Record<string, unknown> | undefined;
    let putHeaders: Headers | undefined;
    const fetchMock = stubSettings(admin, {
      put: (init) => {
        putPayload = parseBody(init);
        putHeaders = new Headers(init.headers);
        return {
          body: makeUpdateOut(
            {
              revision: 2,
              values: {
                log_level: 'debug',
                enable_docs: true,
                trusted_proxies: ['203.0.113.0/24'],
                attachment_max_bytes: 52428800,
              },
            },
            ['log_level', 'enable_docs'],
          ),
        };
      },
    });
    renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });
    fireEvent.click(screen.getByRole('switch', { name: 'Serve API documentation' }));
    fireEvent.change(screen.getByLabelText('Trusted proxies'), {
      target: { value: '203.0.113.0/24' },
    });
    fireEvent.change(screen.getByLabelText('Maximum upload size (bytes)'), {
      target: { value: '52428800' },
    });

    expect(screen.getAllByText('Unsaved changes').length).toBeGreaterThan(0);
    const save = screen.getByRole('button', { name: 'Save changes' });
    expect(save).toBeEnabled();
    fireEvent.click(save);

    await waitFor(() => expect(putPayload).toBeDefined());
    expect(callsTo(fetchMock, 'PUT')).toHaveLength(1);
    expect(putPayload).toEqual({
      expected_revision: 1,
      values: {
        log_level: 'debug',
        enable_docs: true,
        trusted_proxies: ['203.0.113.0/24'],
        attachment_max_bytes: 52428800,
      },
    });
    expect(putPayload?.values).not.toHaveProperty('oidc_issuer_url');
    expect(putPayload?.values).not.toHaveProperty('oidc_client_secret');
    expect(putHeaders?.get('X-CSRF-Token')).toBe('test-csrf');

    expect(
      await screen.findByText(/Restart the Dispatch app process to apply/),
    ).toBeInTheDocument();
    expect(screen.getByText(/Log level, Serve API documentation/)).toBeInTheDocument();
    expect(screen.getByLabelText('Log level')).toHaveValue('debug');
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    expect(screen.queryByText('Unsaved changes')).not.toBeInTheDocument();
  });

  it('discards unsaved field and secret edits back to the loaded snapshot', async () => {
    stubSettings(admin);
    renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'error' } });
    fireEvent.change(screen.getByLabelText('Client secret'), {
      target: { value: 'typed-secret-123' },
    });
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();
    expect(screen.getAllByText('Unsaved changes').length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));

    expect(screen.getByLabelText('Log level')).toHaveValue('info');
    expect(screen.getByLabelText('Client secret')).toHaveValue('');
    expect(screen.getByText('Configured')).toBeInTheDocument();
    expect(screen.queryByText('Unsaved changes')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
  });

  it('renders server field validation in an accessible summary and inline errors', async () => {
    stubSettings(admin, {
      put: () => ({
        status: 422,
        body: errorBody('validation_error', 'Request validation failed.', {
          oidc_issuer_url: ['must be an absolute http(s) URL'],
        }),
      }),
    });
    renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Issuer URL'), { target: { value: 'not-a-url' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    const matches = await screen.findAllByText('must be an absolute http(s) URL');
    expect(matches.length).toBeGreaterThanOrEqual(2);
    const summaryHeading = await screen.findByText('Please fix the following problem');
    const summary = summaryHeading.closest('[role="alert"]');
    expect(summary).not.toBeNull();
    expect(summary).toHaveFocus();
    expect(
      within(summary as HTMLElement).getByRole('link', { name: 'must be an absolute http(s) URL' }),
    ).toHaveAttribute('href', '#setting-oidc_issuer_url');
    expect(screen.getByLabelText('Issuer URL')).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByLabelText('Issuer URL')).toHaveValue('not-a-url');
  });

  it('keeps stored secrets write-only: blank omits, non-empty replaces, Clear sends null', async () => {
    const payloads: Record<string, unknown>[] = [];
    stubSettings(admin, {
      put: (init) => {
        const payload = parseBody(init);
        payloads.push(payload);
        const values = payload.values as Record<string, unknown>;
        const hasClear = values.oidc_client_secret === null;
        const hasSet = typeof values.oidc_client_secret === 'string';
        const nextSecretConfigured = hasClear ? false : hasSet || true;
        return {
          body: makeUpdateOut(
            {
              revision: 1 + payloads.length,
              values: {
                ...(hasSet ? { oidc_client_secret_configured: true } : {}),
                ...(hasClear ? { oidc_client_secret_configured: false } : {}),
              },
              secretConfigured: nextSecretConfigured,
            },
            [],
          ),
        };
      },
    });
    renderAt();

    await screen.findByLabelText('Log level');
    expect(screen.getByLabelText('Client secret')).toHaveValue('');
    expect(screen.getByText('Configured')).toBeInTheDocument();

    // Editing a non-secret field leaves the stored secret untouched (omitted).
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(payloads).toHaveLength(1));
    expect(payloads[0]?.values).toEqual({ log_level: 'debug' });
    expect(payloads[0]?.values).not.toHaveProperty('oidc_client_secret');
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled(),
    );

    // Typing a new secret replaces it and leaves local state immediately.
    const replacement = 'replacement-oidc-secret-value-123';
    fireEvent.change(screen.getByLabelText('Client secret'), { target: { value: replacement } });
    expect(screen.getByText('Will replace on save')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(screen.getByLabelText('Client secret')).toHaveValue('');
    await waitFor(() => expect(payloads).toHaveLength(2));
    const secondPayload = payloads[1];
    if (!secondPayload) throw new Error('missing second payload');
    expect((secondPayload.values as Record<string, unknown>).oidc_client_secret).toBe(replacement);
    expect(screen.queryByText(replacement)).not.toBeInTheDocument();
    expect(screen.getByText('Configured')).toBeInTheDocument();

    // Clear requires the explicit action and sends JSON null on save.
    fireEvent.click(screen.getByRole('button', { name: 'Clear secret' }));
    expect(screen.getByText('Will clear on save')).toBeInTheDocument();
    expect(screen.getByLabelText('Client secret')).toBeDisabled();
    expect(screen.getByLabelText('Client secret')).toHaveValue('');
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(payloads).toHaveLength(3));
    expect(payloads[2]?.values).toEqual({ oidc_client_secret: null });
    expect(await screen.findByText('Not configured')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Clear secret' })).not.toBeInTheDocument();
  });

  it('maps a missing encryption key error to the secret field without echoing the secret', async () => {
    const typedSecret = 'secret-typed-before-key-error';
    stubSettings(admin, {
      put: () => ({
        status: 503,
        body: errorBody('settings_key_missing', 'Settings encryption key is not configured.', {
          oidc_client_secret: [
            'Settings encryption key DISPATCH_SETTINGS_KEY is not configured on the server; secrets cannot be saved or cleared.',
          ],
        }),
      }),
    });
    renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Client secret'), { target: { value: typedSecret } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(
      await screen.findAllByText(
        'Settings encryption key DISPATCH_SETTINGS_KEY is not configured on the server; secrets cannot be saved or cleared.',
      ),
    ).toHaveLength(2);
    expect(screen.getByLabelText('Client secret')).toHaveValue('');
    expect(screen.queryByText(typedSecret)).not.toBeInTheDocument();
  });

  it('shows a reload action on a 409 revision conflict and loads the latest values', async () => {
    let getCount = 0;
    let putCount = 0;
    stubSettings(admin, {
      get: () => {
        getCount += 1;
        return getCount === 1
          ? { body: makeSettings({ revision: 1, values: { log_level: 'info' } }) }
          : { body: makeSettings({ revision: 2, values: { log_level: 'error' } }) };
      },
      put: () => {
        putCount += 1;
        return {
          status: 409,
          body: errorBody(
            'settings_conflict',
            'Settings changed since they were loaded. Reload and try again.',
          ),
        };
      },
    });
    renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(await screen.findByText('Settings changed elsewhere')).toBeInTheDocument();
    expect(
      screen.getByText('Your draft was not saved. Reload the latest values before editing again.'),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Log level')).toHaveValue('debug');
    expect(putCount).toBe(1);

    fireEvent.click(screen.getByRole('button', { name: 'Reload settings' }));
    await waitFor(() => expect(screen.getByLabelText('Log level')).toHaveValue('error'));
    expect(screen.queryByText('Settings changed elsewhere')).not.toBeInTheDocument();
    expect(screen.queryByText('Unsaved changes')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeDisabled();
    expect(getCount).toBe(2);
    expect(putCount).toBe(1);
  });

  it('lists saved restart-required fields in the post-save banner', async () => {
    stubSettings(admin, {
      put: () => ({
        body: makeUpdateOut({ revision: 2, values: { retention_activity_days: 30 } }, [
          'retention_activity_days',
        ]),
      }),
    });
    renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Activity retention (days)'), {
      target: { value: '30' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(
      await screen.findByText(
        /Restart the Dispatch app process to apply: Activity retention \(days\)/,
      ),
    ).toBeInTheDocument();
    expect(screen.getByLabelText('Activity retention (days)')).toHaveValue(30);
    expect(screen.getAllByText('Restart required').length).toBeGreaterThan(0);
  });
});
