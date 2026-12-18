/**
 * Attachments section for the task slideover (Task 11): metadata list with
 * downloads, a FileDropZone wired to the injectable uploader with per-file
 * progress, and delete behind a ConfirmDialog (uploader or project admin+;
 * the server enforces the same rule). Attachments are task-level only in
 * v1 -- the API also accepts comment_id, but there is no comment UI for it.
 */

import { Button, ConfirmDialog, FileDropZone, Meter, Skeleton } from '@ui';
import { File, FileImage, FileText, Trash2 } from 'lucide-react';
import { useRef, useState } from 'react';
import { toast } from 'sonner';
import { API_BASE_URL, ApiError } from '../api/client';
import { errorMessage } from '../api/errors';
import {
  type AttachmentRead,
  useDeleteAttachment,
  useTaskAttachments,
  useUploadAttachment,
} from '../api/hooks';
import type { AttachmentUploader } from '../api/upload';

/** Human-readable byte size ("1.5 KiB"); counts negative input as 0 B. */
export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  const units = ['B', 'KiB', 'MiB', 'GiB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const rendered = unit === 0 ? String(Math.round(value)) : value.toFixed(1).replace(/\.0$/, '');
  return `${rendered} ${units[unit]}`;
}

/** Scoped download URL for one attachment (server re-checks visibility). */
export function attachmentDownloadUrl(attachmentId: number): string {
  return `${API_BASE_URL}/attachments/${attachmentId}/download`;
}

/** Toast copy for an upload/delete failure, mapping the API codes. */
export function attachmentErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    if (error.code === 'file_too_large' || error.status === 413) {
      return 'That file is too large to upload.';
    }
    if (error.code === 'attachment_limit' || error.status === 409) {
      return 'This task already has the maximum number of attachments.';
    }
    return error.message || fallback;
  }
  return errorMessage(error, fallback);
}

function AttachmentTypeIcon({ contentType }: { contentType: string }) {
  const Icon = contentType.startsWith('image/')
    ? FileImage
    : contentType.startsWith('text/') || contentType === 'application/pdf'
      ? FileText
      : File;
  return <Icon size={16} className="shrink-0 text-fg-muted" aria-hidden="true" />;
}

interface PendingUpload {
  key: number;
  filename: string;
  progress: number;
}

export interface TaskAttachmentsProps {
  taskId: number;
  projectId: number;
  readOnly: boolean;
  meId: number | null;
  /** Caller's effective project role (delete gate for non-uploaders). */
  myRole: string | null;
  /** Injectable uploader seam; defaults to the XHR uploader. */
  uploader?: AttachmentUploader;
}

export function TaskAttachments({
  taskId,
  projectId,
  readOnly,
  meId,
  myRole,
  uploader,
}: TaskAttachmentsProps) {
  const attachmentsQuery = useTaskAttachments(taskId);
  const uploadAttachment = useUploadAttachment(taskId, projectId, uploader);
  const deleteAttachment = useDeleteAttachment(taskId, projectId);
  const [pending, setPending] = useState<PendingUpload[]>([]);
  const [deleteTarget, setDeleteTarget] = useState<AttachmentRead | null>(null);
  const pendingKeyRef = useRef(0);

  const handleFiles = (files: File[]) => {
    void (async () => {
      for (const file of files) {
        pendingKeyRef.current += 1;
        const key = pendingKeyRef.current;
        setPending((current) => [...current, { key, filename: file.name, progress: 0 }]);
        try {
          await uploadAttachment.mutateAsync({
            file,
            onProgress: (fraction) => {
              const clamped = Math.min(1, Math.max(0, fraction));
              setPending((current) =>
                current.map((entry) =>
                  entry.key === key ? { ...entry, progress: clamped } : entry,
                ),
              );
            },
          });
        } catch (error) {
          toast.error(attachmentErrorMessage(error, 'Could not upload the file.'));
        } finally {
          setPending((current) => current.filter((entry) => entry.key !== key));
        }
      }
    })();
  };

  const canDelete = (attachment: AttachmentRead) =>
    meId !== null && (attachment.uploaded_by === meId || myRole === 'admin' || myRole === 'owner');

  return (
    <section className="space-y-2">
      <h3 className="text-sm font-semibold text-fg">Attachments</h3>
      {attachmentsQuery.isError ? (
        <p className="flex items-center gap-2 text-small text-danger-700">
          <span>Could not load attachments.</span>
          <Button
            type="button"
            size="sm"
            variant="secondary"
            onClick={() => void attachmentsQuery.refetch()}
          >
            Retry
          </Button>
        </p>
      ) : attachmentsQuery.isLoading ? (
        <Skeleton lines={2} />
      ) : (attachmentsQuery.data?.items ?? []).length === 0 ? (
        <p className="text-small text-fg-muted">No attachments yet.</p>
      ) : (
        <ul className="space-y-1.5">
          {(attachmentsQuery.data?.items ?? []).map((attachment) => (
            <li key={attachment.id} className="flex items-center gap-2">
              <AttachmentTypeIcon contentType={attachment.content_type} />
              <a
                href={attachmentDownloadUrl(attachment.id)}
                download={attachment.filename}
                aria-label={`Download ${attachment.filename}`}
                className="min-w-0 truncate text-small font-medium text-fg hover:underline"
              >
                {attachment.filename}
              </a>
              <span className="shrink-0 text-small text-fg-muted">
                {formatBytes(attachment.size_bytes)}
              </span>
              <span className="shrink-0 text-small text-fg-muted">
                {attachment.uploader.display_name}
              </span>
              {canDelete(attachment) ? (
                <Button
                  type="button"
                  variant="ghost"
                  size="icon"
                  aria-label={`Delete attachment ${attachment.filename}`}
                  disabled={deleteAttachment.isPending}
                  onClick={() => setDeleteTarget(attachment)}
                >
                  <Trash2 size={16} aria-hidden="true" />
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      )}

      {pending.length > 0 ? (
        <ul className="space-y-2" aria-label="Uploads in progress">
          {pending.map((entry) => (
            <li key={entry.key}>
              <Meter
                label={`Uploading ${entry.filename}`}
                ariaLabel={`Uploading ${entry.filename}`}
                value={Math.round(entry.progress * 100)}
                showValue={true}
              />
            </li>
          ))}
        </ul>
      ) : null}

      {readOnly ? null : (
        <FileDropZone
          onFiles={handleFiles}
          multiple={true}
          disabled={readOnly}
          title="Drop files here or click to browse"
          hint="Files are attached to this task."
          onReject={(file, reason) => {
            toast.error(
              reason === 'size'
                ? `${file.name} is too large to upload.`
                : `${file.name} has a type that cannot be uploaded.`,
            );
          }}
        />
      )}

      <ConfirmDialog
        open={deleteTarget !== null}
        title="Delete this attachment?"
        description={
          deleteTarget === null
            ? undefined
            : `"${deleteTarget.filename}" will be removed from this task.`
        }
        confirmLabel="Delete attachment"
        onConfirm={() => {
          if (deleteTarget === null) return;
          const target = deleteTarget;
          setDeleteTarget(null);
          deleteAttachment.mutate(target.id, {
            onError: (error) =>
              toast.error(attachmentErrorMessage(error, 'Could not delete the attachment.')),
          });
        }}
        onOpenChange={(open) => {
          if (!open) setDeleteTarget(null);
        }}
        loading={deleteAttachment.isPending}
      />
    </section>
  );
}
