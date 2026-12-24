/**
 * API types used by the UI (catalog F4 step 2).
 *
 * Every HTTP request/response shape is an alias of the generated
 * OpenAPI types in './schema' (pnpm run gen:api -> contracts/openapi-v1.json +
 * schema.d.ts, tool pinned in web/gen-api), so these cannot drift
 * from the server. Names match the previous hand-mirrored types in
 * hooks.ts/upload.ts, so call sites did not change. The check:api
 * script is the staleness gate in CI.
 *
 * Pagination (Task 7 audit, master docs/pattern-unification/
 * pagination-audit.md): aliasing the generated types changes no
 * envelope -- the audit proved all 18 Dispatch Items routes
 * append-safe and left total/limit/offset to a later D2 decision,
 * so no route is carved here. Two structural exceptions remain,
 * neither of them a per-route mirror:
 *
 * - Items<T> is generic; the generated schema has one concrete
 *   Items_<T>_ type per instantiation and no generic equivalent.
 *   The shape is the backend Items[T] { items } envelope
 *   (app/api/schemas/common.py).
 * - HealthStatus: /healthz has no response_model upstream
 *   (app/main.py returns a plain dict), so the generated type is an
 *   untyped index signature. This alias keeps the actual payload
 *   fields the liveness probe returns.
 *
 * Transport-internal types stay with their transports, not here:
 * FetchOptions (api/client.ts tolerates the legacy error shapes the
 * generated ErrorResponse no longer describes) and the XHR upload args
 * (api/upload.ts).
 */
import type { components } from './schema';

type Schemas = components['schemas'];

// --- health / auth / setup ---------------------------------------------------

/** Liveness payload (GET /healthz); see header note on the carve-out. */
export interface HealthStatus {
  status: string;
  version: string;
}

export type User = Schemas['UserRead'];
export type SetupStatus = Schemas['SetupStatusRead'];
export type LoginPayload = Schemas['LoginCreate'];
export type LoginResult = Schemas['LoginRead'];
export type OidcConfig = Schemas['OidcConfigRead'];
export type BootstrapPayload = Schemas['BootstrapCreate'];
export type AdminUserCreatePayload = Schemas['AdminUserCreate'];
export type AdminUserPatchPayload = Schemas['AdminUserPatch'];
export type CsrfRead = Schemas['CsrfRead'];

/** List envelope used by every collection endpoint (Items[T] upstream). */
export interface Items<T> {
  items: T[];
}

// --- projects / boards / tasks ----------------------------------------------

export type ProjectRead = Schemas['ProjectRead'];
// --- project overview and status updates (EAB-98) ---------------------------
export type ProjectOverviewRead = Schemas['ProjectOverviewRead'];
export type ProjectOverviewPatchPayload = Schemas['ProjectOverviewPatch'];
export type ProjectResourceRead = Schemas['ProjectResourceRead'];
export type ProjectResourceCreatePayload = Schemas['ProjectResourceCreate'];
export type ProjectResourcePatchPayload = Schemas['ProjectResourcePatch'];
export type ProjectResourceOrderPayload = Schemas['ProjectResourceOrder'];
export type KeyFact = Schemas['KeyFact'];
export type StatusUpdateRead = Schemas['StatusUpdateRead'];
export type StatusUpdateCreatePayload = Schemas['StatusUpdateCreate'];
export type StatusUpdatePatchPayload = Schemas['StatusUpdatePatch'];
/** Status-update state vocabulary (CHECK-constrained server-side). */
export type ProjectStatusState = StatusUpdateRead['state'];
export type BoardRead = Schemas['BoardRead'];
export type UserRef = Schemas['UserRef'];
export type StatusCategory = Schemas['StatusSummary']['category'];
export type StatusSummary = Schemas['StatusSummary'];
export type TaskPriority = Schemas['TaskRead']['priority'];
export type TaskRead = Schemas['TaskRead'];
export type ProjectMemberRead = Schemas['ProjectMemberRead'];
export type ActivityRead = Schemas['ActivityRead'];

/**
 * TaskCreate with priority optional: the server defaults it to
 * 'none', but the generated type marks it required (defaulted
 * field), which would force every create dialog to send it.
 */
export type TaskCreatePayload = Omit<Schemas['TaskCreate'], 'priority'> & {
  priority?: TaskPriority;
};

export type TagRead = Schemas['TagRead'];
export type RelationDirection = Schemas['RelationRead']['direction'];
export type RelationRead = Schemas['RelationRead'];
export type TaskDetailRead = Schemas['TaskDetailRead'];
export type CommentRead = Schemas['CommentRead'];
export type CommentReactionRead = Schemas['CommentReactionRead'];
export type CommentCreatePayload = Schemas['CommentCreate'];
export type TaskPatchPayload = Schemas['TaskPatch'];
export type RecurrenceRead = Schemas['RecurrenceRead'];
export type RecurrenceUpsertPayload = Schemas['RecurrenceUpsert'];
export type TagCreatePayload = Schemas['TagCreate'];
export type RelationCreatePayload = Schemas['RelationCreate'];
export type TaskKeyRead = Schemas['TaskKeyRead'];
export type BulkTaskUpdateFieldsPayload = Schemas['BulkTaskUpdateFields'];
export type BulkTaskOperationPayload =
  | Schemas['BulkTaskUpdate']
  | Schemas['BulkTaskMove']
  | Schemas['BulkTaskDelete']
  | Schemas['BulkTaskRestore'];
export type BulkTaskResult = Schemas['BulkTaskResult'];
export type BulkTaskItemResult = Schemas['BulkTaskItemResult'];
export type BulkTaskUndo = Schemas['BulkTaskUndo'];
export type WorkspaceRead = Schemas['WorkspaceRead'];

// --- approvals (EAB-103) ----------------------------------------------------

export type TaskApprovalRead = Schemas['TaskApprovalRead'];
export type ApprovalApproverRead = Schemas['ApprovalApproverRead'];
export type ApprovalHistoryRead = Schemas['ApprovalHistoryRead'];
export type ApprovalListItemRead = Schemas['ApprovalListItemRead'];
export type ApprovalRequestPayload = Schemas['ApprovalRequestCreate'];
export type ApprovalDecisionPayload = Schemas['ApprovalDecisionCreate'];
export type ApprovalCancelPayload = Schemas['ApprovalCancel'];
export type ApprovalListState =
  'pending' | 'approved' | 'changes_requested' | 'rejected' | 'cancelled' | 'all';

// --- custom fields ----------------------------------------------------------

export type CustomFieldOption = Schemas['CustomFieldOption'];
export type CustomFieldRead = Schemas['CustomFieldRead'];
export type CustomFieldType = CustomFieldRead['field_type'];
export type CustomFieldCreatePayload = Schemas['CustomFieldCreate'];
export type CustomFieldPatchPayload = Schemas['CustomFieldPatch'];
export type ProjectCustomFieldRead = Schemas['ProjectCustomFieldRead'];
export type ProjectCustomFieldCreatePayload = Schemas['ProjectCustomFieldCreate'];
export type ProjectCustomFieldPatchPayload = Schemas['ProjectCustomFieldPatch'];
export type CustomFieldValueInput = Schemas['CustomFieldValueInput'];
export type TaskCustomFieldValueRead = Schemas['TaskCustomFieldValueRead'];
export type ProjectCreatePayload = Schemas['ProjectCreate'];
export type WorkspaceCreatePayload = Schemas['WorkspaceCreate'];

// --- templates --------------------------------------------------------------

export type ProjectTemplateRead = Schemas['ProjectTemplateRead'];
export type ProjectTemplateDetailRead = Schemas['ProjectTemplateDetailRead'];
export type ProjectTemplateCreatePayload = Schemas['ProjectTemplateCreate'];
export type ProjectTemplatePatchPayload = Schemas['ProjectTemplatePatch'];
export type ProjectTemplateInstantiatePayload = Schemas['ProjectTemplateInstantiate'];
export type ProjectTemplateInstantiateRead = Schemas['ProjectTemplateInstantiateRead'];
export type ProjectTemplateSnapshot = Schemas['ProjectTemplateSnapshot'];
export type TaskTemplateRead = Schemas['TaskTemplateRead'];
export type TaskTemplateCreatePayload = Schemas['TaskTemplateCreate'];
export type TaskTemplatePatchPayload = Schemas['TaskTemplatePatch'];
export type TaskTemplateInstantiatePayload = Schemas['TaskTemplateInstantiate'];
export type TaskTemplateInstantiateRead = Schemas['TaskTemplateInstantiateRead'];
export type TaskTemplateSubtask = Schemas['TaskTemplateSubtask'];
export type TemplateInstantiateCounts = Schemas['TemplateInstantiateCounts'];
export type AssigneePolicy = ProjectTemplateInstantiatePayload['assignee_policy'];

// --- forms / intake (E12) ----------------------------------------------------

export type FormRead = Schemas['FormRead'];
export type FormCreated = Schemas['FormCreated'];
export type FormCreatePayload = Schemas['FormCreate'];
export type FormPatchPayload = Schemas['FormPatch'];
export type FormTokenRead = Schemas['FormTokenRead'];
export type FormFieldRead = Schemas['FormFieldRead'];
export type FormFieldInput = Schemas['FormFieldInput'];
export type FormFieldKind = FormFieldInput['kind'];
export type FormPriority = FormRead['default_priority'];
export type FormAnswerInput = Schemas['FormAnswerInput'];
export type FormAttachmentInput = Schemas['FormAttachmentInput'];
export type FormSubmissionRead = Schemas['FormSubmissionRead'];
export type PublicFormRead = Schemas['PublicFormRead'];
export type PublicFormField = PublicFormRead['fields'][number];
export type PublicFormSubmitRead = Schemas['PublicFormSubmitRead'];

// --- workspace & project administration (E01) --------------------------------

/** Membership role scale shared by workspaces and projects. */
export type Role = Schemas['WorkspaceRead']['role'];
export type WorkspacePatchPayload = Schemas['WorkspacePatch'];
export type WorkspaceMemberRead = Schemas['WorkspaceMemberRead'];
export type WorkspaceMemberCreatePayload = Schemas['WorkspaceMemberCreate'];
export type WorkspaceMemberPatchPayload = Schemas['WorkspaceMemberPatch'];
export type ProjectPatchPayload = Schemas['ProjectPatch'];
export type ProjectMemberCreatePayload = Schemas['ProjectMemberCreate'];
export type ProjectMemberPatchPayload = Schemas['ProjectMemberPatch'];
export type StatusRead = Schemas['StatusRead'];
export type StatusCreatePayload = Schemas['StatusCreate'];
export type StatusPatchPayload = Schemas['StatusPatch'];
export type BoardCreatePayload = Schemas['BoardCreate'];
export type BoardPatchPayload = Schemas['BoardPatch'];

// --- attachments / search / saved filters / inbox / tokens -------------------

export type AttachmentRead = Schemas['AttachmentRead'];
export type SearchResultRead = Schemas['SearchResultRead'];
export type SearchItems = Schemas['SearchItems'];
export type SavedFilterRead = Schemas['SavedFilterRead'];
export type SavedFilterCreatePayload = Schemas['SavedFilterCreate'];
export type InboxEntryRead = Schemas['InboxEntryRead'];
export type InboxMarkReadPayload = Schemas['InboxMarkRead'];
export type InboxMarkResult = Schemas['InboxMarkResult'];
export type NotificationPreferenceRead = Schemas['NotificationPreferenceRead'];
export type NotificationPreferenceUpdatePayload = Schemas['NotificationPreferenceUpdate'];
export type NotificationMuteRead = Schemas['NotificationMuteRead'];
export type NotificationMuteCreatePayload = Schemas['NotificationMuteCreate'];
export type InboxUnreadCount = Schemas['InboxUnreadCount'];
export type UnsubscribeTokenRead = Schemas['UnsubscribeTokenRead'];
export type UnsubscribeResult = Schemas['UnsubscribeResult'];
export type PushConfigRead = Schemas['PushConfigRead'];
export type PushSubscriptionCreatePayload = Schemas['PushSubscriptionCreate'];
export type PushSubscriptionRead = Schemas['PushSubscriptionRead'];
export type ActionStatus = Schemas['ActionStatus'];
export type InvitationSendResult = Schemas['InvitationSendResult'];
export type ApiTokenRead = Schemas['ApiTokenRead'];
export type ApiTokenCreatedRead = Schemas['ApiTokenCreatedRead'];
export type ApiTokenCreatePayload = Schemas['ApiTokenCreate'];

// --- dashboards (EAB-96) ------------------------------------------------------

export type DashboardRead = Schemas['DashboardRead'];
export type DashboardDetailRead = Schemas['DashboardDetailRead'];
export type DashboardWidgetRead = Schemas['DashboardWidgetRead'];
export type DashboardDataRead = Schemas['DashboardDataRead'];
export type WidgetDataRead = Schemas['WidgetDataRead'];
export type DashboardFilters = Schemas['DashboardFilters'];
export type DashboardCreatePayload = Schemas['DashboardCreate'];
export type DashboardPatchPayload = Schemas['DashboardPatch'];
export type DashboardWidgetCreatePayload = Schemas['DashboardWidgetCreate'];
export type DashboardWidgetPatchPayload = Schemas['DashboardWidgetPatch'];
export type BreakdownBucket = Schemas['BreakdownBucket'];
export type CompletionPoint = Schemas['CompletionPoint'];
export type OverdueData = Schemas['OverdueData'];
export type OverdueTask = Schemas['OverdueTask'];
export type WorkloadRow = Schemas['WorkloadRow'];
export type DashboardSharing = DashboardRead['sharing'];
export type DashboardWidgetKind = DashboardWidgetRead['kind'];
// --- security: MFA, sessions and the security audit log (E24) ----------------

export type MfaStatus = Schemas['MfaStatusRead'];
export type MfaEnrollment = Schemas['MfaEnrollmentRead'];
export type MfaEnrollmentResult = Schemas['MfaEnrollmentResult'];
export type MfaChallengeResult = Schemas['MfaChallengeResult'];
export type MfaCodeConfirm = Schemas['MfaCodeConfirm'];
export type MfaDisableRequest = Schemas['MfaDisableRequest'];
export type MfaPasswordConfirm = Schemas['MfaPasswordConfirm'];
export type RecoveryCodes = Schemas['RecoveryCodesRead'];
export type Session = Schemas['SessionRead'];
export type SecurityEvent = Schemas['SecurityEventRead'];
export type SecurityEventPage = Schemas['SecurityEventPage'];

// --- goals, portfolios and strategy map (EAB-102) ----------------------------

export type GoalSummaryRead = Schemas['GoalSummaryRead'];
export type GoalRead = Schemas['GoalRead'];
/**
 * GoalCreate with progress optional: the server defaults it to 0 and rejects
 * non-zero progress in rollup modes, so clients omit it for rollup goals.
 */
export type GoalCreatePayload = Omit<Schemas['GoalCreate'], 'progress'> & {
  progress?: number;
};
export type GoalPatchPayload = Schemas['GoalPatch'];
export type GoalLinkedTaskRead = Schemas['GoalLinkedTaskRead'];
export type ProjectRollupRead = Schemas['ProjectRollupRead'];
export type GoalKind = GoalRead['kind'];
export type GoalStatus = GoalRead['status'];
export type GoalProgressMode = GoalRead['progress_mode'];
export type PortfolioRead = Schemas['PortfolioRead'];
export type PortfolioDetailRead = Schemas['PortfolioDetailRead'];
export type PortfolioCreatePayload = Schemas['PortfolioCreate'];
export type PortfolioPatchPayload = Schemas['PortfolioPatch'];
export type PortfolioHealth = PortfolioRead['health'];
export type StrategyMapRead = Schemas['StrategyMapRead'];

// --- time tracking & timesheets (EAB-101) ------------------------------------

export type TaskTimeSummaryRead = Schemas['TaskTimeSummaryRead'];
export type TimeEntryRead = Schemas['TimeEntryRead'];
export type TimeEntryCreatePayload = Schemas['TimeEntryCreate'];
export type TimeEntryPatchPayload = Schemas['TimeEntryPatch'];
export type TimerStartPayload = Schemas['TimerStart'];
export type TimerStopPayload = Schemas['TimerStop'];
export type RunningTimerRead = Schemas['RunningTimerRead'];
export type TimesheetRead = Schemas['TimesheetRead'];
export type TimesheetSummaryRead = Schemas['TimesheetSummaryRead'];
export type TimesheetActionPayload = Schemas['TimesheetAction'];
export type TimesheetReviewPayload = Schemas['TimesheetReview'];
export type TimeRow = Schemas['TimeRow'];
export type TimesheetStatus = TimesheetRead['status'];

// --- workload & capacity planning (E20) ----------------------------------------

export type WorkloadRead = Schemas['WorkloadRead'];
export type WorkloadTaskRead = Schemas['WorkloadTaskRead'];
export type WorkloadBucketRead = Schemas['WorkloadBucketRead'];
export type WorkloadRowRead = Schemas['WorkloadRowRead'];
export type WorkloadFilters = Schemas['WorkloadFilters'];
export type WorkloadSettingRead = Schemas['WorkloadSettingRead'];
export type WorkloadSettingPatchPayload = Schemas['WorkloadSettingPatch'];
export type WorkloadCapacityRead = Schemas['WorkloadCapacityRead'];
export type WorkloadCapacityPutPayload = Schemas['WorkloadCapacityPut'];
export type WorkloadGranularity = WorkloadRead['granularity'];
export type WorkloadEstimateUnit = WorkloadRead['estimate_unit'];

// --- outbound webhooks (E10) -------------------------------------------------

export type WebhookSubscriptionRead = Schemas['WebhookSubscriptionRead'];
export type WebhookSubscriptionCreated = Schemas['WebhookSubscriptionCreated'];
export type WebhookSubscriptionCreatePayload = Schemas['WebhookSubscriptionCreate'];
export type WebhookSubscriptionPatchPayload = Schemas['WebhookSubscriptionPatch'];
export type WebhookDeliveryRead = Schemas['WebhookDeliveryRead'];
export type WebhookDeliveryDetail = Schemas['WebhookDeliveryDetail'];

// --- automation rules (EAB-91) ---------------------------------------------

export type AutomationRuleRead = Schemas['AutomationRuleRead'];
export type AutomationRuleCreatePayload = Schemas['AutomationRuleCreate'];
export type AutomationRulePatchPayload = Schemas['AutomationRulePatch'];
export type AutomationRunRead = Schemas['AutomationRunRead'];
export type AutomationCatalogRead = Schemas['AutomationCatalogRead'];
export type AutomationCondition = Schemas['AutomationCondition'];
export type AutomationConditions = Schemas['AutomationConditions'];
export type AutomationAction = Schemas['AutomationAction'];
export type AutomationTriggerConfig = Schemas['AutomationTriggerConfig'];
export type AutomationDryRunRequest = Schemas['AutomationDryRunRequest'];
export type AutomationDryRunRead = Schemas['AutomationDryRunRead'];
export type AutomationConditionResult = Schemas['AutomationConditionResult'];
export type AutomationActionPreview = Schemas['AutomationActionPreview'];

// --- admin runtime settings (Task 9) ----------------------------------------

export type SettingsFieldRead = Schemas['SettingsFieldRead'];
export type SettingsGroupRead = Schemas['SettingsGroupRead'];
export type SettingsRead = Schemas['SettingsRead'];
export type SettingsSectionRead = Schemas['SettingsSectionRead'];
export type SettingsUpdatePayload = Schemas['SettingsUpdate'];
export type SettingsUpdateOut = Schemas['SettingsUpdateOut'];
export type SchedulerJobRead = Schemas['SchedulerJobRead'];
export type SchedulerStatusRead = Schemas['SchedulerStatusRead'];
export type EmailStatusRead = Schemas['EmailStatusRead'];
export type EmailOutboxRead = Schemas['EmailOutboxRead'];
export type EmailTestResult = Schemas['EmailTestResult'];

// --- errors ------------------------------------------------------------------

/** Canonical error envelope (RFC 9457 problem details + Dispatch extensions). */
export type ErrorResponse = Schemas['ErrorResponse'];
export type FieldError = Schemas['FieldError'];

// --- realtime ----------------------------------------------------------------

/** WS ticket mint response (POST /ws/tickets); frames carry ids only. */
export type TicketRead = Schemas['TicketRead'];

// --- external sharing (E19) -------------------------------------------------
export type ShareLinkRead = Schemas['ShareLinkRead'];
export type ShareLinkCreated = Schemas['ShareLinkCreated'];
export type ShareLinkCreatePayload = Schemas['ShareLinkCreate'];
export type PublicShareRead = Schemas['PublicShareRead'];
export type PublicTaskSummary = Schemas['PublicTaskSummary'];
export type ShareUnlockRead = Schemas['ShareUnlockRead'];
export type GuestRead = Schemas['GuestRead'];
/** GuestCreate with send_invitation optional (the server defaults it to false). */
export type GuestCreatePayload = Omit<Schemas['GuestCreate'], 'send_invitation'> & {
  send_invitation?: boolean;
};
export type GuestPatchPayload = Schemas['GuestPatch'];
export type GuestProjectGrant = Schemas['GuestProjectGrant'];
export type GuestAccess = GuestProjectGrant['access'];
