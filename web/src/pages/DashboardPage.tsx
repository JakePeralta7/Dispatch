import {
  Badge,
  Button,
  ConfirmDialog,
  Dialog,
  EmptyState,
  ErrorState,
  FormField,
  PageLayout,
  Select,
  SelectField,
  Skeleton,
} from '@ui';
import { Download, Pencil, Plus, RefreshCw, Star, Trash2 } from 'lucide-react';
import { type FormEvent, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  type DashboardDetailRead,
  type DashboardSharing,
  type DashboardWidgetCreatePayload,
  type DashboardWidgetPatchPayload,
  type DashboardWidgetRead,
  useClearDefaultDashboard,
  useCreateDashboardWidget,
  useDashboard,
  useDashboardData,
  useDeleteDashboard,
  useDeleteDashboardWidget,
  useMyProjects,
  useSetDefaultDashboard,
  useUpdateDashboard,
  useUpdateDashboardWidget,
} from '../api/hooks';
import { DashboardFiltersBar } from '../components/dashboard/DashboardFiltersBar';
import { WidgetChart } from '../components/dashboard/WidgetChart';
import { WidgetDialog } from '../components/dashboard/WidgetDialog';
import { downloadCsv, SHARING_LABELS } from '../features/dashboards';

interface EditDialogProps {
  dashboard: DashboardDetailRead;
  workspaceId: number;
  pending: boolean;
  onClose: () => void;
  onSubmit: (payload: {
    name: string;
    description: string | null;
    sharing: DashboardSharing;
    project_id: number | null;
    version: number;
  }) => void;
}

function DashboardEditDialog({
  dashboard,
  workspaceId,
  pending,
  onClose,
  onSubmit,
}: EditDialogProps) {
  const projects = useMyProjects();
  const [name, setName] = useState(dashboard.name);
  const [description, setDescription] = useState(dashboard.description ?? '');
  const [sharing, setSharing] = useState<DashboardSharing>(dashboard.sharing);
  const [projectId, setProjectId] = useState(
    dashboard.project_id === null ? '' : String(dashboard.project_id),
  );
  const workspaceProjects = (projects.data?.items ?? []).filter(
    (project) => project.workspace_id === workspaceId,
  );

  const handleSubmit = (event: FormEvent) => {
    event.preventDefault();
    if (name.trim() === '') return;
    onSubmit({
      name: name.trim(),
      description: description.trim() === '' ? null : description.trim(),
      sharing,
      project_id: sharing === 'project' ? Number(projectId) : null,
      version: dashboard.version,
    });
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title="Edit dashboard"
      description="Rename it or change who can read it."
    >
      <form onSubmit={handleSubmit} className="space-y-4" noValidate>
        <FormField
          id="edit-dashboard-name"
          label="Name"
          value={name}
          onChange={setName}
          required
          autoComplete="off"
        />
        <FormField
          id="edit-dashboard-description"
          label="Description"
          value={description}
          onChange={setDescription}
          autoComplete="off"
        />
        <SelectField
          id="edit-dashboard-sharing"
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
              htmlFor="edit-dashboard-project"
              className="block text-label font-medium text-fg-muted"
            >
              Project
            </label>
            <Select
              id="edit-dashboard-project"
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
            onClick={onClose}
            disabled={pending}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            className="touch-target"
            loading={pending}
            disabled={name.trim() === '' || (sharing === 'project' && projectId === '')}
          >
            Save changes
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/**
 * One saved dashboard (EAB-96): header actions (refresh, CSV, default, edit,
 * delete), the filter form and the widget grid. Every write goes through the
 * server's version checks; a stale version surfaces as a toast, never a
 * silent overwrite.
 */
export function DashboardPage() {
  const params = useParams();
  const navigate = useNavigate();
  const parsedId = Number(params.dashboardId);
  const dashboardId = Number.isInteger(parsedId) && parsedId > 0 ? parsedId : null;
  const dashboard = useDashboard(dashboardId);
  const data = useDashboardData(dashboardId);
  const updateDashboard = useUpdateDashboard(dashboardId ?? -1);
  const deleteDashboard = useDeleteDashboard();
  const setDefault = useSetDefaultDashboard();
  const clearDefault = useClearDefaultDashboard();
  const createWidget = useCreateDashboardWidget(dashboardId ?? -1);
  const updateWidget = useUpdateDashboardWidget(dashboardId ?? -1);
  const deleteWidget = useDeleteDashboardWidget(dashboardId ?? -1);
  const [editOpen, setEditOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [widgetDialog, setWidgetDialog] = useState<{
    widget: DashboardWidgetRead | null;
  } | null>(null);
  const [deleteWidgetTarget, setDeleteWidgetTarget] = useState<DashboardWidgetRead | null>(null);

  if (dashboardId === null) {
    return (
      <PageLayout title="Dashboard">
        <ErrorState error={new Error('Invalid dashboard.')} title="Dashboard not found" />
      </PageLayout>
    );
  }

  if (dashboard.isLoading) {
    return (
      <PageLayout title="Dashboard">
        <Skeleton lines={6} />
      </PageLayout>
    );
  }

  if (dashboard.isError) {
    return (
      <PageLayout title="Dashboard">
        <ErrorState
          error={dashboard.error}
          title="Unable to load this dashboard"
          onRetry={() => void dashboard.refetch()}
        />
      </PageLayout>
    );
  }

  const detail = dashboard.data;
  if (detail === undefined) {
    return (
      <PageLayout title="Dashboard">
        <Skeleton lines={6} />
      </PageLayout>
    );
  }
  const widgets = data.data?.widgets ?? [];
  const canWrite = detail.can_write;

  const refresh = () => {
    void dashboard.refetch();
    void data.refetch();
  };

  const exportCsv = async (endpoint: string, fallback: string) => {
    try {
      await downloadCsv(endpoint, fallback);
    } catch (error) {
      toast.error(errorMessage(error, 'Could not export the CSV.'));
    }
  };

  const toggleDefault = () => {
    const mutation = detail.is_default ? clearDefault : setDefault;
    mutation.mutate(detail.id, {
      onSuccess: () =>
        toast.success(detail.is_default ? 'Default cleared' : 'Set as workspace default'),
      onError: (error) => toast.error(errorMessage(error, 'Could not change the default.')),
    });
  };

  const handleWidgetSubmit = (
    payload: DashboardWidgetCreatePayload | DashboardWidgetPatchPayload,
  ) => {
    if (widgetDialog === null) return;
    if (widgetDialog.widget === null) {
      createWidget.mutate(payload as DashboardWidgetCreatePayload, {
        onSuccess: () => {
          setWidgetDialog(null);
          toast.success('Widget added');
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not add the widget.')),
      });
      return;
    }
    updateWidget.mutate(
      { widgetId: widgetDialog.widget.id, payload: payload as DashboardWidgetPatchPayload },
      {
        onSuccess: () => {
          setWidgetDialog(null);
          toast.success('Widget updated');
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not update the widget.')),
      },
    );
  };

  return (
    <PageLayout
      maxWidth="xl"
      title={detail.name}
      subtitle={
        <span className="flex flex-wrap items-center gap-2">
          <Badge variant="neutral">{SHARING_LABELS[detail.sharing]}</Badge>
          {detail.is_default ? (
            <Badge variant="info">
              <Star size={12} aria-hidden="true" /> Default
            </Badge>
          ) : null}
          <span className="text-fg-muted">
            {detail.widget_count} widget(s)
            {detail.owner_display_name ? ' · owned by ' + detail.owner_display_name : ''}
            {' · v' + detail.version}
          </span>
          {detail.description ? (
            <span className="text-fg-muted">· {detail.description}</span>
          ) : null}
        </span>
      }
      actions={
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="secondary" className="touch-target" onClick={refresh}>
            <RefreshCw size={16} aria-hidden="true" /> Refresh
          </Button>
          <Button
            type="button"
            variant="secondary"
            className="touch-target"
            onClick={() =>
              void exportCsv('/dashboards/' + detail.id + '/export?format=csv', 'dashboard.csv')
            }
          >
            <Download size={16} aria-hidden="true" /> Export CSV
          </Button>
          <Button
            type="button"
            variant="secondary"
            className="touch-target"
            onClick={toggleDefault}
          >
            <Star size={16} aria-hidden="true" />
            {detail.is_default ? 'Clear default' : 'Make default'}
          </Button>
          {canWrite ? (
            <>
              <Button
                type="button"
                variant="secondary"
                className="touch-target"
                onClick={() => setEditOpen(true)}
              >
                <Pencil size={16} aria-hidden="true" /> Edit
              </Button>
              <Button
                type="button"
                variant="danger-outline"
                className="touch-target"
                onClick={() => setDeleteOpen(true)}
              >
                <Trash2 size={16} aria-hidden="true" /> Delete
              </Button>
            </>
          ) : null}
        </div>
      }
    >
      <div className="space-y-5">
        <DashboardFiltersBar
          key={'filters-' + detail.version}
          workspaceId={detail.workspace_id}
          initial={detail.filters}
          onApply={(filters) =>
            updateDashboard.mutate(
              // The version makes concurrent filter edits a 409, never a
              // silent last-write-wins.
              { filters, version: detail.version },
              {
                onSuccess: () => toast.success('Filters applied'),
                onError: (error) =>
                  toast.error(errorMessage(error, 'Could not apply the filters.')),
              },
            )
          }
          pending={updateDashboard.isPending}
        />

        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-lg font-semibold text-fg">Widgets</h2>
          {canWrite ? (
            <Button
              type="button"
              className="touch-target"
              onClick={() => setWidgetDialog({ widget: null })}
            >
              <Plus size={16} aria-hidden="true" /> Add widget
            </Button>
          ) : null}
        </div>

        {data.isLoading ? (
          <Skeleton lines={6} />
        ) : data.isError ? (
          <ErrorState
            error={data.error}
            title="Unable to load the report data"
            onRetry={() => void data.refetch()}
          />
        ) : widgets.length === 0 ? (
          <EmptyState
            title="No widgets yet"
            description="Add a count, completion, overdue or workload widget to this dashboard."
          />
        ) : (
          <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
            {widgets.map((widget) => {
              const saved =
                widget.widget_id === null
                  ? undefined
                  : detail.widgets.find((item) => item.id === widget.widget_id);
              return (
                <WidgetChart
                  key={widget.widget_id ?? widget.title}
                  widget={widget}
                  actions={
                    widget.widget_id === null ? null : (
                      <div className="flex items-center gap-1">
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          className="touch-target"
                          aria-label={'Export ' + widget.title + ' as CSV'}
                          title="Export widget CSV"
                          onClick={() =>
                            void exportCsv(
                              '/dashboards/' +
                                detail.id +
                                '/widgets/' +
                                widget.widget_id +
                                '/export?format=csv',
                              'widget.csv',
                            )
                          }
                        >
                          <Download size={14} aria-hidden="true" />
                        </Button>
                        {canWrite ? (
                          <>
                            <Button
                              type="button"
                              size="icon"
                              variant="ghost"
                              className="touch-target"
                              aria-label={'Edit ' + widget.title}
                              title="Edit widget"
                              onClick={() => setWidgetDialog({ widget: saved ?? null })}
                              disabled={saved === undefined}
                            >
                              <Pencil size={14} aria-hidden="true" />
                            </Button>
                            <Button
                              type="button"
                              size="icon"
                              variant="ghost"
                              className="touch-target"
                              aria-label={'Delete ' + widget.title}
                              title="Delete widget"
                              onClick={() => setDeleteWidgetTarget(saved ?? null)}
                              disabled={saved === undefined}
                            >
                              <Trash2 size={14} aria-hidden="true" />
                            </Button>
                          </>
                        ) : null}
                      </div>
                    )
                  }
                />
              );
            })}
          </div>
        )}

        {data.data ? (
          <p className="text-caption text-fg-muted">
            Generated {new Date(data.data.generated_at).toLocaleString()} across{' '}
            {data.data.project_ids.length} visible project(s).
          </p>
        ) : null}
      </div>

      {editOpen ? (
        <DashboardEditDialog
          dashboard={detail}
          workspaceId={detail.workspace_id}
          pending={updateDashboard.isPending}
          onClose={() => setEditOpen(false)}
          onSubmit={(payload) =>
            updateDashboard.mutate(payload, {
              onSuccess: () => {
                setEditOpen(false);
                toast.success('Dashboard updated');
              },
              onError: (error) =>
                toast.error(errorMessage(error, 'Could not update the dashboard.')),
            })
          }
        />
      ) : null}

      {widgetDialog !== null ? (
        <WidgetDialog
          key={widgetDialog.widget === null ? 'create' : 'edit-' + widgetDialog.widget.id}
          widget={widgetDialog.widget}
          workspaceId={detail.workspace_id}
          pending={createWidget.isPending || updateWidget.isPending}
          onClose={() => setWidgetDialog(null)}
          onSubmit={handleWidgetSubmit}
        />
      ) : null}

      <ConfirmDialog
        open={deleteOpen}
        title="Delete this dashboard?"
        description={'"' + detail.name + '" and its widgets are removed. This cannot be undone.'}
        confirmLabel="Delete dashboard"
        loading={deleteDashboard.isPending}
        onCancel={() => setDeleteOpen(false)}
        onConfirm={() =>
          deleteDashboard.mutate(detail.id, {
            onSuccess: () => {
              setDeleteOpen(false);
              toast.success('Dashboard deleted');
              navigate('/dashboards');
            },
            onError: (error) => toast.error(errorMessage(error, 'Could not delete the dashboard.')),
          })
        }
      />

      <ConfirmDialog
        open={deleteWidgetTarget !== null}
        title="Delete this widget?"
        description={
          deleteWidgetTarget === null ? undefined : '"' + deleteWidgetTarget.title + '" is removed.'
        }
        confirmLabel="Delete widget"
        loading={deleteWidget.isPending}
        onCancel={() => setDeleteWidgetTarget(null)}
        onConfirm={() => {
          if (deleteWidgetTarget === null) return;
          deleteWidget.mutate(deleteWidgetTarget.id, {
            onSuccess: () => {
              setDeleteWidgetTarget(null);
              toast.success('Widget deleted');
            },
            onError: (error) => toast.error(errorMessage(error, 'Could not delete the widget.')),
          });
        }}
      />
    </PageLayout>
  );
}
