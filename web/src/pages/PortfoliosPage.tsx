import {
  Badge,
  Button,
  Card,
  ConfirmDialog,
  Dialog,
  EmptyState,
  ErrorState,
  FormField,
  Meter,
  PageLayout,
  SelectField,
  Skeleton,
} from '@ui';
import { Link2, Pencil, Plus, Trash2, Unlink } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  type PortfolioDetailRead,
  useCreatePortfolio,
  useDeletePortfolio,
  useLinkPortfolioProject,
  useMyProjects,
  usePortfolio,
  usePortfolios,
  useUnlinkPortfolioProject,
  useUpdatePortfolio,
  useWorkspaceMembers,
  useWorkspaces,
} from '../api/hooks';
import { HEALTH_LABELS, healthTone, portfolioMeta } from '../features/goals';

interface PortfolioFormProps {
  workspaceId: number;
  portfolio: PortfolioDetailRead | null;
  projects: { id: number; name: string }[];
  members: { user_id: number; display_name: string }[];
  onClose: () => void;
}

function PortfolioFormDialog({
  workspaceId,
  portfolio,
  projects,
  members,
  onClose,
}: PortfolioFormProps) {
  const createPortfolio = useCreatePortfolio(workspaceId);
  const updatePortfolio = useUpdatePortfolio(portfolio?.id ?? -1);
  const [name, setName] = useState(portfolio?.name ?? '');
  const [description, setDescription] = useState(portfolio?.description ?? '');
  const [ownerId, setOwnerId] = useState(portfolio ? String(portfolio.owner_id) : '');
  const [projectIds, setProjectIds] = useState<number[]>([]);
  const pending = createPortfolio.isPending || updatePortfolio.isPending;

  const toggleProject = (projectId: number) =>
    setProjectIds((current) =>
      current.includes(projectId)
        ? current.filter((id) => id !== projectId)
        : [...current, projectId],
    );

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const trimmed = name.trim();
    if (trimmed === '') return;
    const trimmedDescription = description.trim();
    const base = {
      name: trimmed,
      description: trimmedDescription === '' ? null : trimmedDescription,
      ...(ownerId !== '' ? { owner_id: Number(ownerId) } : {}),
    };
    const onError = (error: unknown) =>
      toast.error(errorMessage(error, 'Could not save the portfolio.'));
    if (portfolio === null) {
      createPortfolio.mutate(
        { ...base, project_ids: projectIds },
        {
          onSuccess: () => {
            toast.success('Portfolio created');
            onClose();
          },
          onError,
        },
      );
      return;
    }
    updatePortfolio.mutate(
      { ...base, version: portfolio.version },
      {
        onSuccess: () => {
          toast.success('Portfolio updated');
          onClose();
        },
        onError,
      },
    );
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title={portfolio === null ? 'New portfolio' : 'Edit portfolio'}
      description="Group projects to roll up completion and health."
    >
      <form onSubmit={submit} className="space-y-4" noValidate>
        <FormField
          id="portfolio-name"
          label="Name"
          value={name}
          onChange={setName}
          required
          autoComplete="off"
        />
        <FormField
          id="portfolio-description"
          label="Description"
          value={description}
          onChange={setDescription}
          type="textarea"
          autoComplete="off"
        />
        <SelectField
          id="portfolio-owner"
          label="Owner"
          value={ownerId}
          onChange={setOwnerId}
          options={[
            { value: '', label: 'Me' },
            ...members.map((member) => ({
              value: String(member.user_id),
              label: member.display_name,
            })),
          ]}
        />
        {portfolio === null ? (
          <fieldset className="space-y-2 rounded-md border border-border p-3">
            <legend className="px-1 text-label font-medium text-fg-muted">
              Link projects (optional)
            </legend>
            {projects.length === 0 ? (
              <p className="text-caption text-fg-muted">No visible projects to link.</p>
            ) : (
              <div className="grid gap-2 sm:grid-cols-2">
                {projects.map((project) => (
                  <label key={project.id} className="flex items-center gap-2 text-small text-fg">
                    <input
                      type="checkbox"
                      className="size-4 rounded border-border"
                      checked={projectIds.includes(project.id)}
                      onChange={() => toggleProject(project.id)}
                    />
                    {project.name}
                  </label>
                ))}
              </div>
            )}
          </fieldset>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button
            type="button"
            variant="ghost"
            className="touch-target"
            onClick={onClose}
            disabled={pending}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            className="touch-target"
            loading={pending}
            disabled={name.trim() === ''}
          >
            {portfolio === null ? 'Create portfolio' : 'Save portfolio'}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function PortfolioDetailPanel({
  portfolioId,
  projects,
  onEdit,
  onDeleted,
}: {
  portfolioId: number;
  projects: { id: number; name: string }[];
  onEdit: (portfolio: PortfolioDetailRead) => void;
  onDeleted: () => void;
}) {
  const portfolio = usePortfolio(portfolioId);
  const linkProject = useLinkPortfolioProject(portfolioId);
  const unlinkProject = useUnlinkPortfolioProject(portfolioId);
  const deletePortfolio = useDeletePortfolio();
  const [projectId, setProjectId] = useState('');
  const [deleteOpen, setDeleteOpen] = useState(false);

  if (portfolio.isLoading) return <Skeleton lines={5} />;
  if (portfolio.isError) {
    return (
      <ErrorState
        error={portfolio.error}
        title="Unable to load this portfolio"
        onRetry={() => void portfolio.refetch()}
      />
    );
  }
  const detail = portfolio.data;
  if (detail === undefined) return null;
  const detailProjects = detail.projects ?? [];
  const linked = new Set(detailProjects.map((project) => project.id));
  const linkable = projects.filter((project) => !linked.has(project.id));

  return (
    <Card className="space-y-4 p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-lg font-semibold text-fg">{detail.name}</h3>
            <Badge variant={healthTone(detail.health)}>
              {HEALTH_LABELS[detail.health] ?? detail.health}
            </Badge>
          </div>
          {detail.description ? (
            <p className="text-small text-fg-muted">{detail.description}</p>
          ) : null}
          <p className="text-caption text-fg-muted">
            Owned by {detail.owner_display_name ?? 'Unknown'}
            {detail.can_write ? '' : ' · read-only'}
          </p>
        </div>
        {detail.can_write ? (
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="secondary"
              className="touch-target"
              onClick={() => onEdit(detail)}
            >
              <Pencil size={14} aria-hidden="true" /> Edit portfolio
            </Button>
            <Button
              type="button"
              variant="danger-outline"
              className="touch-target"
              onClick={() => setDeleteOpen(true)}
            >
              <Trash2 size={14} aria-hidden="true" /> Delete portfolio
            </Button>
          </div>
        ) : null}
      </div>

      <Meter
        label="Completion"
        value={detail.completion_percent}
        max={100}
        tone={healthTone(detail.health) === 'neutral' ? 'info' : healthTone(detail.health)}
        showValue
      />
      <dl className="flex flex-wrap gap-4 text-small">
        <div>
          <dt className="text-fg-muted">Projects</dt>
          <dd className="font-semibold text-fg">{detail.project_count}</dd>
        </div>
        <div>
          <dt className="text-fg-muted">Tasks done</dt>
          <dd className="font-semibold text-fg">
            {detail.completed_tasks}/{detail.task_count}
          </dd>
        </div>
        <div>
          <dt className="text-fg-muted">Open</dt>
          <dd className="font-semibold text-fg">{detail.open_tasks}</dd>
        </div>
        <div>
          <dt className="text-fg-muted">Overdue</dt>
          <dd className="font-semibold text-fg">{detail.overdue_tasks}</dd>
        </div>
      </dl>

      <section className="space-y-2" aria-labelledby="portfolio-projects">
        <h4 id="portfolio-projects" className="text-base font-semibold text-fg">
          Projects ({detailProjects.length})
        </h4>
        {detailProjects.length === 0 ? (
          <p className="text-small text-fg-muted">No linked projects visible.</p>
        ) : (
          <ul className="space-y-2">
            {detailProjects.map((project) => (
              <li
                key={project.id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-border px-3 py-2 text-small"
              >
                <span className="min-w-0">
                  <span className="font-medium text-fg">{project.name}</span>{' '}
                  <span className="text-fg-muted">
                    {project.key_prefix} · {project.completion_percent}% · {project.completed_tasks}
                    /{project.task_count} done · {project.overdue_tasks} overdue
                  </span>{' '}
                  <Badge variant={healthTone(project.health)}>
                    {HEALTH_LABELS[project.health] ?? project.health}
                  </Badge>
                </span>
                {detail.can_write ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="touch-target"
                    aria-label={`Unlink project ${project.name}`}
                    onClick={() =>
                      unlinkProject.mutate(project.id, {
                        onSuccess: () => toast.success('Project unlinked'),
                        onError: (error) =>
                          toast.error(errorMessage(error, 'Could not unlink the project.')),
                      })
                    }
                  >
                    <Unlink size={14} aria-hidden="true" /> Unlink
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        {detail.can_write && linkable.length > 0 ? (
          <div className="flex flex-wrap items-end gap-2">
            <div className="min-w-48 flex-1">
              <SelectField
                id="portfolio-link-project"
                label="Add project"
                value={projectId}
                onChange={setProjectId}
                options={[
                  { value: '', label: 'Choose a project…' },
                  ...linkable.map((project) => ({
                    value: String(project.id),
                    label: project.name,
                  })),
                ]}
              />
            </div>
            <Button
              type="button"
              className="touch-target"
              onClick={() => {
                if (projectId === '') return;
                linkProject.mutate(Number(projectId), {
                  onSuccess: () => {
                    setProjectId('');
                    toast.success('Project linked');
                  },
                  onError: (error) =>
                    toast.error(errorMessage(error, 'Could not link the project.')),
                });
              }}
              disabled={projectId === ''}
              loading={linkProject.isPending}
            >
              <Link2 size={14} aria-hidden="true" /> Link project
            </Button>
          </div>
        ) : null}
      </section>

      <ConfirmDialog
        open={deleteOpen}
        title="Delete this portfolio?"
        description={`"${detail.name}" and its project links are removed. This cannot be undone.`}
        confirmLabel="Delete portfolio"
        loading={deletePortfolio.isPending}
        onCancel={() => setDeleteOpen(false)}
        onConfirm={() =>
          deletePortfolio.mutate(detail.id, {
            onSuccess: () => {
              setDeleteOpen(false);
              toast.success('Portfolio deleted');
              onDeleted();
            },
            onError: (error) => toast.error(errorMessage(error, 'Could not delete the portfolio.')),
          })
        }
      />
    </Card>
  );
}

export function PortfoliosPage() {
  const workspaces = useWorkspaces();
  const projects = useMyProjects();
  const [searchParams, setSearchParams] = useSearchParams();
  const workspaceItems = workspaces.data?.items ?? [];
  const parsedWorkspace = Number(searchParams.get('workspace'));
  const workspaceId =
    Number.isInteger(parsedWorkspace) && parsedWorkspace > 0
      ? parsedWorkspace
      : (workspaceItems[0]?.id ?? null);
  const parsedPortfolio = Number(searchParams.get('portfolio'));
  const selectedPortfolioId =
    Number.isInteger(parsedPortfolio) && parsedPortfolio > 0 ? parsedPortfolio : null;
  const workspaceVisible = workspaceItems.some((item) => item.id === workspaceId);
  const members = useWorkspaceMembers(workspaceId, workspaceVisible);
  const portfolios = usePortfolios(workspaceId);
  const [formPortfolio, setFormPortfolio] = useState<PortfolioDetailRead | null | 'create'>(null);
  const workspaceProjects = (projects.data?.items ?? []).filter(
    (project) => project.workspace_id === workspaceId && project.role !== 'viewer',
  );
  const visibleMembers = (members.data?.items ?? [])
    .filter((member) => member.role !== 'viewer')
    .map((member) => ({
      user_id: member.user_id,
      display_name: member.display_name,
    }));
  const updateUrl = (updates: Record<string, string | null>) => {
    const next = new URLSearchParams(searchParams);
    for (const [key, value] of Object.entries(updates)) {
      if (value === null || value === '') next.delete(key);
      else next.set(key, value);
    }
    setSearchParams(next, { replace: true });
  };
  const setSelectedPortfolioId = (id: number | null) =>
    updateUrl({ portfolio: id === null ? null : String(id) });

  return (
    <PageLayout
      maxWidth="xl"
      title="Portfolios"
      subtitle="Groups of projects with visibility-scoped completion and health rollups."
      actions={
        <Button
          type="button"
          className="touch-target"
          onClick={() => setFormPortfolio('create')}
          disabled={workspaceId === null}
        >
          <Plus size={16} aria-hidden="true" /> New portfolio
        </Button>
      }
    >
      {workspaces.isLoading ? (
        <Skeleton lines={3} />
      ) : workspaces.isError ? (
        <ErrorState
          error={workspaces.error}
          title="Unable to load workspaces"
          onRetry={() => void workspaces.refetch()}
        />
      ) : workspaceItems.length === 0 ? (
        <EmptyState
          title="No workspaces yet"
          description="Create a project first; portfolios live inside a workspace."
        />
      ) : (
        <div className="space-y-5">
          <div className="max-w-sm">
            <SelectField
              id="portfolios-workspace"
              label="Workspace"
              value={String(workspaceId ?? '')}
              onChange={(value) => updateUrl({ workspace: value, portfolio: null })}
              options={workspaceItems.map((item) => ({
                value: String(item.id),
                label: item.name,
              }))}
            />
          </div>
          <div className="grid gap-5 lg:grid-cols-5">
            <div className="space-y-3 lg:col-span-2">
              {portfolios.isLoading ? (
                <Skeleton lines={4} />
              ) : portfolios.isError ? (
                <ErrorState
                  error={portfolios.error}
                  title="Unable to load portfolios"
                  onRetry={() => void portfolios.refetch()}
                />
              ) : (portfolios.data?.items ?? []).length === 0 ? (
                <EmptyState
                  title="No portfolios yet"
                  description="Create a portfolio and add the projects you want to track together."
                />
              ) : (
                <ul className="space-y-3">
                  {(portfolios.data?.items ?? []).map((portfolio) => (
                    <li key={portfolio.id}>
                      <Card
                        className={
                          'space-y-2 p-3 ' +
                          (portfolio.id === selectedPortfolioId ? 'ring-2 ring-accent-500' : '')
                        }
                      >
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="min-w-0 space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-medium text-fg">{portfolio.name}</span>
                              <Badge variant={healthTone(portfolio.health)}>
                                {HEALTH_LABELS[portfolio.health] ?? portfolio.health}
                              </Badge>
                            </div>
                            <p className="text-caption text-fg-muted">{portfolioMeta(portfolio)}</p>
                          </div>
                          <Button
                            type="button"
                            variant="secondary"
                            size="sm"
                            className="touch-target"
                            aria-label={`Details for ${portfolio.name}`}
                            onClick={() => setSelectedPortfolioId(portfolio.id)}
                          >
                            Details
                          </Button>
                        </div>
                        <Meter
                          label="Completion"
                          value={portfolio.completion_percent}
                          max={100}
                          showValue
                        />
                      </Card>
                    </li>
                  ))}
                </ul>
              )}
            </div>
            <div className="space-y-3 lg:col-span-3">
              {selectedPortfolioId === null ? (
                <Card className="p-4 text-small text-fg-muted">
                  Select a portfolio to see its projects and health rollup.
                </Card>
              ) : (
                <PortfolioDetailPanel
                  portfolioId={selectedPortfolioId}
                  projects={workspaceProjects.map((project) => ({
                    id: project.id,
                    name: project.name,
                  }))}
                  onEdit={(detail) => setFormPortfolio(detail)}
                  onDeleted={() => setSelectedPortfolioId(null)}
                />
              )}
            </div>
          </div>
        </div>
      )}

      {formPortfolio !== null && workspaceId !== null ? (
        <PortfolioFormDialog
          key={formPortfolio === 'create' ? 'create' : formPortfolio.id}
          workspaceId={workspaceId}
          portfolio={formPortfolio === 'create' ? null : formPortfolio}
          projects={workspaceProjects.map((project) => ({
            id: project.id,
            name: project.name,
          }))}
          members={visibleMembers}
          onClose={() => setFormPortfolio(null)}
        />
      ) : null}
    </PageLayout>
  );
}
