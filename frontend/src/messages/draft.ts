/** The gateway's MAX_MESSAGE_LENGTH; it drops anything longer. */
export const MAX_DRAFT_LENGTH = 4000;

/**
 * Put `insert` at the textarea's caret, replacing any selection, and move the
 * caret after it. Null when the result would exceed the length limit. The
 * textarea keeps its selection while the emoji picker has focus, so it is still
 * there to read when a pick arrives.
 */
export function insertAtCaret(
  node: HTMLTextAreaElement | null,
  value: string,
  insert: string
): { next: string; place: () => void } | null {
  const start = node?.selectionStart ?? value.length;
  const end = node?.selectionEnd ?? value.length;
  const next = value.slice(0, start) + insert + value.slice(end);
  if (next.length > MAX_DRAFT_LENGTH) return null;
  const caret = start + insert.length;
  return { next, place: () => node?.setSelectionRange(caret, caret) };
}
