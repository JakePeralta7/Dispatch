import { describe, expect, it } from 'vitest';
import type { SettingsFieldRead, SettingsSectionRead } from '../../api/hooks';
import {
  conditionActive,
  fieldId,
  groupAnchor,
  groupSummary,
  groupViews,
  resolveAnchor,
  resolveGroupOpen,
  sectionAnchor,
} from './groups';

function field(overrides: Partial<SettingsFieldRead> & { key: string }): SettingsFieldRead {
  return {
    label: overrides.key,
    description: 'Description.',
    type: 'string',
    default: '',
    restart_required: false,
    secret: false,
    configured: false,
    advanced: false,
    ...overrides,
  };
}

function section(overrides: Partial<SettingsSectionRead> = {}): SettingsSectionRead {
  const fields = overrides.fields ?? [
    field({ key: 'enabled', type: 'boolean', default: false, group: 'delivery' }),
    field({ key: 'host', group: 'delivery' }),
    field({ key: 'secret', group: 'credentials', secret: true, configured: true }),
  ];
  return {
    id: 'email',
    title: 'Email',
    description: 'Mail.',
    fields,
    groups: [
      {
        id: 'delivery',
        title: 'Delivery',
        description: 'Relay.',
        advanced: false,
        visible_when: null,
        note: null,
        anchor: groupAnchor('email', 'delivery'),
      },
      {
        id: 'credentials',
        title: 'Credentials',
        description: 'Login.',
        advanced: true,
        visible_when: { enabled: 'true' },
        note: 'Used when email is enabled.',
        anchor: groupAnchor('email', 'credentials'),
      },
    ],
    ...overrides,
  };
}

describe('settings groups', () => {
  it('joins fields to their API groups in registry order', () => {
    const views = groupViews(section());
    expect(views.map((view) => view.id)).toEqual(['delivery', 'credentials']);
    expect(views[0]?.fields.map((entry) => entry.key)).toEqual(['enabled', 'host']);
    expect(views[1]?.fields.map((entry) => entry.key)).toEqual(['secret']);
    expect(views[1]?.advanced).toBe(true);
  });

  it('falls back to one implicit group and never drops ungrouped fields', () => {
    const fallback = groupViews(section({ groups: [] }));
    expect(fallback).toHaveLength(1);
    expect(fallback[0]?.anchor).toBe(groupAnchor('email', 'all'));
    expect(fallback[0]?.anchor).not.toBe(sectionAnchor('email'));
    expect(fallback[0]?.fields).toHaveLength(3);

    const orphan = field({ key: 'orphan', group: 'missing' });
    const views = groupViews(
      section({ fields: [field({ key: 'host', group: 'delivery' }), orphan] }),
    );
    expect(views.map((view) => view.id)).toEqual(['delivery', 'ungrouped']);
    expect(views[1]?.fields.map((entry) => entry.key)).toEqual(['orphan']);
  });

  it('evaluates conditions against stringified draft values', () => {
    expect(conditionActive({ visibleWhen: { enabled: 'true' } }, { enabled: true })).toBe(true);
    expect(conditionActive({ visibleWhen: { enabled: 'true' } }, { enabled: false })).toBe(false);
    expect(conditionActive({ visibleWhen: null }, {})).toBe(true);
  });

  it('summarises unsaved, error, restart and secret state with the condition note', () => {
    const views = groupViews(section());
    const delivery = views[0];
    const credentials = views[1];
    if (delivery === undefined || credentials === undefined) throw new Error('missing groups');
    const state = {
      dirtyKeys: new Set(['secret']),
      fieldErrors: { host: 'Required.' },
      restartKeys: ['host'],
    };
    expect(groupSummary(delivery, state, true)).toBe('1 error · Restart pending');
    expect(groupSummary(credentials, state, false)).toBe(
      'Used when email is enabled. · 1 unsaved · 1 of 1 secrets configured',
    );
  });

  it('opens automatically but lets a manual choice win', () => {
    const [delivery, credentials] = groupViews(section());
    if (delivery === undefined || credentials === undefined) throw new Error('missing groups');
    const state = { dirtyKeys: new Set<string>(), fieldErrors: {}, restartKeys: [] };
    expect(resolveGroupOpen(delivery, { condition: true, state })).toBe(true);
    expect(resolveGroupOpen(credentials, { condition: false, state })).toBe(false);
    expect(resolveGroupOpen(credentials, { condition: false, state, hashTarget: true })).toBe(true);
    expect(
      resolveGroupOpen(credentials, {
        condition: true,
        state,
        manualOpen: false,
      }),
    ).toBe(false);
    expect(
      resolveGroupOpen(credentials, {
        condition: false,
        state: { ...state, fieldErrors: { secret: 'Bad.' } },
      }),
    ).toBe(true);
  });

  it('resolves section, group and field anchors to the owning group', () => {
    const sections = [section()];
    expect(resolveAnchor(sections, sectionAnchor('email'))?.sectionId).toBe('email');
    expect(resolveAnchor(sections, groupAnchor('email', 'credentials'))).toEqual({
      sectionId: 'email',
      groupAnchor: groupAnchor('email', 'credentials'),
      fieldId: null,
    });
    expect(resolveAnchor(sections, fieldId('host'))).toEqual({
      sectionId: 'email',
      groupAnchor: groupAnchor('email', 'delivery'),
      fieldId: fieldId('host'),
    });
    expect(resolveAnchor(sections, 'nope')).toBeNull();
  });
});
