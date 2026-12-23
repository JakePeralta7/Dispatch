package com.dispatch.mobile.feature.tasks

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.dispatch.mobile.server.ServerSession
import com.dispatch.mobile.server.debug.DebugEventLog
import com.dispatch.mobile.server.net.ApiError
import com.dispatch.mobile.server.net.RealtimeEvent
import com.dispatch.mobile.server.net.userMessage
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * Task list + realtime. REST is authoritative: an activity frame only triggers
 * a refetch; nothing is appended to the list from a hint. The M0 socket is a
 * single foreground attempt (reconnect/backoff is M1) and is cancelled with
 * the ViewModel's entry-scoped store.
 *
 * Safe connection events go to [DebugEventLog] (Devtools) instead of the task
 * list UI: status and ids only, never task text.
 */
class TaskListViewModel(
    private val session: ServerSession,
    private val projectId: Long,
    projectName: String,
    private val debugLog: DebugEventLog = DebugEventLog.shared,
) : ViewModel() {
    private val _state = MutableStateFlow(TaskListState(projectName = projectName))
    val state: StateFlow<TaskListState> = _state.asStateFlow()

    init {
        load()
        connectRealtime()
    }

    fun onAction(action: TaskListAction) {
        when (action) {
            TaskListAction.Refresh -> load()
            else -> _state.update { reduceTaskList(it, action) }
        }
    }

    private fun load() {
        _state.update { reduceTaskList(it, TaskListAction.Refresh) }
        viewModelScope.launch {
            val api = session.activeApi()
            if (api == null) {
                _state.update {
                    reduceTaskList(it, TaskListAction.LoadFailed("No saved token. Connect again."))
                }
                return@launch
            }
            try {
                val tasks = api.tasks(projectId).map { task -> task.toSummary() }
                _state.update { reduceTaskList(it, TaskListAction.TasksLoaded(tasks)) }
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                val message = (error as? ApiError)?.userMessage() ?: "Could not load tasks."
                _state.update { reduceTaskList(it, TaskListAction.LoadFailed(message)) }
            }
        }
    }

    private fun connectRealtime() {
        viewModelScope.launch {
            val entry = session.activeEntry() ?: return@launch
            val api = session.activeApi() ?: return@launch
            val realtime = session.realtime(api, entry) ?: return@launch
            _state.update {
                reduceTaskList(it, TaskListAction.RealtimeChanged(RealtimeStatus.Connecting))
            }
            realtime.connect(listOf(projectId)).collect { event ->
                when (event) {
                    RealtimeEvent.Connecting -> updateRealtime(RealtimeStatus.Connecting)
                    RealtimeEvent.Connected -> updateRealtime(RealtimeStatus.Connected)
                    is RealtimeEvent.Subscribed -> updateRealtime(RealtimeStatus.Connected)
                    is RealtimeEvent.Activity -> {
                        debugLog.record("Activity received (#${event.activityId ?: "?"})")
                        load()
                    }
                    is RealtimeEvent.Resync -> {
                        debugLog.record("Resync requested")
                        load()
                    }
                    is RealtimeEvent.AccessRevoked -> {
                        debugLog.record("Access revoked")
                        // Keep the REST-backed list; only the live channel is gone.
                        _state.update {
                            reduceTaskList(
                                it,
                                TaskListAction.RealtimeError("Access to this project was revoked."),
                            )
                        }
                    }
                    is RealtimeEvent.Unsubscribed -> {
                        debugLog.record("Realtime unsubscribed")
                        _state.update {
                            reduceTaskList(
                                it,
                                TaskListAction.RealtimeError("Realtime unsubscribed: ${event.reason ?: "unknown"}"),
                            )
                        }
                    }
                    is RealtimeEvent.Failed -> {
                        debugLog.record("Realtime failed")
                        _state.update {
                            reduceTaskList(it, TaskListAction.RealtimeError(event.reason))
                        }
                    }
                    is RealtimeEvent.Closed -> updateRealtime(RealtimeStatus.Disconnected)
                }
            }
        }
    }

    private fun updateRealtime(status: RealtimeStatus) {
        if (_state.value.realtime != status) {
            debugLog.record("Realtime ${status.name.lowercase()}")
        }
        _state.update { reduceTaskList(it, TaskListAction.RealtimeChanged(status)) }
    }
}

class TaskDetailViewModel(
    private val session: ServerSession,
    private val taskId: Long,
) : ViewModel() {
    private val _state = MutableStateFlow(TaskDetailState())
    val state: StateFlow<TaskDetailState> = _state.asStateFlow()

    init {
        load()
    }

    fun onAction(action: TaskDetailAction) {
        when (action) {
            TaskDetailAction.Refresh -> load()
            else -> _state.update { reduceTaskDetail(it, action) }
        }
    }

    private fun load() {
        _state.update { reduceTaskDetail(it, TaskDetailAction.Refresh) }
        viewModelScope.launch {
            val api = session.activeApi()
            if (api == null) {
                _state.update {
                    reduceTaskDetail(it, TaskDetailAction.LoadFailed("No saved token. Connect again."))
                }
                return@launch
            }
            try {
                val task = api.task(taskId)
                _state.update { reduceTaskDetail(it, TaskDetailAction.Loaded(task.toDetailView())) }
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                val message = (error as? ApiError)?.userMessage() ?: "Could not load the task."
                _state.update { reduceTaskDetail(it, TaskDetailAction.LoadFailed(message)) }
            }
        }
    }
}
