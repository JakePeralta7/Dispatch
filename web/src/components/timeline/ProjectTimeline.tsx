import {
  Badge,
  Button,
  Dialog,
  EmptyState,
  ErrorState,
  Input,
  SelectField,
  Skeleton,
  Tabs,
} from '@ui';
import { ChevronLeft, ChevronRight, Diamond, Lock, Pencil } from 'lucide-react';
import {
  type FormEvent,
  type PointerEvent as ReactPointerEvent,
  type UIEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { errorMessage } from '../../api/errors';
import type { ProjectCustomFieldRead, TaskRead } from '../../api/types';
import { groupByOptions } from '../../features/saved-views';
import { localTodayISO } from '../../features/shared/dates';
import {
  axisTicks,
  computeTimelineRange,
  criticalPath,
  daysBetween,
  daysDelta,
  dependencyEdges,
  oneDateOnlyTasks,
  PX_PER_DAY,
  parseTimelineZoom,
  shiftTaskDates,
  shiftTimelineAnchor,
  type TaskDatePatch,
  TIMELINE_ZOOM_LABELS,
  TIMELINE_ZOOMS,
  type TimelineDragMode,
  type TimelineZoom,
  taskBar,
  taskBarLabel,
  timelinePeriodLabel,
  timelineRows,
  undatedTasks,
} from '../../features/timeline';

/**
 * Project timeline/Gantt (EAB-95).
 *
 * Bars are positioned from start/due dates on a zoomable day/week/month axis
 * (day, week and month scale). Dragging a bar moves both dates, dragging an
 * edge resizes one, and milestones move their due date; every write is the
 * ordinary version-checked task PATCH, so a concurrent edit answers 409 and
 * the optimistic preview rolls back to the server's values. `blocked_by`
 * relations render as dependency arrows (EAB-94), milestones as diamond
 * markers, and an optional critical-path highlight marks the longest chain.
 *
 * Below `md` the chart is replaced by a read-only list; every bar also has a
 * keyboard path (Enter opens a date dialog) and a screen-reader label. Rows are
 * windowed vertically so a large project renders only the visible lanes.
 */
export interface ProjectTimelineProps {
  tasks: readonly TaskRead[];
  loading: boolean;
  error?: unknown;
  onRetry?: () => void;
  /** Enabled project fields, in display order (custom-field grouping). */
  fields?: readonly ProjectCustomFieldRead[];
  /** Grouping key (status/assignee/priority/due_date/field:<id>) or null. */
  groupBy?: string | null;
  onGroupByChange?: (groupBy: string | null) => void;
  zoom: TimelineZoom;
  /** Any ISO date inside the displayed period. */
  anchor: string;
  onZoomChange: (zoom: TimelineZoom) => void;
  onAnchorChange: (anchor: string) => void;
  onOpenTask: (task: TaskRead) => void;
  canEdit: boolean;
  readOnlyReason?: string;
  /**
   * Persist a date change. Resolves when the server accepted it; rejects on a
   * version conflict or any other error (the page surfaces the message and
   * refreshes the task versions).
   */
  onReschedule: (task: TaskRead, patch: TaskDatePatch) => Promise<void>;
  rescheduleError?: string | null;
  onDismissRescheduleError?: () => void;
}

const LABEL_WIDTH = 224; // w-56
const ROW_HEIGHT = 40;
const GROUP_HEIGHT = 30;
const AXIS_HEIGHT = 32;
const OVERSCAN = 400;
const FALLBACK_VIEWPORT = 480;

const STATUS_BAR_CLASS: Record<string, string> = {
  todo: 'bg-accent-500',
  in_progress: 'bg-warning-500',
  done: 'bg-success-500',
};

interface PreviewEntry {
  patch: TaskDatePatch;
  /** Server values when the preview started; a differing task row is discarded. */
  base: { start: string | null; due: string | null };
}

interface LaidOutRow {
  row: ReturnType<typeof timelineRows>[number];
  top: number;
  height: number;
}

interface DragSession {
  taskId: number;
  mode: TimelineDragMode;
  startX: number;
  zoom: TimelineZoom;
}

export function ProjectTimeline({
  tasks,
  loading,
  error,
  onRetry,
  fields = [],
  groupBy = null,
  onGroupByChange,
  zoom,
  anchor,
  onZoomChange,
  onAnchorChange,
  onOpenTask,
  canEdit,
  readOnlyReason,
  onReschedule,
  rescheduleError = null,
  onDismissRescheduleError,
}: ProjectTimelineProps) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const [scroll, setScroll] = useState({
    top: 0,
    left: 0,
    height: FALLBACK_VIEWPORT,
    width: 800,
  });
  const [previews, setPreviews] = useState<Record<number, PreviewEntry>>({});
  const [criticalEnabled, setCriticalEnabled] = useState(false);
  const [editTaskId, setEditTaskId] = useState<number | null>(null);
  const [editStart, setEditStart] = useState('');
  const [editDue, setEditDue] = useState('');
  const [editError, setEditError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const dragRef = useRef<DragSession | null>(null);
  const suppressClickRef = useRef(false);
  const editVersionRef = useRef<number | null>(null);

  const pxPerDay = PX_PER_DAY[zoom];
  const range = useMemo(() => computeTimelineRange(tasks, zoom, anchor), [tasks, zoom, anchor]);
  // Undated tasks get their own section instead of an empty chart lane.
  const placeableTasks = useMemo(
    () => tasks.filter((task) => task.start_date !== null || task.due_date !== null),
    [tasks],
  );
  const rows = useMemo(
    () => timelineRows(placeableTasks, groupBy, fields),
    [placeableTasks, groupBy, fields],
  );
  const laidOutRows = useMemo(() => {
    let top = 0;
    return rows.map((row) => {
      const height = row.kind === 'group' ? GROUP_HEIGHT : ROW_HEIGHT;
      const entry: LaidOutRow = { row, top, height };
      top += height;
      return entry;
    });
  }, [rows]);
  const totalHeight =
    laidOutRows.length === 0
      ? 0
      : (laidOutRows[laidOutRows.length - 1]?.top ?? 0) +
        (laidOutRows[laidOutRows.length - 1]?.height ?? 0);

  // Optimistic date previews (drag/resize/dialog). An entry disappears as soon
  // as the refetched task reports values different from the ones it started
  // from, so it can never mask a later edit or a realtime update.
  useEffect(() => {
    setPreviews((previous) => {
      let changed = false;
      const next = { ...previous };
      for (const [rawId, entry] of Object.entries(previous)) {
        const task = tasks.find((candidate) => candidate.id === Number(rawId));
        if (
          task !== undefined &&
          (task.start_date !== entry.base.start || task.due_date !== entry.base.due)
        ) {
          delete next[Number(rawId)];
          changed = true;
        }
      }
      return changed ? next : previous;
    });
  }, [tasks]);

  const displayTasks = useMemo(
    () =>
      tasks.map((task) => {
        const preview = previews[task.id];
        return preview === undefined ? task : { ...task, ...preview.patch };
      }),
    [previews, tasks],
  );
  const barByTaskId = useMemo(() => {
    const bars = new Map<number, NonNullable<ReturnType<typeof taskBar>>>();
    for (const task of displayTasks) {
      const bar = taskBar(task, range.start, zoom);
      if (bar !== null) bars.set(task.id, bar);
    }
    return bars;
  }, [displayTasks, range.start, zoom]);
  const rowByTaskId = useMemo(() => {
    const entries = new Map<number, LaidOutRow>();
    for (const entry of laidOutRows) {
      if (entry.row.kind === 'task') entries.set(entry.row.task.id, entry);
    }
    return entries;
  }, [laidOutRows]);
  const edges = useMemo(() => dependencyEdges(tasks), [tasks]);
  const critical = useMemo(
    () =>
      criticalEnabled
        ? criticalPath(tasks, edges)
        : { taskIds: new Set<number>(), edgeKeys: new Set<string>() },
    [criticalEnabled, edges, tasks],
  );
  const undated = useMemo(() => undatedTasks(tasks), [tasks]);
  const oneDate = useMemo(() => oneDateOnlyTasks(tasks), [tasks]);
  const ticks = useMemo(
    () => axisTicks(zoom, range.start, range.end, pxPerDay),
    [zoom, range.start, range.end, pxPerDay],
  );
  // Horizontal windowing: a decade-wide range at day zoom would otherwise
  // render thousands of tick labels and gridlines off screen.
  const visibleTicks = useMemo(
    () =>
      ticks.filter(
        (tick) =>
          tick.x >= scroll.left - OVERSCAN && tick.x <= scroll.left + scroll.width + OVERSCAN,
      ),
    [ticks, scroll.left, scroll.width],
  );
  const today = localTodayISO();
  const todayX = daysBetween(range.start, today) * pxPerDay;
  const todayVisible = today >= range.start && today <= range.end;

  // Keep the anchor in view on a zoom/anchor change without yanking the view
  // when data refetches (a drag must never move the chart under the pointer).
  const lastScrollTarget = useRef<string | null>(null);
  // chartReady makes the effect rerun when the chart first mounts (the ref is
  // null during loading); the key is only marked handled once scrolling ran.
  const chartReady = !loading && error == null && tasks.length > 0;
  useEffect(() => {
    const key = `${zoom}:${anchor}`;
    if (lastScrollTarget.current === key) return;
    const element = scrollRef.current;
    // chartReady is read here so the effect reruns when the chart first
    // mounts (the ref is null during loading) instead of marking the key
    // handled without ever scrolling.
    if (element === null || !chartReady) return;
    lastScrollTarget.current = key;
    element.scrollLeft = Math.max(0, daysBetween(range.start, anchor) * pxPerDay - 80);
  }, [anchor, zoom, range.start, pxPerDay, chartReady]);

  const handleScroll = (event: UIEvent<HTMLDivElement>) => {
    const element = event.currentTarget;
    setScroll({
      top: element.scrollTop,
      left: element.scrollLeft,
      height: element.clientHeight || FALLBACK_VIEWPORT,
      width: element.clientWidth || 800,
    });
  };

  const windowTop = Math.max(0, scroll.top - AXIS_HEIGHT) - OVERSCAN;
  const windowBottom = Math.max(0, scroll.top - AXIS_HEIGHT) + scroll.height + OVERSCAN;
  const visibleRows = laidOutRows.filter(
    (entry) => entry.top + entry.height >= windowTop && entry.top <= windowBottom,
  );

  const taskById = useMemo(() => new Map(tasks.map((task) => [task.id, task])), [tasks]);
  const editTask = editTaskId === null ? undefined : taskById.get(editTaskId);

  const commit = useCallback(
    async (
      task: TaskRead,
      patch: TaskDatePatch,
    ): Promise<{ ok: true } | { ok: false; error: unknown }> => {
      setPreviews((previous) => ({
        ...previous,
        [task.id]: {
          patch,
          base: { start: task.start_date, due: task.due_date },
        },
      }));
      try {
        await onReschedule(task, patch);
        return { ok: true };
      } catch (error) {
        // Optimistic rollback: the server refused, so show its values again.
        setPreviews((previous) => {
          const next = { ...previous };
          delete next[task.id];
          return next;
        });
        return { ok: false, error };
      }
    },
    [onReschedule],
  );

  /** A cancelled gesture (browser pan/zoom steal) never persists its preview. */
  const cancelDrag = useCallback(() => {
    const session = dragRef.current;
    if (session === null) return;
    dragRef.current = null;
    suppressClickRef.current = true;
    window.setTimeout(() => {
      suppressClickRef.current = false;
    }, 0);
    setPreviews((previous) => {
      const next = { ...previous };
      delete next[session.taskId];
      return next;
    });
  }, []);

  // A drag session lives in refs; window listeners take over after the
  // pointerdown so the gesture keeps working when the pointer leaves the bar
  // (no pointer capture needed, and jsdom tests can drive it too).
  const taskByIdRef = useRef(taskById);
  useEffect(() => {
    taskByIdRef.current = taskById;
  }, [taskById]);

  const beginDrag = (
    event: ReactPointerEvent<HTMLElement>,
    task: TaskRead,
    mode: TimelineDragMode,
  ) => {
    if (!canEdit || event.button !== 0) return;
    event.stopPropagation();
    event.preventDefault();
    dragRef.current = { taskId: task.id, mode, startX: event.clientX, zoom };
  };

  const updateDrag = useCallback((clientX: number) => {
    const session = dragRef.current;
    if (session === null) return;
    const task = taskByIdRef.current.get(session.taskId);
    if (task === undefined) return;
    const delta = daysDelta(clientX - session.startX, session.zoom);
    const patch = shiftTaskDates(task, delta, session.mode);
    setPreviews((previous) => {
      const next = { ...previous };
      if (patch === null) delete next[task.id];
      else next[task.id] = { patch, base: { start: task.start_date, due: task.due_date } };
      return next;
    });
  }, []);

  const endDrag = useCallback(
    (clientX: number) => {
      const session = dragRef.current;
      if (session === null) return;
      dragRef.current = null;
      const task = taskByIdRef.current.get(session.taskId);
      if (task === undefined) return;
      const delta = daysDelta(clientX - session.startX, session.zoom);
      if (delta !== 0) {
        // Suppress only the click that follows this gesture, not the next one.
        suppressClickRef.current = true;
        window.setTimeout(() => {
          suppressClickRef.current = false;
        }, 0);
      }
      const patch = shiftTaskDates(task, delta, session.mode);
      if (patch === null) {
        setPreviews((previous) => {
          const next = { ...previous };
          delete next[task.id];
          return next;
        });
        return;
      }
      void commit(task, patch);
    },
    [commit],
  );

  useEffect(() => {
    const move = (event: PointerEvent) => updateDrag(event.clientX);
    const up = (event: PointerEvent) => endDrag(event.clientX);
    // pointercancel means the browser took the gesture (scroll, pinch, OS
    // gesture): roll the preview back instead of committing the last delta.
    const cancel = () => cancelDrag();
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
    window.addEventListener('pointercancel', cancel);
    return () => {
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
      window.removeEventListener('pointercancel', cancel);
    };
  }, [updateDrag, endDrag, cancelDrag]);

  const openEditor = (task: TaskRead) => {
    if (!canEdit) return;
    onDismissRescheduleError?.();
    editVersionRef.current = task.version;
    setEditTaskId(task.id);
    setEditStart(task.start_date ?? '');
    setEditDue(task.due_date ?? '');
    setEditError(null);
  };

  /** Pointer/keyboard activation: edit when allowed, otherwise open the task. */
  const activateBar = (task: TaskRead) => {
    if (suppressClickRef.current) return;
    if (!canEdit) {
      onOpenTask(task);
      return;
    }
    openEditor(task);
  };

  // A realtime/409 refetch can replace the task under an open dialog. Resync
  // the form to the new server values (and version) instead of submitting the
  // stale inputs against the fresh version, which would silently revert the
  // concurrent edit.
  useEffect(() => {
    if (editTask === undefined) {
      editVersionRef.current = null;
      return;
    }
    if (editVersionRef.current === editTask.version) return;
    editVersionRef.current = editTask.version;
    setEditStart(editTask.start_date ?? '');
    setEditDue(editTask.due_date ?? '');
  }, [editTask]);

  const closeEditor = () => {
    setEditTaskId(null);
    setEditError(null);
  };

  const submitEditor = async (event: FormEvent) => {
    event.preventDefault();
    if (editTask === undefined) return;
    if (editTask.is_milestone && editDue === '') {
      setEditError('A milestone needs a due date.');
      return;
    }
    if (editStart !== '' && editDue !== '' && editStart > editDue) {
      setEditError('The start date cannot be after the due date.');
      return;
    }
    const patch: TaskDatePatch = {};
    if (editStart !== (editTask.start_date ?? '')) {
      patch.start_date = editStart === '' ? null : editStart;
    }
    if (editDue !== (editTask.due_date ?? '')) {
      patch.due_date = editDue === '' ? null : editDue;
    }
    if (Object.keys(patch).length === 0) {
      closeEditor();
      return;
    }
    setSaving(true);
    const result = await commit(editTask, patch);
    setSaving(false);
    if (result.ok) {
      closeEditor();
    } else {
      // The page banner is behind the modal scrim, so the dialog owns the
      // visible conflict message on this path.
      setEditError(errorMessage(result.error, 'Could not save the dates.'));
    }
  };

  const renderBar = (task: TaskRead) => {
    const bar = barByTaskId.get(task.id);
    if (bar === undefined) return null;
    const label = taskBarLabel(task);
    const criticalTask = critical.taskIds.has(task.id);
    const interactionHint = canEdit ? ' (drag to move, Enter to edit)' : '';
    // touch-pan-y keeps vertical page/chart scrolling while horizontal gestures
    // on a bar become drags instead of browser panning (which would cancel).
    const common =
      'absolute top-1/2 z-base -translate-y-1/2 touch-pan-y focus-ring ' +
      (criticalTask ? 'ring-2 ring-danger-600 ' : '');
    if (bar.kind === 'milestone') {
      return (
        <button
          key={`milestone-${task.id}`}
          type="button"
          data-testid={`timeline-milestone-${task.id}`}
          aria-label={label}
          title={`${label}${interactionHint}`}
          onPointerDown={(event) => beginDrag(event, task, 'move')}
          onClick={() => activateBar(task)}
          className={`${common} -translate-x-1/2 rounded-full`}
          style={{ left: bar.left }}
        >
          <span className="flex h-5 w-5 rotate-45 items-center justify-center rounded-sm bg-warning-500 text-warning-900">
            <Diamond size={10} className="-rotate-45" aria-hidden="true" />
          </span>
        </button>
      );
    }
    const width = Math.max(bar.width, 8);
    // Handles paint above the body, so a bar narrower than both handles plus a
    // click target would be entirely unclickable (one day is 12px at week and
    // 4px at month zoom). Short bars keep the whole button as the dialog
    // target; the dialog is also the keyboard resize path at every width.
    const showResizeHandles = canEdit && width >= 32;
    const statusClass = STATUS_BAR_CLASS[task.status.category] ?? 'bg-accent-500';
    const overdue =
      task.due_date !== null && task.due_date < today && task.status.category !== 'done';
    return (
      <div
        key={`bar-${task.id}`}
        data-testid={`timeline-bar-${task.id}`}
        className={`${common} flex h-5 items-center rounded ${statusClass} ${
          overdue ? 'ring-1 ring-danger-600 ' : ''
        }${task.is_blocked ? 'border border-dashed border-warning-600 ' : ''}`}
        style={{ left: bar.left, width }}
      >
        {showResizeHandles ? (
          <span
            role="presentation"
            data-testid={`timeline-resize-start-${task.id}`}
            onPointerDown={(event) => beginDrag(event, task, 'start')}
            className="absolute inset-y-0 left-0 w-2 cursor-ew-resize rounded-l bg-fg/10 hover:bg-fg/20"
          />
        ) : null}
        <button
          type="button"
          data-testid={`timeline-task-${task.id}`}
          aria-label={label}
          title={`${label}${interactionHint}`}
          onPointerDown={(event) => beginDrag(event, task, 'move')}
          onClick={() => activateBar(task)}
          className="h-full min-w-0 flex-1 truncate px-2 text-start text-caption font-medium focus-ring"
        />

        {showResizeHandles ? (
          <span
            role="presentation"
            data-testid={`timeline-resize-end-${task.id}`}
            onPointerDown={(event) => beginDrag(event, task, 'end')}
            className="absolute inset-y-0 right-0 w-2 cursor-ew-resize rounded-r bg-fg/10 hover:bg-fg/20"
          />
        ) : null}
      </div>
    );
  };

  const renderRow = (entry: LaidOutRow) => {
    const { row, top, height } = entry;
    if (row.kind === 'group') {
      return (
        <div
          key={`group-${row.key}`}
          data-testid={`timeline-group-${row.key}`}
          className="absolute left-0 right-0 flex items-center border-b border-border bg-bg-muted/60"
          style={{ top, height }}
        >
          <div className="sticky left-0 z-sticky flex w-56 shrink-0 items-center gap-2 border-r border-border bg-bg-muted px-2 text-caption font-semibold text-fg">
            <span className="truncate">{row.label}</span>
            <Badge variant="neutral">{row.count}</Badge>
          </div>
        </div>
      );
    }
    const task = row.task;
    return (
      <div
        key={`task-${task.id}`}
        data-testid={`timeline-row-${task.id}`}
        className="absolute left-0 right-0 flex items-center border-b border-border/60"
        style={{ top, height }}
      >
        <div className="sticky left-0 z-sticky flex h-full w-56 shrink-0 items-center gap-1 border-r border-border bg-bg-surface px-2">
          <button
            type="button"
            onClick={() => onOpenTask(task)}
            className="min-w-0 flex-1 truncate text-start text-caption text-fg hover:underline focus-ring"
            title={`${task.key} ${task.title}`}
          >
            <span className="font-medium">{task.key}</span> {task.title}
          </button>
          {task.is_milestone ? (
            <Diamond size={12} className="shrink-0 text-warning-600" aria-label="Milestone" />
          ) : null}
          {task.is_blocked ? (
            <Lock size={12} className="shrink-0 text-warning-600" aria-label="Blocked" />
          ) : null}
        </div>
        <div className="relative h-full flex-1" style={{ width: range.width }}>
          {renderBar(task)}
        </div>
      </div>
    );
  };

  // Loading/error/empty are rendered outside the desktop-only wrapper so the
  // narrow fallback never shows an empty list instead of a skeleton, a retry,
  // or the empty-state copy.
  const states = loading ? (
    <div data-testid="timeline-loading">
      <Skeleton lines={4} />
    </div>
  ) : error != null ? (
    <div data-testid="timeline-error">
      <ErrorState
        error={error}
        title="Unable to load the timeline"
        onRetry={onRetry === undefined ? undefined : () => onRetry()}
      />
    </div>
  ) : tasks.length === 0 ? (
    <div data-testid="timeline-empty">
      <EmptyState
        title="No tasks to place on the timeline"
        description="Tasks appear from their start and due dates; create a task or set its dates to see it here."
      />
    </div>
  ) : null;

  const chartBody = (
    <div
      ref={scrollRef}
      onScroll={handleScroll}
      data-testid="timeline-scroll"
      className="max-h-128 overflow-auto rounded-md border border-border bg-bg-surface"
    >
      <div style={{ width: LABEL_WIDTH + range.width }}>
        <div
          className="sticky top-0 z-dropdown flex border-b border-border bg-bg-surface"
          style={{ height: AXIS_HEIGHT }}
          aria-hidden="true"
        >
          <div className="sticky left-0 z-sticky flex w-56 shrink-0 items-center border-r border-border bg-bg-surface px-2 text-caption font-semibold text-fg-muted">
            Task
          </div>
          <div className="relative" style={{ width: range.width }}>
            {visibleTicks.map((tick) => (
              <div
                key={tick.date}
                data-testid="timeline-tick"
                className={`absolute top-0 h-full border-l pl-1 text-caption ${
                  tick.major
                    ? 'border-border font-semibold text-fg'
                    : 'border-border/40 text-fg-muted'
                }`}
                style={{ left: tick.x }}
              >
                <span className="whitespace-nowrap">{tick.label}</span>
              </div>
            ))}
          </div>
        </div>
        <div className="relative" style={{ height: totalHeight }}>
          <div
            className="pointer-events-none absolute inset-y-0 z-base"
            style={{ left: LABEL_WIDTH, width: range.width }}
            aria-hidden="true"
          >
            {visibleTicks.map((tick) => (
              <div
                key={`line-${tick.date}`}
                data-testid="timeline-gridline"
                className={`absolute inset-y-0 border-l ${
                  tick.major ? 'border-border' : 'border-border/30'
                }`}
                style={{ left: tick.x }}
              />
            ))}
            {todayVisible ? (
              <div
                data-testid="timeline-today"
                className="absolute inset-y-0 border-l-2 border-danger-500"
                style={{ left: todayX }}
              />
            ) : null}
          </div>
          {visibleRows.map(renderRow)}
          <svg
            className="pointer-events-none absolute top-0 z-base"
            style={{ left: LABEL_WIDTH, width: range.width, height: totalHeight }}
            aria-hidden="true"
          >
            {edges.map((edge) => {
              const sourceRow = rowByTaskId.get(edge.blockerId);
              const targetRow = rowByTaskId.get(edge.blockedId);
              const sourceBar = barByTaskId.get(edge.blockerId);
              const targetBar = barByTaskId.get(edge.blockedId);
              if (
                sourceRow === undefined ||
                targetRow === undefined ||
                sourceBar === undefined ||
                targetBar === undefined
              ) {
                return null;
              }
              const x1 = sourceBar.left + sourceBar.width;
              const x2 = targetBar.left;
              const y1 = sourceRow.top + sourceRow.height / 2;
              const y2 = targetRow.top + targetRow.height / 2;
              const isCritical = critical.edgeKeys.has(edge.key);
              const control = Math.max(24, Math.abs(x2 - x1) / 2);
              return (
                <g
                  key={edge.key}
                  className={isCritical ? 'text-danger-600' : 'text-fg-muted'}
                  data-testid={`timeline-edge-${edge.key}`}
                >
                  <path
                    d={`M ${x1} ${y1} C ${x1 + control} ${y1}, ${x2 - control} ${y2}, ${x2} ${y2}`}
                    fill="none"
                    stroke="currentColor"
                    strokeWidth={isCritical ? 2 : 1.5}
                  />
                  <path d={`M ${x2} ${y2} l -6 -4 l 0 8 z`} fill="currentColor" stroke="none" />
                </g>
              );
            })}
          </svg>
        </div>
      </div>
    </div>
  );

  const listFallback = (
    <div className="md:hidden" data-testid="timeline-list-fallback">
      <p className="mb-2 text-caption text-fg-muted">
        The timeline is read-only at this width. Use the list below, or open a task to change its
        dates.
      </p>
      <ul className="divide-y divide-border rounded-md border border-border">
        {tasks.map((task) => (
          <li key={task.id}>
            <button
              type="button"
              data-testid={`timeline-list-task-${task.id}`}
              onClick={() => onOpenTask(task)}
              className="flex w-full flex-col gap-0.5 px-3 py-2 text-start hover:bg-bg-muted focus-ring touch-target"
            >
              <span className="flex flex-wrap items-center gap-2 text-caption">
                <span className="font-medium text-fg">{task.key}</span>
                {task.is_milestone ? (
                  <Badge variant="info">
                    <Diamond size={12} aria-hidden="true" /> Milestone
                  </Badge>
                ) : null}
                {task.is_blocked ? (
                  <Badge variant="warning">
                    <Lock size={12} aria-hidden="true" /> Blocked
                  </Badge>
                ) : null}
                <span className="text-fg-muted">{task.status.name}</span>
              </span>
              <span className="truncate text-sm text-fg">{task.title}</span>
              <span className="text-caption text-fg-muted">
                {task.start_date !== null || task.due_date !== null
                  ? `${task.start_date ?? '?'} → ${task.due_date ?? '?'}`
                  : 'No dates'}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Button
            type="button"
            size="icon"
            variant="secondary"
            aria-label="Previous period"
            onClick={() => onAnchorChange(shiftTimelineAnchor(zoom, anchor, -1))}
          >
            <ChevronLeft size={16} aria-hidden="true" />
          </Button>
          <Button type="button" size="sm" variant="secondary" onClick={() => onAnchorChange(today)}>
            Today
          </Button>
          <Button
            type="button"
            size="icon"
            variant="secondary"
            aria-label="Next period"
            onClick={() => onAnchorChange(shiftTimelineAnchor(zoom, anchor, 1))}
          >
            <ChevronRight size={16} aria-hidden="true" />
          </Button>
          <h3 aria-live="polite" className="text-base font-semibold text-fg">
            {timelinePeriodLabel(range.start, range.end)}
          </h3>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <Tabs
            tabs={TIMELINE_ZOOMS.map((value) => ({
              id: value,
              label: TIMELINE_ZOOM_LABELS[value],
            }))}
            activeTab={zoom}
            onChange={(id) => onZoomChange(parseTimelineZoom(id))}
            variant="segmented"
            label="Timeline zoom"
          />
          {onGroupByChange !== undefined ? (
            <div className="w-48">
              <SelectField
                id="timeline-group-by"
                label="Group by"
                value={groupBy ?? ''}
                onChange={(next) => onGroupByChange(next === '' ? null : next)}
                options={[{ value: '', label: 'No grouping' }, ...groupByOptions(fields)]}
              />
            </div>
          ) : null}
          <Button
            type="button"
            size="sm"
            variant="secondary"
            aria-pressed={criticalEnabled}
            onClick={() => setCriticalEnabled((enabled) => !enabled)}
          >
            Critical path
          </Button>
        </div>
      </div>

      <p className="text-caption text-fg-muted">
        {canEdit
          ? 'Drag a bar to move it, drag its edges to resize, or focus a bar and press Enter to edit dates. Milestones move their due date.'
          : (readOnlyReason ?? 'You can view the timeline but not change task dates.')}
      </p>
      {oneDate.length > 0 ? (
        <p className="text-caption text-fg-muted">
          {oneDate.length} task{oneDate.length === 1 ? ' has' : 's have'} only one date; the bar is
          anchored on it. Add the other date in the task detail for a full span.
        </p>
      ) : null}
      {rescheduleError !== null ? (
        <p
          role="alert"
          className="rounded-md border border-danger-300 bg-danger-50 px-3 py-2 text-sm text-danger-800"
        >
          {rescheduleError}
        </p>
      ) : null}

      <div className="hidden md:block">{states ?? chartBody}</div>
      <div className="md:hidden" data-testid="timeline-mobile">
        {states ?? listFallback}
      </div>

      {undated.length > 0 ? (
        <section
          aria-label="Undated tasks"
          data-testid="timeline-undated"
          className="rounded-md border border-border bg-bg-surface p-3"
        >
          <h4 className="flex items-center gap-2 text-sm font-semibold text-fg">
            Undated tasks <Badge variant="neutral">{undated.length}</Badge>
          </h4>
          <p className="mt-1 text-caption text-fg-muted">
            These tasks have no start or due date, so they cannot be placed on the timeline.
          </p>
          <ul className="mt-2 space-y-1">
            {undated.map((task) => (
              <li key={task.id} className="flex flex-wrap items-center gap-2 text-sm">
                <button
                  type="button"
                  onClick={() => onOpenTask(task)}
                  className="min-w-0 truncate text-start text-fg hover:underline focus-ring"
                >
                  <span className="font-medium">{task.key}</span> {task.title}
                </button>
                {canEdit ? (
                  <Button
                    type="button"
                    size="xs"
                    variant="secondary"
                    data-testid={`timeline-add-dates-${task.id}`}
                    onClick={() => openEditor(task)}
                  >
                    <Pencil size={12} aria-hidden="true" />
                    Add dates
                  </Button>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <Dialog
        open={canEdit && editTask !== undefined}
        onOpenChange={(open) => {
          if (!open) closeEditor();
        }}
        title={editTask === undefined ? 'Edit dates' : `Edit dates for ${editTask.key}`}
        description="Saving sends the task version you loaded, so a concurrent edit is rejected with a conflict instead of being overwritten."
      >
        <form className="space-y-4" onSubmit={(event) => void submitEditor(event)} noValidate>
          <div className="space-y-1.5">
            <label htmlFor="timeline-start" className="block text-label font-medium text-fg-muted">
              Start date
            </label>
            <Input
              id="timeline-start"
              type="date"
              value={editStart}
              onChange={(event) => {
                setEditError(null);
                setEditStart(event.target.value);
              }}
            />
          </div>
          <div className="space-y-1.5">
            <label htmlFor="timeline-due" className="block text-label font-medium text-fg-muted">
              Due date{editTask?.is_milestone ? '' : ' (optional)'}
            </label>
            <Input
              id="timeline-due"
              type="date"
              value={editDue}
              onChange={(event) => {
                setEditError(null);
                setEditDue(event.target.value);
              }}
              required={editTask?.is_milestone === true}
            />
          </div>
          {editError !== null ? (
            <p role="alert" className="text-sm text-danger-700">
              {editError}
            </p>
          ) : null}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="secondary" onClick={closeEditor}>
              Cancel
            </Button>
            <Button type="submit" disabled={saving} data-testid="timeline-editor-save">
              {saving ? 'Saving…' : 'Save dates'}
            </Button>
          </div>
        </form>
      </Dialog>
    </div>
  );
}
