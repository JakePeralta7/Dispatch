/**
 * Status reorder payloads.
 *
 * The status PATCH accepts at most one anchor per move unless it names both a
 * real before and after neighbour: `app/services/anchors.py` rejects a body
 * that carries both fields with one of them `null` (BOTH_ANCHORS_ONE_NONE ->
 * 422 invalid_position). A single anchor is therefore the correct contract
 * for moving one slot up or down: `before_status_id` for up, `after_status_id`
 * for down. The edge rows have no payload (the UI disables those buttons).
 */

export interface StatusAnchor {
  id: number;
}

export type StatusMovePayload = { before_status_id: number } | { after_status_id: number };

export type StatusMoveDirection = 'up' | 'down';

export function statusMovePayload(
  items: readonly StatusAnchor[],
  index: number,
  direction: StatusMoveDirection,
): StatusMovePayload | null {
  if (index < 0 || index >= items.length) return null;
  if (direction === 'up') {
    if (index === 0) return null;
    return { before_status_id: items[index - 1].id };
  }
  if (index === items.length - 1) return null;
  return { after_status_id: items[index + 1].id };
}
