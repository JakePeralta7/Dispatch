import {
  Badge,
  Button,
  Dialog,
  EmptyState,
  ErrorState,
  FormField,
  PageLayout,
  Select,
  SelectField,
  Skeleton,
} from '@ui';
import { Plus, Star } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  type DashboardSharing,
  useCreateDashboard,
  useDashboards,
  useMyProjects,
  useWorkspaces,
} from '../api/hooks';
import { SHARING_LABELS } from '../features/dashboards';

/**
 * Workspace dashboard index (EAB-96): pick a workspace, list every dashboard
 * the caller can read (own plus project/workspace shared) and create one.
 */
export function DashboardsPage() {
  const navigate = useNavigate();
  const workspaces = useWorkspaces();
  const projects = useMyProjects();
  const [selectedWorkspace, setSelectedWorkspace] = useState<number | null>(null);
  const workspaceItems = workspaces.data?.items ?? [];
  const workspaceId = selectedWorkspace ?? workspaceItems[0]?.id ?? null;
  const workspace = workspaceItems.find((item) => item.id === workspaceId);
  const dashboards = useDashboards(workspaceId);
  const createDashboard = useCreateDashboard(workspaceId ?? -1);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [name, setName] = useState('');
  const [sharing, setSharing] = useState<DashboardSharing>('private');
  const [projectId, setProjectId] = useState('');
  const workspaceProjects = (projects.data?.items ?? []).filter(
    (project) => project.workspace_id === workspaceId,
  );

  const openDialog = () => {
    setName('');
    setSharing('private');
    setProjectId('');
    setDialogOpen(true);
  };

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (name.trim() === '') return;
    createDashboard.mutate(
      {
        name: name.trim(),
        sharing,
        ...(sharing === 'project' && projectId !== '' ? { project_id: Number(projectId) } : {}),
      },
      {
        onSuccess: (created) => {
          setDialogOpen(false);
          toast.success('Dashboard created');
          navigate('/dashboards/' + created.id);
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not create the dashboard.')),
      },
    );
  };

  return (
    <PageLayout
      maxWidth="xl"
      title="Dashboards"
      subtitle="Saved reports across your projects: counts, completion, overdue work and workload."
      actions={
        <Button
          type="button"
          className="touch-target"
          onClick={openDialog}
          disabled={workspaceId === null}
        >
          <Plus size={16} aria-hidden="true" /> New dashboard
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
          description="Create a project first; dashboards live inside a workspace."
        />
      ) : (
        <div className="space-y-4">
          {workspaceItems.length > 1 ? (
            <div className="max-w-sm">
              <SelectField
                id="dashboard-workspace"
                label="Workspace"
                value={String(workspaceId ?? '')}
                onChange={(value) => setSelectedWorkspace(Number(value))}
                options={workspaceItems.map((item) => ({
                  value: String(item.id),
                  label: item.name,
                }))}
              />
            </div>
          ) : (
            <p className="text-small text-fg-muted">
              Workspace: <span className="font-medium text-fg">{workspace?.name ?? '…'}</span>
            </p>
          )}

          {dashboards.isLoading ? (
            <Skeleton lines={4} />
          ) : dashboards.isError ? (
            <ErrorState
              error={dashboards.error}
              title="Unable to load dashboards"
              onRetry={() => void dashboards.refetch()}
            />
          ) : (dashboards.data?.items ?? []).length === 0 ? (
            <EmptyState
              title="No dashboards yet"
              description="Create a dashboard, add widgets and share it with a project or the whole workspace."
            />
          ) : (
            <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
              {(dashboards.data?.items ?? []).map((dashboard) => (
                <li key={dashboard.id}>
                  <Link
                    to={'/dashboards/' + dashboard.id}
                    className="focus-ring flex flex-wrap items-center gap-3 px-4 py-3 hover:bg-bg-muted"
                  >
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-2">
                        <span className="truncate font-medium text-fg">{dashboard.name}</span>
                        {dashboard.is_default ? (
                          <Badge variant="info">
                            <Star size={12} aria-hidden="true" /> Default
                          </Badge>
                        ) : null}
                        <Badge variant="neutral">{SHARING_LABELS[dashboard.sharing]}</Badge>
                      </span>
                      <span className="mt-1 block text-caption text-fg-muted">
                        {dashboard.widget_count} widget(s)
                        {dashboard.owner_display_name
                          ? ' · owned by ' + dashboard.owner_display_name
                          : ''}
                        {dashboard.description ? ' · ' + dashboard.description : ''}
                      </span>
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <Dialog
        open={dialogOpen}
        onOpenChange={(open) => {
          if (!open && !createDashboard.isPending) setDialogOpen(false);
        }}
        title="New dashboard"
        description="Name it, choose who can read it, then add widgets."
      >
        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          <FormField
            id="dashboard-name"
            label="Name"
            value={name}
            onChange={setName}
            required
            autoComplete="off"
          />
          <SelectField
            id="dashboard-sharing"
            label="Who can see it"
            value={sharing}
            onChange={(value) => setSharing(value as DashboardSharing)}
            options={[
              { value: 'private', label: 'Private (only me)' },
              { value: 'project', label: 'Project members' },
              { value: 'workspace', label: 'Whole workspace' },
            ]}
          />
          {sharing === 'project' ? (
            <div className="space-y-1.5">
              <label
                htmlFor="dashboard-project"
                className="block text-label font-medium text-fg-muted"
              >
                Project
              </label>
              <Select
                id="dashboard-project"
                value={projectId}
                onChange={(event) => setProjectId(event.target.value)}
                required
              >
                <option value="">Choose a project…</option>
                {workspaceProjects.map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </Select>
            </div>
          ) : null}
          <div className="flex justify-end gap-2">
            <Button
              type="button"
              variant="ghost"
              className="touch-target"
              onClick={() => setDialogOpen(false)}
              disabled={createDashboard.isPending}
            >
              Cancel
            </Button>
            <Button
              type="submit"
              className="touch-target"
              loading={createDashboard.isPending}
              disabled={name.trim() === '' || (sharing === 'project' && projectId === '')}
            >
              Create dashboard
            </Button>
          </div>
        </form>
      </Dialog>
    </PageLayout>
  );
}
