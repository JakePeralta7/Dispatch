/**
 * TanStack Query hooks hub: one barrel over the per-resource modules in
 * ./hooks (auth, admin, tokens, workspaces/projects, tasks, comments,
 * attachments, search/inbox, saved filters), plus the query-key module and
 * the generated-type aliases. Every hook is a typed apiRequest call behind
 * useQuery/useMutation; mutations prime the CSRF cookie when absent (the
 * client also retries once on a csrf_invalid 403) and invalidate the keys
 * they make stale.
 */

export * from './hooks/admin';
export * from './hooks/attachments';
export * from './hooks/auth';
export * from './hooks/automations';
export * from './hooks/comments';
// One module per resource; this hub only re-exports their surfaces.
export { createQueryClient } from './hooks/common';
export * from './hooks/customFields';
export * from './hooks/dashboards';
export * from './hooks/forms';
export { invalidateProjectTaskQueries } from './hooks/invalidation';
export * from './hooks/notifications';
export * from './hooks/overview';
export * from './hooks/savedFilters';
export * from './hooks/search';
export * from './hooks/security';
export * from './hooks/tasks';
export * from './hooks/templates';
export * from './hooks/tokens';
export * from './hooks/webhooks';
export * from './hooks/workspaces';
// Query keys moved to the leaf ./queryKeys module; re-exported so every
// existing `from './hooks'` import keeps working.
export * from './queryKeys';

/**
 * Generated-type aliases (./types) re-exported under their previous
 * hand-mirrored names so existing imports from './hooks' keep working.
 */
export type {
  ActionStatus,
  ActivityRead,
  AdminUserCreatePayload,
  AdminUserPatchPayload,
  ApiTokenCreatedRead,
  ApiTokenRead,
  ApprovalCancelPayload,
  ApprovalDecisionPayload,
  ApprovalListItemRead,
  ApprovalListState,
  ApprovalRequestPayload,
  AssigneePolicy,
  AttachmentRead,
  BoardCreatePayload,
  BoardPatchPayload,
  BoardRead,
  BootstrapPayload,
  BreakdownBucket,
  BulkTaskItemResult,
  BulkTaskOperationPayload,
  BulkTaskResult,
  BulkTaskUndo,
  BulkTaskUpdateFieldsPayload,
  CommentCreatePayload,
  CommentReactionRead,
  CommentRead,
  CompletionPoint,
  CustomFieldCreatePayload,
  CustomFieldOption,
  CustomFieldPatchPayload,
  CustomFieldRead,
  CustomFieldType,
  CustomFieldValueInput,
  DashboardCreatePayload,
  DashboardDataRead,
  DashboardDetailRead,
  DashboardFilters,
  DashboardPatchPayload,
  DashboardRead,
  DashboardSharing,
  DashboardWidgetCreatePayload,
  DashboardWidgetKind,
  DashboardWidgetPatchPayload,
  DashboardWidgetRead,
  EmailOutboxRead,
  FormAnswerInput,
  FormAttachmentInput,
  FormCreated,
  FormCreatePayload,
  FormFieldInput,
  FormFieldKind,
  FormFieldRead,
  FormPatchPayload,
  FormPriority,
  FormRead,
  FormSubmissionRead,
  FormTokenRead,
  PublicFormField,
  PublicFormRead,
  PublicFormSubmitRead,
  EmailStatusRead,
  EmailTestResult,
  HealthStatus,
  InboxEntryRead,
  InboxUnreadCount,
  InvitationSendResult,
  Items,
  KeyFact,
  LoginPayload,
  LoginResult,
  MfaChallengeResult,
  MfaCodeConfirm,
  MfaDisableRequest,
  MfaEnrollment,
  MfaEnrollmentResult,
  MfaPasswordConfirm,
  MfaStatus,
  NotificationMuteCreatePayload,
  NotificationMuteRead,
  NotificationPreferenceRead,
  NotificationPreferenceUpdatePayload,
  OidcConfig,
  OverdueData,
  OverdueTask,
  ProjectCreatePayload,
  ProjectCustomFieldCreatePayload,
  ProjectCustomFieldPatchPayload,
  ProjectCustomFieldRead,
  ProjectMemberCreatePayload,
  ProjectMemberPatchPayload,
  ProjectMemberRead,
  ProjectOverviewPatchPayload,
  ProjectOverviewRead,
  ProjectPatchPayload,
  ProjectRead,
  ProjectResourceCreatePayload,
  ProjectResourceOrderPayload,
  ProjectResourcePatchPayload,
  ProjectResourceRead,
  ProjectStatusState,
  ProjectTemplateCreatePayload,
  ProjectTemplateDetailRead,
  ProjectTemplateInstantiatePayload,
  ProjectTemplateInstantiateRead,
  ProjectTemplatePatchPayload,
  ProjectTemplateRead,
  RecoveryCodes,
  RelationCreatePayload,
  RelationDirection,
  RelationRead,
  Role,
  SavedFilterRead,
  SearchResultRead,
  SecurityEvent,
  SecurityEventPage,
  Session,
  SettingsFieldRead,
  SettingsRead,
  SettingsSectionRead,
  SettingsUpdateOut,
  SettingsUpdatePayload,
  SetupStatus,
  StatusCategory,
  StatusCreatePayload,
  StatusPatchPayload,
  StatusRead,
  StatusSummary,
  StatusUpdateCreatePayload,
  StatusUpdatePatchPayload,
  StatusUpdateRead,
  TagCreatePayload,
  TagRead,
  TaskApprovalRead,
  TaskCreatePayload,
  TaskCustomFieldValueRead,
  TaskDetailRead,
  TaskKeyRead,
  TaskPatchPayload,
  TaskPriority,
  TaskRead,
  TaskTemplateCreatePayload,
  TaskTemplateInstantiatePayload,
  TaskTemplateInstantiateRead,
  TaskTemplatePatchPayload,
  TaskTemplateRead,
  TaskTemplateSubtask,
  UnsubscribeResult,
  UnsubscribeTokenRead,
  User,
  UserRef,
  WebhookDeliveryDetail,
  WebhookDeliveryRead,
  WebhookSubscriptionCreated,
  WebhookSubscriptionCreatePayload,
  WebhookSubscriptionPatchPayload,
  WebhookSubscriptionRead,
  WidgetDataRead,
  WorkloadRow,
  WorkspaceMemberCreatePayload,
  WorkspaceMemberPatchPayload,
  WorkspaceMemberRead,
  WorkspacePatchPayload,
  WorkspaceRead,
} from './types';
