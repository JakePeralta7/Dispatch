/** Conflict banner for the task slideover: 409 message + confirmed reload. */
import { Button, ConflictPanel } from '@ui';

export function TaskConflictPanel({
  message,
  onReload,
}: {
  message: string | null;
  onReload: () => void;
}) {
  if (message === null) return null;
  return (
    <ConflictPanel>
      <span className="flex flex-wrap items-center gap-3">
        <span>{message}</span>
        <Button type="button" size="sm" variant="secondary" onClick={onReload}>
          Reload
        </Button>
      </span>
    </ConflictPanel>
  );
}
