/**
 * Attachment upload transport (Task 11).
 *
 * This is the one deliberate exception to the fetch client: progress
 * events need XMLHttpRequest. Everything else mirrors client.ts -- same
 * /api/v1 base, same-origin credentials, the dispatch_csrf cookie echoed
 * as X-CSRF-Token, the {code, message, fields} error shape surfaced as
 * ApiError, and a single retry when the server answers csrf_invalid with
 * a freshly minted cookie. Tests inject a fake AttachmentUploader instead
 * of driving jsdom XHR.
 */

import { API_BASE_URL, ApiError, CSRF_HEADER, CSRF_INVALID_CODE, readCsrfToken } from './client';

/** AttachmentRead from the backend schemas (mirror app/api/schemas.py). */
export interface AttachmentRead {
  id: number;
  task_id: number;
  comment_id: number | null;
  uploaded_by: number;
  uploader: { id: number; username: string; display_name: string };
  filename: string;
  content_type: string;
  size_bytes: number;
  sha256: string;
  created_at: string;
  updated_at: string;
}

export interface UploadAttachmentArgs {
  taskId: number;
  file: File;
  onProgress?: (fraction: number) => void;
  signal?: AbortSignal;
}

export type AttachmentUploader = (args: UploadAttachmentArgs) => Promise<AttachmentRead>;

function parseBody(xhr: XMLHttpRequest): unknown {
  try {
    return JSON.parse(xhr.responseText) as unknown;
  } catch {
    return null;
  }
}

function toApiError(xhr: XMLHttpRequest): ApiError {
  const data = parseBody(xhr);
  const record =
    data !== null && typeof data === 'object' ? (data as Record<string, unknown>) : null;
  const code = typeof record?.code === 'string' && record.code ? record.code : 'http_error';
  const message =
    typeof record?.message === 'string' && record.message
      ? record.message
      : xhr.statusText || 'Upload failed';
  const fields =
    record?.fields !== null && typeof record?.fields === 'object' && record?.fields !== undefined
      ? (record.fields as Record<string, string[]>)
      : undefined;
  return new ApiError(
    fields === undefined ? { code, message } : { code, message, fields },
    xhr.status,
  );
}

function uploadOnce(args: UploadAttachmentArgs): Promise<AttachmentRead> {
  const { taskId, file, onProgress, signal } = args;
  return new Promise<AttachmentRead>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const formData = new FormData();
    formData.append('file', file);
    xhr.open('POST', `${API_BASE_URL}/tasks/${taskId}/attachments`);
    xhr.withCredentials = true;
    const csrfToken = readCsrfToken();
    if (csrfToken) {
      xhr.setRequestHeader(CSRF_HEADER, csrfToken);
    }
    if (xhr.upload) {
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable && event.total > 0) {
          onProgress?.(event.loaded / event.total);
        }
      };
    }
    const handleAbort = () => {
      xhr.abort();
    };
    if (signal) {
      if (signal.aborted) {
        reject(new Error('Upload cancelled'));
        return;
      }
      signal.addEventListener('abort', handleAbort, { once: true });
    }
    xhr.onload = () => {
      signal?.removeEventListener('abort', handleAbort);
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(parseBody(xhr) as AttachmentRead);
      } else {
        reject(toApiError(xhr));
      }
    };
    xhr.onerror = () => {
      signal?.removeEventListener('abort', handleAbort);
      reject(
        new ApiError(
          { code: 'network_error', message: 'Upload failed. Check your connection and try again.' },
          0,
        ),
      );
    };
    xhr.onabort = () => {
      signal?.removeEventListener('abort', handleAbort);
      reject(new Error('Upload cancelled'));
    };
    xhr.send(formData);
  });
}

/** Default uploader: XHR with progress; injectable seam for tests. */
export async function xhrUploadAttachment(args: UploadAttachmentArgs): Promise<AttachmentRead> {
  try {
    return await uploadOnce(args);
  } catch (error) {
    // Mirror client.ts: a csrf_invalid 403 mints a fresh cookie, so
    // re-reading it and retrying exactly once recovers.
    if (
      error instanceof ApiError &&
      error.status === 403 &&
      error.code === CSRF_INVALID_CODE &&
      !args.signal?.aborted
    ) {
      return uploadOnce(args);
    }
    throw error;
  }
}
