import type { SettingsFieldRead, SettingsGroupRead, SettingsSectionRead } from '../../api/hooks';

/** A section group joined with its fields, ready for SettingsGroup. */
export interface SettingsGroupView {
  id: string;
  /** Stable deep-link id (also the SettingsGroup section/toggle id). */
  anchor: string;
  title: string;
  description: string;
  advanced: boolean;
  visibleWhen: Record<string, string> | null;
  note: string | null;
  fields: SettingsFieldRead[];
}

export function groupAnchor(sectionId: string, groupId: string): string {
  return `settings-${sectionId}-${groupId}`;
}

export function sectionAnchor(sectionId: string): string {
  return `settings-section-${sectionId}`;
}

export function fieldId(key: string): string {
  return `setting-${key}`;
}

/**
 * Join the additive API group metadata onto a section's fields. Sections from
 * an older server (no groups) fall back to one implicit group so the page
 * keeps rendering; fields a group did not claim are collected under "Other"
 * rather than silently disappearing. The fallback group gets its own anchor
 * (`settings-<section>-all`) so it never duplicates the outer section id.
 */
export function groupViews(section: SettingsSectionRead): SettingsGroupView[] {
  const groups: SettingsGroupRead[] = section.groups ?? [];
  if (groups.length === 0) {
    return [
      {
        id: 'all',
        anchor: groupAnchor(section.id, 'all'),
        title: 'Options',
        description: '',
        advanced: false,
        visibleWhen: null,
        note: null,
        fields: [...section.fields],
      },
    ];
  }
  const byGroup = new Map<string, SettingsFieldRead[]>(groups.map((group) => [group.id, []]));
  const ungrouped: SettingsFieldRead[] = [];
  for (const field of section.fields) {
    const bucket =
      field.group === null || field.group === undefined ? undefined : byGroup.get(field.group);
    if (bucket === undefined) ungrouped.push(field);
    else bucket.push(field);
  }
  const views: SettingsGroupView[] = [];
  for (const group of groups) {
    const fields = byGroup.get(group.id) ?? [];
    if (fields.length === 0) continue;
    views.push({
      id: group.id,
      anchor: group.anchor || groupAnchor(section.id, group.id),
      title: group.title,
      description: group.description,
      advanced: group.advanced,
      visibleWhen: group.visible_when ?? null,
      note: group.note ?? null,
      fields,
    });
  }
  if (ungrouped.length > 0) {
    views.push({
      id: 'ungrouped',
      anchor: groupAnchor(section.id, 'ungrouped'),
      title: 'Other',
      description: '',
      advanced: false,
      visibleWhen: null,
      note: null,
      fields: ungrouped,
    });
  }
  return views;
}

/** Whether a group's `visible_when` condition holds for the current draft. */
export function conditionActive(
  group: Pick<SettingsGroupView, 'visibleWhen'>,
  values: Record<string, unknown>,
): boolean {
  if (group.visibleWhen === null) return true;
  return Object.entries(group.visibleWhen).every(
    ([key, expected]) => String(values[key] ?? '') === expected,
  );
}

export interface GroupState {
  dirtyKeys: ReadonlySet<string>;
  fieldErrors: Readonly<Record<string, string>>;
  restartKeys: readonly string[];
}

/** Honest collapsed-header state: unsaved, error, restart and secret counts. */
export function groupStateParts(view: SettingsGroupView, state: GroupState): string[] {
  const parts: string[] = [];
  const dirty = view.fields.filter((field) => state.dirtyKeys.has(field.key)).length;
  if (dirty > 0) parts.push(`${dirty} unsaved`);
  const errors = view.fields.filter((field) => state.fieldErrors[field.key] !== undefined).length;
  if (errors > 0) parts.push(`${errors} ${errors === 1 ? 'error' : 'errors'}`);
  if (view.fields.some((field) => state.restartKeys.includes(field.key))) {
    parts.push('Restart pending');
  }
  const secrets = view.fields.filter((field) => field.secret);
  if (secrets.length > 0) {
    const configured = secrets.filter((field) => field.configured).length;
    parts.push(`${configured} of ${secrets.length} secrets configured`);
  }
  return parts;
}

export function groupSummary(
  view: SettingsGroupView,
  state: GroupState,
  condition: boolean,
): string {
  const parts = groupStateParts(view, state);
  if (!condition && view.note !== null) parts.unshift(view.note);
  return parts.join(' · ');
}

export interface GroupOpenOptions {
  condition: boolean;
  state: GroupState;
  /** Remembered manual choice; it wins over every automatic reason. */
  manualOpen?: boolean;
  hashTarget?: boolean;
}

/**
 * Manual-first expansion policy (ADR 0025 S4/S9): a remembered manual choice
 * wins; otherwise a hash target, dirty field, error, pending restart or an
 * active condition opens the group, and basic groups default open.
 */
export function resolveGroupOpen(view: SettingsGroupView, options: GroupOpenOptions): boolean {
  if (options.manualOpen !== undefined) return options.manualOpen;
  const { state } = options;
  const automatic =
    options.hashTarget === true ||
    view.fields.some(
      (field) =>
        state.dirtyKeys.has(field.key) ||
        state.fieldErrors[field.key] !== undefined ||
        state.restartKeys.includes(field.key),
    );
  return automatic || (!view.advanced && options.condition);
}

export interface ResolvedAnchor {
  sectionId: string;
  groupAnchor: string | null;
  fieldId: string | null;
}

/** Resolve a URL hash (group anchor, section anchor or field id) to its group. */
export function resolveAnchor(
  sections: SettingsSectionRead[],
  anchor: string,
): ResolvedAnchor | null {
  for (const section of sections) {
    if (anchor === sectionAnchor(section.id)) {
      return { sectionId: section.id, groupAnchor: null, fieldId: null };
    }
    for (const view of groupViews(section)) {
      if (anchor === view.anchor) {
        return { sectionId: section.id, groupAnchor: view.anchor, fieldId: null };
      }
      for (const field of view.fields) {
        if (anchor === fieldId(field.key)) {
          return { sectionId: section.id, groupAnchor: view.anchor, fieldId: fieldId(field.key) };
        }
      }
    }
  }
  return null;
}
