/**
 * Single source of truth for TanStack Query keys. Leaf module: it imports
 * nothing, so hooks and features can depend on it without a cycle.
 */

export const healthzQueryKey = ['healthz'] as const;
export const setupStatusQueryKey = ['setup-status'] as const;
export const meQueryKey = ['me'] as const;
export const adminUsersQueryKey = ['admin-users'] as const;
export const oidcConfigQueryKey = ['oidc-config'] as const;
export const csrfQueryKey = ['csrf'] as const;
export const myProjectsQueryKey = ['my-projects'] as const;
export const projectQueryKey = (projectId: number) => ['project', projectId] as const;
export const projectBoardsQueryKey = (projectId: number) => ['project-boards', projectId] as const;
export const boardColumnsQueryKey = (projectId: number, boardId?: number | null) =>
  boardId == null
    ? (['board-columns', projectId] as const)
    : (['board-columns', projectId, boardId] as const);
export const projectTasksQueryKey = (projectId: number, taskQuery = '') =>
  taskQuery === ''
    ? (['project-tasks', projectId] as const)
    : (['project-tasks', projectId, taskQuery] as const);
export const projectMembersQueryKey = (projectId: number) =>
  ['project-members', projectId] as const;
export const projectOverviewQueryKey = (projectId: number) =>
  ['project-overview', projectId] as const;
export const projectStatusUpdatesQueryKey = (projectId: number) =>
  ['project-status-updates', projectId] as const;
export const statusUpdateCommentsQueryKey = (projectId: number, updateId: number) =>
  ['status-update-comments', projectId, updateId] as const;
/** Prefix matching every status-update discussion of a project (invalidation). */
export const statusUpdateCommentsPrefixQueryKey = (projectId: number) =>
  ['status-update-comments', projectId] as const;
export const myTasksQueryKey = (projectId: number) => ['my-tasks', projectId] as const;
/** Forms: the prefix matches every form detail of one project (invalidation only). */
export const formsPrefixQueryKey = (projectId: number) => ['forms', projectId] as const;
export const formsQueryKey = (projectId: number) => ['forms', projectId] as const;
export const formQueryKey = (projectId: number, formId: number) =>
  ['forms', projectId, formId] as const;
export const formSubmissionsPrefixQueryKey = (projectId: number) =>
  ['form-submissions', projectId] as const;
export const formSubmissionsQueryKey = (projectId: number, formId: number) =>
  ['form-submissions', projectId, formId] as const;
export const publicFormQueryKey = (token: string) => ['public-form', token] as const;
export const workspacesQueryKey = ['workspaces'] as const;
export const workspaceQueryKey = (workspaceId: number) => ['workspace', workspaceId] as const;
export const workspaceMembersQueryKey = (workspaceId: number) =>
  ['workspace-members', workspaceId] as const;
export const projectStatusesQueryKey = (projectId: number) =>
  ['project-statuses', projectId] as const;
export const taskDetailQueryKey = (taskId: number) => ['task-detail', taskId] as const;
/** Prefix matching every task detail (parent rollups included); invalidation only. */
export const taskDetailPrefixQueryKey = ['task-detail'] as const;
export const taskCommentsQueryKey = (taskId: number, resolved?: boolean) =>
  resolved === undefined
    ? (['task-comments', taskId] as const)
    : (['task-comments', taskId, resolved] as const);
export const taskActivityQueryKey = (taskId: number) => ['task-activity', taskId] as const;
/** One approvals list page; the empty filters string is the default view. */
export const approvalsQueryKey = (filters = '') =>
  filters === '' ? (['approvals'] as const) : (['approvals', filters] as const);
/** Prefix matching every approvals list (invalidation only). */
export const approvalsPrefixQueryKey = ['approvals'] as const;
export const taskRecurrenceQueryKey = (taskId: number) => ['task-recurrence', taskId] as const;
export const taskAttachmentsQueryKey = (taskId: number) => ['task-attachments', taskId] as const;
export const workspaceTagsQueryKey = (workspaceId: number) =>
  ['workspace-tags', workspaceId] as const;
/** Prefix matching every workspace custom-field library list (invalidation only). */
export const workspaceCustomFieldsPrefixQueryKey = ['workspace-custom-fields'] as const;
export const workspaceCustomFieldsQueryKey = (workspaceId: number, includeArchived = false) =>
  includeArchived
    ? (['workspace-custom-fields', workspaceId, 'archived'] as const)
    : (['workspace-custom-fields', workspaceId] as const);
/** Prefix matching every project's enabled-field list (invalidation only). */
export const projectCustomFieldsPrefixQueryKey = ['project-custom-fields'] as const;
export const projectCustomFieldsQueryKey = (projectId: number) =>
  ['project-custom-fields', projectId] as const;
/** Prefix matching every workspace template library list (invalidation only). */
export const workspaceTemplatesPrefixQueryKey = ['workspace-templates'] as const;
export const projectTemplatesQueryKey = (workspaceId: number, includeArchived = false) =>
  includeArchived
    ? (['workspace-templates', workspaceId, 'project', 'archived'] as const)
    : (['workspace-templates', workspaceId, 'project'] as const);
export const projectTemplateDetailQueryKey = (workspaceId: number, templateId: number) =>
  ['workspace-templates', workspaceId, 'project', templateId] as const;
export const taskTemplatesQueryKey = (workspaceId: number, includeArchived = false) =>
  includeArchived
    ? (['workspace-templates', workspaceId, 'task', 'archived'] as const)
    : (['workspace-templates', workspaceId, 'task'] as const);
export const taskTemplateDetailQueryKey = (workspaceId: number, templateId: number) =>
  ['workspace-templates', workspaceId, 'task', templateId] as const;
export const searchQueryKey = (q: string) => ['search', q] as const;
export const savedFiltersQueryKey = ['saved-filters'] as const;
/** Prefix matching every workspace dashboard list (invalidation only). */
export const dashboardsPrefixQueryKey = ['dashboards'] as const;
export const dashboardsQueryKey = (workspaceId: number) => ['dashboards', workspaceId] as const;
export const dashboardQueryKey = (dashboardId: number) => ['dashboard', dashboardId] as const;
/** Prefix matching every dashboard's evaluated widget data (invalidation only). */
export const dashboardDataPrefixQueryKey = ['dashboard-data'] as const;
export const dashboardDataQueryKey = (dashboardId: number) =>
  ['dashboard-data', dashboardId] as const;
export const projectDashboardQueryKey = (projectId: number) =>
  ['project-dashboard', projectId] as const;
/** Prefix matching every workload report/settings/capacity query (invalidation only). */
export const workloadPrefixQueryKey = ['workload'] as const;
export const workspaceWorkloadQueryKey = (workspaceId: number, query = '') =>
  query === ''
    ? (['workload', 'workspace', workspaceId] as const)
    : (['workload', 'workspace', workspaceId, query] as const);
export const projectWorkloadQueryKey = (projectId: number, query = '') =>
  query === ''
    ? (['workload', 'project', projectId] as const)
    : (['workload', 'project', projectId, query] as const);
export const workloadSettingsQueryKey = (workspaceId: number) =>
  ['workload-settings', workspaceId] as const;
export const workloadCapacitiesQueryKey = (workspaceId: number) =>
  ['workload-capacities', workspaceId] as const;
export const inboxQueryKey = ['inbox'] as const;
/** Prefix matching every filtered inbox list (invalidation only). */
export const inboxListQueryKey = (filters = '') =>
  filters === '' ? inboxQueryKey : (['inbox', filters] as const);
export const inboxUnreadCountQueryKey = ['inbox-unread-count'] as const;
export const notificationPreferencesQueryKey = ['notification-preferences'] as const;
export const notificationMutesQueryKey = ['notification-mutes'] as const;
export const pushConfigQueryKey = ['push-config'] as const;
export const pushSubscriptionsQueryKey = ['push-subscriptions'] as const;
export const emailStatusQueryKey = ['email-status'] as const;
export const emailOutboxQueryKey = (filters = '') =>
  filters === '' ? (['email-outbox'] as const) : (['email-outbox', filters] as const);
export const apiTokensQueryKey = ['api-tokens'] as const;
export const mfaStatusQueryKey = ['mfa-status'] as const;
export const sessionsQueryKey = ['sessions'] as const;
export const adminUserSessionsQueryKey = (userId: number) =>
  ['admin-user-sessions', userId] as const;
export const securityEventsPrefixQueryKey = ['security-events'] as const;
export const securityEventsQueryKey = (filters = '') =>
  filters === '' ? securityEventsPrefixQueryKey : (['security-events', filters] as const);
export const settingsQueryKey = ['settings'] as const;
export const schedulerStatusQueryKey = ['scheduler-status'] as const;
export const schedulerJobsQueryKey = (filters = '') =>
  filters === '' ? (['scheduler-jobs'] as const) : (['scheduler-jobs', filters] as const);
export const webhooksQueryKey = (projectId: number) => ['webhooks', projectId] as const;
export const webhookDeliveriesQueryKey = (projectId: number, webhookId: number, page = 0) =>
  ['webhook-deliveries', projectId, webhookId, page] as const;
export const webhookDeliveriesPrefixQueryKey = (projectId: number, webhookId: number) =>
  ['webhook-deliveries', projectId, webhookId] as const;
export const webhookDeliveryQueryKey = (projectId: number, webhookId: number, deliveryId: number) =>
  ['webhook-delivery', projectId, webhookId, deliveryId] as const;
export const automationCatalogQueryKey = ['automation-catalog'] as const;
export const automationRulesQueryKey = (projectId: number) =>
  ['automation-rules', projectId] as const;
export const automationRunsQueryKey = (ruleId: number, status = '', page = 0) =>
  ['automation-runs', ruleId, status, page] as const;
/** Prefix matching every run-log page of one rule (invalidation only). */
export const automationRunsPrefixQueryKey = (ruleId: number) =>
  ['automation-runs', ruleId] as const;
// --- goals, portfolios and strategy map (EAB-102) ---------------------------
/** Prefix matching every goal list (invalidation only). */
export const goalsPrefixQueryKey = ['goals'] as const;
export const goalsQueryKey = (workspaceId: number, query = '') =>
  query === '' ? (['goals', workspaceId] as const) : (['goals', workspaceId, query] as const);
/** Prefix matching every goal detail (invalidation only). */
export const goalDetailPrefixQueryKey = ['goal'] as const;
export const goalQueryKey = (goalId: number) => ['goal', goalId] as const;
/** Prefix matching every portfolio list (invalidation only). */
export const portfoliosPrefixQueryKey = ['portfolios'] as const;
export const portfoliosQueryKey = (workspaceId: number) => ['portfolios', workspaceId] as const;
/** Prefix matching every portfolio detail (invalidation only). */
export const portfolioDetailPrefixQueryKey = ['portfolio'] as const;
export const portfolioQueryKey = (portfolioId: number) => ['portfolio', portfolioId] as const;
/** Prefix matching every strategy map (invalidation only). */
export const strategyMapPrefixQueryKey = ['strategy-map'] as const;
export const strategyMapQueryKey = (workspaceId: number) => ['strategy-map', workspaceId] as const;
export const goalTaskOptionsQueryKey = (projectId: number) =>
  ['goal-task-options', projectId] as const;

// --- time tracking & timesheets (EAB-101) --------------------------------------
/** Prefix matching every time entry list (invalidation only). */
export const timeEntriesPrefixQueryKey = ['time-entries'] as const;
export const timeEntriesQueryKey = (filters = '') =>
  filters === '' ? (['time-entries'] as const) : (['time-entries', filters] as const);
export const taskTimePrefixQueryKey = ['task-time'] as const;
export const taskTimeEntriesQueryKey = (taskId: number, limit: number) =>
  ['task-time', 'entries', taskId, limit] as const;
export const taskTimeSummaryQueryKey = (taskId: number) =>
  ['task-time', 'summary', taskId] as const;
export const runningTimerQueryKey = ['running-timer'] as const;
export const timesheetsPrefixQueryKey = ['timesheets'] as const;
export const timesheetsQueryKey = (workspaceId: number, filters = '') =>
  filters === ''
    ? (['timesheets', workspaceId] as const)
    : (['timesheets', workspaceId, filters] as const);
export const timesheetDetailPrefixQueryKey = ['timesheet'] as const;
export const timesheetQueryKey = (workspaceId: number, userId: number, weekStart: string) =>
  ['timesheet', workspaceId, userId, weekStart] as const;
/** Prefix matching projectTasksPrefixQueryKey (invalidation only). */
export const projectTasksPrefixQueryKey = ['project-tasks'] as const;
/** Prefix matching projectDashboardPrefixQueryKey (invalidation only). */
export const projectDashboardPrefixQueryKey = ['project-dashboard'] as const;
// --- external sharing (E19) -------------------------------------------------
/** Prefix matching every project's share-link list (invalidation only). */
export const shareLinksPrefixQueryKey = ['share-links'] as const;
export const shareLinksQueryKey = (projectId: number) => ['share-links', projectId] as const;
/** Prefix matching every workspace's guest list (invalidation only). */
export const guestsPrefixQueryKey = ['guests'] as const;
export const guestsQueryKey = (workspaceId: number) => ['guests', workspaceId] as const;
/** Public portal read; `unlocked` flips the key after a password check. */
export const publicShareQueryKey = (token: string, unlocked = false) =>
  unlocked ? (['public-share', token, 'unlocked'] as const) : (['public-share', token] as const);
