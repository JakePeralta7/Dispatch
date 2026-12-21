import { Button, ErrorState, PageLayout, Skeleton } from '@ui';
import { ArrowLeft, Download, RefreshCw } from 'lucide-react';
import { Link, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import { useProject, useProjectDashboard } from '../api/hooks';
import { WidgetChart } from '../components/dashboard/WidgetChart';
import { downloadCsv } from '../features/dashboards';

/**
 * The built-in project dashboard (EAB-96): seven read-only widgets over one
 * project (status/assignee/priority counts, completion over time, overdue and
 * workload). Nothing is stored; saved dashboards live under /dashboards.
 */
export function ProjectDashboardPage() {
  const params = useParams();
  const parsedId = Number(params.projectId);
  const projectId = Number.isInteger(parsedId) && parsedId > 0 ? parsedId : null;
  const project = useProject(projectId);
  const report = useProjectDashboard(projectId);

  if (projectId === null) {
    return (
      <PageLayout title="Project dashboard">
        <ErrorState error={new Error('Invalid project.')} title="Project not found" />
      </PageLayout>
    );
  }

  return (
    <PageLayout
      maxWidth="xl"
      title={(project.data?.name ?? 'Project') + ' dashboard'}
      subtitle={
        <span className="flex flex-wrap items-center gap-2">
          <Link
            to={'/projects/' + projectId}
            className="inline-flex items-center gap-1 text-accent-600"
          >
            <ArrowLeft size={14} aria-hidden="true" />
            {project.data?.name ?? 'Back to project'}
          </Link>
          <span className="text-fg-muted">
            Live report: counts, completion, overdue work and workload.
          </span>
        </span>
      }
      actions={
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            variant="secondary"
            className="touch-target"
            onClick={() => void report.refetch()}
          >
            <RefreshCw size={16} aria-hidden="true" /> Refresh
          </Button>
          <Button
            type="button"
            variant="secondary"
            className="touch-target"
            onClick={() => {
              void downloadCsv(
                '/projects/' + projectId + '/dashboard/export?format=csv',
                'project-dashboard.csv',
              ).catch((error: unknown) =>
                toast.error(errorMessage(error, 'Could not export the CSV.')),
              );
            }}
          >
            <Download size={16} aria-hidden="true" /> Export CSV
          </Button>
        </div>
      }
    >
      {report.isLoading ? (
        <Skeleton lines={6} />
      ) : report.isError ? (
        <ErrorState
          error={report.error}
          title="Unable to load the project dashboard"
          onRetry={() => void report.refetch()}
        />
      ) : report.data === undefined ? (
        <Skeleton lines={6} />
      ) : (
        <div className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
            {report.data.widgets.map((widget) => (
              <WidgetChart key={widget.title} widget={widget} />
            ))}
          </div>
          <p className="text-caption text-fg-muted">
            Generated {new Date(report.data.generated_at).toLocaleString()} for{' '}
            {report.data.project_ids.length} project.
          </p>
        </div>
      )}
    </PageLayout>
  );
}
