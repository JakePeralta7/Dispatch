import {
  Alert,
  Badge,
  Button,
  ErrorState,
  Field,
  Input,
  PageLayout,
  Select,
  Skeleton,
  Switch,
} from '@ui';
import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { ApiError } from '../api/client';
import { errorMessage } from '../api/errors';
import {
  type NotificationPreferenceRead,
  useCreateNotificationMute,
  useDeleteNotificationMute,
  useMyProjects,
  useNotificationMutes,
  useNotificationPreferences,
  useUpdateNotificationPreferences,
} from '../api/hooks';
import { PushDevices } from '../features/settings/PushDevices';

const CADENCE_OPTIONS = [
  { value: 'immediate', label: 'Immediately' },
  { value: 'daily', label: 'Daily digest' },
  { value: 'weekly', label: 'Weekly digest' },
  { value: 'off', label: 'Off' },
] as const;

/**
 * Per-user notification routing (E06): in-app/email switches, digest cadence
 * and timezone, plus project/task mutes. Saves are versioned, so a concurrent
 * change answers 409 and the page offers a reload instead of overwriting it.
 */
export function NotificationPreferencesPage() {
  const preferences = useNotificationPreferences();
  const update = useUpdateNotificationPreferences();
  const mutes = useNotificationMutes();
  const projects = useMyProjects();
  const createMute = useCreateNotificationMute();
  const deleteMute = useDeleteNotificationMute();

  const [form, setForm] = useState<NotificationPreferenceRead | null>(null);
  const [conflict, setConflict] = useState(false);
  const [muteProject, setMuteProject] = useState('');
  const [muteTask, setMuteTask] = useState('');

  useEffect(() => {
    if (preferences.data) {
      setForm(preferences.data);
      setConflict(false);
    }
  }, [preferences.data]);

  if (preferences.isError) {
    return (
      <PageLayout title="Notifications" maxWidth="md">
        <ErrorState
          error={preferences.error}
          title="Unable to load notification preferences"
          onRetry={() => void preferences.refetch()}
        />
      </PageLayout>
    );
  }
  if (preferences.isLoading || !form) {
    return (
      <PageLayout title="Notifications" maxWidth="md">
        <Skeleton lines={5} />
      </PageLayout>
    );
  }

  const digestBatched = form.digest_cadence === 'daily' || form.digest_cadence === 'weekly';

  const save = () => {
    update.mutate(
      {
        expected_version: form.version,
        in_app_enabled: form.in_app_enabled,
        email_enabled: form.email_enabled,
        push_enabled: form.push_enabled,
        digest_cadence: form.digest_cadence,
        digest_hour: form.digest_hour,
        timezone: form.timezone,
      },
      {
        onSuccess: () => toast.success('Notification preferences saved'),
        onError: (error) => {
          if (error instanceof ApiError && error.status === 409) {
            setConflict(true);
            return;
          }
          toast.error(errorMessage(error, 'Could not save notification preferences.'));
        },
      },
    );
  };

  return (
    <PageLayout
      title="Notifications"
      subtitle="Choose what reaches you in the app and by email. Instance SMTP delivery is configured by an administrator."
      maxWidth="md"
    >
      <div className="space-y-6">
        {conflict ? (
          <Alert variant="warning" role="alert">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <p>These preferences changed elsewhere. Reload before editing again.</p>
              <Button
                type="button"
                variant="secondary"
                size="sm"
                className="touch-target"
                onClick={() => void preferences.refetch()}
                loading={preferences.isFetching}
              >
                Reload
              </Button>
            </div>
          </Alert>
        ) : null}

        <section
          aria-labelledby="notification-routing"
          className="space-y-5 rounded-lg border border-border bg-bg-surface p-4 sm:p-6"
        >
          <div className="flex flex-wrap items-center gap-2">
            <h2 id="notification-routing" className="text-section-title text-fg">
              Delivery
            </h2>
            <Badge variant="neutral">Version {form.version}</Badge>
          </div>

          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 space-y-1">
              <p className="text-sm font-medium text-fg-muted">In-app notifications</p>
              <p className="text-xs text-fg-faint">
                When off, the Inbox and its unread badge are empty for you.
              </p>
            </div>
            <Switch
              aria-label="In-app notifications"
              checked={form.in_app_enabled}
              onCheckedChange={(checked) => setForm({ ...form, in_app_enabled: checked })}
            />
          </div>

          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 space-y-1">
              <p className="text-sm font-medium text-fg-muted">Email notifications</p>
              <p className="text-xs text-fg-faint">
                Mentions, assignments, comments, approvals and reminders. Unsubscribe links in every
                message turn this off too. New accounts default to a daily digest until you change
                the cadence.
              </p>
            </div>
            <Switch
              aria-label="Email notifications"
              checked={form.email_enabled}
              onCheckedChange={(checked) => setForm({ ...form, email_enabled: checked })}
            />
          </div>

          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 space-y-1">
              <p className="text-sm font-medium text-fg-muted">Push notifications</p>
              <p className="text-xs text-fg-faint">
                Background alerts on devices you enable below. Turn off to stop every push while
                keeping the subscriptions registered.
              </p>
            </div>
            <Switch
              aria-label="Push notifications"
              checked={form.push_enabled}
              onCheckedChange={(checked) => setForm({ ...form, push_enabled: checked })}
            />
          </div>

          <Field
            id="notification-cadence"
            label="Email cadence"
            hint="Immediate sends one email per event; daily/weekly batch into a digest."
          >
            <Select
              id="notification-cadence"
              value={form.digest_cadence}
              disabled={!form.email_enabled}
              onChange={(event) =>
                setForm({
                  ...form,
                  digest_cadence: event.target
                    .value as NotificationPreferenceRead['digest_cadence'],
                })
              }
            >
              {CADENCE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          </Field>

          <div className="grid gap-4 sm:grid-cols-2">
            <Field
              id="notification-digest-hour"
              label="Digest hour"
              hint="Local hour (0-23) a daily/weekly digest may send."
            >
              <Input
                id="notification-digest-hour"
                type="number"
                min={0}
                max={23}
                value={String(form.digest_hour)}
                disabled={!digestBatched || !form.email_enabled}
                onChange={(event) => setForm({ ...form, digest_hour: Number(event.target.value) })}
              />
            </Field>
            <Field
              id="notification-timezone"
              label="Timezone"
              hint="IANA name such as Europe/Berlin; decides your digest day."
            >
              <Input
                id="notification-timezone"
                value={form.timezone}
                onChange={(event) => setForm({ ...form, timezone: event.target.value })}
                autoComplete="off"
              />
            </Field>
          </div>

          <Button type="button" className="touch-target" onClick={save} loading={update.isPending}>
            Save preferences
          </Button>
        </section>

        <PushDevices />

        <section
          aria-labelledby="notification-mutes"
          className="space-y-4 rounded-lg border border-border bg-bg-surface p-4 sm:p-6"
        >
          <div className="space-y-1">
            <h2 id="notification-mutes" className="text-section-title text-fg">
              Muted projects and tasks
            </h2>
            <p className="text-small text-fg-muted">
              Muted targets are hidden from your Inbox and send no email.
            </p>
          </div>

          {mutes.isLoading ? (
            <Skeleton lines={2} />
          ) : (mutes.data?.items ?? []).length === 0 ? (
            <p className="text-small text-fg-muted">Nothing is muted.</p>
          ) : (
            <ul className="divide-y divide-border rounded-md border border-border">
              {(mutes.data?.items ?? []).map((mute) => (
                <li key={mute.id} className="flex flex-wrap items-center gap-2 px-3 py-2">
                  <span className="text-fg">
                    {mute.project_id != null
                      ? (mute.project_name ?? `Project ${mute.project_id}`)
                      : `${mute.task_key ?? `Task ${mute.task_id}`}${
                          mute.task_title ? `: ${mute.task_title}` : ''
                        }`}
                  </span>
                  <span className="text-caption text-fg-muted">
                    {mute.project_id != null ? 'Project' : 'Task'}
                  </span>
                  <Button
                    type="button"
                    variant="danger-outline"
                    size="sm"
                    className="ms-auto touch-target"
                    loading={deleteMute.isPending && deleteMute.variables === mute.id}
                    onClick={() =>
                      deleteMute.mutate(mute.id, {
                        onSuccess: () => toast.success('Unmuted'),
                        onError: (error) => toast.error(errorMessage(error, 'Could not unmute.')),
                      })
                    }
                  >
                    Unmute
                  </Button>
                </li>
              ))}
            </ul>
          )}

          <div className="flex flex-wrap items-end gap-3">
            <label
              htmlFor="mute-project-select"
              className="flex min-w-48 flex-col gap-1 text-sm text-fg-muted"
            >
              <span>Mute a project</span>
              <Select
                id="mute-project-select"
                value={muteProject}
                onChange={(event) => setMuteProject(event.target.value)}
              >
                <option value="">Choose a project</option>
                {(projects.data?.items ?? []).map((project) => (
                  <option key={project.id} value={project.id}>
                    {project.name}
                  </option>
                ))}
              </Select>
            </label>
            <Button
              type="button"
              variant="secondary"
              className="touch-target"
              disabled={muteProject === '' || createMute.isPending}
              onClick={() =>
                createMute.mutate(
                  { project_id: Number(muteProject) },
                  {
                    onSuccess: () => {
                      setMuteProject('');
                      toast.success('Project muted');
                    },
                    onError: (error) => toast.error(errorMessage(error, 'Could not mute project.')),
                  },
                )
              }
            >
              Mute project
            </Button>
          </div>

          <div className="flex flex-wrap items-end gap-3">
            <Field id="mute-task-id" label="Mute a task" hint="Task id from the task URL.">
              <Input
                id="mute-task-id"
                type="number"
                min={1}
                value={muteTask}
                onChange={(event) => setMuteTask(event.target.value)}
              />
            </Field>
            <Button
              type="button"
              variant="secondary"
              className="touch-target"
              disabled={muteTask === '' || createMute.isPending}
              onClick={() =>
                createMute.mutate(
                  { task_id: Number(muteTask) },
                  {
                    onSuccess: () => {
                      setMuteTask('');
                      toast.success('Task muted');
                    },
                    onError: (error) => toast.error(errorMessage(error, 'Could not mute task.')),
                  },
                )
              }
            >
              Mute task
            </Button>
          </div>
        </section>
      </div>
    </PageLayout>
  );
}
