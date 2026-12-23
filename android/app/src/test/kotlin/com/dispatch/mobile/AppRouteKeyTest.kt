package com.dispatch.mobile

import org.junit.Assert.assertEquals
import org.junit.Test

class AppRouteKeyTest {
    @Test
    fun `route keys stay stable across the shell redesign`() {
        assertEquals("home", routeKey(HomeKey))
        assertEquals("tasks-1", routeKey(ProjectTasksKey(1, "Alpha")))
        assertEquals("task-2", routeKey(TaskDetailKey(2, "Alpha")))
        assertEquals("inbox", routeKey(InboxKey))
        assertEquals("approvals", routeKey(ApprovalsKey))
        assertEquals("search", routeKey(SearchKey))
        assertEquals("settings", routeKey(SettingsKey))
        assertEquals("system", routeKey(SystemKey))
        assertEquals("devtools", routeKey(DevtoolsKey))
    }

    @Test
    fun `route keys are unique among the destinations`() {
        val routes = listOf(
            HomeKey,
            ProjectTasksKey(1, "Alpha"),
            ProjectTasksKey(2, "Alpha"),
            TaskDetailKey(1, "Alpha"),
            InboxKey,
            ApprovalsKey,
            SearchKey,
            SettingsKey,
            SystemKey,
            DevtoolsKey,
        )
        assertEquals(routes.size, routes.map(::routeKey).distinct().size)
    }

    @Test
    fun `top-level tabs map project and search routes to projects`() {
        assertEquals(TopLevelDestination.Projects, topLevelOf(HomeKey))
        assertEquals(TopLevelDestination.Projects, topLevelOf(ProjectTasksKey(1, "Alpha")))
        assertEquals(TopLevelDestination.Projects, topLevelOf(SearchKey))
        assertEquals(TopLevelDestination.Inbox, topLevelOf(InboxKey))
        assertEquals(TopLevelDestination.Approvals, topLevelOf(ApprovalsKey))
        assertEquals(TopLevelDestination.Settings, topLevelOf(SettingsKey))
        assertEquals(TopLevelDestination.Settings, topLevelOf(DevtoolsKey))
    }
}
