package com.dispatch.mobile.feature.tasks

/** Read-only projection of a task for the list; no description or comments. */
data class TaskSummary(
    val id: Long,
    val key: String,
    val title: String,
    val status: String,
    val priority: String,
    val dueDate: String?,
    val version: Int,
)

enum class RealtimeStatus { Disconnected, Connecting, Connected }

data class TaskListState(
    val phase: Phase = Phase.Loading,
    val tasks: List<TaskSummary> = emptyList(),
    val error: String? = null,
    val realtime: RealtimeStatus = RealtimeStatus.Disconnected,
    /** A realtime problem shown as a banner; the REST-backed list stays visible. */
    val realtimeError: String? = null,
    /** Safe hints only: activity id + verb, never task text. */
    val activityLog: List<String> = emptyList(),
    val projectName: String = "",
) {
    sealed interface Phase {
        data object Loading : Phase
        data object Ready : Phase
        data object Failed : Phase
    }

    val isEmpty: Boolean get() = phase == Phase.Ready && tasks.isEmpty()
}

sealed interface TaskListAction {
    data object Refresh : TaskListAction
    data class TasksLoaded(val tasks: List<TaskSummary>) : TaskListAction
    data class LoadFailed(val message: String) : TaskListAction
    data class RealtimeChanged(val status: RealtimeStatus) : TaskListAction
    data class RealtimeError(val message: String) : TaskListAction
    data class ActivityReceived(val activityId: Long?, val verb: String) : TaskListAction
    data class ProjectNameKnown(val name: String) : TaskListAction
}

fun reduceTaskList(state: TaskListState, action: TaskListAction): TaskListState = when (action) {
    TaskListAction.Refresh -> state.copy(phase = TaskListState.Phase.Loading, error = null)
    is TaskListAction.TasksLoaded -> state.copy(
        phase = TaskListState.Phase.Ready,
        tasks = action.tasks,
        error = null,
    )
    is TaskListAction.LoadFailed -> state.copy(phase = TaskListState.Phase.Failed, error = action.message)
    is TaskListAction.RealtimeChanged -> state.copy(
        realtime = action.status,
        realtimeError = if (action.status == RealtimeStatus.Connected) null else state.realtimeError,
    )
    is TaskListAction.RealtimeError -> state.copy(
        realtime = RealtimeStatus.Disconnected,
        realtimeError = action.message,
    )
    is TaskListAction.ActivityReceived -> {
        val hint = "${action.activityId?.let { "#$it " } ?: ""}${action.verb}"
        state.copy(activityLog = (listOf(hint) + state.activityLog).take(MAX_ACTIVITY_HINTS))
    }
    is TaskListAction.ProjectNameKnown -> state.copy(projectName = action.name)
}

const val MAX_ACTIVITY_HINTS = 5

data class TaskDetailView(
    val key: String,
    val title: String,
    val description: String,
    val status: String,
    val priority: String,
    val dueDate: String?,
    val projectId: Long,
    val version: Int,
    val tags: List<String>,
    val subtaskTotal: Int,
    val subtaskDone: Int,
)

data class TaskDetailState(
    val phase: Phase = Phase.Loading,
    val task: TaskDetailView? = null,
    val error: String? = null,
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
        TaskDetailAction.Refresh -> state.copy(phase = TaskDetailState.Phase.Loading, error = null)
        is TaskDetailAction.Loaded -> state.copy(
            phase = TaskDetailState.Phase.Ready,
            task = action.task,
            error = null,
        )
        is TaskDetailAction.LoadFailed -> state.copy(
            phase = TaskDetailState.Phase.Failed,
            error = action.message,
        )
    }
