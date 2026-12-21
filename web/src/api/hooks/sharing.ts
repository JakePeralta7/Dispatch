/** External sharing (E19): share links, guests and the public portal read. */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ApiError, apiDelete, apiGet, apiPatch, apiPost, apiPut } from '../client';
import {
  guestsPrefixQueryKey,
  guestsQueryKey,
  publicShareQueryKey,
  shareLinksPrefixQueryKey,
  shareLinksQueryKey,
} from '../queryKeys';
import type {
  GuestAccess,
  GuestCreatePayload,
  GuestPatchPayload,
  GuestProjectGrant,
  GuestRead,
  Items,
  PublicShareRead,
  ShareLinkCreated,
  ShareLinkCreatePayload,
  ShareLinkRead,
  ShareUnlockRead,
} from '../types';
import { primeCsrf } from './common';

export type {
  GuestAccess,
  GuestCreatePayload,
  GuestPatchPayload,
  GuestProjectGrant,
  GuestRead,
  PublicShareRead,
  ShareLinkCreated,
  ShareLinkCreatePayload,
  ShareLinkRead,
  ShareUnlockRead,
} from '../types';

function invalidateShareLinks(
  queryClient: ReturnType<typeof useQueryClient>,
  projectId: number,
): void {
  void queryClient.invalidateQueries({ queryKey: shareLinksPrefixQueryKey });
  void queryClient.invalidateQueries({ queryKey: shareLinksQueryKey(projectId) });
}

function invalidateGuests(
  queryClient: ReturnType<typeof useQueryClient>,
  workspaceId: number,
): void {
  void queryClient.invalidateQueries({ queryKey: guestsPrefixQueryKey });
  void queryClient.invalidateQueries({ queryKey: guestsQueryKey(workspaceId) });
}

/** A project's public share links (metadata only; admin+). */
export function useShareLinks(projectId: number | null, enabled = true) {
  return useQuery({
    queryKey: shareLinksQueryKey(projectId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<ShareLinkRead>>(`/projects/${projectId}/share-links`, { signal }),
    enabled: projectId !== null && enabled,
  });
}

/** Create a read-only link; the token is in the response exactly once (admin+). */
export function useCreateShareLink(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: ShareLinkCreatePayload) => {
      await primeCsrf();
      return apiPost<ShareLinkCreated>(`/projects/${projectId}/share-links`, payload);
    },
    onSuccess: () => invalidateShareLinks(queryClient, projectId),
  });
}

/** Revoke a link; every later access is a uniform 404 (admin+, idempotent). */
export function useRevokeShareLink(projectId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (shareLinkId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/projects/${projectId}/share-links/${shareLinkId}`);
    },
    onSuccess: () => invalidateShareLinks(queryClient, projectId),
  });
}

/** A workspace's guests with their project grants (workspace admin+). */
export function useGuests(workspaceId: number | null) {
  return useQuery({
    queryKey: guestsQueryKey(workspaceId ?? -1),
    queryFn: ({ signal }) =>
      apiGet<Items<GuestRead>>(`/workspaces/${workspaceId}/guests`, { signal }),
    enabled: workspaceId !== null,
  });
}

/** Invite a user as a guest with explicit grants (workspace admin+). */
export function useInviteGuest(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (payload: GuestCreatePayload) => {
      await primeCsrf();
      return apiPost<GuestRead>(`/workspaces/${workspaceId}/guests`, payload);
    },
    onSuccess: () => invalidateGuests(queryClient, workspaceId),
  });
}

/** Replace a guest's grants (workspace admin+). */
export function useUpdateGuest(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ userId, payload }: { userId: number; payload: GuestPatchPayload }) => {
      await primeCsrf();
      return apiPatch<GuestRead>(`/workspaces/${workspaceId}/guests/${userId}`, payload);
    },
    onSuccess: () => invalidateGuests(queryClient, workspaceId),
  });
}

/** Grant one project as read or comment (workspace admin+). */
export function useGrantGuestProject(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({
      userId,
      projectId,
      access,
    }: {
      userId: number;
      projectId: number;
      access: GuestAccess;
    }) => {
      await primeCsrf();
      return apiPut<GuestRead>(
        `/workspaces/${workspaceId}/guests/${userId}/projects/${projectId}?access=${encodeURIComponent(access)}`,
      );
    },
    onSuccess: () => invalidateGuests(queryClient, workspaceId),
  });
}

/** Remove one project grant (workspace admin+). */
export function useRevokeGuestProject(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ userId, projectId }: { userId: number; projectId: number }) => {
      await primeCsrf();
      await apiDelete<void>(`/workspaces/${workspaceId}/guests/${userId}/projects/${projectId}`);
    },
    onSuccess: () => invalidateGuests(queryClient, workspaceId),
  });
}

/** Remove a guest and every grant (workspace admin+). */
export function useRevokeGuest(workspaceId: number) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (userId: number) => {
      await primeCsrf();
      await apiDelete<void>(`/workspaces/${workspaceId}/guests/${userId}`);
    },
    onSuccess: () => invalidateGuests(queryClient, workspaceId),
  });
}

/**
 * Public read-only link payload (no auth). A password-protected link answers
 * 401 share_password_required until an unlock token is presented; the token
 * travels in a header, never the URL.
 */
export function usePublicShare(token: string | undefined, unlockToken: string | null = null) {
  return useQuery({
    queryKey: publicShareQueryKey(token ?? '', unlockToken !== null),
    queryFn: ({ signal }) =>
      apiGet<PublicShareRead>(`/public/shares/${encodeURIComponent(token ?? '')}`, {
        signal,
        headers: unlockToken ? { 'X-Share-Unlock': unlockToken } : undefined,
      }),
    enabled: Boolean(token),
    retry: false,
  });
}

/** Whether the public read failed only because a password is required. */
export function isPasswordRequired(error: unknown): boolean {
  return (
    error instanceof ApiError && error.status === 401 && error.code === 'share_password_required'
  );
}

/** Check a link password and mint a short-lived unlock token. */
export function useUnlockPublicShare(token: string) {
  return useMutation({
    mutationFn: (password: string) =>
      apiPost<ShareUnlockRead>(`/public/shares/${encodeURIComponent(token)}/unlock`, {
        password,
      }),
  });
}

/** Helper for the grant editor: turn a project id + access into a grant row. */
export function grantPayload(projectId: number, access: GuestAccess): GuestProjectGrant {
  return { project_id: projectId, access };
}
