import { Badge, Breadcrumbs, Button, EmptyState, ErrorState, PageLayout, Skeleton } from '@ui';
import { useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { toast } from 'sonner';
import {
  type ProjectTemplateRead,
  useProjectTemplates,
  useTaskTemplates,
  useUpdateProjectTemplate,
  useUpdateTaskTemplate,
  useWorkspace,
} from '../api/hooks';
import { CreateTaskTemplateDialog } from '../components/templates/CreateTaskTemplateDialog';
import { InstantiateProjectTemplateDialog } from '../components/templates/InstantiateProjectTemplateDialog';

function parseId(raw: string | undefined): number | null {
  const parsed = raw === undefined ? Number.NaN : Number(raw);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

function relativeLabel(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleDateString();
}

/**
 * Workspace template library: project templates (save-from-project happens
 * in project settings) with an instantiate dialog, and reusable task
 * templates. Reads are viewer+, creating and instantiating is member+, and
 * archiving is admin+ -- the role is taken from the workspace read and any
 * server 403 is surfaced as a toast instead of being guessed client-side.
 */
export function TemplatesPage() {
  const params = useParams();
  const workspaceId = parseId(params.workspaceId);
  const workspace = useWorkspace(workspaceId);
  const projectTemplates = useProjectTemplates(workspaceId);
  const taskTemplates = useTaskTemplates(workspaceId);
  const archiveProjectTemplate = useUpdateProjectTemplate(workspaceId ?? -1);
  const archiveTaskTemplate = useUpdateTaskTemplate(workspaceId ?? -1);
  const [instantiateTarget, setInstantiateTarget] = useState<ProjectTemplateRead | null>(null);
  const [createTaskTemplateOpen, setCreateTaskTemplateOpen] = useState(false);

  if (workspaceId === null) {
    return (
      <PageLayout title="Templates">
        <ErrorState error={new Error('Invalid workspace.')} title="Workspace not found" />
      </PageLayout>
    );
  }

  if (workspace.isLoading) {
    return (
      <PageLayout title="Templates">
        <Skeleton lines={3} />
      </PageLayout>
    );
  }

  if (workspace.isError || workspace.data === undefined) {
    return (
      <PageLayout title="Templates">
        <ErrorState
          error={workspace.error}
          title="Unable to load this workspace"
          onRetry={() => void workspace.refetch()}
        />
      </PageLayout>
    );
  }

  const role = workspace.data.role;
  const canWrite = role !== 'viewer';
  const canManage = role === 'admin' || role === 'owner';
  const projectItems = projectTemplates.data?.items ?? [];
  const taskItems = taskTemplates.data?.items ?? [];

  const handleArchiveProject = (template: ProjectTemplateRead) => {
    archiveProjectTemplate.mutate(
      { templateId: template.id, payload: { is_archived: true } },
      {
        onSuccess: () => toast.success('Project template archived'),
        onError: () => toast.error('Could not archive the template.'),
      },
    );
  };

  return (
    <PageLayout
      title="Templates"
      subtitle={`Reusable starting points in ${workspace.data.name}`}
      breadcrumbs={
        <Breadcrumbs items={[{ label: 'My Projects', to: '/' }, { label: 'Templates' }]} />
      }
      actions={
        canWrite ? (
          <Button
            type="button"
            className="touch-target"
            onClick={() => setCreateTaskTemplateOpen(true)}
          >
            New task template
          </Button>
        ) : undefined
      }
    >
      <div className="space-y-8">
        <section aria-labelledby="project-templates-heading" className="space-y-3">
          <div>
            <h2 id="project-templates-heading" className="text-heading-sm font-semibold text-fg">
              Project templates
            </h2>
            <p className="text-small text-fg-muted">
              Save a project as a template from its settings, then create a new project from it
              here.
            </p>
          </div>
          {projectTemplates.isLoading ? (
            <Skeleton lines={2} />
          ) : projectTemplates.isError ? (
            <ErrorState
              error={projectTemplates.error}
              title="Unable to load project templates"
              onRetry={() => void projectTemplates.refetch()}
            />
          ) : projectItems.length === 0 ? (
            <EmptyState
              title="No project templates yet"
              description="Open a project's settings and choose Save as template."
              action={
                <Button asChild variant="secondary" className="touch-target">
                  <Link to="/">Browse projects</Link>
                </Button>
              }
            />
          ) : (
            <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {projectItems.map((template) => (
                <li
                  key={template.id}
                  className="flex flex-col gap-3 rounded-lg border border-border bg-bg-surface p-4"
                >
                  <div className="space-y-1">
                    <h3 className="font-medium text-fg">{template.name}</h3>
                    {template.description ? (
                      <p className="text-small text-fg-muted">{template.description}</p>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    <Badge variant="neutral">{template.task_count} tasks</Badge>
                    {template.subtask_count > 0 ? (
                      <Badge variant="neutral">{template.subtask_count} subtasks</Badge>
                    ) : null}
                    <Badge variant="neutral">{template.status_count} statuses</Badge>
                    {template.field_count > 0 ? (
                      <Badge variant="neutral">{template.field_count} fields</Badge>
                    ) : null}
                  </div>
                  <p className="text-caption text-fg-faint">
                    Updated {relativeLabel(template.updated_at)}
                  </p>
                  <div className="mt-auto flex flex-wrap gap-2">
                    <Button
                      type="button"
                      size="sm"
                      className="touch-target"
                      disabled={!canWrite}
                      onClick={() => setInstantiateTarget(template)}
                    >
                      Use template
                    </Button>
                    {canManage ? (
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        className="touch-target"
                        loading={archiveProjectTemplate.isPending}
                        onClick={() => handleArchiveProject(template)}
                      >
                        Archive
                      </Button>
                    ) : null}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section aria-labelledby="task-templates-heading" className="space-y-3">
          <div>
            <h2 id="task-templates-heading" className="text-heading-sm font-semibold text-fg">
              Task templates
            </h2>
            <p className="text-small text-fg-muted">
              Reusable task defaults, subtasks, tags and custom-field values. Apply one from the New
              task dialog.
            </p>
          </div>
          {taskTemplates.isLoading ? (
            <Skeleton lines={2} />
          ) : taskTemplates.isError ? (
            <ErrorState
              error={taskTemplates.error}
              title="Unable to load task templates"
              onRetry={() => void taskTemplates.refetch()}
            />
          ) : taskItems.length === 0 ? (
            <EmptyState
              title="No task templates yet"
              description="Create one to prefill repeated tasks and their subtasks."
            />
          ) : (
            <ul className="divide-y divide-border rounded-lg border border-border bg-bg-surface">
              {taskItems.map((template) => (
                <li key={template.id} className="flex flex-wrap items-center gap-3 px-4 py-3">
                  <div className="min-w-0 flex-1">
                    <p className="font-medium text-fg">{template.name}</p>
                    <p className="truncate text-small text-fg-muted">{template.title}</p>
                  </div>
                  <Badge variant="neutral">{template.priority}</Badge>
                  {template.tag_names.map((tag) => (
                    <Badge key={tag} variant="info">
                      {tag}
                    </Badge>
                  ))}
                  {template.subtasks.length > 0 ? (
                    <Badge variant="neutral">{template.subtasks.length} subtasks</Badge>
                  ) : null}
                  {canManage ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="touch-target"
                      loading={archiveTaskTemplate.isPending}
                      onClick={() =>
                        archiveTaskTemplate.mutate(
                          { templateId: template.id, payload: { is_archived: true } },
                          {
                            onSuccess: () => toast.success('Task template archived'),
                            onError: () => toast.error('Could not archive the template.'),
                          },
                        )
                      }
                    >
                      Archive
                    </Button>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </section>
      </div>
      {instantiateTarget !== null ? (
        <InstantiateProjectTemplateDialog
          workspaceId={workspaceId}
          template={instantiateTarget}
          onClose={() => setInstantiateTarget(null)}
        />
      ) : null}
      {createTaskTemplateOpen ? (
        <CreateTaskTemplateDialog
          workspaceId={workspaceId}
          onClose={() => setCreateTaskTemplateOpen(false)}
        />
      ) : null}
    </PageLayout>
  );
}
