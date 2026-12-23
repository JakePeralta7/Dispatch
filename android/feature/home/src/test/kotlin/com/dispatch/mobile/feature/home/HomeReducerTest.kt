package com.dispatch.mobile.feature.home

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class HomeReducerTest {
    private val project = ProjectSummary(1, "EAB", "EAB", "admin")

    @Test
    fun `starts loading and becomes ready with projects`() {
        val initial = HomeState()
        assertEquals(HomeState.Phase.Loading, initial.phase)
        val ready = reduce(initial, HomeAction.ProjectsLoaded(listOf(project)))
        assertEquals(HomeState.Phase.Ready, ready.phase)
        assertEquals(1, ready.projects.size)
        assertFalse(ready.isEmpty)
        assertFalse(ready.refreshing)
    }

    @Test
    fun `ready with no projects is empty not failed`() {
        val ready = reduce(HomeState(), HomeAction.ProjectsLoaded(emptyList()))
        assertTrue(ready.isEmpty)
        assertEquals(HomeState.Phase.Ready, ready.phase)
    }

    @Test
    fun `failure keeps the message for the error state`() {
        val failed = reduce(HomeState(), HomeAction.LoadFailed("Could not reach the server."))
        assertEquals(HomeState.Phase.Failed, failed.phase)
        assertEquals("Could not reach the server.", failed.error)
    }

    @Test
    fun `refresh keeps loaded rows and clears the previous error`() {
        val ready = reduce(HomeState(), HomeAction.ProjectsLoaded(listOf(project)))
        val failed = reduce(ready, HomeAction.LoadFailed("boom"))
        assertEquals(HomeState.Phase.Ready, failed.phase)
        assertEquals(1, failed.projects.size)

        val refreshed = reduce(failed, HomeAction.Refresh)
        assertTrue(refreshed.refreshing)
        assertEquals(null, refreshed.error)
        assertEquals(HomeState.Phase.Ready, refreshed.phase)
        assertEquals(ready.projects, refreshed.projects)
    }

    @Test
    fun `refresh with no rows returns to the loading state`() {
        val failed = reduce(HomeState(), HomeAction.LoadFailed("boom"))
        val refreshed = reduce(failed, HomeAction.Refresh)
        assertEquals(HomeState.Phase.Loading, refreshed.phase)
        // Nothing to keep, so no pull indicator over the skeleton.
        assertFalse(refreshed.refreshing)
    }

    @Test
    fun `connection strip reflects the data state`() {
        assertEquals(HomeConnection.Connecting, HomeState().connection)
        assertEquals(
            HomeConnection.Offline,
            reduce(HomeState(), HomeAction.LoadFailed("boom")).connection,
        )
        val ready = reduce(HomeState(), HomeAction.ProjectsLoaded(listOf(project)))
        assertEquals(HomeConnection.Connected, ready.connection)
        assertEquals(
            HomeConnection.Stale,
            reduce(ready, HomeAction.LoadFailed("boom")).connection,
        )
    }

    @Test
    fun `server host is displayed without a scheme`() {
        val state = reduce(HomeState(), HomeAction.ServerHostKnown("10.0.2.2"))
        assertEquals("10.0.2.2", state.serverHost)
    }
}
