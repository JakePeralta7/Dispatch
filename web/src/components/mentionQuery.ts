/**
 * Pure @mention token helper for the editor autocomplete.
 *
 * Kept out of the Lexical implementation so the token rule (charset, trailing
 * punctuation) is unit-testable in jsdom, where real typing through
 * contenteditable is not reliable.
 */

/** The username fragment after the last @ trigger before the caret, or null. */
export function mentionQueryBeforeCaret(textBeforeCaret: string): string | null {
  const match = /(?:^|\s)@([A-Za-z0-9_.-]*)$/.exec(textBeforeCaret);
  return match ? match[1] : null;
}
