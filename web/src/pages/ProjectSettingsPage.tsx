import { Badge, Breadcrumbs, Button, ErrorState, PageLayout, Skeleton } from '@ui';
import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { useProject, useWorkspaces } from '../api/hooks';
import { BoardsSection } from '../components/project-settings/BoardsSection';
import { ProjectDetailsSection } from '../components/project-settings/ProjectDetailsSection';
import { ProjectMembersSection } from '../components/project-settings/ProjectMembersSection';
import { ShareLinksSection } from '../components/project-settings/ShareLinksSection';
import { StatusesSection } from '../components/project-settings/StatusesSection';
import { SaveProjectTemplateDialog } from '../components/templates/SaveProjectTemplateDialog';
import { roleLabel } from '../features/admin/roles';

function parseId(raw: string | undefined): number | null {
  const parsed = raw === undefined ? Number.NaN : Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

/**
 * Project administration: details (rename, description, archive, typed
 * delete), members and roles, status CRUD with ordering/WIP/default, and
 * board CRUD. Visibility follows the project-private model: an invisible
 * project is a 404 page, while role-limited controls are hidden and any
 * server 403 is surfaced inline.
 */
export function ProjectSettingsPage() {
  const params = useParams();
  const projectId = parseId(params.projectId);
  const project = useProject(projectId);
  const workspaces = useWorkspaces(projectId !== null);
  const [saveTemplateOpen, setSaveTemplateOpen] = useState(false);

  if (projectId === null) {
    return (
      <PageLayout title="Project settings">
        <ErrorState error={new Error('Invalid project.')} title="Project not found" />
      </PageLayout>
    );
  }

  if (project.isLoading) {
    return (
      <PageLayout title="Project settings">
        <Skeleton lines={3} />
      </PageLayout>
    );
  }

  if (project.isError || project.data === undefined) {
    return (
      <PageLayout title="Project settings">
        <ErrorState
          error={project.error}
          title="Unable to load this project"
          onRetry={() => void project.refetch()}
        />
      </PageLayout>
    );
  }

  const data = project.data;
  const workspaceRole = workspaces.data?.items.find(
    (workspace) => workspace.id === data.workspace_id,
  )?.role;
  const canManage = data.role === 'admin' || data.role === 'owner';
  // Saving snapshots into the workspace library needs workspace member+ as
  // well as project member+ (a workspace viewer is 403 even as project member).
  const canSaveTemplate =
    data.role !== 'viewer' &&
    (workspaceRole === 'member' || workspaceRole === 'admin' || workspaceRole === 'owner');
  const canDelete = data.role === 'owner' || workspaceRole === 'admin' || workspaceRole === 'owner';

  return (
    <PageLayout
      maxWidth="md"
      title={`${data.name} settings`}
      subtitle={
        <span className="inline-flex flex-wrap items-center gap-2">
          <Badge variant="neutral" className="font-mono tabular-nums">
            {data.key_prefix}
          </Badge>
          <Badge variant="neutral">{roleLabel(data.role)}</Badge>
          {data.is_archived ? <Badge variant="warning">Archived</Badge> : null}
        </span>
      }
      breadcrumbs={
        <Breadcrumbs
          items={[
            { label: 'My Projects', to: '/' },
            { label: data.name, to: `/projects/${projectId}` },
            { label: 'Settings' },
          ]}
        />
      }
      actions={
        <div className="flex flex-wrap gap-2">
          {canSaveTemplate ? (
            <Button
              type="button"
              className="touch-target"
              onClick={() => setSaveTemplateOpen(true)}
            >
              Save as template
            </Button>
          ) : null}
          {workspaceRole !== undefined ? (
            <Button asChild variant="secondary" className="touch-target">
              <Link to={`/workspaces/${data.workspace_id}/settings`}>Workspace settings</Link>
            </Button>
          ) : null}
        </div>
      }
    >
      <div className="space-y-6">
        <ProjectDetailsSection project={data} canManage={canManage} canDelete={canDelete} />
        <ProjectMembersSection project={data} />
        <ShareLinksSection project={data} />
        <StatusesSection project={data} />
        <BoardsSection project={data} />
      </div>
      {saveTemplateOpen ? (
        <SaveProjectTemplateDialog
          workspaceId={data.workspace_id}
          projectId={data.id}
          projectName={data.name}
          onClose={() => setSaveTemplateOpen(false)}
        />
      ) : null}
    </PageLayout>
  );
}
