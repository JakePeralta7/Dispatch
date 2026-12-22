import { describe, expect, it } from 'vitest';
import type { SettingsFieldRead, SettingsRead } from '../../api/hooks';
import {
  buildUpdateValues,
  carriesSecretValues,
  draftsFromSnapshot,
  freshSecrets,
  isFieldDirty,
  listFromDraft,
  toDraft,
} from './drafts';

function field(overrides: Partial<SettingsFieldRead> & { key: string }): SettingsFieldRead {
  return {
    label: overrides.key,
    description: '',
    type: 'string',
    default: '',
    restart_required: false,
    secret: false,
    configured: false,
    advanced: false,
    ...overrides,
  };
}

const fields: SettingsFieldRead[] = [
  field({ key: 'log_level', type: 'enum', options: ['info', 'debug'], default: 'info' }),
  field({ key: 'enable_docs', type: 'boolean', default: false }),
  field({ key: 'trusted_proxies', type: 'list', default: [] }),
  field({ key: 'attachment_max_bytes', type: 'integer', default: 1024, min: 1 }),
  field({ key: 'oidc_client_secret', secret: true, configured: true }),
];

const snapshot: SettingsRead = {
  revision: 3,
  sections: [
    {
      id: 'general',
      title: 'General',
      description: '',
      fields,
      groups: [],
    },
  ],
  values: {
    log_level: 'info',
    enable_docs: false,
    trusted_proxies: [],
    attachment_max_bytes: 1024,
    oidc_client_secret_configured: true,
  },
};

describe('settings drafts', () => {
  it('normalises fields to display drafts and back', () => {
    expect(toDraft(fields[0] as SettingsFieldRead, snapshot.values)).toBe('info');
    expect(toDraft(fields[1] as SettingsFieldRead, snapshot.values)).toBe(false);
    expect(toDraft(fields[2] as SettingsFieldRead, { trusted_proxies: ['a', 'b'] })).toBe('a, b');
    expect(listFromDraft(' a, , b ')).toEqual(['a', 'b']);
  });

  it('treats only a real change as dirty, including secret keep/replace/clear', () => {
    expect(isFieldDirty(fields[0] as SettingsFieldRead, 'info', snapshot.values, undefined)).toBe(
      false,
    );
    expect(isFieldDirty(fields[0] as SettingsFieldRead, 'debug', snapshot.values, undefined)).toBe(
      true,
    );
    const secret = fields[4] as SettingsFieldRead;
    expect(isFieldDirty(secret, undefined, snapshot.values, { value: '', clear: false })).toBe(
      false,
    );
    expect(isFieldDirty(secret, undefined, snapshot.values, { value: 'new', clear: false })).toBe(
      true,
    );
    expect(isFieldDirty(secret, undefined, snapshot.values, { value: '', clear: true })).toBe(true);
  });

  it('builds a partial update: keep omits, replace sends the value, clear sends null', () => {
    const drafts = draftsFromSnapshot(snapshot);
    const secrets = freshSecrets(snapshot);
    expect(buildUpdateValues(snapshot, drafts, secrets)).toEqual({});

    drafts.log_level = 'debug';
    drafts.trusted_proxies = '10.0.0.0/8';
    secrets.oidc_client_secret = { value: 'replacement', clear: false };
    expect(buildUpdateValues(snapshot, drafts, secrets)).toEqual({
      log_level: 'debug',
      trusted_proxies: ['10.0.0.0/8'],
      oidc_client_secret: 'replacement',
    });

    secrets.oidc_client_secret = { value: '', clear: true };
    expect(buildUpdateValues(snapshot, drafts, secrets)).toEqual({
      log_level: 'debug',
      trusted_proxies: ['10.0.0.0/8'],
      oidc_client_secret: null,
    });
  });

  it('leaves a malformed integer as text so the server owns the 422', () => {
    const drafts = draftsFromSnapshot(snapshot);
    drafts.attachment_max_bytes = 'many';
    expect(buildUpdateValues(snapshot, drafts, freshSecrets(snapshot))).toEqual({
      attachment_max_bytes: 'many',
    });
  });

  it('detects mutation variables that still carry a secret value', () => {
    const secretKeys = new Set(['oidc_client_secret']);
    expect(carriesSecretValues({ values: { oidc_client_secret: 'x' } }, secretKeys)).toBe(true);
    expect(carriesSecretValues({ values: { log_level: 'debug' } }, secretKeys)).toBe(false);
    expect(carriesSecretValues(undefined, secretKeys)).toBe(false);
    expect(carriesSecretValues({ values: null }, secretKeys)).toBe(false);
  });
});
