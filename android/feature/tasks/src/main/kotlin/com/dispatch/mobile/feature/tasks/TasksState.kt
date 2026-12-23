package com.dispatch.mobile.feature.tasks

import com.dispatch.mobile.server.model.Task
import com.dispatch.mobile.server.model.TaskDetail
import java.time.LocalDate
import java.util.Locale

/** Read-only projection of a task for the list; no description or comments. */
data class TaskSummary(
    val id: Long,
    val key: String,
    val title: String,
    val status: String,
    val statusCategory: String,
    val priority: String,
    val dueDate: String?,
    val version: Int,
    val assigneeName: String? = null,
)

/** Additive projection from the API model: only the fields the row shows. */
fun Task.toSummary(): TaskSummary = TaskSummary(
    id = id,
    key = key,
    title = title,
    status = status.name,
    statusCategory = status.category,
    priority = priority,
    dueDate = dueDate,
    version = version,
    assigneeName = assignee?.displayName,
)

enum class TaskSort { Default, Due, Priority }

/** Lower sorts first: urgent, high, medium, low, none. */
fun priorityRank(priority: String): Int = when (priority.lowercase(Locale.ROOT)) {
    "urgent" -> 0
    "high" -> 1
    "medium" -> 2
    "low" -> 3
    else -> 4
}

/** The ISO due date as a date, or null when absent or unparseable. */
fun TaskSummary.dueDateOrNull(): LocalDate? = dueDate?.let { raw ->
    runCatching { LocalDate.parse(raw.take(10)) }.getOrNull()
}

enum class RealtimeStatus { Disconnected, Connecting, Connected }

data class TaskListState(
    val phase: Phase = Phase.Loading,
    val tasks: List<TaskSummary> = emptyList(),
    val error: String? = null,
    /** A refresh is in flight; loaded rows stay visible. */
    val refreshing: Boolean = false,
    val realtime: RealtimeStatus = RealtimeStatus.Disconnected,
    /** True once the socket has reported anything, so the first frame is not "Offline". */
    val realtimeAttempted: Boolean = false,
    /** A realtime problem kept for diagnostics; the REST-backed list stays visible. */
    val realtimeError: String? = null,
    val projectName: String = "",
    val sort: TaskSort = TaskSort.Default,
    /** Status name filter, or null for All. */
    val filterStatus: String? = null,
) {
    sealed interface Phase {
        data object Loading : Phase
        data object Ready : Phase
        data object Failed : Phase
    }

    val isEmpty: Boolean get() = phase == Phase.Ready && tasks.isEmpty()

    /** Distinct statuses in server order, for the filter chips. */
    val statuses: List<String> get() = tasks.map { it.status }.distinct()

    /** Filtered + sorted rows; pure and unit-tested. */
    fun visibleTasks(): List<TaskSummary> {
        val filtered = tasks.filter { filterStatus == null || it.status == filterStatus }
        return when (sort) {
            TaskSort.Default -> filtered
            TaskSort.Due -> filtered.sortedWith(
                compareBy<TaskSummary> { it.dueDateOrNull() ?: LocalDate.MAX }
                    .thenBy { priorityRank(it.priority) }
                    .thenBy { it.key },
            )
            TaskSort.Priority -> filtered.sortedWith(
                compareBy<TaskSummary> { priorityRank(it.priority) }
                    .thenBy { it.dueDateOrNull() ?: LocalDate.MAX }
                    .thenBy { it.key },
            )
        }
    }
}

sealed interface TaskListAction {
    data object Refresh : TaskListAction
    data class TasksLoaded(val tasks: List<TaskSummary>) : TaskListAction
    data class LoadFailed(val message: String) : TaskListAction
    data class RealtimeChanged(val status: RealtimeStatus) : TaskListAction
    data class RealtimeError(val message: String) : TaskListAction
    data class SortChanged(val sort: TaskSort) : TaskListAction
    data class StatusFilterChanged(val status: String?) : TaskListAction
    data class ProjectNameKnown(val name: String) : TaskListAction
}

fun reduceTaskList(state: TaskListState, action: TaskListAction): TaskListState = when (action) {
    // A refresh never wipes rows that are already on screen, and it only shows
    // the pull indicator when there is content to keep.
    TaskListAction.Refresh -> state.copy(
        refreshing = state.tasks.isNotEmpty(),
        error = null,
        phase = if (state.tasks.isEmpty()) TaskListState.Phase.Loading else state.phase,
    )
    is TaskListAction.TasksLoaded -> state.copy(
        phase = TaskListState.Phase.Ready,
        tasks = action.tasks,
        error = null,
        refreshing = false,
        // A filter for a status the project no longer has falls back to All.
        filterStatus = state.filterStatus?.takeIf { filter -> action.tasks.any { it.status == filter } },
    )
    is TaskListAction.LoadFailed -> state.copy(
        phase = if (state.tasks.isEmpty()) TaskListState.Phase.Failed else TaskListState.Phase.Ready,
        error = action.message,
        refreshing = false,
    )
    is TaskListAction.RealtimeChanged -> state.copy(
        realtime = action.status,
        realtimeAttempted = true,
        realtimeError = if (action.status == RealtimeStatus.Connected) null else state.realtimeError,
    )
    is TaskListAction.RealtimeError -> state.copy(
        realtime = RealtimeStatus.Disconnected,
        realtimeAttempted = true,
        realtimeError = action.message,
    )
    is TaskListAction.SortChanged -> state.copy(sort = action.sort)
    is TaskListAction.StatusFilterChanged -> state.copy(filterStatus = action.status)
    is TaskListAction.ProjectNameKnown -> state.copy(projectName = action.name)
}

data class TagView(val name: String, val color: String?)

data class SubtaskView(val key: String, val title: String, val done: Boolean)

data class TaskDetailView(
    val id: Long,
    val key: String,
    val title: String,
    val description: String,
    val status: String,
    val statusCategory: String,
    val priority: String,
    val dueDate: String?,
    val projectId: Long,
    val version: Int,
    val tags: List<TagView>,
    val subtaskTotal: Int,
    val subtaskDone: Int,
    val subtasks: List<SubtaskView> = emptyList(),
    val assigneeName: String? = null,
)

/** Additive projection of the detail payload (assignee, tags, subtasks). */
fun TaskDetail.toDetailView(): TaskDetailView = TaskDetailView(
    id = id,
    key = key,
    title = title,
    description = descriptionText,
    status = status.name,
    statusCategory = status.category,
    priority = priority,
    dueDate = dueDate,
    projectId = projectId,
    version = version,
    tags = tags.map { TagView(it.name, it.color) },
    subtaskTotal = subtaskTotal,
    subtaskDone = subtaskDone,
    subtasks = subtasks.map { SubtaskView(it.key, it.title, it.status.category == "done") },
    assigneeName = assignee?.displayName,
)

data class TaskDetailState(
    val phase: Phase = Phase.Loading,
    val task: TaskDetailView? = null,
    val error: String? = null,
    val refreshing: Boolean = false,
) {
    sealed interface Phase {
        data object Loading : Phase
        data object Ready : Phase
        data object Failed : Phase
    }
}

sealed interface TaskDetailAction {
    data object Refresh : TaskDetailAction
    data class Loaded(val task: TaskDetailView) : TaskDetailAction
    data class LoadFailed(val message: String) : TaskDetailAction
}

fun reduceTaskDetail(state: TaskDetailState, action: TaskDetailAction): TaskDetailState =
    when (action) {
        TaskDetailAction.Refresh -> state.copy(
            phase = if (state.task == null) TaskDetailState.Phase.Loading else state.phase,
            error = null,
            refreshing = state.task != null,
        )
        is TaskDetailAction.Loaded -> state.copy(
            phase = TaskDetailState.Phase.Ready,
            task = action.task,
            error = null,
            refreshing = false,
        )
        is TaskDetailAction.LoadFailed -> state.copy(
            phase = if (state.task == null) TaskDetailState.Phase.Failed else TaskDetailState.Phase.Ready,
            error = action.message,
            refreshing = false,
        )
    }
