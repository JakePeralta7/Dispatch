import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readOfflineProfile, saveOfflineProfile } from './offlineProfile';
import { purgeOfflineCaches, readCacheOwner, writeCacheOwner } from './session';

const user = {
  id: 1,
  username: 'alice',
  display_name: 'Alice Admin',
  is_instance_admin: false,
};

function installFakeCaches(names: string[]) {
  const deleted: string[] = [];
  const stores = [...names];
  vi.stubGlobal('caches', {
    keys: async () => [...stores],
    delete: async (name: string) => {
      deleted.push(name);
      stores.splice(stores.indexOf(name), 1);
      return true;
    },
  });
  return deleted;
}

describe('auth-change purge', () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('deletes API caches but keeps the shell and static caches', async () => {
    const deleted = installFakeCaches([
      'dispatch-api-v2',
      'dispatch-shell-v2',
      'dispatch-static-v2',
    ]);

    await purgeOfflineCaches();

    expect(deleted).toEqual(['dispatch-api-v2']);
  });

  it('clears the offline identity and survives a missing CacheStorage', async () => {
    saveOfflineProfile(user);

    await purgeOfflineCaches();

    expect(readOfflineProfile()).toBeNull();
  });

  it('round-trips the cache owner marker', () => {
    expect(readCacheOwner()).toBeNull();
    writeCacheOwner(7);
    expect(readCacheOwner()).toBe(7);
  });
});
