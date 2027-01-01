/**
 * Project import transport (EAB-55).
 *
 * Every HTTP shape here is an alias of the generated OpenAPI types in
 * './schema' (pnpm run gen:api), following the types.ts convention, so the
 * multipart field names and the report cannot drift from the server.
 *
 * The request is multipart/form-data: apiRequest deliberately leaves the
 * Content-Type unset for FormData bodies (the browser adds the boundary)
 * and still echoes the CSRF cookie for the mutating POST.
 */
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { apiRequest } from './client';
import { IMPORT_SOURCE_SPECS } from './import-source-metadata.generated';
import { myProjectsQueryKey, workspacesQueryKey } from './queryKeys';
import type { components } from './schema';

type Schemas = components['schemas'];

export type ProjectImportIssue = Schemas['ImportMessage'];
export type ProjectImportCounts = Schemas['ImportCounts'];
export type ProjectImportIdMap = Schemas['ImportIdMap'];

/**
 * POST /api/v1/projects/import response (dry run and real import share it).
 *
 * The report fields are required here even though the generated type marks
 * them optional: every one of them has a backend default (default_factory
 * for counts/warnings/errors/id_map, None for project), and Pydantic always
 * serializes defaulted fields. 'project' is null on a dry run.
 */
export type ProjectImportRead = Omit<
  Schemas['ProjectImportRead'],
  'counts' | 'warnings' | 'errors' | 'id_map' | 'project'
> & {
  project: Schemas['ProjectRead'] | null;
  counts: ProjectImportCounts;
  warnings: ProjectImportIssue[];
  errors: ProjectImportIssue[];
  id_map: ProjectImportIdMap;
};

export type ImportSourceSpec = (typeof IMPORT_SOURCE_SPECS)[number];
/** External source ids come from the generated backend registry metadata. */
export type ImportSource = ImportSourceSpec['id'];
export const importSourceSpecs: readonly ImportSourceSpec[] = IMPORT_SOURCE_SPECS;

export interface ProjectImportArgs {
  file: File;
  workspaceId: number;
  dryRun: boolean;
  /** Native archive (default) or an external export format. */
  source?: ImportSource;
  /** Target field -> source header; only meaningful for CSV-based sources. */
  columnMap?: Record<string, string>;
  /** Overrides the project name derived from the uploaded file name. */
  projectName?: string;
  /** Source identity -> target username/email; omitted when empty. */
  userMap?: Record<string, string>;
}

/** Multipart body for POST /projects/import (field names are the contract). */
export function buildProjectImportFormData({
  file,
  workspaceId,
  dryRun,
  source = 'dispatch',
  columnMap,
  projectName,
  userMap,
}: ProjectImportArgs): FormData {
  const form = new FormData();
  form.append('file', file);
  form.append('workspace_id', String(workspaceId));
  form.append('dry_run', String(dryRun));
  form.append('source', source);
  if (columnMap !== undefined && Object.keys(columnMap).length > 0) {
    form.append('column_map', JSON.stringify(columnMap));
  }
  if (projectName !== undefined && projectName.trim() !== '') {
    form.append('project_name', projectName.trim());
  }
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
      return importProject(args);
    },
    onSuccess: (result, args) => {
      if (args.dryRun || result.project === null) return;
      void queryClient.invalidateQueries({ queryKey: myProjectsQueryKey });
      void queryClient.invalidateQueries({ queryKey: workspacesQueryKey });
    },
  });
}
