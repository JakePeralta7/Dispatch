/**
 * Attachment upload transport (Task 11).
 *
 * This is the one deliberate exception to the fetch client: progress
 * events need XMLHttpRequest. Everything else mirrors client.ts -- same
 * /api/v1 base, same-origin credentials, the dispatch_csrf cookie echoed
 * as X-CSRF-Token, the canonical problem+json error envelope surfaced as
 * ApiError, and a single retry when the server
 * answers csrf_invalid with a freshly minted cookie. Tests inject a fake AttachmentUploader instead
 * of driving jsdom XHR.
 */

import {
  API_BASE_URL,
  ApiError,
  apiErrorFromBody,
  CSRF_HEADER,
  CSRF_INVALID_CODE,
  ensureCsrfCookie,
  readCsrfToken,
} from './client';
import type { AttachmentRead } from './types';

/** Generated AttachmentRead alias, re-exported for existing importers. */
export type { AttachmentRead } from './types';

export interface UploadAttachmentArgs {
  taskId: number;
  file: File;
  /** Attach the file to one comment of the task instead of the task itself. */
  commentId?: number;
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
  // Same parser as the fetch client: the canonical problem+json envelope
  // is the contract; field errors come from the `errors` array.
  return apiErrorFromBody(parseBody(xhr), xhr.status, xhr.statusText || 'Upload failed');
}

function uploadOnce(args: UploadAttachmentArgs): Promise<AttachmentRead> {
  const { taskId, file, commentId, onProgress, signal } = args;
  return new Promise<AttachmentRead>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const formData = new FormData();
    formData.append('file', file);
    if (commentId !== undefined) {
      formData.append('comment_id', String(commentId));
    }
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
        new ApiError({
          status: 0,
          code: 'network_error',
          message: 'Upload failed. Check your connection and try again.',
        }),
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
  await ensureCsrfCookie();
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
