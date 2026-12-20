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
  type ImportSource,
  type ProjectImportCounts,
  type ProjectImportIssue,
  type ProjectImportRead,
  useImportProject,
} from '../api/project-import';

/**
 * Import dialog for a Dispatch JSON export or an external task-manager export.
 *
 * Preview posts dry_run=true and renders the server's counts, warnings and
 * errors (with source row numbers) without writing; Import posts dry_run=false
 * and, on success, closes the dialog and navigates to the created project.
 * For generic CSV the dialog reads the header row locally, offers a
 * field-to-column mapping (pre-filled from common header names) and sends it
 * as column_map. Asana/Monday/Jira/Trello presets are mapped server-side.
 *
 * Only workspaces where the caller can create projects are offered: a viewer
 * membership is filtered out before the select is built.
 */

/** Mirrors the backend MAX_IMPORT_BYTES so oversize files fail before upload. */
const MAX_IMPORT_BYTES = 64 * 1024 * 1024;
const MAX_IMPORT_MIB = MAX_IMPORT_BYTES / (1024 * 1024);

interface SourceOption {
  value: ImportSource;
  label: string;
  accept: string;
  hint: string;
  /** Human name used in validation messages. */
  short: string;
}

const SOURCE_OPTIONS: readonly SourceOption[] = [
  {
    value: 'dispatch',
    label: 'Dispatch JSON export',
    accept: '.json,application/json',
    hint: 'The versioned .json archive from a Dispatch project export',
    short: 'Dispatch JSON exports (.json)',
  },
  {
    value: 'csv',
    label: 'CSV (map columns)',
    accept: '.csv,text/csv',
    hint: 'Any CSV with a header row; you map its columns before importing',
    short: 'CSV files (.csv)',
  },
  {
    value: 'asana',
    label: 'Asana CSV export',
    accept: '.csv,text/csv',
    hint: 'The CSV downloaded from Asana project export',
    short: 'Asana CSV exports (.csv)',
  },
  {
    value: 'monday',
    label: 'Monday CSV or Excel export',
    accept: '.csv,.xlsx,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    hint: 'A Monday board export as CSV or XLSX',
    short: 'Monday CSV/XLSX exports (.csv, .xlsx)',
  },
  {
    value: 'trello',
    label: 'Trello JSON export',
    accept: '.json,application/json',
    hint: 'The board JSON downloaded from Trello',
    short: 'Trello JSON exports (.json)',
  },
  {
    value: 'jira',
    label: 'Jira CSV export',
    accept: '.csv,text/csv',
    hint: 'The CSV from Jira issue search export',
    short: 'Jira CSV exports (.csv)',
  },
];

/** Mapping targets offered in the UI (the API supports a few more). */
const MAPPING_FIELDS: ReadonlyArray<{
  target: string;
  label: string;
  aliases: readonly string[];
  required?: boolean;
}> = [
  {
    target: 'title',
    label: 'Title',
    aliases: ['title', 'name', 'task', 'task name', 'summary', 'card', 'subject', 'item'],
    required: true,
  },
  {
    target: 'description',
    label: 'Description',
    aliases: ['description', 'notes', 'note', 'details', 'body', 'content'],
  },
  {
    target: 'status',
    label: 'Status',
    aliases: ['status', 'state', 'stage', 'column', 'list'],
  },
  { target: 'priority', label: 'Priority', aliases: ['priority', 'importance'] },
  {
    target: 'assignee',
    label: 'Assignee',
    aliases: ['assignee', 'owner', 'assigned to', 'assigned', 'person', 'members'],
  },
  { target: 'assignee_email', label: 'Assignee email', aliases: ['assignee email', 'email'] },
  { target: 'creator', label: 'Creator / reporter', aliases: ['creator', 'reporter', 'author'] },
  { target: 'due_date', label: 'Due date', aliases: ['due', 'due date', 'deadline', 'date'] },
  { target: 'start_date', label: 'Start date', aliases: ['start', 'start date'] },
  {
    target: 'estimate',
    label: 'Estimate',
    aliases: ['estimate', 'points', 'story points', 'effort', 'time estimate'],
  },
  { target: 'tags', label: 'Tags / labels', aliases: ['tags', 'labels', 'label'] },
  {
    target: 'parent_key',
    label: 'Parent key',
    aliases: ['parent', 'parent key', 'parent task', 'parent task id', 'epic'],
  },
  { target: 'task_key', label: 'Task key', aliases: ['key', 'task id', 'issue key', 'id'] },
  {
    target: 'section',
    label: 'Section / board',
    aliases: ['section', 'section/column', 'group', 'sprint'],
  },
  { target: 'comment', label: 'Comment', aliases: ['comment', 'comments', 'updates'] },
];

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

function normaliseHeader(header: string): string {
  return header.trim().toLowerCase().replace(/_/g, ' ').replace(/\s+/g, ' ');
}

/**
 * Read the first row of a CSV text as headers, honouring quoted fields and
 * auto-detecting the delimiter (comma, semicolon or tab).
 */
export function parseCsvHeader(text: string): string[] {
  const firstLine = text.split(/\r?\n/, 1)[0] ?? '';
  const counts: Record<string, number> = {
    ',': (firstLine.match(/,/g) ?? []).length,
    ';': (firstLine.match(/;/g) ?? []).length,
    '\t': (firstLine.match(/\t/g) ?? []).length,
  };
  const delimiter = Object.entries(counts).sort((a, b) => b[1] - a[1])[0]?.[0] ?? ',';
  const fields: string[] = [];
  let current = '';
  let quoted = false;
  for (let index = 0; index < firstLine.length; index += 1) {
    const character = firstLine[index];
    if (quoted) {
      if (character === '"') {
        if (firstLine[index + 1] === '"') {
          current += '"';
          index += 1;
        } else {
          quoted = false;
        }
      } else {
        current += character;
      }
    } else if (character === '"') {
      quoted = true;
    } else if (character === delimiter) {
      fields.push(current.trim());
      current = '';
    } else {
      current += character;
    }
  }
  fields.push(current.trim());
  return fields.filter((header) => header !== '');
}

/** Best-effort default mapping from an alias table (first unused match wins). */
export function autoMapping(headers: readonly string[]): Record<string, string> {
  const byNormalised = new Map(headers.map((header) => [normaliseHeader(header), header]));
  const used = new Set<string>();
  const mapping: Record<string, string> = {};
  for (const field of MAPPING_FIELDS) {
    for (const alias of field.aliases) {
      const header = byNormalised.get(normaliseHeader(alias));
      if (header === undefined || used.has(header)) continue;
      mapping[field.target] = header;
      used.add(header);
      break;
    }
  }
  return mapping;
}

/** The dialog's mapping, without unmapped targets. */
export function columnMapPayload(mapping: Record<string, string>): Record<string, string> {
  return Object.fromEntries(Object.entries(mapping).filter(([, header]) => header.trim() !== ''));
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
        <li key={`${issue.code}:${issue.row ?? ''}:${issue.message}`}>
          {issue.row != null ? <span className="font-medium">Row {issue.row}: </span> : null}
          {issue.message}
        </li>
      ))}
    </ul>
  );
}

function PreviewPanel({
  preview,
  mappingSummary,
}: {
  preview: ProjectImportRead;
  mappingSummary: string | null;
}) {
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
      {mappingSummary !== null ? (
        <p className="text-xs text-muted-foreground">{mappingSummary}</p>
      ) : null}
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
  const [source, setSource] = useState<ImportSource>('dispatch');
  const [file, setFile] = useState<File | null>(null);
  const [headers, setHeaders] = useState<string[]>([]);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [projectName, setProjectName] = useState('');
  const [userMapText, setUserMapText] = useState('');
  const [userMapError, setUserMapError] = useState<string | null>(null);
  const [preview, setPreview] = useState<ProjectImportRead | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [serverError, setServerError] = useState<ImportError | null>(null);
  // Any input change invalidates in-flight requests: a late preview or import
  // response for old inputs must not overwrite the panel for the new ones.
  const requestSeq = useRef(0);
  const readSeq = useRef(0);

  const selectedWorkspace = importableWorkspaces.some(
    (workspace) => String(workspace.id) === workspaceChoice,
  )
    ? workspaceChoice
    : String(importableWorkspaces[0]?.id ?? '');
  const pending = importMutation.isPending;
  const previewing = pending && importMutation.variables?.dryRun === true;
  const importing = pending && importMutation.variables?.dryRun === false;
  const hasInputs = file !== null && selectedWorkspace !== '';
  const isCsv = source !== 'dispatch' && source !== 'trello';
  const mappingPayload = useMemo(() => columnMapPayload(mapping), [mapping]);
  const mappingKey = JSON.stringify(mappingPayload);
  // XLSX headers are only readable server-side, so an empty header list
  // (XLSX, or a CSV still being read) lets the server auto-map.
  const mappingReady =
    !isCsv || headers.length === 0 || mappingPayload.title !== undefined;
  const canPreview = hasInputs && mappingReady && !pending;
  const canImport =
    hasInputs &&
    mappingReady &&
    !pending &&
    (preview === null || (preview.valid && preview.errors.length === 0));
  const sourceOption =
    SOURCE_OPTIONS.find((option) => option.value === source) ?? SOURCE_OPTIONS[0];

  // Reset a preview that no longer belongs to the current inputs, including
  // when a workspaces refetch drops the selected workspace (the select then
  // falls back to another one while the old preview would still be shown).
  const previewInputs = useMemo(
    () => [selectedWorkspace, file, userMapText, source, projectName, mappingKey] as const,
    [selectedWorkspace, file, userMapText, source, projectName, mappingKey],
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

  const resetFile = () => {
    readSeq.current += 1;
    setFile(null);
    setHeaders([]);
    setMapping({});
    setFileError(null);
    setPreview(null);
    setServerError(null);
  };

  const changeSource = (value: string) => {
    const next = value as ImportSource;
    if (next === source) return;
    setSource(next);
    resetFile();
  };

  const handleFiles = (files: File[]) => {
    const chosen = files[0] ?? null;
    readSeq.current += 1;
    const sequence = readSeq.current;
    setFile(chosen);
    setFileError(null);
    setPreview(null);
    setServerError(null);
    setHeaders([]);
    setMapping({});
    if (chosen === null || nextSourceNeedsHeaders(source) === false) return;
    if (chosen.name.toLowerCase().endsWith('.xlsx')) return;
    void chosen.text().then((text) => {
      if (sequence !== readSeq.current) return;
      const parsed = parseCsvHeader(text);
      setHeaders(parsed);
      setMapping(autoMapping(parsed));
    });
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
        source,
        ...(isCsv && Object.keys(mappingPayload).length > 0 ? { columnMap: mappingPayload } : {}),
        ...(source !== 'dispatch' && projectName.trim() !== ''
          ? { projectName: projectName.trim() }
          : {}),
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
        source,
        ...(isCsv && Object.keys(mappingPayload).length > 0 ? { columnMap: mappingPayload } : {}),
        ...(source !== 'dispatch' && projectName.trim() !== ''
          ? { projectName: projectName.trim() }
          : {}),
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

  const mappingSummary =
    preview === null
      ? null
      : preview.source !== 'dispatch'
        ? `Source: ${preview.source}${
            preview.mapping === undefined
              ? ''
              : ` · ${Object.keys(preview.mapping).length} column(s) mapped`
          }`
        : null;

  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) onClose();
      }}
      title="Import project"
      description="Create a new project from a Dispatch export or another task manager's CSV/JSON."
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
            <SelectField
              id="import-project-source"
              label="Source"
              value={source}
              onChange={changeSource}
              options={SOURCE_OPTIONS.map((option) => ({
                value: option.value,
                label: option.label,
              }))}
              disabled={pending}
            />
            {source !== 'dispatch' ? (
              <FormField
                id="import-project-name"
                label="Project name (optional)"
                value={projectName}
                onChange={(value) => {
                  setProjectName(value);
                  setPreview(null);
                }}
                placeholder="Defaults to the uploaded file name"
                hint="Imported tasks land in a new project with this name."
                disabled={pending}
              />
            ) : null}
            <FileDropZone
              accept={sourceOption.accept}
              maxSizeBytes={MAX_IMPORT_BYTES}
              title={`Drop the ${sourceOption.label.toLowerCase()} here or click to browse`}
              hint={
                file === null
                  ? `${sourceOption.hint}, up to ${MAX_IMPORT_MIB} MiB`
                  : `Selected: ${file.name}`
              }
              error={fileError ?? undefined}
              onReject={(_rejected, reason) => {
                resetFile();
                setFileError(
                  reason === 'size'
                    ? `The import file exceeds the ${MAX_IMPORT_MIB} MiB limit.`
                    : `Only ${sourceOption.short} are supported for this source.`,
                );
              }}
              onFiles={handleFiles}
              disabled={pending}
            />
            {isCsv && headers.length > 0 ? (
              <fieldset className="space-y-2">
                <legend className="text-sm font-medium">Map columns</legend>
                <p className="text-xs text-muted-foreground">
                  Title is required. Unmapped columns are ignored unless they look like custom
                  fields.
                </p>
                <div className="grid gap-2 sm:grid-cols-2">
                  {MAPPING_FIELDS.map((field) => (
                    <SelectField
                      key={field.target}
                      id={`import-map-${field.target}`}
                      label={field.required ? `${field.label} (required)` : field.label}
                      value={mapping[field.target] ?? ''}
                      onChange={(value) => {
                        setMapping((current) => ({ ...current, [field.target]: value }));
                        setPreview(null);
                      }}
                      options={[
                        { value: '', label: 'Not mapped' },
                        ...headers.map((header) => ({ value: header, label: header })),
                      ]}
                      disabled={pending}
                    />
                  ))}
                </div>
              </fieldset>
            ) : null}
            {isCsv && headers.length > 0 && mappingPayload.title === undefined ? (
              <Alert variant="warning" role="status">
                Map a column to Title before previewing.
              </Alert>
            ) : null}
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
            {preview !== null ? (
              <PreviewPanel preview={preview} mappingSummary={mappingSummary} />
            ) : null}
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

function nextSourceNeedsHeaders(value: ImportSource): boolean {
  return value !== 'dispatch' && value !== 'trello';
}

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
