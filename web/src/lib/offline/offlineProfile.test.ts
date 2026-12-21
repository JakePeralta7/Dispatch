import { beforeEach, describe, expect, it } from 'vitest';
import {
  clearOfflineProfile,
  OFFLINE_PROFILE_MAX_AGE_MS,
  readOfflineProfile,
  resolveOfflineQueueIdentity,
  saveOfflineProfile,
} from './offlineProfile';

const user = {
  id: 1,
  username: 'alice',
  display_name: 'Alice Admin',
  is_instance_admin: false,
};

describe('offline profile', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it('round-trips the minimal identity and clears it', () => {
    saveOfflineProfile(user, 1_000);

    expect(readOfflineProfile(2_000)).toEqual({ ...user, verifiedAt: 1_000 });

    clearOfflineProfile();
    expect(readOfflineProfile(2_000)).toBeNull();
  });

  it('expires after the bounded offline window', () => {
    saveOfflineProfile(user, 1_000);

    expect(readOfflineProfile(1_000 + OFFLINE_PROFILE_MAX_AGE_MS)).not.toBeNull();
    expect(readOfflineProfile(1_000 + OFFLINE_PROFILE_MAX_AGE_MS + 1)).toBeNull();
  });

  it('resolves the queue identity: live user, else the profile read-only', () => {
    const profile = { ...user, verifiedAt: 1_000 };
    expect(resolveOfflineQueueIdentity({ id: 9 }, profile)).toEqual({
      userId: 9,
      readOnly: false,
    });
    expect(resolveOfflineQueueIdentity(null, profile)).toEqual({ userId: 1, readOnly: true });
    expect(resolveOfflineQueueIdentity(null, null)).toEqual({ userId: null, readOnly: false });
  });

  it('ignores malformed records', () => {
    window.localStorage.setItem('dispatch:offline-profile:v1', '{"id":"x"}');

    expect(readOfflineProfile()).toBeNull();
  });
});
