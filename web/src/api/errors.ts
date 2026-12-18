import type { ErrorSummaryItem } from '@ui';
import { ApiError } from './client';

/**
 * Map a thrown error onto ErrorSummary items. Backend `fields` (for example
 * a 422 password_policy body) become one item per message, linked to the
 * caller's field id when one is registered for that field name; a known
 * error `code` can likewise be linked via `fieldIdByCode`. Everything else
 * surfaces as a single form-level item carrying the server message.
 */
export function toErrorSummaryItems(
  error: unknown,
  fieldIds: Record<string, string> = {},
  fieldIdByCode: Record<string, string> = {},
): ErrorSummaryItem[] {
  if (error instanceof ApiError) {
    if (error.fields && Object.keys(error.fields).length > 0) {
      const items: ErrorSummaryItem[] = [];
      for (const [field, messages] of Object.entries(error.fields)) {
        const fieldId = fieldIds[field];
        for (const message of messages) {
          items.push(fieldId ? { fieldId, message } : { message });
        }
      }
      if (items.length > 0) return items;
    }
    const codeFieldId = fieldIdByCode[error.code];
    return codeFieldId
      ? [{ fieldId: codeFieldId, message: error.message }]
      : [{ message: error.message }];
  }
  if (error instanceof Error) return [{ message: error.message }];
  return [{ message: 'Something went wrong. Please try again.' }];
}

/**
 * The message a toast or inline error should show: the Error message when
 * there is one (ApiError extends Error), otherwise the caller's fallback.
 */
export function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error ? error.message : fallback;
}
