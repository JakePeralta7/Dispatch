/** Shared SVG assets served from the `web/icons` submodule at the app base. */
const FAVICON_ICON = 'favicon.svg';

/**
 * The document favicon. `index.html` references the same name statically; the
 * sharedIcons Vite plugin emits the file from the icons submodule, and
 * `pnpm check:icons` verifies the name exists there.
 */
export function faviconUrl(): string {
  return `${import.meta.env.BASE_URL}${FAVICON_ICON}`;
}
