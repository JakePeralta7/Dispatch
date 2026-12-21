/**
 * Project health chip: the latest status-update state rendered in the
 * project header and the overview. One vocabulary map keeps labels and
 * badge variants identical everywhere.
 */
import { Badge } from '@ui';
import type { ProjectStatusState } from '../../api/hooks';

type BadgeVariant = 'success' | 'warning' | 'danger' | 'neutral' | 'info';

export const PROJECT_STATUS_META: Record<
  ProjectStatusState,
  { label: string; variant: BadgeVariant }
> = {
  on_track: { label: 'On track', variant: 'success' },
  at_risk: { label: 'At risk', variant: 'warning' },
  off_track: { label: 'Off track', variant: 'danger' },
  on_hold: { label: 'On hold', variant: 'neutral' },
  complete: { label: 'Complete', variant: 'info' },
};

export const PROJECT_STATUS_OPTIONS = (
  Object.keys(PROJECT_STATUS_META) as ProjectStatusState[]
).map((value) => ({ value, label: PROJECT_STATUS_META[value].label }));

export function ProjectHealthChip({ health }: { health: ProjectStatusState | null | undefined }) {
  if (!health) return null;
  const meta = PROJECT_STATUS_META[health];
  return <Badge variant={meta.variant}>{'Health: ' + meta.label}</Badge>;
}
