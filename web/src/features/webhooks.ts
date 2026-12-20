/** Outbound webhook event catalogue mirrored from app.vocabularies. */

export const WEBHOOK_EVENT_TYPES = [
  'task.created',
  'task.updated',
  'task.moved',
  'task.deleted',
  'task.restored',
  'comment.created',
  'comment.updated',
  'comment.deleted',
  'comment.mentioned',
  'comment.resolved',
  'comment.unresolved',
  'attachment.created',
  'attachment.deleted',
  'project.updated',
  'project.archived',
  'project.imported',
  'status.created',
  'status.updated',
  'status.deleted',
  'webhook.test',
] as const;
