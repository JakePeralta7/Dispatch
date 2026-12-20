import {
  Alert,
  Badge,
  Button,
  Dialog,
  EmptyState,
  FileDropZone,
  FormField,
  SelectField,
  Skeleton,
} from '@ui';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import { ApiError } from '../api/client';
import { errorMessage } from '../api/errors';
import type { WorkspaceRead } from '../api/hooks';
import {
  type ProjectImportCounts,
  type ProjectImportIssue,
  type ProjectImportRead,
  useImportProject,
} from '../api/project-import';

/**
 * Import dialog for a Dispatch JSON export (EAB-55).
 *
 * Preview posts dry_run=true and renders the server's counts, warnings and
 * errors without writing; Import posts dry_run=false and, on success, closes
 * the dialog and navigates to the created project. Errors keep the dialog
 * open with the server's message (RFC 9457 problem details via ApiError).
 *
 * Only workspaces where the caller can create projects are offered: a
 * viewer membership is filtered out before the select is built.
 */

/** Mirrors the backend MAX_IMPORT_BYTES so oversize files fail before upload. */
const MAX_IMPORT_BYTES = 64 * 1024 * 1024;
const MAX_IMPORT_MIB = MAX_IMPORT_BYTES / (1024 * 1024);

const COUNT_FIELDS: ReadonlyArray<[keyof ProjectImportCounts, string]> = [
  ['statuses', 'Statuses'],
  ['boards', 'Boards'],
  ['tasks', 'Tasks'],
  ['subtasks', 'Subtasks'],
  ['tags_created', 'Tags created'],
  ['tags_reused', 'Tags reused'],
  ['comments', 'Comments'],
  ['attachments', 'Attachments'],
  ['relations', 'Relations'],
  ['watchers', 'Watchers'],
];

/**
 * Parse the optional user_map textarea: a JSON object whose values are
 * non-empty target usernames/emails. Empty text is a valid empty map;
 * anything else returns null so the caller can show one field error.
 */
export function parseUserMap(text: string): Record<string, string> | null {
  const trimmed = text.trim();
  if (trimmed === '') return {};
  let value: unknown;
  try {
    value = JSON.parse(trimmed);
  } catch {
    return null;
  }
  if (value === null || typeof value !== 'object' || Array.isArray(value)) return null;
  const entries = Object.entries(value as Record<string, unknown>);
  if (entries.some(([, target]) => typeof target !== 'string' || target.trim() === '')) {
    return null;
  }
  // The backend matches target usernames/emails exactly, so trailing spaces
  // in a hand-typed map would silently fail to resolve.
  return Object.fromEntries(
    entries.map(([source, target]) => [source, (target as string).trim()]),
  ) as Record<string, string>;
}

/** One import failure: the envelope message plus its field-level details. */
interface ImportError {
  message: string;
  fields: Readonly<Record<string, readonly string[]>>;
}

function toImportError(error: unknown, fallback: string): ImportError {
  return {
    message: errorMessage(error, fallback),
    fields: error instanceof ApiError ? error.fields : {},
  };
}

function IssueList({ issues }: { issues: ProjectImportIssue[] }) {
  return (
    <ul className="list-disc space-y-1 ps-4">
      {issues.map((issue) => (
        <li key={`${issue.code}:${issue.message}`}>{issue.message}</li>
      ))}
    </ul>
  );
}

function PreviewPanel({ preview }: { preview: ProjectImportRead }) {
  return (
    <div className="space-y-3" data-testid="import-preview">
      {preview.valid ? (
        <Alert variant="success" role="status">
          Preview ready. Nothing has been written yet.
        </Alert>
      ) : (
        <Alert variant="error" role="alert">
          Fix the errors below before importing.
        </Alert>
      )}
      <div className="flex flex-wrap gap-2">
        {COUNT_FIELDS.map(([field, label]) => (
          <Badge key={field} variant="neutral" className="tabular-nums">
            {label}: {preview.counts[field]}
          </Badge>
        ))}
      </div>
      {preview.warnings.length > 0 ? (
        <Alert variant="warning" role="status">
          <p className="font-medium">Warnings</p>
          <IssueList issues={preview.warnings} />
        </Alert>
      ) : null}
      {preview.errors.length > 0 ? (
        <Alert variant="error" role="alert">
          <p className="font-medium">Errors</p>
          <IssueList issues={preview.errors} />
        </Alert>
      ) : null}
    </div>
  );
}

export interface ImportProjectDialogProps {
  workspaces: readonly WorkspaceRead[];
  workspacesLoading?: boolean;
  workspacesError?: Error | null;
  onClose: () => void;
}

export function ImportProjectDialog({
  workspaces,
  workspacesLoading = false,
  workspacesError = null,
  onClose,
}: ImportProjectDialogProps) {
  const navigate = useNavigate();
  const importMutation = useImportProject();
  const importableWorkspaces = workspaces.filter((workspace) => workspace.role !== 'viewer');
  const [workspaceChoice, setWorkspaceChoice] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [userMapText, setUserMapText] = useState('');
  const [userMapError, setUserMapError] = useState<string | null>(null);
  const [preview, setPreview] = useState<ProjectImportRead | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [serverError, setServerError] = useState<ImportError | null>(null);
  // Any input change invalidates in-flight requests: a late preview or import
  // response for old inputs must not overwrite the panel for the new ones.
  const requestSeq = useRef(0);

  const selectedWorkspace = importableWorkspaces.some(
    (workspace) => String(workspace.id) === workspaceChoice,
  )
    ? workspaceChoice
    : String(importableWorkspaces[0]?.id ?? '');
  const pending = importMutation.isPending;
  const previewing = pending && importMutation.variables?.dryRun === true;
  const importing = pending && importMutation.variables?.dryRun === false;
  const hasInputs = file !== null && selectedWorkspace !== '';
  const canPreview = hasInputs && !pending;
  const canImport =
    hasInputs && !pending && (preview === null || (preview.valid && preview.errors.length === 0));

  // Reset a preview that no longer belongs to the current inputs, including
  // when a workspaces refetch drops the selected workspace (the select then
  // falls back to another one while the old preview would still be shown).
  const previewInputs = useMemo(
    () => [selectedWorkspace, file, userMapText] as const,
    [selectedWorkspace, file, userMapText],
  );
  const lastPreviewInputs = useRef(previewInputs);
  useEffect(() => {
    if (lastPreviewInputs.current === previewInputs) return;
    lastPreviewInputs.current = previewInputs;
    requestSeq.current += 1;
    setPreview(null);
    setServerError(null);
  }, [previewInputs]);

  const readUserMap = (): Record<string, string> | null => {
    const parsed = parseUserMap(userMapText);
    if (parsed === null) {
      setUserMapError('Enter a JSON object mapping source users to target usernames or emails.');
      return null;
    }
    setUserMapError(null);
    return parsed;
  };

  const handlePreview = async () => {
    if (importMutation.isPending) return;
    if (file === null || selectedWorkspace === '') return;
    const userMap = readUserMap();
    if (userMap === null) return;
    const requestId = ++requestSeq.current;
    setServerError(null);
    try {
      const result = await importMutation.mutateAsync({
        file,
        workspaceId: Number(selectedWorkspace),
        dryRun: true,
        ...(Object.keys(userMap).length > 0 ? { userMap } : {}),
      });
      if (requestId !== requestSeq.current) return;
      setPreview(result);
    } catch (error) {
      if (requestId !== requestSeq.current) return;
      setPreview(null);
      setServerError(toImportError(error, 'Could not validate the export file.'));
    }
  };

  const handleImport = async () => {
    if (importMutation.isPending) return;
    if (file === null || selectedWorkspace === '') return;
    if (preview !== null && !canImport) return;
    const userMap = readUserMap();
    if (userMap === null) return;
    const requestId = ++requestSeq.current;
    setServerError(null);
    try {
      const result = await importMutation.mutateAsync({
        file,
        workspaceId: Number(selectedWorkspace),
        dryRun: false,
        ...(Object.keys(userMap).length > 0 ? { userMap } : {}),
      });
      if (requestId !== requestSeq.current) return;
      if (result.project !== null) {
        toast.success(`Imported "${result.project.name}".`);
        onClose();
        navigate(`/projects/${result.project.id}`);
      } else {
        setPreview(result);
      }
    } catch (error) {
      if (requestId !== requestSeq.current) return;
      setServerError(toImportError(error, 'Could not import the project.'));
    }
  };

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title="Import project"
      description="Create a new project from a Dispatch JSON export."
      maxWidth="max-w-xl"
    >
      <div className="space-y-4">
        <Alert variant="info">
          Imports create a new project. Attachment files and activity history are not included.
        </Alert>
        {serverError !== null ? (
          <Alert variant="error" role="alert">
            <p>{serverError.message}</p>
            {Object.keys(serverError.fields).length > 0 ? (
              <ul className="list-disc space-y-1 ps-4 pt-1">
                {Object.entries(serverError.fields).flatMap(([field, messages]) =>
                  messages.map((message) => (
                    <li key={`${field}:${message}`}>
                      {field}: {message}
                    </li>
                  )),
                )}
              </ul>
            ) : null}
          </Alert>
        ) : null}
        {workspacesLoading ? (
          <Skeleton lines={2} />
        ) : workspacesError !== null ? (
          <Alert variant="error" role="alert">
            Could not load your workspaces. Close this dialog and try again.
          </Alert>
        ) : importableWorkspaces.length === 0 ? (
          <EmptyState
            title="No workspace to import into"
            description="Importing a project needs a workspace where you are a member, admin or owner."
          />
        ) : (
          <>
            <SelectField
              id="import-project-workspace"
              label="Workspace"
              value={selectedWorkspace}
              onChange={(value) => {
                setWorkspaceChoice(value);
                setPreview(null);
                setServerError(null);
              }}
              options={importableWorkspaces.map((workspace) => ({
                value: String(workspace.id),
                label: workspace.name,
              }))}
              disabled={pending}
            />
            <FileDropZone
              accept=".json,application/json"
              maxSizeBytes={MAX_IMPORT_BYTES}
              title="Drop the export JSON here or click to browse"
              hint={
                file === null
                  ? `Only .json exports from Dispatch, up to ${MAX_IMPORT_MIB} MiB`
                  : `Selected: ${file.name}`
              }
              error={fileError ?? undefined}
              onReject={(_rejected, reason) => {
                setFile(null);
                setFileError(
                  reason === 'size'
                    ? `The import file exceeds the ${MAX_IMPORT_MIB} MiB limit.`
                    : 'Only Dispatch JSON exports (.json) are supported.',
                );
                setPreview(null);
                setServerError(null);
              }}
              onFiles={(files) => {
                setFile(files[0] ?? null);
                setFileError(null);
              }}
              disabled={pending}
            />
            <FormField
              id="import-project-user-map"
              label="User mapping (optional)"
              value={userMapText}
              onChange={(value) => {
                setUserMapText(value);
                setUserMapError(null);
                setPreview(null);
              }}
              type="textarea"
              rows={3}
              placeholder={'{"alice@example.com": "alice"}'}
              hint="JSON object mapping a source username, email or id to a target username or email. Unmapped optional users are dropped with a warning."
              error={userMapError ?? undefined}
              disabled={pending}
            />
            {preview !== null ? <PreviewPanel preview={preview} /> : null}
          </>
        )}
        <div className="flex flex-wrap justify-end gap-2 pt-2">
          <Button type="button" variant="secondary" onClick={onClose} disabled={pending}>
            Cancel
          </Button>
          {!workspacesLoading && workspacesError === null && importableWorkspaces.length > 0 ? (
            <>
              <Button
                type="button"
                variant="secondary"
                onClick={() => void handlePreview()}
                disabled={!canPreview}
                loading={previewing}
              >
                Preview
              </Button>
              <Button
                type="button"
                onClick={() => void handleImport()}
                disabled={!canImport}
                loading={importing}
              >
                Import
              </Button>
            </>
          ) : null}
        </div>
      </div>
    </Dialog>
  );
}
