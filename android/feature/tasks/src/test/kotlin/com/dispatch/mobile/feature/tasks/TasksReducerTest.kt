package com.dispatch.mobile.feature.tasks

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TasksReducerTest {
    private val task = TaskSummary(1, "EAB-1", "Title", "Todo", "medium", "2026-12-31", 1)

    @Test
    fun `task list loads and empties`() {
        val ready = reduceTaskList(TaskListState(), TaskListAction.TasksLoaded(listOf(task)))
        assertEquals(TaskListState.Phase.Ready, ready.phase)
        assertFalse(ready.isEmpty)
        assertTrue(reduceTaskList(TaskListState(), TaskListAction.TasksLoaded(emptyList())).isEmpty)
    }

    @Test
    fun `task list failure and refresh`() {
        val failed = reduceTaskList(TaskListState(), TaskListAction.LoadFailed("boom"))
        assertEquals(TaskListState.Phase.Failed, failed.phase)
        assertEquals("boom", failed.error)
        val refreshed = reduceTaskList(failed, TaskListAction.Refresh)
        assertEquals(TaskListState.Phase.Loading, refreshed.phase)
        assertEquals(null, refreshed.error)
    }

    @Test
    fun `activity hints keep newest first and are bounded`() {
        var state = TaskListState()
        repeat(MAX_ACTIVITY_HINTS + 3) { index ->
            state = reduceTaskList(state, TaskListAction.ActivityReceived(index.toLong(), "task.updated"))
        }
        assertEquals(MAX_ACTIVITY_HINTS, state.activityLog.size)
        assertEquals("#${MAX_ACTIVITY_HINTS + 2} task.updated", state.activityLog.first())
        assertTrue(state.activityLog.none { it.contains("Secret task title") })
    }

    @Test
    fun `realtime status transitions`() {
        assertEquals(
            RealtimeStatus.Connecting,
            reduceTaskList(TaskListState(), TaskListAction.RealtimeChanged(RealtimeStatus.Connecting)).realtime,
        )
        assertEquals(
            RealtimeStatus.Connected,
            reduceTaskList(TaskListState(), TaskListAction.RealtimeChanged(RealtimeStatus.Connected)).realtime,
        )
    }

    @Test
    fun `realtime error keeps the loaded list and clears on reconnect`() {
        val ready = reduceTaskList(TaskListState(), TaskListAction.TasksLoaded(listOf(task)))
        val errored = reduceTaskList(ready, TaskListAction.RealtimeError("Realtime connection failed."))
        assertEquals(ready.tasks, errored.tasks)
        assertEquals(TaskListState.Phase.Ready, errored.phase)
        assertEquals(RealtimeStatus.Disconnected, errored.realtime)
        assertEquals("Realtime connection failed.", errored.realtimeError)
        assertEquals(
            null,
            reduceTaskList(errored, TaskListAction.RealtimeChanged(RealtimeStatus.Connected)).realtimeError,
        )
    }

    @Test
    fun `task detail loads and fails`() {
        val view = TaskDetailView("EAB-1", "T", "D", "Todo", "none", null, 5, 2, listOf("mobile"), 0, 0)
        val ready = reduceTaskDetail(TaskDetailState(), TaskDetailAction.Loaded(view))
        assertEquals(TaskDetailState.Phase.Ready, ready.phase)
        assertEquals(view, ready.task)
        val failed = reduceTaskDetail(ready, TaskDetailAction.LoadFailed("nope"))
        assertEquals(TaskDetailState.Phase.Failed, failed.phase)
        assertEquals("nope", failed.error)
    }
}
