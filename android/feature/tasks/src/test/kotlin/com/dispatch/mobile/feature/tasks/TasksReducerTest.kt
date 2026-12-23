package com.dispatch.mobile.feature.tasks

import com.dispatch.mobile.server.model.Status
import com.dispatch.mobile.server.model.Tag
import com.dispatch.mobile.server.model.Task
import com.dispatch.mobile.server.model.TaskDetail
import com.dispatch.mobile.server.model.UserRef
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TasksReducerTest {
    private val task = TaskSummary(1, "EAB-1", "Title", "Todo", "todo", "medium", "2026-12-31", 1)
    private val todo = Status(id = 1, name = "Todo", category = "todo")
    private val done = Status(id = 2, name = "Done", category = "done")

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
        assertFalse(refreshed.refreshing)
    }

    @Test
    fun `refresh keeps the loaded rows on screen`() {
        val ready = reduceTaskList(TaskListState(), TaskListAction.TasksLoaded(listOf(task)))
        val refreshed = reduceTaskList(ready, TaskListAction.Refresh)
        assertEquals(TaskListState.Phase.Ready, refreshed.phase)
        assertEquals(ready.tasks, refreshed.tasks)
        assertTrue(refreshed.refreshing)

        val failed = reduceTaskList(refreshed, TaskListAction.LoadFailed("network"))
        assertEquals(TaskListState.Phase.Ready, failed.phase)
        assertEquals(ready.tasks, failed.tasks)
        assertEquals("network", failed.error)
        assertFalse(failed.refreshing)
    }

    @Test
    fun `realtime status transitions`() {
        assertFalse(TaskListState().realtimeAttempted)
        val connecting = reduceTaskList(
            TaskListState(),
            TaskListAction.RealtimeChanged(RealtimeStatus.Connecting),
        )
        assertEquals(RealtimeStatus.Connecting, connecting.realtime)
        assertTrue(connecting.realtimeAttempted)
        assertEquals(
            RealtimeStatus.Connected,
            reduceTaskList(connecting, TaskListAction.RealtimeChanged(RealtimeStatus.Connected)).realtime,
        )
    }

    @Test
    fun `a failed refresh keeps rows and the error even when a filter hides them`() {
        val ready = reduceTaskList(TaskListState(), TaskListAction.TasksLoaded(listOf(task)))
        val filtered = reduceTaskList(ready, TaskListAction.StatusFilterChanged("Done"))
        assertTrue(filtered.visibleTasks().isEmpty())
        val failed = reduceTaskList(filtered, TaskListAction.LoadFailed("network"))
        assertEquals("network", failed.error)
        assertEquals(1, failed.tasks.size)
        assertEquals(TaskListState.Phase.Ready, failed.phase)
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
    fun `sort by due puts undated tasks last`() {
        val tasks = listOf(
            task.copy(id = 1, key = "A-3", dueDate = null),
            task.copy(id = 2, key = "A-2", dueDate = "2026-01-02"),
            task.copy(id = 3, key = "A-1", dueDate = "2026-01-01"),
        )
        val state = reduceTaskList(
            TaskListState(),
            TaskListAction.TasksLoaded(tasks),
        )
        val sorted = reduceTaskList(state, TaskListAction.SortChanged(TaskSort.Due)).visibleTasks()
        assertEquals(listOf("A-1", "A-2", "A-3"), sorted.map { it.key })
    }

    @Test
    fun `sort by priority ranks urgent first and breaks ties by due`() {
        val tasks = listOf(
            task.copy(id = 1, key = "A-low", priority = "low", dueDate = "2026-01-01"),
            task.copy(id = 2, key = "A-urgent", priority = "urgent", dueDate = "2026-02-01"),
            task.copy(id = 3, key = "A-urgent-soon", priority = "urgent", dueDate = "2026-01-15"),
        )
        val state = reduceTaskList(
            TaskListState(sort = TaskSort.Priority),
            TaskListAction.TasksLoaded(tasks),
        )
        assertEquals(listOf("A-urgent-soon", "A-urgent", "A-low"), state.visibleTasks().map { it.key })
    }

    @Test
    fun `default order keeps the server order`() {
        val tasks = listOf(task.copy(id = 9, key = "Z-9"), task.copy(id = 2, key = "A-2"))
        val state = reduceTaskList(TaskListState(), TaskListAction.TasksLoaded(tasks))
        assertEquals(listOf("Z-9", "A-2"), state.visibleTasks().map { it.key })
    }

    @Test
    fun `status filter narrows the list and resets when the status disappears`() {
        val tasks = listOf(
            task.copy(id = 1, status = "Todo"),
            task.copy(id = 2, status = "Todo"),
            task.copy(id = 3, status = "Done"),
        )
        val ready = reduceTaskList(TaskListState(), TaskListAction.TasksLoaded(tasks))
        val filtered = reduceTaskList(ready, TaskListAction.StatusFilterChanged("Todo"))
        assertEquals(listOf(1L, 2L), filtered.visibleTasks().map { it.id })

        val reloaded = reduceTaskList(
            filtered,
            TaskListAction.TasksLoaded(listOf(task.copy(id = 4, status = "Done"))),
        )
        assertNull(reloaded.filterStatus)
        assertEquals(1, reloaded.visibleTasks().size)
    }

    @Test
    fun `task summary projection keeps assignee and status category`() {
        val apiTask = Task(
            id = 7,
            key = "DSP-7",
            taskNumber = 7,
            projectId = 3,
            title = "Fix the row",
            status = todo,
            statusId = todo.id,
            version = 4,
            priority = "high",
            dueDate = "2026-12-31",
            assignee = UserRef(id = 2, username = "ada", displayName = "Ada Lovelace"),
        )
        val summary = apiTask.toSummary()
        assertEquals("DSP-7", summary.key)
        assertEquals("todo", summary.statusCategory)
        assertEquals("Ada Lovelace", summary.assigneeName)
        assertEquals("high", summary.priority)
        assertEquals("2026-12-31", summary.dueDate)
    }

    @Test
    fun `task detail projection maps tags and subtasks`() {
        val detail = TaskDetail(
            id = 9,
            key = "DSP-9",
            taskNumber = 9,
            projectId = 3,
            title = "Parent",
            status = done,
            statusId = done.id,
            version = 5,
            tags = listOf(Tag(id = 1, name = "mobile", color = "#B35309")),
            subtasks = listOf(
                Task(
                    id = 10,
                    key = "DSP-10",
                    taskNumber = 10,
                    projectId = 3,
                    title = "Child",
                    status = done,
                    statusId = done.id,
                    version = 1,
                ),
            ),
            subtaskTotal = 1,
            subtaskDone = 1,
            assignee = UserRef(id = 2, username = "ada", displayName = "Ada Lovelace"),
        )
        val view = detail.toDetailView()
        assertEquals(9L, view.id)
        assertEquals("done", view.statusCategory)
        assertEquals(listOf(TagView("mobile", "#B35309")), view.tags)
        assertEquals(listOf(SubtaskView("DSP-10", "Child", done = true)), view.subtasks)
        assertEquals("Ada Lovelace", view.assigneeName)
    }

    @Test
    fun `task detail loads and a failed refresh keeps the task`() {
        val view = TaskDetailView(
            id = 9,
            key = "EAB-1",
            title = "T",
            description = "D",
            status = "Todo",
            statusCategory = "todo",
            priority = "none",
            dueDate = null,
            projectId = 5,
            version = 2,
            tags = emptyList(),
            subtaskTotal = 0,
            subtaskDone = 0,
        )
        val ready = reduceTaskDetail(TaskDetailState(), TaskDetailAction.Loaded(view))
        assertEquals(TaskDetailState.Phase.Ready, ready.phase)
        assertEquals(view, ready.task)
        val failed = reduceTaskDetail(ready, TaskDetailAction.LoadFailed("nope"))
        assertEquals(TaskDetailState.Phase.Ready, failed.phase)
        assertEquals(view, failed.task)
        assertEquals("nope", failed.error)

        val emptyFailed = reduceTaskDetail(TaskDetailState(), TaskDetailAction.LoadFailed("nope"))
        assertEquals(TaskDetailState.Phase.Failed, emptyFailed.phase)
    }
}
