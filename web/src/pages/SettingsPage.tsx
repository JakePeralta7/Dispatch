import { useQueryClient } from '@tanstack/react-query';
import {
  Alert,
  Badge,
  Breadcrumbs,
  Button,
  ConfirmDialog,
  ErrorState,
  ErrorSummary,
  fieldErrorsToSummaryItems,
  PageLayout,
  SettingsGroup,
  SettingsNavSelect,
  SettingsSaveBar,
  Skeleton,
} from '@ui';
import {
  type FormEvent,
  type MouseEvent as ReactMouseEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { Navigate } from 'react-router-dom';
import { toast } from 'sonner';
import { ApiError } from '../api/client';
import { type SettingsRead, useMe, useSettings, useUpdateSettings } from '../api/hooks';
import { EmailDeliveryPanel } from '../components/EmailDeliveryPanel';
import { SettingFieldControl } from '../components/settings/SettingFieldControl';
import {
  allFields,
  buildUpdateValues,
  carriesSecretValues,
  draftsFromSnapshot,
  EMPTY_SECRET,
  freshSecrets,
  isFieldDirty,
  type NonSecretDraft,
  type SecretDraft,
} from '../features/settings/drafts';
import {
  conditionActive,
  fieldId,
  type GroupState,
  groupSummary,
  groupViews,
  resolveAnchor,
  resolveGroupOpen,
  sectionAnchor,
} from '../features/settings/groups';
import { useLeaveGuard } from '../features/settings/useLeaveGuard';

/**
 * Instance-admin runtime settings (Task 9): one explicit whole-form Save
 * sends only the changed fields with the loaded revision; Discard resets the
 * draft and a separate confirmed Discard all guards the same whole-page unit.
 * Sections, groups, advanced flags and conditional notes come additively from
 * GET /settings; field metadata stays authoritative and the panels stay
 * mounted while collapsed so drafts survive. Secrets are write-only
 * (Configured / Replace / Clear), never populated from the server, and kept in
 * local state until the save succeeds or the draft is discarded; the mutation
 * cache is reset once it settles so plaintext cannot linger there. A 409
 * revision conflict offers a reload instead of overwriting, and the PUT
 * response's restart_required keys drive the post-save restart banner.
 */
export function SettingsPage() {
  const queryClient = useQueryClient();
  const me = useMe();
  const isAdmin = me.data?.is_instance_admin === true;
  const settings = useSettings(isAdmin);
  const updateSettings = useUpdateSettings();

  const [drafts, setDrafts] = useState<Record<string, NonSecretDraft>>({});
  const [secretDrafts, setSecretDrafts] = useState<Record<string, SecretDraft>>({});
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);
  const [restartKeys, setRestartKeys] = useState<string[]>([]);
  const [manualOpen, setManualOpen] = useState<Record<string, boolean>>({});
  const [hashAnchor, setHashAnchor] = useState(() =>
    typeof window === 'undefined' ? '' : window.location.hash.replace(/^#/, ''),
  );
  const [activeSection, setActiveSection] = useState('');
  const [discardAllOpen, setDiscardAllOpen] = useState(false);
  const syncedRevisionRef = useRef<number | null>(null);

  const data = settings.data;

  const applySnapshot = useCallback((snapshot: SettingsRead) => {
    syncedRevisionRef.current = snapshot.revision;
    setDrafts(draftsFromSnapshot(snapshot));
    setSecretDrafts(freshSecrets(snapshot));
    setFieldErrors({});
    setFormError(null);
    setConflict(false);
    setManualOpen({});
  }, []);

  useEffect(() => {
    if (!data) return;
    if (syncedRevisionRef.current === data.revision) return;
    applySnapshot(data);
  }, [data, applySnapshot]);

  const fieldOrder = useMemo(
    () => (data ? allFields(data.sections).map((field) => field.key) : []),
    [data],
  );

  const fieldIdByName = useMemo(() => {
    const ids: Record<string, string> = {};
    for (const key of fieldOrder) ids[key] = fieldId(key);
    return ids;
  }, [fieldOrder]);

  const dirtyFields = useMemo(() => {
    if (!data) return new Set<string>();
    const dirty = new Set<string>();
    for (const field of allFields(data.sections)) {
      if (isFieldDirty(field, drafts[field.key], data.values, secretDrafts[field.key])) {
        dirty.add(field.key);
      }
    }
    return dirty;
  }, [data, drafts, secretDrafts]);

  // Conditions follow the live draft (toggling a mode opens its group before
  // saving), not only the last saved snapshot.
  const effectiveValues = useMemo(
    () => (data ? { ...data.values, ...drafts } : {}),
    [data, drafts],
  );

  const dirty = dirtyFields.size > 0;

  const groupState: GroupState = useMemo(
    () => ({ dirtyKeys: dirtyFields, fieldErrors, restartKeys }),
    [dirtyFields, fieldErrors, restartKeys],
  );

  const summaryItems = useMemo(() => {
    const items = fieldErrorsToSummaryItems(fieldErrors, {
      order: fieldOrder,
      fieldIdByName,
    });
    return formError === null ? items : [...items, { message: formError }];
  }, [fieldErrors, formError, fieldOrder, fieldIdByName]);

  // Hash deep links (group anchors, section anchors and field ids from the
  // error summary) reveal the owning group and move focus.
  useEffect(() => {
    if (!data) return;
    const applyHash = () => {
      const raw = window.location.hash.replace(/^#/, '');
      setHashAnchor(raw);
      if (raw === '') return;
      const resolved = resolveAnchor(data.sections, raw);
      if (resolved === null) return;
      setActiveSection(resolved.sectionId);
      if (resolved.groupAnchor !== null) {
        const anchor = resolved.groupAnchor;
        setManualOpen((current) => ({ ...current, [anchor]: true }));
      }
      requestAnimationFrame(() => {
        const target = document.getElementById(
          resolved.fieldId ?? resolved.groupAnchor ?? sectionAnchor(resolved.sectionId),
        );
        target?.scrollIntoView?.({ block: 'start' });
        if (resolved.fieldId !== null) target?.focus?.();
      });
    };
    applyHash();
    window.addEventListener('hashchange', applyHash);
    return () => window.removeEventListener('hashchange', applyHash);
  }, [data]);

  const revealGroupsForKeys = (keys: readonly string[]) => {
    if (!data || keys.length === 0) return;
    const reveal: Record<string, boolean> = {};
    for (const section of data.sections) {
      for (const view of groupViews(section)) {
        if (view.fields.some((field) => keys.includes(field.key))) reveal[view.anchor] = true;
      }
    }
    setManualOpen((current) => ({ ...current, ...reveal }));
  };

  // One save path for the form and the leave dialog's "Save and leave": secret
  // drafts stay in state until the save succeeds (or the user discards), so a
  // failed save, 409 or validation error never drops a typed replacement/clear.
  const submit = async (): Promise<boolean> => {
    if (!data || updateSettings.isPending || !dirty) return false;
    setFieldErrors({});
    setFormError(null);
    setConflict(false);
    const values = buildUpdateValues(data, drafts, secretDrafts);
    if (Object.keys(values).length === 0) return false;
    try {
      const updated = await updateSettings.mutateAsync({
        expected_revision: data.revision,
        values,
      });
      applySnapshot(updated);
      setRestartKeys(updated.restart_required);
      toast.success('Settings saved');
      return true;
    } catch (error) {
      if (error instanceof ApiError && error.status === 409) {
        setConflict(true);
        setFieldErrors({});
        setFormError(null);
        return false;
      }
      if (error instanceof ApiError) {
        const inline: Record<string, string> = {};
        for (const [key, messages] of Object.entries(error.fields)) {
          if (messages.length > 0) inline[key] = messages.join(' ');
        }
        setFieldErrors(inline);
        setFormError(Object.keys(inline).length === 0 ? error.message : null);
        revealGroupsForKeys(Object.keys(inline));
        return false;
      }
      setFieldErrors({});
      setFormError(
        error instanceof Error ? error.message : 'Something went wrong. Please try again.',
      );
      return false;
    } finally {
      // TanStack keeps the settled mutation (and its variables, which include
      // plaintext secret replacements) in the cache. Reset the hook and drop
      // any settled entry that still carries a secret value; the draft in
      // component state is the copy the user keeps until save/discard.
      updateSettings.reset();
      const secretKeys = new Set(
        allFields(data.sections)
          .filter((field) => field.secret)
          .map((field) => field.key),
      );
      const cache = queryClient.getMutationCache();
      for (const mutation of cache.getAll()) {
        if (
          mutation.state.status !== 'pending' &&
          carriesSecretValues(mutation.state.variables, secretKeys)
        ) {
          cache.remove(mutation);
        }
      }
    }
  };

  const leaveGuard = useLeaveGuard({
    dirty,
    onSave: submit,
    saveLabel: 'Save and leave',
    description: 'Your unsaved fields and any pending secret replacement or clear will be lost.',
  });

  // S7: the shared summary announces the errors and focuses itself, then the
  // first invalid field takes focus so keyboard users land where they can fix
  // it. Its owning group was already revealed by the failed save.
  const firstErrorKey = fieldOrder.find((key) => fieldErrors[key] !== undefined);
  useEffect(() => {
    if (firstErrorKey === undefined) return;
    document.getElementById(fieldId(firstErrorKey))?.focus();
  }, [firstErrorKey]);

  if (me.isLoading) {
    return (
      <PageLayout title="Settings" maxWidth="md">
        <Skeleton lines={4} />
      </PageLayout>
    );
  }
  if (!isAdmin) {
    return <Navigate to="/" replace />;
  }
  if (settings.isLoading) {
    return (
      <PageLayout title="Settings" maxWidth="md">
        <Skeleton lines={6} />
      </PageLayout>
    );
  }
  if (settings.isError || !data) {
    return (
      <PageLayout title="Settings" maxWidth="md">
        <ErrorState
          error={settings.error}
          title="Unable to load settings"
          onRetry={() => void settings.refetch()}
        />
      </PageLayout>
    );
  }

  const settingLabel = (key: string): string =>
    allFields(data.sections).find((field) => field.key === key)?.label ?? key;

  const setDraft = (key: string, value: NonSecretDraft) => {
    setDrafts((current) => ({ ...current, [key]: value }));
    setFieldErrors((current) => {
      if (!(key in current)) return current;
      const next = { ...current };
      delete next[key];
      return next;
    });
  };

  const setSecretDraft = (key: string, value: SecretDraft) => {
    setSecretDrafts((current) => ({ ...current, [key]: value }));
    setFieldErrors((current) => {
      if (!(key in current)) return current;
      const next = { ...current };
      delete next[key];
      return next;
    });
  };

  const handleDiscard = () => applySnapshot(data);

  const handleDiscardAll = () => {
    applySnapshot(data);
    setDiscardAllOpen(false);
  };

  const handleReload = () => {
    void settings.refetch().then((result) => {
      if (result.data) {
        applySnapshot(result.data);
        setRestartKeys([]);
      }
    });
  };

  const handleSummaryClick = (event: ReactMouseEvent<HTMLDivElement>) => {
    const anchor = (event.target as HTMLElement).closest('a');
    if (!(anchor instanceof HTMLAnchorElement)) return;
    const raw = anchor.getAttribute('href')?.replace(/^#/, '');
    if (!raw) return;
    const resolved = resolveAnchor(data.sections, raw);
    if (resolved === null) return;
    event.preventDefault();
    if (resolved.groupAnchor !== null) {
      const group = resolved.groupAnchor;
      setManualOpen((current) => ({ ...current, [group]: true }));
    }
    requestAnimationFrame(() => {
      const target = document.getElementById(
        resolved.fieldId ?? resolved.groupAnchor ?? sectionAnchor(resolved.sectionId),
      );
      target?.scrollIntoView?.({ block: 'start' });
      target?.focus?.();
    });
  };

  const handleSectionJump = (sectionId: string) => {
    setActiveSection(sectionId);
    window.location.hash = sectionAnchor(sectionId);
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    void submit();
  };

  const restartLabels = restartKeys.map(settingLabel);
  const dirtyCount = dirtyFields.size;

  return (
    <PageLayout
      title="Settings"
      subtitle="Runtime settings for this Dispatch instance, stored in the database and editable only by instance admins."
      maxWidth="md"
      breadcrumbs={<Breadcrumbs items={[{ label: 'Administration' }, { label: 'Settings' }]} />}
    >
      <div className="space-y-6">
        <div className="md:hidden">
          <SettingsNavSelect
            label="Jump to section"
            options={data.sections.map((section) => ({
              value: section.id,
              label: section.title,
            }))}
            value={activeSection || data.sections[0]?.id || ''}
            onChange={handleSectionJump}
          />
        </div>

        <form onSubmit={handleSubmit} noValidate className="space-y-6 pb-2">
          <div onClickCapture={handleSummaryClick}>
            <ErrorSummary errors={summaryItems} documentTitle="Settings" />
          </div>

          {conflict ? (
            <Alert variant="warning" role="alert">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="space-y-1">
                  <p className="font-medium">Settings changed elsewhere</p>
                  <p>Your draft was not saved. Reload the latest values before editing again.</p>
                </div>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  className="touch-target"
                  onClick={handleReload}
                  loading={settings.isFetching}
                >
                  Reload settings
                </Button>
              </div>
            </Alert>
          ) : null}

          {restartKeys.length > 0 ? (
            <Alert variant="warning" role="status">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="space-y-1">
                  <p className="font-medium">
                    Restart the Dispatch app process to apply: {restartLabels.join(', ')}
                  </p>
                  <p>
                    Saved values are stored now; startup-only settings take effect when the app
                    process restarts. Other saved fields apply without a restart.
                  </p>
                </div>
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  className="touch-target"
                  onClick={() => setRestartKeys([])}
                >
                  Dismiss
                </Button>
              </div>
            </Alert>
          ) : null}

          <div className="space-y-8">
            {data.sections.map((section) => {
              const headingId = `${sectionAnchor(section.id)}-heading`;
              const sectionDirty = section.fields.some((field) => dirtyFields.has(field.key));
              return (
                <section
                  key={section.id}
                  id={sectionAnchor(section.id)}
                  aria-labelledby={headingId}
                  className="scroll-mt-24 space-y-3"
                >
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 id={headingId} className="text-section-title text-fg">
                        {section.title}
                      </h2>
                      {sectionDirty ? <Badge variant="warning">Unsaved changes</Badge> : null}
                    </div>
                    <p className="break-words text-small text-fg-muted">{section.description}</p>
                  </div>
                  <div className="space-y-3">
                    {groupViews(section).map((view) => {
                      const condition = conditionActive(view, effectiveValues);
                      const open = resolveGroupOpen(view, {
                        condition,
                        state: groupState,
                        manualOpen: manualOpen[view.anchor],
                        hashTarget:
                          hashAnchor === view.anchor ||
                          view.fields.some((field) => fieldId(field.key) === hashAnchor),
                      });
                      const summary = groupSummary(view, groupState, condition);
                      return (
                        <SettingsGroup
                          key={view.anchor}
                          id={view.anchor}
                          title={view.advanced ? `Advanced: ${view.title}` : view.title}
                          description={view.description || undefined}
                          summary={summary || undefined}
                          headingLevel={3}
                          open={open}
                          // Host-side touch target: the shared 2.2.0 toggle has no
                          // minimum height, so the disclosure would be a ~20px line.
                          className="[&_button[aria-expanded]]:touch-target"
                          onOpenChange={(next) =>
                            setManualOpen((current) => ({ ...current, [view.anchor]: next }))
                          }
                        >
                          <div className="space-y-5">
                            {view.fields.map((field) => (
                              <SettingFieldControl
                                key={field.key}
                                field={field}
                                draft={drafts[field.key]}
                                secretDraft={secretDrafts[field.key] ?? EMPTY_SECRET}
                                error={fieldErrors[field.key]}
                                dirty={dirtyFields.has(field.key)}
                                onDraftChange={(value) => setDraft(field.key, value)}
                                onSecretChange={(value) => setSecretDraft(field.key, value)}
                              />
                            ))}
                          </div>
                        </SettingsGroup>
                      );
                    })}
                  </div>
                </section>
              );
            })}
          </div>

          <SettingsSaveBar
            dirty={dirty}
            saving={updateSettings.isPending}
            // The shared bar renders 36px buttons; the 44px touch floor is
            // applied by the host until the primitive carries it.
            className="[&_button]:touch-target"
            discardLabel="Discard changes"
            onDiscard={handleDiscard}
            onDiscardAll={() => setDiscardAllOpen(true)}
            discardAllLabel={`Discard all changes (${dirtyCount})`}
            summary={
              <span className="flex flex-wrap items-center gap-2">
                <span>Revision {data.revision}</span>
                {dirty ? <Badge variant="warning">{dirtyCount} unsaved</Badge> : null}
              </span>
            }
          />
        </form>

        <div>
          <EmailDeliveryPanel />
        </div>
      </div>

      {discardAllOpen ? (
        <ConfirmDialog
          open
          title="Discard all changes?"
          description="This resets every unsaved field and secret draft on this page, including pending secret replacements or clears. It cannot be undone."
          confirmLabel="Discard all changes"
          variant="danger"
          onConfirm={handleDiscardAll}
          onCancel={() => setDiscardAllOpen(false)}
        />
      ) : null}

      {leaveGuard.dialog}
    </PageLayout>
  );
}
