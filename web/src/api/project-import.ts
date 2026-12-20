/**
 * Project import transport (EAB-55).
 *
 * The backend contract is fixed but its generated types land with the
 * OpenAPI export owned by the backend workstream. Until then this module is
 * the single local mirror of ProjectImportRead, so switching to
 * Schemas['ProjectImportRead'] later is a one-line change here and nothing
 * in the dialog or tests has to move.
 *
 * The request is multipart/form-data: apiRequest deliberately leaves the
 * Content-Type unset for FormData bodies (the browser adds the boundary)
 * and still echoes the CSRF cookie for the mutating POST.
 */
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { apiRequest } from './client';
import { primeCsrf } from './hooks/common';
import { myProjectsQueryKey, workspacesQueryKey } from './queryKeys';
import type { ProjectRead } from './types';

export interface ProjectImportIssue {
  code: string;
  message: string;
}

export interface ProjectImportCounts {
  statuses: number;
  boards: number;
  tasks: number;
  subtasks: number;
  tags_created: number;
  tags_reused: number;
  comments: number;
  attachments: number;
  relations: number;
  watchers: number;
}

export interface ProjectImportIdMap {
  statuses: Record<string, number>;
  boards: Record<string, number>;
  tasks: Record<string, number>;
  comments: Record<string, number>;
  attachments: Record<string, number>;
  tags: Record<string, number>;
  users: Record<string, number>;
  task_keys: Record<string, string>;
}

/** POST /api/v1/projects/import response (dry run and real import share it). */
export interface ProjectImportRead {
  dry_run: boolean;
  valid: boolean;
  project: ProjectRead | null;
  counts: ProjectImportCounts;
  warnings: ProjectImportIssue[];
  errors: ProjectImportIssue[];
  id_map: ProjectImportIdMap;
}

export interface ProjectImportArgs {
  file: File;
  workspaceId: number;
  dryRun: boolean;
  /** Source identity -> target username/email; omitted when empty. */
  userMap?: Record<string, string>;
}

/** Multipart body for POST /projects/import (field names are the contract). */
export function buildProjectImportFormData({
  file,
  workspaceId,
  dryRun,
  userMap,
}: ProjectImportArgs): FormData {
  const form = new FormData();
  form.append('file', file);
  form.append('workspace_id', String(workspaceId));
  form.append('dry_run', String(dryRun));
  if (userMap !== undefined && Object.keys(userMap).length > 0) {
    form.append('user_map', JSON.stringify(userMap));
  }
  return form;
}

export async function importProject(args: ProjectImportArgs): Promise<ProjectImportRead> {
  return apiRequest<ProjectImportRead>('/projects/import', {
    method: 'POST',
    body: buildProjectImportFormData(args),
  });
}

/**
 * Import mutation. A dry run never invalidates caches; a real import primes
 * the projects and workspaces lists so the new project shows up everywhere.
 */
export function useImportProject() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (args: ProjectImportArgs) => {
      await primeCsrf();
      return importProject(args);
    },
    onSuccess: (result, args) => {
      if (args.dryRun || result.project === null) return;
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
      void queryClient.invalidateQueries({ queryKey: workspacesQueryKey });
    },
  });
}
