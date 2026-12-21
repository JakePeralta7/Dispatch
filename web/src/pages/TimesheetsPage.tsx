/**
 * Weekly timesheets page (EAB-101): own week with submit/withdraw/export,
 * plus a workspace-admin team list with approve/reject review controls.
 * URL search params own the workspace, week, user and status filters.
 */
import {
  Badge,
  Button,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  FormField,
  PageLayout,
  SelectField,
  Skeleton,
} from '@ui';
import { ChevronLeft, ChevronRight, Download, Pencil } from 'lucide-react';
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { toast } from 'sonner';
import { errorMessage } from '../api/errors';
import {
  type TimeEntryPatchPayload,
  type TimeEntryRead,
  useApproveTimesheet,
  useDeleteTimeEntry,
  useMe,
  useRejectTimesheet,
  useSubmitTimesheet,
  useTimesheet,
  useTimesheets,
  useUpdateTimeEntry,
  useWithdrawTimesheet,
  useWorkspaces,
} from '../api/hooks';
import type { TimesheetStatus } from '../api/types';
import { TimeEntryEditDialog } from '../components/TimeEntryEditDialog';
import { downloadCsv } from '../features/dashboards';
import { addDaysISO, formatDateTime, formatISODate } from '../features/shared/dates';
import {
  currentWeekStart,
  formatDuration,
  groupEntriesByDate,
  isMondayISO,
  TIMESHEET_STATUS_LABELS,
  TIMESHEET_STATUSES,
  weekRangeLabel,
} from '../features/timeTracking';

const STATUS_VARIANT: Record<TimesheetStatus, 'neutral' | 'info' | 'success' | 'warning'> = {
  draft: 'neutral',
  submitted: 'info',
  approved: 'success',
  rejected: 'warning',
};

export function TimesheetsPage() {
  const [params, setParams] = useSearchParams();
  const me = useMe();
  const workspaces = useWorkspaces();
  const workspaceItems = workspaces.data?.items ?? [];
  const workspaceParam = Number(params.get('workspace'));
  const workspace =
    workspaceItems.find((item) => item.id === workspaceParam) ?? workspaceItems[0] ?? null;
  const workspaceId = workspace?.id ?? null;
  const isAdmin =
    workspace?.role === 'admin' || workspace?.role === 'owner' || me.data?.is_instance_admin;
  const weekParam = params.get('week') ?? '';
  const week = isMondayISO(weekParam) ? weekParam : currentWeekStart();
  const userParam = Number(params.get('user'));
  const parsedUser = Number.isInteger(userParam) && userParam > 0 ? userParam : null;
  const selectedUserId = isAdmin ? (parsedUser ?? me.data?.id ?? null) : (me.data?.id ?? null);
  const viewingOther = selectedUserId !== null && me.data != null && selectedUserId !== me.data.id;
  const statusFilter = params.get('status') ?? '';
  const pageParam = Number(params.get('page'));
  const teamPage = Number.isInteger(pageParam) && pageParam > 0 ? pageParam : 1;
  const PAGE_SIZE = 50;

  const timesheet = useTimesheet(workspaceId, selectedUserId, week);
  const team = useTimesheets(
    isAdmin ? workspaceId : null,
    { status: statusFilter || undefined },
    teamPage,
    PAGE_SIZE,
  );
  const submit = useSubmitTimesheet(workspaceId ?? -1, selectedUserId ?? -1, week);
  const withdraw = useWithdrawTimesheet(workspaceId ?? -1, selectedUserId ?? -1, week);
  const approve = useApproveTimesheet(workspaceId ?? -1, selectedUserId ?? -1, week);
  const reject = useRejectTimesheet(workspaceId ?? -1, selectedUserId ?? -1, week);
  const deleteEntry = useDeleteTimeEntry();
  const updateEntry = useUpdateTimeEntry();
  const [note, setNote] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<TimeEntryRead | null>(null);
  const [editTarget, setEditTarget] = useState<TimeEntryRead | null>(null);

  const updateParams = (changes: Record<string, string | null>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(changes)) {
      if (value === null || value === '') next.delete(key);
      else next.set(key, value);
    }
    setParams(next, { replace: true });
  };

  const sheet = timesheet.data;
  const groups = sheet === undefined ? [] : groupEntriesByDate(sheet.entries);
  const locked = sheet?.status === 'submitted' || sheet?.status === 'approved';
  const canModify = (entry: TimeEntryRead) => !locked && entry.can_edit;
  const teamItemsAll = team.data?.items ?? [];
  const teamItems = teamItemsAll.slice(0, PAGE_SIZE);
  const hasMoreTeam = teamItemsAll.length > PAGE_SIZE;

  const handleSubmit = () => {
    if (sheet === undefined) return;
    submit.mutate(sheet.version > 0 ? sheet.version : undefined, {
      onSuccess: () => toast.success('Timesheet submitted'),
      onError: (error) => toast.error(errorMessage(error, 'Could not submit the timesheet.')),
    });
  };

  const handleWithdraw = () => {
    if (sheet === undefined) return;
    withdraw.mutate(sheet.version, {
      onSuccess: () => toast.success('Timesheet withdrawn to draft'),
      onError: (error) => toast.error(errorMessage(error, 'Could not withdraw the timesheet.')),
    });
  };

  const handleReview = (approveIt: boolean) => {
    if (sheet === undefined) return;
    const payload = {
      version: sheet.version,
      ...(note.trim() === '' ? {} : { note: note.trim() }),
    };
    const mutation = approveIt ? approve : reject;
    mutation.mutate(payload, {
      onSuccess: () => {
        setNote('');
        toast.success(approveIt ? 'Timesheet approved' : 'Timesheet returned for changes');
      },
      onError: (error) => toast.error(errorMessage(error, 'Could not review the timesheet.')),
    });
  };

  const handleEditSave = (payload: TimeEntryPatchPayload) => {
    if (editTarget === null) return;
    updateEntry.mutate(
      { entryId: editTarget.id, payload },
      {
        onSuccess: () => {
          setEditTarget(null);
          toast.success('Time entry updated');
        },
        onError: (error) => toast.error(errorMessage(error, 'Could not update the time entry.')),
      },
    );
  };

  const handleExport = () => {
    if (workspaceId === null || selectedUserId === null) return;
    void downloadCsv(
      '/workspaces/' +
        String(workspaceId) +
        '/timesheets/' +
        String(selectedUserId) +
        '/' +
        week +
        '/export?format=csv',
      'timesheet-' + week + '.csv',
    ).catch((error: unknown) =>
      toast.error(errorMessage(error, 'Could not export the timesheet.')),
    );
  };

  return (
    <PageLayout
      maxWidth="xl"
      title="Timesheets"
      subtitle="Weekly time entries: track, submit for approval, review and export."
    >
      {workspaces.isLoading || me.isLoading ? (
        <Skeleton lines={3} />
      ) : workspaces.isError ? (
        <ErrorState
          error={workspaces.error}
          title="Unable to load workspaces"
          onRetry={() => void workspaces.refetch()}
        />
      ) : workspaceId === null ? (
        <EmptyState
          title="No workspaces yet"
          description="Create a project first; timesheets live inside a workspace."
        />
      ) : (
        <div className="space-y-6">
          <div className="flex flex-wrap items-end gap-3">
            {workspaceItems.length > 1 ? (
              <div className="min-w-48">
                <SelectField
                  id="timesheet-workspace"
                  label="Workspace"
                  value={String(workspaceId)}
                  onChange={(value) => updateParams({ workspace: value, user: null, status: null })}
                  options={workspaceItems.map((item) => ({
                    value: String(item.id),
                    label: item.name,
                  }))}
                />
              </div>
            ) : (
              <p className="text-small text-fg-muted">
                Workspace: <span className="font-medium text-fg">{workspace?.name}</span>
              </p>
            )}
            <div className="flex flex-wrap items-center gap-2">
              <Button
                type="button"
                size="sm"
                variant="secondary"
                className="touch-target"
                aria-label="Previous week"
                onClick={() => updateParams({ week: addDaysISO(week, -7) })}
              >
                <ChevronLeft size={16} aria-hidden="true" />
              </Button>
              <span className="text-small font-medium text-fg" aria-live="polite">
                {weekRangeLabel(week)}
              </span>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                className="touch-target"
                aria-label="Next week"
                onClick={() => updateParams({ week: addDaysISO(week, 7) })}
              >
                <ChevronRight size={16} aria-hidden="true" />
              </Button>
              <Button
                type="button"
                size="sm"
                variant="ghost"
                className="touch-target"
                onClick={() => updateParams({ week: currentWeekStart() })}
              >
                This week
              </Button>
            </div>
          </div>

          {viewingOther && sheet !== undefined ? (
            <div className="flex flex-wrap items-center gap-2 rounded-md border border-border bg-bg-surface p-3">
              <span className="text-small text-fg">
                Reviewing <span className="font-medium">{sheet.user_display_name ?? 'user'}</span>
                &apos;s timesheet.
              </span>
              <Button
                type="button"
                size="sm"
                variant="secondary"
                className="touch-target"
                onClick={() => updateParams({ user: null })}
              >
                Back to my timesheet
              </Button>
            </div>
          ) : null}

          {timesheet.isLoading ? (
            <Skeleton lines={4} />
          ) : timesheet.isError ? (
            <ErrorState
              error={timesheet.error}
              title="Unable to load this timesheet"
              onRetry={() => void timesheet.refetch()}
            />
          ) : sheet === undefined ? null : (
            <section className="space-y-4 rounded-lg border border-border bg-bg-surface p-4">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="space-y-1">
                  <h2 className="text-base font-semibold text-fg">
                    {viewingOther
                      ? (sheet.user_display_name ?? 'User') + "'s timesheet"
                      : 'My timesheet'}
                  </h2>
                  <p className="flex flex-wrap items-center gap-2 text-small text-fg-muted">
                    <Badge variant={STATUS_VARIANT[sheet.status]}>
                      {TIMESHEET_STATUS_LABELS[sheet.status]}
                    </Badge>
                    <span className="tabular-nums font-medium text-fg">
                      {formatDuration(sheet.total_seconds)}
                    </span>
                    <span>
                      {sheet.entry_count} {sheet.entry_count === 1 ? 'entry' : 'entries'}
                    </span>
                    {sheet.submitted_at ? (
                      <span>Submitted {formatDateTime(sheet.submitted_at)}</span>
                    ) : null}
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    size="sm"
                    variant="secondary"
                    className="touch-target"
                    onClick={handleExport}
                  >
                    <Download size={14} aria-hidden="true" /> Export CSV
                  </Button>
                  {sheet.can_submit ? (
                    <Button
                      type="button"
                      size="sm"
                      className="touch-target"
                      loading={submit.isPending}
                      onClick={handleSubmit}
                    >
                      Submit week
                    </Button>
                  ) : null}
                  {sheet.can_withdraw ? (
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      className="touch-target"
                      loading={withdraw.isPending}
                      onClick={handleWithdraw}
                    >
                      Withdraw
                    </Button>
                  ) : null}
                </div>
              </div>

              {sheet.review_note ? (
                <p className="rounded-md border border-border bg-bg-muted p-2 text-small text-fg">
                  Review note: {sheet.review_note}
                  {sheet.reviewed_by_display_name ? ' - ' + sheet.reviewed_by_display_name : ''}
                </p>
              ) : null}

              {sheet.can_review ? (
                <div className="space-y-3 rounded-md border border-border p-3">
                  <h3 className="text-sm font-semibold text-fg">Review this timesheet</h3>
                  <FormField
                    id="timesheet-review-note"
                    label="Review note (optional)"
                    value={note}
                    onChange={setNote}
                    autoComplete="off"
                  />
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      size="sm"
                      className="touch-target"
                      loading={approve.isPending}
                      onClick={() => handleReview(true)}
                    >
                      Approve
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="secondary"
                      className="touch-target"
                      loading={reject.isPending}
                      onClick={() => handleReview(false)}
                    >
                      Request changes
                    </Button>
                  </div>
                </div>
              ) : null}

              {groups.length === 0 ? (
                <p className="text-small text-fg-muted">
                  No time entries in this week. Log time from a task&apos;s Time tracking panel.
                </p>
              ) : (
                <div className="space-y-4">
                  {groups.map((group) => (
                    <div key={group.date} className="space-y-1">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <h3 className="text-sm font-semibold text-fg">
                          {formatISODate(group.date)}
                        </h3>
                        <span className="text-caption tabular-nums text-fg-muted">
                          {formatDuration(group.totalSeconds)}
                        </span>
                      </div>
                      <div className="overflow-x-auto">
                        <table className="w-full text-small">
                          <caption className="sr-only">
                            Time entries for {formatISODate(group.date)}
                          </caption>
                          <thead>
                            <tr className="text-left text-caption uppercase text-fg-muted">
                              <th scope="col" className="py-1 pe-2 font-medium">
                                Task
                              </th>
                              {isAdmin ? (
                                <th scope="col" className="py-1 pe-2 font-medium">
                                  User
                                </th>
                              ) : null}
                              <th scope="col" className="py-1 pe-2 font-medium">
                                Time
                              </th>
                              <th scope="col" className="py-1 pe-2 font-medium">
                                Description
                              </th>
                              <th scope="col" className="py-1 pe-2 font-medium">
                                Billable
                              </th>
                              <th scope="col" className="py-1 font-medium">
                                Actions
                              </th>
                            </tr>
                          </thead>
                          <tbody>
                            {group.entries.map((entry) => (
                              <tr key={entry.id} className="border-t border-border align-middle">
                                <td className="py-1 pe-2">
                                  <span className="font-mono text-caption text-fg-muted">
                                    {entry.task_key ?? '#' + String(entry.task_id)}
                                  </span>{' '}
                                  <span className="text-fg">{entry.task_title ?? ''}</span>
                                </td>
                                {isAdmin ? (
                                  <td className="py-1 pe-2 text-fg-muted">
                                    {entry.user_display_name ?? 'User'}
                                  </td>
                                ) : null}
                                <td className="py-1 pe-2 tabular-nums">
                                  {entry.is_running ? (
                                    <Badge variant="info">Running</Badge>
                                  ) : (
                                    formatDuration(entry.duration_seconds)
                                  )}
                                </td>
                                <td className="max-w-64 truncate py-1 pe-2 text-fg-muted">
                                  {entry.description ?? ''}
                                </td>
                                <td className="py-1 pe-2">
                                  <Badge variant={entry.billable ? 'success' : 'neutral'}>
                                    {entry.billable ? 'Billable' : 'Non-billable'}
                                  </Badge>
                                </td>
                                <td className="py-1">
                                  {canModify(entry) ? (
                                    <span className="inline-flex flex-wrap items-center gap-1">
                                      {!entry.is_running ? (
                                        <Button
                                          type="button"
                                          size="sm"
                                          variant="ghost"
                                          className="touch-target"
                                          aria-label={`Edit time entry ${entry.id}`}
                                          onClick={() => setEditTarget(entry)}
                                        >
                                          <Pencil size={14} aria-hidden="true" /> Edit
                                        </Button>
                                      ) : null}
                                      <Button
                                        type="button"
                                        size="sm"
                                        variant="ghost"
                                        className="touch-target"
                                        aria-label={`Delete time entry ${entry.id}`}
                                        onClick={() => setDeleteTarget(entry)}
                                      >
                                        Delete
                                      </Button>
                                    </span>
                                  ) : (
                                    <span className="text-caption text-fg-muted">-</span>
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          {isAdmin ? (
            <section className="space-y-3">
              <div className="flex flex-wrap items-end justify-between gap-3">
                <h2 className="text-base font-semibold text-fg">Team timesheets</h2>
                <div className="min-w-44">
                  <SelectField
                    id="timesheet-status-filter"
                    label="Status"
                    value={statusFilter}
                    onChange={(value) => updateParams({ status: value || null, page: null })}
                    options={[
                      { value: '', label: 'All statuses' },
                      ...TIMESHEET_STATUSES.map((status) => ({
                        value: status,
                        label: TIMESHEET_STATUS_LABELS[status],
                      })),
                    ]}
                  />
                </div>
              </div>
              {team.isLoading ? (
                <Skeleton lines={3} />
              ) : team.isError ? (
                <ErrorState
                  error={team.error}
                  title="Unable to load team timesheets"
                  onRetry={() => void team.refetch()}
                />
              ) : teamItems.length === 0 ? (
                <p className="text-small text-fg-muted">No submitted timesheets yet.</p>
              ) : (
                <div className="overflow-x-auto rounded-lg border border-border bg-bg-surface">
                  <table className="w-full text-small">
                    <caption className="sr-only">Team timesheets</caption>
                    <thead>
                      <tr className="text-left text-caption uppercase text-fg-muted">
                        <th scope="col" className="px-3 py-2 font-medium">
                          Week
                        </th>
                        <th scope="col" className="px-3 py-2 font-medium">
                          User
                        </th>
                        <th scope="col" className="px-3 py-2 font-medium">
                          Status
                        </th>
                        <th scope="col" className="px-3 py-2 font-medium">
                          Total
                        </th>
                        <th scope="col" className="px-3 py-2 font-medium">
                          Review
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {teamItems.map((item) => (
                        <tr key={item.id} className="border-t border-border">
                          <td className="px-3 py-2 tabular-nums">{item.week_start}</td>
                          <th scope="row" className="px-3 py-2 text-left font-normal text-fg">
                            {item.user_display_name ?? 'User'}
                          </th>
                          <td className="px-3 py-2">
                            <Badge variant={STATUS_VARIANT[item.status]}>
                              {TIMESHEET_STATUS_LABELS[item.status]}
                            </Badge>
                          </td>
                          <td className="px-3 py-2 tabular-nums">
                            {formatDuration(item.total_seconds)}
                          </td>
                          <td className="px-3 py-2">
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              className="touch-target"
                              onClick={() =>
                                updateParams({
                                  week: item.week_start,
                                  user: String(item.user_id),
                                  page: null,
                                })
                              }
                            >
                              View
                            </Button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
              <div className="flex flex-wrap items-center justify-end gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  className="touch-target"
                  aria-label="Previous team page"
                  disabled={teamPage <= 1}
                  onClick={() => updateParams({ page: String(teamPage - 1) })}
                >
                  Previous
                </Button>
                <span className="text-small text-fg-muted" aria-live="polite">
                  Page {teamPage}
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="secondary"
                  className="touch-target"
                  aria-label="Next team page"
                  disabled={!hasMoreTeam}
                  onClick={() => updateParams({ page: String(teamPage + 1) })}
                >
                  Next
                </Button>
              </div>
            </section>
          ) : null}

          {editTarget !== null ? (
            <TimeEntryEditDialog
              entry={editTarget}
              pending={updateEntry.isPending}
              onClose={() => setEditTarget(null)}
              onSave={handleEditSave}
            />
          ) : null}

          <ConfirmDialog
            open={deleteTarget !== null}
            title="Delete this time entry?"
            description={
              deleteTarget === null
                ? undefined
                : `The ${formatDuration(deleteTarget.duration_seconds)} entry will be removed from this timesheet.`
            }
            confirmLabel="Delete entry"
            onConfirm={() => {
              if (deleteTarget === null) return;
              const target = deleteTarget;
              setDeleteTarget(null);
              deleteEntry.mutate(
                { entryId: target.id, version: target.version },
                {
                  onSuccess: () => toast.success('Time entry deleted'),
                  onError: (error) =>
                    toast.error(errorMessage(error, 'Could not delete the time entry.')),
                },
              );
            }}
            onOpenChange={(open) => {
              if (!open) setDeleteTarget(null);
            }}
            loading={deleteEntry.isPending}
          />
        </div>
      )}
    </PageLayout>
  );
}
