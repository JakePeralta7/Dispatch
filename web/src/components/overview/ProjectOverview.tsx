/**
 * Project overview tab: rich-text brief, key facts, resource links and a
 * members/roles summary, plus the status-update stream.
 *
 * Permissions mirror the server: viewers (and archived projects) read only.
 * Every mutation is a TanStack mutation over the typed hooks; server errors
 * (403/404/409/422) surface as inline messages, never as silent no-ops.
 */
import { Button, ConfirmDialog, ErrorState, FormField, Input, Skeleton } from '@ui';
import { ExternalLink, Pencil, Plus, Trash2, X } from 'lucide-react';
import { useState } from 'react';
import { toast } from 'sonner';
import {
  type KeyFact,
  useAddProjectResource,
  useDeleteProjectResource,
  useMe,
  useProjectMembers,
  useProjectOverview,
  useReorderProjectResources,
  useUpdateProjectOverview,
  useUpdateProjectResource,
} from '../../api/hooks';
import { initialsFor } from '../board/taskBits';
import { type EditorJson, normalizeEditorJson, RichTextEditor } from '../RichTextEditor';
import { StatusUpdates } from './StatusUpdates';

const ROLE_ORDER = ['owner', 'admin', 'member', 'viewer'] as const;
const ROLE_LABELS: Record<string, string> = {
  owner: 'Owners',
  admin: 'Admins',
  member: 'Members',
  viewer: 'Viewers',
};

export interface ProjectOverviewProps {
  projectId: number;
  role: string | undefined;
  isArchived: boolean;
}

export function ProjectOverview({ projectId, role, isArchived }: ProjectOverviewProps) {
  const overview = useProjectOverview(projectId);
  const members = useProjectMembers(projectId);
  const me = useMe();
  const updateOverview = useUpdateProjectOverview(projectId);
  const addResource = useAddProjectResource(projectId);
  const updateResource = useUpdateProjectResource(projectId);
  const deleteResource = useDeleteProjectResource(projectId);
  const reorderResources = useReorderProjectResources(projectId);

  const [editingBrief, setEditingBrief] = useState(false);
  const [briefDraft, setBriefDraft] = useState<EditorJson | null>(null);
  const [factsDraft, setFactsDraft] = useState<KeyFact[]>([]);
  const [briefError, setBriefError] = useState<string | null>(null);
  const [resourceLabel, setResourceLabel] = useState('');
  const [resourceUrl, setResourceUrl] = useState('');
  const [resourceError, setResourceError] = useState<string | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<{ id: number; label: string } | null>(null);
  const [editingResourceId, setEditingResourceId] = useState<number | null>(null);
  const [editLabel, setEditLabel] = useState('');
  const [editUrl, setEditUrl] = useState('');

  if (overview.isLoading) return <Skeleton lines={5} />;
  if (overview.isError) {
    return (
      <ErrorState
        error={overview.error}
        title="Unable to load the project overview"
        onRetry={() => void overview.refetch()}
      />
    );
  }
  const data = overview.data;
  const canEdit = role !== undefined && role !== 'viewer' && !isArchived;
  const memberItems = members.data?.items ?? [];
  const resources = data?.resources ?? [];

  const startBriefEdit = () => {
    setBriefDraft(data?.brief_json ?? null);
    setFactsDraft(data?.key_facts ?? []);
    setBriefError(null);
    setEditingBrief(true);
  };

  const saveBrief = () => {
    if (data === undefined) return;
    setBriefError(null);
    updateOverview.mutate(
      {
        brief_json: normalizeEditorJson(briefDraft),
        key_facts: factsDraft.filter((fact) => fact.label.trim() && fact.value.trim()),
        version: data.version,
      },
      {
        onSuccess: () => {
          setEditingBrief(false);
          toast.success('Project brief saved');
        },
        onError: (error) => setBriefError(error instanceof Error ? error.message : 'Save failed'),
      },
    );
  };

  const submitResource = () => {
    setResourceError(null);
    addResource.mutate(
      { label: resourceLabel.trim(), url: resourceUrl.trim() },
      {
        onSuccess: () => {
          setResourceLabel('');
          setResourceUrl('');
          toast.success('Resource link added');
        },
        onError: (error) =>
          setResourceError(error instanceof Error ? error.message : 'Could not add the link'),
      },
    );
  };

  const saveResource = (resourceId: number) => {
    setResourceError(null);
    updateResource.mutate(
      { resourceId, payload: { label: editLabel.trim(), url: editUrl.trim() } },
      {
        onSuccess: () => setEditingResourceId(null),
        onError: (error) => {
          const message = error instanceof Error ? error.message : 'Could not update the link';
          setResourceError(message);
          toast.error(message);
        },
      },
    );
  };

  const moveResource = (index: number, direction: -1 | 1) => {
    const target = index + direction;
    if (target < 0 || target >= resources.length) return;
    const ids = resources.map((resource) => resource.id);
    [ids[index], ids[target]] = [ids[target], ids[index]];
    reorderResources.mutate(
      { resource_ids: ids },
      {
        onError: (error) =>
          toast.error(error instanceof Error ? error.message : 'Could not reorder the links'),
      },
    );
  };

  const groupedMembers = new Map<string, typeof memberItems>();
  for (const member of memberItems) {
    const bucket = groupedMembers.get(member.role) ?? [];
    bucket.push(member);
    groupedMembers.set(member.role, bucket);
  }

  return (
    <div className="space-y-6">
      <section
        aria-labelledby="overview-brief-heading"
        className="rounded-lg border border-border bg-bg-surface p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="overview-brief-heading" className="text-h3 font-semibold text-fg">
            Project brief
          </h2>
          {canEdit && !editingBrief ? (
            <Button type="button" variant="secondary" size="sm" onClick={startBriefEdit}>
              <Pencil size={14} aria-hidden="true" />
              Edit brief
            </Button>
          ) : null}
        </div>
        {editingBrief ? (
          <div className="mt-3 space-y-3">
            <RichTextEditor
              key={'brief-edit-' + String(data?.version ?? 0)}
              initialJson={briefDraft}
              onChange={(json) => setBriefDraft(json)}
              ariaLabel="Project brief editor"
              placeholder="What is this project about?"
            />
            <div className="space-y-2">
              <p className="text-small font-medium text-fg">Key facts</p>
              {factsDraft.map((fact, index) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: draft rows have no stable id; position is the identity while editing
                <div key={index} className="flex flex-wrap items-end gap-2">
                  <div className="min-w-40 flex-1">
                    <Input
                      aria-label={'Key fact label ' + String(index + 1)}
                      placeholder="Label (e.g. Owner)"
                      value={fact.label}
                      onChange={(event) => {
                        const next = [...factsDraft];
                        next[index] = { ...next[index], label: event.target.value };
                        setFactsDraft(next);
                      }}
                    />
                  </div>
                  <div className="min-w-40 flex-[2]">
                    <Input
                      aria-label={'Key fact value ' + String(index + 1)}
                      placeholder="Value"
                      value={fact.value}
                      onChange={(event) => {
                        const next = [...factsDraft];
                        next[index] = { ...next[index], value: event.target.value };
                        setFactsDraft(next);
                      }}
                    />
                  </div>
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    aria-label={'Remove key fact ' + String(index + 1)}
                    onClick={() => setFactsDraft(factsDraft.filter((_, i) => i !== index))}
                  >
                    <X size={14} aria-hidden="true" />
                  </Button>
                </div>
              ))}
              <Button
                type="button"
                variant="secondary"
                size="sm"
                onClick={() => setFactsDraft([...factsDraft, { label: '', value: '' }])}
              >
                <Plus size={14} aria-hidden="true" />
                Add key fact
              </Button>
            </div>
            {briefError !== null ? (
              <p className="text-sm text-danger-700" role="alert">
                {briefError}
              </p>
            ) : null}
            <div className="flex gap-2">
              <Button type="button" loading={updateOverview.isPending} onClick={saveBrief}>
                Save brief
              </Button>
              <Button type="button" variant="secondary" onClick={() => setEditingBrief(false)}>
                Cancel
              </Button>
            </div>
          </div>
        ) : (
          <div className="mt-3 space-y-3">
            {data?.brief_json ? (
              <RichTextEditor
                key={'brief-view-' + String(data.version)}
                initialJson={data.brief_json}
                editable={false}
                ariaLabel="Project brief"
              />
            ) : (
              <p className="text-small text-fg-muted">
                No brief yet. {canEdit ? 'Add context for the team with "Edit brief".' : ''}
              </p>
            )}
            {(data?.key_facts ?? []).length > 0 ? (
              <dl className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {(data?.key_facts ?? []).map((fact, index) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: display-only list; label+value may repeat, index disambiguates
                  <div
                    key={fact.label + ':' + fact.value + ':' + String(index)}
                    className="text-small"
                  >
                    <dt className="font-medium text-fg-muted">{fact.label}</dt>
                    <dd className="text-fg">{fact.value}</dd>
                  </div>
                ))}
              </dl>
            ) : null}
          </div>
        )}
      </section>

      <section
        aria-labelledby="overview-resources-heading"
        className="rounded-lg border border-border bg-bg-surface p-4"
      >
        <h2 id="overview-resources-heading" className="text-h3 font-semibold text-fg">
          Resources
        </h2>
        {resourceError !== null ? (
          <p className="mt-2 text-sm text-danger-700" role="alert">
            {resourceError}
          </p>
        ) : null}
        {resources.length === 0 ? (
          <p className="mt-2 text-small text-fg-muted">No links yet.</p>
        ) : (
          <ul className="mt-2 space-y-1">
            {resources.map((resource, index) => (
              <li key={resource.id} className="flex flex-wrap items-center gap-2 text-small">
                {editingResourceId === resource.id ? (
                  <div className="flex flex-1 flex-wrap items-end gap-2">
                    <Input
                      aria-label="Resource label"
                      value={editLabel}
                      onChange={(event) => setEditLabel(event.target.value)}
                      className="max-w-48"
                    />
                    <Input
                      aria-label="Resource URL"
                      value={editUrl}
                      onChange={(event) => setEditUrl(event.target.value)}
                      className="max-w-80"
                    />
                    <Button
                      type="button"
                      size="sm"
                      loading={updateResource.isPending}
                      onClick={() => saveResource(resource.id)}
                    >
                      Save
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      onClick={() => setEditingResourceId(null)}
                    >
                      Cancel
                    </Button>
                  </div>
                ) : (
                  <>
                    <a
                      href={resource.url}
                      target="_blank"
                      rel="noreferrer noopener"
                      className="inline-flex min-w-0 items-center gap-1 font-medium text-fg hover:underline"
                    >
                      <ExternalLink size={14} aria-hidden="true" />
                      <span className="truncate">{resource.label}</span>
                    </a>
                    <span className="min-w-0 truncate text-fg-muted">{resource.url}</span>
                    {canEdit ? (
                      <span className="ml-auto flex items-center gap-1">
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          aria-label={'Move ' + resource.label + ' up'}
                          disabled={index === 0 || reorderResources.isPending}
                          onClick={() => moveResource(index, -1)}
                        >
                          ↑
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          aria-label={'Move ' + resource.label + ' down'}
                          disabled={index === resources.length - 1 || reorderResources.isPending}
                          onClick={() => moveResource(index, 1)}
                        >
                          ↓
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          aria-label={'Edit ' + resource.label}
                          onClick={() => {
                            setEditingResourceId(resource.id);
                            setEditLabel(resource.label);
                            setEditUrl(resource.url);
                          }}
                        >
                          <Pencil size={14} aria-hidden="true" />
                        </Button>
                        <Button
                          type="button"
                          variant="ghost"
                          size="icon"
                          aria-label={'Delete ' + resource.label}
                          onClick={() =>
                            setDeleteTarget({ id: resource.id, label: resource.label })
                          }
                        >
                          <Trash2 size={14} aria-hidden="true" />
                        </Button>
                      </span>
                    ) : null}
                  </>
                )}
              </li>
            ))}
          </ul>
        )}
        {canEdit ? (
          <div className="mt-3 flex flex-wrap items-end gap-2">
            <FormField
              id="overview-resource-label"
              label="Label"
              value={resourceLabel}
              onChange={setResourceLabel}
              placeholder="Design doc"
            />
            <FormField
              id="overview-resource-url"
              label="URL"
              value={resourceUrl}
              onChange={setResourceUrl}
              placeholder="https://example.com/doc"
            />
            <Button
              type="button"
              loading={addResource.isPending}
              disabled={!resourceLabel.trim() || !resourceUrl.trim()}
              onClick={submitResource}
            >
              Add link
            </Button>
          </div>
        ) : null}
      </section>

      <section
        aria-labelledby="overview-members-heading"
        className="rounded-lg border border-border bg-bg-surface p-4"
      >
        <h2 id="overview-members-heading" className="text-h3 font-semibold text-fg">
          Members &amp; roles
        </h2>
        {memberItems.length === 0 ? (
          <p className="mt-2 text-small text-fg-muted">No members yet.</p>
        ) : (
          <div className="mt-2 grid grid-cols-1 gap-3 sm:grid-cols-2">
            {ROLE_ORDER.filter((roleKey) => groupedMembers.has(roleKey)).map((roleKey) => (
              <div key={roleKey}>
                <h3 className="text-small font-medium text-fg-muted">{ROLE_LABELS[roleKey]}</h3>
                <ul className="mt-1 flex flex-wrap gap-2">
                  {(groupedMembers.get(roleKey) ?? []).map((member) => (
                    <li
                      key={member.user_id}
                      className="inline-flex items-center gap-1.5 rounded-full bg-bg-muted px-2 py-0.5 text-caption text-fg"
                    >
                      <span
                        aria-hidden="true"
                        className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-bg-surface font-semibold"
                      >
                        {initialsFor(member.display_name)}
                      </span>
                      {member.display_name}
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        )}
      </section>

      <StatusUpdates
        projectId={projectId}
        role={role}
        isArchived={isArchived}
        memberItems={memberItems}
        meId={me.data?.id ?? null}
        health={data?.health ?? null}
      />

      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete this resource link?"
        description={
          deleteTarget === null ? undefined : '"' + deleteTarget.label + '" will be removed.'
        }
        confirmLabel="Delete link"
        onConfirm={() => {
          if (deleteTarget === null) return;
          const target = deleteTarget;
          setDeleteTarget(null);
          deleteResource.mutate(target.id, {
            onError: (error) =>
              toast.error(error instanceof Error ? error.message : 'Could not delete the link'),
          });
        }}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
      />
    </div>
  );
}
