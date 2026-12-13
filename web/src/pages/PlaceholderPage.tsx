import { PageLayout } from '@ui';

/**
 * Scaffold placeholder for routes whose real screens land in later tasks.
 * Real guards and data wiring arrive with the auth task; for now every
 * placeholder route renders its title inside the shared page chrome.
 */
export function PlaceholderPage({ title, description }: { title: string; description: string }) {
  return (
    <PageLayout title={title}>
      <p className="text-body text-fg-muted">{description}</p>
    </PageLayout>
  );
}
