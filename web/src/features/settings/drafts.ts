import type { SettingsFieldRead, SettingsRead, SettingsSectionRead } from '../../api/hooks';

export type NonSecretDraft = string | boolean;

export interface SecretDraft {
  value: string;
  clear: boolean;
}

export const EMPTY_SECRET: SecretDraft = { value: '', clear: false };

export function allFields(sections: SettingsSectionRead[]): SettingsFieldRead[] {
  return sections.flatMap((section) => section.fields);
}

export function fieldValue(field: SettingsFieldRead, values: Record<string, unknown>): unknown {
  return Object.hasOwn(values, field.key) ? values[field.key] : field.default;
}

/** Display/base draft for a non-secret field (booleans stay booleans). */
export function toDraft(field: SettingsFieldRead, values: Record<string, unknown>): NonSecretDraft {
  const raw = fieldValue(field, values);
  if (field.type === 'boolean') return raw === true;
  if (field.type === 'list') {
    return Array.isArray(raw)
      ? raw.filter((item): item is string => typeof item === 'string').join(', ')
      : '';
  }
  return raw === null || raw === undefined ? '' : String(raw);
}

export function listFromDraft(value: string): string[] {
  return value
    .split(',')
    .map((item) => item.trim())
    .filter((item) => item !== '');
}

export function draftsFromSnapshot(snapshot: SettingsRead): Record<string, NonSecretDraft> {
  const drafts: Record<string, NonSecretDraft> = {};
  for (const section of snapshot.sections) {
    for (const field of section.fields) {
      if (!field.secret) drafts[field.key] = toDraft(field, snapshot.values);
    }
  }
  return drafts;
}

export function freshSecrets(snapshot: SettingsRead): Record<string, SecretDraft> {
  const secrets: Record<string, SecretDraft> = {};
  for (const section of snapshot.sections) {
    for (const field of section.fields) {
      if (field.secret) secrets[field.key] = { ...EMPTY_SECRET };
    }
  }
  return secrets;
}

export function isFieldDirty(
  field: SettingsFieldRead,
  draft: NonSecretDraft | undefined,
  values: Record<string, unknown>,
  secretDraft: SecretDraft | undefined,
): boolean {
  if (field.secret) {
    return secretDraft?.clear === true || (secretDraft?.value ?? '') !== '';
  }
  if (draft === undefined) return false;
  if (field.type === 'boolean') return draft !== toDraft(field, values);
  if (field.type === 'list') {
    return (
      listFromDraft(String(draft)).join('\n') !==
      listFromDraft(String(toDraft(field, values))).join('\n')
    );
  }
  return String(draft) !== String(toDraft(field, values));
}

/**
 * Build the partial PUT values: every changed non-secret field plus
 * write-only secret actions. Secret semantics: a non-empty typed value
 * replaces, an explicit Clear sends null, and an untouched/blank input is
 * omitted so the stored secret is kept. Stored secret values are never
 * read or echoed into any draft.
 */
export function buildUpdateValues(
  snapshot: SettingsRead,
  drafts: Record<string, NonSecretDraft>,
  secretDrafts: Record<string, SecretDraft>,
): Record<string, unknown> {
  const values: Record<string, unknown> = {};
  for (const field of allFields(snapshot.sections)) {
    if (field.secret) {
      const secretDraft = secretDrafts[field.key] ?? EMPTY_SECRET;
      if (secretDraft.clear) {
        values[field.key] = null;
      } else if (secretDraft.value !== '') {
        values[field.key] = secretDraft.value;
      }
      continue;
    }
    const draft = drafts[field.key];
    if (
      draft === undefined ||
      !isFieldDirty(field, draft, snapshot.values, secretDrafts[field.key])
    ) {
      continue;
    }
    if (field.type === 'boolean') {
      values[field.key] = Boolean(draft);
    } else if (field.type === 'integer') {
      const text = String(draft).trim();
      // Leave malformed integers as text so the server answers 422 with a
      // field-keyed validation error in the same shape as every other error.
      values[field.key] = /^-?\d+$/.test(text) ? Number(text) : text;
    } else if (field.type === 'list') {
      values[field.key] = listFromDraft(String(draft));
    } else {
      values[field.key] = String(draft);
    }
  }
  return values;
}

/**
 * Whether mutation variables carry a draft value for one of `secretKeys`.
 * Used after a save settles to evict the cached mutation entry, because the
 * hook's `reset()` does not always remove it from the mutation cache.
 */
export function carriesSecretValues(variables: unknown, secretKeys: ReadonlySet<string>): boolean {
  if (typeof variables !== 'object' || variables === null) return false;
  const values = (variables as { values?: unknown }).values;
  if (typeof values !== 'object' || values === null) return false;
  return Object.keys(values).some((key) => secretKeys.has(key));
}
