import { expectNoSeriousAxeViolations } from '@jakeperalta7/ui-components/test/axe';
import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { ReactRouterUiProvider } from '@ui/adapters/react-router';
import { BrowserRouter, createMemoryRouter, RouterProvider } from 'react-router-dom';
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

const GROUP_BY_KEY: Record<string, string> = {
  log_level: 'runtime',
  enable_docs: 'runtime',
  oidc_enabled: 'sso',
  oidc_issuer_url: 'provider',
  oidc_client_id: 'provider',
  oidc_redirect_uri: 'provider',
  oidc_client_secret: 'client-secret',
  retention_enabled: 'policy',
  retention_activity_days: 'policy',
  retention_interval_seconds: 'sweep',
  retention_batch_size: 'sweep',
  retention_max_per_run: 'sweep',
};

function groupsFor(sectionId: string): Record<string, unknown>[] {
  const metadata = (
    id: string,
    title: string,
    extra: Record<string, unknown> = {},
  ): Record<string, unknown> => ({
    id,
    title,
    description: `${title} description.`,
    advanced: false,
    visible_when: null,
    note: null,
    anchor: `settings-${sectionId}-${id}`,
    ...extra,
  });
  if (sectionId === 'general') return [metadata('runtime', 'Runtime')];
  if (sectionId === 'oidc')
    return [
      metadata('sso', 'Single sign-on'),
      metadata('provider', 'Identity provider', {
        visible_when: { oidc_enabled: 'true' },
        note: 'Used when single sign-on is enabled.',
      }),
      metadata('client-secret', 'Client credentials'),
    ];
  if (sectionId === 'retention')
    return [
      metadata('policy', 'Retention policy'),
      metadata('sweep', 'Sweep tuning', { advanced: true }),
    ];
  return [];
}

const groupedSections = sections.map((section) => ({
  ...section,
  fields: section.fields.map((entry) => {
    const group = GROUP_BY_KEY[String(entry.key)];
    return group === undefined ? entry : { ...entry, group };
  }),
  groups: groupsFor(section.id),
}));

function makeSettings(
  options: {
    revision?: number;
    values?: Record<string, unknown>;
    secretConfigured?: boolean;
    sectionDefs?: typeof sections;
  } = {},
) {
  const { revision = 1, values = {}, secretConfigured = true, sectionDefs = sections } = options;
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
    sections: sectionDefs.map((section) => ({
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

function renderAt(path = '/settings', entries?: string[]) {
  const client = createQueryClient();
  const router = createMemoryRouter(
    [
      {
        path: '*',
        element: (
          <ReactRouterUiProvider>
            <QueryClientProvider client={client}>
              <App />
            </QueryClientProvider>
          </ReactRouterUiProvider>
        ),
      },
    ],
    { initialEntries: entries ?? [path] },
  );
  const view = render(<RouterProvider router={router} />);
  return { ...view, client, router };
}

/** Browser history router, for the popstate (back/forward) guard. */
function renderAtBrowser(path = '/settings') {
  window.history.replaceState(null, '', '/');
  window.history.pushState(null, '', path);
  const client = createQueryClient();
  const view = render(
    <BrowserRouter>
      <ReactRouterUiProvider>
        <QueryClientProvider client={client}>
          <App />
        </QueryClientProvider>
      </ReactRouterUiProvider>
    </BrowserRouter>,
  );
  return { ...view, client };
}

function stubSettings(
  me: User,
  handlers: {
    get?: (init: RequestInit) => { status?: number; body: unknown };
    put?: (init: RequestInit) => { status?: number; body: unknown };
  } = {},
  extraRoutes: Record<string, StubHandler> = {},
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
    // Extra routes may override a base route (e.g. a signed-out /auth/me).
    ...extraRoutes,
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
    window.history.replaceState(null, '', '/');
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
    expect(
      within(summary as HTMLElement).getByRole('link', { name: 'must be an absolute http(s) URL' }),
    ).toHaveAttribute('href', '#setting-oidc_issuer_url');
    // S7: the summary is announced, then focus moves to the first invalid field.
    expect(screen.getByLabelText('Issuer URL')).toHaveFocus();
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
    const { client } = renderAt();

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
    // The typed secret stays in the draft until the save succeeds.
    expect(screen.getByLabelText('Client secret')).toHaveValue(replacement);
    await waitFor(() => expect(payloads).toHaveLength(2));
    await waitFor(() => expect(screen.getByLabelText('Client secret')).toHaveValue(''));
    const secondPayload = payloads[1];
    if (!secondPayload) throw new Error('missing second payload');
    expect((secondPayload.values as Record<string, unknown>).oidc_client_secret).toBe(replacement);
    expect(screen.queryByText(replacement)).not.toBeInTheDocument();
    expect(screen.getByText('Configured')).toBeInTheDocument();
    // The settled mutation carrying the plaintext replacement is evicted
    // from the mutation cache as soon as it settles.
    await waitFor(() =>
      expect(
        client
          .getMutationCache()
          .getAll()
          .some((mutation) => JSON.stringify(mutation.state.variables ?? '').includes(replacement)),
      ).toBe(false),
    );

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
    // A failed save keeps the typed secret so it can be retried; only the
    // mutation-cache copy is evicted, never the draft (M3).
    expect(screen.getByLabelText('Client secret')).toHaveValue(typedSecret);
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

  it('renders group disclosures and keeps advanced groups collapsed', async () => {
    stubSettings(admin, { get: () => ({ body: makeSettings({ sectionDefs: groupedSections }) }) });
    renderAt();

    await screen.findByLabelText('Log level');
    const runtime = screen.getByRole('button', { name: 'Runtime' });
    expect(runtime).toHaveAttribute('aria-expanded', 'true');
    const sweep = screen.getByRole('button', { name: 'Advanced: Sweep tuning' });
    expect(sweep).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByLabelText('Sweep interval (seconds)')).not.toBeVisible();

    fireEvent.click(sweep);
    expect(sweep).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByLabelText('Sweep interval (seconds)')).toBeVisible();
  });

  it('notes a conditional group and auto-opens it when the condition turns true', async () => {
    stubSettings(admin, { get: () => ({ body: makeSettings({ sectionDefs: groupedSections }) }) });
    renderAt();

    await screen.findByLabelText('Log level');
    const provider = screen.getByRole('button', { name: 'Identity provider' });
    expect(provider).toHaveAttribute('aria-expanded', 'false');
    expect(screen.getByText(/Used when single sign-on is enabled/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('switch', { name: 'Enable single sign-on' }));
    await waitFor(() => expect(provider).toHaveAttribute('aria-expanded', 'true'));
  });

  it('remembers a manual collapse over the automatic dirty reason', async () => {
    stubSettings(admin, { get: () => ({ body: makeSettings({ sectionDefs: groupedSections }) }) });
    renderAt();

    await screen.findByLabelText('Log level');
    const runtime = screen.getByRole('button', { name: 'Runtime' });
    fireEvent.click(runtime);
    expect(runtime).toHaveAttribute('aria-expanded', 'false');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });
    expect(runtime).toHaveAttribute('aria-expanded', 'false');
  });

  it('opens the group targeted by the URL hash', async () => {
    window.history.replaceState(null, '', '#settings-oidc-client-secret');
    stubSettings(admin, { get: () => ({ body: makeSettings({ sectionDefs: groupedSections }) }) });
    renderAt();

    await screen.findByLabelText('Log level');
    expect(screen.getByRole('button', { name: 'Client credentials' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
  });

  it('jumps to a section from the mobile selector', async () => {
    stubSettings(admin, { get: () => ({ body: makeSettings({ sectionDefs: groupedSections }) }) });
    renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Jump to section'), { target: { value: 'retention' } });
    expect(window.location.hash).toBe('#settings-section-retention');
  });

  it('discards the whole page and confirms Discard all separately', async () => {
    stubSettings(admin, { get: () => ({ body: makeSettings({ sectionDefs: groupedSections }) }) });
    renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });
    fireEvent.change(screen.getByLabelText('Client secret'), { target: { value: 'draft-secret' } });
    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));

    expect(screen.getByLabelText('Log level')).toHaveValue('info');
    expect(screen.getByLabelText('Client secret')).toHaveValue('');

    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'error' } });
    fireEvent.click(screen.getByRole('button', { name: /Discard all changes/ }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Discard all changes?')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Discard all changes' }));
    expect(screen.getByLabelText('Log level')).toHaveValue('info');
  });

  it('reveals a collapsed erroring group from the summary and focuses the field', async () => {
    stubSettings(admin, {
      get: () => ({ body: makeSettings({ sectionDefs: groupedSections }) }),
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

    expect(await screen.findByRole('button', { name: 'Identity provider' })).toHaveAttribute(
      'aria-expanded',
      'true',
    );
    fireEvent.click(screen.getByRole('link', { name: 'must be an absolute http(s) URL' }));
    await waitFor(() => expect(screen.getByLabelText('Issuer URL')).toHaveFocus());
  });

  it('renders Settings breadcrumbs and no serious axe violations', async () => {
    stubSettings(admin, { get: () => ({ body: makeSettings({ sectionDefs: groupedSections }) }) });
    const { container } = renderAt();

    await screen.findByLabelText('Log level');
    const breadcrumbs = screen.getByRole('navigation', { name: 'Breadcrumb' });
    expect(within(breadcrumbs).getByText('Administration')).toBeInTheDocument();
    expect(within(breadcrumbs).getByText('Settings')).toBeInTheDocument();
    await expectNoSeriousAxeViolations(container);
  });

  it('guards leaving while a field or secret draft is dirty', async () => {
    stubSettings(admin);
    renderAt();

    await screen.findByLabelText('Log level');
    const clean = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(clean);
    expect(clean.defaultPrevented).toBe(false);

    fireEvent.change(screen.getByLabelText('Client secret'), { target: { value: 'draft' } });
    const dirty = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(dirty);
    expect(dirty.defaultPrevented).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));
    const cleanAgain = new Event('beforeunload', { cancelable: true });
    window.dispatchEvent(cleanAgain);
    expect(cleanAgain.defaultPrevented).toBe(false);
  });

  it('keeps field and secret drafts across a 409 conflict until discarded', async () => {
    stubSettings(admin, {
      put: () => ({
        status: 409,
        body: errorBody('settings_conflict', 'Settings changed since they were loaded.'),
      }),
    });
    renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });
    fireEvent.change(screen.getByLabelText('Client secret'), {
      target: { value: 'pending-secret-409' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));

    expect(await screen.findByText('Settings changed elsewhere')).toBeInTheDocument();
    expect(screen.getByLabelText('Log level')).toHaveValue('debug');
    expect(screen.getByLabelText('Client secret')).toHaveValue('pending-secret-409');

    fireEvent.click(screen.getByRole('button', { name: 'Discard changes' }));
    expect(screen.getByLabelText('Client secret')).toHaveValue('');
    expect(screen.getByLabelText('Log level')).toHaveValue('info');
  });

  it('blocks sidebar navigation while dirty and offers keep editing or discard', async () => {
    stubSettings(admin);
    const { router } = renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });

    fireEvent.click(screen.getByRole('link', { name: 'Users' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Unsaved settings changes')).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Keep editing' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByLabelText('Log level')).toHaveValue('debug');
    expect(router.state.location.pathname).toBe('/settings');

    fireEvent.click(screen.getByRole('link', { name: 'Users' }));
    const again = await screen.findByRole('dialog');
    fireEvent.click(within(again).getByRole('button', { name: 'Discard and leave' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/users'));
  });

  it('blocks browser back while dirty and leaves only after discarding', async () => {
    stubSettings(admin);
    renderAtBrowser('/settings');

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });

    await act(async () => {
      window.history.back();
    });
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Unsaved settings changes')).toBeInTheDocument();

    // Staying re-arms the sentinel and keeps the draft.
    fireEvent.click(within(dialog).getByRole('button', { name: 'Keep editing' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.getByLabelText('Log level')).toHaveValue('debug');
    expect(window.location.pathname).toBe('/settings');

    await act(async () => {
      window.history.back();
    });
    const again = await screen.findByRole('dialog');
    fireEvent.click(within(again).getByRole('button', { name: 'Discard and leave' }));
    await waitFor(() => expect(window.location.pathname).toBe('/'));
  });

  it('blocks command-palette navigation while dirty', async () => {
    stubSettings(
      admin,
      {},
      {
        '/search': () => ({
          body: {
            items: [
              {
                task_id: 11,
                project_id: 1,
                key: 'DSP-1',
                title: 'Fix the thing',
                project_name: 'Dispatch Ops',
                project_key: 'DSP',
                matched_in: 'title',
              },
            ],
          },
        }),
      },
    );
    const { router } = renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });
    fireEvent.click(screen.getByRole('button', { name: 'Search tasks' }));
    const input = await screen.findByRole('textbox', { name: 'Search tasks' });
    fireEvent.change(input, { target: { value: 'fix' } });
    await screen.findByText('Fix the thing');
    fireEvent.keyDown(input, { key: 'Enter' });

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Unsaved settings changes')).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Discard and leave' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/projects/1'));
  });

  it('blocks logout while dirty', async () => {
    let loggedOut = false;
    stubSettings(
      admin,
      {},
      {
        '/auth/logout': () => {
          loggedOut = true;
          return { body: {} };
        },
        '/auth/me': () =>
          loggedOut
            ? { status: 401, body: errorBody('unauthorized', 'Not signed in.') }
            : { body: admin },
      },
    );
    renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('Sign out with unsaved changes?')).toBeInTheDocument();
    // Staying keeps the draft and does not call the logout API.
    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.getByLabelText('Log level')).toHaveValue('debug');
    expect(loggedOut).toBe(false);

    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
    const again = await screen.findByRole('dialog');
    fireEvent.click(within(again).getByRole('button', { name: 'Discard and sign out' }));
    expect(await screen.findByRole('heading', { name: 'Log in' })).toBeInTheDocument();
    expect(loggedOut).toBe(true);
  });

  it('does not block hash or section navigation while dirty', async () => {
    stubSettings(admin, { get: () => ({ body: makeSettings({ sectionDefs: groupedSections }) }) });
    renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });

    fireEvent.change(screen.getByLabelText('Jump to section'), { target: { value: 'retention' } });
    expect(window.location.hash).toBe('#settings-section-retention');
    fireEvent.click(screen.getByRole('button', { name: 'Retention policy' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('saves the draft and leaves from the leave dialog', async () => {
    let putPayload: Record<string, unknown> | undefined;
    const fetchMock = stubSettings(admin, {
      put: (init) => {
        putPayload = parseBody(init);
        return {
          body: makeUpdateOut({ revision: 2, values: { log_level: 'debug' } }, []),
        };
      },
    });
    const { router } = renderAt();

    await screen.findByLabelText('Log level');
    fireEvent.change(screen.getByLabelText('Log level'), { target: { value: 'debug' } });
    fireEvent.change(screen.getByLabelText('Client secret'), {
      target: { value: 'save-and-leave-secret' },
    });
    fireEvent.click(screen.getByRole('link', { name: 'Users' }));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save and leave' }));

    await waitFor(() => expect(putPayload).toBeDefined());
    expect(putPayload?.values).toMatchObject({
      log_level: 'debug',
      oidc_client_secret: 'save-and-leave-secret',
    });
    expect(callsTo(fetchMock, 'PUT')).toHaveLength(1);
    await waitFor(() => expect(router.state.location.pathname).toBe('/users'));
  });
});
