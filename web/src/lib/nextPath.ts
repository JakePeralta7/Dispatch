/**
 * Validate a post-login `next` redirect target. Only same-origin absolute
 * paths survive; absolute URLs, protocol-relative targets, backslash
 * tricks, and loops back to /login or /setup all fall back to '/'.
 */
export function validateNextPath(raw: string | null | undefined): string {
  if (!raw) return '/';
  if (!raw.startsWith('/') || raw.startsWith('//') || raw.startsWith('/\\')) return '/';
  try {
    const url = new URL(raw, 'https://dispatch.invalid');
    if (url.origin !== 'https://dispatch.invalid') return '/';
    if (url.pathname === '/login' || url.pathname === '/setup') return '/';
    return `${url.pathname}${url.search}${url.hash}`;
  } catch {
    return '/';
  }
}
