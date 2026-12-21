/**
 * Minimal, non-secret identity kept for offline reopen.
 *
 * Only the fields an offline read-only shell needs are stored (id, username,
 * display name, admin flag) together with when they were last verified
 * online. No session token, cookie, CSRF token or API token is stored, and
 * the record is cleared on logout/login; online, the real `/auth/me` query
 * is always authoritative and a 401 still redirects to /login.
 */
export interface OfflineProfile {
  id: number;
  username: string;
  display_name: string;
  is_instance_admin: boolean;
  /** When the profile was last confirmed by a successful /auth/me. */
  verifiedAt: number;
}

const STORAGE_KEY = 'dispatch:offline-profile:v1';
/** Offline fallback is bounded: after this, only an online session works. */
export const OFFLINE_PROFILE_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;

export function saveOfflineProfile(
  user: {
    id: number;
    username: string;
    display_name: string;
    is_instance_admin: boolean;
  },
  now = Date.now(),
): void {
  const profile: OfflineProfile = {
    id: user.id,
    username: user.username,
    display_name: user.display_name,
    is_instance_admin: user.is_instance_admin,
    verifiedAt: now,
  };
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(profile));
  } catch {
    // Private mode / quota: offline reopen simply stays unavailable.
  }
}

export function readOfflineProfile(now = Date.now()): OfflineProfile | null {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw === null) return null;
    const parsed = JSON.parse(raw) as Partial<OfflineProfile>;
    if (
      typeof parsed.id !== 'number' ||
      typeof parsed.username !== 'string' ||
      typeof parsed.display_name !== 'string' ||
      typeof parsed.is_instance_admin !== 'boolean' ||
      typeof parsed.verifiedAt !== 'number'
    ) {
      return null;
    }
    if (now - parsed.verifiedAt > OFFLINE_PROFILE_MAX_AGE_MS) return null;
    return parsed as OfflineProfile;
  } catch {
    return null;
  }
}

export function clearOfflineProfile(): void {
  try {
    window.localStorage.removeItem(STORAGE_KEY);
  } catch {
    // Nothing to do.
  }
}

/** Who the offline queue belongs to, and whether writes are allowed. */
export interface OfflineQueueIdentity {
  userId: number | null;
  readOnly: boolean;
}

/**
 * Queue identity for the shell: the signed-in user when /auth/me succeeded,
 * otherwise the verified offline profile's user id - never a shared
 * anonymous queue. Cold offline (profile only, no live session) is
 * read-only: queued writes would be sent as whichever account signs in
 * later, so they are refused instead of being attributed to the wrong user.
 */
export function resolveOfflineQueueIdentity(
  user: { id: number } | null,
  profile: OfflineProfile | null,
): OfflineQueueIdentity {
  if (user !== null) return { userId: user.id, readOnly: false };
  if (profile !== null) return { userId: profile.id, readOnly: true };
  return { userId: null, readOnly: false };
}
